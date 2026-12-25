"""The valve rests while the heating pump stands still (1.14.0-beta.54), and the supply the law trusts."""
import sys
import tempfile
import unittest
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

from afterheat_control import CoilModel  # noqa: E402
from afterheat_sim import seat_model  # noqa: E402
from afterheat_valve import PUMP_DOUBT_S, ValveLaw, ValveSupervisor  # noqa: E402
from afterheat_water import DISTRICT_FRESH_S, PUMP_SETTLE_S, PUMP_STOP_S, PumpWatch  # noqa: E402
from test_afterheat_valve import CFG, inputs, online  # noqa: E402

PULSES = {**CFG, "afterheat_valve_pulse_enabled": True, "afterheat_valve_pulse_low_percent": 11,
          "afterheat_valve_pulse_high_percent": 16, "afterheat_valve_pulse_period_s": 40,
          "afterheat_valve_motor_s_per_percent": 0.3}
TARGET = 22.5


class PumpWatchTests(unittest.TestCase):
    def test_unknown_is_never_stopped(self):
        watch = PumpWatch()
        for t, value in enumerate((None, True, "off", 0, None)):
            watch.update(100.0 * t, value)
            self.assertFalse(watch.stopped or watch.settling)
        self.assertIsNone(watch.running)

    def test_a_short_gap_is_no_stop_and_a_start_settles(self):
        watch = PumpWatch()
        watch.update(0, False)
        self.assertFalse(watch.stopped)
        watch.update(5, True)
        self.assertFalse(watch.settling)
        watch.update(10, False)
        watch.update(10 + PUMP_STOP_S, False)
        self.assertTrue(watch.stopped)
        watch.update(100, None)  # the reading is lost: the valve goes on as without the sensor
        self.assertFalse(watch.stopped)
        self.assertTrue(watch.settling)
        watch.update(101 + PUMP_SETTLE_S, True)
        self.assertFalse(watch.settling)


class House:
    """Supervisor + coil: no heat moves while the pump stands still, and the still pipe cools."""

    def __init__(self, tell_pump=True, before=19.9, linear=None):
        self.sup, self.watch = ValveSupervisor(), PumpWatch()
        self.model = seat_model()
        self.model.tau_up, self.model.tau_down, self.model.dead = 89, 134, 44
        self.linear = linear  # K at fully open: a coil that gives heat over the whole travel
        if linear:
            self.model.lift = [linear * i / (len(self.model.lift) - 1) for i in range(len(self.model.lift))]
        self.tell, self.before = tell_pump, before
        self.motor, self.rise, self.supply = 11.0, 2.6, 45.0
        self.queue = deque([0.28] * 44)
        self.t, self.moves, self.sent = 10_000.0, 0, None

    def run(self, seconds, pump=True, lost=False, **kw):
        air = []
        for i in range(int(seconds)):
            self.t += 1
            self.motor += max(-1 / 0.3, min(1 / 0.3, (self.sent or 11.0) - self.motor))
            self.supply += (45.0 - self.supply) / 20 if pump else (24.0 - self.supply) / 1200
            heat = max(0.0, min(1.0, (self.motor - 12.0) / 4.0)) if pump else 0.0
            if self.linear:
                heat = self.motor / 100 * self.linear / 9.2 if pump else 0.0
            self.queue.append(heat)
            goal = 9.2 * self.queue.popleft()
            self.rise += (goal - self.rise) / (89 if goal > self.rise else 134)
            y = round((self.before + self.rise) * 16) / 16
            air.append(y)
            if i % 2:
                continue
            self.watch.update(self.t, pump if self.tell and not lost else None)
            now = dict(t2ah=y, t2ah_raw=y, target=TARGET, before_heater=self.before, water_flow=self.supply,
                       water_source="coil", air_source="onewire", pump_running=self.watch.running,
                       pump_stopped=self.watch.stopped,
                       pump_settling=self.watch.settling)
            now.update(kw)
            self.sup.update(inputs(self.t, **now), PULSES, online(self.sup) if self.sup.driving else online(),
                            self.model)
            command = self.sup.command
            if self.sent is not None and command != self.sent:
                self.moves += 1
            self.sent = command
        return air


class RestTests(unittest.TestCase):
    def test_the_valve_rests_and_comes_back_gently(self):
        house = House()
        house.run(3600)
        self.assertTrue(house.sup.driving)
        house.run(60, pump=False)
        moves = house.moves
        house.run(840, pump=False)
        self.assertEqual(house.moves, moves)  # not one movement
        self.assertEqual(house.sent, 11.0)
        self.assertTrue(house.sup.status["afterheat_valve_pump_pause"])
        self.assertIn("Pumpen er stoppet", house.sup.status["afterheat_valve_reason"])
        self.assertIsNone(house.sup.status["afterheat_valve_seat_leak_text"])
        back = house.run(1800)
        self.assertFalse(house.sup.status["afterheat_valve_pump_pause"])
        blind = House(tell_pump=False)
        blind.run(3600)
        before = blind.moves
        blind.run(900, pump=False)
        self.assertGreater(blind.moves, before)  # without the sensor it steers for nothing
        blind_back = blind.run(1800)
        self.assertLess(max(back), max(blind_back))  # ... and the air runs further over afterwards
        self.assertLess(max(back), TARGET + 1.5)
        self.assertLess(sum(abs(y - TARGET) for y in back[900:]) / 900, 0.4)

    def test_a_long_rest_and_a_start_while_stopped(self):
        house = House()
        house.run(1200)
        house.run(3 * 3600, pump=False)
        self.assertLess(max(house.run(1800)), TARGET + 1.5)
        cold = House()
        cold.rise, cold.queue = 0.0, deque([0.0] * 44)
        cold.watch.stopped = True
        cold.run(600, pump=False)
        self.assertEqual(cold.sent, 11.0)
        self.assertLess(max(cold.run(1800)), TARGET + 1.5)

    def test_never_at_frost_risk(self):
        for risk in (dict(frost_lock=True), dict(unit_frost=True), dict(frost_sensor=8.5), dict(air_low=5.0)):
            house = House()
            house.run(1200)
            house.run(60, pump=False)
            self.assertTrue(house.sup.pump_pause)
            house.run(10, pump=False, **risk)
            self.assertFalse(house.sup.pump_pause, risk)

    def test_an_interrupted_rest_forgets_what_the_law_wound_up(self):
        for between in (dict(frost_sensor=11.9), dict(frost_lock=True), dict(lost=True)):
            house = House(before=14.0, linear=22.0)
            house.run(5400)
            before = house.sent
            self.assertGreater(before, 20)
            house.run(300, pump=False)
            house.run(300, pump=False, **between)
            house.run(60, pump=False)
            self.assertLessEqual(house.sent, before + 1.0, between)
            self.assertLess(max(house.run(1500)), TARGET + 1.5, between)

    def test_after_a_long_rest_never_hac1s_old_opening(self):
        house = House()
        house.run(3600)
        house.sup.start_mean = 40.0
        house.model.learned_s = 0.0  # untrusted
        house.run(3000, pump=False)
        self.assertLess(max(house.run(1800)), TARGET + 1.5)
        self.assertNotEqual(house.sup.law.start_source, "hac1_avg")

    def test_a_restart_in_a_long_rest_knows_how_old_the_opening_is(self):
        with tempfile.TemporaryDirectory() as folder:
            house = House()
            house.sup = ValveSupervisor(Path(folder) / "valve.json")
            house.run(1200)
            house.run(2 * 3600, pump=False)
            saved = ValveSupervisor(Path(folder) / "valve.json").saved
            self.assertGreater(house.t - saved["at"], 1.9 * 3600)

    def test_a_wrong_reading_is_ignored(self):
        # "Stopped", but the air stays too warm: the water does move, so the law must be able to close.
        house = House()
        house.run(1200)
        hot = dict(t2ah=24.5, t2ah_raw=24.5)
        house.run(PUMP_DOUBT_S - 60, pump=False, **hot)
        self.assertTrue(house.sup.pump_pause)
        house.run(120, pump=False, **hot)
        self.assertFalse(house.sup.pump_pause)
        house.run(120, pump=False)
        self.assertFalse(house.sup.pump_pause)
        house.run(10, pump=True)
        house.run(60, pump=False)
        self.assertTrue(house.sup.pump_pause)

    def test_a_flapping_reading_does_not_move_the_valve_more(self):
        calm, flap = House(), House()
        calm.run(3600)
        flap.run(1200)
        for _ in range(60):
            flap.run(5, pump=False)
            flap.run(35)
        self.assertLessEqual(flap.moves, 1.4 * calm.moves)


class LearningTests(unittest.TestCase):
    def test_the_model_does_not_learn_from_a_stopped_pump(self):
        from afterheat_actuators import HAC1_SPEC, AlgorithmControl
        control = AlgorithmControl(HAC1_SPEC)
        for i in range(300):
            control.observe(1000.0 + 2 * i, 22.5, 1.2, 36.0, 45.0, 19.9, 22.5)
        lift, seen = list(control.model.lift), control.model.observed_s
        for i in range(300):
            control.observe(1600.0 + 2 * i, 19.9, 1.2, 36.0, 45.0, 19.9, 22.5, learn=False)
        self.assertEqual(control.model.lift, lift)
        self.assertEqual(control.model.observed_s, seen)
        control.observe(2202.0, 22.5, 1.2, 36.0, 45.0, 19.9, 22.5)  # goes on from the new reading
        self.assertEqual(control.model.x, 22.5)

    def test_hac1s_algorithm_keeps_its_model_when_the_pump_stops(self):
        from unittest import mock

        from afterheat_actuators import AlgorithmPilot
        for valve, learns in ((None, True), (12.0, False)):
            pilot = AlgorithmPilot()
            with mock.patch.object(pilot.control, "observe") as observe:
                pilot._feed_model(inputs(1000.0, pump_stopped=True, valve_percent=valve))
            self.assertIs(observe.call_args.kwargs["learn"], learns)


class SupplyTests(unittest.TestCase):
    def test_a_warmer_supply_is_seen_while_the_valve_is_closed(self):
        law = ValveLaw(model=CoilModel())
        law.flowing = True
        law._water(0.0, 45.0, "coil")
        law.flowing = False
        for i in range(1, 40):
            value, _act = law._water(4.0 * i, 52.0, "coil")
        self.assertGreater(value, 51.0)
        for i in range(40, 80):
            value, _act = law._water(4.0 * i, 30.0, "coil")  # the pipe cools: no colder supply
        self.assertGreater(value, 51.0)


class SignalTests(unittest.TestCase):
    def runtime(self):
        from controller_runtime import ControllerRuntime
        rt = ControllerRuntime.__new__(ControllerRuntime)
        rt.water_signals = {}
        rt.snapshot = dict
        return rt

    def test_the_pump_reading_is_taken_cleared_and_checked(self):
        from unittest import mock

        from controller_core import ControllerError
        rt = self.runtime()
        rt.external_signals({"heating_pump_running": False})
        self.assertIs(rt._water_signal("heating_pump_running"), False)
        with mock.patch("controller_runtime.time.time", return_value=9e9 + DISTRICT_FRESH_S):
            self.assertIsNone(rt._water_signal("heating_pump_running"))  # too old: not known
        rt.external_signals({"heating_pump_running": None})
        self.assertIsNone(rt._water_signal("heating_pump_running"))
        for bad in (0, "off", 1.0):
            with self.assertRaises(ControllerError):
                rt.external_signals({"heating_pump_running": bad})


if __name__ == "__main__":
    unittest.main()
