"""Own extract duct sensor: role, fallback and how far T3 is off (Claude AI, 2026-12-11; beta.32 as the extract temperature)."""
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "gateway"))

import extract_duct_sensor as eds
from controller_core import ControllerError, HardwareAdapter
from controller_runtime import ControllerRuntime
from diagnostics import Diagnostics
from extract_duct_sensor import ExtractAirChooser, T3OffsetLearner, sensor_status
from onewire_extras import ROLES, UNIQUE_ROLES, clean_roles

DUCT_ID = "28-0000000000aa"
OTHER_ID = "28-0000000000bb"


def make_runtime(test, state, **config):
    temp = tempfile.TemporaryDirectory()
    test.addCleanup(temp.cleanup)
    runtime = ControllerRuntime(gateway_state=state, hardware=HardwareAdapter(),
                                state_path=Path(temp.name) / "controller.json")
    if config:
        runtime.configure(config, apply=False)
    return runtime


def with_duct_sensor(runtime, value, age=5.0):
    runtime.configure({"onewire_roles": {DUCT_ID: {"role": "extract_duct", "name": ""}}}, apply=False)
    runtime.onewire.readings = {DUCT_ID: (value, time.monotonic() - age)}


def feed_t3(runtime, raw):
    """What the gateway does with a raw T3 sample (Gateway.publish, 1.14.0-beta.32)."""
    duct, status = runtime.extract_air_for(raw)
    runtime.gateway_state.update({
        "extract_temp": duct if duct is not None else raw, "extract_temp_raw": raw,
        "extract_air_source": "onewire_extract_duct" if duct is not None else "t3", "extract_air_status": status})


def calm(learner, start, minutes, duct=21.1, t3=20.3, fans=(50, 45), step=60.0):
    now = start
    for _ in range(int(minutes * 60 / step)):
        learner.observe(now, duct=duct, t3_raw=t3, fans=fans)
        now += step
    return now


class RoleTests(unittest.TestCase):
    def test_extract_duct_is_a_unique_role(self):
        self.assertIn("extract_duct", ROLES)
        self.assertIn("extract_duct", UNIQUE_ROLES)
        cleaned = clean_roles({DUCT_ID: {"role": "extract_duct", "name": "Kanal"}})
        self.assertEqual(cleaned[DUCT_ID]["role"], "extract_duct")
        with self.assertRaises(ValueError):
            clean_roles({DUCT_ID: {"role": "extract_duct"}, OTHER_ID: {"role": "extract_duct"}})

    def test_sensor_status(self):
        self.assertEqual(sensor_status(None, None), "none")
        self.assertEqual(sensor_status(21.0, eds.STALE_S + 1), "stale")
        self.assertEqual(sensor_status(-5.0, 1.0), "range")
        self.assertEqual(sensor_status(21.0, 1.0, t3_raw=10.0), "disagree")
        self.assertEqual(sensor_status(21.1, 1.0, t3_raw=20.3), "ok")


class FallbackTests(unittest.TestCase):
    STATE = {"extract_temp": 20.3, "extract_temp_raw": 20.3}

    def loss_runtime(self):
        runtime = make_runtime(self, dict(self.STATE), duct_extract_source="room:Udsugningsrum",
                               duct_rooms_offset_k=-0.6)
        runtime.room_inputs({"source": "home_assistant", "valid_for_s": 180, "rooms": {
            "Udsugningsrum": {"temperature": 21.9, "control": False}}})
        return runtime

    def test_without_the_sensor_everything_is_as_before(self):
        runtime = self.loss_runtime()
        snapshot = runtime.snapshot()
        self.assertEqual(snapshot["extract_rooms_temperature"], 21.3)
        self.assertEqual(snapshot["extract_duct_loss_k"], 1.0)  # rooms 21.3 − raw T3 20.3, nothing added
        self.assertEqual(snapshot["extract_air_temperature_source"], "t3")
        self.assertEqual(snapshot["extract_air_status"], "not_configured")
        self.assertFalse(snapshot["extract_air_fallback"])
        self.assertIsNone(snapshot["extract_duct_onewire_temperature"])
        self.assertEqual(snapshot["extract_duct_onewire_status"], "none")
        self.assertIsNone(snapshot["duct_t3_offset_suggested_k"])

    def test_healthy_sensor_is_used_raw_without_any_correction(self):
        runtime = self.loss_runtime()
        with_duct_sensor(runtime, 21.1)
        feed_t3(runtime, 20.3)
        snapshot = runtime.snapshot()
        self.assertEqual(snapshot["extract_duct_onewire_temperature"], 21.1)
        self.assertEqual(snapshot["extract_air_temperature"], 21.1)
        self.assertEqual(snapshot["extract_air_temperature_source"], "onewire_extract_duct")
        self.assertEqual(snapshot["extract_duct_loss_k"], 0.2)  # rooms 21.3 − duct 21.1
        self.assertEqual(snapshot["extract_duct_onewire_status"], "ok")
        self.assertEqual(snapshot["extract_air_status"], "ok")
        self.assertEqual(snapshot["extract_temp_raw"], 20.3)

    def test_stale_or_implausible_sensor_falls_back_to_t3(self):
        runtime = self.loss_runtime()
        with_duct_sensor(runtime, 21.1, age=eds.STALE_S + 30)
        feed_t3(runtime, 20.3)
        snapshot = runtime.snapshot()
        self.assertEqual(snapshot["extract_air_temperature_source"], "t3")
        self.assertEqual(snapshot["extract_air_status"], "stale")
        self.assertTrue(snapshot["extract_air_fallback"])
        self.assertEqual(snapshot["extract_duct_loss_k"], 1.0)
        self.assertEqual(snapshot["extract_duct_onewire_status"], "stale")
        self.assertIsNone(snapshot["extract_duct_onewire_temperature"])
        with_duct_sensor(runtime, 31.0)  # 10 K from T3: not in the extract duct
        feed_t3(runtime, 20.3)
        snapshot = runtime.snapshot()
        self.assertEqual(snapshot["extract_duct_onewire_status"], "disagree")
        self.assertEqual(snapshot["extract_air_temperature_source"], "t3")

    def test_recovery_uses_the_duct_sensor_only_when_given(self):
        base = {"outdoor_temperature": 1.0, "extract_temperature": 21.0, "exhaust_temperature": 5.0}
        plain = Diagnostics().update(dict(base), now=1000.0)
        self.assertEqual(plain["extract_recovery_percent"], 80.0)
        same = Diagnostics().update({**base, "extract_recovery_temperature": None}, now=1000.0)
        self.assertEqual(same["extract_recovery_percent"], 80.0)
        duct = Diagnostics().update({**base, "extract_recovery_temperature": 21.1}, now=1000.0)
        self.assertEqual(duct["extract_recovery_percent"], 80.1)


class ChooserTests(unittest.TestCase):
    def test_not_configured_is_plain_t3_without_a_warning(self):
        chooser = ExtractAirChooser()
        self.assertEqual(chooser.choose(0.0, configured=False, value=None, age=None, t3_raw=20.0),
                         (None, "not_configured"))

    def test_used_at_once_when_healthy_from_the_start(self):
        chooser = ExtractAirChooser()
        # Not read yet after a start: missing, but no wait once it reads.
        self.assertEqual(chooser.choose(0.0, configured=True, value=None, age=None, t3_raw=20.0), (None, "missing"))
        self.assertEqual(chooser.choose(15.0, configured=True, value=20.84, age=1.0, t3_raw=20.0), (20.84, "ok"))

    def test_fault_then_wait_then_back(self):
        chooser = ExtractAirChooser()
        chooser.choose(0.0, configured=True, value=20.8, age=1.0, t3_raw=20.0)
        for status, kwargs in (("stale", {"value": 20.8, "age": eds.STALE_S + 1}),
                               ("range", {"value": 60.0, "age": 1.0}),
                               ("disagree", {"value": 26.0, "age": 1.0}),
                               ("missing", {"value": None, "age": None})):
            self.assertEqual(chooser.choose(10.0, configured=True, t3_raw=20.0, **kwargs), (None, status))
        self.assertEqual(chooser.choose(20.0, configured=True, value=20.8, age=1.0, t3_raw=20.0), (None, "returning"))
        # A new fault while waiting starts the wait again.
        chooser.choose(100.0, configured=True, value=None, age=None, t3_raw=20.0)
        self.assertEqual(chooser.choose(10.0 + eds.RETURN_AFTER_S + 5, configured=True, value=20.8, age=1.0,
                                        t3_raw=20.0), (None, "returning"))
        self.assertEqual(chooser.choose(100.0 + eds.RETURN_AFTER_S, configured=True, value=20.8, age=1.0,
                                        t3_raw=20.0), (20.8, "ok"))


class FallbackAlarmTests(unittest.TestCase):
    BASE = {"outdoor_temperature": 1.0, "extract_temperature": 21.0, "exhaust_temperature": 5.0}

    def codes(self, diagnostics, feed, now):
        return {alarm["code"] for alarm in diagnostics.update(dict(feed), now=now)["diagnostics_alarms"]}

    def test_fallback_raises_a_warning_after_its_delay(self):
        diagnostics = Diagnostics()
        feed = {**self.BASE, "extract_air_status": "stale"}
        self.assertNotIn("extract_duct_fallback", self.codes(diagnostics, feed, 1000.0))
        result = diagnostics.update(dict(feed), now=1000.0 + 301)
        alarm = next(a for a in result["diagnostics_alarms"] if a["code"] == "extract_duct_fallback")
        self.assertEqual(alarm["severity"], "warning")
        self.assertIn("anlæggets egen T3", alarm["text"])
        self.assertIn("ikke målt", alarm["text"])

    def test_no_warning_when_in_use_or_never_fitted(self):
        for status in ("ok", "not_configured", None):
            diagnostics = Diagnostics()
            feed = {**self.BASE, "extract_air_status": status}
            diagnostics.update(dict(feed), now=1000.0)
            self.assertNotIn("extract_duct_fallback", self.codes(diagnostics, feed, 2000.0))


class LearnerTests(unittest.TestCase):
    def test_no_samples_before_calm_running(self):
        learner = T3OffsetLearner()
        calm(learner, 0.0, eds.STABLE_S / 60 - 1)
        self.assertEqual(learner.samples, [])
        self.assertEqual(learner.state, "settling")

    def test_blocked_states_reset_the_wait(self):
        learner = T3OffsetLearner()
        now = calm(learner, 0.0, 20)
        self.assertTrue(learner.samples)
        count = len(learner.samples)
        for kwargs, state in (({"bypass": True}, "bypass"), ({"standby": True}, "standby"),
                              ({"frost": True}, "frost"), ({"fireplace": True}, "fireplace")):
            learner.observe(now, duct=21.1, t3_raw=20.3, fans=(50, 45), **kwargs)
            self.assertEqual(learner.state, state)
            now += 60
        learner.observe(now, duct=None, t3_raw=20.3, fans=(50, 45))
        self.assertEqual(learner.state, "no_sensor")
        calm(learner, now + 60, 10)
        self.assertEqual(len(learner.samples), count)  # waits the full calm time again

    def test_fan_change_restarts_the_wait(self):
        learner = T3OffsetLearner()
        now = calm(learner, 0.0, 20)
        count = len(learner.samples)
        learner.observe(now, duct=21.1, t3_raw=20.3, fans=(70, 65))
        self.assertEqual(learner.state, "fan_change")
        calm(learner, now + 60, 10, fans=(70, 65))
        self.assertEqual(len(learner.samples), count)

    def test_unsteady_readings_are_not_sampled(self):
        learner = T3OffsetLearner()
        now = calm(learner, 0.0, 16)
        count = len(learner.samples)
        learner.observe(now, duct=22.0, t3_raw=20.3, fans=(50, 45))
        self.assertEqual(learner.state, "unsteady")
        self.assertEqual(len(learner.samples), count)

    def test_suggestion_is_a_robust_median_and_persists(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "t3.json"
            learner = T3OffsetLearner(path)
            now = calm(learner, 0.0, eds.STABLE_S / 60 + eds.SAMPLES_MIN)
            self.assertEqual(learner.state, "ready")
            # A few outliers do not move the median.
            learner.samples[:5] = [2.5] * 5
            self.assertEqual(learner.suggestion(), 0.8)
            learner.save(now, force=True)
            again = T3OffsetLearner(path)
            self.assertEqual(again.suggestion(), 0.8)
            self.assertEqual(again.status()["duct_t3_offset_samples"], len(learner.samples))

    def test_no_suggestion_outside_the_setting_range(self):
        learner = T3OffsetLearner()
        learner.samples = [3.5] * eds.SAMPLES_MIN
        self.assertIsNone(learner.suggestion())


class UseSuggestionTests(unittest.TestCase):
    def test_difference_is_shown_but_never_applied(self):
        runtime = make_runtime(self, {"extract_temp": 21.0, "extract_temp_raw": 20.3}, duct_t3_offset_k=0.0)
        runtime.t3_offset_learner.samples = [0.8] * eds.SAMPLES_MIN
        snapshot = runtime.snapshot()
        self.assertEqual(snapshot["extract_duct_t3_difference_k"], 0.8)
        self.assertEqual(snapshot["duct_t3_offset_suggested_k"], 0.8)  # old name kept for older clients
        self.assertEqual(snapshot["duct_t3_offset_k"], 0.0)
        with self.assertRaises(ControllerError):  # "Brug forslag" is gone: T3 is never corrected
            runtime.configure({"duct_t3_offset_use_suggestion": True}, apply=False)
        self.assertEqual(runtime.config.data["duct_t3_offset_k"], 0.0)

    def test_runtime_learning_follows_the_tick_inputs(self):
        state = {"extract_temp": 21.0, "extract_temp_raw": 20.3, "fan_extract_percent": 50,
                 "fan_supply_percent": 45, "fan_extract_rpm": 1500, "bypass_active": False}
        runtime = make_runtime(self, state)
        with_duct_sensor(runtime, 21.1)
        runtime._observe_t3_offset(now=0.0)
        self.assertEqual(runtime.t3_offset_learner.state, "settling")
        state["bypass_active"] = True
        runtime._observe_t3_offset(now=60.0)
        self.assertEqual(runtime.t3_offset_learner.state, "bypass")
        state["bypass_active"] = False
        state["fan_extract_rpm"] = 0
        runtime._observe_t3_offset(now=120.0)
        self.assertEqual(runtime.t3_offset_learner.state, "standby")


if __name__ == "__main__":
    unittest.main()
