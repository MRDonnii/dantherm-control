"""The Shelly keeps the law's opening over a planned restart of the gateway (1.14.0-beta.21).

Before: a stop switched the Shelly off, so HAC1's own level (3-4, so 30-40 %) drove the valve for the 1-2 min of
the restart, and the air after the coil had already risen before the new process took over. Now the Shelly keeps
the law's opening with its own timer (STOP_HOLD_S); the new process waits for its first decision instead of
switching it off, and goes on from the saved opening. The frost rules end the hold at once.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

from afterheat_control import CoilModel  # noqa: E402
from afterheat_valve import (FROST_MIN_PERCENT, START_UNTRUSTED_STEP_PERCENT, STOP_HOLD_S, ValveLaw,  # noqa: E402
                             ValveSupervisor)
from shelly_valve import ShellyValveDriver, ValveLink  # noqa: E402
from test_afterheat_restart_start import LIVE, PULSE  # noqa: E402
from test_afterheat_valve import HOST, inputs, online, trusted  # noqa: E402
from test_shelly_valve import Clock, FakeShelly  # noqa: E402

WARM = dict(t2ah=22.6, t2ah_raw=22.6, before_heater=20.5)


class SupervisorHoldTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "afterheat_valve_state.json"
        self.t = 100_000.0

    def run_sup(self, sup, model, seconds, *, link=None, **kw):
        for _ in range(int(seconds)):
            self.t += 1.0
            sup.update(inputs(self.t, **{**LIVE, **kw}), PULSE, online(sup) if link is None else link, model)

    def driving_then_stop(self):
        first = ValveSupervisor(self.path)
        self.run_sup(first, trusted(), 600, **WARM)
        self.assertEqual(first.state, "shelly")
        hold = first.stop_hold(self.t)
        self.assertIsNotNone(hold)
        return first, hold

    def test_a_planned_stop_keeps_the_laws_opening(self):
        first, (percent, seconds) = self.driving_then_stop()
        self.assertEqual(seconds, STOP_HOLD_S)
        self.assertLessEqual(percent, min(first.command, first.law.u) + 1e-9)  # never more than the law had
        saved = json.loads(self.path.read_text())
        self.assertAlmostEqual(saved["hold_until"], self.t + STOP_HOLD_S, delta=0.2)
        self.assertAlmostEqual(saved["u"], first.law.u, delta=0.01)  # written now, not 30 s ago

    def test_no_hold_while_starting_or_under_the_frost_floor(self):
        sup = ValveSupervisor(self.path)
        self.run_sup(sup, trusted(), 1, **WARM)
        self.assertEqual(sup.state, "starting")
        self.assertIsNone(sup.stop_hold(self.t))
        sup = ValveSupervisor(self.path)
        self.run_sup(sup, trusted(), 120, frost_lock=True, before_heater=-5.0)
        self.assertEqual(sup.state, "shelly")
        self.assertIsNone(sup.stop_hold(self.t))
        self.assertIsNone(ValveSupervisor(self.path).stop_hold(self.t))  # HAC1 drives: nothing to keep

    def test_the_new_process_holds_until_it_takes_over_from_the_saved_opening(self):
        _first, (percent, _s) = self.driving_then_stop()
        self.t += 90.0  # the restart
        second = ValveSupervisor(self.path)
        self.assertAlmostEqual(second.hold_remaining(self.t), STOP_HOLD_S - 90.0, delta=0.2)
        # The first looks after a start: HAC1 not read yet (stale) -> the hold stays.
        self.t += 1.0
        second.update(inputs(self.t, **{**LIVE, **WARM, "level": 4, "level_age": 999.0}), PULSE, online(), CoilModel())
        self.assertEqual(second.state, "hac1")
        self.assertGreater(second.hold_remaining(self.t), 0.0)
        # Fresh readings and an answering Shelly: it goes on from the saved opening; the hold is over.
        self.t += 1.0
        second.update(inputs(self.t, **{**LIVE, **WARM, "level": 4}), PULSE, online(is_on=True), CoilModel())
        self.assertEqual(second.law.start_source, "saved")
        self.assertLessEqual(second.command, 16.0)
        self.assertEqual(second.hold_remaining(self.t), 0.0)

    def test_an_undecided_master_after_the_start_keeps_the_hold(self):
        # Live 2026-12-11 00:04: the first ~10 s after the start the arbitrator had no master yet ("Pi er ikke
        # master"); with HAC1 read fresh that ended the hold, the Shelly went off and HAC1's level 4 (40 %) reached
        # the valve: the air after the coil rose 22.0 -> 25.6 °C.
        _first, _hold = self.driving_then_stop()
        self.t += 17.0
        second = ValveSupervisor(self.path)
        for _ in range(10):
            self.t += 1.0
            second.update(inputs(self.t, **{**LIVE, **WARM, "level": 4, "master": False, "master_pending": True}),
                          PULSE, online(is_on=True), CoilModel())
            self.assertEqual(second.state, "hac1")
            self.assertGreater(second.hold_remaining(self.t), 0.0)
        # The Pi becomes master: it goes on from the saved opening, no gap.
        self.t += 1.0
        second.update(inputs(self.t, **{**LIVE, **WARM, "level": 4}), PULSE, online(is_on=True), CoilModel())
        self.assertEqual(second.law.start_source, "saved")
        # Another master that is known (HCP4) ends the hold at once.
        _first, _hold = self.driving_then_stop()
        third = ValveSupervisor(self.path)
        self.t += 1.0
        third.update(inputs(self.t, **{**LIVE, **WARM, "level": 4, "master": False, "master_pending": False}),
                     PULSE, online(is_on=True), CoilModel())
        self.assertEqual(third.hold_remaining(self.t), 0.0)

    def test_frost_and_real_reasons_end_the_hold_at_once(self):
        cases = (("frost lock, cold coil", dict(frost_lock=True, before_heater=-5.0), PULSE),
                 ("frost sensor cold", dict(frost_sensor=5.0), PULSE),
                 ("owner chose HAC1", {}, {**PULSE, "afterheat_actuator": "hac1"}),
                 ("afterheat off", dict(afterheat_on=False), PULSE))
        _first, _hold = self.driving_then_stop()
        text = self.path.read_text()
        for name, kw, cfg in cases:
            with self.subTest(name):
                self.path.write_text(text)
                self.t = json.loads(text)["at"] + 60.0
                sup = ValveSupervisor(self.path)
                self.assertGreater(sup.hold_remaining(self.t), 0.0)
                sup.update(inputs(self.t, **{**LIVE, **WARM, **kw}), cfg, online(is_on=False), CoilModel())
                self.assertEqual(sup.hold_remaining(self.t), 0.0)
                if sup.driving:  # under the frost lock the law may take over, with the frost minimum at once
                    self.assertGreaterEqual(sup.command, FROST_MIN_PERCENT)

    def test_the_hold_ends_with_its_time(self):
        _first, _hold = self.driving_then_stop()
        self.t += STOP_HOLD_S + 1.0
        sup = ValveSupervisor(self.path)
        self.assertEqual(sup.hold_remaining(self.t), 0.0)


class UntrustedStartTests(unittest.TestCase):
    def test_just_under_the_goal_an_untrusted_model_starts_a_small_step_over_closed(self):
        # Reviewer: air 22.3, goal 22.5, a model learned 45 min with a 2.5 K error asks ~35 %: no jump.
        model = trusted(error=2.5, minutes=45)
        law = ValveLaw(model=model)
        law.start_from_output = False
        u, source = law._start_opening(model, 40.0, 60.0, 0.0, 1.0, None, False, 11.0)
        self.assertEqual(source, "model")
        self.assertLessEqual(u, 11.0 + START_UNTRUSTED_STEP_PERCENT)
        self.assertGreaterEqual(u, 11.0)
        # The pilot (start_from_output) keeps the model's own opening.
        law.start_from_output = True
        u_pilot, _ = law._start_opening(model, 40.0, 60.0, 0.0, 1.0, None, False, 11.0)
        self.assertGreater(u_pilot, 11.0 + START_UNTRUSTED_STEP_PERCENT)


class DriverHoldTests(unittest.TestCase):
    """The same Shelly over two driver lifetimes (two processes)."""

    def setUp(self):
        self.clock = Clock()
        self.shelly = FakeShelly("wifi")

    def driver(self):
        link = ValveLink(clock=self.clock)
        return link, ShellyValveDriver(link, transport_factory=lambda host, mac: [self.shelly], clock=self.clock)

    def drive(self, link, driver, percent=12.0, seconds=30):
        for _ in range(seconds):
            self.clock.now += 1.0
            link.want(percent, host=HOST, watchdog_s=90, renew_s=20, session=1)
            driver.run_pass()

    def test_stop_with_a_hold_keeps_the_opening_with_the_shellys_timer(self):
        link, driver = self.driver()
        self.drive(link, driver)
        driver.stop(hold=(12.0, STOP_HOLD_S))
        self.assertEqual(self.shelly.calls[-1], ("on", 12.0, STOP_HOLD_S))
        self.assertTrue(self.shelly.on)
        # Without a hold (or when the hold's set fails) it is switched off, as before.
        link, driver = self.driver()
        self.drive(link, driver)
        self.shelly.fail = True
        driver.stop(hold=(12.0, STOP_HOLD_S))
        self.assertEqual([c[0] for c in self.shelly.calls[-2:]], ["on", "off"])

    def test_a_new_driver_does_not_switch_a_held_shelly_off(self):
        link, driver = self.driver()
        self.drive(link, driver)
        driver.stop(hold=(12.0, STOP_HOLD_S))
        self.clock.now += 60.0
        link, driver = self.driver()  # the new process
        calls = len(self.shelly.calls)
        for _ in range(20):
            self.clock.now += 1.0
            link.want(None, host=HOST, session=0, hold_s=100.0)
            driver.run_pass()
        new = [c[0] for c in self.shelly.calls[calls:]]
        self.assertNotIn("off", new)
        self.assertIn("status", new)
        self.assertTrue(self.shelly.on)
        self.assertTrue(link.status()["online"])
        # The supervisor ends the hold (e.g. frost): off at once.
        self.clock.now += 1.0
        link.want(None, host=HOST, session=0, hold_s=0.0)
        driver.run_pass()
        self.assertEqual(self.shelly.calls[-1], ("off",))
        self.assertFalse(self.shelly.on)

    def test_a_held_shelly_is_taken_over_without_an_off(self):
        link, driver = self.driver()
        self.drive(link, driver)
        driver.stop(hold=(12.0, STOP_HOLD_S))
        link, driver = self.driver()
        calls = len(self.shelly.calls)
        for _ in range(5):
            self.clock.now += 1.0
            link.want(None, host=HOST, session=0, hold_s=100.0)
            driver.run_pass()
        self.drive(link, driver, percent=12.5, seconds=5)
        new = [c[0] for c in self.shelly.calls[calls:]]
        self.assertNotIn("off", new)
        self.assertEqual(self.shelly.brightness, 12.5)



class RuntimeRestartTests(unittest.TestCase):
    """The new process with the opening held from the planned stop (reproduces 2026-12-11 00:04)."""

    def make_runtime(self):
        import time
        from controller_runtime import ControllerRuntime
        from afterheat_valve import ValveSettings
        from test_afterheat_valve_settings import SHELLY, hardware
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.shelly = FakeShelly("wifi")
        self.shelly.on, self.shelly.brightness = True, 11.0  # left by the old process with its own 180 s timer
        runtime = ControllerRuntime(gateway_state={}, hardware=hardware(), state_path=Path(temp.name) / "c.json",
                                    valve_transport=lambda host, mac: [self.shelly])
        runtime.config.configure(SHELLY)
        valve = runtime.engine.afterheat_valve
        now = time.time()
        key = valve._saved_key(ValveSettings.from_config(runtime.config.data))
        valve.saved = {"u": 12.3, "at": now - 17.0, "key": key, "low_drop": 0, "hold_until": now + 160.0}
        valve.hold_until = now + 160.0
        return runtime

    def test_the_start_observation_does_not_switch_the_held_shelly_off(self):
        runtime = self.make_runtime()
        calls = len(self.shelly.calls)
        for _ in range(5):  # the arbitrator observes the bus first: no master yet
            runtime.tick()
            runtime.valve_driver.run_pass()
        wish = runtime.engine.valve_link.desired()
        self.assertIsNone(wish.percent)
        self.assertGreater(wish.hold_s, 0.0)
        self.assertNotIn("off", [c[0] for c in self.shelly.calls[calls:]])
        self.assertTrue(self.shelly.on)
        self.assertEqual(self.shelly.brightness, 11.0)

    def test_a_known_other_master_still_switches_it_off(self):
        from master_arbitration import MasterArbitrator
        runtime = self.make_runtime()
        runtime.master.master = MasterArbitrator.HCP4
        runtime._evaluate_master = lambda: None
        runtime.tick()
        runtime.valve_driver.run_pass()
        runtime.valve_driver.run_pass()
        self.assertEqual(runtime.engine.valve_link.desired().hold_s, 0.0)
        self.assertEqual(self.shelly.calls[-1], ("off",))


if __name__ == "__main__":
    unittest.main()
