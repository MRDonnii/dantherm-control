#!/usr/bin/env python3
"""Runtime bridge between the live HCH5 Control gateway and ControllerEngine.

The Pi controller is always enabled. Hardware writes are permitted only when
master arbitration has established Raspberry Pi as master; HCP4 always wins.
Home Assistant may provide leased room measurements, but the control decision
and all persistent configuration remain on the Pi.
"""
from __future__ import annotations

import contextlib
import copy
import json
import logging
import math
import os
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

from advanced_control import (
    MAX_PERCENT_GAP, MAX_PERCENT_GAP_CALIBRATED, absolute_humidity, airflow_plan, balanced_profiles, dry_air_stats, fan_curve, fit_fan_curve, side_constants,
    source_room, supply_after_core, supply_air_metrics,
)
from air_balance import HeatBalanceLearner, adopt, balance_from_temperatures, summarize, window_record
import balance_calibration as calibration_rules
from balance_calibration import BalanceCalibration, build_report, efficiencies
from onewire_extras import OneWireExtras
from house_pressure import HousePressureSensor, apply_pressure_compensation
from overpressure import OverpressureControl, OverpressureInputs
from pressure_drift import LOOKBACK_SECONDS, PRESSURE_TREND_FIELDS, analyze_pressure_drift
import extract_duct_sensor
from extract_duct_sensor import ExtractAirChooser, T3OffsetLearner
from afterheat_air_source import AIR_RANGE_C, ONEWIRE_STALE_S, AirChoice, AirSourceSelector, suggest_after_coil
from afterheat_pilot import STALE_S as PILOT_STALE_S
from afterheat_water import DISTRICT_FRESH_S, PUMP_SIGNAL_FIELD, WATER_SIGNAL_FIELDS
import room_setup
import fan_commissioning
from afterheat_pilot import robust_temperature
from history_analysis import LEVEL_SOURCES
from diagnostics import Diagnostics
from controller_core import AFTERHEAT_OUTDOOR_CUTOFF_C, HA_LEASE_GRACE_SECONDS, ControllerEngine, ControllerError, ControllerState, HardwareAdapter
from master_arbitration import MasterArbitrator, RtuFrameStream
from sensor_freshness import UNIT_RH_MIN_PLAUSIBLE, fresh_sensor_value, sensor_sample_age, hide_stale_sensor_values
from weather_bridge import humidity_at_t1, validate_weather
from room_quality import quality_rooms, age_observations
from operating_context import afterheat_context
from pi_health import PiHealth
from hardware_profile import HardwareProfile
from shelly_valve import ShellyValveDriver
import unit_frost as unit_frost_signs
from unit_frost import SupplyFrostDetector

# Plausible T5 (HRC2 room sensor) range; anything else means no HRC2.
ROOM_T5_RANGE = (5.0, 40.0)

LOG = logging.getLogger("passivelink-controller")
# After the longest drying time a bathroom rests this long before RH over its
# setpoint alone starts a new drying (a rise starts one at once).
BATHROOM_REST_SECONDS = 1800
# Fireplace cold guard (fireplace_cold_guard_enabled): with the extract fan
# stopped there is no heat recovery. Below this supply temperature for this long
# the fireplace mode ends (Dantherm allows fireplace only above about 9 °C).
FIREPLACE_COLD_SUPPLY_C = 9.0
FIREPLACE_COLD_SECONDS = 300
VALID_PRIORITIES = {"auto", "low", "normal", "high", "critical"}
# Weights per room priority when the rooms' average temperature is weighted.
PRIORITY_WEIGHTS = {"low": 0.5, "auto": 1.0, "normal": 1.0, "high": 1.5, "critical": 2.0}
# A room temperature HA has not had a report for in this long is not used in the averages.
ROOM_TEMPERATURE_STALE_SECONDS = 3 * 3600
# The HCH5 runs its bypass damper for about three minutes either way
# (180 s measured on the live unit 2026-09-23) and reports no position.
BYPASS_TRAVEL_SECONDS = 180


def _round1(value):
    return None if value is None else round(value, 1)


# Afterheat history values older than this are recorded as unknown.
HISTORY_STALE_SECONDS = 180.0


class ControllerRuntime:
    def __init__(self, *, gateway_state: dict[str, object], hardware: HardwareAdapter,
                 state_path: str | Path | None = None, tick_seconds: float = 2.0,
                 master_config: dict | None = None, valve_transport=None) -> None:
        self.gateway_state = gateway_state
        self.config = ControllerState(state_path)
        self.diagnostics = Diagnostics(self.config.path.parent / "diagnostics.json")
        self.diagnostics_at = 0.0
        # Disk, undervoltage and clock of the Pi (checked at most once a minute) and the recording
        # state of the history, which only the dashboard knows (set by the dashboard server).
        self.pi_health = PiHealth()
        self.history_status_provider = None
        self.history_rows_provider = None
        self._pressure_trend_cache: tuple[float, dict[str, object]] | None = None
        self._history_published_at: float | None = None
        self._pilot_fallbacks_logged = 0
        # Controller enable is no longer a user option. The Pi is always ready
        # to take over when HCP4 is absent and the bus is healthy.
        if not self.config.data.get("enabled"):
            self.config.data["enabled"] = True
            self.config.save()
        self.engine = ControllerEngine(self.config, hardware)
        # The Shelly valve's driver thread (shelly_valve.py). ``valve_transport`` is the transport
        # factory, factory(host, ble_mac) -> [transport, ...] (None: WiFi RPC, plus Bluetooth if present).
        self.valve_driver = ShellyValveDriver(
            self.engine.valve_link,
            transport_factory=valve_transport,
            state_path=self.config.path.parent / "shelly_capabilities.json",
        )
        self.tick_seconds = max(1.0, float(tick_seconds))
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        # Monotonic time of start(): the watchdog's startup grace counts from here.
        self.started_monotonic: float | None = None
        self.apply_lock = threading.Lock()
        self._history_fan_pair = None
        self._history_fan_changed_at: float | None = None
        self.last_tick_at: float | None = None
        self.last_successful_tick_monotonic: float | None = None
        self.loop_error: str | None = None
        self.loop_failures = 0
        self._loop_error_logged_at = 0.0
        self.change_log_path = Path(os.getenv("DANTHERM_CHANGE_LOG", "/var/lib/dantherm-hch5-ha/change-log.jsonl"))
        self.change_log: list[dict[str, object]] = []
        try:
            for line in self.change_log_path.read_text(encoding="utf-8").splitlines()[-50:]:
                self.change_log.append(json.loads(line))
        except (OSError, ValueError):
            pass
        self._write_error_message: str | None = None
        self._write_error_logged_at = 0.0
        self._write_error_count = 0
        self.master = MasterArbitrator()
        self.master.configure(master_config)
        self.master_stream = RtuFrameStream()
        self._last_master = self.master.master
        self._master_eval_lock = threading.Lock()
        # Steps the commissioning guide fetched from the HCP 4 (memory only, until saved).
        self.fan_commissioning_captures: dict[str, dict] = {}

        self.smart_rooms: dict[str, dict[str, object]] = {}
        # Selected HA sensors without data in the latest room message (status only, never control):
        # per room the kinds HA reported as missing ("missing_sensors", integration 0.9.0-beta.15+)
        # plus set-up rooms with selected sensors that the message left out entirely.
        self.smart_missing_sensors: dict[str, list[str]] = {}
        self.smart_missing_rooms: list[str] = []
        # Home Assistant's areas and their sensors (POST /api/controller/ha-catalog),
        # for the sensor pickers on the WebUI page "Rum". Kept in memory; HA resends it.
        self.ha_catalog: list[dict[str, object]] = []
        self.ha_catalog_received_at: float | None = None
        self.smart_inputs_received_at: float | None = None
        self.smart_inputs_received_monotonic: float | None = None
        self.smart_inputs_valid_for = 180
        self._room_rh_history: dict[str, deque[tuple[float, float]]] = defaultdict(deque)
        # Written from the HA input thread, read by the control tick: guard with a lock.
        self._room_rh_lock = threading.Lock()
        # Bathroom drying episodes: peak RH and the RH at which the episode ends.
        self._bathroom_episodes: dict[str, dict[str, float]] = {}
        # The level each room/metric band last asked for: a lower band needs the
        # value to fall half the hysteresis below its limit (no flapping at 800 ppm).
        self._band_levels: dict[tuple[str, str], int] = {}
        # Gaps between HA room pushes longer than the lease (missed pushes).
        self.smart_input_gap_seconds: float | None = None
        self.smart_input_long_gaps = 0
        # Fan speed per steady percentage (both fans share one curve), for the airflow plan.
        self._fan_points: dict[int, float] = {}
        self._fan_steady: dict[str, tuple[int, float]] = {}
        self._fan_curve_checked_at = 0.0
        # The unit's own frost protection holding the supply fan back (seen on its rpm).
        self.unit_frost = SupplyFrostDetector()
        self.smart_demand = "normal"
        self.smart_reason = "No Home Assistant room data"
        self.smart_requested_level = int(self.config.data["local_normal_level"])
        self.smart_controlling_room: str | None = None
        self.smart_controlling_metric: str | None = None
        self.smart_candidates: list[dict[str, object]] = []

        # External fireplace switch (leased) and the automatic fireplace hold.
        self.fireplace_signal: bool | None = None
        self.fireplace_signal_until: float | None = None
        # Electrical draw of the unit from a power meter in HA (e.g. a Shelly), leased.
        self.unit_power_w: float | None = None
        self.unit_power_until: float | None = None
        self.energy_signals: dict[str, float] = {}
        self.energy_signals_until: float | None = None
        self.weather: dict[str, object] | None = None
        self.weather_until: float | None = None
        # Forecast highs (DMI) from Home Assistant, leased like the weather.
        self.climate_signals: dict[str, object] = {}
        self.climate_signals_until: dict[str, float] = {}
        self.water_signals: dict[str, tuple[float, float]] = {}  # field -> (value, wall time it came)
        self.fireplace_auto_active = False
        self.fireplace_auto_by_temperature = False
        self.fireplace_auto_started_at: float | None = None
        self.fireplace_auto_blocked = False
        self.fireplace_auto_reason = "disabled"
        self.fireplace_cold_since: float | None = None
        self.fireplace_cold_stopped = False
        self.afterheat_room_source_used: str | None = None
        # Raw HAC1 T2AH readings (monotonic time, value) for the afterheat control.
        self._t2ah_raw_samples: deque[tuple[float, float]] = deque()
        # refresh_measurements runs in the controller thread and in every HTTP snapshot():
        # the raw T2AH window is changed and read under this lock only.
        self._t2ah_raw_lock = threading.Lock()
        # Last frost lock state written to the change log (None until first seen).
        self._frost_lock_logged: bool | None = None
        # Extra 1-Wire sensors (T2 before the coil, loft, ...), read in the background.
        self.onewire = OneWireExtras(lambda: self.config.data.get("onewire_roles") or {})
        # The pressure meter indoor/outdoor on I2C (house_pressure.py), read in its own thread, and
        # the controlled overpressure during the fireplace mode (overpressure.py, off by default).
        self.house_pressure = HousePressureSensor(invert=lambda: self.config.data.get("house_pressure_invert") is True)
        self.overpressure = OverpressureControl()
        self.overpressure_view: dict[str, object] = {}
        # Which optional parts exist (HAC 1, afterheat, water sensors, valve); see hardware_profile.
        self.hardware_profile = HardwareProfile(self.config.data, self.config.save, self.config.lock)
        # Which after-coil air the Pi steers by: HAC1's T2AH or the own 1-Wire sensor (afterheat_air_source).
        self.air_source = AirSourceSelector()
        self.air_choice: AirChoice | None = None
        # Heat balance of the exchanger: learns the duct ratio for the air balance.
        learned = self.config.data.get("balance_learned") or {}
        self.balance_learner = HeatBalanceLearner(learned.get("idle_power_w"))
        # The thermal balance calibration (1.14.0-beta.34). A run cut off by a restart ends here: it
        # never changed the configuration, so there is nothing to put back.
        self.calibration_lock = threading.RLock()
        stored_calibration = self.config.data.get("balance_calibration")
        self.balance_calibration = BalanceCalibration(stored_calibration)
        if isinstance(stored_calibration, dict) and stored_calibration.get("state") == "running":
            self.config.set_balance_calibration(self.balance_calibration.data)
        self._calibration_auto_tried_at: float | None = None
        # When a fireplace (manual, automatic or signalled) was last seen: no calibration within 3 h of it.
        self._fireplace_seen_at: float | None = None
        # The own extract duct sensor learns how far T3 is off; information only, T3 is never corrected.
        self.t3_offset_learner = T3OffsetLearner(self.config.path.parent / "t3_offset_learning.json")
        # Whether the duct sensor is the extract temperature right now (1.14.0-beta.32, see extract_air_for).
        self.extract_air_chooser = ExtractAirChooser()

    @staticmethod
    def _first(state: dict[str, object], *keys: str):
        for key in keys:
            value = state.get(key)
            if value is not None:
                return value
        return None

    def configure_master(self, config: dict | None) -> None:
        self.master.configure(config)

    def observe_serial_bytes(self, data: bytes) -> None:
        if not data:
            return
        eval_lock = getattr(self, "_master_eval_lock", None)
        eval_ctx = eval_lock if eval_lock is not None else contextlib.nullcontext()
        master_lock = getattr(self.master, "_lock", None)
        master_ctx = master_lock if master_lock is not None else contextlib.nullcontext()
        with eval_ctx:
            with master_ctx:
                previous = self.master.master
                for frame in self.master_stream.feed(data):
                    self.master.observe_frame(frame)
                after = self.master.master
                old_seen = self._last_master
                transition = after != previous or after != old_seen
                old = previous if after != previous else old_seen
                if transition:
                    self._last_master = after
            if transition:
                self._on_master_transition(old, after)

    def note_own_frame(self, frame: bytes) -> None:
        self.master.note_own_frame(frame)

    def _bus_healthy(self) -> bool:
        age = self.master.bus_age()
        # The arbitrator clock keeps advancing even if the serial loop stalls.
        if age is not None:
            return age <= 10.0
        reported = self.gateway_state.get("bus_last_frame_age")
        return (self.gateway_state.get("bus_traffic") is True
                and isinstance(reported, (int, float)) and 0 <= reported <= 10.0)

    def _on_master_transition(self, old: str, new: str) -> None:
        self._last_master = new
        with self.engine.lock:
            if new == MasterArbitrator.PI:
                # Preserve standby tracking across UNKNOWN->PI / HCP4->PI so exiting standby still clears it.
                standby = (
                    self.engine.last_applied.get("standby") is True
                    or self.gateway_state.get("standby") is True
                )
                self.engine.last_applied.clear()
                if standby:
                    self.engine.last_applied["standby"] = True
                self.engine._failure_values.clear()
                self.engine._failure_counts.clear()
                self.engine._retry_at.clear()
                self.engine.command_errors.clear()
                self.engine.last_error = None
            elif old == MasterArbitrator.PI:
                # Writes are paused: a command that failed as master is no longer pending.
                self.engine._retry_at.clear()
                self.engine._failure_values.clear()
                self.engine._failure_counts.clear()
                self.engine.command_errors.clear()
                self.engine.last_error = None
        if new == MasterArbitrator.PI:
            LOG.warning("Raspberry Pi became active master; desired state will be reapplied")
        elif old == MasterArbitrator.PI:
            LOG.warning("Raspberry Pi released mastership to %s; controller writes paused", new)

    def _evaluate_master(self) -> None:
        eval_lock = getattr(self, "_master_eval_lock", None)
        eval_ctx = eval_lock if eval_lock is not None else contextlib.nullcontext()
        master_lock = getattr(self.master, "_lock", None)
        master_ctx = master_lock if master_lock is not None else contextlib.nullcontext()
        with eval_ctx:
            with master_ctx:
                before = self.master.master
                self.master.evaluate(bus_healthy=self._bus_healthy())
                after = self.master.master
                previous = self._last_master
                transition = after != before or after != previous
                old = before if after != before else previous
                if transition:
                    self._last_master = after
            if transition:
                self._on_master_transition(old, after)

    def hardware_writes_allowed(self) -> bool:
        self._evaluate_master()
        return self.master.writes_allowed()

    def _local_state(self) -> dict[str, object]:
        return hide_stale_sensor_values(self.gateway_state)

    def loop_health(self) -> dict[str, object]:
        age = (None if self.last_successful_tick_monotonic is None else
               max(0.0, time.monotonic() - self.last_successful_tick_monotonic))
        alive = self.thread is not None and self.thread.is_alive()
        status = ("error" if self.loop_error else "starting" if age is None else
                  "healthy" if alive and age <= max(30.0, self.tick_seconds * 5) else "stalled")
        return {"state": status, "thread_alive": alive, "last_success_age_seconds":
                round(age, 1) if age is not None else None, "error": self.loop_error,
                "failures": self.loop_failures}

    def _update_hardware_profile(self) -> dict[str, object]:
        try:
            sensors = self.onewire.sensors()
        except Exception:  # noqa: BLE001 - the profile never stops the measurements
            sensors = []
        fields = self.hardware_profile.update(
            self.gateway_state, bus_healthy=self._bus_healthy(), onewire_sensors=sensors)
        self.engine.afterheat_hardware = self.hardware_profile.afterheat_present
        self.engine.hac1_hardware = self.hardware_profile.hac1 != "no"
        return fields

    def hac1_poll_mode(self) -> str:
        """How the gateway polls slave 0x40: "full", "probe" (rarely, not counted) or "off"."""
        return self.hardware_profile.hac1_poll_mode()

    def refresh_measurements(self) -> None:
        state = self._local_state()
        room = self._first(
            {
                "room_temp": fresh_sensor_value(state, "room_temp"),
                "hrc2_t5_temperature": fresh_sensor_value(state, "hrc2_t5_temperature"),
                "room_temperature": fresh_sensor_value(state, "room_temperature"),
            },
            "room_temp",
            "hrc2_t5_temperature",
            "room_temperature",
        )
        # T5 is the HRC2 remote's own sensor. Without an HRC2 the unit keeps
        # its last word (seen stuck at 22.42 C for days) or 0 after a power
        # cut, so only values in a living-room range count.
        room = self._safe_number(room, ROOM_T5_RANGE[0], ROOM_T5_RANGE[1])
        extract_temp = self._safe_number(
            self._first(state, "extract_temp", "extract_temperature"), -30, 60
        )
        room_temperature, room_source = self._afterheat_room_temperature(room, extract_temp)
        self.afterheat_room_source_used = room_source if room_temperature is not None else None
        # Free cooling and the afterheat use the same room temperature: by
        # default the HA room average, else the extract air (the own duct
        # sensor when healthy, else the unit's T3; 1.14.0-beta.32).
        self.engine.update_measurements(
            # The unit's RH sensor reads 9-14 % where the rooms have 30 %: below 20 % it is not a room value.
            rh=self._safe_number(self._first(state, "humidity", "relative_humidity"), UNIT_RH_MIN_PLAUSIBLE, 100),
            co2=self._safe_number(self._first(state, "co2"), 250, 10000),
            outdoor=self._safe_number(self._first(state, "outdoor_temp", "outdoor_temperature"), -50, 60),
            room=room_temperature,
        )
        comfort, comfort_count = self._comfort_rooms_temperature()
        dry_outdoor = self._dry_outdoor_air()
        price = (
            self.energy_signals.get("electricity_price_dkk_kwh")
            if self.energy_signals_until is not None and time.time() <= self.energy_signals_until
            else (None if self.energy_signals_until is not None else self.engine.external.get("electricity_price_dkk_kwh"))
        )
        self.engine.set_external({
            # Outdoor air for the dynamic dry-air protection: the Udeluft room, else T1 + HA weather.
            "dry_outdoor_temperature": dry_outdoor[0],
            "dry_outdoor_rh": dry_outdoor[1],
            "dry_outdoor_source": dry_outdoor[2],
            "extract_temp": extract_temp,
            "outdoor_rh": self._outdoor_humidity(),
            "afterheat_room_temperature": room_temperature,
            "afterheat_room_rooms": comfort_count if room_source == "rooms" else None,
            # The comfort rooms' average (night cooling) and the outdoor room (e.g. the house's own sensor).
            "rooms_temperature": comfort,
            "outdoor_air_temperature": self._outdoor_room_temperature(),
            "forecast_high_c": self._climate_signal("forecast_high_c"),
            "today_high_c": self._climate_signal("today_high_c"),
            # The rooms' own temperature (the rooms the RH comes from), for the indoor absolute humidity.
            "indoor_temperature_average": self._indoor_room_temperature(),
            "stove_temperature": self._source_value(self._measuring_source("fireplace_auto_source"), "temperature"),
            "electricity_price_dkk_kwh": price,
            "max_room_co2": self._max_room_co2(),
            **self._room_co2_signals(),
            # The afterheat frost lock looks at T1, the attic and the water-side frost sensor.
            "outdoor_temperature": self._safe_number(self._first(state, "outdoor_temp", "outdoor_temperature"), -50, 60),
            "attic_temperature": self.onewire.by_role("attic"),
            "afterheat_frost_temperature": self._safe_number(
                fresh_sensor_value(state, "heating_coil_frost_temperature"), -50, 100),
            **self._indoor_room_humidity(),
        })
        self.engine.set_afterheat_inputs(self._afterheat_inputs())
        self._update_hardware_profile()

    # Raw T2AH readings this recent make the glitch-robust value HAC1 decides on.
    T2AH_RAW_WINDOW_SECONDS = 10.0

    def _afterheat_inputs(self) -> dict[str, object]:
        """HAC1 level, T2AH (filtered and raw), fan, water flow and T2 for the Pi afterheat control."""
        state = self.gateway_state
        mono, wall = time.monotonic(), time.time()

        def wall_time(key: str) -> float | None:
            value = state.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None
            return wall - (mono - float(value))

        raw = state.get("t2ah_last_raw_temperature")
        raw_at = state.get("t2ah_last_raw_sample_monotonic")
        with self._t2ah_raw_lock:
            samples = self._t2ah_raw_samples
            if (isinstance(raw, (int, float)) and not isinstance(raw, bool) and isinstance(raw_at, (int, float))
                    and (not samples or samples[-1][0] != raw_at)):
                samples.append((float(raw_at), float(raw)))
            while samples and mono - samples[0][0] > self.T2AH_RAW_WINDOW_SECONDS:
                samples.popleft()
            raw_values = [value for _at, value in samples]
        t2ah_age = sensor_sample_age(state, "heating_coil_after_temperature", now=mono)
        level = state.get("hac1_output_level")
        t2ah = self._safe_number(state.get("heating_coil_after_temperature"), -30, 80)
        t2ah_raw = robust_temperature(raw_values)
        own, own_age = self.onewire.reading("after_coil", mono)
        choice = self.air_source.select(mono, self.config.data.get("afterheat_air_source"), own, own_age,
                                        t2ah, t2ah_age, hac1_limit=PILOT_STALE_S)
        self.air_choice = choice
        if choice.active == "onewire":
            # The own sensor steers: its reading is the air (it needs no glitch window), T2AH the cross-check.
            t2ah, t2ah_age, t2ah_raw = choice.value, choice.age, choice.value
        return {
            "level": level if isinstance(level, int) and not isinstance(level, bool) else None,
            "level_at": wall_time("hac1_output_level_monotonic"),
            "level_changed_at": wall_time("hac1_output_level_changed_monotonic"),
            "t2ah": t2ah,
            "t2ah_at": None if t2ah_age is None else wall - t2ah_age,
            "t2ah_raw": t2ah_raw,
            # The warmer / colder of both fresh after-coil readings, for the valve's safety limits.
            "air_high": choice.high,
            "air_low": choice.low,
            # Which reading steers now ("onewire" only while the own sensor is healthy).
            "air_source": choice.active,
            "fan_supply": self._effective_supply_percent(state),
            # The unit's own frost reduction holds the supply back (register 8 or the speed; 1.14.0-beta.24).
            "unit_frost": state.get("unit_frost_protection") is True,
            "water_flow": self.onewire.by_role("water_flow"),
            "water_return": self.onewire.by_role("water_return"),
            "district_supply": self._water_signal("heating_supply_c"),
            "district_wanted": self._water_signal("heating_supply_wanted_c"),
            "heating_pump": self._water_signal(PUMP_SIGNAL_FIELD),
            "before_heater": self.onewire.by_role("t2"),
            "frost_sensor": self._safe_number(fresh_sensor_value(state, "heating_coil_frost_temperature"), -50, 100),
            # The air before the coil (a 1-Wire T2; the unit's own T2 register repeats T2AH).
            "master": self.master.writes_allowed(),
            # The arbitrator has not decided yet (just after a start, or the bus is silent): no other master is
            # known to drive, so the Shelly's hold from a planned stop stays (1.14.0-beta.24).
            "master_pending": self.master.master == MasterArbitrator.UNKNOWN,
        }

    def _master_pending(self) -> bool:
        """No master decided yet (the start's observation, or a silent bus): HCP4 is not known to drive."""
        return self.master.master == MasterArbitrator.UNKNOWN

    def _effective_supply_percent(self, state: dict) -> float | None:
        """The supply fan's percent as the afterheat sees the air: the percent written, or while the unit's frost
        reduction holds the fan back, the lower percent its real speed corresponds to (1.14.0-beta.24).

        Live 2026-12-11 the Pi wrote 34 % while the supply ran at ~910 rpm (about 15 %): the coil model took
        the air for twice what passed, so every % of valve warmed the air about twice what it expected, and
        the law swung the air 22-26 °C every 5 min."""
        written = self._safe_number(self._first(state, "fan_supply_percent", "supply_fan_percent"), 0, 100)
        return unit_frost_signs.effective_supply_percent(written, state.get("unit_frost_protection") is True,
                                                         state.get("unit_frost_supply_percent"))

    # Controller values kept in the gateway state for the history (dashboard_server.HISTORY_FIELDS).
    # HAC1's level and the user's target in both modes; the Pi's decision (whole and
    # continuous target level) only while it steers, else None ("HAC1 styrer selv").
    # Per decision also which algorithm steered (code, None: HAC1 alone), what it wanted and
    # whether the safety layer overrode it (afterheat_control.OVERRIDE_*), for the comparison per algorithm.
    # afterheat_valve_percent (1.14.0-beta.8): the valve's real opening, the Shelly's (0.1 %) while it
    # drives, else HAC1's level x 10; afterheat_level stays HAC1's own level.
    HISTORY_KEYS = ("afterheat_level", "afterheat_level_target", "afterheat_level_wanted", "afterheat_target",
                    "afterheat_algorithm_code", "afterheat_algorithm_wanted", "afterheat_safety_override",
                    "afterheat_valve_percent")

    # Level, source, frost lock and the room values the controller steers by, for the history.
    # None is stored for what is not known; level_source_code counts into history_analysis.LEVEL_SOURCES.
    def _publish_history_values(self, snapshot: dict[str, object]) -> None:
        for key in self.HISTORY_KEYS:
            self.gateway_state[key] = snapshot.get(key)
        self._history_published_at = time.monotonic()
        self.gateway_state["afterheat_status_stale"] = False
        with self.engine.lock:
            external = dict(self.engine.external)
        source = snapshot.get("effective_source")
        self.gateway_state.update({
            "fan_level": snapshot.get("effective_level"),
            "level_source_code": (LEVEL_SOURCES.index(source) if source in LEVEL_SOURCES else
                                  None if source is None else len(LEVEL_SOURCES)),
            "frost_lock_active": 1 if snapshot.get("afterheat_frost_lock") is True else 0,
            "unit_power_w": self._unit_power(),
            "indoor_rh_average": external.get("indoor_rh_average"),
            "indoor_rh_lowest": external.get("indoor_rh_lowest"),
            "outdoor_rh": external.get("outdoor_rh"),
            "max_room_co2": external.get("max_room_co2"),
            # 1.13.0-beta.16: whether the dry-air protection is holding the level down, and the tier.
            "dry_limit_active": 1 if snapshot.get("dry_protection_active") or snapshot.get("dry_release_active") else 0,
            "dry_tier": snapshot.get("dry_tier"),
            # 1.14.0-beta.46: record I2C house differential pressure (Pa) and sensor temperature into history.
            "house_pressure_pa": self._compensated_house_pressure_snapshot().get("house_pressure_pa"),
            "house_pressure_temperature": self.house_pressure.snapshot().get("house_pressure_temperature"),
        })
        # Memory-only annotation. No extra polling, file I/O or actuator call.
        now = time.monotonic()
        pair = (self.gateway_state.get("fan_extract_percent"), self.gateway_state.get("fan_supply_percent"))
        if pair != self._history_fan_pair:
            self._history_fan_pair = pair
            self._history_fan_changed_at = now
        self.gateway_state["afterheat_context"] = afterheat_context(
            snapshot, pi_master=self.master.master == MasterArbitrator.PI,
            uptime=time.time() - self.engine.started_at,
            fan_changed=self._history_fan_changed_at is not None and now - self._history_fan_changed_at < 180)


    # HAC1 register 101 is only trusted while the master polls refresh it.
    AFTERHEAT_LEVEL_MAX_AGE_SECONDS = 30.0

    def _afterheat_valve(self) -> dict[str, object]:
        """HAC1's afterheat output (register 101, 0..10 = 0-10 V to the valve) and the opening in %.

        Each level is one volt, i.e. 10 % valve opening; None while the level is unknown or stale.
        """
        state = self.gateway_state
        level = state.get("hac1_output_level")
        stamp = state.get("hac1_output_level_monotonic")
        fresh = (
            isinstance(level, (int, float)) and not isinstance(level, bool)
            and isinstance(stamp, (int, float))
            and time.monotonic() - stamp <= self.AFTERHEAT_LEVEL_MAX_AGE_SECONDS)
        # While the Shelly drives the valve (afterheat_valve) its read-back opening is the valve's,
        # in 0.1 %; the level stays HAC1's own (it only shadows the opening then).
        shelly = self.engine.valve_percent(None, None)
        if not fresh:
            return {"actual_afterheat_level": None, "actual_afterheat_valve_percent": shelly}
        return {
            "actual_afterheat_level": level,
            "actual_afterheat_valve_percent": (
                shelly if shelly is not None else int(max(0, min(100, round(float(level) * 10))))),
        }

    MAX_MISSING_SENSORS = 8

    @classmethod
    def _missing_sensor_kinds(cls, raw: object) -> list[str]:
        """The optional ``missing_sensors`` list of a room, validated: known kinds only,
        no duplicates, at most MAX_MISSING_SENSORS items read. Anything else means "none"."""
        if not isinstance(raw, (list, tuple)):
            return []
        kinds: list[str] = []
        for item in list(raw)[:cls.MAX_MISSING_SENSORS]:
            if not isinstance(item, str) or len(item) > 16:
                continue
            kind = "pm25" if item == "pm2_5" else item
            if kind in room_setup.SENSOR_KINDS and kind not in kinds:
                kinds.append(kind)
        return [kind for kind in room_setup.SENSOR_KINDS if kind in kinds]

    @staticmethod
    def _missing_setup_rooms(setup: dict[str, dict[str, object]], sanitized: dict[str, dict[str, object]],
                             missing: dict[str, list[str]]) -> tuple[dict[str, list[str]], list[str]]:
        """Add set-up rooms with selected sensors that the HA message left out (HA sends no
        room whose selected sensors all lack data). Off and excluded rooms never count;
        a room without selected sensors is neutral."""
        result, absent = dict(missing), []
        for room in setup.values():
            if room.get("type") == "excluded" or room.get("enabled") is False:
                continue
            sensors = room.get("sensors") if isinstance(room.get("sensors"), dict) else {}
            selected = [kind for kind in room_setup.SENSOR_KINDS if sensors.get(kind)]
            name = str(room.get("name"))
            if selected and name not in sanitized:
                result[name] = selected
                absent.append(name)
        return result, sorted(absent)

    def _room_setup(self) -> dict[str, dict[str, object]]:
        """The rooms set up on the WebUI page "Rum", keyed by folded name."""
        return room_setup.by_name(self.config.data.get("room_setup") or [])

    def _with_room_overrides(self, rooms: dict[str, dict[str, object]]) -> dict[str, dict[str, object]]:
        """Room settings made in the WebUI win over what Home Assistant sends.

        The room setup (page "Rum") wins over the older per-room bathroom
        settings (``bathroom_rooms``), which still work for rooms not set up there.
        """
        overrides = self.config.data.get("bathroom_rooms") or {}
        setup = self._room_setup()
        result = {}
        for name, values in rooms.items():
            values = dict(values)
            mapped = setup.get(name.casefold())
            override = None if mapped else overrides.get(name)
            if override:
                if override.get("type", "auto") != "auto":
                    values["room_type"] = override["type"]
                for key in ("rh_setpoint", "rh_hysteresis", "max_level"):
                    if override.get(key) is not None:
                        values[key] = override[key]
                values["webui_override"] = True
            if mapped:
                values.update(room_setup.room_kind_flags(mapped))
                limits = {key: mapped[key] for key in ("rh_setpoint", "rh_hysteresis", "max_level") if mapped.get(key) is not None}
                values.update(limits)
                if limits:
                    values["webui_override"] = True
            result[name] = values
        return result

    def _room_now(self) -> float:
        # Only an isolated replay instance sets this. Live clocks are unchanged.
        value = getattr(self, "replay_time", None)
        return float(value) if value is not None else time.time()

    def _room_elapsed(self) -> float:
        if getattr(self, "replay_time", None) is not None:
            return max(0.0, self._room_now() - (self.smart_inputs_received_at or self._room_now()))
        if self.smart_inputs_received_monotonic is not None:
            return max(0.0, time.monotonic() - self.smart_inputs_received_monotonic)
        return max(0.0, self._room_now() - (self.smart_inputs_received_at or self._room_now()))

    def _room_quality(self):
        return quality_rooms(self.smart_rooms, self._room_elapsed(), online=self._smart_inputs_fresh())

    def _fresh_ha_rooms(self) -> dict[str, dict[str, object]]:
        if not self._smart_inputs_fresh():
            return {}
        return self._with_room_overrides(self._room_quality()[0])

    def control_observations(self) -> dict[str, object]:
        """A read-only memory copy; the dashboard recorder handles disk I/O."""
        local = self._local_state()
        with self.engine.lock:
            external = dict(self.engine.external)
        return {"rooms": age_observations(self.smart_rooms, self._room_elapsed()),
                "ha_online": self._smart_inputs_fresh(),
                "local": {key: local.get(key) for key in (
                    "humidity", "co2", "outdoor_temp", "extract_temp", "exhaust_temp", "hrc2_t5_temperature")},
                "external": external,
                "observed_level": self.config.data.get("effective_level"),
                "observed_source": self.config.data.get("effective_source")}


    def _source_room_names(self) -> set[str]:
        """HA rooms used as stove/outdoor sensors, never as indoor air quality."""
        names = set()
        for key in ("fireplace_auto_source", "outdoor_humidity_source", "duct_extract_source"):
            name = source_room(self._measuring_source(key) if key in self.MEASURING_SOURCE_TYPES
                               else self.config.data.get(key))
            if name:
                names.add(name)
        # Measuring rooms (stove, outdoor, extract) and excluded rooms from the room setup.
        setup = self._room_setup()
        for name in set(self.smart_rooms) | {str(room["name"]) for room in setup.values()}:
            room = setup.get(name.casefold())
            if room and room.get("type") not in room_setup.INDOOR_TYPES:
                names.add(name)
        return names

    def _t3_raw(self) -> float | None:
        """The unit's own T3 as it reads it (since 1.14.0-beta.32 never corrected)."""
        return self._safe_number(self._first(self._local_state(), "extract_temp_raw", "extract_temperature_raw"), -30, 60)

    def extract_duct_reading(self, now: float | None = None) -> tuple[float | None, float | None, str]:
        """The own extract duct sensor (role "extract_duct"): (raw value, age in s, status).

        The value is the driver's reading as it is: no correction is ever added.
        Status (extract_duct_sensor.sensor_status): ok, none, stale, range or disagree.
        """
        mono = time.monotonic() if now is None else now
        value, age = self.onewire.reading(extract_duct_sensor.ROLE, mono)
        return value, age, extract_duct_sensor.sensor_status(value, age, self._t3_raw())

    def extract_air_for(self, t3_raw: float | None, now: float | None = None) -> tuple[float | None, str]:
        """The extract temperature the Pi uses and sends in place of this raw T3 sample (1.14.0-beta.32).

        Called by the gateway for every T3 sample (Gateway.publish). Returns
        (the duct sensor's raw reading, status) while the sensor is healthy,
        else (None, status): the gateway then keeps the unit's raw T3. Status:
        see extract_duct_sensor.ExtractAirChooser. No correction is added.
        """
        mono = time.monotonic() if now is None else now
        value, age = self.onewire.reading(extract_duct_sensor.ROLE, mono)
        return self.extract_air_chooser.choose(
            mono, configured=self.onewire.has_role(extract_duct_sensor.ROLE), value=value, age=age, t3_raw=t3_raw)

    def extract_air_source(self) -> str:
        """Where the extract temperature in the state comes from: "onewire_extract_duct" or "t3"."""
        source = self.gateway_state.get("extract_air_source")
        return source if source in ("onewire_extract_duct", "t3") else "t3"

    def extract_air_measured(self) -> tuple[float | None, str | None]:
        """The extract air reaching the unit and its source ("onewire_extract_duct" or "t3").

        Since 1.14.0-beta.32 the gateway has already put the duct sensor in
        place of T3 where T3 enters, so this is simply the extract temperature.
        """
        t3 = self._safe_number(self._first(self._local_state(), "extract_temp", "extract_temperature"), -30, 60)
        return (t3, self.extract_air_source()) if t3 is not None else (None, None)

    def _extract_duct_status(self) -> dict[str, object]:
        """The own extract duct sensor, whether it is in use, and how far T3 is off (1.14.0-beta.31/32)."""
        value, age, status = self.extract_duct_reading()
        fresh = value is not None and age is not None and age <= extract_duct_sensor.STALE_S
        air_status = self.gateway_state.get("extract_air_status")
        if not isinstance(air_status, str):
            air_status = "not_configured" if not self.onewire.has_role(extract_duct_sensor.ROLE) else "missing"
        return {
            "extract_duct_onewire_temperature": round(float(value), 2) if fresh else None,
            "extract_duct_onewire_age_seconds": round(age, 1) if age is not None else None,
            "extract_duct_onewire_status": status,
            # ok: the duct sensor is the extract temperature; not_configured: no sensor, plain T3;
            # anything else: the Pi has fallen back to the unit's raw T3 (diagnostics alarm extract_duct_fallback).
            "extract_air_status": air_status,
            "extract_air_fallback": air_status not in ("ok", "not_configured"),
            **self.t3_offset_learner.status(),
        }

    def _observe_t3_offset(self, now: float | None = None) -> None:
        """Feed the T3 correction learning from the own duct sensor (calm running only)."""
        now = time.time() if now is None else now
        state = self._local_state()
        value, _, status = self.extract_duct_reading()
        extract_rpm = self._safe_number(self._first(state, "fan_extract_rpm", "extract_fan_rpm"), 0, 6000)
        extract_percent = self._first(state, "fan_extract_percent", "extract_fan_percent")
        stopped = (extract_rpm is not None and extract_rpm < 300) or extract_percent in (0, 0.0)
        # The unit's own frost protection holds the supply fan back and cools the core; the
        # afterheat's frost lock (water coil) does not touch the extract air and is not a reason.
        frost = self.gateway_state.get("unit_frost_protection") is True
        self.t3_offset_learner.observe(
            now,
            duct=value if status == "ok" else None,
            t3_raw=self._t3_raw(),
            bypass=self._first(state, "bypass_active") is True,
            standby=stopped or self.config.data.get("standby") is True,
            frost=frost,
            fireplace=self.config.data.get("fireplace") is True or self._first(state, "fireplace") is True,
            fans=(extract_percent, self._first(state, "fan_supply_percent", "supply_fan_percent")),
        )

    def _t3_suggestion_actions(self, patch: dict[str, object]) -> dict[str, object]:
        """"Brug forslag" (beta.31) is gone: since 1.14.0-beta.32 T3 is never corrected."""
        if not isinstance(patch, dict) or "duct_t3_offset_use_suggestion" not in patch:
            return patch
        patch = dict(patch)
        if patch.pop("duct_t3_offset_use_suggestion") is False:
            return patch
        raise ControllerError("T3 rettes ikke længere: kanalføleren bruges som udsugningstemperatur, og ellers anlæggets egen T3")

    def _extract_duct_loss(self) -> dict[str, float | None]:
        """How much the extract air cools on its way from the rooms to the unit.

        The rooms are an HA room chosen in duct_extract_source (the average of
        the rooms with an extract valve). The air at the unit is the extract
        temperature: the own extract duct sensor when it is healthy, else the
        unit's raw T3 (the gateway chooses where T3 comes in, 1.14.0-beta.32).
        The share is the loss divided by the difference between the rooms and
        the loft, so it does not change with the weather: a leak or a poorly
        insulated duct shows as a steady share. duct_rooms_offset_k corrects
        the room sensors, here only. Neither extract value is corrected.
        """
        rooms = self._source_value(self._measuring_source("duct_extract_source"), "temperature")
        t3, source = self.extract_air_measured()
        if rooms is not None:
            rooms = round(rooms + float(self.config.data.get("duct_rooms_offset_k") or 0.0), 2)
        loft = self.onewire.by_role("attic")
        loss = round(rooms - t3, 2) if rooms is not None and t3 is not None else None
        span = rooms - loft if rooms is not None and isinstance(loft, (int, float)) else None
        share = round(loss / span * 100, 1) if loss is not None and span is not None and span >= 3 else None
        return {"extract_rooms_temperature": rooms, "extract_duct_loss_k": loss, "extract_duct_loss_percent": share,
                "extract_air_temperature": t3, "extract_air_temperature_source": source}

    # The room type on the page Rum that stands in for a measuring source whose
    # named room has gone (e.g. renamed or removed and added again).
    MEASURING_SOURCE_TYPES = {"fireplace_auto_source": "source", "duct_extract_source": "extract"}

    def _measuring_source(self, key: str) -> str:
        """The stove/extract source setting, resolved to a room that exists.

        A named room that is neither set up on the page Rum nor sent by HA is
        replaced by the one enabled room of the matching type, if there is
        exactly one; otherwise the setting is returned as it is (no value).
        """
        source = str(self.config.data.get(key) or "")
        name = source_room(source)
        if not name:
            return source
        setup = self._room_setup()
        if name.casefold() in setup or name in self.smart_rooms:
            return source
        wanted = self.MEASURING_SOURCE_TYPES.get(key)
        matches = [room for room in setup.values() if room.get("type") == wanted and room.get("enabled", True)]
        return f"room:{matches[0]['name']}" if len(matches) == 1 else source

    def measuring_source_status(self, key: str) -> str:
        """none (not chosen), missing (the room does not exist), no_data or ok."""
        source = self._measuring_source(key)
        name = source_room(source)
        if not name:
            return "none"
        if name.casefold() not in self._room_setup() and name not in self.smart_rooms:
            return "missing"
        return "ok" if self._source_value(source, "temperature") is not None else "no_data"

    def _source_value(self, source: object, kind: str) -> float | None:
        name = source_room(source)
        if not name:
            return None
        value = self._fresh_ha_rooms().get(name, {}).get(kind)
        return float(value) if isinstance(value, (int, float)) else None

    def weather_snapshot(self) -> dict[str, object] | None:
        weather = self.weather
        until = self.weather_until
        if not isinstance(weather, dict) or not until or time.time() >= until:
            return None
        age = self.gateway_state.get("bus_last_frame_age")
        fresh = self.gateway_state.get("bus_traffic") is True and isinstance(age, (int, float)) and not isinstance(age, bool) and 0 <= age <= 5
        t1 = self._first(self._local_state(), "outdoor_temp", "outdoor_temperature") if fresh else None
        humidity, reason = humidity_at_t1(weather, t1)
        return {**weather, "humidity_at_t1": humidity, "humidity_reason": reason,
                "remaining_seconds": max(0, int(until - time.time()))}

    def _outdoor_humidity(self) -> float | None:
        source = self.config.data.get("outdoor_humidity_source")
        if source == "weather":
            weather = self.weather_snapshot()
            return weather.get("humidity_at_t1") if weather else None
        return self._source_value(source, "humidity")

    def _dry_outdoor_air(self) -> tuple[float | None, float | None, str | None]:
        """Outdoor temperature, RH and their source for the dynamic dry-air protection.

        First the outdoor HA room (the "Udeluft" room: room kind outdoor, or the
        room chosen as outdoor humidity source) when it has a fresh temperature
        and humidity; else the unit's T1 with the HA weather humidity at T1.
        The pair always comes from one place, so the absolute humidity is right.
        None when neither is fresh: the protection is then off.
        """
        chosen = source_room(self.config.data.get("outdoor_humidity_source"))
        for name, values in self._fresh_ha_rooms().items():
            if values.get("room_kind") != "outdoor" and name != chosen:
                continue
            temperature, humidity = values.get("temperature"), values.get("humidity")
            if (isinstance(temperature, (int, float)) and not isinstance(temperature, bool)
                    and not values.get("temperature_stale")
                    and isinstance(humidity, (int, float)) and not isinstance(humidity, bool)
                    and 0 < humidity <= 100):
                return float(temperature), float(humidity), "udeluft"
        weather = self.weather_snapshot()
        t1 = self.engine.measurements.get("outdoor")
        humidity = weather.get("humidity_at_t1") if weather else None
        if (isinstance(t1, (int, float)) and not isinstance(t1, bool)
                and isinstance(humidity, (int, float)) and not isinstance(humidity, bool) and 0 < humidity <= 100):
            return float(t1), float(humidity), "t1_weather"
        return None, None, None

    def _ha_room_average_temperature(self) -> float | None:
        """Average of the enabled HA rooms with a temperature.

        Bathrooms are left out (showers skew them) and so are rooms chosen
        as stove or outdoor sensors. Works with whatever rooms the owner of
        the installation has added in the Home Assistant integration.
        """
        excluded = self._source_room_names()
        temperatures = [
            float(values["temperature"])
            for name, values in self._fresh_ha_rooms().items()
            if name not in excluded and values.get("enabled", True)
            and not self._is_bathroom(name, values)
            and isinstance(values.get("temperature"), (int, float))
        ]
        return round(sum(temperatures) / len(temperatures), 2) if temperatures else None

    def _afterheat_room_temperature(self, t5: object, t3: float | None) -> tuple[float | None, str | None]:
        """Room temperature for the afterheat and the source it came from."""
        source = str(self.config.data.get("afterheat_room_source") or "auto")
        if source == "auto":
            comfort, _count = self._comfort_rooms_temperature()
            if comfort is not None:
                return comfort, "rooms"
            average = self._ha_room_average_temperature()
            return (average, "ha_average") if average is not None else (t3, "t3" if t3 is not None else None)
        if source == "rooms":
            return self._comfort_rooms_temperature()[0], "rooms"
        if source == "t3":
            return t3, "t3"
        if source == "t5":
            return self._safe_number(t5, -30, 60), "t5"
        if source == "ha_average":
            return self._ha_room_average_temperature(), "ha_average"
        return self._source_value(source, "temperature"), source

    def _comfort_rooms_temperature(self) -> tuple[float | None, int]:
        """Average temperature of the living rooms that steer the ventilation, and how many there are.

        Rooms set up on the Pi count when they are normal rooms, bedrooms or
        kitchens with control on (not bathrooms, measuring or excluded rooms).
        Rooms HA sends without a setup count unless they are bathrooms. A
        temperature HA has not had a report for in three hours is skipped.
        With ``afterheat_room_weighted`` the rooms are weighted by priority.
        """
        weighted = self.config.data.get("afterheat_room_weighted") is True
        excluded = self._source_room_names()
        total = weights = 0.0
        count = 0
        for name, values in self._fresh_ha_rooms().items():
            if name in excluded or not values.get("enabled", True) or not values.get("control", True):
                continue
            kind = values.get("room_kind")
            if kind is None and self._is_bathroom(name, values):
                continue
            if kind is not None and kind not in room_setup.COMFORT_TYPES:
                continue
            temperature = values.get("temperature")
            if isinstance(temperature, bool) or not isinstance(temperature, (int, float)) or values.get("temperature_stale"):
                continue
            weight = PRIORITY_WEIGHTS.get(str(values.get("priority", "auto")), 1.0) if weighted else 1.0
            total += float(temperature) * weight
            weights += weight
            count += 1
        return (round(total / weights, 2), count) if weights else (None, 0)

    def _outdoor_room_temperature(self) -> float | None:
        """The temperature of the outdoor room on the page Rum (e.g. Udeluft with the house's own sensor)."""
        for values in self._fresh_ha_rooms().values():
            temperature = values.get("temperature")
            if (values.get("room_kind") == "outdoor" and isinstance(temperature, (int, float))
                    and not isinstance(temperature, bool) and not values.get("temperature_stale")):
                return float(temperature)
        return None

    def _water_signal(self, key: str) -> float | bool | None:
        """The district-heating unit's value from Home Assistant, None when older than DISTRICT_FRESH_S."""
        entry = self.water_signals.get(key)
        if entry is None:
            return None
        value, at = entry
        return value if 0.0 <= time.time() - at <= DISTRICT_FRESH_S else None

    def _climate_signal(self, key: str):
        until = self.climate_signals_until.get(key)
        return self.climate_signals.get(key) if until is not None and time.time() <= until else None

    def _humidity_rooms(self) -> list[dict]:
        """The HA rooms the indoor humidity is taken from (see _indoor_room_humidity).

        Bathrooms (showers), rooms with control off (e.g. an unheated garage)
        and rooms chosen as stove or outdoor sensors are left out.
        """
        excluded = self._source_room_names()
        return [
            values
            for name, values in self._fresh_ha_rooms().items()
            if name not in excluded and values.get("enabled", True) and values.get("control", True)
            and not self._is_bathroom(name, values)
            and isinstance(values.get("humidity"), (int, float)) and 0 < values["humidity"] <= 100
        ]

    def _indoor_room_temperature(self) -> float | None:
        """Average temperature of the rooms the indoor RH comes from, for its absolute humidity."""
        temperatures = [float(values["temperature"]) for values in self._humidity_rooms()
                        if isinstance(values.get("temperature"), (int, float))
                        and not isinstance(values.get("temperature"), bool)]
        return round(sum(temperatures) / len(temperatures), 2) if temperatures else None

    def _indoor_room_humidity(self) -> dict[str, float | None]:
        """Average, lowest and highest RH of the HA rooms, for dry-air and peak-price checks."""
        values = [float(values["humidity"]) for values in self._humidity_rooms()]
        if not values:
            return {"indoor_rh_average": None, "indoor_rh_lowest": None, "max_room_rh": None}
        return {
            "indoor_rh_average": round(sum(values) / len(values), 1),
            "indoor_rh_lowest": min(values),
            "max_room_rh": max(values),
        }

    def _max_room_co2(self) -> float | None:
        values = [co2 for _name, co2, _limit in self._room_co2_values()]
        return max(values) if values else None

    @staticmethod
    def _room_co2_limit(values: dict[str, object]) -> float | None:
        """The room's own CO2 limit from the page Rum, or None for the house's co2_setpoint."""
        limit = values.get("co2_limit")
        if isinstance(limit, bool) or not isinstance(limit, (int, float)):
            return None
        return float(limit)

    def _room_co2_values(self) -> list[tuple[str, float, float | None]]:
        """(room, CO2, own limit or None) for the controlling HA rooms with fresh CO2."""
        excluded = self._source_room_names()
        return [
            (name, float(values["co2"]), self._room_co2_limit(values))
            for name, values in self._fresh_ha_rooms().items()
            if name not in excluded and values.get("enabled", True) and values.get("control", True)
            and isinstance(values.get("co2"), (int, float)) and not isinstance(values.get("co2"), bool)
        ]

    def _room_co2_signals(self) -> dict[str, object]:
        """The room CO2 the dry-air protection and winter mode compare with the house setpoint.

        A room with its own CO2 limit counts as its CO2 minus (limit - house
        setpoint): Køkken at 1250 with limit 1200 and the house at 800 counts as
        850. So every house threshold (setpoint, setpoint - hysteresis, the
        dry-air CO2 release 1200 / restart 1100, the release steps) moves up by
        the same 400 ppm for that room only. Rooms without a limit are unchanged.
        The room, its CO2 and its limit are passed on for the reason texts when
        the highest room has a limit of its own.
        """
        setpoint = float(self.config.data["co2_setpoint"])
        home = self._unit_sensor_room()
        unit_limit = self._room_co2_limit(home) if home else None
        # The unit's own CO2 sensor sits in this room: its limit applies to that sensor too.
        unit = {"unit_co2_room": str(home["name"]) if unit_limit is not None else None,
                "unit_co2_room_limit": unit_limit}
        best: tuple[float, str, float, float | None] | None = None
        for name, co2, limit in self._room_co2_values():
            effective = co2 - (limit - setpoint) if limit is not None else co2
            if best is None or effective > best[0]:
                best = (effective, name, co2, limit)
        if best is None:
            return {**unit, "max_room_co2_effective": None, "max_room_co2_room": None,
                    "max_room_co2_room_value": None, "max_room_co2_room_limit": None}
        effective, name, co2, limit = best
        own = limit is not None
        return {**unit, "max_room_co2_effective": round(effective, 1), "max_room_co2_room": name if own else None,
                "max_room_co2_room_value": co2 if own else None, "max_room_co2_room_limit": limit}

    def external_signals(self, payload: dict[str, object]) -> dict[str, object]:
        """Leased external switches from Home Assistant (e.g. fireplace)."""
        try:
            valid_for = int(payload.get("valid_for_s", 300))
        except (TypeError, ValueError) as error:
            raise ControllerError("valid_for_s skal være et heltal") from error
        if not 30 <= valid_for <= 900:
            raise ControllerError("valid_for_s skal være 30..900 sekunder")
        # The heating supply is checked before anything is applied: a bad value refuses the whole
        # payload instead of leaving the fields before it changed and those after it not.
        water_update: dict[str, float | None] = {}
        for field in WATER_SIGNAL_FIELDS:
            if field in payload:
                value = None if payload[field] is None else self._safe_number(payload[field], -20, 95)
                if payload[field] is not None and value is None:
                    raise ControllerError(f"{field} skal være et tal mellem -20 og 95")
                water_update[field] = value
        if PUMP_SIGNAL_FIELD in payload:
            if payload[PUMP_SIGNAL_FIELD] is not None and not isinstance(payload[PUMP_SIGNAL_FIELD], bool):
                raise ControllerError(f"{PUMP_SIGNAL_FIELD} skal være true, false eller null")
            water_update[PUMP_SIGNAL_FIELD] = payload[PUMP_SIGNAL_FIELD]
        if "weather" in payload:
            try:
                self.weather = validate_weather(payload["weather"]) if payload["weather"] is not None else None
            except ValueError as error:
                raise ControllerError(str(error)) from error
            self.weather_until = time.time() + valid_for if self.weather else None
        if "unit_power_w" in payload:
            power = self._safe_number(payload["unit_power_w"], 0, 5000)
            if power is None:
                raise ControllerError("unit_power_w skal være et tal mellem 0 og 5000")
            self.unit_power_w = round(power, 1)
            self.unit_power_until = time.time() + valid_for
        energy_fields = {
            "unit_energy_measured_today_kwh": (0, 10000),
            "electricity_price_dkk_kwh": (0, 100),
            "heat_price_dkk_kwh": (0, 100),
        }
        energy_update: dict[str, float] = {}
        for field, (minimum, maximum) in energy_fields.items():
            if field in payload:
                value = self._safe_number(payload[field], minimum, maximum)
                if value is None:
                    raise ControllerError(f"{field} skal være et tal mellem {minimum} og {maximum}")
                energy_update[field] = value
        if energy_update:
            self.energy_signals.update(energy_update)
            self.energy_signals_until = time.time() + valid_for
            if "electricity_price_dkk_kwh" in energy_update:
                with self.engine.lock:
                    self.engine.external["electricity_price_dkk_kwh"] = energy_update["electricity_price_dkk_kwh"]
        # The district-heating unit's heating supply (measured and wanted) for the afterheat's water side
        # (1.14.0-beta.20, afterheat_water): fresh only DISTRICT_FRESH_S after it came, whatever valid_for_s says.
        for field, value in water_update.items():
            if value is None:
                self.water_signals.pop(field, None)
            else:
                self.water_signals[field] = (value if isinstance(value, bool) else round(value, 2), time.time())
        climate_fields = {"forecast_high_c": (-40, 60), "today_high_c": (-40, 60)}
        for field, (minimum, maximum) in climate_fields.items():
            if field in payload:
                if payload[field] is None:
                    self.climate_signals.pop(field, None)
                    continue
                value = self._safe_number(payload[field], minimum, maximum)
                if value is None:
                    raise ControllerError(f"{field} skal være et tal mellem {minimum} og {maximum}")
                self.climate_signals[field] = round(value, 1)
                self.climate_signals_until[field] = time.time() + valid_for
        if "fireplace" not in payload:
            return self.snapshot()
        if not isinstance(payload["fireplace"], bool):
            raise ControllerError("fireplace skal være boolean")
        self.fireplace_signal = payload["fireplace"]
        self.fireplace_signal_until = time.time() + valid_for
        self._update_fireplace_auto()
        if self.hardware_writes_allowed():
            self.apply_once()
        return self.snapshot()

    def _air_source_status(self, sensors: list, before: float | None, t2ah: object) -> dict[str, object]:
        """The own after-coil sensor, which reading steers and why, and a suggested sensor (afterheat_air_source)."""
        own, own_age = self.onewire.reading("after_coil")
        choice = self.air_choice
        setting = self.config.data.get("afterheat_air_source") or "hac1"
        assigned = any(isinstance(s, dict) and s.get("role") == "after_coil" for s in sensors or [])
        return {
            "afterheat_after_onewire_temperature": own if own_age is not None and own_age <= 60.0 else None,
            "afterheat_after_onewire_age_seconds": round(own_age, 1) if own_age is not None else None,
            "afterheat_after_onewire_assigned": assigned,
            "afterheat_air_source": setting,
            "afterheat_air_source_active": choice.active if choice is not None else "hac1",
            "afterheat_air_source_reason": choice.reason if choice is not None and setting == "onewire" else None,
            "afterheat_air_source_fallbacks": self.air_source.fallbacks,
            # Offered in the WebUI, never assigned by itself.
            "onewire_after_coil_suggestion": None if assigned else suggest_after_coil(sensors, before, t2ah),
        }

    def supply_air_display(self, now: float | None = None) -> tuple[float | None, str | None]:
        """The air after the afterheat coil as shown everywhere and fed to the unit as T2 (1.14.0-beta.18).

        With ``afterheat_air_source`` = "onewire" it is the own 1-Wire sensor (role
        "after_coil") as long as it measured within ONEWIRE_STALE_S, reads a possible
        value and the selector has not fallen back; the same choice the control makes,
        but without the short bridge to T2AH on a late 1-Wire round, so the shown value
        does not flicker. Otherwise HAC1's (spike-filtered) T2AH. Returns (value, source):
        "onewire_after_coil", "hac1_t2ah" or "hac1_t2ah_fallback" (onewire chosen, T2AH used).
        """
        mono = time.monotonic() if now is None else now
        t2ah = self._safe_number(fresh_sensor_value(self.gateway_state, "heating_coil_after_temperature"), -35, 100)
        if self.config.data.get("afterheat_air_source") != "onewire":
            return (t2ah, "hac1_t2ah") if t2ah is not None else (None, None)
        if not self.air_source.fallen_back:
            own, age = self.onewire.reading("after_coil", mono)
            if (own is not None and age is not None and age <= ONEWIRE_STALE_S
                    and AIR_RANGE_C[0] <= own <= AIR_RANGE_C[1]):
                return float(own), "onewire_after_coil"
        return (t2ah, "hac1_t2ah_fallback") if t2ah is not None else (None, None)

    def _profile_supply_range(self) -> tuple[int, int]:
        """Supply percent of the lowest and the highest fan step in use."""
        top = self.config.max_level()
        supplies = []
        for level, profile in (self.config.data.get("profiles") or {}).items():
            try:
                if 1 <= int(level) <= top:
                    supplies.append(int(profile["supply"]))
            except (TypeError, ValueError, KeyError):
                continue
        return (min(supplies), max(supplies)) if supplies else (30, 70)

    def _update_overpressure(self, now: float | None = None) -> dict[str, object]:
        """Controlled overpressure (overpressure.py): the supply wish inside the fireplace pattern.

        Runs every tick before anything is written (under apply_lock). The engine sends the
        wish (fireplace_supply_wish) with the fireplace in apply(); None = the fireplace's own.
        """
        now = time.monotonic() if now is None else now
        d = self.config.data
        state = self.gateway_state
        flags = self.engine.last_flags
        low, high = self._profile_supply_range()
        fireplace_running = state.get("fireplace_gateway") == "ON"
        base = state.get("fireplace_base_supply_percent") if fireplace_running else None
        supply_air = self._fireplace_supply_temperature()
        try:
            inputs = OverpressureInputs(
                enabled=d.get("overpressure_enabled") is True,
                target_pa=float(d.get("overpressure_target_pa", 3.0)),
                max_minutes=int(d.get("overpressure_max_minutes", 30)),
                fireplace=d.get("fireplace") is True,
                pressure_pa=self._compensated_house_pressure_snapshot().get("house_pressure_10s_pa"),
                base_supply=int(base) if isinstance(base, (int, float)) and not isinstance(base, bool) else None,
                min_supply=low, max_supply=high,
                writes_allowed=self.master.writes_allowed(),
                standby=flags.get("standby_active") is True,
                bonfire=flags.get("bonfire_active") is True,
                frost=self.engine.frost_lock_active or state.get("unit_frost_protection") is True,
                cold_supply=supply_air is not None and supply_air < FIREPLACE_COLD_SUPPLY_C + 1.0,
                supported=(getattr(self.engine.hardware, "set_fireplace_supply", None) is not None
                           and state.get("gateway_mode") != "mk2_controller"),
            )
            result = self.overpressure.update(now, inputs)
        except Exception as error:  # noqa: BLE001 - the overpressure must never stop the controller
            LOG.warning("Overpressure control failed: %s", error)
            self.overpressure.reset()
            result = self.overpressure._result("error", "Fejl i styret overtryk. Pejsefunktionen kører som normalt.")
        self.engine.fireplace_supply_wish = result.get("overpressure_supply_wish")  # type: ignore[assignment]
        self.overpressure_view = result
        return result

    def _pressure_trend_snapshot(self, force: bool = False) -> dict[str, object]:
        """Cached 14-day quiet-operation house-pressure drift check (refreshed every 5 min)."""
        now = time.time()
        cached = self._pressure_trend_cache
        if not force and cached is not None and now - cached[0] < 300.0:
            return dict(cached[1])
        provider = self.history_rows_provider
        baseline = self.config.data.get("pressure_baseline_pa")
        if provider is None:
            result = analyze_pressure_drift([], baseline_pa=baseline, now=now)
        else:
            try:
                rows = provider(LOOKBACK_SECONDS, PRESSURE_TREND_FIELDS)
                result = analyze_pressure_drift(rows, baseline_pa=baseline, now=now)
            except Exception as error:  # noqa: BLE001
                LOG.debug("Pressure trend calculation skipped: %s", error)
                result = analyze_pressure_drift([], baseline_pa=baseline, now=now)
        self._pressure_trend_cache = (now, result)
        return dict(result)

    def _pressure_compensation_inputs(self) -> tuple[float | None, float | None, float, float]:
        """(indoor_c, outdoor_c, stack_height_m, zero_offset_pa) for house pressure compensation."""
        d = self.config.data
        height_m = float(d.get("house_pressure_stack_height_m") or 0.0)
        zero_offset = float(d.get("house_pressure_zero_offset_pa") or 0.0)
        ext = self.engine.external
        local = self._local_state()
        indoor_c = None
        for candidate in (
            ext.get("afterheat_room_temperature"),
            ext.get("rooms_temperature"),
            ext.get("indoor_temperature_average"),
            ext.get("extract_temp"),
            self._first(local, "extract_temp", "extract_temperature"),
        ):
            indoor_c = self._safe_number(candidate, -10, 50)
            if indoor_c is not None:
                break
        outdoor_c = None
        for candidate in (
            ext.get("outdoor_temperature"),
            self._first(local, "outdoor_temp", "outdoor_temperature"),
            ext.get("attic_temperature"),
            self.onewire.by_role("attic"),
        ):
            outdoor_c = self._safe_number(candidate, -50, 60)
            if outdoor_c is not None:
                break
        return indoor_c, outdoor_c, height_m, zero_offset

    def _compensated_house_pressure_snapshot(self) -> dict[str, object]:
        """Raw I2C snapshot adjusted for ceiling stack effect and optional static zero offset."""
        raw = self.house_pressure.snapshot()
        indoor_c, outdoor_c, height_m, zero_offset = self._pressure_compensation_inputs()
        return apply_pressure_compensation(
            raw,
            indoor_temp_c=indoor_c,
            outdoor_temp_c=outdoor_c,
            stack_height_m=height_m,
            zero_offset_pa=zero_offset,
        )

    def _house_pressure_snapshot(self) -> dict[str, object]:
        """The pressure meter's values, filter drift watch and the controlled overpressure's status."""
        view = {key: value for key, value in self.overpressure_view.items() if key != "overpressure_supply_wish"}
        if not view:
            view = {"overpressure_active": False, "overpressure_status": "off", "overpressure_text": "Slået fra.",
                    "overpressure_supply_percent": None, "overpressure_remaining_seconds": None}
        snap = self._compensated_house_pressure_snapshot()
        trend = self._pressure_trend_snapshot() if snap.get("house_pressure_status") in ("ok", "lost") or snap.get("house_pressure_pa") is not None else {}
        return {**snap, **view, **trend}

    def _fireplace_signal_active(self, now: float) -> bool:
        if self.fireplace_signal_until is None or now > self.fireplace_signal_until:
            self.fireplace_signal = None
            self.fireplace_signal_until = None
            return False
        return self.fireplace_signal is True

    def _fireplace_supply_temperature(self) -> float | None:
        """The air going into the rooms: after the afterheat coil, else before it (1-Wire T2), else T1."""
        for value in (self.supply_air_display()[0],
                      self.onewire.by_role("t2"),
                      self._first(self._local_state(), "outdoor_temp", "outdoor_temperature")):
            number = self._safe_number(value, -40, 60)
            if number is not None:
                return number
        return None

    def _fireplace_cold_guard(self, now: float) -> bool:
        """True when fireplace mode must stop or wait because the supply air is too cold."""
        d = self.config.data
        if not d.get("fireplace_cold_guard_enabled"):
            self.fireplace_cold_since, self.fireplace_cold_stopped = None, False
            return False
        supply = self._fireplace_supply_temperature()
        if supply is None or supply >= FIREPLACE_COLD_SUPPLY_C + (1.0 if self.fireplace_cold_stopped else 0.0):
            self.fireplace_cold_since, self.fireplace_cold_stopped = None, False
            return False
        if not d.get("fireplace"):
            # Only measured while it runs; after a stop the automatic start waits
            # until the supply air is 1 K above the limit again.
            self.fireplace_cold_since = None
            return self.fireplace_cold_stopped
        if self.fireplace_cold_since is None:
            self.fireplace_cold_since = now
        if now - self.fireplace_cold_since < FIREPLACE_COLD_SECONDS:
            return self.fireplace_cold_stopped
        self.fireplace_cold_stopped = True
        self.fireplace_cold_since = None
        with self.config.lock:
            d["fireplace"] = False
            d["fireplace_until"] = None
            d["fireplace_duration_minutes"] = 0
            self.config.save()
        LOG.warning("Fireplace mode stopped: supply air %.1f °C below %.0f °C for %d min",
                    supply, FIREPLACE_COLD_SUPPLY_C, FIREPLACE_COLD_SECONDS // 60)
        return True

    def _update_fireplace_auto(self, now: float | None = None) -> None:
        """Hold the unit's fireplace mode while the stove is hot or the switch is on."""
        now = time.time() if now is None else now
        d = self.config.data
        cold = self._fireplace_cold_guard(now)
        if not d.get("fireplace_auto_enabled"):
            if self.fireplace_auto_active:
                self._release_fireplace_auto(now)
            self.fireplace_auto_reason = "disabled"
            self.fireplace_auto_blocked = False
            self.fireplace_auto_by_temperature = False
            return
        stove = self.engine.external.get("stove_temperature")
        if stove is None:
            self.fireplace_auto_by_temperature = False
        elif self.fireplace_auto_by_temperature:
            self.fireplace_auto_by_temperature = stove > float(d["fireplace_auto_off_temp"])
        else:
            self.fireplace_auto_by_temperature = stove >= float(d["fireplace_auto_on_temp"])
        signal = self._fireplace_signal_active(now)
        demand = signal or self.fireplace_auto_by_temperature
        if not demand:
            if self.fireplace_auto_active:
                self._release_fireplace_auto(now)
            self.fireplace_auto_blocked = False
            status = self.measuring_source_status("fireplace_auto_source")
            self.fireplace_auto_reason = ("source_missing" if status == "missing" and stove is None
                                          else "waiting" if stove is not None or status == "none" else "no_stove_temperature")
            return
        if self.fireplace_auto_blocked:
            self.fireplace_auto_reason = "blocked_until_clear"
            return
        standby_until = d.get("standby_until")
        if d.get("standby") is True and (standby_until is None or float(standby_until) > now):
            # Pause auto-fireplace during standby so it does not trigger fireplace=True and backoff.
            self._release_fireplace_auto(now)
            self.fireplace_auto_reason = "standby"
            return
        if cold:
            if self.fireplace_auto_active:
                self._release_fireplace_auto(now)
            self.fireplace_auto_reason = "cold_supply"
            return
        if not self.fireplace_auto_active:
            self.fireplace_auto_active = True
            self.fireplace_auto_started_at = now
        if now - (self.fireplace_auto_started_at or now) >= int(d["fireplace_max_hours"]) * 3600:
            self.fireplace_auto_blocked = True
            self.fireplace_auto_active = False
            self.fireplace_auto_reason = "max_duration"
            return
        afterrun = max(60, int(d["fireplace_afterrun_minutes"]) * 60)
        with self.config.lock:
            if d.get("bypass") == "on":
                d["bypass"] = "off"
            started = not d.get("fireplace")
            d["fireplace"] = True
            d["fireplace_until"] = now + afterrun
            d["fireplace_duration_minutes"] = 15
            d["quick_boost_until"] = None
            d["quick_boost_minutes"] = 0
            d["cool_boost_until"] = None
            d["cool_boost_minutes"] = 0
            d["bonfire_until"] = None
            d["bonfire_minutes"] = 0
            if started:
                self.config.save()
        self.fireplace_auto_reason = "switch" if signal else "stove_temperature"

    def _release_fireplace_auto(self, now: float) -> None:
        """Demand gone: the afterrun already set in fireplace_until runs out by itself."""
        self.fireplace_auto_active = False
        self.fireplace_auto_started_at = None

    @staticmethod
    def _safe_number(value, low: float, high: float):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if low <= number <= high else None

    @staticmethod
    def _bool(value, default: bool = True) -> bool:
        if isinstance(value, bool):
            return value
        if value is None:
            return default
        return str(value).strip().lower() not in {"0", "false", "off", "no"}

    def _smart_inputs_fresh(self, now: float | None = None) -> bool:
        if self.smart_inputs_received_at is None:
            return False
        now = self._room_now() if now is None else now
        return now - self.smart_inputs_received_at <= self.smart_inputs_valid_for + HA_LEASE_GRACE_SECONDS

    def _expire_smart_lease(self, now: float | None = None) -> None:
        """Force Local Auto fallback as soon as the HA room lease expires."""
        if self.config.data.get("mode") != "smart_auto" or self._smart_inputs_fresh(now):
            return
        with self.config.lock:
            self.config.data["ha_last_seen"] = None

    def _unit_sensor_room(self) -> dict[str, object] | None:
        """The set-up room the unit's own sensor sits in (page Rum), if any."""
        return next((room for room in self._room_setup().values()
                     if room.get("unit_sensor") and room.get("type") in room_setup.INDOOR_TYPES
                     and room.get("enabled", True)), None)

    def _room_rh_snapshot(self) -> dict[str, list[tuple[float, float]]]:
        """A copy of the room RH history, safe to iterate while new readings arrive."""
        lock = getattr(self, "_room_rh_lock", None) or contextlib.nullcontext()
        with lock:
            return {name: list(history) for name, history in self._room_rh_history.items()}

    def _rooms_with_unit_sensors(self) -> dict[str, dict[str, object]]:
        """Combine HA rooms with the unit's own local indoor sensors."""
        combined = self._fresh_ha_rooms()
        local: dict[str, object] = {
            "enabled": True,
            "control": True,
            "priority": "auto",
            "source": "unit",
        }
        co2 = self._safe_number(self._first(self._local_state(), "co2"), 250, 10000)
        # The unit's own RH sensor reads far too low (about 13-15 % against 35-50 % in the
        # rooms): only a plausible value may fill in for a room without its own.
        rh = self._safe_number(
            self._first(self._local_state(), "humidity", "relative_humidity"), 20, 100
        )
        temp = self._safe_number(
            self._first(
                self._local_state(),
                "room_temp",
                "hrc2_t5_temperature",
                "room_temperature",
                "extract_temp",
            ),
            5,  # a missing HRC2 reports 0 C, which is no room value
            40,
        )
        if co2 is not None:
            local["co2"] = round(co2, 0)
        if rh is not None:
            local["humidity"] = round(rh, 2)
        if temp is not None:
            local["temperature"] = round(temp, 2)
        if not any(key in local for key in ("co2", "humidity", "temperature")):
            return combined
        # The room the unit's own sensor sits in (page "Rum"): its HA sensors win,
        # the unit fills in what HA does not measure there.
        home = self._unit_sensor_room()
        if home is None:
            combined["HCH5 / lokale sensorer"] = local
            return combined
        name = next((key for key in combined if key.casefold() == str(home["name"]).casefold()), str(home["name"]))
        values = dict(combined.get(name) or {**room_setup.room_kind_flags(home), "source": "unit"})
        for key in ("co2", "humidity", "temperature"):
            if key in local and not isinstance(values.get(key), (int, float)):
                values[key] = local[key]
        values["unit_sensor"] = True
        combined[name] = values
        return combined

    @classmethod
    def _measurement(cls, values: dict, key: str, low: float, high: float):
        if key not in values or values[key] is None:
            return None
        number = cls._safe_number(values[key], low, high)
        if number is None:
            raise ControllerError(f"{key} skal være et tal mellem {low:g} og {high:g}")
        return number

    def room_inputs(self, payload: dict[str, object]) -> dict[str, object]:
        """Accept leased room measurements and metadata from Home Assistant."""
        rooms = payload.get("rooms")
        if not isinstance(rooms, dict):
            raise ControllerError("rooms skal være et objekt")
        if len(rooms) > 32:
            raise ControllerError("Højst 32 rum understøttes")
        source = payload.get("source", "home_assistant")
        if not isinstance(source, str) or not source.strip() or len(source) > 64:
            raise ControllerError("source skal være en kort tekst")
        try:
            valid_for = int(payload.get("valid_for_s", 180))
        except (TypeError, ValueError) as error:
            raise ControllerError("valid_for_s skal være et heltal") from error
        if not 30 <= valid_for <= 900:
            raise ControllerError("valid_for_s skal være 30..900 sekunder")

        now = time.time()
        setup = self._room_setup()
        sanitized: dict[str, dict[str, object]] = {}
        missing: dict[str, list[str]] = {}
        for raw_name, raw_values in rooms.items():
            if not isinstance(raw_values, dict):
                raise ControllerError(f"Rum {raw_name!s} skal være et objekt")
            name = str(raw_name).strip()[:64]
            if not name:
                raise ControllerError("Rumnavne må ikke være tomme")
            mapped = setup.get(name.casefold())
            if mapped is not None:
                # The room setup on the Pi decides; an excluded or switched-off
                # room (e.g. a garage without ventilation) is ignored everywhere.
                if mapped.get("type") == "excluded" or mapped.get("enabled") is False:
                    continue
                name = str(mapped["name"])
                raw_values = {**raw_values, **room_setup.room_kind_flags(mapped)}
                raw_values.pop("room_kind", None)
                raw_values.pop("room_id", None)
                raw_values.pop("area_id", None)
            enabled = raw_values.get("enabled", True)
            control = raw_values.get("control", True)
            priority = raw_values.get("priority", "auto")
            if not isinstance(enabled, bool) or not isinstance(control, bool):
                raise ControllerError(f"enabled/control for {name} skal være boolean")
            if priority not in VALID_PRIORITIES:
                raise ControllerError(f"Ugyldig priority for {name}")
            room_type = str(raw_values.get("room_type", "auto")).strip().lower()
            if room_type not in {"auto", "normal", "bathroom"}:
                raise ControllerError(f"Ugyldig room_type for {name}")
            values: dict[str, object] = {
                "enabled": enabled,
                "control": control,
                "priority": priority,
                "source": source.strip(),
                "room_type": room_type,
            }
            if "rh_setpoint" in raw_values and raw_values.get("rh_setpoint") is not None:
                values["rh_setpoint"] = self._measurement(raw_values, "rh_setpoint", 35, 90)
            if "rh_hysteresis" in raw_values and raw_values.get("rh_hysteresis") is not None:
                values["rh_hysteresis"] = self._measurement(raw_values, "rh_hysteresis", 1, 20)
            if "max_level" in raw_values and raw_values.get("max_level") is not None:
                try:
                    max_level = int(raw_values["max_level"])
                except (TypeError, ValueError) as error:
                    raise ControllerError(f"max_level for {name} skal være 1..{self.config.max_level()}") from error
                if not 1 <= max_level <= 6:
                    raise ControllerError(f"max_level for {name} skal være 1..{self.config.max_level()}")
                # 5 and 6 from the six-step controller mean the maximum.
                values["max_level"] = min(self.config.max_level(), max_level)
            if raw_values.get("measurement_age_version") == 1:
                values["measurement_age_version"] = 1
            for kind in ("temperature", "humidity", "co2", "pm25"):
                age = self._safe_number(raw_values.get(f"{kind}_age_s"), 0, 10**8)
                if age is not None:
                    values[f"{kind}_age_s"] = age
            temp = self._measurement(raw_values, "temperature", -30, 60)
            rh = self._measurement(raw_values, "humidity", 0, 100)
            co2 = self._measurement(raw_values, "co2", 250, 10000)
            pm25 = self._measurement(raw_values, "pm25", 0, 1000)
            if pm25 is None:
                pm25 = self._measurement(raw_values, "pm2_5", 0, 1000)
            if temp is not None:
                values["temperature"] = round(temp, 2)
                age = self._safe_number(raw_values.get("temperature_age_s"), 0, 10**8)
                if age is not None and age > ROOM_TEMPERATURE_STALE_SECONDS:
                    values["temperature_stale"] = True
            if rh is not None:
                values["humidity"] = round(rh, 2)
                clean, _quality = quality_rooms({name: {**values, "humidity": rh}})
                with getattr(self, "_room_rh_lock", None) or contextlib.nullcontext():
                    history = self._room_rh_history[name]
                    if clean[name].get("humidity") is not None:
                        history.append((now, rh))
                    while history and now - history[0][0] > 1800:
                        history.popleft()
            if co2 is not None:
                values["co2"] = round(co2, 0)
            if pm25 is not None:
                values["pm25"] = round(pm25, 1)
            reported = self._missing_sensor_kinds(raw_values.get("missing_sensors"))
            reported = [kind for kind in reported if kind not in values]
            if reported and enabled:
                missing[name] = reported
            if not any(key in values for key in ("temperature", "humidity", "co2", "pm25")):
                if mapped is not None or "presence" in raw_values:
                    # A set-up room whose sensors are down right now, or a room an older
                    # integration (0.9.0-beta.11) sent only presence for: skipped, not an error.
                    continue
                raise ControllerError(f"{name} har ingen gyldige målinger")
            if mapped is not None:
                values.update({key: value for key, value in room_setup.room_kind_flags(mapped).items() if value is not None})
            entities = raw_values.get("entities")
            if isinstance(entities, dict):
                values["entities"] = {
                    kind: str(entity_id)[:130] for kind, entity_id in entities.items()
                    if kind in room_setup.SENSOR_KINDS and isinstance(entity_id, str)
                }
            sanitized[name] = values

        self.smart_rooms = sanitized
        self.smart_missing_sensors, self.smart_missing_rooms = self._missing_setup_rooms(setup, sanitized, missing)
        if self.smart_inputs_received_at is not None and getattr(self, "replay_time", None) is None:
            gap = round(max(0.0, now - self.smart_inputs_received_at), 1)
            self.smart_input_gap_seconds = gap
            if gap > self.smart_inputs_valid_for:
                self.smart_input_long_gaps += 1
                LOG.warning("Home Assistant room data arrived after a gap of %.0f s (lease %d s)",
                            gap, self.smart_inputs_valid_for)
        self.smart_inputs_received_at = now
        self.smart_inputs_received_monotonic = time.monotonic()
        self.smart_inputs_valid_for = valid_for
        decision = self._derive_smart_decision(now)
        self._enforce_air_quality_max(decision)
        self.smart_requested_level = decision[0]
        self.smart_demand = decision[1]
        self.smart_reason = decision[2]
        self.smart_controlling_room = decision[3]
        self.smart_controlling_metric = decision[4]
        self.config.heartbeat(
            self.smart_demand,
            requested_level=self.smart_requested_level,
            valid_for_s=valid_for,
            reason=self.smart_reason,
            bathroom_drying=decision[4] == "humidity" and decision[3] in self._bathroom_episodes,
            humidity_demand=decision[4] in ("humidity", "rh_rise") and decision[0] > self.config.normal_level(),
        )
        if self.config.data.get("mode") == "smart_auto" and self.hardware_writes_allowed():
            self.apply_once()
        return self.snapshot()

    def ha_catalog_input(self, payload: dict[str, object]) -> dict[str, object]:
        """Home Assistant's areas and their sensors, for the WebUI page "Rum".

        The first time, the rooms from the old HA options flow
        (``legacy_rooms``, same shape as the room inputs) become the room
        setup, unless rooms have already been set up on the Pi.
        """
        try:
            catalog = room_setup.clean_catalog(payload.get("areas"))
        except room_setup.RoomSetupError as error:
            raise ControllerError(str(error)) from error
        self.ha_catalog = catalog
        self.ha_catalog_received_at = time.time()
        migrated = False
        legacy = payload.get("legacy_rooms")
        if (isinstance(legacy, dict) and legacy and not self.config.data.get("room_setup_migrated")
                and not self.config.data.get("room_setup")):
            rooms = room_setup.migrate_legacy(legacy, catalog, self.config.data, max_level=self.config.max_level())
            if rooms:
                before = json.loads(json.dumps(self.config.data, default=str))
                self.config.configure({"room_setup": rooms})
                self._record_change(before, {"room_setup": rooms}, "Home Assistant (rum flyttet til Pi)")
                migrated = True
                LOG.warning("Moved %d rooms from the Home Assistant options flow to the room setup", len(rooms))
        return {**self.rooms_view(), "migrated_now": migrated}

    def missing_source_rooms(self) -> list[str]:
        """Rooms a stove/extract setting names that exist nowhere (see _measuring_source)."""
        return [str(source_room(self.config.data.get(key)))
                for key in self.MEASURING_SOURCE_TYPES if self.measuring_source_status(key) == "missing"]

    def rooms_view(self, *, include_catalog: bool = True) -> dict[str, object]:
        """The room setup, the HA catalogue and the room types, for HA and the WebUI.

        Home Assistant polls without the catalogue (it sent it itself) to keep the answer small.
        """
        age = None if self.ha_catalog_received_at is None else round(max(0.0, time.time() - self.ha_catalog_received_at), 1)
        return {
            "rooms": self.config.data.get("room_setup") or [],
            "migrated": self.config.data.get("room_setup_migrated") is True,
            "catalog": self.ha_catalog if include_catalog else None,
            "catalog_age_seconds": age,
            "room_types": [{"id": key, "label": room_setup.ROOM_TYPE_LABELS[key]} for key in room_setup.ROOM_TYPES],
            "priorities": list(room_setup.PRIORITIES),
            "sensor_kinds": list(room_setup.SENSOR_KINDS),
            "max_rooms": room_setup.MAX_ROOMS,
            # Stove/extract rooms a setting names that are not set up (shown on the page Rum).
            "missing_source_rooms": self.missing_source_rooms(),
        }

    def _priority_level(self, level: int, priority: str, normal: int | None = None) -> int:
        """Adjust response speed without allowing mild rooms to hide severe ones.

        Priority only changes real demand (above the base level): with clean air a
        high-priority room asks for the base level like any other room.
        """
        top = self.config.max_level()
        normal = self.config.normal_level() if normal is None else normal
        if level <= normal or level >= top:
            return level
        if priority == "low":
            return max(normal, level - 1)
        if priority == "high":
            return min(top, level + 1)
        if priority == "critical":
            return min(top, level + 2)
        return level

    def _band_level(self, key: tuple[str, str], raw: int, value: float, setpoint: float, step: float,
                    hysteresis: float, normal: int) -> int:
        """Hold an upper band until the value is half the hysteresis below its limit."""
        previous = self._band_levels.get(key)
        if previous is not None and raw < previous and previous > normal:
            held = self._metric_level(value + hysteresis / 2.0, setpoint, step, hysteresis, normal)
            raw = max(raw, min(previous, held))
        self._band_levels[key] = raw
        return raw

    def _metric_level(self, value: float, setpoint: float, step: float,
                      hysteresis: float, normal: int) -> int:
        if value > setpoint:
            return min(self.config.max_level(), normal + max(1, int((value - setpoint + step - 0.0001) // step)))
        if value <= setpoint - hysteresis:
            distance = setpoint - hysteresis - value
            return max(1, normal - max(1, int((distance + step - 0.0001) // step)))
        return normal

    @staticmethod
    def _is_bathroom(name: str, values: dict[str, object]) -> bool:
        room_type = str(values.get("room_type", "auto")).lower()
        if room_type == "bathroom":
            return True
        if room_type == "normal":
            return False
        folded = name.casefold()
        return any(marker in folded for marker in ("bad", "bath", "shower", "brus"))

    # Ties at the same level go to the demand that matters most: a bathroom being
    # dried, then a humidity rise, CO2, room humidity, fine dust. Values in different
    # units (ppm, %, µg/m³) are never compared with each other.
    METRIC_RANK = {"bathroom": 5, "rh_rise": 4, "co2": 3, "humidity": 2, "pm25": 1}

    def _outdoor_pm25(self) -> float | None:
        """Fresh PM2.5 of the outdoor room on the page Rum (e.g. Udeluft), if any."""
        values = [float(v["pm25"]) for v in self._fresh_ha_rooms().values()
                  if v.get("room_kind") == "outdoor" and isinstance(v.get("pm25"), (int, float))
                  and not isinstance(v.get("pm25"), bool)]
        return max(values) if values else None

    def _derive_smart_decision(
        self, now: float | None = None
    ) -> tuple[int, str, str, str | None, str | None]:
        now = self._room_now() if now is None else now
        d = self.config.data
        excluded = self._source_room_names()
        rooms = {n: v for n, v in self._rooms_with_unit_sensors().items() if n not in excluded}
        normal = self.config.normal_level()
        top = self.config.max_level()
        air_cap = max(normal, int(d["air_quality_max_level"]))
        # Fine dust may lift the level at least one step over the base level.
        pm25_cap = min(top, max(normal + 1, int(d["pm25_max_level"])))
        outdoor_pm25 = self._outdoor_pm25() if d.get("pm25_enabled") else None
        rise_min_rh = float(d.get("humidity_rise_min_rh") or 0.0)
        candidates: list[tuple[int, int, float, str, str, str]] = []
        dry_rooms: set[str] = set()
        seen_bands: set[tuple[str, str]] = set()
        for name, values in rooms.items():
            if not values.get("enabled", True) or not values.get("control", True):
                continue
            if not self._room_air_dries(values):
                dry_rooms.add(name)
            priority = str(values.get("priority", "auto"))
            bathroom = self._is_bathroom(name, values)

            co2 = values.get("co2")
            if isinstance(co2, (int, float)):
                # A room's own CO2 limit (page Rum) replaces the house setpoint for that
                # room only; step and hysteresis stay the house's.
                own_limit = self._room_co2_limit(values)
                setpoint = own_limit if own_limit is not None else float(d["co2_setpoint"])
                step, hysteresis = float(d["auto_step_co2"]), float(d["co2_hysteresis"])
                raw = self._metric_level(float(co2), setpoint, step, hysteresis, normal)
                raw = self._band_level((name, "co2"), raw, float(co2), setpoint, step, hysteresis, normal)
                seen_bands.add((name, "co2"))
                adjusted = min(air_cap, self._priority_level(raw, priority, normal))
                limit_text = f" (grænse {own_limit:.0f})" if own_limit is not None else ""
                candidates.append((adjusted, raw, float(co2), name, "co2",
                                   f"CO2 {name} {float(co2):.0f}{limit_text} ({priority})"))

            pm25 = values.get("pm25")
            if d.get("pm25_enabled") and isinstance(pm25, (int, float)) and name not in (d.get("pm25_ignored_rooms") or []):
                setpoint, step, hysteresis = float(d["pm25_setpoint"]), float(d["pm25_step"]), float(d["pm25_hysteresis"])
                raw = self._metric_level(float(pm25), setpoint, step, hysteresis, normal)
                raw = self._band_level((name, "pm25"), raw, float(pm25), setpoint, step, hysteresis, normal)
                seen_bands.add((name, "pm25"))
                # Fine dust only votes over its limit (cooking, candles): clean air never
                # holds the base level. Dirtier air outside is not pulled in.
                if raw > normal and (outdoor_pm25 is None or outdoor_pm25 < float(pm25)):
                    adjusted = min(pm25_cap, self._priority_level(min(pm25_cap, raw), priority, normal))
                    candidates.append((adjusted, raw, float(pm25), name, "pm25", f"PM2.5 {name} {float(pm25):.0f} µg/m³ ({priority})"))

            humidity = values.get("humidity")
            if bathroom and isinstance(humidity, (int, float)) and name not in dry_rooms:
                candidate = self._bathroom_candidate(name, values, float(humidity), now, normal)
                if candidate is not None:
                    candidates.append(candidate)
            elif isinstance(humidity, (int, float)) and name not in dry_rooms:
                rh_setpoint = float(values.get("rh_setpoint") or (d["bathroom_rh_setpoint"] if bathroom else d["rh_setpoint"]))
                rh_hysteresis = float(values.get("rh_hysteresis") or (d["bathroom_rh_hysteresis"] if bathroom else d["rh_hysteresis"]))
                raw = self._metric_level(
                    float(humidity), rh_setpoint, float(d["auto_step_rh"]), rh_hysteresis, normal,
                )
                raw = self._band_level((name, "humidity"), raw, float(humidity), rh_setpoint,
                                       float(d["auto_step_rh"]), rh_hysteresis, normal)
                seen_bands.add((name, "humidity"))
                adjusted = self._priority_level(raw, priority, normal)
                if bathroom:
                    adjusted = min(adjusted, int(values.get("max_level") or d["bathroom_max_level"]))
                else:
                    adjusted = min(adjusted, air_cap)
                label = "Badeværelse RH" if bathroom else "RH"
                candidates.append((adjusted, raw, float(humidity), name, "humidity", f"{label} {name} {float(humidity):.1f}% / {rh_setpoint:.0f}% ({priority})"))

        rise_percent = float(d.get("bathroom_rise_percent", 7.0))
        rise_window = int(d.get("bathroom_rise_minutes", 10)) * 60
        for name, history in self._room_rh_snapshot().items():
            if name not in rooms or name in dry_rooms:
                continue
            values = rooms[name]
            if not values.get("enabled", True) or not values.get("control", True):
                continue
            if self._is_bathroom(name, values):
                continue
            humidity = values.get("humidity")
            if not isinstance(humidity, (int, float)):
                continue
            if rise_min_rh and float(humidity) < rise_min_rh:
                # Dry air: a rise (cooking) is moisture the house lacks.
                continue
            fresh = [(ts, value) for ts, value in history if now - ts <= rise_window]
            if len(fresh) >= 2:
                rise = fresh[-1][1] - fresh[0][1]
                if rise >= rise_percent:
                    raw = min(top, normal + 3 + int((rise - rise_percent) // 5.0))
                    priority = str(values.get("priority", "auto"))
                    adjusted = min(air_cap, self._priority_level(raw, priority, normal))
                    candidates.append((
                        adjusted, raw, rise, name, "rh_rise",
                        f"RH rise {name} +{rise:.1f}%/{rise_window // 60}m ({priority})",
                    ))

        for name in list(self._bathroom_episodes):
            if name not in rooms:
                del self._bathroom_episodes[name]
        for key in list(self._band_levels):
            if key not in seen_bands:
                del self._band_levels[key]
        if not candidates:
            self._any_bathroom_drying = False
            self._any_humidity_demand = False
            return normal, "normal", "No enabled control measurements", None, None

        def rank(candidate: tuple[int, int, float, str, str, str]) -> tuple[int, int, float]:
            level, _raw, value, room, metric, _reason = candidate
            kind = "bathroom" if metric == "humidity" and room in self._bathroom_episodes else metric
            return level, self.METRIC_RANK.get(kind, 0), value

        self._any_bathroom_drying = any(
            c[4] == "humidity" and c[3] in self._bathroom_episodes for c in candidates
        )
        self._any_humidity_demand = any(
            c[4] in ("humidity", "rh_rise") and c[0] > normal for c in candidates
        )
        # Every reason that wanted air, not only the winner (the PM2.5 floor once showed as the only reason).
        self.smart_candidates = [
            {"level": c[0], "room": c[3], "metric": c[4], "reason": c[5]}
            for c in sorted(candidates, key=rank, reverse=True) if c[0] > normal][:6]
        adjusted, _raw, _value, room, metric, reason = max(candidates, key=rank)
        adjusted = min(int(d["local_max_level"]), max(int(d["local_min_level"]), adjusted))
        if adjusted == normal and not (metric == "humidity" and room in self._bathroom_episodes):
            # Nothing asks for more than the base level: say so instead of naming
            # the sensor with the largest number.
            reason = "Luften er fin · normal ventilation"
        demand = "low" if adjusted <= 2 else "normal" if adjusted == 3 else "boost" if adjusted >= top else "high"
        return adjusted, demand, reason, room, metric

    def _bathroom_candidate(
        self, name: str, values: dict[str, object], humidity: float, now: float, normal: int,
    ) -> tuple[int, int, float, str, str, str] | None:
        """Dry a bathroom out: start at its maximum level, then step down as RH falls.

        An episode starts when RH passes the bathroom setpoint or rises 7 %-points
        within 10 minutes (a shower). It remembers the peak RH, runs at the maximum
        level at the peak and steps down in proportion as RH falls towards the end
        point (setpoint minus hysteresis), where normal ventilation takes over.
        """
        d = self.config.data
        setpoint = float(values.get("rh_setpoint") or d["bathroom_rh_setpoint"])
        hysteresis = float(values.get("rh_hysteresis") or d["bathroom_rh_hysteresis"])
        top = max(normal, min(self.config.max_level(), int(values.get("max_level") or d["bathroom_max_level"])))
        end = setpoint - hysteresis
        episode = self._bathroom_episodes.get(name)
        if episode is None:
            window = int(d.get("bathroom_rise_minutes", 10)) * 60
            fresh = [value for ts, value in self._room_rh_snapshot().get(name, ()) if now - ts <= window]
            rising = len(fresh) >= 2 and fresh[-1] - fresh[0] >= float(d.get("bathroom_rise_percent", 7.0))
            # Dry air (humidity_rise_min_rh): a rise below that RH is moisture the house lacks.
            if humidity < float(d.get("humidity_rise_min_rh") or 0.0):
                rising = False
            if humidity > setpoint:
                episode = {"peak": humidity, "end": end, "started": now}
            elif rising:
                # A shower caught before RH reaches the setpoint ends a little above
                # where the rise started instead of at the (higher) setpoint end point.
                episode = {"peak": humidity, "end": min(end, fresh[0] + hysteresis / 2), "started": now}
            else:
                return None
            self._bathroom_episodes[name] = episode
        if humidity <= episode["end"]:
            del self._bathroom_episodes[name]
            return None
        # Safety if the sensor sticks high: stop after the longest drying time and
        # stay quiet while the value stays flat. A new shower (RH rising
        # bathroom_rise_percent above the lowest value since then) or RH over the
        # setpoint after a 30-minute rest starts a new drying.
        longest = int(d.get("bathroom_max_minutes", 0)) * 60
        if episode.get("expired"):
            episode["low"] = min(float(episode.get("low", humidity)), humidity)
            episode["high"] = max(float(episode.get("high", humidity)), humidity)
            rise = float(d.get("bathroom_rise_percent", 7.0))
            # A stuck sensor repeats one value: only a moving value may restart.
            moving = float(episode["high"]) - float(episode["low"]) >= 1.0
            rested = now - float(episode.get("expired_at", now)) >= BATHROOM_REST_SECONDS
            if humidity - float(episode["low"]) >= rise or (humidity > setpoint and rested and moving):
                episode = {"peak": humidity, "end": min(end, float(episode["low"]) + hysteresis / 2)
                           if humidity <= setpoint else end, "started": now}
                self._bathroom_episodes[name] = episode
            else:
                return None
        elif longest and now - episode.get("started", now) > longest:
            episode.update(expired=True, expired_at=now, low=humidity, high=humidity)
            return None
        episode["peak"] = max(episode["peak"], humidity)
        span = max(0.1, episode["peak"] - episode["end"])
        share = (humidity - episode["end"]) / span
        level = min(top, normal + math.ceil((top - normal) * share - 1e-9))
        level = max(level, min(top, normal + 1))
        return (
            level, level, humidity, name, "humidity",
            f"Badeværelse RH {name} {humidity:.1f}% · udtørring (top {episode['peak']:.0f}%, slut {episode['end']:.0f}%)",
        )

    def _room_air_dries(self, values: dict[str, object]) -> bool:
        temperature = values.get("temperature")
        if not isinstance(temperature, (int, float)):
            temperature = self.engine.external.get("extract_temp")
        humidity = values.get("humidity")
        return self.engine.humidity_dries(absolute_humidity(
            temperature if isinstance(temperature, (int, float)) else None,
            humidity if isinstance(humidity, (int, float)) else None,
        ))

    def _derive_smart_demand(self, now: float | None = None) -> tuple[str, str]:
        """Compatibility helper for older callers."""
        _level, demand, reason, _room, _metric = self._derive_smart_decision(now)
        return demand, reason

    def _enforce_air_quality_max(self, decision: tuple[int, str, str, str | None, str | None]) -> None:
        """A lowered air-quality ceiling must not wait for boost/downshift hold."""
        _level, _demand, _reason, room, metric = decision
        if getattr(self, "_any_bathroom_drying", False):
            return
        if metric in (None, "co2", "rh_rise") or (metric == "humidity" and room not in self._bathroom_episodes):
            cap = max(self.config.normal_level(), int(self.config.data["air_quality_max_level"]))
            current = self.engine.current_auto_level
            if current is not None and current > cap:
                self.engine.current_auto_level = cap

    def _recalculate_smart_demand(self, now: float | None = None) -> None:
        """Refresh a live Smart Auto lease from the latest room measurements."""
        decision = self._derive_smart_decision(now)
        self._enforce_air_quality_max(decision)
        self.smart_requested_level = decision[0]
        self.smart_demand = decision[1]
        self.smart_reason = decision[2]
        self.smart_controlling_room = decision[3]
        self.smart_controlling_metric = decision[4]
        bathroom_drying = bool(
            getattr(self, "_any_bathroom_drying", False)
            or (decision[4] == "humidity" and decision[3] in self._bathroom_episodes)
        )
        humidity_demand = bool(
            getattr(self, "_any_humidity_demand", False)
            or (decision[4] in ("humidity", "rh_rise") and decision[0] > self.config.normal_level())
        )
        self.config.heartbeat(
            self.smart_demand,
            requested_level=self.smart_requested_level,
            valid_for_s=self.smart_inputs_valid_for,
            reason=self.smart_reason,
            bathroom_drying=bathroom_drying,
            humidity_demand=humidity_demand,
        )

    def _smart_input_snapshot(self) -> dict[str, object]:
        now = time.time()
        age = None if self.smart_inputs_received_at is None else max(0.0, now - self.smart_inputs_received_at)
        fresh = self._smart_inputs_fresh(now)
        excluded = self._source_room_names()
        rooms = {n: v for n, v in self._rooms_with_unit_sensors().items() if n not in excluded}
        max_co2 = max(
            ((v.get("co2"), n) for n, v in rooms.items()
             if v.get("enabled", True) and v.get("co2") is not None),
            default=(None, None),
        )
        max_rh = max(
            ((v.get("humidity"), n) for n, v in rooms.items()
             if v.get("enabled", True) and v.get("humidity") is not None),
            default=(None, None),
        )
        return {
            "smart_inputs_online": fresh,
            "smart_inputs_age_seconds": round(age, 1) if age is not None else None,
            "smart_inputs_valid_for_seconds": self.smart_inputs_valid_for,
            # The last gap between HA room pushes and how many ran past the lease (missed pushes).
            "smart_input_gap_seconds": self.smart_input_gap_seconds,
            "smart_input_long_gaps": self.smart_input_long_gaps,
            "smart_rooms": rooms,
            "smart_ha_rooms": self.smart_rooms,
            "smart_missing_sensors": self.smart_missing_sensors,
            "smart_missing_rooms": self.smart_missing_rooms,
            "smart_source_rooms": sorted(self._source_room_names()),
            "smart_room_quality": self._room_quality()[1],
            "smart_candidates": list(self.smart_candidates),
            "smart_demand": self.smart_demand if fresh else "stale",
            "smart_requested_level": self.smart_requested_level if fresh else None,
            "smart_target_level": self.engine.current_auto_level if fresh else None,
            "smart_controlling_room": self.smart_controlling_room if fresh else None,
            "smart_controlling_metric": self.smart_controlling_metric if fresh else None,
            "smart_reason": self.smart_reason if fresh else "HA room data stale; Local Auto fallback",
            "smart_max_co2": max_co2[0],
            "smart_max_co2_room": max_co2[1],
            "smart_max_rh": max_rh[0],
            "smart_max_rh_room": max_rh[1],
            "bathroom_policy": {
                "rh_setpoint": self.config.data.get("bathroom_rh_setpoint"),
                "rh_hysteresis": self.config.data.get("bathroom_rh_hysteresis"),
                "max_level": self.config.data.get("bathroom_max_level"),
                "night_air_quality_max_level": self.config.data.get("night_air_quality_max_level"),
                "rise_percent": self.config.data.get("bathroom_rise_percent"),
                "rise_minutes": self.config.data.get("bathroom_rise_minutes"),
                "night_drying": self.config.data.get("bathroom_night_drying"),
                "max_minutes": self.config.data.get("bathroom_max_minutes"),
            },
            "bathroom_status": self._bathroom_status(rooms),
        }

    def _bathroom_status(self, rooms: dict[str, dict[str, object]]) -> list[dict[str, object]]:
        """What the bathroom control sees right now, per bathroom."""
        d = self.config.data
        now = time.time()
        status = []
        for name, values in rooms.items():
            if not self._is_bathroom(name, values):
                continue
            humidity = values.get("humidity")
            setpoint = float(values.get("rh_setpoint") or d["bathroom_rh_setpoint"])
            hysteresis = float(values.get("rh_hysteresis") or d["bathroom_rh_hysteresis"])
            episode = self._bathroom_episodes.get(name)
            if not isinstance(humidity, (int, float)):
                state = "no_humidity"
            elif not values.get("control", True) or not values.get("enabled", True):
                state = "view_only"
            elif episode and episode.get("expired"):
                state = "expired"
            elif episode:
                state = "drying"
            else:
                state = "normal"
            status.append({
                "name": name,
                "humidity": humidity if isinstance(humidity, (int, float)) else None,
                "rh_setpoint": setpoint,
                "rh_end": round(setpoint - hysteresis, 1),
                "max_level": int(values.get("max_level") or d["bathroom_max_level"]),
                "state": state,
                "drying_minutes": round((now - episode["started"]) / 60) if episode and "started" in episode else None,
                "webui_override": values.get("webui_override") is True,
            })
        return status

    FAN_STEADY_SECONDS = 30.0
    FAN_CURVE_INTERVAL_SECONDS = 600.0

    def _learn_fan_curve(self, now: float | None = None) -> None:
        """Learn rpm per fan percentage from steady readings and store the fitted line."""
        now = time.time() if now is None else now
        for fan in ("supply", "extract"):
            percent = self._first(self.gateway_state, f"fan_{fan}_percent", f"{fan}_fan_percent")
            rpm = self._first(self.gateway_state, f"fan_{fan}_rpm", f"{fan}_fan_rpm")
            if not isinstance(percent, (int, float)) or not isinstance(rpm, (int, float)) or rpm <= 0:
                continue
            if fan == "supply" and self.gateway_state.get("unit_frost_protection") is True:
                # The unit holds the supply fan back: its speed says nothing about the percent.
                self._fan_steady.pop(fan, None)
                continue
            percent = int(round(percent))
            steady = self._fan_steady.get(fan)
            if steady is None or steady[0] != percent:
                self._fan_steady[fan] = (percent, now)
                continue
            if now - steady[1] < self.FAN_STEADY_SECONDS:
                continue
            old = self._fan_points.get(percent)
            self._fan_points[percent] = float(rpm) if old is None else 0.95 * old + 0.05 * float(rpm)
        if now - self._fan_curve_checked_at < self.FAN_CURVE_INTERVAL_SECONDS:
            return
        self._fan_curve_checked_at = now
        fitted = fit_fan_curve(self._fan_points)
        if fitted is None:
            return
        stored = self.config.data.get("fan_curve") or {}
        try:
            unchanged = (abs(float(stored["rpm_at_0"]) - fitted["rpm_at_0"]) < 10
                         and abs(float(stored["rpm_per_percent"]) - fitted["rpm_per_percent"]) < 0.25)
        except (KeyError, TypeError, ValueError):
            unchanged = False
        if not unchanged:
            before = {"profiles": json.loads(json.dumps(self.config.data["profiles"]))}
            if self.config.set_fan_curve({**fitted, "samples": len(self._fan_points)}):
                self._record_change(before, {"profiles": None}, "luftbalance")

    def _unit_power(self, now: float | None = None) -> float | None:
        now = time.time() if now is None else now
        fresh = self.unit_power_until is not None and now <= self.unit_power_until
        return self.unit_power_w if fresh else None

    def _observe_balance(self, now: float | None = None) -> None:
        """Feed the heat-balance learner and keep what it finds."""
        now = time.time() if now is None else now
        state = self._local_state()
        d = self.config.data
        supply_rpm = self._safe_number(self._first(state, "fan_supply_rpm", "supply_fan_rpm"), 0, 6000) or 0.0
        extract_rpm = self._safe_number(self._first(state, "fan_extract_rpm", "extract_fan_rpm"), 0, 6000) or 0.0
        k = side_constants(d)
        blocked = None
        if d.get("fireplace") or self._first(state, "fireplace") is True:
            blocked = "Pejsefunktionen er aktiv"
        elif self.gateway_state.get("unit_frost_protection") is True:
            # The supply rpm is held back by the unit, not set by the percent: no balance from it.
            blocked = "Anlæggets frostsikring skruer ned for tilluften"
        sample = {
            "t1": self._safe_number(self._first(state, "outdoor_temp", "outdoor_temperature"), -50, 60),
            "t2": self.onewire.by_role("t2"),
            "t3": self._safe_number(self._first(state, "extract_temp", "extract_temperature"), -30, 60),
            # Which sensor T3 is (1.14.0-beta.32): windows from the duct sensor and from the unit's T3 are never mixed.
            "t3_source": self.extract_air_source(),
            "t4": self._safe_number(self._first(state, "exhaust_temp", "exhaust_temperature"), -50, 60),
            # The condensation check needs the humidity of the extract air, i.e. of the rooms: the unit's
            # own RH sensor reads about 10 % where the rooms have 30 %, which hid every condensation.
            # Without fresh HA rooms there is no humidity and the check is skipped.
            "rh": self.engine.external.get("indoor_rh_average"),
            "supply_percent": self._first(state, "fan_supply_percent", "supply_fan_percent"),
            "extract_percent": self._first(state, "fan_extract_percent", "extract_fan_percent"),
            "supply_rpm": supply_rpm,
            "extract_rpm": extract_rpm,
            "supply_m3h": float(k["supply"]) * supply_rpm,
            "extract_m3h": float(k["extract"]) * extract_rpm,
            "power_w": self._unit_power(now),
            "bypass": self._first(state, "bypass_active") is True,
            "blocked": blocked,
        }
        if self.balance_calibration.running:
            # The calibration moves the supply fan on purpose: no windows from it.
            sample["blocked"] = "Balancen kalibreres"
        verdict = self.balance_learner.observe(sample, now)
        if verdict is not None:
            self._store_balance_verdict(verdict, now)

    def _store_balance_verdict(self, verdict: dict[str, object], now: float) -> None:
        learned = dict(self.config.data.get("balance_learned") or {})
        windows = list(learned.get("windows") or [])
        if verdict.get("accepted"):
            windows.append(window_record(verdict))
        summary = summarize(windows, now)
        in_use = learned.get("ratio_in_use")
        if summary["confidence"] == "ok" and summary["ratio"] is not None:
            in_use = adopt(in_use, float(summary["ratio"]))
        learned.update(summary)
        learned.update(
            ratio_in_use=in_use, updated_at=now, idle_power_w=self.balance_learner.idle_power_w,
            last={key: verdict.get(key) for key in ("t", "accepted", "reason", "delta_t", "duct_ratio", "airflow_ratio",
                                                     "supply_percent", "extract_percent")},
        )
        before = {"profiles": json.loads(json.dumps(self.config.data["profiles"]))}
        if self.config.set_balance_learned(learned):
            self._record_change(before, {"profiles": None}, "luftbalance")
            LOG.info("Air balance moved the supply with duct ratio %.3f", in_use or 0.0)

    # --- Thermal balance calibration (1.14.0-beta.34, balance_calibration.py) -------------------------
    CALIBRATION_ACTION_KEY = "balance_calibration_action"
    CALIBRATION_ACTIONS = ("start", "stop", "apply", "undo", "dismiss")
    # The owner's choices that end a run when they change (WebUI, Home Assistant or the API).
    # A press on the HCP 4 makes it bus master, which ends the run as well.
    CALIBRATION_WATCH_KEYS = (
        "mode", "manual_level", "local_normal_level", "fireplace", "standby", "standby_until", "quick_boost_until",
        "cool_boost_until", "bonfire_until", "vacation_enabled", "bypass", "fan_step_count", "fan_settings",
        "balance_enabled", "balance_extract_excess_percent", "balance_ratio_mode", "balance_duct_ratio",
    )
    # An own 1-Wire sensor in the intake or exhaust duct further off the unit's own sensor than this is
    # taken to be placed wrong (and the unit's sensor is used).
    AIR_ROLE_DISAGREE_K = 6.0
    AIR_ROLE_STALE_S = 90.0
    CALIBRATION_MONTH_S = 30 * 86400
    CALIBRATION_NIGHT_HOURS = (1, 5)

    def own_air_sensor(self, role: str, unit_value: float | None, now: float | None = None) -> tuple[float | None, str]:
        """The own 1-Wire sensor with role "intake" or "exhaust" (raw, never corrected) and its status.

        Status: ok, not_configured, missing, stale, range, disagree. Only an ok sensor is used.
        """
        if not self.onewire.has_role(role):
            return None, "not_configured"
        value, age = self.onewire.reading(role, time.monotonic() if now is None else now)
        if value is None or age is None:
            return None, "missing"
        if age > self.AIR_ROLE_STALE_S:
            return None, "stale"
        if not -40.0 <= value <= 60.0:
            return None, "range"
        if unit_value is not None and abs(value - unit_value) > self.AIR_ROLE_DISAGREE_K:
            return None, "disagree"
        return float(value), "ok"

    def recovery_air(self) -> dict[str, object]:
        """Outdoor air into and exhaust air out of the exchanger: own duct sensors when healthy, else T1/T4."""
        state = self._local_state()
        t1 = self._safe_number(self._first(state, "outdoor_temp", "outdoor_temperature"), -50, 60)
        t4 = self._safe_number(self._first(state, "exhaust_temp", "exhaust_temperature"), -50, 60)
        intake, intake_status = self.own_air_sensor("intake", t1)
        exhaust, exhaust_status = self.own_air_sensor("exhaust", t4)
        return {
            "recovery_outdoor_temperature": intake if intake is not None else t1,
            "recovery_outdoor_source": "onewire_intake" if intake is not None else "t1",
            "recovery_exhaust_temperature": exhaust if exhaust is not None else t4,
            "recovery_exhaust_source": "onewire_exhaust" if exhaust is not None else "t4",
            "intake_onewire_status": intake_status,
            "exhaust_onewire_status": exhaust_status,
        }

    def _calibration_sample(self, now: float) -> tuple[dict[str, object] | None, float | None]:
        """One calibration reading (efficiencies, x = supply/extract rpm) and T3 - T1, or (None, ...)."""
        state = self._local_state()
        air = self.recovery_air()
        t1, t4 = air["recovery_outdoor_temperature"], air["recovery_exhaust_temperature"]
        t3 = self._safe_number(self._first(state, "extract_temp", "extract_temperature"), -30, 60)
        delta_t = round(t3 - t1, 2) if t1 is not None and t3 is not None else None
        t2 = self.onewire.by_role("t2")
        supply_rpm = self._safe_number(self._first(state, "fan_supply_rpm", "supply_fan_rpm"), 0, 6000)
        extract_rpm = self._safe_number(self._first(state, "fan_extract_rpm", "extract_fan_rpm"), 0, 6000)
        if None in (t1, t2, t3, t4, supply_rpm, extract_rpm) or supply_rpm < 300 or extract_rpm < 300:
            return None, delta_t
        k = side_constants(self.config.data)
        result = efficiencies(
            float(t1), float(t2), float(t3), float(t4), supply_rpm=supply_rpm, extract_rpm=extract_rpm,
            supply_m3h=float(k["supply"]) * supply_rpm, extract_m3h=float(k["extract"]) * extract_rpm,
            absolute_humidity=self.engine.indoor_absolute_humidity(), power_w=self._unit_power(now),
            idle_w=self.balance_learner.idle_power_w,
            intake_sensor=air["recovery_outdoor_source"] == "onewire_intake",
            exhaust_sensor=air["recovery_exhaust_source"] == "onewire_exhaust")
        if result is None:
            return None, delta_t
        attic = self.onewire.by_role("attic")
        return {**result, "x": supply_rpm / extract_rpm, "t1": t1, "t2": t2, "t3": t3, "t4": t4,
                "t_attic": attic, "extract_m3h": float(k["extract"]) * extract_rpm,
                "supply_rpm": supply_rpm, "extract_rpm": extract_rpm}, delta_t

    def _calibration_watch(self) -> dict[str, object]:
        return {key: json.loads(json.dumps(self.config.data.get(key), default=str)) for key in self.CALIBRATION_WATCH_KEYS}

    def _calibration_watch_changed(self) -> str | None:
        watch = self.balance_calibration.data.get("watch")
        if not isinstance(watch, dict):
            return None
        now = self._calibration_watch()
        if any(watch.get(key) != now.get(key) for key in self.CALIBRATION_WATCH_KEYS):
            return "Du ændrede trin eller tilstand. Alt kører videre som før."
        return None

    def _calibration_blocker(self, sample: dict[str, object] | None, *, starting: bool) -> str | None:
        """Why the calibration may not run now (start) or must stop (running), in plain Danish, or None."""
        d = self.config.data
        state = self._local_state()
        flags = self.engine.last_flags
        if not self.master.writes_allowed():
            return "Pi'en styrer ikke anlægget lige nu (HCP 4-panelet er i brug)."
        if self._fireplace_now():
            return "Pejsefunktionen er i gang."
        if flags.get("standby_active") or flags.get("bonfire_active"):
            return "Anlægget er slukket."
        if flags.get("quick_boost_active") or flags.get("cool_boost_active"):
            return "Boost eller Køl er i gang."
        if flags.get("vacation_active"):
            return "Ferie er slået til."
        if (self._first(state, "bypass_active") is True or self.engine.last_effective_bypass == "on"
                or flags.get("cooling_active") or flags.get("night_cool_active")):
            return "Bypass er åben."
        if self.gateway_state.get("unit_frost_protection") is True:
            return "Anlæggets frostsikring er i gang."
        if self.engine._air_urgent():
            return "Luften skal skiftes hurtigere lige nu (fugt eller CO2)."
        test = getattr(self.engine.afterheat_valve, "crack_test", None)
        if test is not None and test.running:
            return "Ventilens åbningspunkt måles lige nu."
        if not starting:
            return None
        seen = self._fireplace_seen_at
        if seen is not None and time.time() - seen < calibration_rules.FIREPLACE_QUIET_S:
            # A fire may still burn: the extra underpressure of a step could pull smoke into the house.
            return "Pejsen eller brændeovnen har været i brug inden for de sidste 3 timer."
        if self.onewire.by_role("t2") is None:
            return "Der skal være en 1-Wire-føler med rollen T2 (luften efter veksleren)."
        if not self.balance_calibration.available:
            return (f"Det er ikke koldt nok udenfor. Der skal være mindst {calibration_rules.SHOW_DELTA_T:.0f} grader "
                    "forskel på luften inde og ude.")
        if sample is None:
            return "Der mangler en temperatur eller blæserens omdrejninger."
        if float(sample["t4"]) < calibration_rules.MIN_EXHAUST_C:
            return "Afkastluften er for kold (risiko for is i veksleren)."
        return None

    def _fireplace_now(self, now: float | None = None) -> bool:
        state = self._local_state()
        return bool(self.config.data.get("fireplace") or self.fireplace_auto_active
                    or self._first(state, "fireplace") is True
                    or self._fireplace_signal_active(time.time() if now is None else now))

    def _stove_temperature(self) -> float | None:
        value = self.engine.external.get("stove_temperature")
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    def _save_calibration(self) -> None:
        self.config.set_balance_calibration(self.balance_calibration.data)

    def start_balance_calibration(self, trigger: str = "manual", now: float | None = None) -> None:
        with self.calibration_lock:
            self._start_balance_calibration_locked(trigger, now)

    def _start_balance_calibration_locked(self, trigger: str = "manual", now: float | None = None) -> None:
        now = time.time() if now is None else now
        cal = self.balance_calibration
        if cal.running:
            raise ControllerError("Kalibreringen kører allerede")
        sample, delta_t = self._calibration_sample(now)
        blocker = self._calibration_blocker(sample, starting=True)
        if blocker:
            raise ControllerError(f"Kalibreringen kan ikke starte: {blocker}")
        d = self.config.data
        level = int(self.config.normal_level())
        extract = int(d["profiles"][level]["extract"])
        k = side_constants(d)
        ratio = float(k["ratio"])
        # What the ratio was measured to be before (not the installer's commissioning): an earlier
        # calibration, else the heat-balance learning.
        previous = cal.data.get("result") if isinstance(cal.data.get("result"), dict) else {}
        learned = d.get("balance_learned") if isinstance(d.get("balance_learned"), dict) else {}
        if previous.get("status") == "ok" and previous.get("ratio_measured"):
            reference = (float(previous["ratio_measured"]), "calibration")
        elif isinstance(learned.get("ratio_in_use"), (int, float)):
            reference = (float(learned["ratio_in_use"]), "learned")
        else:
            reference = (None, None)
        center = cal.data.get("next_center_x")
        if not isinstance(center, (int, float)) or not 0.3 <= float(center) <= 2.5:
            center = 1.0 / ratio
        cal.start(now, level=level, extract_percent=extract, curve=fan_curve(d), center_x=float(center),
                  trigger=trigger, ratio_before=round(ratio, 3),
                  excess_before=float(d["balance_extract_excess_percent"]) if d.get("balance_enabled") else None,
                  watch=self._calibration_watch(), stove=self._stove_temperature())
        cal.data["reference_ratio"], cal.data["reference_source"] = reference
        cal.data["t1_check"] = {"sum": 0.0, "n": 0}
        self._save_calibration()
        self._set_calibration_hold()
        self._log_change({"timestamp": now, "source": "Balancekalibrering", "changes": {},
                          "reason": f"Kalibrering startet ({'automatisk' if trigger == 'monthly' else 'manuelt'}), "
                                    f"trin {level}, udsugning {extract} %, indblæsning først {cal.data['plan'][0]} %"})
        LOG.info("Balance calibration started: level %s, extract %s %%, supply %s", level, extract, cal.data["plan"])

    def stop_balance_calibration(self, reason: str, now: float | None = None) -> None:
        with self.calibration_lock:
            now = time.time() if now is None else now
            cal = self.balance_calibration
            if not cal.running:
                return
            cal.abort(now, reason)
            self.engine.calibration_hold = None
            self._save_calibration()
            self._log_change({"timestamp": now, "source": "Balancekalibrering", "changes": {},
                              "reason": f"Kalibrering stoppet: {reason}"})
            LOG.info("Balance calibration stopped: %s", reason)

    def apply_balance_calibration(self, now: float | None = None, source: str = "api") -> None:
        with self.calibration_lock:
            now = time.time() if now is None else now
            result = self.balance_calibration.usable_result()
            if result is None:
                raise ControllerError("Der er ikke noget resultat at bruge")
            before = json.loads(json.dumps(self.config.data, default=str))
            self.config.apply_balance_ratio(float(result["ratio"]), result.get("max_gap"))
            self.balance_calibration.mark_applied(now)
            # Kept for "Fortryd".
            self.balance_calibration.data["undo"] = {key: before.get(key) for key in (
                "balance_ratio_mode", "balance_duct_ratio", "balance_enabled", "balance_max_gap")}
            self._save_calibration()
            self._record_change(before, {"balance_ratio_mode": None, "balance_duct_ratio": None, "balance_enabled": None,
                                         "balance_max_gap": None, "profiles": None}, source)

    def undo_balance_calibration(self, source: str = "api") -> None:
        with self.calibration_lock:
            undo = self.balance_calibration.data.get("undo")
            if not isinstance(undo, dict):
                raise ControllerError("Der er ikke noget at fortryde")
            before = json.loads(json.dumps(self.config.data, default=str))
            self.config.restore_balance_ratio(undo)
            self.balance_calibration.data.update(undo=None, applied_at=None)
            self._save_calibration()
            self._record_change(before, {"balance_ratio_mode": None, "balance_duct_ratio": None, "balance_enabled": None,
                                         "balance_max_gap": None, "profiles": None}, source)

    def _calibration_gap(self, ratio: float) -> int:
        """The supply-below-extract gap the balance needs on its steps with this ratio (35 .. 50)."""
        data = copy.deepcopy(self.config.data)
        data.update(balance_ratio_mode="fixed", balance_duct_ratio=float(ratio),
                    balance_max_gap=MAX_PERCENT_GAP_CALIBRATED)
        levels = balanced_profiles(data, self.config.base_profiles())
        # A step whose supply would have to go below 1 % is not the gap's business (it cannot be reached anyway).
        needed = max((float(values["extract"]) - max(1.0, float(values["supply_exact"])) for values in levels.values()),
                     default=0.0)
        return int(min(MAX_PERCENT_GAP_CALIBRATED, max(MAX_PERCENT_GAP, math.ceil(needed + 1.0))))

    def _calibration_reach(self, result: dict[str, object]) -> dict[str, object]:
        """Whether the air balance can reach the chosen excess on every step with the suggested ratio.

        The balance keeps supply at most 35 points below extract (advanced_control.balance_gap; a sanity
        limit from the first controller, not a Dantherm limit). "Ret det" raises it to what the measured
        ratio needs, at most 50 points; steps that would need more are named in the text.
        """
        if result.get("status") != "ok" or result.get("ratio") is None:
            return result
        gap = self._calibration_gap(float(result["ratio"]))
        data = copy.deepcopy(self.config.data)
        data.update(balance_ratio_mode="fixed", balance_duct_ratio=float(result["ratio"]), balance_max_gap=gap)
        levels = balanced_profiles(data, self.config.base_profiles())
        short = sorted(int(level) for level, values in levels.items() if not values.get("reached"))
        by_gap = [level for level in short if float(levels[level]["supply_exact"]) < float(levels[level]["extract"]) - gap]
        result = dict(result)
        result["unreachable_levels"] = short
        result["max_gap"] = gap
        excess = float(data["balance_extract_excess_percent"])
        if gap > MAX_PERCENT_GAP:
            result["text"] = (f"{result['text']} Ret det hæver grænsen for, hvor meget lavere indblæsningen må være "
                              f"end udsugningen, fra {MAX_PERCENT_GAP} til {gap} procentpoint.")
        if short:
            names = ", ".join(str(level) for level in short)
            why = (f"indblæsningen må højst ligge {gap} procentpoint under udsugningen" if by_gap
                   else "indblæsningen kan ikke komme længere ned eller op på de trin")
            result["text"] = (f"{result['text']} Med det kanalforhold kan luftbalancen ikke helt nå de valgte "
                              f"{excess:.0f} % på trin {names}: {why}.")
        return result

    def _note_t1_check(self, sample: dict[str, object] | None) -> None:
        """Running mean of the unit's T1 minus the house's own outdoor sensor (the "Udeluft" room)."""
        check = self.balance_calibration.data.get("t1_check")
        if not isinstance(check, dict) or sample is None:
            return
        t1 = self._safe_number(self._first(self._local_state(), "outdoor_temp", "outdoor_temperature"), -50, 60)
        independent = self._outdoor_room_temperature()
        if t1 is None or independent is None:
            return
        check["sum"] = float(check.get("sum") or 0.0) + (float(t1) - independent)
        check["n"] = int(check.get("n") or 0) + 1

    def _t1_check_result(self) -> dict[str, object] | None:
        check = self.balance_calibration.data.get("t1_check")
        if not isinstance(check, dict) or not check.get("n"):
            return None
        return {"difference_k": float(check["sum"]) / int(check["n"]), "samples": int(check["n"]),
                "intake_ok": self.recovery_air()["recovery_outdoor_source"] == "onewire_intake"}

    def _house_pressure(self) -> float | None:
        """Indoor minus outdoor pressure in Pa (negative: underpressure): the own pressure meter's
        60 s mean (1.14.0-beta.42), else one sent by Home Assistant; None without either."""
        own = self._compensated_house_pressure_snapshot().get("house_pressure_pa")
        if isinstance(own, (int, float)) and not isinstance(own, bool):
            return float(own)
        value = self.engine.external.get("house_pressure_pa")
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    def _calibration_duct_leak(self) -> dict[str, object] | None:
        """Share of attic air in the extract (duct loss rooms -> duct sensor over rooms - attic), when known."""
        try:
            loss = self._extract_duct_loss()
        except Exception:  # noqa: BLE001 - the report goes on without it
            return None
        if loss.get("extract_duct_loss_percent") is None:
            return None
        return {"share_percent": loss["extract_duct_loss_percent"], "loss_k": loss.get("extract_duct_loss_k"),
                "rooms": loss.get("extract_rooms_temperature"), "extract": loss.get("extract_air_temperature")}

    def _calibration_airflow(self, result: dict[str, object]) -> dict[str, object] | None:
        """The normal step before and after "Ret det", and the house's need (estimates from the fans)."""
        level = self.balance_calibration.data.get("level")
        try:
            level = int(level)
            d = self.config.data
            now_plan = airflow_plan(d, d["profiles"])
            entry = {"level": level, "extract_percent": int(d["profiles"][level]["extract"]),
                     "supply_percent_now": int(d["profiles"][level]["supply"]),
                     "supply_model_m3h": float(now_plan["levels"][level]["supply_m3h"]),
                     "required_m3h": float(now_plan["supply_required_m3h"])}
            ratio = result.get("ratio_measured") or result.get("ratio")
            if ratio is None:
                entry["extract_m3h"] = float(now_plan["levels"][level]["extract_m3h"])
                entry["supply_real_m3h"] = entry["supply_model_m3h"]
                return entry
            real = copy.deepcopy(d)
            real.update(balance_ratio_mode="fixed", balance_duct_ratio=float(ratio))
            real_level = airflow_plan(real, d["profiles"])["levels"][level]
            entry["extract_m3h"] = float(real_level["extract_m3h"])
            entry["supply_real_m3h"] = float(real_level["supply_m3h"])
            if result.get("ratio") is not None:
                fixed = copy.deepcopy(d)
                fixed.update(balance_ratio_mode="fixed", balance_duct_ratio=float(result["ratio"]), balance_enabled=True,
                             balance_max_gap=result.get("max_gap"))
                profiles = self.config.base_profiles()
                for step, values in balanced_profiles(fixed, profiles).items():
                    profiles[step]["supply"] = int(values["supply"])
                entry["supply_percent_new"] = int(profiles[level]["supply"])
                # What the new percentage really gives (the measured ratio, not the capped one).
                entry["supply_new_m3h"] = float(airflow_plan(real, profiles)["levels"][level]["supply_m3h"])
            return entry
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            return None

    def _set_calibration_hold(self) -> None:
        hold = self.balance_calibration.hold()
        # Renewed every tick; a runtime that stops ticking lets the engine drop the hold after a minute.
        self.engine.calibration_hold = {**hold, "until": time.monotonic() + 60.0} if hold else None

    def _balance_calibration_actions(self, patch: dict[str, object]) -> dict[str, object]:
        """Start, stop, use or put aside the calibration (an action key in the config patch)."""
        if not isinstance(patch, dict) or self.CALIBRATION_ACTION_KEY not in patch:
            return patch
        patch = dict(patch)
        action = patch.pop(self.CALIBRATION_ACTION_KEY)
        if action not in self.CALIBRATION_ACTIONS:
            raise ControllerError("balance_calibration_action skal være start, stop, apply, undo eller dismiss")
        if action == "start":
            self.start_balance_calibration("manual")
        elif action == "stop":
            self.stop_balance_calibration("Stoppet af dig. Alt kører videre som før.")
        elif action == "apply":
            self.apply_balance_calibration()
        elif action == "undo":
            self.undo_balance_calibration()
        else:
            with self.calibration_lock:
                self.balance_calibration.dismiss()
                self._save_calibration()
        return patch

    def _calibration_due(self, now: float) -> bool:
        """The optional monthly run (off by default): at night, cold enough, a month since the last result."""
        d = self.config.data
        cal = self.balance_calibration
        if not d.get("balance_calibration_monthly") or cal.running or not cal.available:
            return False
        hour = time.localtime(now).tm_hour
        if not self.CALIBRATION_NIGHT_HOURS[0] <= hour < self.CALIBRATION_NIGHT_HOURS[1]:
            return False
        last = cal.data.get("result_at")
        if isinstance(last, (int, float)) and now - float(last) < self.CALIBRATION_MONTH_S:
            return False
        tried = self._calibration_auto_tried_at
        return tried is None or now - tried >= 3600.0

    def _tick_calibration(self, now: float | None = None) -> None:
        with self.calibration_lock:
            self._tick_calibration_locked(now)

    def _tick_calibration_locked(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        cal = self.balance_calibration
        if self._fireplace_now(now):
            self._fireplace_seen_at = now
        sample, delta_t = self._calibration_sample(now)
        cal.track(delta_t, now)
        if cal.running:
            reason = (self._calibration_watch_changed() or self._calibration_blocker(sample, starting=False)
                      or cal.check(now, sample, self._stove_temperature()))
            if reason:
                self.stop_balance_calibration(reason, now)
            else:
                self._note_t1_check(sample)
                event = cal.feed(now, sample)
                if event in ("step", "done", "aborted"):
                    self._save_calibration()
                if event == "done":
                    result = self._calibration_reach(cal.data.get("result") or {})
                    cal.data["result"] = result
                    cal.data["report"] = build_report(
                        result, list(cal.data["points"]), now=now, ratio_old=cal.data.get("ratio_before"),
                        end_reason=cal.data.get("end_reason"), airflow=self._calibration_airflow(result),
                        extract_percent=cal.data.get("extract_percent"), curve=cal.data.get("curve"),
                        reference_ratio=cal.data.get("reference_ratio"), reference_source=cal.data.get("reference_source"),
                        duct_leak=self._calibration_duct_leak(), t1_check=self._t1_check_result(),
                        house_pressure_pa=self._house_pressure())
                    cal.data["undo"] = None
                    self._save_calibration()
                    self._log_change({"timestamp": now, "source": "Balancekalibrering", "changes": {},
                                      "reason": f"Kalibrering færdig: {result.get('text')}"})
                    if (cal.data.get("trigger") == "monthly" and self.config.data.get("balance_calibration_auto_apply")
                            and result.get("confidence") == "high" and cal.data["report"]["kind"] == "adjustment"
                            and cal.usable_result() is not None):
                        try:
                            self.apply_balance_calibration(now, source="Balancekalibrering (automatisk)")
                        except ControllerError as error:
                            LOG.warning("Calibrated duct ratio not applied: %s", error)
        elif self._calibration_due(now):
            self._calibration_auto_tried_at = now
            try:
                self.start_balance_calibration("monthly", now)
            except ControllerError as error:
                LOG.info("Monthly balance calibration not started: %s", error)
        self._set_calibration_hold()

    def balance_calibration_status(self, now: float | None = None) -> dict[str, object]:
        with self.calibration_lock:
            now = time.time() if now is None else now
            view = self.balance_calibration.view(now)
        view["show_delta_t"] = calibration_rules.SHOW_DELTA_T
        view["normal_level"] = self.config.normal_level()
        view["monthly"] = self.config.data.get("balance_calibration_monthly") is True
        view["auto_apply"] = self.config.data.get("balance_calibration_auto_apply") is True
        return view

    def _balance_live(self) -> dict[str, object]:
        """Learner state plus the heat balance right now (indicative, not steady)."""
        live = dict(self.balance_learner.status)
        state = self._local_state()
        t1 = self._safe_number(self._first(state, "outdoor_temp", "outdoor_temperature"), -50, 60)
        t3 = self._safe_number(self._first(state, "extract_temp", "extract_temperature"), -30, 60)
        t4 = self._safe_number(self._first(state, "exhaust_temp", "exhaust_temperature"), -50, 60)
        t2 = self.onewire.by_role("t2")
        supply_rpm = self._safe_number(self._first(state, "fan_supply_rpm", "supply_fan_rpm"), 0, 6000)
        extract_rpm = self._safe_number(self._first(state, "fan_extract_rpm", "extract_fan_rpm"), 0, 6000)
        k = side_constants(self.config.data)
        now_result = None
        if None not in (t1, t2, t3, t4, supply_rpm, extract_rpm) and t3 - t1 >= 3 and self._first(state, "bypass_active") is not True:
            now_result = balance_from_temperatures(
                t1, t2, t3, t4, supply_rpm=supply_rpm, extract_rpm=extract_rpm,
                supply_m3h=float(k["supply"]) * supply_rpm, extract_m3h=float(k["extract"]) * extract_rpm,
                power_w=self._unit_power(), idle_w=self.balance_learner.idle_power_w,
            )
        live["delta_t_now"] = round(t3 - t1, 1) if t1 is not None and t3 is not None else None
        live["excess_now_percent"] = round((1.0 / float(now_result["airflow_ratio"]) - 1.0) * 100.0, 1) if now_result else None
        live["duct_ratio_now"] = round(float(now_result["duct_ratio"]), 3) if now_result else None
        live["last"] = self.balance_learner.last_result
        return live

    def _running_excess(self) -> float | None:
        """Extract over supply in % for the fans as they run, when the ducts are known."""
        k = side_constants(self.config.data)
        if k["source"] not in ("measured", "learned"):
            return None
        supply_rpm = self._safe_number(self._first(self.gateway_state, "fan_supply_rpm", "supply_fan_rpm"), 300, 6000)
        extract_rpm = self._safe_number(self._first(self.gateway_state, "fan_extract_rpm", "extract_fan_rpm"), 300, 6000)
        if supply_rpm is None or extract_rpm is None:
            return None
        return round((float(k["extract"]) * extract_rpm / (float(k["supply"]) * supply_rpm) - 1.0) * 100.0, 1)

    def snapshot(self) -> dict[str, object]:
        self.refresh_measurements()
        self._learn_fan_curve()
        self._expire_smart_lease()
        self._evaluate_master()
        result = self.engine.resolve()
        self._note_frost_lock()
        result["controller_health"] = self.loop_health()
        result["enabled"] = True  # compatibility only; not configurable
        result.update(self.master.snapshot())
        result["fan_commissioning"] = self._fan_commissioning_snapshot(result.get("fan_commissioning"))
        result.update(self._smart_input_snapshot())
        result["co2_raw"] = self.gateway_state.get("co2_raw")
        result["co2_measured"] = self.gateway_state.get("co2")
        # Since 1.14.0-beta.32 extract_temp is the own duct sensor while it is healthy; the unit's own T3
        # stays available as raw data for comparison.
        result["extract_temp_raw"] = self._local_state().get("extract_temp_raw")
        writes_allowed = self.master.writes_allowed()
        # T2 before the afterheat coil is only a real measurement from a 1-Wire
        # sensor with the "t2" role. The unit's own T2 register just repeats
        # T2AH (fed like HCP4 did), so it is not reported as before-coil air.
        onewire_sensors = self.onewire.sensors()
        before_heater = self.onewire.by_role("t2")
        before_source = "onewire_t2" if before_heater is not None else None
        sample_age = None
        after_heater = fresh_sensor_value(self.gateway_state, "heating_coil_after_temperature")  # HAC1's T2AH
        # The air after the coil shown everywhere: the own 1-Wire sensor when chosen and healthy, else T2AH.
        supply_air, supply_air_source = self.supply_air_display()
        frost_temperature = fresh_sensor_value(self.gateway_state, "heating_coil_frost_temperature")
        outdoor = self._safe_number(
            self._first(self._local_state(), "outdoor_temp", "outdoor_temperature"), -50, 60
        )
        travel_started = self.gateway_state.get("bypass_travel_started_monotonic")
        travel_seconds = (
            round(max(0.0, time.monotonic() - float(travel_started)), 1)
            if isinstance(travel_started, (int, float))
            else None
        )
        if self.master.master == MasterArbitrator.HCP4:
            control_state = "paused_hcp4_master"
        elif self.master.master == MasterArbitrator.PI:
            control_state = "active_pi_master"
        else:
            control_state = "waiting_for_safe_master"
        result.update({
            "hardware_writes_allowed": writes_allowed,
            "hardware_control_state": control_state,
            # Only the bus master can hold the afterheat on; under HCP4 it could still be switched off.
            "afterheat_frost_lock_enforced": result.get("afterheat_frost_lock") is True and writes_allowed,
            "actual_fan_extract_percent": self._first(self.gateway_state, "fan_extract_percent", "extract_fan_percent"),
            "actual_fan_supply_percent": self._first(self.gateway_state, "fan_supply_percent", "supply_fan_percent"),
            "actual_fan_extract_rpm": self._first(self.gateway_state, "fan_extract_rpm", "extract_fan_rpm"),
            "actual_fan_supply_rpm": self._first(self.gateway_state, "fan_supply_rpm", "supply_fan_rpm"),
            "actual_unit_frost_protection": self.gateway_state.get("unit_frost_protection") is True,
            "actual_unit_frost_supply_percent": self.gateway_state.get("unit_frost_supply_percent"),
            "actual_unit_frost_source": self.gateway_state.get("unit_frost_source"),
            # Each sign on its own (1.14.0-beta.24): register 8 (True/False, None: missing or unknown), the speed.
            "actual_unit_frost_status_flag": self.gateway_state.get("unit_frost_status"),
            "actual_unit_frost_by_rpm": self.gateway_state.get("unit_frost_rpm") is True,
            "actual_unit_frost_fan_fault": self.gateway_state.get("unit_frost_fan_fault") is True,
            "unit_frost_expected_supply_rpm": self.gateway_state.get("unit_frost_expected_supply_rpm"),
            "unit_frost_protection_text": self._unit_frost_text(),
            "actual_bypass": self._first(self.gateway_state, "bypass_active"),
            "actual_bypass_raw": self._first(self.gateway_state, "bypass_raw"),
            "actual_bypass_request": self._first(self.gateway_state, "bypass_request"),
            "actual_bypass_request_raw": self._first(self.gateway_state, "bypass_request_raw"),
            "actual_bypass_travel_direction": self._first(self.gateway_state, "bypass_travel_direction"),
            "actual_bypass_travel_seconds": travel_seconds,
            "bypass_travel_expected_seconds": BYPASS_TRAVEL_SECONDS,
            "actual_fireplace": self._first(self.gateway_state, "fireplace"),
            # The unit's own filter counter (HAC1 block 1024, reset by the button on the unit).
            **{key: self.gateway_state.get(key) for key in (
                "filter_life_percent", "filter_days_remaining", "filter_status", "filter_alarm", "filter_source",
                "filter_period_months", "filter_hours_since_change", "filter_changed_at", "filter_life_raw")},
            "actual_afterheat": self._first(self.gateway_state, "afterheat_active"),
            "actual_afterheat_setpoint": self._first(self.gateway_state, "afterheat_setpoint"),
            "actual_afterheat_selection": self._first(self.gateway_state, "afterheat_selection"),
            "actual_supply_before_heater_temperature": before_heater,
            "actual_supply_before_heater_estimate": self._before_heater_estimate(),
            "onewire_sensors": onewire_sensors,
            "attic_temperature": self.onewire.by_role("attic"),
            **self._extract_duct_loss(),
            **self._extract_duct_status(),
            **self._house_pressure_snapshot(),
            "actual_supply_before_heater_temperature_source": before_source,
            "actual_supply_before_heater_age_seconds": round(sample_age, 1) if sample_age is not None else None,
            "actual_supply_air_temperature": supply_air,
            "actual_supply_air_temperature_source": supply_air_source,
            # HAC1's own after-coil sensor, kept for diagnostics (only a fallback when the 1-Wire sensor steers).
            "hac1_t2ah_temperature": after_heater,
            **self._air_source_status(onewire_sensors, before_heater, after_heater),
            "t2ah_spike_filter_enabled": self.gateway_state.get("t2ah_spike_filter_enabled") is True,
            "t2ah_rejected_samples": self.gateway_state.get("t2ah_rejected_samples", 0),
            "t2ah_last_raw_temperature": self.gateway_state.get("t2ah_last_raw_temperature"),
            "frost_rejected_samples": self.gateway_state.get("frost_rejected_samples", 0),
            **self._afterheat_valve(),
            "frost_last_raw_temperature": self.gateway_state.get("frost_last_raw_temperature"),
            "t2ah_last_raw_age_seconds": (
                round(time.monotonic() - self.gateway_state["t2ah_last_raw_sample_monotonic"], 1)
                if isinstance(self.gateway_state.get("t2ah_last_raw_sample_monotonic"), (int, float)) else None
            ),
            "actual_afterheat_frost_temperature": frost_temperature,
            # Under the frost lock the outdoor word the Pi sends HAC1 is capped below
            # the cutoff; only as bus master, under HCP4 HAC1 still sees the real T1.
            "actual_afterheat_outdoor_lockout": (
                None if outdoor is None
                else outdoor >= AFTERHEAT_OUTDOOR_CUTOFF_C
                and not (result.get("afterheat_frost_lock") is True and writes_allowed)
            ),
            "afterheat_outdoor_cutoff": AFTERHEAT_OUTDOOR_CUTOFF_C,
            "rs485_healthy": self._bus_healthy(),
            "last_tick_at": self.last_tick_at,
            "fireplace_auto_active": self.fireplace_auto_active,
            "fireplace_auto_reason": self.fireplace_auto_reason,
            "fireplace_auto_source_status": self.measuring_source_status("fireplace_auto_source"),
            "fireplace_cold_stopped": self.fireplace_cold_stopped,
            "duct_extract_source_status": self.measuring_source_status("duct_extract_source"),
            "fireplace_signal": self.fireplace_signal if self._fireplace_signal_active(time.time()) else None,
            "stove_temperature": self.engine.external.get("stove_temperature"),
            "measurement_rooms": sorted(set(self.smart_rooms) | {
                str(room["name"]) for room in self.config.data.get("room_setup") or []
                if room.get("type") != "excluded"}),
            "afterheat_room_source_used": self.afterheat_room_source_used,
            "weather": self.weather_snapshot(),
            **self.hardware_profile.fields(),
        })
        extract = self._safe_number(self._first(self._local_state(), "extract_temp", "extract_temperature"), -30, 60)
        # Standby and bonfire stop both fans: no air, so no air-side power.
        fans_stopped = result.get("standby_active") is True or result.get("bonfire_active") is True
        supply_m3h = 0.0 if fans_stopped else self._supply_airflow(result.get("effective_level"))
        result["supply_airflow_estimate_m3h"] = supply_m3h
        result["balance_live"] = self._balance_live()
        calibration = result["balance_calibration"] = self.balance_calibration_status()
        calibration_result = calibration.get("result") if isinstance(calibration.get("result"), dict) else {}
        # Flat fields for Home Assistant.
        result.update({
            "balance_calibration_state": calibration["state"],
            "balance_calibration_available": calibration["available"],
            "balance_calibration_step": calibration["step"],
            "balance_calibration_steps": calibration["steps"],
            "balance_calibration_remaining_seconds": calibration["remaining_seconds"],
            "balance_calibration_suggested_ratio": calibration_result.get("ratio"),
            "balance_calibration_confidence": calibration_result.get("confidence"),
            "balance_calibration_result_unused": calibration["usable"],
        })
        recovery_air = self.recovery_air()
        result.update(recovery_air)
        for role in ("intake", "exhaust"):
            value, age = self.onewire.reading(role)
            result[f"{role}_onewire_temperature"] = (
                round(float(value), 2) if value is not None and age is not None and age <= self.AIR_ROLE_STALE_S else None)
        result["balance_running_excess_percent"] = None if fans_stopped else self._running_excess()
        fresh_power = self.unit_power_until is not None and time.time() <= self.unit_power_until
        result["unit_power_w"] = self.unit_power_w if fresh_power else None
        result.update(self.diagnostics.result)
        result["change_log"] = list(reversed(self.change_log[-50:]))
        fresh_energy = self.energy_signals_until is not None and time.time() <= self.energy_signals_until
        for field in ("unit_energy_measured_today_kwh", "electricity_price_dkk_kwh", "heat_price_dkk_kwh"):
            result[field] = self.energy_signals.get(field) if fresh_energy else None
        with self.engine.lock:
            self.engine.external["electricity_price_dkk_kwh"] = result["electricity_price_dkk_kwh"]
        result.update(supply_air_metrics(
            # The own intake duct sensor (role "intake") stands in for T1 while it is healthy (1.14.0-beta.34).
            recovery_air["recovery_outdoor_temperature"], extract, before_heater, supply_air, supply_m3h,
            self._first(self.gateway_state, "bypass_active") is True,
            float(self.config.data.get("t2_offset_k") or 0.0),
        ))
        result["t2_offset_k"] = self.config.data.get("t2_offset_k", 0.0)
        result.update(dry_air_stats(
            result, airflow_m3h=supply_m3h,
            airflow_without_m3h=self._dry_airflow_without(result, supply_m3h),
            bypass_open=self._first(self.gateway_state, "bypass_active") is True))
        try:
            # Read-only: the afterheat model, prediction and performance for Home Assistant.
            result["afterheat_ha"] = self.engine.afterheat_pilot.ha_block(result, time.time())
        except Exception:  # noqa: BLE001 - an exposure bug never stops the snapshot
            LOG.exception("Afterheat HA block failed")
            result["afterheat_ha"] = None
        return result

    def _dry_airflow_without(self, result: dict, supply_m3h: float | None) -> float | None:
        """Supply airflow at the level that would have run without the dry-air cap (skøn).

        The live estimate scaled by the planned airflow of the two levels, so a
        slow fan or boost scales both alike. None while nothing is capped.
        """
        uncapped, level = result.get("dry_uncapped_level"), result.get("effective_level")
        if supply_m3h is None or not isinstance(uncapped, int) or not isinstance(level, int) or uncapped <= level:
            return None
        try:
            levels = self.config.airflow_plan()["levels"]
            planned, planned_without = float(levels[level]["supply_m3h"]), float(levels[uncapped]["supply_m3h"])
        except (KeyError, TypeError, ValueError):
            return None
        return round(supply_m3h * planned_without / planned, 1) if planned > 0 else None

    def _supply_airflow(self, level: object) -> float | None:
        """Supply airflow for the running level, corrected by the real fan speed.

        The level's planned airflow (measured if entered, else from the fan
        profile) is scaled by actual/expected supply rpm (fan law), so boost,
        fireplace or a slow fan are reflected instead of the nominal level.
        """
        try:
            planned = float(self.config.airflow_plan()["levels"][int(level)]["supply_m3h"])
            percent = float(self.config.data["profiles"][int(level)]["supply"])
        except (KeyError, TypeError, ValueError):
            return None
        rpm = self._safe_number(self._first(self.gateway_state, "fan_supply_rpm", "supply_fan_rpm"), 1, 5000)
        curve = fan_curve(self.config.data)
        expected = float(curve["rpm_at_0"]) + float(curve["rpm_per_percent"]) * percent
        if rpm is None or expected <= 0:
            return planned
        return round(planned * rpm / expected, 1)

    def _before_heater_estimate(self) -> float | None:
        """T2 estimate from T1, T3 and the recovery measured on the extract side."""
        t1 = self._safe_number(self._first(self._local_state(), "outdoor_temp", "outdoor_temperature"), -50, 60)
        t3 = self._safe_number(self._first(self._local_state(), "extract_temp", "extract_temperature"), -30, 60)
        t4 = self._safe_number(self._first(self._local_state(), "exhaust_temp", "exhaust_temperature"), -50, 60)
        bypass = self._first(self.gateway_state, "bypass_active") is True
        recovery = None
        if t1 is not None and t3 is not None and t4 is not None and abs(t3 - t1) >= 0.5 and not bypass:
            share = (t3 - t4) / (t3 - t1) * 100
            recovery = share if 0 <= share <= 105 else None
        return _round1(supply_after_core(t1, t3, recovery, bypass))

    def _record_change(self, before: dict[str, object], patch: dict[str, object], source: str) -> None:
        """Keep who changed which setting from what to what (never breaks control)."""
        after = self.config.data
        changes = {
            key: [before.get(key), after.get(key)]
            for key in patch
            if key in after and before.get(key) != after.get(key)
        }
        if not changes:
            return
        if "room_setup" in changes:
            # The whole room list is too long for the log; keep a short summary.
            changes["room_setup"] = [self._rooms_summary(value) for value in changes["room_setup"]]
        self._log_change({"timestamp": time.time(), "source": source, "changes": changes})

    @staticmethod
    def _rooms_summary(rooms: object) -> str:
        if not isinstance(rooms, list):
            return "—"
        active = [room for room in rooms if isinstance(room, dict) and room.get("type") != "excluded" and room.get("enabled", True)]
        return f"{len(rooms)} rum ({len(active)} aktive)"

    def _note_frost_lock(self) -> None:
        """Write the frost lock engaging or releasing to the change log."""
        if getattr(self.engine, "cool_stopped_by_frost", False):
            self.engine.cool_stopped_by_frost = False
            self._log_change({"timestamp": time.time(), "source": "Frostsikring",
                              "changes": {"cool_boost_minutes": [None, 0]}, "reason": "Køl stoppet: frostsikring"})
        if getattr(self.engine, "bypass_closed_by_frost", False):
            self.engine.bypass_closed_by_frost = False
            self._log_change({"timestamp": time.time(), "source": "Frostsikring",
                              "changes": {"bypass": ["on", "off"]}, "reason": "Bypass lukket: frostsikring"})
        active = self.engine.frost_lock_active
        previous, self._frost_lock_logged = self._frost_lock_logged, active
        if previous is None or previous == active:
            return
        event = {"timestamp": time.time(), "source": "Frostsikring",
                 "changes": {"afterheat_frost_lock": [previous, active]}}
        if self.engine.frost_lock_reason:
            event["reason"] = self.engine.frost_lock_reason
        self._log_change(event)
        if active:
            LOG.warning("Afterheat frost lock engaged: %s", self.engine.frost_lock_reason)
        else:
            LOG.warning("Afterheat frost lock released")

    def _log_change(self, event: dict[str, object]) -> None:
        source, changes = event["source"], event["changes"]
        self.change_log.append(event)
        del self.change_log[:-50]
        try:
            self.change_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.change_log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass
        LOG.info("Setting changed by %s: %s", source, changes)

    def configure(self, patch: dict[str, object], *, apply: bool = True, source: str = "api") -> dict[str, object]:
        if "enabled" in patch:
            raise ControllerError("Pi-controlleren kan ikke slås fra; HCP4 master-detektion styrer automatisk overtagelse")
        patch = self._fan_commissioning_actions(patch)
        patch = self._t3_suggestion_actions(patch)
        patch = self._balance_calibration_actions(patch)
        if "pressure_baseline_action" in patch:
            action = str(patch.get("pressure_baseline_action") or "").strip().lower()
            patch = {k: v for k, v in patch.items() if k != "pressure_baseline_action"}
            if action == "set_now":
                trend = self._pressure_trend_snapshot(force=True)
                ref = trend.get("pressure_trend_current_pa")
                if ref is None:
                    ref = self._compensated_house_pressure_snapshot().get("house_pressure_pa")
                if ref is None:
                    raise ControllerError("Ingen gyldig trykmåling at gemme som udgangspunkt endnu.")
                patch["pressure_baseline_pa"] = round(float(ref), 2)
            elif action == "clear":
                patch["pressure_baseline_pa"] = None
            else:
                raise ControllerError("pressure_baseline_action skal være set_now eller clear")
            self._pressure_trend_cache = None
        if "pressure_baseline_pa" in patch:
            self._pressure_trend_cache = None
        if not patch:
            return self.snapshot()
        before = json.loads(json.dumps(self.config.data, default=str))
        self.config.configure(patch)
        if fan_commissioning.SAVE_KEY in patch:
            self.fan_commissioning_captures = {}
        self._record_change(before, patch, source)
        self.config.data["enabled"] = True
        if self.balance_calibration.running:
            # The owner's own change ends a running calibration at once (not only at the next tick).
            reason = self._calibration_watch_changed()
            if reason:
                self.stop_balance_calibration(reason)
        fireplace_off = patch.get("fireplace") is False or patch.get("fireplace_minutes") in (0, "0")
        if fireplace_off and self.fireplace_auto_active:
            self.fireplace_auto_active = False
            self.fireplace_auto_blocked = True
            self.fireplace_auto_reason = "blocked_until_clear"
        self._evaluate_master()
        # T3/T5 are stored locally and the coil type only changes the drawing.
        hardware_patch = set(patch) - {"t3_setpoint", "t5_setpoint", "afterheat_coil", "afterheat_coil_choice", fan_commissioning.SAVE_KEY}
        if fan_commissioning.SAVE_KEY in patch and patch[fan_commissioning.SAVE_KEY].get("source") != "confirmed_current":
            hardware_patch.add("fan_settings")
        if apply and hardware_patch and self.hardware_writes_allowed():
            self.apply_once()
        return self.snapshot()

    def _fan_commissioning_actions(self, patch: dict[str, object]) -> dict[str, object]:
        """Fetch a step from the HCP 4, and put the fetched step 3 into a save from the bus."""
        if not isinstance(patch, dict):
            return patch
        patch = dict(patch)
        if fan_commissioning.CAPTURE_KEY in patch:
            step = patch.pop(fan_commissioning.CAPTURE_KEY)
            try:
                self.fan_commissioning_captures = fan_commissioning.capture(
                    step, self.master.hcp4_fan_writes(), self.fan_commissioning_captures)
            except ValueError as error:
                raise ControllerError(str(error)) from error
        save = patch.get(fan_commissioning.SAVE_KEY)
        if isinstance(save, dict) and save.get("source") == "hcp4_bus":
            # Only values the Pi itself saw on the bus count as fetched from the HCP 4.
            top = self.fan_commissioning_captures.get("step3")
            if not top:
                raise ControllerError("Hent trin 3 fra HCP 4 først: tryk på knappen på HCP 4, til lampen for trin 3 lyser, vent 15 sekunder, og tryk Hent.")
            offset = save.get("offset")
            if offset in (None, ""):
                derived, _ = fan_commissioning.derive_offset(self.fan_commissioning_captures)
                offset = derived
            four = self.fan_commissioning_captures.get("step4")
            patch[fan_commissioning.SAVE_KEY] = {
                "source": "hcp4_bus", "supply": top["supply"], "extract": top["extract"], "offset": offset,
                "rebuild_six": save.get("rebuild_six") is True,
                # A step 4 fetched from the HCP 4 wins over the rule (higher fan 100, same difference).
                "step4": {"supply": four["supply"], "extract": four["extract"]} if four else None,
            }
        return patch

    def _fan_commissioning_snapshot(self, record: object) -> dict[str, object]:
        result = dict(record) if isinstance(record, dict) else {}
        captures = {key: dict(value) for key, value in self.fan_commissioning_captures.items()}
        offset, warnings = fan_commissioning.derive_offset(captures)
        result["captured"] = captures
        result["derived_offset"] = offset
        result["warnings"] = warnings + fan_commissioning.capture_warnings(captures)
        result["bus"] = self.master.hcp4_fan_writes()
        result["capture_max_age_seconds"] = fan_commissioning.CAPTURE_MAX_AGE_S
        result["capture_stable_seconds"] = fan_commissioning.CAPTURE_STABLE_S
        result["settle_seconds_left"] = fan_commissioning.settle_seconds_left(result["bus"])
        return result

    def heartbeat(self, demand: str = "normal") -> dict[str, object]:
        # Kept for backwards compatibility with old HA beta clients. New HA
        # sends raw room observations through /api/controller/inputs.
        self.config.heartbeat(demand)
        self._evaluate_master()
        if self.config.data["mode"] == "smart_auto" and self.hardware_writes_allowed():
            self.apply_once()
        return self.snapshot()

    def apply_once(self) -> dict[str, object]:
        with self.apply_lock:
            self.refresh_measurements()
            self._update_fireplace_auto()
            self._expire_smart_lease()
            if self.config.data.get("mode") == "smart_auto" and self._smart_inputs_fresh():
                self._recalculate_smart_demand()
            self._evaluate_master()
            self.engine.resolve()
            self._update_overpressure()
            if not self.master.writes_allowed():
                self.engine.resolve()
                self.engine.want_valve("Pi er ikke master", keep_hold=self._master_pending())
                self.last_tick_at = time.time()
                return self.snapshot()
            self._reassert_drifted_outputs()
            state = self.engine.apply()
            self.last_tick_at = time.time()
            return state

    # The unit must show the written fan pair / bypass request this long
    # before the Pi writes it again (polls run every 3-10 s).
    DRIFT_REASSERT_SECONDS = 30.0
    # A unit that keeps undoing the value is not fought: at most once per 10 min.
    DRIFT_REASSERT_MIN_INTERVAL_SECONDS = 600.0

    def _reassert_drifted_outputs(self, now: float | None = None) -> None:
        """Write the fan pair and bypass again when the unit no longer shows them.

        Only the unit's own frost protection (extract kept, supply lowered) is
        left alone; fireplace and standby own the fans while they run. A
        panel change makes HCP4 master, which already clears last_applied.
        """
        now = time.monotonic() if now is None else now
        drift = getattr(self, "_drift_since", None)
        if drift is None:
            drift = self._drift_since = {}
        state, applied = self.gateway_state, self.engine.last_applied
        if state.get("gateway_mode") == "mk2_controller":
            return
        special = (applied.get("fireplace") is True or applied.get("standby") is True
                   or state.get("fireplace_gateway") == "ON")

        def number(value: object) -> bool:
            return isinstance(value, (int, float)) and not isinstance(value, bool)

        want = applied.get("fan_pair")
        actual = (state.get("fan_extract_percent"), state.get("fan_supply_percent"))
        pair_drift = (
            not special and isinstance(want, tuple) and len(want) == 2
            and all(number(value) for value in actual)
            and (int(actual[0]), int(actual[1])) != (int(want[0]), int(want[1]))
            and state.get("unit_frost_protection") is not True
            and not unit_frost_signs.readback_frost(
                (int(want[0]), int(want[1])), (int(actual[0]), int(actual[1])), state)
        )
        want_bypass = applied.get("bypass")
        actual_bypass = state.get("bypass_request")
        bypass_drift = (
            not special and want_bypass in ("on", "off") and actual_bypass in ("ON", "OFF")
            and actual_bypass.lower() != want_bypass
        )
        for key, drifted, shown in (("fan_pair", pair_drift, actual), ("bypass", bypass_drift, actual_bypass)):
            if not drifted:
                drift.pop(key, None)
                continue
            since = drift.setdefault(key, now)
            last = drift.get(f"{key}_reasserted")
            if now - since >= self.DRIFT_REASSERT_SECONDS and (
                    last is None or now - last >= self.DRIFT_REASSERT_MIN_INTERVAL_SECONDS):
                drift.pop(key, None)
                drift[f"{key}_reasserted"] = now
                LOG.warning("Anlægget mistede indstillingen %s (Pi skrev %s, anlægget viser %s); skrives igen",
                            key, applied.get(key), shown)
                applied.pop(key, None)

    def _unit_frost_text(self) -> str | None:
        """Plain Danish line for the WebUI while the unit's frost protection holds the supply back."""
        state = self.gateway_state
        if state.get("unit_frost_protection") is not True:
            return None
        text = "Anlæggets frostsikring skruer ned for tilluften, så veksleren ikke fryser til"
        held = state.get("unit_frost_supply_percent")
        applied = self.engine.last_applied.get("fan_pair")
        wanted = (applied[1] if isinstance(applied, tuple) and len(applied) == 2
                  else self._first(state, "fan_supply_percent", "supply_fan_percent"))
        if isinstance(held, (int, float)) and isinstance(wanted, (int, float)) and held < wanted:
            text += f". Tilluften kører nu ca. {int(held)} % i stedet for {int(wanted)} %"
        return text

    def _update_unit_frost(self, now: float | None = None) -> None:
        """Recognise the unit's frost reduction and report it with the readback one.

        The MK1 keeps register 67 at the Pi's value and only holds the motor back,
        so the readback check in the gateway never sees it (2026-12-10). Register 8
        (the unit's status word) says it first: 5 while the unit reduces the supply,
        2 otherwise (confirmed 2026-12-11); the supply fan's speed (unit_frost.py) is
        the reserve while register 8 is missing or unknown. The result goes into the
        shared state, so history, diagnostics, the afterheat and the WebUI all see
        unit_frost_protection (and which sign said it: unit_frost_source).
        """
        now = time.time() if now is None else now
        state = self.gateway_state
        supply_percent = self._first(state, "fan_supply_percent", "supply_fan_percent")
        supply_rpm = self._first(state, "fan_supply_rpm", "supply_fan_rpm")
        if state.get("gateway_mode") == "mk2_controller":
            result = self.unit_frost.reset()
            combined = unit_frost_signs.combine(None, result, None)
        else:
            applied = self.engine.last_applied
            quiet = (applied.get("fireplace") is True or applied.get("standby") is True
                     or state.get("fireplace_gateway") == "ON" or state.get("fireplace") is True
                     or bool(state.get("bypass_travel_direction")) or state.get("bypass_active") is True)
            local = self._local_state()
            result = self.unit_frost.update(
                supply_percent=supply_percent, supply_rpm=supply_rpm,
                extract_percent=self._first(state, "fan_extract_percent", "extract_fan_percent"),
                extract_rpm=self._first(state, "fan_extract_rpm", "extract_fan_rpm"),
                t1=self._safe_number(self._first(local, "outdoor_temp", "outdoor_temperature"), -50, 60),
                t4=self._safe_number(self._first(local, "exhaust_temp", "exhaust_temperature"), -50, 60),
                quiet=quiet, rpm_ref=self.diagnostics.rpm_ref, now=now)
            hold = unit_frost_signs.supply_hold(supply_percent, supply_rpm, self.diagnostics.rpm_ref)
            combined = unit_frost_signs.combine(state.get("status_code"), result, hold)
        by_rpm = result["active"] is True
        if by_rpm != (state.get("unit_frost_rpm") is True):
            if by_rpm:
                LOG.info("The unit's frost protection holds the supply fan back: %s rpm, normal %s rpm (about %s %%)",
                         state.get("fan_supply_rpm"), result["expected_rpm"], result["supply_percent"])
            else:
                LOG.info("The unit's frost protection no longer holds the supply fan back")
        held = combined["active"] is True
        if held != (state.get("unit_frost_held") is True) or combined["source"] != state.get("unit_frost_held_source"):
            if held:
                LOG.info("Unit frost reduction on (%s): supply %s %% at %s rpm, about %s %%",
                         "status code 5" if combined["source"] == "status" else "supply speed",
                         supply_percent, supply_rpm, combined["supply_percent"])
            elif state.get("unit_frost_held") is True:
                LOG.info("Unit frost reduction over (status code %s)", state.get("status_code"))
        if combined["fan_fault"] and state.get("unit_frost_fan_fault") is not True:
            LOG.warning("Status code 5, but the supply fan runs far below even the frost speed (%s rpm): "
                        "treated as a fan fault", supply_rpm)
        state["unit_frost_rpm"] = by_rpm
        state["unit_frost_rpm_percent"] = result["supply_percent"] if by_rpm else None
        state["unit_frost_expected_supply_rpm"] = result["expected_rpm"]
        state["unit_frost_status"] = combined["status"]
        state["unit_frost_fan_fault"] = combined["fan_fault"]
        state["unit_frost_held"] = held
        state["unit_frost_held_percent"] = combined["supply_percent"]
        state["unit_frost_held_source"] = combined["source"]
        readback = state.get("unit_frost_readback") is True
        state["unit_frost_protection"] = readback or held
        state["unit_frost_supply_percent"] = (
            state.get("unit_frost_readback_percent") if readback else combined["supply_percent"] if held else None)
        state["unit_frost_source"] = "readback" if readback else combined["source"] if held else None

    def tick(self) -> None:
        self.refresh_measurements()
        try:
            self._update_unit_frost()
        except Exception as error:  # measuring must never stop the controller
            LOG.warning("Unit frost detection failed: %s", error)
        try:
            self._observe_balance()
        except Exception as error:  # measuring must never stop the controller
            LOG.warning("Heat balance update failed: %s", error)
        try:
            self._observe_t3_offset()
        except Exception as error:  # measuring must never stop the controller
            LOG.warning("T3 correction learning failed: %s", error)
        try:
            self._tick_calibration()
        except Exception as error:  # the calibration must never stop the controller
            LOG.exception("Balance calibration failed: %s", error)
            self.engine.calibration_hold = None
        self._update_fireplace_auto()
        self._expire_smart_lease()
        if self.config.data.get("mode") == "smart_auto" and self._smart_inputs_fresh():
            self._recalculate_smart_demand()
        self._evaluate_master()
        if not self.master.writes_allowed():
            with self.apply_lock:
                self._update_overpressure()
            self._publish_history_values(self.engine.resolve())
            self.engine.want_valve("Pi er ikke master", keep_hold=self._master_pending())
            self._note_frost_lock()
            self._note_valve_events()
            self.last_tick_at = time.time()
            return
        try:
            self._publish_history_values(self.apply_once())
        except Exception as error:
            # A missed ack is retried on the next refresh; one line per
            # 15 minutes keeps the journal readable.
            message = str(error)
            now = time.time()
            if message != self._write_error_message or now - self._write_error_logged_at >= 900:
                suffix = f" (x{self._write_error_count + 1} since last log)" if self._write_error_count else ""
                LOG.error("Controller write failed: %s%s", message, suffix)
                self._write_error_message, self._write_error_logged_at, self._write_error_count = message, now, 0
            else:
                self._write_error_count += 1
            self.last_tick_at = time.time()
        self._note_frost_lock()
        self._note_valve_events()

    def _run(self) -> None:
        LOG.info("Local HCH controller runtime started (automatic master=%s)", self.master.master)
        while not self.stop_event.is_set():
            try:
                self.tick()
                self.last_successful_tick_monotonic = time.monotonic()
                self.loop_error = None
                if time.time() - self.diagnostics_at >= 10:
                    self.update_diagnostics()
            except Exception as error:
                message = f"{type(error).__name__}: {error}"
                self.loop_failures += 1
                if message != self.loop_error or time.monotonic() - self._loop_error_logged_at >= 900:
                    LOG.exception("Controller cycle failed; will retry: %s", message)
                    self._loop_error_logged_at = time.monotonic()
                self.loop_error = message
            self._expire_history_values()
            self.stop_event.wait(self.tick_seconds)
        try:
            self.diagnostics.save()
        except OSError:
            LOG.exception("Unable to persist diagnostics on shutdown")
        self.save_afterheat_store()

    def save_afterheat_store(self) -> None:
        """Save the afterheat store (and today's afterheat kWh) on stop.

        It is otherwise saved every 10 min, so a restart brought back an older
        energy_today_kwh and Home Assistant saw the day's total drop (Claude AI,
        2026-12-02). The gateway calls it again once the web server has stopped,
        so the last total Home Assistant read is the one saved.
        """
        pilot = getattr(self.engine, "afterheat_pilot", None)
        control = getattr(pilot, "control", None)
        if control is None:
            return
        try:
            control.save(time.time(), force=True)
        except Exception:  # noqa: BLE001 - shutdown must finish
            LOG.exception("Unable to persist the afterheat store on shutdown")

    def update_diagnostics(self, now: float | None = None) -> dict[str, object]:
        """Feed the diagnostics with the current snapshot and the raw unit temperatures."""
        self.diagnostics_at = time.time() if now is None else now
        try:
            feed = self.snapshot()
            state = self._local_state()
            feed.update({
                "outdoor_temperature": self._safe_number(self._first(state, "outdoor_temp", "outdoor_temperature"), -50, 60),
                # The extract temperature: the own duct sensor when healthy, else the unit's raw T3 (1.14.0-beta.32).
                "extract_temperature": self._safe_number(self._first(state, "extract_temp", "extract_temperature"), -30, 60),
                "extract_recovery_temperature": self.extract_air_measured()[0],
                # The unit's own T3, for the check that the unit's sensors do not stand still.
                "extract_temperature_raw": self._t3_raw(),
                "exhaust_temperature": self._safe_number(self._first(state, "exhaust_temp", "exhaust_temperature"), -50, 60),
                # T1/T4 for the recovery figures: the own intake/exhaust duct sensors while healthy (1.14.0-beta.34).
                **{key: value for key, value in self.recovery_air().items()
                   if key in ("recovery_outdoor_temperature", "recovery_exhaust_temperature")},
                "filter_life_percent": state.get("filter_life_percent"),
                "filter_hours_since_change": state.get("filter_hours_since_change"),
                "unit_co2": self._safe_number(self._first(state, "co2"), 250, 10000),
                "coil_frost_temperature": self._safe_number(
                    fresh_sensor_value(state, "heating_coil_frost_temperature"), -50, 100),
                "water_flow_temperature": self.onewire.by_role("water_flow"),
                "water_return_temperature": self.onewire.by_role("water_return"),
                "heating_coil_after_temperature": self._safe_number(
                    state.get("heating_coil_after_temperature"), -30, 80),
                "afterheat_status_stale": self.gateway_state.get("afterheat_status_stale") is True,
                **self.pi_health.read(),
                **self._history_recording(),
            })
            self._note_pilot_events(feed)
            return self.diagnostics.update(feed, now)
        except Exception as error:  # diagnostics must never stop the controller
            LOG.warning("Diagnostics update failed: %s", error)
            return {}

    def restore_outdoor_history(self, samples: list[tuple[float, float | None]], now: float | None = None) -> None:
        """Rebuild the outdoor season (daily means, today so far) from the stored history after a restart."""
        try:
            history = self.engine.outdoor_history
            if history.rebuild(samples, time.time() if now is None else now):
                with self.config.lock:
                    self.config.data["outdoor_daily_means"] = [list(day) for day in history.days]
                    self.config.save()
        except Exception as error:  # noqa: BLE001 - the season is a convenience, never stops the start
            LOG.warning("Outdoor season not restored from the history: %s", error)

    def _history_recording(self) -> dict[str, object]:
        """Whether the history is being recorded (None when the dashboard has not said)."""
        provider = self.history_status_provider
        if provider is None:
            return {"history_recording_available": None}
        try:
            status = provider() or {}
            return {"history_recording_available": status.get("available") is True}
        except Exception:  # noqa: BLE001 - a status read never stops the diagnostics
            return {"history_recording_available": None}

    def _note_pilot_events(self, feed: dict[str, object]) -> None:
        """Write each fall back to HAC1's own control to the change log (it was only in the journal)."""
        pilot = getattr(self.engine, "afterheat_pilot", None)
        times = getattr(pilot, "fallback_times", None)
        if times is None:
            return
        total = len(times)
        if total > self._pilot_fallbacks_logged:
            self._log_change({"timestamp": time.time(), "source": "Eftervarme",
                              "changes": {"afterheat_fallback": [False, True]},
                              "reason": getattr(pilot, "fallback_reason", None) or "Tilbage til HAC1's egen styring"})
        self._pilot_fallbacks_logged = total

    def _note_valve_events(self) -> None:
        """Write the Shelly valve taking over and handing back to HAC1 to the change log."""
        with self.engine.lock:
            events = self.engine.afterheat_valve.drain_events()
        for wall, old, new, reason in events:
            self._log_change({"timestamp": wall or time.time(), "source": "Eftervarme",
                              "changes": {"afterheat_valve_state": [old, new]}, "reason": reason})

    def _expire_history_values(self) -> None:
        """Mark the afterheat values in the history stale when they have not been refreshed.

        They are published after every successful controller pass. If passes fail for a while
        (an error in the write path) the last values would otherwise be recorded for hours
        (56 h on 2026-11-22..24): None is recorded instead and the diagnostics say so.
        """
        at = self._history_published_at
        if at is None or time.monotonic() - at <= max(HISTORY_STALE_SECONDS, 6 * self.tick_seconds):
            return
        for key in (*self.HISTORY_KEYS, "afterheat_context"):
            self.gateway_state[key] = None
        self.gateway_state["afterheat_status_stale"] = True

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.started_monotonic = time.monotonic()
        self.thread = threading.Thread(target=self._run, name="hch-controller", daemon=True)
        self.thread.start()
        self.onewire.start()
        self.house_pressure.start()
        self.valve_driver.start()

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=self.tick_seconds + 2)
            self.thread = None
        try:
            self.house_pressure.stop()
        except Exception:  # noqa: BLE001 - shutdown must finish
            LOG.exception("Unable to stop the pressure meter reader")
        # The Shelly off once more (the relay gives the valve back to HAC1) before the gateway
        # restores HAC1's own setpoint (run() and run_mk2() both stop the runtime first). The
        # driver's stop is bounded (shelly_valve.STOP_DEADLINE_S, 10 s), so join + stop stay well
        # inside the gateway's hard-exit time and the restore still runs.
        # A planned stop while the law drives steadily: the Shelly keeps its opening over the restart instead
        # (afterheat_valve.STOP_HOLD_S, its own timer the net), so HAC1's own level never drives the gap.
        try:
            hold = self.engine.valve_stop_hold()
        except Exception:  # noqa: BLE001 - shutdown must finish; off is the fallback
            LOG.exception("Unable to keep the Shelly valve's opening on stop")
            hold = None
        try:
            self.valve_driver.stop(hold=hold)
        except Exception:  # noqa: BLE001 - shutdown must finish; the Shelly's own timer is the net
            LOG.exception("Unable to turn the Shelly valve off on stop")
        try:
            self.t3_offset_learner.save(time.time())
        except Exception:  # noqa: BLE001 - shutdown must finish
            LOG.exception("Unable to save the T3 correction learning on stop")


__all__ = ["ControllerRuntime", "ControllerError", "HardwareAdapter"]
