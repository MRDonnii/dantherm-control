"""Where the Shelly law starts after a restart of the gateway (1.14.0-beta.21).

Live 2026-12-10 21:23: deploying beta.20 restarted the gateway while the Shelly pulsed at 11-16 % with the
air on target (22.5 °C). The new process started the law from HAC1's level (3-4, so 30-40 %), and the air
after the coil went to 30.9 °C within 3 minutes.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

from afterheat_control import CoilModel  # noqa: E402
from afterheat_valve import (FROST_GUARD_PERCENT, FROST_MIN_PERCENT, SAVED_MAX_AGE_S,  # noqa: E402
                             ValveSupervisor)
from test_afterheat_valve import CFG, inputs, online, trusted  # noqa: E402

PULSE = {**CFG, "afterheat_valve_pulse_enabled": True, "afterheat_valve_pulse_low_percent": 11,
         "afterheat_valve_pulse_high_percent": 16, "afterheat_valve_pulse_period_s": 20}
LIVE = dict(t2ah=23.0, t2ah_raw=23.0, target=22.5, before_heater=17.0)


class RestartStartTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "afterheat_valve_state.json"
        self.t = 100_000.0

    def run_sup(self, sup, model, seconds, *, cfg=PULSE, first_link=None, **kw):
        """``seconds`` looks of 1 s; returns the commands sent."""
        commands = []
        for i in range(int(seconds)):
            self.t += 1.0
            link = first_link if (i == 0 and first_link is not None) else online(sup)
            sup.update(inputs(self.t, **{**LIVE, **kw}), cfg, link, model)
            commands.append(sup.command)
        return commands

    def test_restart_with_a_learning_model_never_starts_from_hac1s_level(self):
        # A fresh process (no saved opening), the model just relearned (the prior), HAC1 at level 3-4,
        # the Shelly either switched off by the driver at start or still reading back a pulse.
        for level in (3, 4):
            for first in (online(is_on=False), online(is_on=True, relay_ok=True, brightness=16, sent=16,
                                                       readback_after_set=True)):
                with self.subTest(level=level, shelly_on=first.get("is_on")):
                    sup, model = ValveSupervisor(), CoilModel()
                    commands = self.run_sup(sup, model, 180, level=level, first_link=first)
                    self.assertEqual(sup.law.start_source, "safe")
                    self.assertEqual(commands[0], 11.0)  # the pulses' `low`: closed
                    self.assertLessEqual(max(commands), 16.0)  # never more than a pulse's `high`
                    self.assertLessEqual(sup.law.u, 12.0)  # the air is over the target: stays closed

    def test_a_recent_saved_opening_is_taken_up_after_a_restart(self):
        model = trusted()
        first = ValveSupervisor(self.path)
        self.run_sup(first, model, 600, t2ah=22.6, t2ah_raw=22.6, before_heater=20.5)
        self.assertTrue(first.law.pulsing)
        saved = json.loads(self.path.read_text())
        self.assertAlmostEqual(saved["u"], first.law.u, delta=1.0)  # saved within the last 30 s
        self.assertTrue(11.0 < saved["u"] < 16.0)
        # The gateway restarts (2 min); HAC1 shows level 4 meanwhile, the driver switched the Shelly off.
        self.t += 120.0
        second = ValveSupervisor(self.path)
        self.t += 1.0
        status = second.update(inputs(self.t, **{**LIVE, "level": 4, "t2ah": 22.6, "t2ah_raw": 22.6}), PULSE,
                               online(is_on=False), CoilModel())
        self.assertEqual(second.law.start_source, "saved")
        self.assertTrue(status["afterheat_valve_reason"].endswith("(fortsætter efter genstart)"))
        self.assertAlmostEqual(second.law.history[0][1], saved["u"], delta=0.051)
        commands = self.run_sup(second, CoilModel(), 60, level=4, t2ah=22.6, t2ah_raw=22.6, before_heater=20.5)
        self.assertLessEqual(max(commands), 16.0)
        self.assertTrue(second.law.pulsing)

    def test_the_saved_opening_is_used_once_and_removed_on_handback(self):
        first = ValveSupervisor(self.path)
        self.run_sup(first, trusted(), 60, t2ah=22.6, t2ah_raw=22.6, before_heater=20.5)
        self.assertTrue(self.path.exists())
        self.run_sup(first, trusted(), 2, afterheat_on=False)  # HAC1 takes the valve back
        self.assertEqual(first.state, "hac1")
        self.assertFalse(self.path.exists())

    def test_a_stale_or_foreign_saved_opening_is_not_used(self):
        model = trusted()
        first = ValveSupervisor(self.path)
        self.run_sup(first, model, 120, t2ah=22.6, t2ah_raw=22.6, before_heater=20.5)
        cases = (("stale", SAVED_MAX_AGE_S + 60.0, PULSE),
                 ("other pulses", 60.0, {**PULSE, "afterheat_valve_pulse_high_percent": 18}),
                 ("other limits", 60.0, {**PULSE, "afterheat_valve_max_percent": 60}))
        text = self.path.read_text()
        for name, gap, cfg in cases:
            with self.subTest(name):
                self.path.write_text(text)
                self.t = json.loads(text)["at"] + gap
                second = ValveSupervisor(self.path)
                commands = self.run_sup(second, CoilModel(), 5, cfg=cfg, level=4)
                self.assertEqual(second.law.start_source, "safe")
                self.assertEqual(commands[0], 11.0)

    def test_a_broken_state_file_is_ignored(self):
        self.path.write_text("{not json")
        sup = ValveSupervisor(self.path)
        self.assertIsNone(sup.saved)
        commands = self.run_sup(sup, CoilModel(), 5, level=4)
        self.assertEqual(sup.law.start_source, "safe")
        self.assertEqual(commands[0], 11.0)

    def test_warm_air_starts_closed_even_with_hac1s_mean_or_an_untrusted_model(self):
        # A learned but poorly scored model, and HAC1's mean over 10 min at 40 %: neither while warm.
        sup, model = ValveSupervisor(), trusted(error=3.0)
        for _ in range(660):
            self.t += 1.0
            sup.update(inputs(self.t, level=4, **{**LIVE, "t2ah": 23.5, "t2ah_raw": 23.5}),
                       {**PULSE, "afterheat_actuator": "hac1"}, online(), model)
        self.assertAlmostEqual(sup.hac1_mean(self.t), 40.0)
        commands = self.run_sup(sup, model, 5, level=4, t2ah=23.5, t2ah_raw=23.5)
        self.assertEqual(sup.law.start_source, "safe")
        self.assertEqual(commands[0], 11.0)
        # A trusted model is used warm or not (its opening for the target).
        sup = ValveSupervisor()
        self.run_sup(sup, trusted(), 5, level=4, t2ah=23.5, t2ah_raw=23.5)
        self.assertEqual(sup.law.start_source, "model")

    def test_cold_air_ramps_up_from_closed(self):
        sup, model = ValveSupervisor(), CoilModel()
        self.run_sup(sup, model, 1, level=4, t2ah=21.5, t2ah_raw=21.5)
        self.assertEqual(sup.law.start_source, "safe")
        self.assertEqual(sup.command, 11.0)
        self.run_sup(sup, model, 60, level=4, t2ah=21.5, t2ah_raw=21.5)
        self.assertGreater(sup.law.u, 11.0)  # opens ...
        self.assertLess(sup.law.u, 16.0)     # ... at the law's pace, no jump to HAC1's 40 %

    def test_frost_minimums_hold_from_the_first_look(self):
        # A cold coil under the frost lock: at least FROST_MIN_PERCENT, also from a saved 12 %.
        first = ValveSupervisor(self.path)
        self.run_sup(first, trusted(), 300, t2ah=22.6, t2ah_raw=22.6, before_heater=20.5)
        saved = json.loads(self.path.read_text())
        self.assertLess(saved["u"], FROST_GUARD_PERCENT)
        for name, kw, floor in (("cold coil", dict(frost_lock=True, before_heater=-5.0), FROST_MIN_PERCENT),
                                ("frost guard", dict(frost_lock=True, before_heater=-5.0, frost_sensor=11.0),
                                 FROST_GUARD_PERCENT)):
            for path in (None, self.path):
                with self.subTest(name, saved=path is not None):
                    self.path.write_text(json.dumps(saved))
                    self.t = saved["at"] + 60.0
                    sup = ValveSupervisor(path)
                    commands = self.run_sup(sup, CoilModel(), 3, level=4, **kw)
                    self.assertGreaterEqual(commands[0], floor)
                    self.assertTrue(all(c >= floor for c in commands))


if __name__ == "__main__":
    unittest.main()
