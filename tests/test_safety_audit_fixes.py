"""Regression tests for frost protection, failsafe and core priority audit fixes."""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

from afterheat_control import CoilModel  # noqa: E402
from afterheat_data import MpcWatch, Telemetry  # noqa: E402
from afterheat_valve import STATE_SHELLY, ValveSupervisor  # noqa: E402
from afterheat_water import WaterSide  # noqa: E402
from controller_core import (  # noqa: E402
    COOL_BOOST_AFTERHEAT_SETPOINT,
    ControllerEngine,
    ControllerError,
    ControllerState,
)
from dantherm_gateway import Gateway  # noqa: E402
from overpressure import OverpressureControl, OverpressureInputs  # noqa: E402
from test_afterheat_valve import CFG, inputs, online  # noqa: E402


class SafetyAuditFixesTests(unittest.TestCase):
    def test_shelly_without_hac1_stays_active_under_frost_and_cold_air(self):
        sup = ValveSupervisor()
        model = CoilModel()
        cfg = {**CFG, "afterheat_shelly_relay_min_w": 0.0}
        inp_normal = inputs(now=100.0, hac1_present=False, level=None, level_age=None, t2ah=20.0, frost_sensor=12.0)
        sup.update(inp_normal, cfg, online(session=1, ok_readbacks=1), model, clock=100.0)
        sup.update(inputs(now=104.0, hac1_present=False, level=None, level_age=None, t2ah=20.0, frost_sensor=12.0),
                   cfg, online(session=sup.session, ok_readbacks=2), model, clock=104.0)
        self.assertEqual(sup.state, STATE_SHELLY)

        # Cold frost sensor and cold air below frost_floor - 0.5 while hac1_present=False:
        # Shelly is the only actuator and must NOT be handed back/turned off for 30 min.
        inp_cold = inputs(
            now=110.0,
            hac1_present=False,
            level=None,
            level_age=None,
            t2ah=14.0,
            frost_sensor=4.0,
            frost_lock=True,
            frost_floor=16.0,
        )
        sup.update(inp_cold, cfg, online(session=sup.session, ok_readbacks=3), model, clock=110.0)
        self.assertIsNone(sup.frost_hold_until)
        self.assertIsNone(sup.cold_hold_until)
        self.assertTrue(sup.driving)

    def test_water_side_keeps_cold_water_below_5c_visible(self):
        w = WaterSide()
        w.update(0.0, 45.0)
        val, src = w.update(10.0, 2.5, 1.8)
        self.assertEqual((val, src), (2.5, "coil"))
        self.assertEqual(w.status["afterheat_water_flow_c"], 2.5)
        self.assertEqual(w.status["afterheat_water_return_c"], 1.8)

    def test_free_cooling_blocked_by_frost_lock_and_fireplace(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = ControllerState(Path(tmp) / "state.json")
            state.data.update(
                mode="local_auto",
                cooling_enabled=True,
                cooling_room_setpoint=22.0,
                cooling_hysteresis=0.5,
                cooling_outdoor_min=-5.0,
                cooling_min_delta=2.0,
                cooling_start_delay_seconds=0,
                cooling_level=4,
                afterheat_coil="water",
                afterheat_coil_choice="water",
                frost_lock_enabled=True,
                frost_lock_latched=True,
            )
            engine = ControllerEngine(state)
            engine.afterheat_hardware = True
            engine.update_measurements(room=24.0, outdoor=10.0)
            now = datetime(2026, 12, 25, 14, 0, 0).timestamp()

            res = engine.resolve(now)
            self.assertFalse(res["cooling_active"])
            self.assertEqual(res["bypass"], "off")

            # Lift frost lock, enable fireplace: free cooling must still stay off.
            state.data["frost_lock_latched"] = False
            state.data["fireplace"] = True
            state.data["fireplace_until"] = now + 600
            res2 = engine.resolve(now)
            self.assertFalse(res2["cooling_active"])

    def test_frost_lock_blocks_disabling_lock_or_switching_coil(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = ControllerState(Path(tmp) / "state.json")
            state.data.update(
                afterheat_enabled=True,
                afterheat_coil="water",
                afterheat_coil_choice="water",
                frost_lock_enabled=True,
                frost_lock_latched=True,
            )
            for bad_patch in (
                {"afterheat_coil": "electric"},
                {"afterheat_coil_choice": "electric"},
                {"afterheat_installed": "no"},
            ):
                with self.subTest(patch=bad_patch):
                    with self.assertRaises(ControllerError):
                        state.configure(bad_patch)

    def test_afterheat_target_reflects_cooling_down_and_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = ControllerState(Path(tmp) / "state.json")
            state.data.update(
                mode="local_auto",
                afterheat_enabled=True,
                afterheat_setpoint=21,
                afterheat_coil="water",
                afterheat_coil_choice="water",
                frost_lock_enabled=False,
            )
            state.configure({"cool_boost_minutes": 60})
            engine = ControllerEngine(state)
            engine.afterheat_hardware = True
            engine.update_measurements(room=25.0, outdoor=18.0)
            now = time.time()
            res = engine.resolve(now)
            self.assertEqual(res["afterheat_effective_setpoint"], COOL_BOOST_AFTERHEAT_SETPOINT)
            self.assertEqual(res["afterheat_target"], float(COOL_BOOST_AFTERHEAT_SETPOINT))

    def test_overpressure_hard_max_never_raises_supply_from_step1(self):
        ctrl = OverpressureControl()
        ctrl.supply = 14
        ctrl.last_change_at = 0.0
        out = ctrl.update(
            100.0,
            OverpressureInputs(
                enabled=True,
                target_pa=2.0,
                max_minutes=30,
                fireplace=True,
                pressure_pa=6.0,
                base_supply=14,
                min_supply=14,
                max_supply=60,
                frost=False,
                cold_supply=False,
            ),
        )
        self.assertLessEqual(ctrl.supply, 14)

    def test_afterheat_data_recovers_from_backward_clock_step(self):
        tel = Telemetry()
        tel.sample(1000.0, 21.0, 21.0, 30.0, vent_step=36.0)
        # Clock jumps backwards (e.g. NTP sync after boot without RTC):
        tel.sample(500.0, 21.5, 21.0, 30.0, vent_step=36.0)
        self.assertEqual(len(tel.samples), 1)
        self.assertEqual(tel.samples[-1][0], 500.0)

        tel.add_power(1000.0, 1000.0)
        tel.add_power(500.0, 1000.0)
        tel.add_power(560.0, 1000.0)
        self.assertGreater(tel.energy_kwh, 0.0)

        watch = MpcWatch()
        watch.sample(1000.0, 21.0, 21.0)
        watch.sample(500.0, 21.0, 21.0)
        self.assertEqual(len(watch.samples), 1)
        self.assertEqual(watch.samples[-1][0], 500.0)

    def test_gateway_afterheat_words_reject_stale_temperatures(self):
        gw = Gateway.__new__(Gateway)
        now = time.monotonic()
        gw.state = {
            "sensor_freshness_tracking": True,
            "outdoor_temp": 18.0,
            "outdoor_temperature_sample_monotonic": now - 120.0,  # stale (> 45 s)
            "supply_temp": 20.0,
            "supply_temperature_sample_monotonic": now,
            "extract_temp": 21.0,
            "extract_temperature_sample_monotonic": now,
            "exhaust_temp": 10.0,
            "exhaust_temperature_sample_monotonic": now,
        }
        gw.last_t5_word = (2100, now)
        gw.read_register_block = lambda *args, **kwargs: [0, 0, 0, 0, 2100]
        gw.controller = None
        with self.assertRaises(RuntimeError):
            gw._afterheat_temperature_words(None)


if __name__ == "__main__":
    unittest.main()
