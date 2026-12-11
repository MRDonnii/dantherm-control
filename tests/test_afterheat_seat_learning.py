"""The coil model at the Shelly's seat (1.14.0-beta.22).

Live 2026-12-10 (beta.21): after "Lær forfra" the Shelly pulsed 11/16 % every 20 s, the opening averaged over a
period wandered 0.3-0.6 % around ~12 %, and 28 min later the model had learned 0 min with no re-fit tried. The
prior table rises ~0.85 K a % between level 1 (0.1 K) and level 2 (8.6 K): every wander of the output moved its
lift by LEARN_STEADY_K, which made a new change (and a new wait), and the drift factor took the rest. Now the
output is judged against its own wander; the line between level 1 and 2 runs over the pulse band (the seat),
and a young model at the seat tries a re-fit after half an hour."""
import math
import random
import sys
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

import afterheat_control as ac  # noqa: E402
from afterheat_actuators import AlgorithmControl, AlgorithmPilot  # noqa: E402
from afterheat_control import (FAN_EXP_PRIOR, HAC1_SPEC, PRIOR_LIFT, REID_MIN_S, SEAT, CoilModel, interp, inverse,  # noqa: E402
                               seat_levels)
from afterheat_sim import SeatValvePlant, seat_model  # noqa: E402
from afterheat_valve import ValveLaw, ValveSupervisor  # noqa: E402
from test_afterheat_valve import CFG, inputs, online  # noqa: E402

PULSES = {"afterheat_valve_pulse_enabled": True, "afterheat_valve_pulse_low_percent": 11,
          "afterheat_valve_pulse_high_percent": 16, "afterheat_valve_motor_s_per_percent": 0.3,
          "afterheat_valve_pulse_period_s": 20}
FAN, WATER, BEFORE, C0 = 24.0, 45.0, 18.6, 1.6


def plant_lift(percent: float) -> float:
    """The heat (K at the reference) of the averaged opening: shut up to `low` (11 %), in proportion to `high`
    (16 %), then little more (the water, not the valve, limits)."""
    if percent <= 11.0:
        return 0.1
    if percent <= 16.0:
        return 0.1 + (percent - 11.0) / 5.0 * 6.4
    return 6.5 + min(percent - 16.0, 4.0) / 4.0 * 0.3


def wandering_seat(model: CoilModel, minutes: float, *, sd=0.4, corr=45.0, seed=1, mean=12.2):
    """The live situation: the averaged opening wanders (sd ``sd`` %, correlated over ``corr`` s, in the pulse
    law's 0.25 % steps) around ``mean`` % (or ``mean(minute)``); the coil answers after 50 s with lags 90/160 s; the sensor is noisy."""
    rng = random.Random(seed)
    scale = (36.0 / FAN) ** FAN_EXP_PRIOR * (WATER - BEFORE) / 26.0
    wander, air, shown = 0.0, None, []
    for i in range(int(minutes * 60)):
        now = 1000.0 + i
        wander += -wander / corr + sd * math.sqrt(2.0 / corr) * rng.gauss(0.0, 1.0)
        centre = mean(i / 60.0) if callable(mean) else mean
        percent = round((centre + wander) / 0.25) * 0.25
        shown.append(percent)
        steady = BEFORE + C0 + scale * plant_lift(shown[max(0, i - 50)])
        air = steady if air is None else air + (steady - air) * (1 - math.exp(-1 / (90.0 if steady > air else 160.0)))
        model.observe(now, air + rng.gauss(0.0, 0.08), percent / 10.0, FAN, WATER, BEFORE, 10.0)
    return scale


class WanderAtTheSeatTests(unittest.TestCase):
    def test_learns_through_the_wander(self):
        for seed in (1, 2, 3):
            model = CoilModel()
            model.set_seat(11, 16)
            wandering_seat(model, 45, seed=seed)
            self.assertGreaterEqual(model.learned_s, 30 * 60, seed)
            self.assertLessEqual(len(model.anchors), 2, seed)
            self.assertFalse(ValveLaw.model_learning(model))

    def test_a_change_at_the_seat_anchors_and_waits(self):
        # Reviewer 1.14.0-beta.22: the change's own step fed the wander estimate, the band grew with it, and a
        # 1.5-3.5 % change anchored ~6 min late or never and learned ~3 min on its transient. Now it anchors within
        # two smoothing times and learns (almost) nothing until the coil has had dead time + lags to answer.
        for step in (2.5, 3.0):
            for seed in (1, 2, 3, 4, 5):
                model, seen = CoilModel(), {}
                model.set_seat(11, 16)
                observe = model.observe

                def logged(now, *args, **kwargs):
                    observe(now, *args, **kwargs)
                    seen.setdefault(int(now - 2800.0), (model.learned_s, model.anchors[-1][0]))

                model.observe = logged
                with mock.patch.object(ac, "REID_EVERY_S", 1e9), mock.patch.object(ac, "REID_EVERY_YOUNG_S", 1e9):
                    wandering_seat(model, 40, seed=seed, mean=lambda minute: 12.2 + (step if minute >= 30 else 0.0))
                anchored = min(t for t, (_, at) in seen.items() if t >= 0 and at > 2790.0)
                self.assertLessEqual(anchored, 2 * ac.LEARN_SMOOTH_S, (step, seed))
                self.assertLess(seen[360][0] - seen[0][0], 60.0, (step, seed))

    def test_the_old_lift_rule_learned_nothing(self):
        # The reproduction: judged on the lift through the prior table (beta.21) the same minutes learn ~nothing.
        def old_anchor(self, now, output, scale):
            if self.anchors:
                last = self.anchors[-1][1]
                if (abs(output - last) < ac.LEARN_STEP_LEVELS
                        and scale * abs(interp(self.lift, output) - interp(self.lift, last)) < ac.LEARN_STEADY_K):
                    return
            self.anchors.append((now, output))

        def old_steady(self):
            return ac.LEARN_STEADY_K / max(1e-9, self.last_scale * (PRIOR_LIFT[2] - PRIOR_LIFT[1]))

        saved = CoilModel._anchor, CoilModel.steady_band
        CoilModel._anchor, CoilModel.steady_band = old_anchor, old_steady
        try:
            learnt = []
            for seed in (1, 2, 3):
                model = CoilModel()
                model.out_fast = model.out_slow = None
                wandering_seat(model, 45, seed=seed)
                learnt.append(model.learned_s)
        finally:
            CoilModel._anchor, CoilModel.steady_band = saved
        self.assertLess(max(learnt), 10 * 60, learnt)

    def test_the_seat_carries_the_heat(self):
        model = CoilModel()
        model.set_seat(11, 16)
        scale = wandering_seat(model, 60, seed=2)
        rest = C0 / scale  # (the air after the coil is warmer than before it with the valve shut too)
        # The opening in use gives the air seen, the offset is small.
        self.assertAlmostEqual(model.lift_at(1.22) + model.offset / scale, plant_lift(12.2) + rest, delta=0.3)
        self.assertLess(abs(model.offset), 0.3)
        # Shut (level 1, `low`) and the top of the band are near the plant's, the level above is left alone.
        self.assertAlmostEqual(model.lift_at(1.1), plant_lift(11.0) + rest, delta=1.0)
        self.assertAlmostEqual(model.seat_lift, plant_lift(16.0) + rest, delta=2.0)
        self.assertAlmostEqual(model.lift[2], plant_lift(20.0) + rest, delta=1.5)

    def test_without_a_seat_the_grid_cannot_hold_it(self):
        # The same minutes on the 10 % nodes alone: the re-fit puts the seat's slope between level 1 and 2
        # (level 1 ~0 K, level 2 far over the plant's) - the reason for the seat.
        model = CoilModel()
        scale = wandering_seat(model, 65, seed=2)  # (no seat: the first re-fit after an hour, as before)
        self.assertGreaterEqual(model.reid_tried, 1)
        self.assertGreater(model.lift[2], plant_lift(20.0) + C0 / scale + 2.0)

    def test_a_refit_is_tried_under_pulses(self):
        model = CoilModel()
        model.set_seat(11, 16)
        wandering_seat(model, 35, seed=1)
        self.assertGreaterEqual(model.reid_tried, 1)


class SeatTableTests(unittest.TestCase):
    def setUp(self):
        self.model = CoilModel()
        self.model.set_seat(11, 16)

    def test_band_and_lines(self):
        model = self.model
        self.assertEqual(model.seat, (1.1, 1.6))
        self.assertAlmostEqual(model.seat_lift, interp(list(PRIOR_LIFT), 1.6))  # starts where the line was
        self.assertAlmostEqual(model.lift_at(1.05), PRIOR_LIFT[1])  # shut up to `low`
        self.assertAlmostEqual(model.lift_at(1.1), PRIOR_LIFT[1])
        self.assertAlmostEqual(model.lift_at(1.35), (PRIOR_LIFT[1] + model.seat_lift) / 2)
        self.assertAlmostEqual(model.lift_at(1.8), (model.seat_lift + PRIOR_LIFT[2]) / 2)
        for level in range(LEVELS):
            self.assertAlmostEqual(model.lift_at(level), interp(list(PRIOR_LIFT), level))  # whole levels as before
        for x in (0.5, 1.0, 1.2, 1.5, 1.6, 1.9, 2.5, 7.0):
            self.assertAlmostEqual(inverse(model.table(), model.lift_at(x), model.seat), x, places=6)

    def test_bands_that_do_not_fit(self):
        self.assertIsNone(seat_levels(11, 20))   # the top on the next node
        self.assertIsNone(seat_levels(16, 11))
        self.assertIsNone(seat_levels(11, 11.5))
        self.assertIsNone(seat_levels(15, 25))   # over a node
        self.assertIsNone(seat_levels(None, 16))
        before = self.model.seat
        self.model.set_seat(None, 25)  # no band given: kept
        self.assertEqual(self.model.seat, before)
        self.model.set_seat(11, 35)  # over two nodes: dropped, the cell's line runs between its nodes again
        self.assertIsNone(self.model.seat)
        for x in (1.05, 1.35, 1.8):
            self.assertAlmostEqual(self.model.lift_at(x), interp(list(PRIOR_LIFT), x))

    def test_a_lowered_bottom_crossing_a_node_starts_the_seat_on_it(self):
        # ValveLaw._check_low lowers "lukket" 1 % at a time: 11-16 -> 10 -> 9 -> 8; from 9 % the band crosses
        # the 10 % node and the old seat (11-16) was kept, flat to 11 % while the valve already opened from 9 %.
        self.assertIsNone(seat_levels(9, 16))  # a stored seat stays strict
        self.assertEqual(seat_levels(9, 16, cross=True), (1.0, 1.6))
        self.assertEqual(seat_levels(15, 25, cross=True), (2.0, 2.5))
        self.assertIsNone(seat_levels(11, 20, cross=True))  # the top on a node still fits no cell
        model = self.model
        model.set_seat(9, 16)
        self.assertEqual(model.seat, (1.0, 1.6))
        self.assertGreater(model.lift_at(1.05), PRIOR_LIFT[1])  # rises from the 10 % node, not from 11 %
        for x in (0.5, 1.0, 1.3, 1.6, 1.9):
            self.assertAlmostEqual(inverse(model.table(), model.lift_at(x), model.seat), x, places=6)
        self.assertEqual(CoilModel.from_dict(model.to_dict()).seat, (1.0, 1.6))

    def test_saved_and_back_compat(self):
        model = self.model
        model.seat_lift = 6.2
        copy = CoilModel.from_dict(model.to_dict())
        self.assertEqual(copy.seat, (1.1, 1.6))
        self.assertAlmostEqual(copy.seat_lift, 6.2)
        old = model.to_dict()
        del old["seat"]  # stored by beta.21
        self.assertIsNone(CoilModel.from_dict(old).seat)
        self.assertIsNone(CoilModel().to_dict()["seat"])
        odd = {**model.to_dict(), "seat": [1.1, 2.4, 9.0]}
        self.assertIsNone(CoilModel.from_dict(odd).seat)

    def test_the_seat_moves_with_the_band(self):
        model = self.model
        model.seat_lift = 6.0
        model.set_seat(10, 16)  # "lukket" lowered 1 %
        self.assertEqual(model.seat, (1.0, 1.6))
        self.assertAlmostEqual(model.seat_lift, 6.0)
        model.set_seat(10, 15)
        self.assertAlmostEqual(model.seat_lift, PRIOR_LIFT[1] + (6.0 - PRIOR_LIFT[1]) * 0.5 / 0.6)

    def test_learning_keeps_the_order(self):
        model = self.model
        model.seat_lift = 20.0
        model._monotone(SEAT)
        self.assertGreaterEqual(model.lift[2], 20.0)
        model.lift[1] = 25.0
        model._monotone(1)
        self.assertGreaterEqual(model.seat_lift, 25.0)
        self.assertEqual(model.lift[0], 0.0)


LEVELS = 11


class Hac1UnchangedTests(unittest.TestCase):
    def test_no_seat_no_early_refit(self):
        model = CoilModel()
        self.assertFalse(model.young())
        for i in range(0, 50 * 60, 2):
            model.observe(1000.0 + i, 22.0 + (0.5 if (i // 300) % 2 else 0.0), float(1 + (i // 300) % 3),
                          36.0, None, 18.0)
        self.assertEqual(model.reid_tried, 0)
        self.assertLess(50 * 60, REID_MIN_S + 1)

    def test_whole_levels_anchor_only_on_steps(self):
        model = CoilModel()
        made = []
        for i in range(1800):
            model.observe(1000.0 + i, 26.0, float(2 + (i // 600)), 36.0, None, 18.0)
            if not made or made[-1] != model.anchors[-1]:
                made.append(model.anchors[-1])
        self.assertEqual(made, [(1000.0, 2.0), (1600.0, 3.0), (2200.0, 4.0)])


class SeatFromTheShellyTests(unittest.TestCase):
    def test_the_supervisor_gives_the_band_while_pulsing(self):
        sup, t = ValveSupervisor(), 10_000.0
        self.assertIsNone(sup.model_seat())
        cfg = {**CFG, **PULSES}
        for i in range(90):
            sup.update(inputs(t + i, air_source="onewire", t2ah=22.4, t2ah_raw=22.4), cfg,
                       online(sup) if i else online(), CoilModel())
        if sup.law.pulsing:
            self.assertEqual(sup.model_seat(), (11.0, 16.0))

    def test_the_pilot_hands_the_band_to_the_model(self):
        pilot = AlgorithmPilot()
        pilot.update(inputs(1000.0, valve_driving=True, valve_percent=12.2, valve_seat=(11.0, 16.0)))
        self.assertEqual(pilot.control.model.seat, (1.1, 1.6))
        pilot.update(inputs(1010.0, valve_driving=True, valve_percent=12.4))  # no band: the seat stays
        self.assertEqual(pilot.control.model.seat, (1.1, 1.6))
        pilot.update(inputs(1020.0, valve_seat=(11.0, 16.0)))  # HAC1's level: not the Shelly's band
        self.assertEqual(pilot.control.model.seat, (1.1, 1.6))


class RelearnUnderPulsesAtTheSeatTests(unittest.TestCase):
    """The beta.21 closed loop (supervisor, 20 s pulses, the seat plant) with the band handed to the model."""

    def test_learns_and_keeps_level_two(self):
        plant = SeatValvePlant(speed=1 / 0.3, before=17.9, start=11.0, fan=36.0)
        for _ in range(600):
            plant.step(11.0, 10.0)
        sup, control = ValveSupervisor(), AlgorithmControl(HAC1_SPEC)
        control.model = seat_model()
        rng = random.Random(5)
        t, air, relearn, airs, fed = 10_000.0, plant.air, 15 * 60, [], []
        for i in range(relearn + 50 * 60):
            if i == relearn:
                control.relearn(t, "owner")
                sup.relearn()
            plant.fan = (36.0, 30.0, 40.0)[(i // 900) % 3]
            sup.update(inputs(t, t2ah=air, t2ah_raw=air, air_source="onewire", before_heater=plant.before,
                              fan_supply=plant.fan), {**CFG, **PULSES},
                       online(sup) if sup.command is not None else online(), control.model)
            percent = sup.model_percent(None)
            if sup.model_seat():
                control.model.set_seat(*sup.model_seat())
            control.observe(t, air, percent / 10.0, plant.fan, None, plant.before, 22.0, sup.model_lag_s())
            air = plant.step(sup.command) + rng.gauss(0.0, 0.2)
            if i >= relearn + 40 * 60:
                airs.append(plant.air)
                fed.append(percent)
            t += 1.0
        model = control.model
        self.assertEqual(model.seat, (1.1, 1.6))
        self.assertGreaterEqual(model.learned_s, 30 * 60)
        self.assertGreaterEqual(model.reid_tried, 1)
        self.assertFalse(ValveLaw.model_learning(model))
        mean_fed = sum(fed) / len(fed)
        self.assertAlmostEqual(model.steady(mean_fed / 10.0, model.last_scale, plant.before),
                               sum(airs) / len(airs), delta=0.3)
        # Level 2 (HAC1's 20 %) stays near the plant's (~8.8 K over the air before the coil).
        self.assertLess(model.lift[2], 10.5)


if __name__ == "__main__":
    unittest.main()
