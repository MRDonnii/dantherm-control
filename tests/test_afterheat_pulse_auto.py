"""The Pi chooses how often the Shelly valve pulses (1.14.0-beta.53)."""
import math
import statistics
import sys
import unittest
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

from afterheat_pulse_auto import (PERIOD_MIN_S, PERIOD_START_S, SWING_K, PulseTuner, swing)  # noqa: E402
from afterheat_sim import seat_model  # noqa: E402
from afterheat_valve import ValveLaw, ValveSettings  # noqa: E402

LIVE = dict(lift=9.2, tau=89.0)


def settle(tuner, *, duty, measured_ratio=1.0, error=0.1, periods=60, now=0.0, **kw):
    """Feed the tuner a triangle of the real swing over each period."""
    period = tuner.next_period(now, duty=duty, error=error, **LIVE, **kw)
    for _ in range(periods):
        real = measured_ratio * swing(LIVE["lift"], LIVE["tau"], duty, period)
        for i in range(0, int(period) + 1, 2):
            tuner.note(now + i, 22.0 + real * (1 - abs(2 * i / period - 1)))
        now += period
        period = tuner.next_period(now, duty=duty, error=error, **LIVE, **kw)
    return period, now


class Plant:
    """First order with a dead time; the air before the coil drifts slowly."""
    def __init__(self, before, dead, tau, lift=9.2):
        self.before, self.tau, self.lift = before, tau, lift
        self.motor, self.rise, self.t, self.air = 11.0, 2.5, 0, before + 2.5
        self.queue = deque([0.0] * dead)

    def step(self, command):
        self.t += 1
        self.motor += max(-1 / 0.3, min(1 / 0.3, command - self.motor))
        self.queue.append(max(0.0, min(1.0, (self.motor - 12.0) / 4.0)))
        self.rise += (self.lift * self.queue.popleft() - self.rise) / self.tau
        self.air = self.before + 0.25 * math.sin(self.t / 900 * 2 * math.pi) + self.rise
        return self.air


def drive(plant, hours=3, **pulse):
    law = ValveLaw(model=seat_model())
    law.model.tau_up, law.model.tau_down, law.model.dead = 89, 134, 44
    sent, air, rows, moves = None, plant.air, [], 0
    for t in range(0, int(hours * 3600), 2):
        r = law.update(now=1000.0 + t, air=round(air * 16) / 16, output=12.0 if sent is None else law.b, target=22.5,
                       fan=30.0, water=45.0, air_in=plant.before, coil_warm=True, step=1.0, pulse=True, pulse_low=11,
                       pulse_high=16, motor_s_per_percent=0.3, air_source="onewire", warm_bias_k=0.0, **pulse)
        new = float(r["output_percent"])
        air = [plant.step(new) for _ in (0, 1)][-1]
        if t >= 3600:
            rows.append(plant.air)
            moves += new != sent
        sent = new
    return moves / (hours - 1), statistics.pstdev(rows), r


class PulseTunerTests(unittest.TestCase):
    def test_rests_when_little_heat_is_needed_and_not_when_much_is(self):
        little, _ = settle(PulseTuner(), duty=0.12)
        much, _ = settle(PulseTuner(), duty=0.5)
        self.assertGreater(little, 40)
        self.assertLess(much, 25)
        self.assertLessEqual(swing(9.2, 89.0, 0.12, little), SWING_K)  # much heat: near the 20 s floor

    def test_never_longer_than_the_model_can_learn_from(self):
        self.assertLessEqual(settle(PulseTuner(), duty=0.02)[0], 0.5 * LIVE["tau"])

    def test_a_larger_real_swing_shortens_the_period(self):
        tuner = PulseTuner()
        calm, now = settle(tuner, duty=0.12)
        wild, _ = settle(tuner, duty=0.12, measured_ratio=2.5, now=now)
        self.assertLess(wild, calm - 15)

    def test_longer_a_little_at_a_time_shorter_at_once(self):
        tuner = PulseTuner()
        self.assertLessEqual(tuner.next_period(0, duty=0.1, error=0.0, **LIVE), PERIOD_START_S + 2)
        _, now = settle(tuner, duty=0.1)
        self.assertEqual(tuner.next_period(now + 1, duty=0.1, error=-1.0, **LIVE), PERIOD_MIN_S)
        self.assertEqual(tuner.next_period(now + 21, duty=0.1, error=-0.6, **LIVE), PERIOD_MIN_S)  # not back yet
        self.assertEqual(tuner.next_period(now + 41, duty=0.1, error=0.1, **LIVE), PERIOD_MIN_S + 2)

    def test_frost_and_odd_values_give_the_shortest_period(self):
        self.assertEqual(PulseTuner().next_period(0, duty=0.1, error=0.0, hold_short=True, **LIVE), PERIOD_MIN_S)
        self.assertEqual(PulseTuner().next_period(0, duty=0.1, error=math.nan, **LIVE), PERIOD_MIN_S)
        tuner = PulseTuner()
        tuner.note(100, 22.0)
        tuner.note(50, 22.0)  # the clock was set back
        self.assertEqual(len(tuner.air), 1)


class ClosedLoopTests(unittest.TestCase):
    def test_far_fewer_movements_with_the_same_calm_air(self):
        moves, sd, _ = drive(Plant(20.6, 40, 110), pulse_period_s=20)
        auto_moves, auto_sd, result = drive(Plant(20.6, 40, 110), pulse_period_s=20, pulse_auto=True)
        self.assertLess(auto_moves, 0.6 * moves)
        self.assertLess(auto_sd, sd + 0.1)
        self.assertGreater(result["pulse_period_s"], 30)

    def test_a_fast_coil_the_model_does_not_know_stays_calm(self):
        for before in (20.6, 18.5):
            _, sd, _ = drive(Plant(before, 15, 30), pulse_period_s=20)
            _, auto_sd, _ = drive(Plant(before, 15, 30), pulse_period_s=20, pulse_auto=True)
            self.assertLess(auto_sd, sd + 0.1)

    def test_off_is_the_owners_period(self):
        self.assertFalse(ValveSettings.from_config({}).pulse_auto)
        self.assertEqual(drive(Plant(20.6, 40, 110), hours=1.2, pulse_period_s=50)[2]["pulse_period_s"], 50)


if __name__ == "__main__":
    unittest.main()
