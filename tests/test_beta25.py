"""1.14.0-beta.25: a restart keeps a learned model's word, the fan's exponent fitted on fan changes, the replay
with the unit's frost percent, the supply fan fault alarm, a quiet ping-pong log, why the opening-point
measurement cannot start, the fan held during it, and the planned stop's hold capped."""
import logging
import math
import random
import sys
import tempfile
import time
import unittest
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))

import control_replay  # noqa: E402
from afterheat_actuators import MODEL_VERDICT_MIN_CHECKS, AlgorithmControl  # noqa: E402
from afterheat_control import (CHECK_AHEAD_S, CHECK_START_S, HAC1_SPEC, PINGPONG_LOG_EVERY_S,  # noqa: E402
                               CoilModel, SafetyLayer, interp)
from afterheat_valve import STOP_HOLD_S, ValveSupervisor  # noqa: E402
from controller_core import (CRACK_FAN_HOLD_MAX_S, ControllerEngine, ControllerState,  # noqa: E402
                             HardwareAdapter)
from diagnostics import Diagnostics  # noqa: E402
from test_afterheat_valve import CFG, inputs, online  # noqa: E402
from unit_frost import effective_supply_percent  # noqa: E402
from valve_crack_test import RUNNING  # noqa: E402

NOW = 1_800_000_000.0


def learned_control(errors: list[float], verdict: str | None = None) -> AlgorithmControl:
    control = AlgorithmControl(HAC1_SPEC)
    control.model.learned_s = 342 * 60
    control.model.check_errors = deque((NOW - 60 * (len(errors) - i), e) for i, e in enumerate(errors))
    control.model.verdict = verdict
    return control


class ModelWordOverRestartTests(unittest.TestCase):
    def test_a_ready_model_stays_ready_on_a_few_bad_checks(self):
        """Live 2026-12-11 06:15: 342 min learned, 4 re-fits, six checks over the restart at 1.52 K: "Usikker"."""
        control = learned_control([0.2] * 30)
        self.assertEqual(control.status_summary()["state"], "ready")
        self.assertEqual(control.model.verdict, "ready")
        restarted = AlgorithmControl(HAC1_SPEC)
        restarted.model = CoilModel.from_dict(control.model.to_dict())
        self.assertEqual(len(restarted.model.check_errors), 30)  # the hour's checks came along
        self.assertEqual(restarted.model.verdict, "ready")
        # The saved hour gone (a long stop): six bad checks alone do not judge a learned model.
        restarted.model.check_errors = deque((NOW + i, 1.5) for i in range(6))
        self.assertEqual(restarted.status_summary()["state"], "ready")
        self.assertIsNone(restarted.learning_view()["afterheat_model_prediction_error_k"])
        self.assertEqual(restarted.learning_view()["afterheat_model_text"], "Klar")

    def test_a_really_wrong_model_still_turns_uncertain(self):
        control = learned_control([1.5] * MODEL_VERDICT_MIN_CHECKS, verdict="ready")
        self.assertEqual(control.status_summary()["state"], "uncertain")
        self.assertEqual(control.model.verdict, "uncertain")
        self.assertIn("Usikker", control.learning_view()["afterheat_model_text"])

    def test_without_a_word_yet_the_few_checks_decide_as_before(self):
        self.assertEqual(learned_control([1.5] * 6).status_summary()["state"], "uncertain")
        self.assertEqual(learned_control([0.2] * 6).status_summary()["state"], "ready")
        self.assertEqual(learned_control([0.2] * 3).status_summary()["state"], "learning")

    def test_odd_saved_checks_are_dropped(self):
        data = CoilModel().to_dict()
        data.update(checks=[[NOW, 0.3], ["x", 1.0], [NOW, 99.0], [NOW]], verdict="maybe")
        model = CoilModel.from_dict(data)
        self.assertEqual(list(model.check_errors), [(NOW, 0.3)])
        self.assertIsNone(model.verdict)


class CheckStartWindowTests(unittest.TestCase):
    def run_model(self, model: CoilModel, minutes: float, air=lambda t: 22.0, source=None, start=NOW):
        for i in range(int(minutes * 6)):
            t = start + 10.0 * i
            model.observe(t, air(t), 1.5, 36.0, None, 18.0, source=source)

    def test_no_check_is_scored_in_the_start_window(self):
        model = CoilModel()
        # The start's transient: the air still settling from a pulse when the filter starts.
        self.run_model(model, CHECK_START_S / 60.0, air=lambda t: 22.0 + 1.5 * math.exp(-(t - NOW) / 60.0))
        self.assertEqual(len(model.check_errors), 0)
        self.run_model(model, 5, start=NOW + CHECK_START_S)
        self.assertGreaterEqual(len(model.check_errors), 3)
        self.assertTrue(all(t - CHECK_AHEAD_S >= NOW + CHECK_START_S - 1.0 for t, _e in model.check_errors))

    def test_another_air_sensor_starts_the_filter_again(self):
        model = CoilModel()
        self.run_model(model, 10, source="hac1")
        scored = len(model.check_errors)
        self.assertGreater(scored, 0)
        # The own sensor reads ~1.2 K over T2AH: that step is no heat and no model error.
        self.run_model(model, 2, air=lambda t: 23.2, source="onewire", start=NOW + 600.0)
        self.assertAlmostEqual(model.x, 23.2, delta=0.05)
        self.assertEqual(len(model.check_errors), scored)
        self.assertTrue(all(abs(e) < 0.3 for _t, e in model.check_errors))


def fan_rows(true_exp: float, model_exp: float, fan_changes: bool = True, seed: int = 4) -> list[tuple]:
    """Three hours of 10 s rows of a coil whose lift follows (36 / fan) ** true_exp, logged with the scale a
    model at ``model_exp`` had in use. Levels 2/3 alternate every 4 min; the fan drops to 15 % twice
    (the unit's frost reduction) when ``fan_changes``."""
    rng = random.Random(seed)
    lift = list(CoilModel().lift)
    rows, air, outputs = [], None, []
    dead, tau_up, tau_down = 60.0, 110.0, 240.0
    for i in range(3 * 360):
        t = NOW + 10.0 * i
        output = 2.0 if (i // 24) % 2 == 0 else 3.0
        outputs.append((t, output))
        shown = next((o for when, o in reversed(outputs) if when <= t - dead), outputs[0][1])
        fan = 15.0 if fan_changes and (300 <= i < 420 or 700 <= i < 820) else 36.0
        steady = 18.0 + (36.0 / fan) ** true_exp * interp(lift, shown) * 0.3
        air = steady if air is None else air
        tau = tau_up if steady >= air else tau_down
        air += (steady - air) * (1 - math.exp(-10.0 / tau))
        rows.append((t, air + rng.gauss(0.0, 0.03), output, (36.0 / fan) ** model_exp * 0.3, 18.0, fan, t))
    return rows


class FanExponentTests(unittest.TestCase):
    def learner(self, exp: float) -> CoilModel:
        model = CoilModel()
        model.fan_exp = exp
        return model

    def params(self, model):
        return {"tau_up": model.tau_up, "tau_down": model.tau_down, "dead": model.dead}

    def test_the_fan_changes_tell_the_exponent(self):
        model = self.learner(0.2)
        fit = model._refit_fan(fan_rows(1.0, 0.2), self.params(model))
        self.assertAlmostEqual(fit["fan_exp_fit"], 1.0, delta=0.1)
        self.assertEqual(fit["fan_accepted"], 1.0)
        self.assertLess(fit["fan_rmse_fitted"], 0.5 * fit["fan_rmse_prior"])

    def test_the_refit_adopts_it_although_the_whole_hardly_improves(self):
        model = self.learner(0.2)
        model.buffer = deque(fan_rows(1.0, 0.2))
        last = model.reidentify()
        self.assertIsNotNone(last)
        self.assertAlmostEqual(model.fan_exp, 1.0, delta=0.1)
        self.assertAlmostEqual(last["fan_exp"], model.fan_exp, places=3)
        self.assertEqual(last["fan_accepted"], 1.0)
        self.assertGreater(CoilModel.from_dict(model.to_dict()).reid_last["fan_exp_fit"], 0.8)

    def test_a_right_exponent_stays(self):
        model = self.learner(0.6)
        fit = model._refit_fan(fan_rows(0.6, 0.6), self.params(model))
        self.assertEqual(fit["fan_accepted"], 0.0)
        model.buffer = deque(fan_rows(0.6, 0.6))
        model.reidentify()
        self.assertAlmostEqual(model.fan_exp, 0.6, delta=0.05)

    def test_no_fan_change_no_fan_fit(self):
        model = self.learner(0.2)
        self.assertIsNone(model._refit_fan(fan_rows(1.0, 0.2, fan_changes=False), self.params(model)))
        model.buffer = deque(fan_rows(1.0, 0.2, fan_changes=False))
        model.reidentify()
        self.assertEqual(model.fan_exp, 0.2)


class ReplayFanTests(unittest.TestCase):
    def test_effective_percent(self):
        self.assertEqual(effective_supply_percent(34.0, True, 15), 15.0)
        self.assertEqual(effective_supply_percent(34.0, 1, 15), 15.0)  # (the history's 0/1)
        self.assertEqual(effective_supply_percent(34.0, 0, 15), 34.0)
        self.assertEqual(effective_supply_percent(34.0, True, None), 34.0)
        self.assertEqual(effective_supply_percent(34.0, True, 40), 34.0)  # never above the percent written
        self.assertIsNone(effective_supply_percent(None, True, 15))

    def test_replay_rows_use_the_frost_percent(self):
        row = {"fan_supply_percent": 34.0, "unit_frost_protection": 1, "unit_frost_supply_percent": 15.0}
        self.assertEqual(control_replay._supply_percent(row), 15.0)
        self.assertEqual(control_replay._supply_percent({**row, "unit_frost_protection": 0}), 34.0)
        self.assertEqual(control_replay._supply_percent({"fan_supply_percent": 20.0}), 20.0)


class SupplyFanFaultAlarmTests(unittest.TestCase):
    FEED = {"actual_unit_frost_fan_fault": True, "actual_unit_frost_protection": False,
            "actual_fan_supply_percent": 34.0, "actual_fan_supply_rpm": 400.0,
            "actual_fan_extract_percent": 40.0, "actual_fan_extract_rpm": 1500.0,
            "unit_frost_expected_supply_rpm": 1400.0}

    def run_feed(self, d, feed, minutes):
        result = None
        for i in range(0, minutes * 60 + 1, 10):
            result = d.update(dict(feed), NOW + i)
        return result

    def test_its_own_alarm_in_plain_danish(self):
        d = Diagnostics()
        result = self.run_feed(d, self.FEED, 6)
        alarms = {a["code"]: a for a in result["diagnostics_alarms"]}
        self.assertIn("supply_fan_fault", alarms)
        self.assertNotIn("fan_speed_mismatch", alarms)  # not the general one as well
        self.assertIn("Tilluftsblæseren", alarms["supply_fan_fault"]["text"])
        self.assertNotIn("supply_fan_fault",
                         [a["code"] for a in self.run_feed(Diagnostics(), {**self.FEED,
                                                                           "actual_unit_frost_fan_fault": False},
                                                           6)["diagnostics_alarms"]])


class PingPongLogTests(unittest.TestCase):
    def test_noted_at_most_once_an_hour_with_a_count(self):
        safety = SafetyLayer()
        t = NOW
        with self.assertLogs("afterheat-control", level="INFO") as logs:
            for _round in range(6):  # a burst every ~9 minutes, under an hour
                for output in (1.0, 2.0, 1.0, 2.0):
                    t += HAC1_SPEC.period
                    safety.observe(t, output, HAC1_SPEC.period)
                t += 300.0
            t += PINGPONG_LOG_EVERY_S
            for output in (1.0, 2.0, 1.0, 2.0):
                t += HAC1_SPEC.period
                safety.observe(t, output, HAC1_SPEC.period)
        lines = [line for line in logs.output if "back and forth" in line]
        self.assertEqual(len(lines), 2)
        self.assertRegex(lines[1], r"every tick \d+ time\(s\)")
        self.assertGreater(int(lines[1].split("every tick ")[1].split(" ")[0]), 1)


class CrackBlockedTests(unittest.TestCase):
    def test_why_it_cannot_start(self):
        sup, model, t = ValveSupervisor(), CoilModel(), 10_000.0
        cfg = {**CFG, "afterheat_valve_motor_s_per_percent": 0.3}
        status = sup.update(inputs(t, air_source="onewire"), cfg, online(), model)
        self.assertEqual(status["afterheat_valve_crack_test"]["blocked_reason"],
                         "Shellyen styrer ikke ventilen lige nu")
        for _ in range(10):
            t += 1.0
            status = sup.update(inputs(t, air_source="onewire"), cfg, online(sup), model)
        self.assertEqual(sup.state, "shelly")
        self.assertIsNone(status["afterheat_valve_crack_test"]["blocked_reason"])
        t += 1.0
        status = sup.update(inputs(t, air_source="onewire", unit_frost=True), cfg, online(sup), model)
        self.assertIn("anlæggets frostsikring", status["afterheat_valve_crack_test"]["blocked_reason"])
        t += 1.0
        status = sup.update(inputs(t, air_source="onewire"), cfg, online(sup), model, crack_test="start")
        view = status["afterheat_valve_crack_test"]
        self.assertEqual(view["status"], RUNNING)
        self.assertIsNone(view["blocked_reason"])  # (it runs: the button stops it)


class CrackFanHoldTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        state = ControllerState(Path(temp.name) / "controller.json")
        self.engine = ControllerEngine(state, HardwareAdapter())
        self.d = self.engine.config.data
        self.d["mode"] = "smart_auto"
        self.d["effective_level"] = 4
        self.test = self.engine.afterheat_valve.crack_test

    def hold(self, level, source="ha_smart", at=0.0):
        flags = {}
        level, reason = self.engine._crack_fan_hold(level, source, "HA", flags, NOW + at)
        return level, reason, flags

    def test_the_level_stands_while_it_runs_and_is_released_after(self):
        self.assertEqual(self.hold(3)[0], 3)  # not running: nothing held
        self.test.status = RUNNING
        level, reason, flags = self.hold(3)  # smart auto wants 3 (live 06:44: 4 -> 3 stopped it)
        self.assertEqual(level, 4)
        self.assertTrue(flags["crack_fan_hold_active"])
        self.assertIn("blæseren holdes på trin 4", reason)
        self.assertEqual(self.test.view()["fan_hold_text"], "Blæseren holdes på trin 4 under målingen")
        self.assertEqual(self.hold(2, source="night", at=600)[0], 4)
        self.assertEqual(self.hold(5, source="dry_protection", at=900)[0], 4)
        self.assertEqual(self.hold(3, at=CRACK_FAN_HOLD_MAX_S + 1)[0], 3)  # the hard cap
        self.assertIsNone(self.test.view()["fan_hold_text"])
        self.test.status = "done"
        self.assertEqual(self.hold(3, at=CRACK_FAN_HOLD_MAX_S + 60)[0], 3)
        self.assertIsNone(self.engine.crack_hold)
        self.test.status = RUNNING  # a new measurement holds its own start level
        self.d["effective_level"] = 2
        self.assertEqual(self.hold(3, at=CRACK_FAN_HOLD_MAX_S + 120)[0], 2)

    def test_the_owners_choices_and_poor_air_go_through(self):
        self.test.status = RUNNING
        self.assertEqual(self.hold(3)[0], 4)
        for source in ("quick_boost", "cool_boost", "manual", "vacation", "free_cooling", "night_cooling",
                       "standby", "bonfire", "night_air_quality"):
            with self.subTest(source=source):
                self.assertEqual(self.hold(6, source=source, at=60)[0], 6)
        self.d["ha_demand"] = "boost"
        self.assertEqual(self.hold(6, at=120)[0], 6)  # more air for poor air
        self.assertEqual(self.hold(3, at=180)[0], 4)  # ... but never less held for it
        self.d["ha_demand"] = "normal"
        self.d["mode"] = "manual"
        self.assertEqual(self.hold(3, source="manual", at=240)[0], 3)


class StopHoldCapTests(unittest.TestCase):
    def test_a_clock_set_back_never_makes_the_hold_longer(self):
        sup = ValveSupervisor()
        wall = time.time()
        sup.hold_until = wall + 3600.0  # the wall clock at boot an hour behind the saved end
        self.assertEqual(sup.hold_remaining(wall), float(STOP_HOLD_S))
        sup.hold_until = wall + 60.0
        self.assertEqual(sup.hold_remaining(wall), 60.0)
        sup.hold_until = wall - 1.0
        self.assertEqual(sup.hold_remaining(wall), 0.0)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    unittest.main()
