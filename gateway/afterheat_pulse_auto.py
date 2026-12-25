"""How often the Shelly valve pulses at its seat, chosen by the Pi itself (1.14.0-beta.53, pure logic).

Each pulse is two movements of the valve's motor, so the calmest valve has the longest period; but a long
period makes the air swing. The coil model the MPC and the Shelly's law share says how much: with the coil's
full lift K at `high`, its faster lag tau and the duty d, the steady swing (top to bottom) of period T is
    K * (1 - exp(-d T / tau)) * (1 - exp(-(1 - d) T / tau)) / (1 - exp(-T / tau)).
``PulseTuner`` takes the longest period whose swing stays within SWING_K. The swing really measured over each
period corrects the model (``ratio``), and the air far from its aim goes back to the shortest period at once.
Shorter comes at once, longer a little at a time. It never opens or closes the valve: it only sets the clock.
"""
from __future__ import annotations

import math
from collections import deque

PERIOD_MIN_S = 20.0
PERIOD_MAX_S = 60.0
PERIOD_START_S = 30.0
LAG_SHARE = 0.5        # at most this share of the coil's faster lag: above it the model cannot learn from the mean
SWING_K = 0.6          # the largest swing (top to bottom) of the air after the coil
GROW_S = 2.0           # the period grows at most this much per pulse
OFF_AIM_K = 0.8        # the air this far from its aim: the shortest period until it is back ...
ON_AIM_K = 0.5         # ... within this
RATIO_RANGE = (0.7, 4.0)
RATIO_UP, RATIO_DOWN = 0.3, 0.05  # a larger swing than expected counts fast, a smaller one slowly
RATIO_MIN_SWING_K = 0.12          # under two steps of the 1-Wire sensor (0.0625 K) nothing can be told


def swing(lift: float, tau: float, duty: float, period: float) -> float:
    """The steady swing (K, top to bottom) of a first-order coil pulsed for ``duty`` of each ``period``."""
    d = min(1.0, max(0.0, duty))
    if lift <= 0 or tau <= 0 or period <= 0:
        return 0.0
    return (lift * (1.0 - math.exp(-d * period / tau)) * (1.0 - math.exp(-(1.0 - d) * period / tau))
            / (1.0 - math.exp(-period / tau)))


class PulseTuner:
    def __init__(self) -> None:
        self.ratio = 1.0  # measured / modelled swing (kept over a reset: it belongs to the coil)
        self.reset()

    def reset(self) -> None:
        self.period = PERIOD_START_S
        self.air: deque[tuple[float, float]] = deque()
        self.off_aim = False
        self.expected: float | None = None  # the modelled swing of the period now running

    def note(self, now: float, air: float) -> None:
        """One look at the air after the coil."""
        if self.air and now < self.air[-1][0]:
            self.air.clear()
        self.air.append((now, air))
        while self.air[0][0] < now - 2 * PERIOD_MAX_S:
            self.air.popleft()

    def _measured(self, now: float) -> float | None:
        """The swing over the last period without the slow drift through it."""
        rows = [y for t, y in self.air if t >= now - self.period - 1e-6]
        if len(rows) < 5 or self.air[0][0] > now - self.period + 3.0:
            return None
        return max(0.0, max(rows) - min(rows) - abs(rows[-1] - rows[0]))

    def next_period(self, now: float, *, lift: float, tau: float, duty: float, error: float,
                    hold_short: bool = False) -> float:
        """The period to start now. ``lift`` (K): `high` over `low`; ``tau`` (s): the coil's faster lag;
        ``error`` (K): the air from its aim; ``hold_short``: frost lock and the like."""
        measured = self._measured(now)
        if (measured is not None and self.expected is not None and self.expected >= RATIO_MIN_SWING_K
                and not self.off_aim):
            seen = min(RATIO_RANGE[1], max(RATIO_RANGE[0], measured / self.expected))
            self.ratio += (RATIO_UP if seen > self.ratio else RATIO_DOWN) * (seen - self.ratio)
        self.off_aim = abs(error) > (ON_AIM_K if self.off_aim else OFF_AIM_K)
        if hold_short or self.off_aim or not math.isfinite(error):
            self.period = PERIOD_MIN_S
        else:
            top = min(PERIOD_MAX_S, max(PERIOD_MIN_S, LAG_SHARE * tau))
            best = PERIOD_MIN_S
            while best + 1.0 <= top and self.ratio * swing(lift, tau, duty, best + 1.0) <= SWING_K:
                best += 1.0
            self.period = min(best, self.period + GROW_S)
        self.expected = swing(lift, tau, duty, self.period)
        return self.period


__all__ = ["PERIOD_MAX_S", "PERIOD_MIN_S", "PERIOD_START_S", "PulseTuner", "SWING_K", "swing"]
