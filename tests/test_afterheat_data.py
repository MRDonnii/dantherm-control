"""The read-only afterheat block for Home Assistant: kW/kWh, midnight reset, restore, block shape."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

from afterheat_actuators import AlgorithmControl, AlgorithmPilot  # noqa: E402
from afterheat_control import HAC1_SPEC  # noqa: E402
from afterheat_data import Telemetry, build_block, mean_abs_error  # noqa: E402
from afterheat_sim import Hac1Plant, RLV2_VALVES, run  # noqa: E402

NOON = time.mktime((2026, 11, 25, 12, 0, 0, 0, 0, -1))


class Energy(unittest.TestCase):
    def test_kwh_is_power_times_time_and_repeated_calls_do_not_double(self):
        t = Telemetry()
        t.add_power(NOON, 2000.0)
        t.add_power(NOON + 0.2, 2000.0)  # a second snapshot a moment later: ignored
        for minute in range(1, 31):
            t.add_power(NOON + 60 * minute, 2000.0)
        self.assertAlmostEqual(t.energy_today(NOON + 1800), 1.0, places=2)  # 2 kW for 30 min

    def test_unknown_power_and_gaps_add_nothing_and_midnight_resets(self):
        t = Telemetry()
        t.add_power(NOON, None)
        t.add_power(NOON + 60, 1000.0)
        t.add_power(NOON + 120, 1000.0)
        self.assertAlmostEqual(t.energy_today(NOON + 120), 1000 / 1000 / 60, places=3)
        t.add_power(NOON + 3600, 1000.0)  # a long hole is not bridged
        self.assertAlmostEqual(t.energy_today(NOON + 3600), 1 / 60, places=3)
        midnight = NOON + 12.5 * 3600
        t.add_power(midnight, 1000.0)
        self.assertEqual(t.energy_today(midnight), 0.0)

    def test_survives_a_restart_through_the_store(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "store.json"
            control = AlgorithmControl(HAC1_SPEC, path)
            control.telemetry.add_power(NOON, 3000.0)
            control.telemetry.add_power(NOON + 60, 3000.0)
            control.save(NOON, force=True)
            self.assertIn("energy", json.loads(path.read_text()))
            again = AlgorithmControl(HAC1_SPEC, path)
            self.assertAlmostEqual(again.telemetry.energy_today(NOON + 60), 0.05, places=3)


class Block(unittest.TestCase):
    def test_shelly_requires_actual_control(self):
        pilot = AlgorithmPilot()
        state = {"afterheat_actuator":"shelly", "afterheat_valve_state":"shelly",
                 "afterheat_valve_active":True, "afterheat_algorithm_active":None}
        self.assertEqual(pilot.ha_block(state, NOON)["label"], "PI-regulering via Shelly")
        state["afterheat_valve_active"] = False
        self.assertIsNone(pilot.ha_block(state, NOON)["label"])
        state.update(afterheat_algorithm_active="pid", afterheat_algorithm_label="PID")
        self.assertEqual(pilot.ha_block(state, NOON)["label"], "PID")

    def test_block_has_plain_numbers_and_none_when_unknown(self):
        pilot = AlgorithmPilot()
        run(pilot, Hac1Plant(**RLV2_VALVES, level=1, seed=3), target=22.0, minutes=25, algorithm="pid", sensors=True)
        now = time.time()
        state = {"afterheat_level": 3, "afterheat_algorithm_active": "pid", "afterheat_algorithm_label": "PID",
                 "afterheat_power_w": 1500.0, "afterheat_target": 22.0, "heating_coil_after_temperature": 21.5,
                 "afterheat_algorithm_forecast": None}
        block = pilot.ha_block(state, now)
        json.dumps(block)  # plain, serialisable
        self.assertEqual(block["algorithm"], "pid")
        self.assertEqual(block["heat_kw"], 1.5)
        self.assertEqual(block["pid"]["error_k"], 0.5)
        self.assertIn(block["model_state"], ("learning", "ready", "uncertain"))
        self.assertIsNotNone(block["step_k"])
        self.assertIsNotNone(block["tau_up_s"])
        empty = AlgorithmPilot().ha_block({}, now)
        self.assertIsNone(empty["algorithm"])
        self.assertIsNone(empty["heat_kw"])
        self.assertIsNone(empty["step_k"])
        self.assertIsNone(empty["pid"])
        self.assertIsNone(empty["air_1min_c"])
        self.assertIsNone(empty["performance"]["1h"]["mean_error_k"])

    def test_performance_and_error_over_samples(self):
        t = Telemetry()
        for i in range(60):  # an hour: 1 K under target half the time, a level change every 10 min
            t.sample(NOON + 60 * i, 21.0 if i % 2 else 22.5, 22.0, float(i // 10))
        perf = t.performance(NOON + 3600)["1h"]
        self.assertEqual(perf["air_min_c"], 21.0)
        self.assertEqual(perf["under_percent"], 50.0)
        self.assertAlmostEqual(perf["mean_error_k"], -0.25, places=2)
        self.assertAlmostEqual(perf["changes_per_hour"], 5.1, places=1)
        self.assertIsNone(mean_abs_error(AlgorithmControl(HAC1_SPEC).model))

    def test_changes_count_the_shelly_valves_real_movements(self):
        def drive(t, start, seconds):
            for i in range(0, seconds, 2):  # a pulse of 4 s every 40 s: 90 pulses, 180 movements an hour
                now = start + i
                t.note_valve(now, 16.0 if i % 40 < 4 else 11.0)
                t.sample(now, 22.5, 22.5, 1.17)  # the averaged opening: no changes there
        t = Telemetry()
        drive(t, NOON, 600)
        self.assertIsNone(t.performance(NOON + 600)["1h"]["changes_per_hour"])  # too little seen, never a false 0
        drive(t, NOON + 600, 3000)
        self.assertAlmostEqual(t.performance(NOON + 3600)["1h"]["changes_per_hour"], 180, delta=3)
        again = Telemetry()  # kept over a restart, the stop itself not counted
        again.restore(json.loads(json.dumps(t.to_dict())))
        self.assertAlmostEqual(again.performance(NOON + 3600)["24h"]["changes_per_hour"], 180, delta=3)
        for i in range(0, 3600, 60):  # HAC1 drives the next hour, a step every 10 min: 180 and 6 -> the mean
            again.note_valve(NOON + 3600 + i, None)
            again.sample(NOON + 3600 + i, 22.5, 22.5, 1 + i // 600 % 2)
        self.assertAlmostEqual(again.performance(NOON + 7200)["24h"]["changes_per_hour"], 93, delta=6)
        t.note_valve(NOON + 3600, None)  # HAC1 took over: the change of driver is no movement
        before = sum(m[1] for m in t.moves)
        t.note_valve(NOON + 3602, 30.0)
        self.assertEqual(sum(m[1] for m in t.moves), before)
        t.note_valve(NOON + 60, 11.0)  # the clock was set back
        self.assertTrue(all(m[0] <= NOON + 60 for m in t.moves))
        again.load_moves([[1, 2], "x", [NOON, -1, 10], [NOON, 1, 1e9], [NOON, 4, 200.0]])
        self.assertEqual(list(again.moves), [[NOON, 4, 200.0]])

    def test_step_error_learning_gentle_and_stable_only(self):
        t = Telemetry()
        # Unstable output / step changes should not learn.
        for i in range(6):
            t.sample(NOON + 60 * i, 21.0, 22.0, float(i), vent_step=28)
        self.assertEqual(t.step_error_summary(), {})
        # Stable at vent_step=28 (air=21.5, target=22.0 -> -0.5 K) for 12 minutes (5 min settle + 7 samples).
        base = NOON + 600
        for i in range(12):
            t.sample(base + 60 * i, 21.5, 22.0, 3.0, vent_step=28)
        summary = t.step_error_summary()
        self.assertIn("28", summary)
        self.assertAlmostEqual(summary["28"]["mean_error_k"], -0.5, places=2)
        self.assertTrue(summary["28"]["stable"])
        # Single outlier-ish shift (+1.5 K) moves gently (capped per step).
        t.sample(base + 60 * 12, 23.5, 22.0, 3.0, vent_step=28)
        after = t.step_error_summary()["28"]["mean_error_k"]
        self.assertGreater(after, -0.5)
        self.assertLessEqual(after - (-0.5), 0.16)
        # Persistence round-trip.
        saved = t.step_errors_dict()
        t2 = Telemetry()
        t2.load_step_errors(saved)
        self.assertEqual(t2.step_errors_dict(), saved)


if __name__ == "__main__":
    unittest.main()

class StepTrimTests(unittest.TestCase):
    def test_bias_and_interlocks(self):
        from dataclasses import replace
        from afterheat_pilot import PilotInputs
        t = Telemetry()
        for i in range(90):
            t.sample(NOON + i*60, 23.1, 22.5, 1.1, 25)
        inp = PilotInputs(now=NOON+89*60, afterheat_on=True, master=True, fan_supply=25,
                          frost_sensor=21, target=22.5, t2ah=23.1, t2ah_age=2)
        self.assertEqual(t.warm_trim(inp, .2, 12), .1)
        self.assertEqual(t.warm_trim(inp, .05, 12), .05)
        for override in (dict(frost_lock=True),dict(unit_frost=True),dict(frost_sensor=11),
                         dict(frost_sensor=None),dict(override=True),dict(fan_supply=40),
                         dict(t2ah_age=120),dict(t2ah=22),dict(master=False),dict(target=21)):
            self.assertEqual(t.warm_trim(replace(inp, **override), .2, 12), 0)
        t.step_errors["25"]["mean_error_k"] = .2
        self.assertEqual(t.warm_trim(inp, .2, 12), 0)
        t.reset_steps()
        self.assertEqual(t.step_error_summary(), {})
