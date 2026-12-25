"""Regression tests for afterheat & frost protection safety round 2 (F1-F4)."""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

from afterheat_actuators import AlgorithmControl  # noqa: E402
from afterheat_control import CHECK_START_S, REID_EVERY_S, CoilModel, HAC1_SPEC  # noqa: E402
from afterheat_data import MpcWatch, SAMPLES_SAVE_MAX, Telemetry  # noqa: E402
from afterheat_pilot import (  # noqa: E402
    FALLBACK_S,
    PERSIST_COLD_S,
    WARM_ESCAPE_S,
    AfterheatPilot,
    PilotInputs,
)
from afterheat_valve import (  # noqa: E402
    COLD_HOLD_DEBOUNCE_S,
    FROST_GUARD_PERCENT,
    FROST_HEATING_CONFIRM_S,
    FROST_HOLD_S,
    FROST_LATCH_RETRY_S,
    HOT_HOLD_S,
    STATE_HAC1,
    STATE_LATCHED,
    STATE_SHELLY,
    STOP_HOLD_S,
    UPDATE_S,
    ValveLaw,
    ValveSupervisor,
)
from afterheat_water import WATER_RANGE_C, WaterSide  # noqa: E402
from test_afterheat_restart_hold import LIVE, PULSE, WARM  # noqa: E402
from test_afterheat_valve import CFG, HOST, inputs, online, trusted  # noqa: E402


class F1ShellyFrostProtectionTests(unittest.TestCase):
    def _start_shelly(self, sup: ValveSupervisor, model: CoilModel, t: float, *, cfg=None, **kw):
        cfg = cfg or {**CFG, "afterheat_shelly_relay_min_w": 0.0}
        sup.update(inputs(t, **kw), cfg, online(), model, clock=t)
        t += UPDATE_S
        status = sup.update(inputs(t, **kw), cfg, online(sup, ok_readbacks=1), model, clock=t)
        self.assertEqual(sup.state, STATE_SHELLY)
        return t, status

    def test_hac1_alive_requires_present_and_fresh_level(self):
        self.assertTrue(ValveSupervisor._hac1_alive(inputs(100.0, hac1_present=True, level=2, level_age=1.0)))
        self.assertFalse(ValveSupervisor._hac1_alive(inputs(100.0, hac1_present=False, level=2, level_age=1.0)))
        self.assertFalse(ValveSupervisor._hac1_alive(inputs(100.0, hac1_present=True, level=None, level_age=1.0)))
        self.assertFalse(ValveSupervisor._hac1_alive(inputs(100.0, hac1_present=True, level=2, level_age=35.0)))

    def test_dead_or_absent_hac1_keeps_shelly_driving_under_frost_lock(self):
        for case in (
            dict(hac1_present=False, level=None, level_age=None, fans_stopped=True, frost_sensor=None),
            dict(hac1_present=True, level=2, level_age=120.0, fans_stopped=True, frost_sensor=None),
            dict(hac1_present=True, level=2, level_age=120.0, air_source="onewire", t2ah=19.5, t2ah_age=1.0,
                 frost_sensor=None),
        ):
            with self.subTest(case=case):
                sup = ValveSupervisor()
                model = CoilModel()
                t = 10_000.0
                t, _ = self._start_shelly(sup, model, t, frost_lock=True, **case)
                t += UPDATE_S
                status = sup.update(inputs(t, frost_lock=True, **case), CFG, online(sup), model, clock=t)
                self.assertEqual(status["afterheat_valve_state"], STATE_SHELLY)
                self.assertTrue(status["afterheat_valve_active"])
                self.assertGreaterEqual(status["afterheat_valve_command"], 10.0)

    def test_dead_hac1_and_stale_air_emergency_opens_instead_of_handback(self):
        sup = ValveSupervisor()
        model = CoilModel()
        t = 10_000.0
        t, _ = self._start_shelly(sup, model, t, hac1_present=True, level=2, level_age=1.0)
        t += UPDATE_S
        status = sup.update(
            inputs(t, hac1_present=True, level=None, level_age=120.0, t2ah=None, t2ah_age=120.0,
                   frost_lock=True, frost_sensor=6.0),
            CFG,
            online(sup),
            model,
            clock=t,
        )
        self.assertEqual(status["afterheat_valve_state"], STATE_SHELLY)
        self.assertEqual(status["afterheat_valve_command"], 100.0)

        t += UPDATE_S
        status2 = sup.update(
            inputs(t, hac1_present=True, level=None, level_age=124.0, t2ah=None, t2ah_age=124.0,
                   frost_lock=True, frost_sensor=15.0),
            {**CFG, "afterheat_valve_max_percent": 60.0},
            online(sup),
            model,
            clock=t,
        )
        self.assertEqual(status2["afterheat_valve_state"], STATE_SHELLY)
        self.assertGreaterEqual(status2["afterheat_valve_command"], FROST_GUARD_PERCENT)

    def test_state_latched_retries_periodically_under_frost_lock(self):
        sup = ValveSupervisor()
        model = CoilModel()
        t = 10_000.0
        broken = {"host": HOST, "online": False, "failures": 3}
        for _ in range(3):
            t, _ = self._start_shelly(sup, model, t, hac1_present=False, level=None, level_age=None)
            t += UPDATE_S
            sup.update(inputs(t, hac1_present=False, level=None, level_age=None, frost_lock=True),
                       CFG, broken, model, clock=t)
            if sup.state != STATE_LATCHED:
                t += 610.0
                sup.update(inputs(t, hac1_present=False, level=None, level_age=None, frost_lock=True),
                           CFG, online(), model, clock=t)
        self.assertEqual(sup.state, STATE_LATCHED)

        # Immediately after latch: rate-limited (does not spin on the same second).
        t += 10.0
        s1 = sup.update(inputs(t, hac1_present=False, level=None, level_age=None, frost_lock=True),
                        CFG, online(), model, clock=t)
        self.assertEqual(s1["afterheat_valve_state"], STATE_LATCHED)
        self.assertIsNotNone(s1["afterheat_valve_retry_seconds"])

        # After FROST_LATCH_RETRY_S: retries and takes over again.
        t += FROST_LATCH_RETRY_S
        sup.update(inputs(t, hac1_present=False, level=None, level_age=None, frost_lock=True),
                   CFG, online(), model, clock=t)
        self.assertEqual(sup.state, "starting")

        # Without frost_lock, STATE_LATCHED remains permanently latched until save.
        sup2 = ValveSupervisor()
        t2 = 10_000.0
        for _ in range(3):
            t2, _ = self._start_shelly(sup2, model, t2)
            t2 += UPDATE_S
            sup2.update(inputs(t2), CFG, broken, model, clock=t2)
            if sup2.state != STATE_LATCHED:
                t2 += 610.0
                sup2.update(inputs(t2), CFG, online(), model, clock=t2)
        self.assertEqual(sup2.state, STATE_LATCHED)
        t2 += 7200.0
        self.assertEqual(sup2.update(inputs(t2), CFG, online(), model, clock=t2)["afterheat_valve_state"], STATE_LATCHED)
        # Two hours later frost_lock engages: retries immediately instead of leaving coil frozen.
        t2 += UPDATE_S
        sup2.update(inputs(t2, frost_lock=True, hac1_present=False, level=None, level_age=None),
                    CFG, online(), model, clock=t2)
        self.assertEqual(sup2.state, "starting")

    def test_check_hold_keeps_restart_hold_without_alive_hac1_under_frost(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "valve.json"
            t = 100_000.0
            first = ValveSupervisor(path)
            for _ in range(150):
                t += UPDATE_S
                first.update(inputs(t, **{**LIVE, **WARM}), PULSE, online(first), trusted())
            self.assertEqual(first.state, STATE_SHELLY)
            self.assertIsNotNone(first.stop_hold(t))

            # Restart with hac1_present=False under frost_lock and cold coil while waiting for Shelly online.
            second = ValveSupervisor(path)
            t += 20.0
            second.update(
                inputs(t, **{**LIVE, **WARM, "hac1_present": False, "level": None, "level_age": None,
                             "frost_lock": True, "before_heater": -5.0}),
                PULSE,
                {"host": HOST, "online": False},
                CoilModel(),
                clock=t,
            )
            self.assertGreater(second.hold_remaining(t), 0.0)
            self.assertLessEqual(second.hold_remaining(t), STOP_HOLD_S)

    def test_cold_hold_requires_alive_hac1_fans_running_and_debounce(self):
        sup = ValveSupervisor()
        model = CoilModel()
        t = 10_000.0
        t, _ = self._start_shelly(sup, model, t, frost_lock=True, frost_floor=18.0)

        # Fans stopped: never hands back to HAC1 for cold air.
        for _ in range(25):
            t += UPDATE_S
            # Only hac1_present=True + fans_stopped=True: would block on row 2 when frost_lock=True and alive,
            # so test cold_air_since directly via update when hac1_present=False + fans_stopped=False vs
            # hac1 alive + fans_stopped=True doesn't set cold_hold_until.
            sup.update(inputs(t, frost_lock=True, fans_stopped=True, t2ah=16.0, t2ah_raw=16.0, before_heater=5.0),
                       CFG, online(sup), model, clock=t)
        self.assertIsNone(sup.cold_hold_until)

        # Alive HAC1 and fans running: 1-tick dip does NOT trigger 30 min hold.
        sup = ValveSupervisor()
        t = 10_000.0
        t, _ = self._start_shelly(sup, model, t, frost_lock=True, frost_floor=18.0)
        t += UPDATE_S
        status = sup.update(inputs(t, frost_lock=True, t2ah=17.0, t2ah_raw=17.0, before_heater=5.0),
                            CFG, online(sup), model, clock=t)
        self.assertEqual(status["afterheat_valve_state"], STATE_SHELLY)
        self.assertIsNone(sup.cold_hold_until)

        # Recovery before debounce resets timer.
        t += UPDATE_S
        sup.update(inputs(t, frost_lock=True, t2ah=19.0, t2ah_raw=19.0, before_heater=5.0),
                   CFG, online(sup), model, clock=t)
        self.assertIsNone(sup.cold_air_since)

        # Sustained cold air >= COLD_HOLD_DEBOUNCE_S sets cold_hold_until.
        for _ in range(int(COLD_HOLD_DEBOUNCE_S // UPDATE_S) + 1):
            t += UPDATE_S
            status = sup.update(inputs(t, frost_lock=True, t2ah=17.0, t2ah_raw=17.0, before_heater=5.0),
                                CFG, online(sup), model, clock=t)
        self.assertEqual(status["afterheat_valve_state"], STATE_HAC1)
        self.assertIsNotNone(sup.cold_hold_until)

    def test_wide_open_heating_shelly_does_not_drop_to_hac1_on_cold_frost_sensor(self):
        sup = ValveSupervisor()
        model = CoilModel()
        cfg = {**CFG, "afterheat_valve_max_percent": 90.0}
        t = 10_000.0
        t, _ = self._start_shelly(sup, model, t, cfg=cfg, frost_lock=True, before_heater=0.0, t2ah=19.0, t2ah_raw=19.0)
        sup.command = 90.0
        sup.law.b = 90.0
        sup.law.u = 90.0

        # Warm up heating confirmation for FROST_HEATING_CONFIRM_S while wide open and lifting air (19 - 0 = 19 K).
        for _ in range(int(FROST_HEATING_CONFIRM_S // UPDATE_S) + 2):
            t += UPDATE_S
            sup.command = 90.0
            sup.law.b = 90.0
            sup.law.u = 90.0
            sup.update(inputs(t, frost_lock=True, before_heater=0.0, t2ah=19.0, t2ah_raw=19.0, frost_sensor=15.0),
                       cfg, online(sup), model, clock=t)

        # Now frost_sensor dips <= coil_c while Shelly is wide open & heating: must NOT hand back!
        t += UPDATE_S
        sup.command = 90.0
        status = sup.update(
            inputs(t, frost_lock=True, before_heater=0.0, t2ah=19.0, t2ah_raw=19.0, frost_sensor=7.0),
            cfg, online(sup), model, clock=t,
        )
        self.assertEqual(status["afterheat_valve_state"], STATE_SHELLY)
        self.assertIsNone(sup.frost_hold_until)

    def test_single_raw_spike_does_not_suppress_frost_hold_and_none_sensor_releases(self):
        sup = ValveSupervisor()
        model = CoilModel()
        t = 10_000.0
        t, _ = self._start_shelly(sup, model, t, frost_lock=True, before_heater=0.0, t2ah=1.0, t2ah_raw=1.0)
        sup.command = 98.0  # wide open, NOT previously heating

        # One single raw spike in t2ah + cold frost sensor must still hand back to HAC1 (not suppressed).
        t += UPDATE_S
        status = sup.update(
            inputs(t, frost_lock=True, before_heater=0.0, t2ah=22.0, t2ah_raw=22.0, frost_sensor=6.0),
            CFG, online(sup), model, clock=t,
        )
        self.assertEqual(status["afterheat_valve_state"], STATE_HAC1)
        self.assertIsNotNone(sup.frost_hold_until)

        # After FROST_HOLD_S, frost_hold_until releases even if frost_sensor became None (with frost_lock=False).
        t += FROST_HOLD_S + 10.0
        status_after = sup.update(inputs(t, frost_lock=False, frost_sensor=None), CFG, online(), model, clock=t)
        self.assertIsNone(sup.frost_hold_until)
        self.assertEqual(status_after["afterheat_valve_state"], "starting")


class F2MonotonicAndBackwardClockTests(unittest.TestCase):
    def test_supervisor_passes_monotonic_clock_to_valve_law(self):
        sup = ValveSupervisor()
        model = CoilModel()
        cfg = {**PULSE, "afterheat_valve_pulse_period_s": 20}
        clock = 1_000.0
        wall = 1_700_000_000.0
        for _ in range(3):
            clock += UPDATE_S
            wall += UPDATE_S
            sup.update(inputs(wall, t2ah=21.0, t2ah_raw=21.0), cfg, online(sup), model, clock=clock)
        self.assertEqual(sup.state, STATE_SHELLY)
        self.assertTrue(sup.law.pulsing)

        # Wall clock jumps backwards 1 hour while monotonic clock moves forward normally.
        wall_jumped = wall - 3600.0
        for _ in range(int(HOT_HOLD_S // UPDATE_S) + 2):
            clock += UPDATE_S
            wall_jumped += UPDATE_S
            sup.update(inputs(wall_jumped, t2ah=25.0, t2ah_raw=25.0), cfg, online(sup), model, clock=clock)
        self.assertTrue(sup.law.hot)
        self.assertLessEqual(sup.law.last_update, clock + 1e-6)
        self.assertIsNotNone(sup.model_average)

    def test_valve_law_recovers_if_called_directly_with_backward_clock(self):
        law = ValveLaw()
        law.update(now=1000.0, air=22.0, output=15.0, target=22.0, pulse=True)
        law.update(now=1004.0, air=20.0, output=15.0, target=22.0, pulse=True)  # dip held at 1004
        self.assertEqual(law.dip_since, 1004.0)
        # Backward jump to 500.0 should not freeze dip_since at 1004.0.
        res = law.update(now=500.0, air=20.0, output=15.0, target=22.0, pulse=True)
        self.assertIn(res["override"], ("pulse", "low", "cold", "none"))
        self.assertEqual(law.dip_since, 500.0)

    def test_afterheat_pilot_recovers_timers_on_backward_clock_step(self):
        pilot = AfterheatPilot()
        # Trigger fallback_until at t=1000
        pilot.fallback_until = 1000.0 + FALLBACK_S
        pilot.fallback_reason = "test"
        pilot.last_update = 1000.0
        # Backward jump by 2 hours to t=100 (should preserve <= FALLBACK_S, never 2.5h)
        res = pilot.update(inputs(100.0))
        self.assertLessEqual(res["afterheat_fallback_remaining_seconds"], int(FALLBACK_S))
        self.assertLessEqual(pilot.fallback_until, 100.0 + FALLBACK_S)

        # cold_since and warm_since catch up instead of freezing
        pilot2 = AfterheatPilot()
        pilot2.update(inputs(1000.0, level=1, t2ah=19.0, t2ah_raw=19.0, target=22.0))
        self.assertEqual(pilot2.cold_since, 1000.0)
        pilot2.update(inputs(500.0, level=1, t2ah=19.0, t2ah_raw=19.0, target=22.0))
        self.assertEqual(pilot2.cold_since, 500.0)
        pilot2.update(inputs(500.0 + PERSIST_COLD_S, level=1, t2ah=19.0, t2ah_raw=19.0, target=22.0))
        self.assertTrue(pilot2._persistent_cold(inputs(500.0 + PERSIST_COLD_S)))

        pilot2.update(inputs(2000.0, level=2, t2ah=26.0, t2ah_raw=26.0, target=22.0))
        self.assertEqual(pilot2.warm_since, 2000.0)
        pilot2.update(inputs(1200.0, level=2, t2ah=26.0, t2ah_raw=26.0, target=22.0))
        self.assertEqual(pilot2.warm_since, 1200.0)
        self.assertGreaterEqual((1200.0 + WARM_ESCAPE_S) - pilot2.warm_since, WARM_ESCAPE_S)

    def test_waterside_coilmodel_and_mpcwatch_recover_on_backward_clock(self):
        # WaterSide
        ws = WaterSide()
        ws.update(1000.0, 42.0)
        val, src = ws.update(500.0, None)
        self.assertEqual((val, src), (None, None))
        self.assertIsNone(ws.last_at)
        self.assertEqual(ws.update(1010.0, None), (None, None))  # old future last_at must not resurrect

        # CoilModel
        model = CoilModel()
        model.observe(1000.0, 21.0, 2.0, 36.0, None, 18.0)
        self.assertGreater(model.check_from, 1000.0)
        model.observe(500.0, 21.0, 2.0, 36.0, None, 18.0)
        self.assertEqual(model.reid_at, 500.0)
        self.assertLessEqual(model.check_from, 500.0 + CHECK_START_S + 1e-6)
        # Normal progression triggers reid after REID_EVERY_S from 500.0
        for dt in range(60, int(REID_EVERY_S) + 120, 60):
            model.observe(500.0 + dt, 21.0, 2.0, 36.0, None, 18.0)
        self.assertGreater(model.reid_at, 500.0)

        # MpcWatch
        watch = MpcWatch()
        watch.checked_at = 2000.0
        watch.check(500.0)
        self.assertIsNone(watch.checked_at)


class F3WaterRangeTests(unittest.TestCase):
    def test_extreme_cold_water_down_to_minus_20_is_not_hidden(self):
        self.assertEqual(WATER_RANGE_C, (-20.0, 95.0))
        ws = WaterSide()
        ws.update(0.0, 45.0)
        self.assertEqual(ws.update(10.0, -15.0), (-15.0, "coil"))
        self.assertEqual(ws.update(20.0, -20.0), (-20.0, "coil"))
        # Sensor fault (-127) is still filtered out.
        self.assertEqual(ws.update(30.0, -127.0), (-20.0, "held"))


class F4TelemetryPersistenceAndGuardsTests(unittest.TestCase):
    def test_samples_survive_restart_and_preserve_24h_stats(self):
        base = time.mktime((2026, 12, 25, 10, 0, 0, 0, 0, -1))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "store.json"
            ctrl = AlgorithmControl(HAC1_SPEC, path)
            for i in range(30):
                ctrl.telemetry.sample(base + 60.0 * i, 21.5 + (0.5 if i % 2 else 0.0), 22.0, float(i // 10))
            expected_perf = ctrl.telemetry.performance(base + 30 * 60.0)
            ctrl.save(base + 30 * 60.0, force=True)

            raw = json.loads(path.read_text())
            self.assertIn("samples", raw)
            self.assertEqual(len(raw["samples"]), 30)

            restored = AlgorithmControl(HAC1_SPEC, path)
            restored_perf = restored.telemetry.performance(base + 30 * 60.0)
            self.assertEqual(restored_perf["1h"]["minutes"], 30)
            self.assertEqual(restored_perf["1h"]["changes_per_hour"], expected_perf["1h"]["changes_per_hour"])

    def test_samples_persistence_caps_to_24h_and_1440_rows(self):
        t = Telemetry()
        base = 1_700_000_000.0
        for i in range(1600):
            t.sample(base + 60.0 * i, 21.0, 22.0, 2.0)
        d = t.to_dict()
        self.assertLessEqual(len(d["samples"]), SAMPLES_SAVE_MAX)
        self.assertGreaterEqual(d["samples"][0][0], d["samples"][-1][0] - 24 * 3600)

        t2 = Telemetry()
        t2.restore(d)
        self.assertEqual(len(t2.samples), len(d["samples"]))

    def test_small_backward_clock_preserves_history_and_daily_energy(self):
        t = Telemetry()
        midnight = time.mktime((2026, 12, 26, 0, 0, 0, 0, 0, -1))
        for i in range(20):
            t.sample(midnight + 60.0 * i, 21.5, 22.0, 2.0)
        # Small backward jump by ~64s: drops only future samples (> now), keeps the rest (0..17)!
        t.sample(midnight + 60.0 * 17 + 56.0, 21.8, 22.0, 2.0)
        self.assertEqual(len(t.samples), 19)
        self.assertEqual(t.samples[-1][0], midnight + 60.0 * 17 + 56.0)

        # Energy across small backward nudge across midnight is not wiped.
        t_energy = Telemetry()
        t_energy.add_power(midnight + 10.0, 2000.0)
        t_energy.add_power(midnight + 70.0, 2000.0)
        before_kwh = t_energy.energy_kwh
        self.assertGreater(before_kwh, 0.0)
        # NTP nudges clock 90 s backwards into previous date:
        t_energy.add_power(midnight - 20.0, 2000.0)
        self.assertEqual(t_energy.energy_kwh, before_kwh)
        # Clock moves forward past midnight again: still preserved!
        t_energy.add_power(midnight + 40.0, 2000.0)
        self.assertGreater(t_energy.energy_kwh, before_kwh)
        # Normal next midnight forward resets energy_kwh.
        t_energy.add_power(midnight + 24 * 3600 + 10.0, 2000.0)
        self.assertEqual(t_energy.energy_kwh, 0.0)

    def test_noise_samples_outside_range_are_ignored(self):
        t = Telemetry()
        now = 1_700_000_000.0
        t.sample(now, 21.0, 22.0, 2.0)
        t.sample(now + 60.0, 150.0, 22.0, 2.0)
        t.sample(now + 120.0, -50.0, 22.0, 2.0)
        t.sample(now + 180.0, 21.0, 120.0, 2.0)
        self.assertEqual(len(t.samples), 1)

        t.add_power(now, 1000.0)
        t.add_power(now + 60.0, 60000.0)   # out of 0..50000 W range -> ignored
        t.add_power(now + 120.0, -100.0)   # negative -> ignored
        t.add_power(now + 180.0, 1000.0)
        # Only the first interval [0..60s] at 1000 W was integrated (not 60000 W at [60..120s]).
        self.assertAlmostEqual(t.energy_today(now + 180.0), 1.0 / 60.0, places=3)


if __name__ == "__main__":
    unittest.main()
