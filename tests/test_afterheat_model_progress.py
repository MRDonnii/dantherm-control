"""How far the afterheat coil model has come, flat for the WebUI and HA (1.14.0-beta.23,
AlgorithmControl.learning_view): learning -> ready reaches 100, uncertain, the time cap, a relearn resets."""
import sys
import unittest
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

from afterheat_actuators import (MODEL_LEARN_MINUTES, RELEARN_BASIS, RELEARN_OWNER, AlgorithmControl,  # noqa: E402
                                 learning_text)
from afterheat_control import HAC1_SPEC  # noqa: E402
from afterheat_valve import LEARNING_PACE_MAX_S, ValveLaw  # noqa: E402

KEYS = {
    "afterheat_model_state", "afterheat_model_progress_percent", "afterheat_model_learned_minutes",
    "afterheat_model_needed_minutes", "afterheat_model_since_relearn_minutes",
    "afterheat_model_prediction_error_k", "afterheat_model_pace_limited", "afterheat_model_text",
    "afterheat_model_relearn_at", "afterheat_model_relearn_reason",
}


def scored(error: float, n: int = 6) -> deque:
    return deque((float(i), error) for i in range(n))


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.control = AlgorithmControl(HAC1_SPEC)  # no store: nothing read or saved
        self.model = self.control.model

    def view(self) -> dict:
        return self.control.learning_view()

    def test_fields_and_a_fresh_model(self):
        view = self.view()
        self.assertEqual(set(view), KEYS)
        self.assertEqual(view["afterheat_model_state"], "learning")
        self.assertEqual(view["afterheat_model_progress_percent"], 0)
        self.assertEqual(view["afterheat_model_needed_minutes"], 30)
        self.assertIsNone(view["afterheat_model_prediction_error_k"])
        self.assertIsNone(view["afterheat_model_since_relearn_minutes"])  # never relearned
        self.assertTrue(view["afterheat_model_pace_limited"])
        self.assertTrue(view["afterheat_model_text"].startswith("Lærer anlægget at kende: 0 %"))

    def test_learning_to_ready_reaches_100_exactly_then(self):
        self.model.check_errors = scored(0.3)
        seen = []
        for minute in range(0, 31):
            self.model.learned_s = minute * 60.0
            view = self.view()
            seen.append(view["afterheat_model_progress_percent"])
            learning = view["afterheat_model_state"] == "learning"
            self.assertEqual(learning, minute < MODEL_LEARN_MINUTES)
            self.assertEqual(view["afterheat_model_progress_percent"] == 100, not learning)
            self.assertEqual(view["afterheat_model_pace_limited"], learning)
            self.assertEqual(learning, ValveLaw.model_learning(self.model))
        self.assertEqual(seen, sorted(seen))  # never goes back
        self.assertEqual(seen[12], 40)
        self.assertEqual(seen[29], 96)
        ready = self.view()
        self.assertEqual(ready["afterheat_model_state"], "ready")
        self.assertEqual(ready["afterheat_model_text"], "Klar · rammer luften inden for 0,3 °C")
        self.assertEqual(ready["afterheat_model_learned_minutes"], 30)

    def test_never_100_while_the_pace_is_still_halved(self):
        self.model.learned_s = 29.99 * 60.0
        self.model.check_errors = scored(0.3)
        self.assertEqual(self.view()["afterheat_model_progress_percent"], 99)

    def test_the_time_cap_lifts_the_half_pace_at_100(self):
        self.model.learned_s = 5 * 60.0
        self.model.check_errors = scored(0.8)
        self.model.observed_s = LEARNING_PACE_MAX_S / 2
        self.assertEqual(self.view()["afterheat_model_progress_percent"], 50)  # the larger clock counts
        self.model.observed_s = LEARNING_PACE_MAX_S - 1.0
        self.assertEqual(self.view()["afterheat_model_progress_percent"], 99)
        self.model.observed_s = LEARNING_PACE_MAX_S
        view = self.view()
        self.assertEqual(view["afterheat_model_state"], "learning")  # still not learned 30 min ...
        self.assertFalse(view["afterheat_model_pace_limited"])  # ... but the law is at its normal pace
        self.assertEqual(view["afterheat_model_progress_percent"], 100)
        self.assertTrue(view["afterheat_model_text"].startswith("Næsten klar"))

    def test_bad_predictions_hold_the_time_cap(self):
        self.model.observed_s = 2 * LEARNING_PACE_MAX_S
        self.model.check_errors = scored(2.5)
        view = self.view()
        self.assertTrue(view["afterheat_model_pace_limited"])
        self.assertEqual(view["afterheat_model_progress_percent"], 99)

    def test_learned_without_a_score_yet(self):
        self.model.learned_s = 40 * 60.0
        view = self.view()
        self.assertEqual(view["afterheat_model_state"], "learning")
        self.assertEqual(view["afterheat_model_progress_percent"], 100)
        self.assertFalse(view["afterheat_model_pace_limited"])
        self.assertIn("venter", view["afterheat_model_text"])

    def test_uncertain(self):
        self.model.learned_s = 90 * 60.0
        self.model.check_errors = scored(1.2)
        view = self.view()
        self.assertEqual(view["afterheat_model_state"], "uncertain")
        self.assertEqual(view["afterheat_model_progress_percent"], 100)
        self.assertFalse(view["afterheat_model_pace_limited"])
        self.assertEqual(view["afterheat_model_prediction_error_k"], 1.2)
        self.assertEqual(view["afterheat_model_text"], "Usikker: rammer luften inden for 1,2 °C – lærer videre")

    def test_relearn_resets(self):
        self.model.learned_s = 90 * 60.0
        self.model.observed_s = 5 * 3600.0
        self.model.check_errors = scored(0.2)
        self.assertEqual(self.view()["afterheat_model_state"], "ready")
        self.control.relearn(1_000_000.0, RELEARN_OWNER)
        view = self.view()
        self.assertEqual(view["afterheat_model_state"], "learning")
        self.assertEqual(view["afterheat_model_progress_percent"], 0)
        self.assertEqual(view["afterheat_model_since_relearn_minutes"], 0)
        self.assertEqual(view["afterheat_model_learned_minutes"], 0)
        self.assertEqual((view["afterheat_model_relearn_at"], view["afterheat_model_relearn_reason"]),
                         (1_000_000.0, "owner"))
        self.control.model.observed_s = 18 * 60.0 + 30
        self.assertEqual(self.view()["afterheat_model_since_relearn_minutes"], 18)
        self.control.relearn(2_000_000.0, RELEARN_BASIS)
        self.assertEqual(self.view()["afterheat_model_relearn_reason"], "basis changed")

    def test_texts_are_plain(self):
        for text in (learning_text("learning", 40, 0.44, True), learning_text("learning", 0, None, True),
                     learning_text("learning", 100, None, False), learning_text("ready", 100, 0.3, False),
                     learning_text("uncertain", 100, 1.25, False)):
            self.assertNotRegex(text, r"[=<>]|\bK\b|MPC|model")
            self.assertNotIn(".", text.replace("·", ""))  # Danish decimal comma
        self.assertEqual(learning_text("learning", 40, 0.44, True),
                         "Lærer anlægget at kende: 40 % · skruer forsigtigt op imens · rammer luften inden for 0,4 °C")


if __name__ == "__main__":
    unittest.main()
