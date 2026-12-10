"""The coil model learns while the Shelly pulses at the seat (1.14.0-beta.21): the opening averaged over a
short pulse period, small moves of a stepless output that no longer block learning, and the law's half pace
that ends with the learning (or at the latest an hour after "Lær forfra")."""
import math
import sys
import unittest
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

from afterheat_actuators import AlgorithmControl  # noqa: E402
from afterheat_control import HAC1_SPEC, CoilModel  # noqa: E402
from afterheat_sim import SeatValvePlant, seat_model  # noqa: E402
from afterheat_valve import (LEARNING_PACE_MAX_S, ValveLaw, ValveSupervisor, motor_integral,  # noqa: E402
                             pulse_area)
from test_afterheat_valve import CFG, fixed_pi, inputs, online  # noqa: E402

PULSES = {"afterheat_valve_pulse_enabled": True, "afterheat_valve_pulse_low_percent": 11,
          "afterheat_valve_pulse_high_percent": 16, "afterheat_valve_motor_s_per_percent": 0.3}


class MotorIntegralTests(unittest.TestCase):
    def test_matches_the_pulse_area(self):
        # Up to `high` and held, then back to `low`: the same opening-seconds above the point as pulse_area.
        up = motor_integral(11.0, 16.0, 6.0, 0.3, 12.0)
        down = motor_integral(16.0, 11.0, 14.0, 0.3, 12.0)
        self.assertAlmostEqual(up + down, pulse_area(6.0, 11.0, 11.0, 16.0, 12.0, 0.3), places=6)

    def test_position_and_instant_valve(self):
        self.assertAlmostEqual(motor_integral(10.0, 20.0, 10.0, 0.3), 3.0 * 15.0 + 7.0 * 20.0)
        self.assertAlmostEqual(motor_integral(10.0, 20.0, 1.5, 0.3), 1.5 * 12.5)
        self.assertAlmostEqual(motor_integral(10.0, 20.0, 4.0, 0.0), 80.0)
        self.assertAlmostEqual(motor_integral(10.0, 20.0, 4.0, 0.0, 12.0), 32.0)


class AveragedOpeningTests(unittest.TestCase):
    def run_law(self, law, seconds, holder, period=20, pulse=True, start=0, model=None):
        rows = []
        for i in range(start, start + seconds):
            now = 1000.0 + i
            result = law.update(now=now, air=22.0, output=law.b if law.b is not None else 12.0, target=22.0,
                                coil_warm=True, pulse=pulse, pulse_low=11, pulse_high=16, pulse_period_s=period,
                                motor_s_per_percent=0.3, model=model or CoilModel())
            rows.append((now, result["output_percent"], law.averaged_percent(now)))
        return rows

    def test_the_mean_over_a_period_is_the_duty_and_continuous(self):
        holder = {"u": 13.5}
        law = fixed_pi(ValveLaw(), holder)
        rows = self.run_law(law, 120, holder)
        self.assertEqual({sent for _t, sent, _a in rows[20:]}, {11.0, 16.0})  # really pulsing
        steady = [a for _t, _s, a in rows[60:]]
        self.assertTrue(all(abs(a - 13.5) <= 0.3 for a in steady), (min(steady), max(steady)))
        values = [a for _t, _s, a in rows[20:]]  # (the takeover's first period: the motor's first run up)
        jumps = [abs(b - a) for a, b in zip(values, values[1:])]
        self.assertLessEqual(max(jumps), 5.0 / 20 + 0.05)  # at most one look of the pulse a look
        # The pulses end (u at `high`): one period later the mean is the opening in force, then None.
        holder["u"] = 16.5
        rows = self.run_law(law, 40, holder, start=120)
        values = [a for _t, _s, a in rows if a is not None]
        jumps = [abs(b - a) for a, b in zip(values, values[1:])]
        self.assertLessEqual(max(jumps), 0.5)
        self.assertAlmostEqual(values[-1], rows[-1][1], delta=0.1)
        self.assertIsNone(rows[-1][2])

    def test_no_mean_without_short_pulses(self):
        holder = {"u": 13.5}
        law = fixed_pi(ValveLaw(), holder)
        self.assertTrue(all(a is None for _t, _s, a in self.run_law(law, 60, holder, pulse=False)))
        law = fixed_pi(ValveLaw(), holder)  # 120 s against the prior's lags (110 / 240 s): left as before
        self.assertTrue(all(a is None for _t, _s, a in self.run_law(law, 200, holder, period=120)))

    def test_the_supervisor_teaches_the_mean(self):
        sup, holder, t = ValveSupervisor(), {"u": 12.6}, 10_000.0
        fixed_pi(sup.law, holder)
        cfg = {**CFG, **PULSES, "afterheat_valve_pulse_period_s": 20}
        seen = []
        for i in range(90):
            sup.update(inputs(t + i, air_source="onewire"), cfg, online(sup) if i else online(), CoilModel())
            seen.append(sup.model_percent(online(sup)))
        self.assertTrue(sup.law.pulsing)
        self.assertTrue(all(abs(v - 12.6) <= 0.3 for v in seen[-30:]), seen[-30:])


class SmallMovesTests(unittest.TestCase):
    def test_hairs_of_a_stepless_output_do_not_block_learning(self):
        model = CoilModel()
        air = 18.0 + 4.0
        for i in range(3600):
            output = 1.25 + (0.01 if i % 7 < 3 else 0.0)  # 0.1 % moves at nearly every look
            model.observe(1000.0 + i, air, output, 36.0, None, 18.0)
        self.assertGreater(model.learned_s, 40 * 60)
        self.assertAlmostEqual(model.steady(1.25, 1.0, 18.0), air, delta=0.15)

    def test_whole_levels_still_wait_two_lags(self):
        model = CoilModel()
        for i in range(600):
            model.observe(1000.0 + i, 26.0, 2.0, 36.0, None, 18.0)
        before = model.learned_s
        for i in range(600, 600 + int(model.dead + 2 * model.tau_up) - 5):
            model.observe(1000.0 + i, 26.0, 3.0, 36.0, None, 18.0)
        self.assertEqual(model.learned_s, before)

    def test_a_slow_drift_learns_slower(self):
        # A ramp under LEARN_STEADY_K never anchors; the further it is from the last change, the slower it learns.
        def learnt(ramp):
            model = CoilModel()
            for i in range(1200):
                model.observe(1000.0 + i, 22.0, 1.25, 36.0, None, 18.0)
            before = model.learned_s
            for i in range(1200, 1800):
                model.observe(1000.0 + i, 22.0, 1.25 + ramp * (i - 1200) / 600, 36.0, None, 18.0)
            self.assertEqual(len(model.anchors), 1)
            return model.learned_s - before
        self.assertAlmostEqual(learnt(0.0), 600.0, delta=1.0)
        # (1.14.0-beta.22: judged on the output against its band (0.5 %), no longer on the lift of the prior.)
        self.assertLess(learnt(0.04), 0.9 * learnt(0.0))
        self.assertLess(learnt(0.045), learnt(0.04))


class PaceTests(unittest.TestCase):
    def test_half_pace_ends_an_hour_after_a_relearn_when_predicting_well(self):
        model = CoilModel()
        self.assertTrue(ValveLaw.model_learning(model))
        model.observed_s = LEARNING_PACE_MAX_S
        self.assertTrue(ValveLaw.model_learning(model))  # no score yet
        model.check_errors = deque((0.0, 2.5) for _ in range(6))
        self.assertTrue(ValveLaw.model_learning(model))  # predicting badly
        model.check_errors = deque((0.0, 1.0) for _ in range(6))
        self.assertFalse(ValveLaw.model_learning(model))
        model.observed_s = LEARNING_PACE_MAX_S - 60
        self.assertTrue(ValveLaw.model_learning(model))
        model.learned_s = 30 * 60.0
        self.assertFalse(ValveLaw.model_learning(model))

    def test_observed_time_is_saved(self):
        model = CoilModel()
        for i in range(0, 600, 5):
            model.observe(1000.0 + i, 22.0, 1.2, 36.0, None, 18.0)
        self.assertAlmostEqual(model.observed_s, 595.0)
        self.assertAlmostEqual(CoilModel.from_dict(model.to_dict()).observed_s, 595.0)


class RelearnUnderPulsesTests(unittest.TestCase):
    """Live 2026-12-10: "Lær forfra" while the Shelly pulsed 11/16 % every 20 s; 37 min later 0 min learned."""

    def test_learns_again_through_the_supervisor(self):
        plant = SeatValvePlant(speed=1 / 0.3, before=17.9, start=11.0, fan=36.0)
        for _ in range(600):
            plant.step(11.0, 10.0)
        sup, control = ValveSupervisor(), AlgorithmControl(HAC1_SPEC)
        control.model = seat_model()
        cfg = {**CFG, **PULSES, "afterheat_valve_pulse_period_s": 20}
        t, air, airs, fed, pulses, relearn = 10_000.0, plant.air, deque(maxlen=300), deque(maxlen=300), 0, 15 * 60
        for i in range(relearn + 45 * 60):
            if i == relearn:
                control.relearn(t, "owner")
                sup.relearn()
            sup.update(inputs(t, t2ah=air, t2ah_raw=air, air_source="onewire", before_heater=plant.before,
                              fan_supply=plant.fan), cfg, online(sup) if sup.command is not None else online(),
                       control.model)
            percent = sup.model_percent(None)
            control.observe(t, air, percent / 10.0, plant.fan, None, plant.before, 22.0, sup.model_lag_s())
            air = plant.step(sup.command)
            pulses += i >= relearn and sup.law.pulsing
            airs.append(plant.air)
            fed.append(percent)
            t += 1.0
        model = control.model
        self.assertGreater(pulses, 40 * 60)  # it pulsed nearly all the time
        self.assertIn(control.status_summary()["state"], ("ready", "uncertain"))
        self.assertGreaterEqual(model.learned_s, 30 * 60)
        self.assertFalse(ValveLaw.model_learning(model))
        # The lift of the averaged opening carries the heat (not the offset), and gives the air seen.
        self.assertLess(abs(model.offset), 0.3)
        mean_fed = sum(fed) / len(fed)
        self.assertAlmostEqual(model.steady(mean_fed / 10.0, model.last_scale, plant.before),
                               sum(airs) / len(airs), delta=0.3)



class DeadTimeUnderPulsesTests(unittest.TestCase):
    """The mean over the last period stands for the heat given half a period ago: logged at the look, the
    re-fit made the dead time half a period short (and the law's predictor, which applies it to u, wrong)."""

    @staticmethod
    def run_coil(use_lag, dead=45.0, tau=80.0, hours=2.0):
        holder = {"u": 13.0}
        law = fixed_pi(ValveLaw(), holder)
        model = CoilModel()
        plan = [13.0, 15.0, 12.2, 14.0, 15.5, 12.8, 13.5, 15.2, 12.5, 14.6]
        pos, flows, x, before, air = 11.0, deque([(0.0, 0.0)]), 0.0, 18.0, 18.0
        for i in range(int(hours * 3600)):
            now = 1000.0 + i
            holder["u"] = plan[(i // 360) % len(plan)]
            result = law.update(now=now, air=air, output=law.b if law.b is not None else 12.0, target=22.0,
                                coil_warm=True, pulse=True, pulse_low=11, pulse_high=16, pulse_period_s=20,
                                motor_s_per_percent=0.3, model=model)
            mean = law.averaged_percent(now)
            lag = law.averaged_lag() if mean is not None and use_lag else 0.0
            model.observe(now, air, (law.u if mean is None else mean) / 10.0, 36.0, None, before, lag)
            command = float(result["output_percent"])
            pos += max(-1 / 0.3, min(1 / 0.3, command - pos))  # the motor, 0.3 s/%
            flows.append((now, max(0.0, pos - 12.0)))           # heat above the opening point (low + 1)
            while len(flows) > 1 and flows[1][0] <= now - dead:
                flows.popleft()
            x += (1.2 * flows[0][1] - x) * (1 - math.exp(-1 / tau))
            air = before + x
        return model

    def test_the_refit_finds_the_coils_dead_time(self):
        model = self.run_coil(True)
        self.assertGreaterEqual(model.reid_accepted, 1)
        self.assertAlmostEqual(model.dead, 45.0, delta=6.0)
        # Logged at the look (as before the fix) the re-fit lands about half a period (10 s) short.
        self.assertLess(self.run_coil(False).dead, 40.0)

    def test_the_lag_is_half_the_window_and_logged_in_order(self):
        holder = {"u": 13.5}
        law = fixed_pi(ValveLaw(), holder)
        model = CoilModel()
        lags = []
        for i in range(120):
            now = 1000.0 + i
            law.update(now=now, air=22.0, output=law.b if law.b is not None else 12.0, target=22.0,
                       coil_warm=True, pulse=True, pulse_low=11, pulse_high=16, pulse_period_s=20,
                       motor_s_per_percent=0.3, model=model)
            mean = law.averaged_percent(now)
            lags.append(law.averaged_lag() if mean is not None else None)
            model.observe(now, 22.0, (law.u if mean is None else mean) / 10.0, 36.0, None, 18.0,
                          law.averaged_lag() if mean is not None else 0.0)
        self.assertTrue(all(lag == 10.0 for lag in lags[60:]), lags[60:])
        stamps = [when for when, _value in model.outputs]
        self.assertEqual(stamps, sorted(stamps))
        self.assertLessEqual(stamps[-1], 1000.0 + 119 - 10.0 + 1e-9)


class MeanAfterTheMotorMovedTests(unittest.TestCase):
    def test_a_motor_moved_outside_the_law_restarts_the_mean(self):
        holder = {"u": 13.5}
        law = fixed_pi(ValveLaw(), holder)
        model = CoilModel()

        def look(now):
            law.update(now=now, air=22.0, output=law.b if law.b is not None else 12.0, target=22.0,
                       coil_warm=True, pulse=True, pulse_low=11, pulse_high=16, pulse_period_s=20,
                       motor_s_per_percent=0.3, model=model)
            return law.averaged_percent(now)

        for i in range(100):
            look(1000.0 + i)
        # An opening-point measurement drives the motor for 30 s (shorter than EQ_GAP_S) and is stopped.
        law.reset(keep_motor=True)
        for i in range(30):
            law.track_motor(1100.0 + i, 40.0, 0.3)
        self.assertIsNone(look(1130.0))  # the stretch under the measurement is not counted as pulses
        self.assertEqual(len(law.eq_points), 1)


if __name__ == "__main__":
    unittest.main()
