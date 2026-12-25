"""The afterheat valve driven steplessly by the Pi through a Shelly 0-10 V dimmer (1.14.0-beta.8 .. beta.11).

A changeover relay on the Shelly's switched output decides who drives the valve: Shelly off,
HAC1's own 0-10 V; Shelly on, the Shelly's. This module is pure logic (no I/O):

* ``ValveLaw``: the control law. A PI on a Smith predictor with the shared coil model's
  feed-forward, fan/water gain schedule and lift linearisation, slew limits, anti-windup and
  a 0.1 % output with 0.3 % hysteresis. It never sends 0 (that turns the Shelly off). A takeover
  starts from the model's steady opening, else HAC1's mean opening while it drove (1.14.0-beta.9).
  With a Shelly firmware that takes whole percent only (the driver reports ``resolution`` 1) the
  output is whole percent, rounded half up, with 0.65 % hysteresis (1.14.0-beta.10): the output in
  force is then exactly what the Shelly has, so the predictor sees the real opening.
  Optionally (``pulse``, 1.14.0-beta.11, off by default) the valve pulses at its seat: between a
  surely closed and a surely open whole percent, for the share of each period that gives the PI's
  continuous opening (the valve sticks at its seat and has play, so a steady small opening cannot
  be held). A dip filter holds the air sensor's short downward glitches, and `low` lowers itself
  when the valve did not close there.
  The valve's motor runs at a finite speed (1.14.0-beta.19): the law keeps an estimate of where it
  is (``track_motor``) and sizes each pulse to it (``pulse_on_time``): the opening-seconds above the
  opening point, the ramps up and down included, match what an instant valve would give for the
  duty; any shortfall or excess goes into the carry. 0 s/% is the instant valve of beta.11.
  The owner may measure where the valve starts to pass water and how much heat each % above that
  gives (valve_crack_test.CrackTest, run by the supervisor while the law stands aside); the result
  is only a suggestion.
* ``ValveSupervisor``: when the Shelly may drive and when it hands back to HAC1 (the table in
  the design: settings, Køl, master, stale values, frost, a Shelly that does not answer or obey,
  a relay that does not pull, a fault in the law). It also keeps HAC1's setpoint next to the
  Shelly's opening (``shadow_setpoint``) so HAC1 lands softly whenever it takes over.
* ``shadow_setpoint``: the whole-degree setpoint that keeps HAC1's own level near the valve.

The HTTP side (gateway/shelly_valve.py) runs in its own thread; the supervisor only reads the
link's report (ages and counters), never the network.
"""
from __future__ import annotations

import json
import logging
import math
import os
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from afterheat_control import (HARD_FLOOR_DEFAULT_K, SOFT_FLOOR_DEFAULT_K, WARM_BIAS_K, CoilModel,
                               clamp, danish, interp, inverse, num)
from afterheat_pilot import (FROST_TARGET_MARGIN_K, LEVEL_MAX, PI_GAIN_DEFAULT, PI_INTEGRAL_MINUTES_DEFAULT,
                             SETPOINT_MAX, SETPOINT_MIN, STALE_S, SUMMER_EXTRACT_C, SUMMER_OUTDOOR_C, AfterheatPilot,
                             PilotInputs, hac1_action, hac1_setpoint)
from afterheat_pulse_auto import PERIOD_START_S as PULSE_AUTO_START_S, PulseTuner
from shelly_valve import WHOLE_HYSTERESIS, round_whole
from valve_crack_test import ABORT_OVER_TARGET_K, FAN_CHANGE_PERCENT, START_OVER_TARGET_K, CrackTest

LOG = logging.getLogger("afterheat-valve")

ACTUATORS = ("hac1", "shelly")
ACTUATOR_DEFAULT = "hac1"

# ------------------------------------------------------------------ the law
UPDATE_S = 4.0                # at most one update this often
DT_MAX_S = 10.0               # a longer gap counts as this
COLD_WEIGHT = 1.5             # an error on the cold side costs this much more
KP_GAIN_RANGE = (0.3, 2.0)    # the owner's gain, clamped
KP_TAU_REF_S = 150.0          # Kp = gain * tau_up / KP_TAU_REF_S (about 0.73 with the prior)
TI_MINUTES_RANGE = (1.0, 20.0)
Y_FILTER_S = 20.0             # small wiggles of the measured air are smoothed this much for the PI ...
Y_NOISE_K = 0.15              # ... a move larger than this passes at once
SLEW_K_PER_MIN = 1.0          # the air may be moved this fast by the valve (K/min) ...
SLEW_LEARNING_SHARE = 0.5     # ... upwards only half as fast while the coil model is still learning (1.14.0-beta.19:
                              # after "Lær forfra" the prior's lift table may be steeper or flatter than the coil)
SLEW_COLD_K_PER_MIN = 4.0     # ... upwards this fast while it is too cold
SLEW_HOT_K_PER_MIN = 4.0      # ... and downwards this fast while it is clearly too warm (1.14.0-beta.17)
HOT_K = 1.0                   # clearly too warm: the air, also as predicted, this far above what the law aims at ...
HOT_HOLD_S = 30.0             # ... for this long (a false high reading of up to ~15 s, held 15 s more by the dip filter, is not enough)
HOT_BLEED_S = 90.0            # while clearly too warm a positive integral fades with this time constant
SLEW_PERCENT_PER_MIN = 15.0   # and the valve at most this many % a minute
OUTPUT_MIN_PERCENT = 1.0      # 0 % turns the Shelly off (= HAC1 drives): 1 % is "closed"
OUTPUT_STEP = 0.1             # the valve is set in 0.1 % (the Shelly reads it back exactly)
OUTPUT_HYSTERESIS = 0.3       # a new opening only when the wish moved this far from the one in force
WHOLE_STEP = 1.0              # firmware 2.x takes whole percent only (the driver's resolution 1): then
                              # whole percent with shelly_valve.WHOLE_HYSTERESIS (0.65), as the driver
FROST_MIN_PERCENT = 10.0      # under the frost lock with a cold coil (HAC1's level 1)
FROST_GUARD_PERCENT = 20.0    # while the frost sensor is within FROST_GUARD_K of the frost limit
FROST_GUARD_K = 4.0
FROST_RAISE_MARGIN_K = 0.2    # air under ceil(frost floor) + this: open 2 % more every update
FROST_RAISE_PERCENT = 2.0
# The opening-point measurement under the frost lock: the colder after-coil reading must stay at or above this,
# or it stops. 1.14.0-beta.24 used ceil(frost floor) + 1 K (19 °C at an 18 °C floor), but with the valve closed the
# air falls towards T2 (about 18-19 °C behind the exchanger in winter), so the measurement could never finish
# (1.14.0-beta.26). The coil itself is guarded by the frost sensor and the warm-coil rule above; this only keeps
# the air well clear of anything near freezing while the valve is held low for a few minutes.
CRACK_AIR_MIN_C = 14.0
AIR_STEER_DOWN_C = 29.0       # the air after the coil: from here never open more ...
AIR_MAX_C = 30.0              # ... and from here close every update
AIR_TARGET_MAX_C = 28.0       # the law never aims higher than this
CEILING_STEP_PERCENT = 1.0

# ------------------------------------------------- pulses at the seat (1.14.0-beta.11)
# The valve sticks at its seat and has about 2 % play: a steady opening just above the seat cannot be
# held (live 2026-12-09: a 10-14 min cycle, air 20.5-23.5 °C), and whole percent (firmware 2.x) is far
# too coarse for it anyway. In the zone between `low` (surely closed) and `high` (surely open) the PI's
# continuous opening u becomes short pulses: `high` for (u - low) / (high - low) of each period, `low`
# the rest. The coil's lags smooth the pulses to a ripple of about +-0.3 K.
PULSE_MIN_ON_S = 5.0          # a shorter pulse is carried to the next period
PULSE_MIN_OFF_S = 10.0        # a shorter pause becomes continuous `high`
# 1.14.0-beta.19: both scale with the period below PULSE_MIN_REF_S (at 20 s a 10 s minimum pause would turn
# every duty over 50 % into continuous `high`, and a 5 s minimum pulse is a quarter of the period), but never
# below one look of the controller loop (PULSE_LOOK_S, its default tick): a shorter pulse cannot be timed.
PULSE_MIN_REF_S = 120.0
PULSE_LOOK_S = 2.0
# The supply in the feed-forward (1.14.0-beta.20, review): the coil's own supply sensor reads the water
# that flows; while the valve stands closed (also the closed part of each pulse) the pipe stands still and
# cools, so its reading is taken only while the motor is above the opening point, else the last value from
# flowing water is held. It follows those readings smoothed over WATER_FF_TAU_S of flowing time and at most
# WATER_FF_K_PER_MIN (one odd look moves it at most 0.8 K; a real 8 K step is mostly through in a minute).
WATER_FF_TAU_S = 20.0
WATER_FF_K_PER_MIN = 12.0
WATER_STILL_WARMER_K = 0.3    # a reading from still water counts when it is this much warmer than the supply used
GLITCH_DROP_K = 0.3           # a fall larger than this in one look ...
GLITCH_HOLD_S = 15.0          # ... is held at the last good air this long (rises pass at once)
PULSE_LOW_CHECK_S = 600.0     # at `low` this long with the air clearly warm: the valve did not close
PULSE_LOW_WARM_K = 0.5        # warm = smoothed air > r + this ...
PULSE_LOW_OVER_BEFORE_K = 2.5  # ... and > air before the coil + this (more than the leak alone)
PULSE_LOW_MAX_DROP = 3        # lower `low` by 1 % at a time, at most this much below the setting
PULSE_LOW_NOTE_S = 600.0      # the "lowered" reason is shown at most this long
# The heating pump stands still (1.14.0-beta.54, optional reading, afterheat_water.PumpWatch): no opening warms
# the air, so a law that goes on opens and closes for nothing and winds up. The valve rests instead.
PUMP_REST_MAX_RESUME_S = 1800.0  # after a rest up to this long the law goes on from its opening before it
PUMP_SUPPLY_HOLD_S = 90.0        # the pipe's cooled water is not the supply this long after the start
PUMP_DOUBT_S = 600.0             # the air HOT_K over the target this long into a rest: the reading is wrong
PUMP_COLD_AIR_C = 8.0            # the air colder than this: no rest (frost)
PULSE_DEFAULTS = {"low": 11, "high": 16, "period_s": 120}
PULSE_PERIOD_RANGE_S = (20, 300)  # 1.14.0-beta.19: down to 20 s (was 60), short and small pulses

# ------------------------------------------- the valve motor's travel (1.14.0-beta.19)
# The valve's motor runs at a finite speed: a short command to `high` may never get there, and the
# first part of a pulse only brings the valve from `low` to the point where water starts to flow
# (the opening point). The law keeps an estimate of where the motor is (it moves towards the
# opening sent at MOTOR_DEFAULT_S_PER_PERCENT seconds per percent) and sizes each pulse so that the
# opening-seconds above the opening point, the ramps up and down included, match what an instant
# valve would give for the PI's duty. 0 s/% is an instant valve: the pulses exactly as before.
MOTOR_DEFAULT_S_PER_PERCENT = 0.3   # about 30 s for a full stroke (measured live 2026-12-10: 11 -> 16 % in ~1.5 s)
MOTOR_S_PER_PERCENT_RANGE = (0.0, 10.0)
MOTOR_DT_MAX_S = 600.0              # a longer gap: the motor got there anyway
CRACK_AUTO = 0.0                    # the opening point setting: 0 is `low` + 1
CRACK_RANGE = (0.0, 40.0)
CRACK_ABOVE_LOW = 1.0

# ------------------------------------- what the coil model learns from (1.14.0-beta.21)
# Pulses much shorter than the coil's lags are averaged by the coil itself: the air never sees 11 and 16 %,
# it sees their mean. The model is then taught the opening averaged over the last period (``ValveLaw.
# averaged_percent``): the motor's travel above the opening point, integrated look by look and put on the
# law's own scale (u = low + duty * (high - low), so a whole period at `high` is `high` and one closed is
# `low`), the same opening the law's predictor works with. That is continuous (a running mean) and becomes
# the opening in force again one period after the pulses end. Longer periods (over this share of the
# model's faster lag) are left as before (the law's u).
PULSE_AVG_LAG_SHARE = 0.5
EQ_GAP_S = 60.0               # a longer gap between two looks starts the running mean afresh

# ------------------------------------------------------------ the takeover
# HAC1's level alone is a poor start: while it drives it saw-tooths between whole levels (12 % shows
# as 0, 10 or 20), and while it cannot see its own effect it drifts (live 2026-12-09: level 4, so the
# first takeover opened 40 % where about 12 % was needed, and the air rose from 21.4 to 27 °C).
START_MODEL_MINUTES = 30.0    # the model's opening starts a takeover once it has learned this long ...
START_MODEL_ERROR_K = 2.0     # ... and its minute-ahead predictions are this good (live "uncertain": 0.8-1.4 K)
# The half pace upwards while the model learns (SLEW_LEARNING_SHARE) ends at the latest this long after the
# model began (a "Lær forfra"), once its minute-ahead predictions are better than START_MODEL_ERROR_K
# (1.14.0-beta.21: nothing can hold the law at half pace for good).
LEARNING_PACE_MAX_S = 3600.0
HAC1_MEAN_S = 600.0           # else HAC1's time-weighted mean opening over this long ...
HAC1_MEAN_MIN_S = 180.0       # ... when HAC1 really drove the valve at least this long of it
HAC1_GAP_S = float(STALE_S)   # a longer gap between two looks is not counted
START_SOURCES = ("model", "hac1_avg", "hac1_level", "resume", "saved", "safe")
START_WORDS = {"model": "beregnet", "hac1_avg": "HAC1's gennemsnit", "hac1_level": "HAC1's trin",
               "resume": "fortsætter hvor den slap", "saved": "fortsætter efter genstart",
               "safe": "starter lukket og åbner roligt"}
# The law's own opening is kept on disk while the Shelly drives (1.14.0-beta.21: live 2026-12-10 a restart of
# the gateway started the law from HAC1's level, 30-40 %, while it had pulsed at 11-16 % with the air on
# target; the air went 8 K over). A takeover within this long after the last save, with the same settings,
# goes on from that opening; the state is written at most this often while driving.
SAVED_MAX_AGE_S = 900.0
SAVED_EVERY_S = 30.0
# Without a trusted model a supervisor takeover starts at most this far over `low` (the model's own opening is
# then only a guess); the law opens on from there at its normal, learning-aware pace (1.14.0-beta.21).
START_UNTRUSTED_STEP_PERCENT = 5.0
# A planned stop of the gateway while the Shelly drives (1.14.0-beta.21): the Shelly keeps the law's opening
# with its own timer set to this long, instead of handing the valve to HAC1 for the restart (HAC1's own level
# 3-4 heated the air 8 K live). The new process takes up from it; if it does not come back, the timer ends it.
STOP_HOLD_S = 180

# ------------------------------------------------------------ the supervisor
START_TIMEOUT_S = 15.0        # a good readback within this long after starting, or hand back
FAULT_COOLDOWN_S = 600.0      # after a Shelly fault HAC1 drives this long
# The seat-leak note (1.14.0-beta.20): the valve has stood closed (at `low`, no pulse) this long while
# the coil's return water stays this much above the air before the coil (the supply clearly warm enough
# to tell): water still passes the seat. Only a note; `_check_low` stays what acts on the air.
SEAT_LEAK_AFTER_S = 900.0
SEAT_LEAK_K = 6.0             # return over the air before the coil: a leak ...
SEAT_LEAK_CLEAR_K = 4.0       # ... gone again under this
SEAT_LEAK_SUPPLY_K = 15.0     # the supply must be this far above the air before the coil
FROST_HOLD_S = 1800.0         # after a cold frost sensor or too cold air, HAC1 drives at least this long
COLD_AIR_BELOW_FLOOR_K = 0.5
COLD_HOLD_DEBOUNCE_S = 60.0   # sustained cold air before handing back to HAC1 (avoid 1-tick T2AH glitches)
FROST_HEATING_CONFIRM_S = 12.0  # confirmed heating while wide open before ignoring cold frost sensor
FROST_HEATING_MIN_OPEN_PERCENT = 85.0
FROST_HEATING_AIR_LIFT_K = 2.0
FROST_LATCH_RETRY_S = 120.0   # periodic retry from STATE_LATCHED under frost lock
LATCH_FAULTS = 3              # this many faults ...
LATCH_WINDOW_S = 7200.0       # ... within this long: off until the next save
FAILED_PASSES = 3
MISMATCH_LIMIT = 2
RELAY_LOW_LIMIT = 2
FROST_WATCHDOG_MAX_S = 60     # the Shelly's own timer under the frost lock

STATE_HAC1, STATE_STARTING, STATE_SHELLY, STATE_COOLDOWN, STATE_LATCHED = (
    "hac1", "starting", "shelly", "cooldown", "latched")
DRIVING_STATES = (STATE_STARTING, STATE_SHELLY)
NOT_MASTER = "Pi er ikke master"

# Settings (controller_core.ControllerState): key -> default.
SETTING_DEFAULTS = {
    "afterheat_actuator": ACTUATOR_DEFAULT,
    "afterheat_shelly_host": "",
    "afterheat_shelly_watchdog_s": 90,
    "afterheat_shelly_renew_s": 20,
    "afterheat_valve_min_percent": 1.0,
    "afterheat_valve_max_percent": 100.0,
    "afterheat_shelly_relay_min_w": 0.8,
    "afterheat_shelly_ble": False,
    "afterheat_shelly_ble_mac": "",
    "afterheat_valve_pulse_enabled": False,
    "afterheat_valve_pulse_low_percent": PULSE_DEFAULTS["low"],
    "afterheat_valve_pulse_high_percent": PULSE_DEFAULTS["high"],
    "afterheat_valve_pulse_period_s": PULSE_DEFAULTS["period_s"],
    "afterheat_valve_pulse_auto": False,
    "afterheat_valve_motor_s_per_percent": MOTOR_DEFAULT_S_PER_PERCENT,
    "afterheat_valve_crack_percent": CRACK_AUTO,
}
PULSE_KEYS = ("afterheat_valve_pulse_enabled", "afterheat_valve_pulse_low_percent",
              "afterheat_valve_pulse_high_percent", "afterheat_valve_pulse_period_s",
              "afterheat_valve_pulse_auto")
MOTOR_KEYS = ("afterheat_valve_motor_s_per_percent", "afterheat_valve_crack_percent")
CRACK_TEST_KEY = "afterheat_valve_crack_test"  # an action, never saved: "start" / "stop"
CRACK_TEST_ACTIONS = ("start", "stop")
SETTING_KEYS = tuple(SETTING_DEFAULTS)

ERROR_WORDS = {"overtemp": "for varm", "overpower": "for høj effekt", "overvoltage": "for høj spænding",
               "undervoltage": "for lav spænding", "overcurrent": "for høj strøm", "cal_abort": "kalibrering afbrudt"}


def _air_high(y: float, other: object) -> float:
    """The warmer of the steering air and the other fresh after-coil reading (the air ceiling)."""
    value = num(other)
    return max(y, value) if value is not None and math.isfinite(y) else y


def _air_low(y: float, other: object) -> float:
    """The colder of the steering air and the other fresh after-coil reading (frost checks)."""
    value = num(other)
    return min(y, value) if value is not None and math.isfinite(y) else y


def _pct(value: float | None) -> str:
    return "–" if value is None else f"{danish(float(value), 1)} %"


@dataclass(frozen=True)
class ValveSettings:
    actuator: str = ACTUATOR_DEFAULT
    host: str = ""
    watchdog_s: int = 90
    renew_s: int = 20
    min_percent: float = 1.0
    max_percent: float = 100.0
    relay_min_w: float = 0.8
    ble: bool = False
    ble_mac: str = ""
    coil_c: float = 8.0
    pulse: bool = False
    pulse_low: int = PULSE_DEFAULTS["low"]
    pulse_high: int = PULSE_DEFAULTS["high"]
    pulse_period_s: int = PULSE_DEFAULTS["period_s"]
    pulse_auto: bool = False  # the Pi chooses the period itself (afterheat_pulse_auto)
    motor_s_per_percent: float = MOTOR_DEFAULT_S_PER_PERCENT
    crack_percent: float = CRACK_AUTO

    @property
    def pulse_key(self) -> tuple[bool, int, int, int]:
        return self.pulse, self.pulse_low, self.pulse_high, 0 if self.pulse_auto else self.pulse_period_s

    @classmethod
    def from_config(cls, data: dict) -> "ValveSettings":
        """The settings as stored (already cleaned by ControllerState); odd values fall back."""
        def number(key: str, default: float) -> float:
            value = num(data.get(key))
            return default if value is None else value

        actuator = data.get("afterheat_actuator")
        host = data.get("afterheat_shelly_host")
        mac = data.get("afterheat_shelly_ble_mac")
        watchdog = int(clamp(number("afterheat_shelly_watchdog_s", 90), 30, 300))
        low = clamp(number("afterheat_valve_min_percent", 1.0), 1.0, 30.0)
        high = clamp(number("afterheat_valve_max_percent", 100.0), 20.0, 100.0)
        if high < low + 5:
            low, high = 1.0, 100.0
        pulse_low = int(clamp(round(number("afterheat_valve_pulse_low_percent", PULSE_DEFAULTS["low"])), 1, 30))
        pulse_high = int(clamp(round(number("afterheat_valve_pulse_high_percent", PULSE_DEFAULTS["high"])), 2, 40))
        period = int(clamp(round(number("afterheat_valve_pulse_period_s", PULSE_DEFAULTS["period_s"])),
                           *PULSE_PERIOD_RANGE_S))
        pulse = data.get("afterheat_valve_pulse_enabled") is True and pulse_high >= pulse_low + 2
        return cls(
            actuator=actuator if actuator in ACTUATORS else ACTUATOR_DEFAULT,
            host=host.strip() if isinstance(host, str) else "",
            watchdog_s=watchdog,
            renew_s=int(clamp(number("afterheat_shelly_renew_s", 20), 5, max(5, watchdog // 3))),
            min_percent=low, max_percent=high,
            relay_min_w=clamp(number("afterheat_shelly_relay_min_w", 0.8), 0.0, 20.0),
            ble=data.get("afterheat_shelly_ble") is True and isinstance(mac, str) and bool(mac),
            ble_mac=mac if isinstance(mac, str) else "",
            coil_c=number("frost_lock_coil_c", 8.0),
            pulse=pulse, pulse_low=pulse_low, pulse_high=pulse_high, pulse_period_s=period,
            pulse_auto=data.get("afterheat_valve_pulse_auto") is True,
            motor_s_per_percent=clamp(number("afterheat_valve_motor_s_per_percent", MOTOR_DEFAULT_S_PER_PERCENT),
                                      *MOTOR_S_PER_PERCENT_RANGE),
            crack_percent=clamp(number("afterheat_valve_crack_percent", CRACK_AUTO), *CRACK_RANGE))


# ------------------------------------------------------------------ helpers
def shadow_setpoint(level: int | None, b: float, raw: float | None, target: float, frost_lock: bool,
                    floor: float, min_level: int, prev: int | None) -> int | None:
    """The whole-degree HAC1 setpoint that keeps HAC1's own level next to the Shelly's opening ``b`` (%).

    HAC1 is not connected to the valve while the Shelly drives, but it keeps stepping its own level
    after its setpoint. Should the Pi die, HAC1 takes over from that level and that setpoint, so
    both stay close: the level near b/10 (rounded to the warm side), the setpoint within
    round(target) +-2 (never 10 or 35), at least ceil(floor) under the frost lock.
    """
    if raw is None:
        return prev
    if level is None:
        setpoint = math.floor(raw)
    else:
        want = int(clamp(math.ceil(b / 10.0 - 0.2), min_level, LEVEL_MAX))
        action = "up" if level < want else "down" if level > want + 1 else "hold"
        if prev is not None and hac1_action(prev, raw) == action:
            setpoint = prev
        else:
            setpoint = hac1_setpoint(action, raw)
            if setpoint is None:  # no whole degree holds: lean to the warm side
                setpoint = hac1_setpoint("up" if level <= want else "down", raw)
    centre = math.floor(float(target) + 0.5)
    setpoint = clamp(setpoint, centre - 2, centre + 2)
    if frost_lock:
        setpoint = max(setpoint, math.ceil(float(floor)))
    return int(clamp(setpoint, SETPOINT_MIN, SETPOINT_MAX))


def shelly_percent(link: dict, driving: bool, command: float | None) -> float | None:
    """The valve opening (%) when the Shelly is the one driving the valve right now, else None.

    The Shelly is driving when it is on and its relay has pulled. The opening is its read-back
    brightness when read after the last set, else the last brightness it accepted. While the Pi
    drives and nothing says the Shelly is off, the opening sent is used until it is confirmed.
    """
    is_on, relay_ok = link.get("is_on"), link.get("relay_ok")
    if is_on is True and relay_ok is not False:
        brightness = num(link.get("brightness"))
        if link.get("readback_after_set") and brightness is not None:
            return round(brightness, 1)
        sent = num(link.get("sent"))
        if sent is not None:
            return round(sent, 1)
    if driving and is_on is not False and relay_ok is not False and command is not None:
        return round(float(command), 1)
    return None


def output_step(link: dict) -> float:
    """The Shelly's resolution from the driver's report: WHOLE_STEP when it takes whole percent only."""
    return WHOLE_STEP if num(link.get("resolution")) == WHOLE_STEP else OUTPUT_STEP


def _on_grid(value: float, whole: bool) -> float:
    """The opening on the Shelly's grid: one decimal, or whole percent rounded half up."""
    return float(round_whole(value)) if whole else round(value, 1)


def _grid_limits(u_lo: float, u_hi: float, whole: bool) -> tuple[float, float]:
    """The lowest and highest opening on the grid inside the limits (never under OUTPUT_MIN_PERCENT)."""
    if whole:
        low = max(OUTPUT_MIN_PERCENT, float(math.ceil(u_lo - 1e-9)))
        return low, max(low, float(math.floor(u_hi + 1e-9)))
    low = max(OUTPUT_MIN_PERCENT, math.ceil(u_lo * 10 - 1e-9) / 10)
    return low, max(low, math.floor(u_hi * 10 + 1e-9) / 10)


def next_output(command: float, held: float, low: float, high: float, whole: bool = False) -> float:
    """The opening to send for the continuous ``command`` while ``held`` is in force: the command on
    the grid once it moved the hysteresis away (0.3 % in 0.1 %, WHOLE_HYSTERESIS in whole percent),
    else ``held``; a command at a limit is followed all the way (fully closed / the most allowed)."""
    hysteresis = WHOLE_HYSTERESIS if whole else OUTPUT_HYSTERESIS
    at_limit = command <= low + 1e-9 or command >= high - 1e-9
    b = _on_grid(command, whole) if at_limit or abs(command - held) >= hysteresis - 1e-9 else held
    return _on_grid(clamp(b, low, high), whole)


def hac1_percent(level: object, level_age: object) -> int | None:
    """HAC1's level as the valve opening (1 V = 10 %), None while unknown or older than STALE_S."""
    level, age = num(level), num(level_age)
    if level is None or age is None or not 0 <= age <= STALE_S:
        return None
    return int(clamp(round(level * 10), 0, 100))


def error_text(errors: object) -> str:
    """The Shelly's own error words in plain Danish."""
    if not isinstance(errors, (list, tuple)) or not errors:
        return ""
    return ", ".join(ERROR_WORDS.get(str(e), str(e)) for e in errors)


def pulse_minimums(period: float) -> tuple[float, float]:
    """(shortest pulse, shortest pause) in seconds for a period: PULSE_MIN_ON_S / PULSE_MIN_OFF_S at
    PULSE_MIN_REF_S and longer, in proportion below it, never under one look (PULSE_LOOK_S)."""
    share = clamp(float(period) / PULSE_MIN_REF_S, 0.0, 1.0)
    return max(PULSE_LOOK_S, PULSE_MIN_ON_S * share), max(PULSE_LOOK_S, PULSE_MIN_OFF_S * share)


# ------------------------------------------------ the valve motor (1.14.0-beta.19)
def motor_step(position: float, command: float, dt: float, s_per_percent: float) -> float:
    """Where the motor is ``dt`` seconds later, running from ``position`` towards ``command``."""
    if s_per_percent <= 0:
        return float(command)
    reach = clamp(dt, 0.0, MOTOR_DT_MAX_S) / s_per_percent
    return position + clamp(command - position, -reach, reach)


def motor_integral(position: float, command: float, dt: float, s_per_percent: float,
                   crack: float | None = None) -> float:
    """The time integral over ``dt`` seconds of the motor's position (%·s) as it runs from ``position``
    towards ``command``, or with ``crack`` of its opening above the opening point."""
    def above(value: float) -> float:
        return value if crack is None else max(0.0, value - crack)
    if dt <= 0:
        return 0.0
    if s_per_percent <= 0:
        return dt * above(command)
    ramp = abs(command - position) * s_per_percent
    end = command if dt >= ramp else position + math.copysign(dt / s_per_percent, command - position)
    if crack is None:
        area = min(dt, ramp) * (position + end) / 2.0
    else:
        area = _ramp_area(position, end, crack, s_per_percent)
    return area + max(0.0, dt - ramp) * above(command)


def _ramp_area(start: float, end: float, crack: float, s_per_percent: float) -> float:
    """The opening-seconds above ``crack`` while the motor runs from ``start`` to ``end``."""
    if s_per_percent <= 0:
        return 0.0
    lo, hi = min(start, end), max(start, end)
    return s_per_percent * (max(0.0, hi - crack) ** 2 - max(0.0, lo - crack) ** 2) / 2.0


def pulse_area(on_s: float, start: float, low: float, high: float, crack: float, s_per_percent: float) -> float:
    """The opening-seconds above ``crack`` from a pulse: `high` for ``on_s`` with the motor at ``start``,
    then `low` until the motor rests there (the valve passes water while it closes, too)."""
    on_s = max(0.0, on_s)
    if s_per_percent <= 0:
        return on_s * max(0.0, high - crack)
    reach = abs(high - start) * s_per_percent
    if on_s <= reach:
        top = start + math.copysign(on_s / s_per_percent, high - start)
        area = _ramp_area(start, top, crack, s_per_percent)
    else:
        top = high
        area = _ramp_area(start, high, crack, s_per_percent) + (on_s - reach) * max(0.0, high - crack)
    return area + _ramp_area(top, low, crack, s_per_percent)


def pulse_on_time(wanted_s: float, period: float, start: float, low: float, high: float, crack: float,
                  s_per_percent: float) -> float:
    """The on-time (0..period) whose heat matches ``wanted_s`` seconds of an instant valve at `high`:
    the opening-seconds above ``crack`` it adds (what the motor still passes from before not
    counted again) equal wanted_s * (high - crack). With 0 s/% this is wanted_s itself."""
    if wanted_s <= 0:
        return 0.0
    if s_per_percent <= 0 or high <= crack:
        return min(wanted_s, period)
    tail = pulse_area(0.0, start, low, high, crack, s_per_percent)
    goal = tail + wanted_s * (high - crack)
    if pulse_area(period, start, low, high, crack, s_per_percent) <= goal:
        return period
    lo, hi = 0.0, period
    for _ in range(40):
        mid = (lo + hi) / 2.0
        if pulse_area(mid, start, low, high, crack, s_per_percent) < goal:
            lo = mid
        else:
            hi = mid
    return hi


def pulse_delivered(on_s: float, start: float, low: float, high: float, crack: float, s_per_percent: float) -> float:
    """The heat of a pulse of ``on_s`` as seconds of an instant valve at `high` (the inverse of pulse_on_time)."""
    if s_per_percent <= 0 or high <= crack:
        return max(0.0, on_s)
    tail = pulse_area(0.0, start, low, high, crack, s_per_percent)
    return (pulse_area(on_s, start, low, high, crack, s_per_percent) - tail) / (high - crack)


# ------------------------------------------------------------------ the law
class ValveLaw:
    """PI on a Smith predictor with the coil model's feed-forward; output in % (1..100, 0.1 steps).

    ``update`` takes the keywords of tests/afterheat_sim.run_direct plus the owner's settings and
    limits, and returns {output_percent, wanted_percent, override, why}. With ``learn`` (the
    simulator only) the law teaches its model itself; in the gateway the pilot feeds the shared
    model and the law only reads it.
    """

    def __init__(self, learn: bool = False, model: CoilModel | None = None) -> None:
        self.learn = learn
        self.model = model if model is not None else CoilModel()
        # ``output`` at the first update is the opening really in force (the simulator, a direct law) and
        # may start a takeover; the supervisor clears it: there it is HAC1's level (see _start_opening).
        self.start_from_output = True
        self.tuner = PulseTuner()
        self.pulse_auto = False
        self.p_period: float | None = None  # the period now running (s)
        # How far the pulse's `low` was lowered because the valve did not close there (kept over a
        # reset; cleared by forget_pulse_low when the pulse settings change).
        self.pulse_low_drop = 0
        self.low_note: tuple[float, str, str] | None = None  # (since, override, text) of the last lowering
        self.motor_pos: float | None = None  # the motor's estimated position (%) ...
        self.motor_at: float | None = None   # ... at this time ...
        self.motor_cmd: float | None = None  # ... and the opening it runs towards (the last one sent)
        self.reset()

    def reset(self, keep_motor: bool = False) -> None:
        """The next update starts afresh (bumpless) from the start opening (``_start_opening``).
        ``keep_motor``: the Pi kept driving the valve (the opening-point measurement): its position is still known."""
        if not keep_motor:
            self.motor_pos = self.motor_at = self.motor_cmd = None
            # The running mean for the coil model (see PULSE_AVG_LAG_SHARE): (time, integral) points of the
            # opening on the law's scale, the scale of the stretch since the last look ((low, high, opening
            # point) while pulsing, else None: the motor's position itself), the last look, the window (s;
            # None: no short pulses), the last look that pulsed and the last one whose stretch was not at rest
            # (pulsing or the motor running): the mean is used until a whole window has been at rest since.
            self.eq_points: deque[tuple[float, float]] = deque()
            self.eq_map: tuple[float, float, float] | None = None
            self.eq_at: float | None = None
            self.eq_window: float | None = None
            self.eq_pulse_at: float | None = None
            self.eq_busy_at: float | None = None
            self.eq_lag = 0.0
        self.started = False
        self.last_update: float | None = None
        self.u: float | None = None          # the continuous command (%)
        self.b: float | None = None          # the output in force (%)
        self.z_f = self.z_d = 0.0            # predictor: undelayed and delayed model response (K)
        self.y_f: float | None = None        # the smoothed air for the PI
        self.history: deque[tuple[float, float]] = deque()
        self.integral = 0.0
        self.kp: float | None = None
        self.limits = (OUTPUT_MIN_PERCENT, 100.0)
        self.start_source: str | None = None  # where this run started (START_SOURCES)
        self.resume_source = "resume"        # the start source a ``resume`` is shown as ("saved": after a restart)
        self.goal: float | None = None       # the air target of the last update (°C) ...
        self.r: float | None = None          # ... and what the law aims at (goal + warm bias)
        self.hot = False                     # the air is clearly too warm (HOT_K above r) ...
        self.hot_since: float | None = None  # ... since when (it must hold HOT_HOLD_S first)
        # The supply the law uses (see WATER_FF_TAU_S): its value, source, whether it came from flowing
        # water, when; and (supply, air in) at the last update for the disturbance feed-forward (10a).
        self.w_ff: float | None = None
        self.w_ff_src: str | None = None
        self.w_ff_flowing = False
        self.w_ff_at: float | None = None
        self.ff_prev: tuple[float, float | None] | None = None
        self.flowing = False                 # the motor is above the opening point now
        # Pulses at the seat (``pulse=True``).
        self.pulsing = False
        self.p_start: float | None = None    # start of the current period
        self.p_on = 0.0                      # on-time of the current period (s)
        self.p_acc = 0.0                     # sigma-delta carry (s)
        self.p_duty = 0.0                    # the duty of the current period (0..1)
        self.p_crack: float | None = None    # the opening point the pulses are sized to (%)
        # The motor's pulse this period: (motor at the start, planned on-time, low, high, opening point,
        # s/%) and when `low` was really sent again (the looks come about once a second, so a pulse
        # of 6.4 s is really 7 s): the difference goes into the carry.
        self.p_plan: tuple[float, float, float, float, float, float] | None = None
        self.p_off_at: float | None = None
        self.b_law: float | None = None      # the PI's own output on its grid
        self.y_good: float | None = None     # the dip filter: the last air it accepted ...
        self.dip_since: float | None = None  # ... and since when a dip is held
        self.low_since: float | None = None  # at `low` with the air clearly warm since
        self.glitches = 0                    # dips held since the takeover
        self.pulse_low_eff: float | None = None
        self.pulse_high: float | None = None
        self.result: dict[str, object] = {"output_percent": None, "wanted_percent": None, "override": "none",
                                          "why": ""}

    # -------------------------------------------------------------- the motor
    def track_motor(self, now: float, command: float | None, s_per_percent: float,
                    position: float | None = None) -> float | None:
        """Move the motor's estimate up to ``now`` (towards the opening sent last), then aim it at
        ``command``, the opening sent now. ``position``: where the valve is when nothing is known yet
        (the opening in force). Irregular looks and gaps are fine: the motor moves dt / s_per_percent."""
        if self.motor_pos is not None and self.motor_at is not None and self.motor_cmd is not None:
            self.motor_pos = motor_step(self.motor_pos, self.motor_cmd, now - self.motor_at, s_per_percent)
        elif position is not None and math.isfinite(position):
            self.motor_pos = float(position)
        self.motor_at = now
        if command is not None and math.isfinite(command):
            self.motor_cmd = float(command)
            if self.motor_pos is None:
                self.motor_pos = float(command)
        return self.motor_pos

    def _motor_now(self, now: float, s_per_percent: float, position: float | None) -> None:
        """The motor up to ``now`` (before the opening for this look is chosen)."""
        if self.motor_pos is None and position is not None and math.isfinite(position):
            self.motor_pos, self.motor_cmd = float(position), float(position)
            self.motor_at = now
        if self.motor_pos is not None and self.motor_at is not None and self.motor_cmd is not None:
            self.motor_pos = motor_step(self.motor_pos, self.motor_cmd, now - self.motor_at, s_per_percent)
            self.motor_at = now

    # ------------------------------------------- the opening the coil model learns from
    def _track_opening(self, now: float, s_per_percent: float) -> None:
        """Integrate the opening since the last look (the motor from where it was towards the opening sent
        then) on the law's scale: while pulsing low + (high - low) * (above the opening point) / (high -
        opening point), else the motor's position. See PULSE_AVG_LAG_SHARE."""
        last, self.eq_at = self.eq_at, now
        # (motor_at off the last look: the motor was moved outside the law (the opening-point measurement),
        # the stretch since is not known to the mean: start it afresh.)
        if (last is None or self.motor_pos is None or self.motor_cmd is None or not 0 < now - last <= EQ_GAP_S
                or self.motor_at is None or abs(self.motor_at - last) > 1e-6):
            self.eq_points = deque([(now, 0.0)]) if self.motor_pos is not None else deque()
            return
        dt = now - last
        moving = abs(self.motor_cmd - self.motor_pos) > 1e-9
        if self.eq_map is not None or (moving and self.eq_window is not None and self.eq_pulse_at is not None
                                       and now - self.eq_pulse_at < 2 * self.eq_window):
            self.eq_busy_at = now  # (a stepless opening after the pulses: its small moves end the mean in time)
        if self.eq_map is None:
            area = motor_integral(self.motor_pos, self.motor_cmd, dt, s_per_percent)
        else:
            low, high, crack = self.eq_map
            above = motor_integral(self.motor_pos, self.motor_cmd, dt, s_per_percent, crack)
            area = low * dt + (high - low) * above / max(0.1, high - crack)
        if not self.eq_points:
            self.eq_points.append((last, 0.0))
        self.eq_points.append((now, self.eq_points[-1][1] + area))
        keep = max(self.eq_window or 0.0, PULSE_PERIOD_RANGE_S[1]) + EQ_GAP_S
        while len(self.eq_points) > 2 and self.eq_points[1][0] < now - keep:
            self.eq_points.popleft()

    def expect_heat(self, now: float, air_in: float | None, fan: float | None, water: float | None,
                    model: CoilModel) -> None:
        """The heating pump just started again with the law fresh from ``_start`` (1.14.0-beta.54): the heat of
        the opening in force is on its way, though the air is still cold. The predictor is set to that (all of
        the opening's lift without the lag, only the lift really in the air with it) and the integral to match,
        so the law does not open more for a cold spell the water ends by itself."""
        if not self.started or self.u is None or self.y_f is None or self.r is None or self.kp is None:
            return
        scale, base = model.scale(fan, water, air_in), model.base(air_in)
        self.z_f = scale * self._lift(model, self.u)
        self.z_d = clamp(self.y_f - base, 0.0, self.z_f)
        self.history = deque([(now - model.dead - 1.0, 0.0), (now, self.u)])
        e = self.r - (self.y_f + self.z_f - self.z_d)
        self.integral = self.z_f - (self.r - base) - self.kp * (COLD_WEIGHT * e if e > 0 else e)
        self._clamp_integral(model, scale, self.r, base, *self.limits)

    def averaged_percent(self, now: float) -> float | None:
        """The opening (%) to teach the coil model at the look ``now``: the mean over the last pulse period
        while short pulses run, and after them until a whole period has been at rest (then the mean is the
        opening in force); else None (the caller uses the opening in force)."""
        self.eq_lag = 0.0
        if (self.eq_window is None or self.eq_busy_at is None or now >= self.eq_busy_at + self.eq_window - 1e-9
                or self.eq_at != now or len(self.eq_points) < 2):
            return None
        start = now - self.eq_window
        points = self.eq_points
        if points[0][0] >= start:
            (t0, i0), (t1, i1) = points[0], points[-1]
            if t1 - t0 < PULSE_LOOK_S:
                return None
            self.eq_lag = (now - t0) / 2.0
            return (i1 - i0) / (t1 - t0)
        before = points[0]
        for point in points:
            if point[0] >= start:
                share = (start - before[0]) / max(1e-9, point[0] - before[0])
                at_start = before[1] + share * (point[1] - before[1])
                self.eq_lag = self.eq_window / 2.0
                return (points[-1][1] - at_start) / self.eq_window
            before = point
        return None

    def averaged_lag(self) -> float:
        """How long before the look the middle of the last ``averaged_percent`` lies (s; 0: no mean). The
        coil model logs the mean there (CoilModel.observe ``lag``): a mean over the last period stands for
        the heat given half a period ago, and logged at the look it would make the model's dead time half a
        period short, while the law's predictor (step 4) applies that dead time to u, which leads the heat."""
        return self.eq_lag

    def _note_average(self, now: float, model: CoilModel, period: float) -> None:
        """This look pulses: the model learns from the mean over a period when the period is short."""
        if period <= PULSE_AVG_LAG_SHARE * min(model.tau_up, model.tau_down) + 1e-9:
            self.eq_window = period
            self.eq_pulse_at = self.eq_busy_at = now
        else:
            self.eq_window = None

    # -------------------------------------------------------------- parts
    def _lift(self, model: CoilModel, percent: float) -> float:
        # (Over the model's seat where it has one, 1.14.0-beta.22: the law uses the line the model learns.)
        return interp(model.table(), percent / 10.0, model.seat)

    def _percent(self, model: CoilModel, lift: float) -> float:
        return 10.0 * inverse(model.table(), max(0.0, lift), model.seat)

    @staticmethod
    def _kp(gain: float, model: CoilModel) -> float:
        return clamp(gain, *KP_GAIN_RANGE) * model.tau_up / KP_TAU_REF_S

    def _delayed(self, now: float, dead: float) -> float:
        """The output that was in force ``dead`` seconds ago."""
        while self.history and self.history[-1][0] > now:
            self.history.pop()
        if not self.history:
            return float(self.b or 0.0)
        value = self.history[0][1]
        for when, output in self.history:
            if when > now - dead:
                break
            value = output
        while len(self.history) > 2 and self.history[1][0] < now - dead - 60.0:
            self.history.popleft()
        return value

    def update(self, *, now: float, air: float, output: float | None, target: float, fan: float | None = None,
               water: float | None = None, air_in: float | None = None, frost_lock: bool = False,
               frost_floor: float = 18.0, gain: float = PI_GAIN_DEFAULT,
               integral_minutes: float = PI_INTEGRAL_MINUTES_DEFAULT, warm_bias_k: float = WARM_BIAS_K,
               soft_floor_k: float = SOFT_FLOOR_DEFAULT_K, hard_floor_k: float = HARD_FLOOR_DEFAULT_K,
               min_percent: float = OUTPUT_MIN_PERCENT, max_percent: float = 100.0, coil_warm: bool = False,
               frost_guard: bool = False, no_raise: bool = False, model: CoilModel | None = None,
               trend: float | None = None, hac1_mean: float | None = None,
               step: float = OUTPUT_STEP, pulse: bool = False, pulse_low: float = PULSE_DEFAULTS["low"],
               pulse_high: float = PULSE_DEFAULTS["high"],
               pulse_period_s: float = PULSE_DEFAULTS["period_s"], air_high: float | None = None,
               air_low: float | None = None, motor_s_per_percent: float = 0.0,
               crack_percent: float = CRACK_AUTO, resume: float | None = None,
               air_source: str | None = None, water_source: str | None = None,
               pulse_auto: bool = False) -> dict[str, object]:
        """One look at the coil; ``output`` is the opening in force (%). The result holds the one to send.

        ``hac1_mean`` (the first update only): HAC1's mean opening while it drove the valve lately, a
        better start than its level now when the model is not trusted (see ``_start_opening``).
        ``step``: the Shelly's resolution, OUTPUT_STEP (0.1 %) or WHOLE_STEP (whole percent only).
        ``pulse``: pulses at the seat between ``pulse_low`` and ``pulse_high`` (whole %) every
        ``pulse_period_s`` (``_pulsed``); False is the law exactly as before.
        ``pulse_auto`` (1.14.0-beta.53): the Pi chooses the period itself (afterheat_pulse_auto).
        ``air_high`` / ``air_low`` (1.14.0-beta.13): the warmer / colder of the fresh after-coil readings
        (HAC1's T2AH and the own 1-Wire sensor). The air ceiling looks at the warmer, the frost raise at
        the colder, whichever reading ``air`` is; None: ``air`` alone.
        ``motor_s_per_percent`` / ``crack_percent`` (1.14.0-beta.19): the valve motor's speed and the
        opening point (CRACK_AUTO: `low` + 1); the pulses are sized to what the motor does. 0 s/%: an
        instant valve, the pulses exactly as before.
        ``resume`` (the first update only): the opening before the opening-point measurement; the law starts there.
        ``air_source`` (1.14.0-beta.20): which reading ``air`` is, "onewire" (the own sensor) or "hac1"; the
        glitch filter (``_dip_filter``) is for HAC1's T2AH only.
        ``water`` is the supply the coil gets (afterheat_water): the model's scale, and so the feed-forward,
        follows it (a lower supply opens the valve before the air falls). ``water_source``
        (afterheat_water.WaterSide): "coil", "held", "district" or None; a change of source is no disturbance.
        A coil reading is taken only while water flows (see WATER_FF_TAU_S).
        """
        spp = clamp(float(motor_s_per_percent), *MOTOR_S_PER_PERCENT_RANGE)
        self.pulse_auto = bool(pulse_auto)
        self._track_opening(float(now), spp)
        self._motor_now(float(now), spp, num(output))
        result = self._update(now=now, air=air, output=output, target=target, fan=fan, water=water, air_in=air_in,
                              frost_lock=frost_lock, frost_floor=frost_floor, gain=gain,
                              integral_minutes=integral_minutes, warm_bias_k=warm_bias_k, soft_floor_k=soft_floor_k,
                              hard_floor_k=hard_floor_k, min_percent=min_percent, max_percent=max_percent,
                              coil_warm=coil_warm, frost_guard=frost_guard, no_raise=no_raise, model=model,
                              trend=trend, hac1_mean=hac1_mean, step=step, pulse=pulse, pulse_low=pulse_low,
                              pulse_high=pulse_high, pulse_period_s=pulse_period_s, air_high=air_high,
                              air_low=air_low, spp=spp, crack_percent=crack_percent, resume=resume,
                              air_source=air_source, water_source=water_source)
        sent = num(result.get("output_percent"))
        if sent is not None:
            self.motor_cmd = float(sent)
            if self.motor_pos is None:
                self.motor_pos, self.motor_at = float(sent), float(now)
        result = dict(result)
        result["motor_position_percent"] = None if self.motor_pos is None else round(self.motor_pos, 1)
        self.result.update(motor_position_percent=result["motor_position_percent"])
        return result

    def _update(self, *, now, air, output, target, fan, water, air_in, frost_lock, frost_floor, gain,
                integral_minutes, warm_bias_k, soft_floor_k, hard_floor_k, min_percent, max_percent, coil_warm,
                frost_guard, no_raise, model, trend, hac1_mean, step, pulse, pulse_low, pulse_high, pulse_period_s,
                air_high, air_low, spp, crack_percent, resume, air_source=None,
                water_source=None) -> dict[str, object]:
        self._note_flow(float(now), output, float(crack_percent), float(pulse_low))
        args = dict(now=now, air=air, output=output, target=target, fan=fan, water=water, air_in=air_in,
                    frost_lock=frost_lock, frost_floor=frost_floor, gain=gain, integral_minutes=integral_minutes,
                    warm_bias_k=warm_bias_k, soft_floor_k=soft_floor_k, hard_floor_k=hard_floor_k,
                    min_percent=min_percent, max_percent=max_percent, coil_warm=coil_warm,
                    frost_guard=frost_guard, no_raise=no_raise, model=model, trend=trend, hac1_mean=hac1_mean,
                    step=step, air_high=air_high, air_low=air_low, resume=resume, water_source=water_source)
        if not pulse:
            if self.pulsing:
                self._pulse_stop()
            self.pulse_low_eff = self.pulse_high = None
            self.eq_map = None
            return self._law(**args)
        return self._pulsed(args, float(pulse_low), float(pulse_high), float(pulse_period_s), spp,
                            float(crack_percent), air_source)

    def _note_flow(self, now: float, output: object, crack: float, pulse_low: float) -> None:
        """Whether water flows through the coil now: the motor (else the opening in force) above the opening point."""
        pos = self.motor_pos if self.motor_pos is not None else num(output)
        if crack <= CRACK_AUTO:
            crack = max(OUTPUT_MIN_PERCENT, pulse_low - self.pulse_low_drop) + CRACK_ABOVE_LOW
        self.flowing = pos is not None and pos > crack + 1e-9

    def _water(self, now: float, water: object, source: str | None) -> tuple[float | None, bool]:
        """The supply the law uses now, and whether the feed-forward (10a) may act on its change (see
        WATER_FF_TAU_S). A coil reading counts only while water flows; the district-heating unit's
        value (less the pipe's loss) does not depend on the valve. A new source starts afresh (no 10a)."""
        w = num(water)
        if w is None:
            self.w_ff, self.w_ff_src, self.w_ff_flowing, self.w_ff_at = None, None, False, None
            return None, False
        flowing = source == "district" or self.flowing
        fresh_start = self.w_ff is None or source != self.w_ff_src or (flowing and not self.w_ff_flowing)
        if fresh_start:
            self.w_ff, self.w_ff_flowing = w, flowing
            act = False
        elif flowing or w > self.w_ff + WATER_STILL_WARMER_K:
            # Still water only cools: a clearly warmer reading is a warmer supply, also while closed (1.14.0-beta.54;
            # before, a supply that rose while the valve was mostly closed was not seen for half an hour).
            dt = 0.0 if self.w_ff_at is None else clamp(now - self.w_ff_at, 0.0, DT_MAX_S)
            limit = WATER_FF_K_PER_MIN * dt / 60.0
            self.w_ff += clamp((w - self.w_ff) * (1.0 - math.exp(-dt / WATER_FF_TAU_S)), -limit, limit)
            act = True
        else:
            act = False  # still water: the last value from flowing water stands
        self.w_ff_src = source
        self.w_ff_at = now
        return self.w_ff, act

    # ------------------------------------------------------ pulses at the seat
    def forget_pulse_low(self) -> None:
        """Forget that `low` was lowered (the owner changed the pulse settings)."""
        self.pulse_low_drop = 0
        self.low_since = None
        self.low_note = None

    def _pulse_stop(self) -> None:
        self.pulsing = False
        self.p_start = None
        self.p_period = None
        self.tuner.reset()
        self.p_acc = 0.0
        self.p_on = 0.0
        self.p_plan = None
        self.p_off_at = None

    def _carry_real_on(self, now: float, old_start: float | None) -> None:
        """The last period's pulse as it really was (its on-time on the looks' grid) into the carry."""
        plan, self.p_plan = self.p_plan, None
        if plan is None or old_start is None:
            return
        start, planned, low, high, crack, spp = plan
        if planned <= 0:  # (also with an instant valve: at 20 s periods one look is a tenth of the period)
            return
        end = self.p_off_at if self.p_off_at is not None else now
        real = clamp(end - old_start, 0.0, now - old_start)
        extra = (pulse_delivered(real, start, low, high, crack, spp)
                 - pulse_delivered(planned, start, low, high, crack, spp))
        self.p_acc = clamp(self.p_acc - extra, -float(now - old_start), float(now - old_start))

    def _dip_filter(self, now: float, y: float, frost_lock: bool, air_source: str | None = None) -> float:
        """A fall of more than GLITCH_DROP_K in one look is held at the last good air for up to
        GLITCH_HOLD_S (the T2AH's short downward glitches); rises pass at once. Off under the frost lock,
        and off while the own 1-Wire sensor steers (1.14.0-beta.20: it has no such glitches, and with
        20 s pulses a real fall of 0.3 K per look is the air answering the valve)."""
        if (not frost_lock and air_source != "onewire" and self.y_good is not None
                and y < self.y_good - GLITCH_DROP_K):
            if self.dip_since is None or now < self.dip_since:
                self.dip_since = now
                self.glitches += 1
            if now - self.dip_since < GLITCH_HOLD_S:
                return self.y_good
        self.dip_since = None
        self.y_good = y
        return y

    def _pulsed(self, args: dict, low: float, high: float, period: float, spp: float = 0.0,
                crack: float = CRACK_AUTO, air_source: str | None = None) -> dict[str, object]:
        """The law with pulses at the seat (1.14.0-beta.11): the PI runs as always on the continuous
        opening u; while u is between `low` and `high` and nothing else rules (frost, the ceiling, the
        summer lock, a minimum above `low`) the valve gets `high` for the duty (u - low) / (high - low)
        of each period and `low` the rest.

        With a motor speed (``spp`` s/%, 1.14.0-beta.19) the on-time is sized to the motor: the
        opening-seconds above the opening point ``crack`` of the pulse (ramp up, hold, ramp down after
        the command drops) match duty * period seconds of an instant valve at `high`
        (``pulse_on_time``); what one period cannot give, or gave too much, is carried to the next."""
        now = float(args["now"])
        y = float(args["air"])
        if math.isfinite(y):
            y = args["air"] = self._dip_filter(now, y, bool(args["frost_lock"]), air_source)
        low_eff = max(OUTPUT_MIN_PERCENT, low - self.pulse_low_drop)
        self.pulse_low_eff, self.pulse_high = low_eff, high
        min_percent = float(args["min_percent"])
        cold_coil = bool(args["frost_lock"]) and not args["coil_warm"]
        u_lo_raw = max(clamp(min_percent, OUTPUT_MIN_PERCENT, 30.0), FROST_MIN_PERCENT if cold_coil else 0.0,
                       FROST_GUARD_PERCENT if args["frost_guard"] else 0.0)
        # Below `low` the valve is closed anyway: the floor keeps the PI out of that dead band. Not
        # under the summer lock or the air ceiling: those may close the valve further than `low`
        # (and must never open it, as a floor above the opening in force would).
        y_hi = _air_high(y, args.get("air_high"))
        if not args["no_raise"] and not (math.isfinite(y_hi) and y_hi >= AIR_STEER_DOWN_C):
            args["min_percent"] = max(min_percent, low_eff)
        # The PI sees its own state: the continuous opening and its own output, not the pulses.
        if self.started:
            if self.pulsing and self.u is not None:
                args["output"] = self.u
            if self.b_law is not None:
                self.b = self.b_law
        result = dict(self._law(**args))
        self.b_law = self.b
        override = result.get("override")
        zone = (self.started and self.u is not None and override in ("none", "low", "cold")
                and not args["no_raise"] and y_hi < AIR_STEER_DOWN_C
                and u_lo_raw <= low_eff + 1e-9 and high <= clamp(float(args["max_percent"]), 20.0, 100.0) + 1e-9
                and self.u < high and (self.pulsing or self.u > low_eff + 1e-6))
        if not zone:
            self._pulse_stop()
            result.update(pulse_active=False, pulse_duty=None, pulse_on_s=None, pulse_crack_percent=None)
        else:
            if self.pulsing and self.p_start is not None and now < self.p_start:
                self.p_start = now
                self.p_off_at = None
            if self.pulse_auto:
                self.tuner.note(now, y)
                period = self.p_period if self.pulsing and self.p_period is not None else PULSE_AUTO_START_S
            if not self.pulsing or self.p_start is None or now - self.p_start >= period - 1e-9:
                old_start = self.p_start if self.pulsing else None
                self._carry_real_on(now, old_start)
                self.p_off_at = None
                self.p_start = now if not self.pulsing or self.p_start is None else self.p_start + period
                if now - self.p_start >= period:  # a gap: start the clock afresh
                    self.p_start = now
                self.p_duty = clamp((self.u - low_eff) / (high - low_eff), 0.0, 1.0)
                if self.pulse_auto:
                    period = self._next_period(now, y, low_eff, high, args)
                self.p_period = period
                wanted = min(self.p_acc + self.p_duty * period, period)  # seconds of an instant valve at `high`
                c = crack if crack > CRACK_AUTO else low_eff + CRACK_ABOVE_LOW
                c = clamp(c, low_eff, high - 0.5)
                self.p_crack = c
                start = self.motor_pos if self.motor_pos is not None else low_eff
                on = pulse_on_time(wanted, period, start, low_eff, high, c, spp)
                min_on, min_off = pulse_minimums(period)
                on = on if on >= min_on - 1e-9 else 0.0
                if on > 0 and period - on < min_off:
                    on = period
                self.p_on = on
                self.p_acc = max(-period, wanted - pulse_delivered(on, start, low_eff, high, c, spp))
                self.p_plan = (start, on, low_eff, high, c, spp)
            self.pulsing = True
            if self.hot:  # clearly too warm: no more heat this period, and none owed to the next
                self.p_on = min(self.p_on, now - self.p_start)
                self.p_acc = min(self.p_acc, 0.0)
                self.p_duty = 0.0
            out = high if now - self.p_start < self.p_on else low_eff
            if out == low_eff and self.p_on > 0 and self.p_off_at is None:
                self.p_off_at = now
            if self.p_plan is not None and self.hot:
                self.p_plan = (*self.p_plan[:1], self.p_on, *self.p_plan[2:])
            self.b = out
            where = f"luft {danish(y)} °C, mål {danish(self.goal)} °C"
            every = (f"hvert {period / 60:g}. minut" if period % 60 == 0 and period > 60 else
                     "hvert minut" if period == 60 else f"hvert {period:.0f}. sekund")
            why = (f"Luften er for varm: holder ventilen lukket ({low_eff:g} %) · {where}" if self.hot else
                   f"Korte varmestød: {high:g} % i {self.p_on:.0f} sek. {every} · {where}" if self.p_on > 0
                   else f"Holder ventilen lukket ({low_eff:g} %) · {where}")
            result.update(output_percent=out, override="pulse", why=why, pulse_active=True,
                          pulse_duty=round(100.0 * self.p_duty, 1), pulse_on_s=round(self.p_on, 1),
                          pulse_period_s=round(period),
                          pulse_crack_percent=round(self.p_crack, 1) if self.p_crack is not None else None)
        if self.pulsing:
            self.eq_map = (low_eff, high, self.p_crack if self.p_crack is not None else low_eff + CRACK_ABOVE_LOW)
            self._note_average(now, args["model"] if args["model"] is not None else self.model, period)
        else:
            self.eq_map = None
        self._check_low(now, float(result["output_percent"]), low, low_eff, args["air_in"], str(result["override"]),
                        result)
        result.update(pulse_low_percent=self.pulse_low_eff, pulse_high_percent=high,
                      pulse_low_lowered=self.pulse_low_drop, continuous_percent=(
                          round(self.u, 2) if self.u is not None else result.get("continuous_percent")))
        return result

    def _next_period(self, now: float, y: float, low: float, high: float, args: dict) -> float:
        """The period the coil model and the measured swing allow (afterheat_pulse_auto)."""
        model = args["model"] if args["model"] is not None else self.model
        water = self.w_ff if self.w_ff is not None else num(args["water"])  # (from flowing water, see _water)
        lift = model.scale(num(args["fan"]), water, num(args["air_in"])) * max(
            0.0, self._lift(model, high) - self._lift(model, low))
        return self.tuner.next_period(now, lift=lift, tau=min(model.tau_up, model.tau_down), duty=self.p_duty,
                                      error=y - float(self.r if self.r is not None else args["target"]),
                                      hold_short=bool(args["frost_lock"] or args["frost_guard"]))

    def _check_low(self, now: float, sent: float, low: float, low_eff: float, air_in: object, override: str,
                   result: dict) -> None:
        """The valve sits at `low` for PULSE_LOW_CHECK_S and the air stays clearly warm (more than the
        leak can give): the valve does not close there, so `low` goes 1 % down (at most PULSE_LOW_MAX_DROP)."""
        before = num(air_in)
        at_low = self.started and abs(sent - low_eff) < 1e-6
        warm = (before is not None and self.y_f is not None and self.r is not None
                and self.y_f > self.r + PULSE_LOW_WARM_K and self.y_f > before + PULSE_LOW_OVER_BEFORE_K)
        if at_low and warm:
            if self.low_since is None or now < self.low_since:
                self.low_since = now
            elif now - self.low_since >= PULSE_LOW_CHECK_S - 1e-9 and self.pulse_low_drop < PULSE_LOW_MAX_DROP:
                self.pulse_low_drop += 1
                self.low_since = now
                new = max(OUTPUT_MIN_PERCENT, low - self.pulse_low_drop)
                text = f"Ventilen lukkede ikke helt ved {low_eff:g} %: lukker nu ved {new:g} %"
                self.low_note = (now, override, text)
                self.pulse_low_eff = new
                LOG.warning("Afterheat valve: the air stays warm at %.0f %%; the pulses now close at %.0f %%",
                            low_eff, new)
        else:
            self.low_since = None
        if self.low_note is not None:
            since, seen, text = self.low_note
            if seen != override or now < since or now - since > PULSE_LOW_NOTE_S:
                self.low_note = None
            else:
                result["why"] = text

    def _law(self, *, now: float, air: float, output: float | None, target: float, fan: float | None,
             water: float | None, air_in: float | None, frost_lock: bool, frost_floor: float, gain: float,
             integral_minutes: float, warm_bias_k: float, soft_floor_k: float, hard_floor_k: float,
             min_percent: float, max_percent: float, coil_warm: bool, frost_guard: bool, no_raise: bool,
             model: CoilModel | None, trend: float | None, hac1_mean: float | None,
             step: float, air_high: float | None = None, air_low: float | None = None,
             resume: float | None = None, water_source: str | None = None) -> dict[str, object]:
        """The PI law (unchanged by the pulses): see ``update``."""
        del trend  # same keywords as DirectValveController.update
        model = model if model is not None else self.model
        y = float(air)
        if not math.isfinite(y) or num(target) is None:
            raise ValueError("ingen gyldig lufttemperatur eller mål")
        # The safety limits on the air: the warmer reading for the ceiling, the colder for frost.
        y_hi, y_lo = _air_high(y, air_high), _air_low(y, air_low)
        u_in = num(output)
        if self.learn and u_in is not None:
            averaged = self.averaged_percent(float(now))  # (the simulator: as ValveSupervisor.model_percent)
            model.observe(now, y, (u_in if averaged is None else averaged) / 10.0, fan, water, air_in,
                          0.0 if averaged is None else self.averaged_lag())
        if self.started and self.last_update is not None and 0 <= now - self.last_update < UPDATE_S - 1e-6:
            return self.result
        dt = 0.0 if self.last_update is None else clamp(now - self.last_update, 0.0, DT_MAX_S)
        self.last_update = now

        # The supply as the law takes it (from flowing water, rate-limited; see _water).
        water, ff_ok = self._water(now, water, water_source)
        scale = model.scale(fan, water, air_in)
        base = model.base(air_in)
        ff_prev = self.ff_prev
        self.ff_prev = (water, num(air_in)) if water is not None else None
        cold_coil = frost_lock and not coil_warm
        goal = float(target)
        if cold_coil:
            goal = max(goal, math.ceil(float(frost_floor)) + FROST_TARGET_MARGIN_K)
        goal = min(goal, AIR_TARGET_MAX_C)
        r = goal + clamp(float(warm_bias_k), 0.0, 1.0)
        self.goal, self.r = goal, r
        u_lo = max(clamp(float(min_percent), OUTPUT_MIN_PERCENT, 30.0),
                   FROST_MIN_PERCENT if cold_coil else 0.0, FROST_GUARD_PERCENT if frost_guard else 0.0)
        u_hi = max(u_lo, clamp(float(max_percent), 20.0, 100.0))
        kp = self._kp(float(gain), model)
        ti = 60.0 * clamp(float(integral_minutes), *TI_MINUTES_RANGE)

        whole = float(step) >= WHOLE_STEP - 1e-9
        if not self.started:
            return self._start(now, y, u_in, r, base, scale, kp, u_lo, u_hi, model, hac1_mean, no_raise, whole,
                               y_high=y_hi, resume=resume)

        u0 = u_in if u_in is not None else self.b
        u_prev = self.u if self.u is not None else u0
        b_prev = self.b if self.b is not None else u0
        # 4. Smith predictor: the model's lag without and with the dead time, in kelvin.
        steady_f = scale * self._lift(model, u0)
        tau = model.tau_up if steady_f > self.z_f else model.tau_down
        self.z_f += (steady_f - self.z_f) * (1 - math.exp(-dt / tau))
        self.history.append((now, u0))
        steady_d = scale * self._lift(model, self._delayed(now, model.dead))
        tau = model.tau_up if steady_d > self.z_d else model.tau_down
        self.z_d += (steady_d - self.z_d) * (1 - math.exp(-dt / tau))
        if self.y_f is None or abs(y - self.y_f) > Y_NOISE_K:
            self.y_f = y
        else:
            self.y_f += (1 - math.exp(-dt / Y_FILTER_S)) * (y - self.y_f)
        predicted = self.y_f + self.z_f - self.z_d
        # 5.-6. Error with the cold side weighted, and the gains.
        e = r - predicted
        e_w = COLD_WEIGHT * e if e > 0 else e
        if self.kp is not None and abs(kp - self.kp) > 1e-12:
            self.integral += (self.kp - kp) * e_w  # bumpless gain change
        self.kp = kp
        # 7. Feed-forward + PI in kelvin of lift, linearised through the model's lift table.
        v = (r - base) + kp * e_w + self.integral
        wanted = clamp(self._percent(model, v / scale), 0.0, 100.0)
        # 8. Limits: summer lock and the air ceiling never open further than now.
        override = "none"
        if no_raise:
            capped = min(u_hi, max(u0, u_lo))
            if wanted > capped + 1e-9:
                override = "summer"
            u_hi = capped
        if y_hi >= AIR_STEER_DOWN_C:
            u_hi = min(u_hi, max(u0, u_lo))
            override = "ceiling"
        # 9. Too cold now (or soon): never close.
        cold = y < goal - float(soft_floor_k) or predicted < goal - float(hard_floor_k)
        u_c = max(wanted, u_prev) if cold else wanted
        # 9b. Clearly too warm now and as predicted (live 2026-12-10: after a cold start the air ran
        # 6.5 K past the goal while the valve closed at the normal pace): close as fast as it opens when cold.
        hot_now = not cold and self.y_f > r + HOT_K and predicted > r + HOT_K
        if not hot_now:
            self.hot_since = None
        elif self.hot_since is None or now < self.hot_since:
            self.hot_since = now
        hot = hot_now and now - self.hot_since >= HOT_HOLD_S - 1e-9
        self.hot = hot
        # 10. Slew: the air moves at most so fast, the valve at most so far.
        rate = (SLEW_COLD_K_PER_MIN if cold and u_c > u_prev else
                SLEW_HOT_K_PER_MIN if hot and u_c < u_prev else SLEW_K_PER_MIN)
        if u_c > u_prev and not cold_coil and self.model_learning(model):
            # A model still learning (a fresh prior after "Lær forfra"): open at half the pace, also
            # when too cold (a cold start overshot 6.5 K live). Closing and the frost lock keep their pace.
            rate *= SLEW_LEARNING_SHARE
        step_k = rate * dt / 60.0 / scale
        lift_prev = self._lift(model, u_prev)
        # 10a. Disturbance feed-forward (1.14.0-beta.20): the supply moved, so the opening in force no longer
        # gives the same air. The air slew is counted from the opening that gives the air it gave before
        # (the same lift in kelvin at the new supply): a lower supply opens at once, before the air falls,
        # not at the slew's pace. Only between two real supply readings from flowing water of the same
        # source (never when one goes missing or the source changes), and as the model's own scale sees it
        # (the same fan; a scale at its clamp gives no change).
        u_ff = u_prev
        if ff_ok and ff_prev is not None and self.ff_prev is not None:
            ratio = model.scale(fan, *ff_prev) / scale
            if abs(ratio - 1.0) > 1e-6:
                lift_prev = clamp(lift_prev * ratio, 0.0, max(model.lift))
                u_ff = clamp(self._percent(model, lift_prev), 0.0, 100.0)
        low_u = min(u_prev, u_ff, self._percent(model, lift_prev - step_k))
        high_u = max(u_prev, u_ff, self._percent(model, lift_prev + step_k))
        move = SLEW_PERCENT_PER_MIN * dt / 60.0
        u_s = clamp(u_c, max(low_u, u_prev - move), min(high_u, u_prev + move))
        if y_hi >= AIR_MAX_C:
            u_s = min(u_s, u_prev - CEILING_STEP_PERCENT)
        u_star = clamp(u_s, u_lo, u_hi)
        if not math.isfinite(u_star) or not math.isfinite(v):
            raise ValueError("ventilstyringen regnede et ugyldigt tal")
        # 11. Anti-windup: no integration against a limit, nor towards cold while cold.
        up_blocked = u_c > u_star + 1e-9 or u_star >= u_hi - 1e-9
        down_blocked = u_c < u_star - 1e-9 or u_star <= u_lo + 1e-9
        if not ((e_w > 0 and up_blocked) or (e_w < 0 and down_blocked) or (cold and e_w < 0)):
            self.integral += kp * e_w * dt / ti
        if hot and self.integral > 0:  # windup from a cold start fades instead of holding the valve open;
            # not cut to 0 at once, or the air dips well below the goal afterwards (review of beta.17)
            self.integral *= math.exp(-dt / HOT_BLEED_S)
        self._clamp_integral(model, scale, r, base, u_lo, u_hi)
        # 12. 0.1 % output (whole percent when the Shelly takes nothing else), changed only when the
        # wish moved the hysteresis away. The continuous command u stays as it is: only b is rounded.
        low_b, high_b = _grid_limits(u_lo, u_hi, whole)
        if whole:
            b_prev = _on_grid(b_prev, True)  # an opening from before the Shelly said "whole percent"
        b = next_output(u_star, b_prev, low_b, high_b, whole)
        # 13. Frost: the air is at the frost floor and will still be so (the predictor sees what is
        # already on its way through the dead time): open 2 % more this update, and the PI goes on
        # from the raised opening instead of steering it back down afterwards.
        frost_limit = math.ceil(float(frost_floor)) + FROST_RAISE_MARGIN_K
        # On the colder reading (the other after-coil sensor), its offset carried into the prediction.
        if cold_coil and y_lo < frost_limit and predicted + (y_lo - y) < frost_limit:
            b = round(min(high_b, max(b, b_prev + FROST_RAISE_PERCENT)), 1)
            override = "frost"
            self.integral = max(self.integral, scale * self._lift(model, b) - (r - base) - kp * e_w)
            self._clamp_integral(model, scale, r, base, u_lo, u_hi)
        self.u = max(u_star, b) if override == "frost" else u_star
        self.b = b
        self.limits = (u_lo, u_hi)
        if override == "none":
            override = ("cold" if cold and u_c > wanted + 1e-9 else
                        "low" if b <= low_b + 1e-9 and wanted < b else "high" if b >= high_b - 1e-9 and wanted > b
                        else "none")
        self.result = {"output_percent": b, "wanted_percent": round(wanted, 1), "override": override,
                       "why": self._why(override, b, b_prev, y, goal, u_lo, cold_coil, frost_guard, hot),
                       "continuous_percent": round(u_star, 2), "limits": (round(low_b, 1), round(high_b, 1))}
        return self.result

    @staticmethod
    def model_trust(model: CoilModel) -> tuple[bool, bool]:
        """(learned, trusted): the model has learned long enough to be used at all, and its
        minute-ahead predictions are good enough for its opening to start a takeover."""
        learned = model.learned_s >= START_MODEL_MINUTES * 60.0
        error = model.prediction_error()
        return learned, learned and error is not None and error <= START_MODEL_ERROR_K

    @classmethod
    def model_learning(cls, model: CoilModel) -> bool:
        """The model is still learning (the law opens at half its pace): not learned yet, and not yet
        LEARNING_PACE_MAX_S since it began with minute-ahead predictions under START_MODEL_ERROR_K."""
        if cls.model_trust(model)[0]:
            return False
        error = model.prediction_error()
        return not (getattr(model, "observed_s", 0.0) >= LEARNING_PACE_MAX_S
                    and error is not None and error < START_MODEL_ERROR_K)

    def _start_opening(self, model: CoilModel, u_in: float | None, r: float, base: float, scale: float,
                       hac1_mean: float | None, warm: bool, low: float) -> tuple[float, str]:
        """Where a takeover starts (%) and why: the model's steady opening for the control target
        when it is trusted; else HAC1's mean opening while it drove lately; else the model's opening
        anyway once it has learned; else the opening in force (``u_in``, ``start_from_output`` only).

        In the supervisor (``start_from_output`` False, 1.14.0-beta.21) never HAC1's level now: HAC1 sets it
        by its own rules (live 2026-12-10, a restart of the gateway: level 3-4, so 30-40 %, while the Shelly
        had pulsed at 11-16 % with the air on target; the air went 8 K over). An opening not backed by a
        trusted model is not taken while the air is already at or over the goal (``warm``) either. The
        fallback is closed (``low``), and the law opens from there at its normal pace."""
        learned, trusted = self.model_trust(model)
        u_model = self._percent(model, max(0.0, r - base) / scale) if learned else None
        if u_model is not None and not math.isfinite(u_model):
            u_model = None
        mean = num(hac1_mean)
        if u_model is not None and trusted:
            return u_model, "model"
        if self.start_from_output:
            warm = False
        if not warm and mean is not None:
            return mean, "hac1_avg"  # where HAC1 really held the valve lately: bumpless, not a guess
        if not warm and u_model is not None:
            if not self.start_from_output:
                # An untrusted model's opening is a guess: at most a small step over closed (1.14.0-beta.21).
                return max(low, min(u_model, low + START_UNTRUSTED_STEP_PERCENT)), "model"
            return u_model, "model"
        if self.start_from_output and u_in is not None:
            return u_in, "hac1_level"
        return low, "safe"

    def _start(self, now: float, y: float, u_in: float | None, r: float, base: float, scale: float, kp: float,
               u_lo: float, u_hi: float, model: CoilModel, hac1_mean: float | None = None,
               no_raise: bool = False, whole: bool = False, y_high: float | None = None,
               resume: float | None = None) -> dict[str, object]:
        """Bumpless: from the start opening, the predictor settled on it, the integral matching it.
        ``resume``: the opening the law had before the opening-point measurement (it goes on from there)."""
        low_b, high_b = _grid_limits(u_lo, u_hi, whole)
        resume = num(resume)
        if resume is not None and math.isfinite(resume):
            u0, source = resume, self.resume_source
        else:
            goal = self.goal if self.goal is not None else r
            u0, source = self._start_opening(model, u_in, r, base, scale, hac1_mean, y >= goal, low_b)
        if u_in is not None and u0 is not None and (no_raise or _air_high(y, y_high) >= AIR_STEER_DOWN_C) and u_in < u0:
            u0, source = u_in, "hac1_level"  # the summer lock and the air ceiling: never more open than HAC1 had it
        u0 = _on_grid(clamp(u0 if u0 is not None else low_b, low_b, high_b), whole)
        self.z_f = self.z_d = scale * self._lift(model, u0)
        self.history = deque([(now, u0)])
        self.y_f = y
        e = r - y
        e_w = COLD_WEIGHT * e if e > 0 else e
        self.kp = kp
        self.integral = scale * self._lift(model, u0) - (r - base) - kp * e_w
        self._clamp_integral(model, scale, r, base, u_lo, u_hi)
        self.u = self.b = u0
        self.limits = (u_lo, u_hi)
        self.started = True
        self.start_source = source
        self.result = {"output_percent": u0, "wanted_percent": u0, "override": "start",
                       "why": f"Overtager fra HAC1 ved {_pct(u0)} ({START_WORDS[source]})", "continuous_percent": u0,
                       "limits": (round(low_b, 1), round(high_b, 1)), "start_source": source}
        return self.result

    def _clamp_integral(self, model: CoilModel, scale: float, r: float, base: float, u_lo: float,
                        u_hi: float) -> None:
        low = scale * self._lift(model, u_lo) - (r - base) - 1.0
        high = scale * self._lift(model, u_hi) - (r - base) + 1.0
        self.integral = clamp(self.integral, low, high)

    @staticmethod
    def _why(override: str, b: float, b_prev: float, y: float, goal: float, u_lo: float, cold_coil: bool,
             frost_guard: bool, hot: bool = False) -> str:
        where = f"luft {danish(y)} °C, mål {danish(goal)} °C"
        if override == "frost":
            return f"Frostsikring: luften er for kold, åbner til {_pct(b)}"
        if override == "ceiling":
            return f"Luften er over {danish(AIR_STEER_DOWN_C, 0)} °C: åbner ikke mere · {where}"
        if override == "summer":
            return f"Sommerspærre: åbner ikke mere · {where}"
        if override == "cold":
            return f"Luften er for kold: åbner hurtigere · {where}"
        if override == "low" and frost_guard and u_lo >= FROST_GUARD_PERCENT:
            return f"Frostføleren er kølig: mindst {_pct(u_lo)} åben · {where}"
        if override == "low" and cold_coil and u_lo >= FROST_MIN_PERCENT:
            return f"Frostsikring: mindst {_pct(u_lo)} åben · {where}"
        if override == "low":
            return f"Ventilen står på det mindste · {where}"
        if override == "high":
            return f"Ventilen står på det højeste · {where}"
        if b > b_prev:
            return f"Åbner lidt mere · {where}"
        if hot and b <= b_prev:
            return f"Luften er for varm: lukker hurtigere · {where}"
        if b < b_prev:
            return f"Lukker lidt · {where}"
        return f"Holder ventilen · {where}"


# ------------------------------------------------------------ the supervisor
class ValveSupervisor:
    """Decides whether the Shelly drives the valve, runs the law and keeps HAC1's shadow setpoint."""

    def __init__(self, state_path: str | Path | None = None) -> None:
        self.law = ValveLaw()
        self.law.start_from_output = False  # its first ``output`` is HAC1's level (see ValveLaw._start_opening)
        # The law's opening kept on disk while the Shelly drives (SAVED_MAX_AGE_S): read once at the start
        # of the gateway, used by the first takeover only, removed when HAC1 takes the valve back.
        self.state_path = Path(state_path) if state_path else None
        self.saved = self._load_saved()
        self.saved_at: float | None = None
        # Until when (wall) the Shelly holds the law's opening after a planned stop (STOP_HOLD_S): the driver
        # must not switch it off before the first decision of this process.
        self.hold_until: float | None = (self.saved or {}).get("hold_until")
        self.frost_floor_up = False  # the frost rules raised the floor at the last look
        self.model_average: float | None = None  # this look's opening for the coil model (model_percent)
        self.model_lag = 0.0                     # ... and how long ago its middle lies (model_lag_s)
        self.state = STATE_HAC1
        self.command: float | None = None
        self.shadow: int | None = None
        self.reason = "HAC1 styrer ventilen (valgt)"
        self.handback_reason: str | None = None
        self.handback_at: float | None = None
        self.retry_at: float | None = None
        self.started_at: float | None = None
        self.start_output = 0.0
        self.start_mean: float | None = None
        # HAC1's opening while it really drove the valve: (from, to, %) spans and the last look (clock, %).
        self.hac1_spans: deque[tuple[float, float, float]] = deque()
        self.hac1_last: tuple[float, float] | None = None
        # Each takeover is a new session; the driver reports its counters per session.
        self.session = 0
        self.host = ""
        self.faults: deque[float] = deque()
        self.frost_hold_until: float | None = None
        self.cold_hold_until: float | None = None
        self.cold_air_since: float | None = None
        self._heating_since: float | None = None
        self.saves_seen: int | None = None
        self.watchdog_s = SETTING_DEFAULTS["afterheat_shelly_watchdog_s"]
        self.renew_s = SETTING_DEFAULTS["afterheat_shelly_renew_s"]
        self.settings = ValveSettings()
        self.pulse_key: tuple[bool, int, int, int] | None = None  # the pulse settings last seen
        # (wall time, old state, new state, reason) for the change log; drained by the runtime.
        self.events: list[tuple[float, str, str, str]] = []
        self.last_result: dict[str, object] = {}
        # The owner's measurement of where the valve starts to pass water (valve_crack_test, 1.14.0-beta.19).
        self.crack_test = CrackTest()
        # Why the opening-point measurement cannot start now (None: it can, or it runs), 1.14.0-beta.25.
        self.crack_blocked: str | None = None
        self.resume_percent: float | None = None  # the law's opening before the measurement
        # The rest while the heating pump stands still (see PUMP_REST_MAX_RESUME_S).
        self.pump_pause = False
        # The law's opening before the pump stopped, and when: kept until the pump is told to run again, also over
        # an interrupted rest (frost, a lost reading), where the law winds open with no water moving.
        self.pump_u: float | None = None
        self.pump_since: float | None = None
        self.pump_age = 0.0
        self.pump_hot_since: float | None = None  # the air stays warm in spite of it since
        self.pump_doubt = False                   # ... so the reading is wrong: ignored until the pump "runs"
        self.pump_supply: float | None = None     # the supply before the rest, used until the pipe is warm again
        self.pump_supply_until: float | None = None
        self.closed_since: float | None = None  # the valve at `low` without a pulse since (clock)
        self.seat_leak = False
        self.seat_leak_text: str | None = None
        self.status: dict[str, object] = self._status({}, None, None)

    @property
    def driving(self) -> bool:
        return self.state in DRIVING_STATES

    @staticmethod
    def _hac1_alive(inp: PilotInputs) -> bool:
        """True only when HAC1 is installed and its output level is fresh (RS485 link alive)."""
        return bool(inp.hac1_present) and AfterheatPilot._fresh(inp.level, inp.level_age)

    def _shelly_heating_confirmed(self, inp: PilotInputs, s: ValveSettings, raw: float | None, clock: float) -> bool:
        """True when Shelly is near full opening AND heating is confirmed over FROST_HEATING_CONFIRM_S."""
        high_open = (self.driving and self.command is not None
                     and self.command >= max(FROST_HEATING_MIN_OPEN_PERCENT, s.max_percent - 5.0))
        before = num(inp.before_heater)
        cold_after = _air_low(raw, num(inp.air_low)) if raw is not None else None
        air_lift = (cold_after is not None and before is not None
                    and cold_after - before >= FROST_HEATING_AIR_LIFT_K)
        water_flow = num(inp.water_flow)
        water_ret = num(inp.water_return)
        water_warm = (water_flow is not None and water_ret is not None
                      and water_flow >= 25.0 and water_ret >= s.coil_c + 6.0 and water_flow >= water_ret)
        if high_open and (air_lift or water_warm):
            if self._heating_since is None or clock < self._heating_since:
                self._heating_since = clock
            return clock - self._heating_since >= FROST_HEATING_CONFIRM_S
        self._heating_since = None
        return False

    # ---------------------------------------------------------------- rules
    def _blocker(self, inp: PilotInputs, s: ValveSettings, frost: float | None, clock: float) -> str | None:
        """Rows 1-8: why the Shelly must not drive right now (HAC1 drives), or None."""
        hac1_alive = self._hac1_alive(inp)
        frost_standalone = inp.frost_lock and not hac1_alive
        if s.actuator != "shelly" or not s.host or inp.mode != "pi":
            return "HAC1 styrer ventilen (valgt)"
        if not inp.afterheat_on or inp.target is None:
            return "HAC1 styrer ventilen (eftervarmen er slukket)"
        if inp.override:
            return "HAC1 styrer ventilen (forsøg i gang)"
        if inp.fans_stopped and not frost_standalone:
            return "HAC1 styrer ventilen (anlægget er slukket)"
        if inp.cool_boost:
            return "Køl: HAC1 lukker ventilen"
        if inp.free_cooling:
            return "Frikøling: HAC1 styrer ventilen"
        if not inp.master:
            return NOT_MASTER
        if not frost_standalone:
            if ((inp.hac1_present and not AfterheatPilot._fresh(inp.level, inp.level_age))
                    or not AfterheatPilot._fresh(inp.t2ah, inp.t2ah_age)):
                return "Forældet måling"
        if self.frost_hold_until is not None:
            if not hac1_alive or (clock >= self.frost_hold_until
                                  and (frost is None or frost >= s.coil_c + FROST_GUARD_K)):
                self.frost_hold_until = None
            else:
                return "Frostføleren er kold – HAC1 tager over"
        if inp.frost_lock and hac1_alive and frost is None:
            return "Frostføleren svarer ikke"
        if self.cold_hold_until is not None:
            if not hac1_alive or clock >= self.cold_hold_until:
                self.cold_hold_until = None
            else:
                return "For kold luft efter varmefladen"
        return None

    def _fault(self, link: dict, s: ValveSettings, clock: float, wall: float) -> str | None:
        """Rows 9-11 and the relay check, judged on the driver's report for this session."""
        if int(num(link.get("failures")) or 0) >= FAILED_PASSES:
            return "Shellyen svarer ikke"
        if link.get("host") not in (None, s.host):
            return None  # the driver has not caught up with a new address yet
        if link.get("session") == self.session:
            errors = error_text(link.get("errors"))
            if errors:
                return f"Shellyen melder fejl: {errors}"
            if int(num(link.get("mismatches")) or 0) >= MISMATCH_LIMIT:
                return "Shellyen gør ikke, som den får besked på"
            if s.relay_min_w > 0 and int(num(link.get("relay_low")) or 0) >= RELAY_LOW_LIMIT:
                return "Relæet trækker ikke – HAC1 styrer"
            if self.state == STATE_STARTING and int(num(link.get("ok_readbacks")) or 0) > 0:
                self._set_state(STATE_SHELLY, "Shellyen styrer ventilen", wall)
        if self.state == STATE_STARTING and self.started_at is not None and clock - self.started_at > START_TIMEOUT_S:
            # One low readback is all a start gets in time (the next comes with the renewal).
            if (s.relay_min_w > 0 and link.get("session") == self.session
                    and (link.get("relay_ok") is False or int(num(link.get("relay_low")) or 0) >= 1)):
                return "Relæet trækker ikke – HAC1 styrer"
            return "Shellyen gør ikke, som den får besked på"
        return None

    @staticmethod
    def _not_ready(link: dict, s: ValveSettings) -> str | None:
        """Why the Shelly cannot take over yet (no count towards the latch), or None."""
        if link.get("host") != s.host or link.get("online") is None:
            return "Venter på svar fra Shellyen"
        if link.get("online") is not True:
            return "Shellyen svarer ikke"
        errors = error_text(link.get("errors"))
        if errors:
            return f"Shellyen melder fejl: {errors}"
        return None

    # ---------------------------------------------------------- transitions
    def _set_state(self, state: str, reason: str, wall: float | None = None) -> None:
        if state != self.state:
            self.events.append((wall if wall is not None else 0.0, self.state, state, reason))
            del self.events[:-20]
            self.state = state

    def _handback(self, reason: str, clock: float, wall: float, fault: bool, *,
                  fast_retry: bool = False) -> None:
        old = self.state
        self.handback_reason, self.handback_at = reason, wall
        self._clear_saved()
        self.command, self.shadow = None, None
        self.law.reset()
        self.resume_percent = None  # a resume holds only inside the same driving session
        if fault:
            while self.faults and self.faults[-1] > clock:
                self.faults.pop()
            self.faults.append(clock)
            while self.faults and clock - self.faults[0] > LATCH_WINDOW_S:
                self.faults.popleft()
            if len(self.faults) >= LATCH_FAULTS:
                self.retry_at = None
                self._set_state(STATE_LATCHED, f"{reason} · slået fra til næste gem", wall)
            else:
                cooldown = min(FAULT_COOLDOWN_S, FROST_LATCH_RETRY_S) if fast_retry else FAULT_COOLDOWN_S
                self.retry_at = clock + cooldown
                self._set_state(STATE_COOLDOWN, reason, wall)
        else:
            self.retry_at = None
            self._set_state(STATE_HAC1, reason, wall)
        LOG.warning("Afterheat valve: %s -> %s (%s)", old, self.state, reason)

    def _start(self, inp: PilotInputs, s: ValveSettings, clock: float, wall: float) -> None:
        self.law.reset()
        self.pump_pause = self.pump_doubt = False
        self.pump_u = self.pump_since = self.pump_hot_since = self.pump_supply = self.pump_supply_until = None
        self.resume_percent = None  # a new session never takes up an opening from an earlier one ...
        saved, self.saved = self.saved, None
        if (saved is not None and 0.0 <= wall - saved["at"] <= SAVED_MAX_AGE_S
                and saved["key"] == self._saved_key(s)):
            # ... except the law's own opening from just before a restart of the gateway (same settings).
            self.resume_percent = saved["u"]
            self.law.resume_source = "saved"
            if s.pulse:
                self.law.pulse_low_drop = saved["low_drop"]
            LOG.warning("Afterheat valve: goes on from %.1f %% saved %.0f s before the restart",
                        saved["u"], wall - saved["at"])
        self.started_at = clock
        self.session += 1
        self.host = s.host
        self.shadow = None
        self.start_output = 10.0 * float(int(num(inp.level) or 0))
        self.start_mean = self.hac1_mean(clock)
        self._set_state(STATE_STARTING, "Shellyen tager over", wall)
        LOG.warning("Afterheat valve: the Shelly takes over from HAC1 level %s (HAC1 mean %s %%)", inp.level,
                    "-" if self.start_mean is None else f"{self.start_mean:.1f}")

    # ------------------------------------------------- the opening on disk
    @staticmethod
    def _saved_key(s: ValveSettings) -> list:
        """The settings a saved opening belongs to: another actuator or other limits/pulses start afresh."""
        return [s.actuator, bool(s.pulse), int(s.pulse_low), int(s.pulse_high),
                "auto" if s.pulse_auto else int(s.pulse_period_s),
                round(float(s.min_percent), 1), round(float(s.max_percent), 1),
                round(float(s.motor_s_per_percent), 2), round(float(s.crack_percent), 1)]

    def _load_saved(self) -> dict | None:
        if self.state_path is None:
            return None
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            LOG.warning("Afterheat valve: the saved opening could not be read: %s", error)
            return None
        if not isinstance(data, dict) or not isinstance(data.get("key"), list):
            return None
        u, at, drop = num(data.get("u")), num(data.get("at")), num(data.get("low_drop"))
        if u is None or at is None or not math.isfinite(u) or not math.isfinite(at):
            return None
        hold = num(data.get("hold_until"))
        return {"u": clamp(u, OUTPUT_MIN_PERCENT, 100.0), "at": at, "key": data["key"],
                "low_drop": int(clamp(drop or 0, 0, PULSE_LOW_MAX_DROP)),
                "hold_until": hold if hold is not None and math.isfinite(hold) else None}

    def _save(self, wall: float, hold_until: float | None = None) -> bool:
        """Keep the law's continuous opening on disk (at most every SAVED_EVERY_S; a hold always)."""
        u, age = (self.pump_u, self.pump_age) if self.pump_pause else (self.law.u, 0.0)
        if self.state_path is None or u is None or not (self.law.started or self.pump_pause):
            return False
        if hold_until is None and self.saved_at is not None and 0.0 <= wall - self.saved_at < SAVED_EVERY_S:
            return False
        self.saved_at = wall
        data = {"version": 1, "at": round(wall - age, 1), "u": round(float(u), 2),
                "low_drop": int(self.law.pulse_low_drop), "key": self._saved_key(self.settings)}
        if hold_until is not None:
            data["hold_until"] = round(hold_until, 1)
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_name(self.state_path.name + ".tmp")
            tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, self.state_path)
        except OSError as error:
            LOG.warning("Afterheat valve: the opening could not be saved: %s", error)
            return False
        return True

    def stop_hold(self, wall: float) -> tuple[float, int] | None:
        """A planned stop of the gateway: (opening %, seconds) the Shelly should keep until the new process
        takes over (STOP_HOLD_S), or None (it is switched off and HAC1 drives, as before).

        Only while the law itself drives steadily (not starting, not the opening-point measurement), the
        frost rules have not raised the floor, and the opening is on disk for the new process. The opening
        held is the lower of the one in force and the law's continuous one: never more than the law had."""
        s = self.settings
        u_ref = self.pump_u if self.pump_pause else self.law.u
        steady = (self.law.started and self.law.u is not None) or (self.pump_pause and self.pump_u is not None)
        if (self.state != STATE_SHELLY or self.crack_test.running or self.frost_floor_up
                or s.actuator != "shelly" or self.command is None or u_ref is None or not steady):
            return None
        if not self._save(wall, hold_until=wall + STOP_HOLD_S):
            return None
        percent = clamp(min(float(self.command), float(u_ref)), OUTPUT_MIN_PERCENT, 100.0)
        LOG.warning("Afterheat valve: the Shelly keeps %.1f %% for at most %d s over the restart", percent,
                    STOP_HOLD_S)
        return percent, STOP_HOLD_S

    def hold_remaining(self, wall: float) -> float:
        """Seconds the Shelly still holds the opening from before a planned stop (0: no hold); never more than
        STOP_HOLD_S (1.14.0-beta.25: the Pi has no clock of its own, and a wall clock set back at boot made the
        difference to the saved end hours long; the Shelly's own timer, not renewed in the hold, ends it anyway)."""
        return 0.0 if self.hold_until is None else clamp(self.hold_until - wall, 0.0, float(STOP_HOLD_S))

    def _check_hold(self, inp: PilotInputs, s: ValveSettings, block: str | None, coil_warm: bool,
                    wall: float) -> None:
        """End the hold from a planned stop: once the law drives again, the time is up, the saved opening
        is not for these settings, or a real reason (fresh readings) keeps the Shelly off. The frost rules
        always end it at once: HAC1's frost logic drives then."""
        if self.hold_until is None:
            return
        fresh = ((not inp.hac1_present or AfterheatPilot._fresh(inp.level, inp.level_age))
                 and AfterheatPilot._fresh(inp.t2ah, inp.t2ah_age))
        # Just after a start the master is not decided yet (about 10 s): nobody else drives, so that is no
        # reason to end the hold (1.14.0-beta.24; another master that is known does end it).
        undecided = block == NOT_MASTER and inp.master_pending
        saved = self.saved
        if self.hold_until - wall > STOP_HOLD_S:
            self.hold_until = wall + STOP_HOLD_S  # the wall clock was set back (see hold_remaining)
        if (self.driving or wall >= self.hold_until or self.state != STATE_HAC1
                or saved is None or saved["key"] != self._saved_key(s)
                or (block is not None and fresh and not undecided) or self.frost_hold_until is not None
                or self.cold_hold_until is not None or (self._hac1_alive(inp) and inp.frost_lock and not coil_warm)):
            self.hold_until = None

    def _clear_saved(self) -> None:
        self.saved_at = None
        if self.state_path is None:
            return
        try:
            self.state_path.unlink(missing_ok=True)
        except OSError as error:
            LOG.warning("Afterheat valve: the saved opening could not be removed: %s", error)

    # ------------------------------------------------------- HAC1's opening
    def _note_hac1(self, inp: PilotInputs, link: dict, clock: float) -> None:
        """Keep HAC1's opening (level x 10) for the spans it really drove the valve: not while the
        Pi drives, nor while the Shelly is on with its relay pulled (also when driven from outside).
        Only while HAC1 regulates the afterheat itself: not while it is off, under Køl or free cooling
        (HAC1 closes the valve), with the fans stopped or during a test (a forced setpoint)."""
        percent = hac1_percent(inp.level, inp.level_age)
        shelly_on = link.get("is_on") is True and link.get("relay_ok") is not False
        regulating = (inp.afterheat_on and inp.target is not None and not inp.override and not inp.fans_stopped
                      and not inp.cool_boost and not inp.free_cooling)
        drives = regulating and not self.driving and percent is not None and not shelly_on
        last, self.hac1_last = self.hac1_last, ((clock, float(percent)) if drives else None)
        if drives and last is not None and 0.0 < clock - last[0] <= HAC1_GAP_S:
            self.hac1_spans.append((last[0], clock, last[1]))  # the level seen held until this look
        while self.hac1_spans and self.hac1_spans[0][1] <= clock - HAC1_MEAN_S:
            self.hac1_spans.popleft()

    def hac1_mean(self, clock: float) -> float | None:
        """HAC1's time-weighted mean opening (%) over the last HAC1_MEAN_S while it drove the valve,
        None with less than HAC1_MEAN_MIN_S of it."""
        since = clock - HAC1_MEAN_S
        total = weighted = 0.0
        for begin, end, percent in self.hac1_spans:
            span = min(end, clock) - max(begin, since)
            if span > 0:
                total += span
                weighted += span * percent
        return weighted / total if total >= HAC1_MEAN_MIN_S else None

    # --------------------------------------------------------------- update
    def update(self, inp: PilotInputs, cfg: dict, link: dict | None, model: CoilModel, *,
               tolerance: dict | None = None, clock: float | None = None, saves: int = 0,
               crack_test: str | None = None) -> dict[str, object]:
        """One look: the state, the opening to send (``command``), HAC1's setpoint (``shadow``), the status.
        ``crack_test``: the owner asked to "start" or "stop" the valve's opening-point measurement."""
        clock = inp.now if clock is None else clock
        wall = inp.now
        link = dict(link or {})
        s = self.settings = ValveSettings.from_config(cfg)
        if self.pulse_key is not None and s.pulse_key != self.pulse_key:
            self.law.forget_pulse_low()  # new pulse settings: start again from the owner's `low`
        self.pulse_key = s.pulse_key
        tolerance = tolerance or {}
        self._note_hac1(inp, link, clock)  # who drove since the last look (before any change of state)
        if self.saves_seen is None:
            self.saves_seen = saves
        elif saves != self.saves_seen:
            self.saves_seen = saves
            self.faults.clear()
            if self.state == STATE_LATCHED:
                self._set_state(STATE_HAC1, "Indstillingerne er gemt igen", wall)
        fresh_air = AfterheatPilot._fresh(inp.t2ah, inp.t2ah_age)
        raw = AfterheatPilot._raw(inp) if fresh_air else None
        frost = num(inp.frost_sensor)
        coil_warm = AfterheatPilot.coil_warm(inp)
        hac1_alive = self._hac1_alive(inp)
        heating_confirmed = self._shelly_heating_confirmed(inp, s, raw, clock)
        # Rows 6 and 8 hold HAC1 for a while after their condition (refreshed while it lasts).
        # Only hand back to HAC1 when HAC1 is alive, and do not drop Shelly when it is already
        # wide open and confirmed heating (handing back would switch relays without gaining capacity).
        if hac1_alive and frost is not None and frost <= s.coil_c and not heating_confirmed:
            self.frost_hold_until = clock + FROST_HOLD_S
        # The colder of the after-coil readings (the own 1-Wire sensor may steer): frost is never hidden.
        cold_air = _air_low(raw, num(inp.air_low)) if raw is not None else None
        if (hac1_alive and not inp.fans_stopped and inp.frost_lock and not coil_warm
                and cold_air is not None and cold_air < float(inp.frost_floor) - COLD_AIR_BELOW_FLOOR_K):
            if self.cold_air_since is None or clock < self.cold_air_since:
                self.cold_air_since = clock
            elif clock - self.cold_air_since >= COLD_HOLD_DEBOUNCE_S:
                self.cold_hold_until = clock + FROST_HOLD_S
        else:
            self.cold_air_since = None
        block = self._blocker(inp, s, frost, clock)
        if self.driving:
            fault = self._fault(link, s, clock, wall)
            if fault is not None:
                self._handback(fault, clock, wall, fault=True, fast_retry=bool(inp.frost_lock and not hac1_alive))
            elif block is not None:
                self._handback(block, clock, wall, fault=False)
            elif s.host != self.host:
                self._handback("Shellyens adresse er ændret", clock, wall, fault=False)
        if self.state == STATE_COOLDOWN and self.retry_at is not None and clock >= self.retry_at:
            self.retry_at = None
            self._set_state(STATE_HAC1, "Pausen er forbi", wall)
        if self.state == STATE_LATCHED:
            if inp.frost_lock and block is None:
                if self.retry_at is None:
                    last_fault = self.faults[-1] if self.faults else None
                    if last_fault is None or clock < last_fault or clock - last_fault >= FROST_LATCH_RETRY_S:
                        self.retry_at = clock
                    else:
                        self.retry_at = last_fault + FROST_LATCH_RETRY_S
                if clock >= self.retry_at:
                    self.retry_at = None
                    self._set_state(STATE_HAC1, "Frostsikring: prøver Shelly igen efter fejl", wall)
            elif not inp.frost_lock:
                self.retry_at = None
        waiting = None
        if self.state == STATE_HAC1 and block is None:
            waiting = self._not_ready(link, s)
            if waiting is None:
                self._start(inp, s, clock, wall)
        self._check_hold(inp, s, block, coil_warm, wall)
        # The Shelly's own timer: shorter under the frost lock, renewed well inside it.
        self.watchdog_s = min(s.watchdog_s, FROST_WATCHDOG_MAX_S) if inp.frost_lock else s.watchdog_s
        self.renew_s = max(1, min(s.renew_s, self.watchdog_s // 3))
        self._crack_request(crack_test, inp, s, raw, frost, clock, wall, model)
        if self.crack_test.running:
            stop = self._crack_stop_reason(inp, s, raw, frost, clock)
            if stop is not None:
                self._crack_end(stop, wall)
        self.crack_blocked = None if self.crack_test.running else self._crack_refusal(inp, s, raw, frost)
        result = None
        self.model_average = None
        self.model_lag = 0.0
        if self.driving:
            try:
                if self.crack_test.running:
                    result = self._drive_crack_test(inp, s, raw, clock, wall)
                else:
                    result = self._drive(inp, s, raw, coil_warm, frost, model, tolerance, output_step(link), clock)
                    self._save(wall)
                    self.model_average = self.law.averaged_percent(float(clock))
                    self.model_lag = self.law.averaged_lag() if self.model_average is not None else 0.0
            except Exception as error:  # noqa: BLE001 - a fault in the law hands back, never leaves the valve unsteered
                LOG.exception("Afterheat valve law failed: %s", error)
                self._handback("Fejl i ventilstyringen", clock, wall, fault=True)
                result = None
        if self.driving and result is not None:
            self.command = float(result["output_percent"])
            min_level = AfterheatPilot.frost_min_level(inp)
            level = int(inp.level) if AfterheatPilot._fresh(inp.level, inp.level_age) else None
            # HAC1 is kept next to the equivalent opening, not the pulses.
            opening = self.equivalent_percent() if self.law.pulsing else None
            self.shadow = shadow_setpoint(level, self.command if opening is None else opening, raw,
                                          float(inp.target), inp.frost_lock,
                                          float(inp.frost_floor), min_level, self.shadow)
            self.reason = str(result.get("why") or "Pi'en styrer ventilen")
        else:
            self.command, self.shadow = None, None
            self.reason = self._idle_reason(block, waiting, clock)
        self.last_result = result or {}
        frost_floor_up = ((inp.frost_lock and not coil_warm)
                          or (frost is not None and frost <= s.coil_c + FROST_GUARD_K))
        self.frost_floor_up = frost_floor_up
        self._check_seat(inp, s, clock, result, frost_floor_up)
        self.status = self._status(link, inp, clock)
        return self.status

    def _check_seat(self, inp: PilotInputs, s: ValveSettings, clock: float, result: dict | None,
                    frost_floor_up: bool = False) -> None:
        """The seat-leak note: see SEAT_LEAK_AFTER_S. Judged only while the law drives (not the measurement),
        and only at the real closed position: the pulses' `low`, else at least 1 % under the opening point.
        Not while frost holds the valve open on purpose (the frost raise, a cold coil, the frost guard)."""
        closed = None
        if (self.driving and result is not None and not frost_floor_up
                and result.get("override") not in ("crack_test", "frost", "pump")):
            low = num(result.get("pulse_low_percent"))
            if low is None:
                crack = s.crack_percent if s.crack_percent > CRACK_AUTO else s.pulse_low + CRACK_ABOVE_LOW
                low = max(OUTPUT_MIN_PERCENT, crack - CRACK_ABOVE_LOW)
            command = num(result.get("output_percent"))
            closed = low is not None and command is not None and command <= low + 0.05
        if not closed:
            self.closed_since = None
            self.seat_leak, self.seat_leak_text = False, None
            return
        if self.closed_since is None or clock < self.closed_since:
            self.closed_since = clock
        ret, before, supply = num(inp.water_return), num(inp.before_heater), num(inp.water_flow)
        if ret is None or before is None or supply is None or supply - before < SEAT_LEAK_SUPPLY_K:
            return  # cannot tell now: the note stays as it is
        over = ret - before
        if not self.seat_leak and clock - self.closed_since >= SEAT_LEAK_AFTER_S and over >= SEAT_LEAK_K:
            self.seat_leak = True
            LOG.warning("Afterheat valve: the return water is %.1f K over the air before the coil after %.0f min "
                        "closed; the valve seems not to close fully", over, (clock - self.closed_since) / 60)
        elif self.seat_leak and over < SEAT_LEAK_CLEAR_K:
            self.seat_leak = False
        if self.seat_leak:
            minutes = max(1, int((clock - self.closed_since) // 60))
            self.seat_leak_text = (f"Ventilen lukker ikke helt: returvandet er {danish(ret)} °C, "
                                   f"{danish(over)} grader over luften før fladen, efter {minutes} min lukket")
        else:
            self.seat_leak_text = None

    def _drive(self, inp: PilotInputs, s: ValveSettings, raw: float | None, coil_warm: bool, frost: float | None,
               model: CoilModel, tolerance: dict, step: float = OUTPUT_STEP, clock: float | None = None) -> dict[str, object]:
        now = float(inp.now if clock is None else clock)
        if raw is None:
            if inp.frost_lock and not self._hac1_alive(inp):
                whole = float(step) >= WHOLE_STEP - 1e-9
                low_b, high_b = _grid_limits(s.min_percent, s.max_percent, whole)
                target_open = (high_b if (frost is not None and frost <= s.coil_c)
                               else max(FROST_GUARD_PERCENT, s.min_percent, float(self.command or 0.0)))
                emergency = _on_grid(clamp(target_open, low_b, high_b), whole)
                self.law.track_motor(now, emergency, s.motor_s_per_percent, position=self.command)
                return {
                    "output_percent": emergency,
                    "wanted_percent": emergency,
                    "override": "frost",
                    "why": f"Frostsikring: nødåbner til {_pct(emergency)} (ingen frisk luftmåling)",
                    "continuous_percent": round(emergency, 2),
                    "limits": (round(low_b, 1), round(high_b, 1)),
                }
            raise ValueError("ingen frisk lufttemperatur")
        rest = self._pump_rest(inp, s, raw, frost, now)
        if rest is not None:
            return rest
        water = num(inp.water_flow)
        if self.pump_supply_until is not None:
            if 0.0 < self.pump_supply_until - now <= PUMP_SUPPLY_HOLD_S and self.pump_supply is not None:
                water = self.pump_supply if water is None else max(water, self.pump_supply)
            else:
                self.pump_supply = self.pump_supply_until = None
        pump_back = not self.law.started and self.pump_supply_until is not None
        no_raise = self._no_raise(inp)
        starting = not self.law.started
        output = self.start_output if starting else self.law.b
        resume = self.resume_percent if starting else None
        if resume is not None:
            # After the opening-point measurement (or "Lær forfra") the valve stands where it was left (`low`,
            # a step of the measurement, or `high` mid-pulse): that is the opening in force, so the summer lock and the
            # air ceiling in the law's start never let it open further. The law's own opening from
            # before is taken up again only when nothing says the air must not get warmer.
            if self.command is not None:
                output = self.command
            if (no_raise or _air_high(raw, inp.air_high) >= AIR_STEER_DOWN_C
                    or raw > float(inp.target) + HOT_K):
                resume = min(resume, float(s.pulse_low), output if output is not None else resume)
            if output is None:
                output = resume
        self.resume_percent = None
        result = self.law.update(
            now=now, air=raw, output=output, target=float(inp.target), fan=inp.fan_supply,
            water=water, air_in=num(inp.before_heater), frost_lock=inp.frost_lock,
            frost_floor=float(inp.frost_floor), gain=float(inp.gain), integral_minutes=float(inp.integral_minutes),
            warm_bias_k=float(tolerance.get("warm_bias_k", WARM_BIAS_K)),
            soft_floor_k=float(tolerance.get("soft_floor_k", SOFT_FLOOR_DEFAULT_K)),
            hard_floor_k=float(tolerance.get("hard_floor_k", HARD_FLOOR_DEFAULT_K)),
            min_percent=s.min_percent, max_percent=s.max_percent, coil_warm=coil_warm,
            frost_guard=frost is not None and frost <= s.coil_c + FROST_GUARD_K, no_raise=no_raise, model=model,
            hac1_mean=self.start_mean if starting else None, step=step, pulse=s.pulse, pulse_low=s.pulse_low,
            pulse_high=s.pulse_high, pulse_period_s=s.pulse_period_s,
            air_high=num(inp.air_high), air_low=num(inp.air_low),
            motor_s_per_percent=s.motor_s_per_percent, crack_percent=s.crack_percent, resume=resume,
            air_source=inp.air_source, water_source=inp.water_source, pulse_auto=s.pulse_auto)
        output = num(result.get("output_percent"))
        if output is None or not OUTPUT_MIN_PERCENT <= output <= 100.0:
            raise ValueError(f"ugyldig åbning {result.get('output_percent')!r}")
        if starting:
            LOG.warning("Afterheat valve: starts at %.1f %% (%s)", output, self.law.start_source)
            if pump_back:
                self.law.expect_heat(now, num(inp.before_heater), inp.fan_supply, water, model)
        return result

    def _pump_rest(self, inp: PilotInputs, s: ValveSettings, raw: float, frost: float | None,
                   now: float) -> dict[str, object] | None:
        """The valve's rest while the heating pump stands still, or None: the law steers.

        Never at frost risk: then the valve must stand open for the moment the water comes. A reading that
        says "stopped" while the air stays warm is wrong and is ignored until it says "runs" again."""
        if not inp.pump_stopped:
            if inp.pump_running is True:
                self.pump_doubt = False
            if inp.pump_running and not self.pump_pause:
                self.pump_u = self.pump_since = None
        frost_risk = (inp.frost_lock or inp.unit_frost or (frost is not None and frost <= s.coil_c + FROST_GUARD_K)
                      or _air_low(raw, num(inp.air_low)) < PUMP_COLD_AIR_C)
        ceiling = _air_high(raw, inp.air_high) >= AIR_STEER_DOWN_C
        if not inp.pump_stopped or self.pump_doubt or frost_risk or ceiling:
            if self.pump_pause:
                self._pump_end(now, water_back=not inp.pump_stopped)
            return None
        if not self.pump_pause:
            self.pump_pause, self.pump_hot_since = True, None
            if self.pump_since is None or now < self.pump_since:
                self.pump_u = self.law.u if self.law.started else self.resume_percent
                self.pump_since = now
            self.resume_percent = None
            self.pump_supply = self.law.w_ff if self.law.w_ff is not None else num(inp.water_flow)
            self.pump_supply_until = None
            self.law._pulse_stop()
            LOG.warning("Afterheat valve: the heating pump stands still, the valve rests")
        if raw <= float(inp.target) + HOT_K:
            self.pump_hot_since = None
        elif self.pump_hot_since is None or now < self.pump_hot_since:
            self.pump_hot_since = now
        elif now - self.pump_hot_since >= PUMP_DOUBT_S:
            LOG.warning("Afterheat valve: the air stays warm though the heating pump is said to stand still; "
                        "the pump reading is ignored until it runs again")
            self.pump_doubt = True
            self._pump_end(now, water_back=False)
            return None
        low = float(max(OUTPUT_MIN_PERCENT, s.pulse_low - self.law.pulse_low_drop))
        # At the seat (the pulses): closed. Above it: the opening in force stays.
        if self.pump_u is None or (s.pulse and self.pump_u < s.pulse_high):
            out = low if s.pulse else s.min_percent
        else:
            ref = float(self.pump_u) if self.command is None else min(float(self.command), float(self.pump_u))
            out = clamp(ref, s.min_percent, s.max_percent)
        self.pump_age = max(0.0, now - (self.pump_since if self.pump_since is not None else now))
        out = round(max(out, s.min_percent), 1)
        position = self.law.track_motor(now, out, s.motor_s_per_percent, position=self.command)
        return {"output_percent": out, "wanted_percent": None, "override": "pump",
                "why": f"Pumpen er stoppet: ventilen hviler på {_pct(out)}, til den starter igen",
                "continuous_percent": None, "limits": (round(s.min_percent, 1), round(s.max_percent, 1)),
                "pulse_active": False, "pulse_low_percent": low if s.pulse else None,
                "pulse_high_percent": float(s.pulse_high) if s.pulse else None,
                "motor_position_percent": None if position is None else round(position, 1)}

    def _pump_end(self, now: float, water_back: bool) -> None:
        """The rest is over. With the water back the law starts again from its opening before a short rest
        (after a long one from the model's), else it simply goes on."""
        self.pump_pause, self.pump_hot_since = False, None
        if not water_back:
            self.pump_supply = None
            return
        if (self.pump_u is not None and self.pump_since is not None
                and 0 <= now - self.pump_since <= PUMP_REST_MAX_RESUME_S):
            self.resume_percent = round(float(self.pump_u), 2)
        self.start_mean = None  # HAC1's opening before the takeover says nothing about now
        if self.command is not None:
            self.start_output = self.command
        self.law.reset(keep_motor=True)
        self.pump_supply_until = now + PUMP_SUPPLY_HOLD_S
        LOG.warning("Afterheat valve: the heating pump runs again, the law goes on")

    def relearn(self) -> None:
        """The coil model starts again from the prior ("Lær forfra", afterheat_actuators.AlgorithmControl.relearn):
        forget the lowered `low` (learned from the air), and a law that drives starts again bumplessly from
        its own opening on the new model (its integral was in kelvin of the old model's lift)."""
        self.law.forget_pulse_low()
        if self.driving and self.law.started and not self.crack_test.running:
            self.resume_percent = (round(float(self.law.u), 2) if self.law.u is not None
                                   else self.command if self.command is not None else None)
            self.law.reset(keep_motor=True)

    @staticmethod
    def _no_raise(inp: PilotInputs) -> bool:
        """The summer lock: a warm day (outdoor or extract air) never lets the valve open further."""
        return not inp.frost_lock and (
            (num(inp.outdoor) is not None and float(inp.outdoor) >= SUMMER_OUTDOOR_C)
            or (num(inp.extract) is not None and float(inp.extract) >= SUMMER_EXTRACT_C))

    @staticmethod
    def _crack_limits(inp: PilotInputs, s: ValveSettings) -> str | None:
        """The law's opening limits the measurement must keep too (summer lock, highest and lowest opening)."""
        if inp.pump_stopped or inp.pump_settling:
            return "Pumpen er stoppet eller lige startet: der er ikke stabilt varmt vand"
        if ValveSupervisor._no_raise(inp):
            return "Sommerlås: ventilen må ikke åbne mere"
        if s.pulse_high > s.max_percent + 1e-9:
            return "Åben under varmestød er over den højeste tilladte åbning"
        if s.min_percent > s.pulse_low + 1e-9:
            return "Lukket under varmestød er under den laveste tilladte åbning"
        return None

    # ------------------------------------------- the opening-point measurement (1.14.0-beta.19)
    @staticmethod
    def _crack_key(s: ValveSettings) -> tuple:
        return s.actuator, s.host, s.pulse_low, s.pulse_high

    def _crack_frost(self, inp: PilotInputs, s: ValveSettings, raw: float | None, frost: float | None,
                     running: bool) -> str | None:
        """The frost rules for the opening-point measurement (1.14.0-beta.24): the frost lock (on all winter)
        allows it while the coil is warm on both sides and the frost sensor well above its limit; the
        measurement only opens the valve above `low`, so every frost minimum still holds. Never during the
        unit's own frost reduction: the reduced air would make the measurement wrong."""
        if self.frost_hold_until is not None or self.cold_hold_until is not None:
            return "Frostsikringen gik i gang" if running else "Ikke mens frostsikringen er i gang"
        if inp.unit_frost:
            return ("Anlæggets frostsikring skruer ned for tilluften: så passer målingen ikke" if running else
                    "Ikke mens anlæggets frostsikring skruer ned for tilluften: så passer målingen ikke")
        if inp.frost_lock and frost is None:
            return "Frostføleren svarer ikke"
        if frost is not None and frost <= s.coil_c + FROST_GUARD_K:
            return "Frostføleren blev kølig" if running else "Ikke mens frostføleren er kølig"
        if inp.frost_lock and not AfterheatPilot.coil_warm(inp):
            return ("Frostsikring: varmefladen blev for kold" if running else
                    "Ikke mens det fryser og varmefladen er kold")
        if inp.frost_lock and raw is not None:
            cold_air = _air_low(raw, num(inp.air_low))
            if cold_air < CRACK_AIR_MIN_C:
                return ("Frostsikring: luften efter fladen blev for kold" if running else
                        "Ikke mens luften efter fladen er for kold")
        return None

    def _crack_refusal(self, inp: PilotInputs, s: ValveSettings, raw: float | None, frost: float | None) -> str | None:
        """Why the opening-point measurement may not start now, or None."""
        if s.actuator != "shelly" or inp.mode != "pi":
            return "Kun når Pi'en styrer ventilen via Shellyen"
        if self.state != STATE_SHELLY:
            return "Shellyen styrer ikke ventilen lige nu"
        if inp.air_source != "onewire":
            return "Kræver at egen føler efter fladen er i brug og i orden"
        frost_rule = self._crack_frost(inp, s, raw, frost, running=False)
        if frost_rule is not None:
            return frost_rule
        if inp.fans_stopped or (num(inp.fan_supply) is not None and float(inp.fan_supply) <= 0):
            return "Anlægget kører ikke"
        if raw is None or inp.target is None:
            return "Ingen frisk måling af luften"
        if raw > float(inp.target) + START_OVER_TARGET_K or _air_high(raw, inp.air_high) >= AIR_STEER_DOWN_C:
            return "Luften er for varm lige nu: prøv igen, når den er tæt på målet"
        return self._crack_limits(inp, s)

    def _crack_stop_reason(self, inp: PilotInputs, s: ValveSettings, raw: float | None, frost: float | None,
                           clock: float) -> str | None:
        """Why a running measurement must stop now (the safety rules always win), or None."""
        if not self.driving:
            return self.handback_reason or self.reason or "Pi'en styrer ikke længere ventilen"
        if self._crack_key(s) != self.crack_test.key or inp.mode != "pi":
            return "Indstillingerne blev ændret"
        frost_rule = self._crack_frost(inp, s, raw, frost, running=True)
        if frost_rule is not None:
            return frost_rule
        if inp.fans_stopped or (num(inp.fan_supply) is not None and float(inp.fan_supply) <= 0):
            return "Anlægget stoppede"
        fan, fan0 = num(inp.fan_supply), self.crack_test.fan
        if fan is not None and fan0 is not None and abs(float(fan) - float(fan0)) > FAN_CHANGE_PERCENT:
            return "Ventilatoren skiftede hastighed"
        if raw is None or inp.target is None:
            return "Ingen frisk måling af luften"
        if raw > float(inp.target) + ABORT_OVER_TARGET_K or _air_high(raw, inp.air_high) >= AIR_STEER_DOWN_C:
            return "Luften blev for varm"
        limits = self._crack_limits(inp, s)
        if limits is not None:
            return limits
        return self.crack_test.check(clock, inp.air_source == "onewire")

    def _crack_request(self, action: str | None, inp: PilotInputs, s: ValveSettings, raw: float | None,
                       frost: float | None, clock: float, wall: float, model: CoilModel | None = None) -> None:
        if action == "stop" and self.crack_test.running:
            self._crack_end("Stoppet", wall)
        elif action == "start" and not self.crack_test.running:
            refusal = self._crack_refusal(inp, s, raw, frost)
            if refusal is not None:
                self.crack_test.refuse(refusal, wall)
                LOG.warning("Afterheat valve: opening-point measurement not started (%s)", refusal)
                return
            # The law stands aside: it goes on from its own opening afterwards (bumpless, ValveLaw.reset).
            self.resume_percent = (round(float(self.law.u), 2) if self.law.u is not None
                                   else self.command if self.command is not None else None)
            self.law.reset(keep_motor=True)
            self.crack_test.start(clock, wall, s.pulse_low, s.pulse_high, key=self._crack_key(s),
                                  dead_s=getattr(model, "dead", None), tau_s=getattr(model, "tau_up", None),
                                  fan=num(inp.fan_supply))
            LOG.warning("Afterheat valve: opening-point measurement started (%d %% / %d %%)", s.pulse_low, s.pulse_high)

    def _crack_end(self, reason: str, wall: float) -> None:
        if reason == "Luften blev for varm" and self.crack_test.end_hot(reason, wall):
            LOG.warning("Afterheat valve: opening-point measurement finished early (air too warm after the "
                        "opening point was found)")
        else:
            self.crack_test.abort(reason, wall)
            LOG.warning("Afterheat valve: opening-point measurement stopped (%s)", reason)
        # The law starts afresh at its next update (from resume_percent while the Pi still drives).
        if self.driving:
            self.law.reset(keep_motor=True)
        else:
            self.law.reset()
            self.resume_percent = None

    def _drive_crack_test(self, inp: PilotInputs, s: ValveSettings, raw: float | None, clock: float,
                          wall: float) -> dict[str, object]:
        air = raw if inp.air_source == "onewire" else None
        out = float(self.crack_test.step(clock, wall, air, num(inp.target), air_in=num(inp.before_heater),
                                         water_return=num(inp.water_return)))
        position = self.law.track_motor(clock, out, s.motor_s_per_percent, position=self.command)
        if not self.crack_test.running:
            LOG.warning("Afterheat valve: opening-point measurement %s", self.crack_test.status)
            self.law.reset(keep_motor=True)
        view = self.crack_test.view()
        why = (f"Finder ventilens åbningspunkt · {view['step']}" if self.crack_test.running
               else "Målingen af ventilens åbningspunkt er færdig")
        if self.crack_test.running and view.get("fan_hold_text"):
            why = f"{why} · {view['fan_hold_text']}"
        return {"output_percent": out, "wanted_percent": None, "override": "crack_test", "why": why,
                "continuous_percent": None, "limits": (float(s.pulse_low), float(s.pulse_high)),
                "motor_position_percent": None if position is None else round(position, 1)}

    def _idle_reason(self, block: str | None, waiting: str | None, clock: float) -> str:
        if self.state == STATE_LATCHED:
            if self.retry_at is not None:
                left = max(1, math.ceil((self.retry_at - clock) / 60))
                return f"Frostsikring: prøver Shelly igen om {left} min ({self.handback_reason or 'fejl'})"
            return f"Slået fra til næste gem: {self.handback_reason or 'for mange fejl'}"
        if block is not None:
            return block
        if self.state == STATE_COOLDOWN and self.retry_at is not None:
            left = max(1, math.ceil((self.retry_at - clock) / 60))
            return f"{self.handback_reason} · HAC1 styrer {left} min endnu"
        return waiting or "HAC1 styrer ventilen"

    def retry_seconds(self, clock: float) -> int | None:
        """Seconds until the Shelly may take over again (cooldown or a frost hold), None when not waiting."""
        until = [t for t in (self.retry_at if self.state in (STATE_COOLDOWN, STATE_LATCHED) else None,
                             self.frost_hold_until, self.cold_hold_until) if t is not None and t > clock]
        if not until:
            return None
        return max(0, int(math.ceil(max(until) - clock)))

    def equivalent_percent(self) -> float | None:
        """The law's continuous opening u (%), one decimal, while the Shelly drives."""
        return round(float(self.law.u), 1) if self.driving and self.law.u is not None else None

    def model_seat(self) -> tuple[float, float] | None:
        """The pulse band (`low`, `high` %) while the Shelly pulses: between them the opening the model learns
        gives heat in proportion (see model_percent), the model's seat (afterheat_control.SEAT). Else None."""
        law = self.law
        if self.driving and law.pulsing and law.pulse_low_eff is not None and law.pulse_high is not None:
            return (float(law.pulse_low_eff), float(law.pulse_high))
        return None

    def model_supply(self) -> float | None:
        """The supply (°C) the coil model learns with while the law drives: from flowing water, as the law's
        own. The raw reading of a pipe that stood still for hours would make a little warmth look like much lift."""
        return self.law.w_ff if self.driving and self.law.started else None

    def model_lag_s(self) -> float:
        """How long before this look the middle of ``model_percent`` lies (s): half the averaging window
        while the mean is taught, else 0 (see ValveLaw.averaged_lag)."""
        return round(float(self.model_lag), 2) if self.driving and self.model_average is not None else 0.0

    def model_percent(self, link: dict | None) -> float | None:
        """The opening to teach the coil model while the Shelly drives it (None: HAC1's level). While
        short pulses run (and a little after) the opening the valve gave, averaged over the last period
        (1.14.0-beta.21, see PULSE_AVG_LAG_SHARE); with longer pulses the equivalent opening u, as the law's
        predictor sees it (at both ends u is the real opening: `low` closed, `high` all the time)."""
        if self.driving and self.model_average is not None:
            return round(float(self.model_average), 2)
        if self.driving and self.law.pulsing and self.law.u is not None:
            return self.equivalent_percent()
        return shelly_percent(dict(link or {}), self.driving, self.command)

    def _status(self, link: dict, inp: PilotInputs | None, clock: float | None) -> dict[str, object]:
        s = self.settings
        hac1 = hac1_percent(inp.level, inp.level_age) if inp is not None else None
        shelly = shelly_percent(link, self.driving, self.command)
        result = self.last_result if self.driving else {}
        limits = result.get("limits") if isinstance(result.get("limits"), tuple) else (None, None)
        has_host = bool(link.get("host"))
        last_ok = num(link.get("last_ok_age"))
        pulse = self.driving and s.pulse
        duty = num(result.get("pulse_duty")) if pulse else None
        return {
            "afterheat_actuator": s.actuator,
            "afterheat_valve_state": self.state,
            "afterheat_valve_active": self.driving,
            # The valve's real opening: the Shelly's while it drives (0.1 % or 1 %), else HAC1's level x 10.
            "afterheat_valve_percent": shelly if shelly is not None else hac1,
            "afterheat_valve_wanted": result.get("wanted_percent"),
            "afterheat_valve_command": self.command if self.driving else None,
            "afterheat_valve_low_percent": limits[0],
            "afterheat_valve_high_percent": limits[1],
            "afterheat_valve_reason": self.reason,
            # The valve rests: the heating pump stands still (1.14.0-beta.54).
            "afterheat_valve_pump_pause": self.pump_pause if self.driving else None,
            "afterheat_valve_handback_reason": self.handback_reason,
            "afterheat_valve_handback_at": self.handback_at,
            "afterheat_valve_retry_seconds": self.retry_seconds(clock) if clock is not None else None,
            "afterheat_valve_shadow_setpoint": self.shadow if self.driving else None,
            # Where this takeover started: "model", "hac1_avg" or "hac1_level" (START_SOURCES).
            "afterheat_valve_start_source": self.law.start_source if self.driving else None,
            # Pulses at the seat (1.14.0-beta.11): on/off, the duty (%) of this period, the levels in
            # force (`low` after any lowering), how often `low` was lowered, the equivalent opening u.
            "afterheat_valve_pulse_active": (result.get("pulse_active") is True) if self.driving else None,
            "afterheat_valve_pulse_duty": duty if pulse and result.get("pulse_active") is True else None,
            "afterheat_valve_pulse_low_percent": (num(result.get("pulse_low_percent")) if pulse else None),
            "afterheat_valve_pulse_high_percent": (num(result.get("pulse_high_percent")) if pulse else None),
            "afterheat_valve_pulse_low_lowered": self.law.pulse_low_drop if pulse else None,
            "afterheat_valve_equivalent_percent": self.equivalent_percent(),
            "afterheat_valve_air_glitches": self.law.glitches if pulse else None,
            # The motor (1.14.0-beta.19): its estimated position, this period's on-time (s) and the
            # opening point the pulses are sized to; the opening-point measurement (always, its last result kept).
            "afterheat_valve_motor_position_percent": (num(result.get("motor_position_percent"))
                                                       if self.driving else None),
            "afterheat_valve_pulse_on_s": (num(result.get("pulse_on_s"))
                                           if pulse and result.get("pulse_active") is True else None),
            # The period in force (s): the owner's, or the one the Pi chose itself (1.14.0-beta.53).
            "afterheat_valve_pulse_period_now_s": (num(result.get("pulse_period_s"))
                                                   if pulse and result.get("pulse_active") is True else None),
            "afterheat_valve_pulse_crack_percent": (num(result.get("pulse_crack_percent"))
                                                    if pulse and result.get("pulse_active") is True else None),
            "afterheat_valve_crack_test": {**self.crack_test.view(), "blocked_reason": self.crack_blocked},
            # Water passing the closed seat (1.14.0-beta.20): a note only (None while the Pi does not drive).
            "afterheat_valve_seat_leak": self.seat_leak if self.driving else None,
            "afterheat_valve_seat_leak_text": self.seat_leak_text if self.driving else None,
            "afterheat_valve_relay_ok": link.get("relay_ok") if has_host else None,
            "afterheat_shelly_online": link.get("online") if has_host else None,
            "afterheat_shelly_output": link.get("output") if has_host else None,
            "afterheat_shelly_brightness": (round(num(link.get("brightness")), 1)
                                            if has_host and num(link.get("brightness")) is not None else None),
            "afterheat_shelly_temperature": num(link.get("temperature")) if has_host else None,
            "afterheat_shelly_power_w": num(link.get("apower")) if has_host else None,
            "afterheat_shelly_error": (link.get("error") or error_text(link.get("errors")) or None) if has_host else None,
            "afterheat_shelly_last_ok_seconds": int(round(last_ok)) if has_host and last_ok is not None else None,
            "afterheat_shelly_channel": link.get("channel") if has_host else None,
            # 0.1 (firmware 1.x) or 1 (a firmware that takes whole percent only), learnt by the driver.
            "afterheat_shelly_resolution": (None if not has_host or num(link.get("resolution")) is None
                                            else 1 if output_step(link) == WHOLE_STEP else 0.1),
            # The Shelly's firmware version (Shelly.GetDeviceInfo, re-read hourly and after a reboot); None = unknown.
            "afterheat_shelly_firmware": ((link.get("firmware") or None) if has_host else None),
            "afterheat_shelly_ble_state": (link.get("ble_state") if s.ble
                                           else "Ikke slået til" if has_host else None),
        }

    def drain_events(self) -> list[tuple[float, str, str, str]]:
        events, self.events = self.events, []
        return events


__all__ = ["ACTUATORS", "ACTUATOR_DEFAULT", "MOTOR_KEYS", "PULSE_KEYS", "SETTING_DEFAULTS", "CRACK_TEST_ACTIONS",
           "CRACK_TEST_KEY", "SETTING_KEYS", "ValveLaw",
           "ValveSettings",
           "ValveSupervisor", "error_text", "hac1_percent", "next_output", "output_step", "shadow_setpoint",
           "shelly_percent"]
