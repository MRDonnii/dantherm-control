"""Shared parts of the selectable afterheat algorithms: output spec, coil model, safety layer.

The afterheat is split in three layers (see afterheat_algorithms and afterheat_actuators):

* an **algorithm** says which output it wants next (a whole HAC1 level 0..10 today,
  or a valve opening 0-100 % with a stepless 0-10 V valve later); it sees only the
  allowed outputs and the move limit (``OutputSpec``) and the plant (``ControlView``);
* the **safety layer** (``SafetyLayer``) has the last word on every algorithm's
  choice: output limits, frost lock, soft floor, ping-pong guard and rate limit;
* the **actuator** gets the valve there: today through HAC1's whole-degree setpoint
  (at most one level per HAC1 tick), later a direct 0-10 V output.

Outputs are kept in level units everywhere (0..10, a stepless valve's 37 % is 3.7),
so one coil model (``CoilModel``: lift per output, asymmetric lag and dead time, a
Kalman offset, online learning and a holdout-gated re-identification) serves both.
Everything here is pure logic: the caller passes the time and the measurements.
"""
from __future__ import annotations

import logging
import math
from collections import deque
from dataclasses import dataclass, field, replace

LOG = logging.getLogger("afterheat-control")

# The selectable algorithms (setting afterheat_algorithm), their codes in the history,
# and their plain Danish names with a one-line explanation for the WebUI.
ALGORITHMS = ("standard", "mpc", "mpc_simple", "pid", "tpi", "heat_power")
ALGORITHM_DEFAULT = "standard"
ALGORITHM_CODES = {name: index for index, name in enumerate(ALGORITHMS)}
ALGORITHM_LABELS = {
    "standard": "Standard (Pi-pilot)",
    "mpc": "Forudseende (MPC)",
    "mpc_simple": "Forudseende enkel",
    "pid": "Klassisk regulator (PID)",
    "tpi": "Tidsdeling (TPI)",
    "heat_power": "Varmeeffekt",
}
ALGORITHM_HELP = {
    "standard": "Den styring, der kører i dag: holder luften i et komfortbånd og skifter mellem to trin, når intet trin rammer målet",
    "mpc": "Regner 12 minutter frem og vælger det trin, der holder luften tættest på målet uden at blive for kold",
    "mpc_simple": "Regner 6 minutter frem med én simpel model og vælger ét trin ad gangen, hellere lidt for varmt end for koldt",
    "pid": "Retter efter hvor langt luften er fra målet, hvor længe den har været det, og hvor hurtigt den ændrer sig",
    "tpi": "Deler tiden mellem de to trin omkring målet i faste runder på 6 minutter",
    "heat_power": "Vælger trin ud fra hvor meget varme hvert trin giver lige nu, og justerer langsomt efter",
}

# Safety overrides (history column afterheat_safety_override); 0 = the algorithm's choice stood.
OVERRIDE_NONE, OVERRIDE_LIMIT, OVERRIDE_MOVE, OVERRIDE_PINGPONG, OVERRIDE_RATE, OVERRIDE_FLOOR, OVERRIDE_FROST, \
    OVERRIDE_FAULT = range(8)
OVERRIDE_TEXT = {
    OVERRIDE_LIMIT: "uden for det tilladte",
    OVERRIDE_MOVE: "højst ét skridt ad gangen",
    OVERRIDE_PINGPONG: "holder et par minutter efter skift frem og tilbage",
    OVERRIDE_RATE: "for mange skift de sidste 10 minutter",
    OVERRIDE_FLOOR: "luften er på vej for langt under målet",
    OVERRIDE_FROST: "frostsikring",
    OVERRIDE_FAULT: "fejl i styringen; standard bruges",
}

LEVEL_MAX = 10
# The coil at the reference conditions: supply fan % and water minus air before the coil (K).
FAN_REF = 36.0
WATER_LIFT_REF = 26.0
SCALE_RANGE = (0.2, 5.0)
# How the lift follows the fan: (FAN_REF / fan) ** exponent. The live RLV-2 minutes
# 2026-11-23..25 at 26, 36 and 50 % fan fit ~0.18 (the throttled water, not the air, limits
# the heat: a level lifts nearly the same at any fan). 1.0 (all the heat into less air) made
# the model expect ~40 % too much at 26 % and ~30 % too little at 50 %. Re-fitted with the lags.
# 1.14.0-beta.25: the prior moved to 0.6. At the Shelly's seat the valve throttles the water, so the coil gives
# about the same heat at any airflow and the lift follows the airflow (exponent ~1 on the air, ~0.4-0.6 on the
# percent: the supply's speed is ~565 + 24 rpm a %). The live re-fits on the seat 2026-12-11 found 0.63, 0.81
# and 0.99, and under beta.23 the unit's frost reduction (34 % written, ~15 % running) made every pulse warm the
# air about twice what the model expected ((34/15) ** 0.85 = 2). The fan's part is now fitted on its own on the
# minutes around fan changes (see REID_FAN_*): the overall fit cannot see it (few minutes move the fan).
FAN_EXP_PRIOR = 0.6
FAN_EXP_RANGE = (0.0, 1.2)
# Prior lift (K at the reference) per level and the prior dynamics: the live RLV-2 fit 2026-11-25
# (balancing valve at 2 turns, 36 % fan, water ~44 C over ~18 C air), with step 1 from the
# minutes of 2026-11-26 (~0.1 K: the valve barely opens on step 1). Learned from there.
PRIOR_LIFT = (0.0, 0.1, 8.6, 9.6, 10.3, 10.8, 11.2, 11.5, 11.7, 11.9, 12.0)
TAU_UP_PRIOR_S, TAU_DOWN_PRIOR_S, DEAD_PRIOR_S = 110.0, 240.0, 60.0
TAU_RANGE_S = (40.0, 600.0)
DEAD_RANGE_S = (15.0, 150.0)
LIFT_MAX_K = 40.0
# 1.14.0-beta.22: the seat. While the Shelly pulses between `low` and `high` (afterheat_valve), the model learns
# the opening averaged over a period, scaled so the heat is linear in it from `low` (no water: the valve is
# below its opening point) to `high`. The whole-level nodes 10 % apart cannot hold that at 11-16 %: fitted on
# the minutes around 12 % they made level 1 ~0 K and level 2 ~14 K (the seat's slope, ~1.3 K a %), so HAC1's
# level 2 and every opening over 16 % were far too hot in the model, and closing to `low` too warm. With a seat
# the line between its two nodes runs flat from the lower node to `low` (the lower node's lift: the valve is
# shut), then to the seat's own lift at `high`, then to the upper node. Whole levels are not touched (HAC1 alone
# is as before). The seat's lift is kept as entry SEAT of the model's table (``CoilModel.table``).
SEAT = LEVEL_MAX + 1
SEAT_MIN_SPAN = 0.1
# Kalman filter on [air, offset]: process noise per second (K^2/s) and the sensor variance (K^2).
KF_Q_AIR = 2e-5
KF_Q_OFFSET = 1e-5
KF_R = 0.05 ** 2
KF_SUBSTEP_S = 15.0
OFFSET_LIMIT_K = 8.0
# Learning the lift per output from the offset, once the output has shown (dead time + this).
LEARN_AFTER_S = 45.0
LEARN_TIME_S = 300.0
# ... and only once the output in force has settled: this many lags after it showed (see _settled).
LEARN_SETTLE_TAUS = 2.0
# 1.14.0-beta.21: what counts as a change of the output for that wait (``CoilModel.anchors``): a move of at
# least LEARN_STEP_LEVELS (every whole HAC1 level, as before), or one whose lift differs this much from the
# output at the last change (K at the scale now). The Shelly's opening (and while it pulses the opening
# averaged over a period, afterheat_valve) moves a hair at nearly every look: every such hair counted as a
# change, so nothing was ever learned (live 2026-12-10: 37 min of 20 s pulses after "Lær forfra", 0 min learned).
LEARN_STEP_LEVELS = 0.5
LEARN_STEADY_K = 0.5  # (beta.21, the lift rule: no longer used, see LEARN_STEADY_LEVELS)
# 1.14.0-beta.22: a stepless output's small change is judged on the output itself, not on its lift: at the
# Shelly's seat the prior table rises ~0.85 K per % (10 % -> 0.1 K, 20 % -> 8.6 K), so the averaged opening's
# normal wander of 0.3-0.6 % moved the lift by LEARN_STEADY_K and the change reset the wait again and again
# (live 2026-12-10, beta.21: 28 min of 20 s pulses after "Lær forfra", 0 min learned). The output is smoothed
# over LEARN_SMOOTH_S (the coil smooths it too); a change counts once that mean has left the output at the last
# change by LEARN_STEADY_LEVELS (0.5 %) or LEARN_NOISE_SIGMAS times the output's own wander around the mean,
# whichever is more. While the smoothed output still drifts (against its mean over LEARN_TIME_S) the offset may
# be the drift's transient: learning slows by that drift against the same band.
LEARN_SMOOTH_S = 120.0
LEARN_STEADY_LEVELS = 0.05
LEARN_NOISE_SIGMAS = 3.0
# The wander is estimated only from outputs inside the band: a sustained change's own step must not widen the band
# it is judged against (it did: a 1.5-3.5 % change at the seat anchored ~6 min late or never and learned on its
# transient). Outliers left out bias a Gaussian wander by ~3 %; a wander that grows still widens the band (the
# share inside it grows with it). The band is at most LEARN_BAND_MAX levels (2 %).
LEARN_BAND_MAX = 0.2
# Such a small change has settled once what is left of its transient is under this (K): a change of 0.3 K
# waits ~1.1 lags, not the two a whole level needs (whole levels keep LEARN_SETTLE_TAUS).
LEARN_RESIDUAL_K = 0.1
# The lift of each output is also learned from transients (a short turn on a level never
# settles): normalised LMS on the model's sensitivity to each lift node, this slow.
LMS_TIME_S = 300.0
# The model's own score: the air predicted CHECK_AHEAD_S ahead against what came, last hour.
CHECK_AHEAD_S = 60.0
CHECK_MEMORY_S = 3600.0
# 1.14.0-beta.25: no check is scored for this long after the filter starts again (a restart, a gap, another
# air sensor): its first minutes are the start's transient, not the model (two dead times, about a rising lag:
# the heat in transit when the filter starts). The main cause live was the air sensor (afterheat_air_source
# STARTUP_GRACE_S); a learned model's state word also needs enough checks (afterheat_actuators). Live 2026-12-11 06:15 the six
# checks after the beta.24 restart (HAC1's sensor ~1.2 K under the own one for 5 min, then back) scored
# 1.52 K and a learned model (342 min, 4 re-fits) showed "Usikker". The checks of the last hour are saved with
# the model (at most CHECK_SAVE_MAX), so a restart no longer starts the score from nothing.
CHECK_START_S = 120.0
CHECK_SAVE_MAX = 120
# Holdout-gated re-identification of the lag and the dead time.
REID_EVERY_S = 30 * 60.0
REID_BUFFER_S = 3 * 3600.0
REID_SAMPLE_S = 10.0
REID_MIN_S = 60 * 60.0
# 1.14.0-beta.22: a young model at the Shelly's seat (under REID_YOUNG_LEARNED_S learned, e.g. after "Lær forfra") tries a re-fit
# this often on this much buffer (the holdout still decides): with the hour above the first try came an hour
# after a relearn, so live (beta.21) 28 min in there had been no try at all.
REID_YOUNG_LEARNED_S = 30 * 60.0
REID_EVERY_YOUNG_S = 10 * 60.0
REID_MIN_YOUNG_S = 30 * 60.0
REID_MIN_CHANGES = 4
REID_SEGMENT_S = 10 * 60.0
REID_HOLDOUT_SHARE = 0.25
REID_REL_GAIN = 0.10
REID_ABS_GAIN_K = 0.03
# A smaller but real gain on the holdout moves the parameters this share of the way (in log
# terms for the lags): live 2026-11-25 the re-fits kept finding tau down ~166 s against the
# 119 s in use (holdout 0.368 -> 0.356 K, under the 10 % for a full adoption), so the model
# kept expecting the air to fall faster than it did and raised early.
REID_PARTIAL_GAIN = 0.02
REID_PARTIAL_SHARE = 1 / 3
# The lift per output in the re-fit (see CoilModel._fit_lift): nodes used at least this share
# of the minutes, Gauss-Newton rounds, the sensitivity step, the most a round moves a node and
# the ridge (share of the largest sensitivity) toward the lift in use.
REID_LIFT_MIN_SHARE = 0.05
REID_LIFT_ROUNDS = 2
REID_LIFT_STEP_K = 0.5
REID_LIFT_MAX_STEP_K = 4.0
REID_LIFT_RIDGE = 0.01
# Each segment's offset in the re-fit is pulled toward none with this weight per minute row
# (K^2 residual per K^2 offset): free offsets left only the differences between the lifts in
# use, and step 1 drifted off where step 0 was seldom used.
REID_OFFSET_WEIGHT = 0.25
# 1.14.0-beta.25: the fan's exponent, fitted on its own on the minutes around fan changes (the overall fit
# hardly sees it: live 2026-12-11 06:06 holdout 0.218 -> 0.217 K with 0.99 against 0.81). A change counts at
# REID_FAN_STEP_PERCENT between two logged rows; the window runs REID_FAN_BEFORE_S before to REID_FAN_AFTER_S
# after it; at least REID_FAN_MIN_CHANGES changes. The rest of the model is held as it is. Adopted in full on
# REID_REL_GAIN / REID_ABS_GAIN_K of those minutes, partly (REID_PARTIAL_SHARE) on REID_PARTIAL_GAIN.
REID_FAN_STEP_PERCENT = 4.0
REID_FAN_BEFORE_S = 120.0
REID_FAN_AFTER_S = 480.0
REID_FAN_MIN_CHANGES = 2
REID_FAN_GRID = 0.1

# Safety layer.
# The comfort statistics' "under" share (afterheat_data, history) counts from this.
SOFT_FLOOR_K = 0.5
# The owner's tolerance (settings afterheat_soft_floor_k / afterheat_hard_floor_k /
# afterheat_warm_bias_k, for every algorithm but the standard pilot, which keeps its own):
# the air may dip to target - soft floor now and then; between the soft and the hard floor
# it costs the MPC steeply; the safety layer raises before the predicted air crosses the
# hard floor. Owner 2026-11-26: "21,8 eller 21,7 gør ikke så meget, men den må ikke dykke
# flere grader under".
SOFT_FLOOR_DEFAULT_K = 0.6
HARD_FLOOR_DEFAULT_K = 1.0
SOFT_FLOOR_RANGE_K = (0.2, 1.5)
HARD_FLOOR_RANGE_K = (0.4, 2.5)
RATE_WINDOW_S = 600.0
RATE_LIMIT_CHANGES = 6
# The rate limit still lets a change down through when the air is (or by the model soon is) this warm.
RATE_WARM_K = 1.0
# The soft floor lets a pulse up end while its heat is on its way when the dip gets at most this much deeper.
LOWER_DEEPENS_K = 0.05
RATE_AHEAD_TICKS = 2
PINGPONG_CHANGES = 3
PINGPONG_HOLD_TICKS = 4
# 1.14.0-beta.25: the guard fired every ~5 min all night (live 2026-12-11, one log line each): noted at most this often.
PINGPONG_LOG_EVERY_S = 3600.0
WARM_BIAS_K = 0.3
WARM_BIAS_RANGE_K = (0.0, 1.0)
FROST_MARGIN_K = 0.2
# The soft floor is judged this far higher for a model that predicts only so well: a share of
# its minute-ahead error, within limits. (That error is mostly the fast sweeps right after a
# turn; the trough, where the floor is decided, is predicted better: live 2026-11-25 the full
# 0.7 K error held the trough ~0.4 K up and every raise came a tick early.)
FLOOR_MARGIN_SHARE = 0.5
FLOOR_MARGIN_K = (0.1, 0.3)


def num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def danish(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".", ",").replace("-", "−")


@dataclass(frozen=True)
class OutputSpec:
    """What an actuator can do: outputs low..high (level units) in steps of ``resolution``, at most
    ``max_move`` per decision, one decision per ``period`` s, shown ``apply_delay_s`` after it."""
    low: float = 0.0
    high: float = float(LEVEL_MAX)
    resolution: float = 1.0
    max_move: float = 1.0
    period: float = 60.17
    apply_delay_s: float = 15.0
    unit: str = "level"

    @property
    def discrete(self) -> bool:
        return self.resolution >= 1.0

    def snap(self, value: float) -> float:
        steps = round(value / self.resolution)
        return round(steps * self.resolution, 6)

    def limit(self, value: float, current: float, low: float, high: float) -> float:
        """``value`` within [low, high], at most max_move from ``current``, on the grid."""
        value = clamp(value, current - self.max_move, current + self.max_move)
        value = clamp(self.snap(value), low, high)
        return self.snap(value)

    def show(self, value: float) -> str:
        if self.discrete:
            return f"trin {int(round(value))}"
        return f"{int(round(value * 10))} %"


# HAC1 today: whole levels, one per tick (~60.17 s), decided ~15 s before the tick.
HAC1_SPEC = OutputSpec()
# A stepless 0-10 V valve driven directly by the Pi (not in hardware yet): 1 % steps,
# 40 % a minute (a typical 150 s actuator), applied at once.
DIRECT_SPEC = OutputSpec(resolution=0.1, max_move=4.0, period=60.0, apply_delay_s=0.0, unit="percent")


@dataclass
class ControlView:
    """One decision's look at the plant, the same for every algorithm."""
    now: float
    target: float
    air: float
    output: float
    low: float
    high: float
    spec: OutputSpec
    model: "CoilModel"
    fan: float = FAN_REF
    water: float | None = None
    air_in: float | None = None
    frost_lock: bool = False
    frost_floor: float = 18.0
    # Measured slope of the air (K/s), when known.
    trend: float | None = None
    # The owner's tolerance (see SOFT_FLOOR_DEFAULT_K): K under the target the air may dip
    # to, K it must never go below, and K over the target that is still nearly free.
    soft_floor_k: float = SOFT_FLOOR_DEFAULT_K
    hard_floor_k: float = HARD_FLOOR_DEFAULT_K
    warm_bias_k: float = WARM_BIAS_K


@dataclass
class Decision:
    output: float
    why: str
    # The plan behind it and the air it expects each minute (MPC), for the diagnostics.
    plan: tuple[float, ...] = ()
    forecast: tuple[float, ...] = ()


# ------------------------------------------------------------------ coil model
def seat_levels(low_percent: object, high_percent: object, cross: bool = False) -> tuple[float, float] | None:
    """The seat (see SEAT) for a pulse band in %, in levels; None when it does not fit between two nodes.

    ``cross`` (the live band, not a stored seat): a band whose bottom lies under the node below its top (the
    pulse law lowers "lukket" 1 % at a time, ValveLaw._check_low: 11-16 -> 9-16) starts its seat on that node."""
    low, high = num(low_percent), num(high_percent)
    if low is None or high is None:
        return None
    low, high = low / 10.0, high / 10.0
    if cross and math.floor(low) == math.floor(high) - 1:
        low = float(math.floor(high))
    whole = math.floor(low)
    if not 0 <= whole < LEVEL_MAX or high - low < SEAT_MIN_SPAN or high > whole + 1 - SEAT_MIN_SPAN:
        return None
    return (round(low, 3), round(high, 3))


def weights(x: float, seat: tuple[float, float] | None = None) -> list[tuple[int, float]]:
    """The table entries (and their weights) whose line gives the lift at ``x`` (0 < x < LEVEL_MAX)."""
    if seat is not None:
        low, high = seat
        whole = math.floor(low)
        if whole < x < whole + 1:
            if x <= low:
                return [(whole, 1.0)]
            if x <= high:
                share = (x - low) / (high - low)
                return [(whole, 1.0 - share), (SEAT, share)]
            share = (x - high) / (whole + 1 - high)
            return [(SEAT, 1.0 - share), (whole + 1, share)]
    lower = int(clamp(math.floor(x), 0, LEVEL_MAX - 1))
    fraction = clamp(x - lower, 0.0, 1.0)
    return [(lower, 1.0 - fraction), (lower + 1, fraction)]


def interp(table: list[float], x: float, seat: tuple[float, float] | None = None) -> float:
    """Piecewise-linear on the whole-level nodes, linear beyond the ends. With ``seat`` (and its lift as the
    table's entry SEAT) the line between the seat's two nodes goes over the seat instead (see SEAT)."""
    if x <= 0:
        return x * (table[1] - table[0])
    if x >= LEVEL_MAX:
        return table[LEVEL_MAX] + (x - LEVEL_MAX) * (table[LEVEL_MAX] - table[LEVEL_MAX - 1])
    if seat is not None and len(table) > SEAT:
        return sum(table[index] * weight for index, weight in weights(x, seat))
    whole = int(x)
    return table[whole] + (x - whole) * (table[whole + 1] - table[whole])


def inverse(table: list[float], lift: float, seat: tuple[float, float] | None = None) -> float:
    """The output giving ``lift`` (inverse of ``interp``; the table is non-decreasing)."""
    if lift <= 0:
        return 0.0
    knots = [(float(node), table[node]) for node in range(LEVEL_MAX + 1)]
    if seat is not None and len(table) > SEAT:
        whole = math.floor(seat[0])
        knots[whole + 1:whole + 1] = [(seat[0], table[whole]), (seat[1], table[SEAT])]
    for (x0, v0), (x1, v1) in zip(knots, knots[1:]):
        if lift <= v1:
            span = v1 - v0
            return x0 + ((lift - v0) / span * (x1 - x0) if span > 1e-9 else 0.0)
    return float(LEVEL_MAX)


def _order(seat: tuple[float, float] | None) -> list[int]:
    """The table entries in the order of their outputs (the seat's lift between its two nodes)."""
    order = list(range(LEVEL_MAX + 1))
    if seat is not None:
        order.insert(math.floor(seat[0]) + 1, SEAT)
    return order


def _rising(table: list[float], seat: tuple[float, float] | None) -> None:
    """Make ``table`` non-decreasing in output order (upwards) with no lift at 0, in place."""
    table[0] = 0.0
    order = _order(seat if len(table) > SEAT else None)
    for before, node in zip(order, order[1:]):
        table[node] = max(table[node], table[before])


def _detrend(values: list[float]) -> list[float]:
    """``values`` less their straight-line fit (the unmeasured drift, e.g. the water's swing)."""
    n = len(values)
    if n < 3:
        return list(values)
    mx, my = (n - 1) / 2, sum(values) / n
    den = sum((i - mx) ** 2 for i in range(n))
    slope = sum((i - mx) * (v - my) for i, v in enumerate(values)) / den
    return [v - my - slope * (i - mx) for i, v in enumerate(values)]


def _solve(a: list[list[float]], b: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting for a small system; None if singular."""
    n = len(b)
    m = [list(row) + [value] for row, value in zip(a, b)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-12:
            return None
        m[col], m[pivot] = m[pivot], m[col]
        for r in range(col + 1, n):
            f = m[r][col] / m[col][col]
            for c in range(col, n + 1):
                m[r][c] -= f * m[col][c]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (m[r][n] - sum(m[r][c] * x[c] for c in range(r + 1, n))) / m[r][r]
    return x


class CoilModel:
    """Air after the coil: lift per output (scaled by fan and water), dead time, asymmetric lag, offset.

        steady = air_in + scale * lift(output delayed by the dead time) + offset
        air   -> steady with tau_up (heating) or tau_down (cooling)

    The offset (K) is a random walk in a Kalman filter on [air, offset]; once an output has
    shown, the offset is moved slowly into that output's lift (online learning). Every
    REID_EVERY_S the lag, the dead time and the fan exponent are re-fitted on the logged
    minutes and adopted only when they predict the newest (held-out) part clearly better.
    """

    VERSION = 1

    def __init__(self) -> None:
        self.lift = list(PRIOR_LIFT)
        # The Shelly's pulse band in levels and the lift at its top (see SEAT); None: whole-level nodes only.
        self.seat: tuple[float, float] | None = None
        self.seat_lift = 0.0
        self.tau_up, self.tau_down, self.dead = TAU_UP_PRIOR_S, TAU_DOWN_PRIOR_S, DEAD_PRIOR_S
        self.fan_exp = FAN_EXP_PRIOR
        self.learned_s = 0.0
        # Seconds of looks at the coil since this model began (a "Lær forfra" begins a new one), 1.14.0-beta.21.
        self.observed_s = 0.0
        self.reid_accepted = 0
        self.reid_tried = 0
        self.reid_last: dict[str, float] | None = None
        self.air_in_last: float | None = None
        self._reset_filter()
        self.outputs: deque[tuple[float, float]] = deque()
        # The changes that count for learning (see LEARN_STEADY_K): (time, output at the change).
        self.anchors: deque[tuple[float, float]] = deque()
        # The output smoothed over LEARN_SMOOTH_S and over LEARN_TIME_S, and the mean square of its wander
        # around the first (1.14.0-beta.22, see LEARN_STEADY_LEVELS); restarted at every whole step.
        self.out_fast: float | None = None
        self.out_slow: float | None = None
        self.out_noise = 0.0
        self.out_at: float | None = None
        # (time, air, output, scale, base, fan, the time the output stands for) every REID_SAMPLE_S, for the re-fit.
        self.buffer: deque[tuple] = deque()
        self.last_sample: float | None = None
        self.reid_at: float | None = None
        # Open-loop checks (due at, predicted air) and the errors seen (when, K).
        self.checks: deque[tuple[float, float]] = deque()
        self.check_errors: deque[tuple[float, float]] = deque()
        # No check is scored before this (see CHECK_START_S); the air sensor last seen (see observe); the state
        # word last judged on enough checks (afterheat_actuators.MODEL_VERDICT_MIN_CHECKS), kept over a restart.
        self.check_from: float | None = None
        self.source: str | None = None
        self.verdict: str | None = None
        self.samples = 0
        self.last_scale = 1.0

    def _reset_filter(self) -> None:
        self.sens = [0.0] * (SEAT + 1)
        self.x: float | None = None
        self.offset = 0.0
        self.p = [[1.0, 0.0], [0.0, 1.0]]
        self.updated: float | None = None

    # -------------------------------------------------------------- table
    def table(self) -> list[float]:
        """The lift per node, and with a seat its lift as entry SEAT (see SEAT)."""
        return [*self.lift, self.seat_lift] if self.seat is not None else list(self.lift)

    def _set_table(self, table: list[float]) -> None:
        self.lift = [float(v) for v in table[:LEVEL_MAX + 1]]
        if self.seat is not None and len(table) > SEAT:
            self.seat_lift = float(table[SEAT])

    def lift_at(self, output: float) -> float:
        """The lift (K at the reference) of ``output``, over the seat where there is one."""
        return interp(self.table(), output, self.seat)

    def set_seat(self, low_percent: object, high_percent: object) -> None:
        """The Shelly pulses between these openings (%): learn the line between their nodes over the seat
        (see SEAT). The lift at the new top starts where the line was. A band that fits no cell (not even from
        the node it crosses) drops the seat: the cell's line runs between its two nodes again (1.14.0-beta.22)."""
        if num(low_percent) is None or num(high_percent) is None:
            return
        seat = seat_levels(low_percent, high_percent, cross=True)
        if seat == self.seat:
            return
        if seat is None:
            LOG.info("Afterheat model: band %g-%g %% fits no cell, seat dropped", float(low_percent),
                     float(high_percent))
            self.seat = None
            self.sens[SEAT] = 0.0
            return
        before = self.lift_at(seat[1])
        LOG.info("Afterheat model: seat %g-%g %% (lift at the top %.2f K)", seat[0] * 10, seat[1] * 10, before)
        self.seat = seat
        whole = math.floor(seat[0])
        self.seat_lift = clamp(before, self.lift[whole], self.lift[whole + 1])
        self.sens[SEAT] = 0.0

    # -------------------------------------------------------------- inputs
    def scale(self, fan: float | None, water: float | None, air_in: float | None) -> float:
        fan = clamp(num(fan) or FAN_REF, 10.0, 100.0)
        value = (FAN_REF / fan) ** self.fan_exp
        water, air_in = num(water), num(air_in)
        if water is not None and air_in is not None and 5.0 <= water - air_in <= 80.0:
            value *= (water - air_in) / WATER_LIFT_REF
        return clamp(value, *SCALE_RANGE)

    def base(self, air_in: float | None) -> float:
        air_in = num(air_in)
        if air_in is not None and -30 < air_in < 50:
            return air_in
        return self.air_in_last if self.air_in_last is not None else 18.0

    def output_at(self, at: float) -> float:
        """The output in force at ``at`` (from the logged outputs)."""
        value = self.outputs[0][1] if self.outputs else 0.0
        for when, output in self.outputs:
            if when > at:
                break
            value = output
        return value

    # --------------------------------------------------------- filter/learn
    def pause(self) -> None:
        """The coil gets no water that moves: nothing to learn, and the filter starts again from the next
        look (as after a gap), so the air's fall and rise around the stop are never taken for the valve's."""
        self.x = None

    def observe(self, now: float, air: float, output: float, fan: float | None, water: float | None,
                air_in: float | None, lag: float = 0.0, source: str | None = None) -> None:
        """One measurement (any rate): log the output, advance and correct the filter, learn.

        ``lag`` (s, 1.14.0-beta.21): the output is a mean whose middle lies this long ago (the Shelly's
        opening averaged over a pulse period, afterheat_valve): it is logged at that time (never before the
        last logged output), so the dead time stays the coil's own and not the coil's less half a period.
        ``source`` (1.14.0-beta.25): which sensor measured ``air`` ("hac1" / "onewire"); when it changes the
        filter starts again from the new reading (the two sensors differ by up to ~1.5 K: the step is no
        heat) and the next CHECK_START_S are not scored."""
        if num(air) is None or num(output) is None:
            return
        if isinstance(source, str):
            if self.source is not None and source != self.source and self.x is not None:
                LOG.info("Afterheat model: air sensor %s -> %s, the filter starts again", self.source, source)
                self.x = None
            self.source = source
        if num(air_in) is not None and -30 < float(air_in) < 50:
            self.air_in_last = float(air_in)
        if (self.updated is not None and now < self.updated) or (self.out_at is not None and now < self.out_at):
            while self.outputs and self.outputs[-1][0] > now:
                self.outputs.pop()
            while self.anchors and self.anchors[-1][0] > now:
                self.anchors.pop()
            while self.check_errors and self.check_errors[-1][0] > now:
                self.check_errors.pop()
            if self.out_at is not None and now < self.out_at:
                self.out_at = None
        at = now - clamp(num(lag) or 0.0, 0.0, DEAD_RANGE_S[1])
        if self.outputs:
            at = min(now, max(at, self.outputs[-1][0]))
        if self.anchors:
            at = min(now, max(at, self.anchors[-1][0]))
        if not self.outputs or self.outputs[-1][1] != output:
            self.outputs.append((at, float(output)))
        while len(self.outputs) > 2 and self.outputs[1][0] < now - 2 * DEAD_RANGE_S[1]:
            self.outputs.popleft()
        scale = self.last_scale = self.scale(fan, water, air_in)
        self._anchor(at, float(output), scale)
        if self.updated is not None and 0 < now - self.updated <= 600:
            self.observed_s += now - self.updated
        base = self.base(air_in)
        if self.x is None or self.updated is None or now - self.updated > 600 or now < self.updated:
            self._reset_filter()
            self.x = air
            self.offset = clamp(air - base - scale * self.lift_at(self.output_at(now - self.dead)),
                                -OFFSET_LIMIT_K, OFFSET_LIMIT_K)
            self.updated = now
            # The start's transient is not the model's error (see CHECK_START_S); predictions from before go.
            self.check_from = now + CHECK_START_S
            self.checks.clear()
        else:
            t = start = self.updated
            while t < now - 1e-6:
                dt = min(KF_SUBSTEP_S, now - t)
                self._predict(dt, base, scale, self.output_at(t + dt / 2 - self.dead))
                t += dt
            self.updated = now
            innovation = self._correct(air)
            self._lms(innovation, now - start)
            self._learn(now, now - start, scale)
        self._check(now, air, scale, base)
        self._log(now, air, output, scale, base, clamp(num(fan) or FAN_REF, 10.0, 100.0), at)

    def steady_band(self) -> float:
        """How far (levels) the smoothed output may move before it counts as a change (see LEARN_STEADY_LEVELS)."""
        return clamp(LEARN_NOISE_SIGMAS * math.sqrt(max(0.0, self.out_noise)), LEARN_STEADY_LEVELS, LEARN_BAND_MAX)

    def _anchor(self, now: float, output: float, scale: float) -> None:
        """Log a change of the output that counts for learning: a step of LEARN_STEP_LEVELS (every whole HAC1
        level), or the smoothed output leaving the output at the last change by ``steady_band``."""
        step = not self.anchors or abs(output - self.anchors[-1][1]) >= LEARN_STEP_LEVELS
        if step or self.out_fast is None or self.out_at is None:
            self.out_fast = self.out_slow = output
            self.out_noise = 0.0
        else:
            dt = clamp(now - self.out_at, 0.0, LEARN_TIME_S)
            fast = 1.0 - math.exp(-dt / LEARN_SMOOTH_S)
            deviation = output - self.out_fast
            if abs(deviation) <= self.steady_band():  # (a change is no wander, see LEARN_BAND_MAX)
                self.out_noise += (1.0 - math.exp(-dt / LEARN_TIME_S)) * (deviation ** 2 - self.out_noise)
            self.out_fast += fast * (output - self.out_fast)
            self.out_slow += (1.0 - math.exp(-dt / LEARN_TIME_S)) * (self.out_fast - self.out_slow)
        self.out_at = now if self.out_at is None else max(now, self.out_at)
        if not step:
            if abs(self.out_fast - self.anchors[-1][1]) < self.steady_band():
                return
            output = self.out_fast
            self.out_slow = output  # a new change: its drift is judged from here
        self.anchors.append((now, output))
        while len(self.anchors) > 2 and self.anchors[1][0] < now - 2 * DEAD_RANGE_S[1]:
            self.anchors.popleft()

    def _check(self, now: float, air: float, scale: float, base: float) -> None:
        """Score the model: the air it said CHECK_AHEAD_S ago against the air now."""
        if self.check_from is not None and self.check_from - now > CHECK_START_S:
            self.check_from = now + CHECK_START_S
        while self.checks and self.checks[0][0] <= now + 1.0:
            due, predicted = self.checks.popleft()
            if now - due <= 10.0 and (self.check_from is None or due - CHECK_AHEAD_S >= self.check_from - 1.0):
                self.check_errors.append((now, air - predicted))
        while self.check_errors and now - self.check_errors[0][0] > CHECK_MEMORY_S:
            self.check_errors.popleft()
        if not self.checks or now - (self.checks[-1][0] - CHECK_AHEAD_S) >= CHECK_AHEAD_S:
            if self.x is not None and (self.check_from is None or now >= self.check_from - 1.0):
                path = self.simulate(now, [self.output_at(now)], OutputSpec(period=CHECK_AHEAD_S, apply_delay_s=0.0),
                                     scale, base, step_s=15.0)
                self.checks.append((now + CHECK_AHEAD_S, path[-1]))

    def floor_margin(self) -> float:
        """K added to the soft floor for the model's own uncertainty (see FLOOR_MARGIN_SHARE)."""
        error = self.prediction_error()
        return clamp(FLOOR_MARGIN_SHARE * (0.4 if error is None else error), *FLOOR_MARGIN_K)

    def prediction_error(self) -> float | None:
        """Root mean square (K) of the minute-ahead predictions over the last hour."""
        if len(self.check_errors) < 5:
            return None
        return math.sqrt(sum(e * e for _t, e in self.check_errors) / len(self.check_errors))

    def _predict(self, dt: float, base: float, scale: float, shown: float) -> None:
        steady = base + scale * self.lift_at(shown) + self.offset
        tau = self.tau_up if steady >= self.x else self.tau_down
        a = math.exp(-dt / tau)
        self.x = a * self.x + (1 - a) * steady
        weight = dict(weights(shown, self.seat))
        for node in range(1, SEAT + 1):
            self.sens[node] = a * self.sens[node] + (1 - a) * scale * weight.get(node, 0.0)
        p = self.p
        # F = [[a, 1 - a], [0, 1]]
        p00 = a * a * p[0][0] + 2 * a * (1 - a) * p[0][1] + (1 - a) ** 2 * p[1][1] + KF_Q_AIR * dt
        p01 = a * p[0][1] + (1 - a) * p[1][1]
        p11 = p[1][1] + KF_Q_OFFSET * dt
        self.p = [[p00, p01], [p01, p11]]

    def _correct(self, air: float) -> float:
        p = self.p
        s = p[0][0] + KF_R
        k0, k1 = p[0][0] / s, p[0][1] / s
        innovation = air - self.x
        self.x += k0 * innovation
        self.offset = clamp(self.offset + k1 * innovation, -OFFSET_LIMIT_K, OFFSET_LIMIT_K)
        self.p = [[(1 - k0) * p[0][0], (1 - k0) * p[0][1]],
                  [(1 - k0) * p[0][1], p[1][1] - k1 * p[0][1]]]
        return innovation

    def _lms(self, innovation: float, dt: float) -> None:
        """Normalised LMS on the lift nodes the air is still feeling (also short turns)."""
        energy = sum(v * v for v in self.sens)
        if dt <= 0 or energy < 0.05:
            return
        gain = min(1.0, dt / LMS_TIME_S) * clamp(innovation, -2.0, 2.0) / (energy + 0.5)
        table, touched = self.table(), None
        for node in _order(self.seat)[1:]:
            if self.sens[node] > 0.02:
                table[node] = clamp(table[node] + gain * self.sens[node], 0.0, LIFT_MAX_K)
                touched = node if touched is None else touched
        if touched is not None:
            self._set_table(table)
            self._monotone(touched)
        self.samples += 1

    def _learn(self, now: float, dt: float, scale: float) -> None:
        """Move the offset into the lift of the output that has shown for a while."""
        shown = self.output_at(now - self.dead)
        if shown <= 0.05 or dt <= 0:
            return
        if any(now - self.dead - LEARN_AFTER_S < when <= now for when, _value in self.anchors):
            return  # the output changed lately: the offset is still the transient's
        if not self._settled(now):
            return
        # A slow drift inside the band never makes a change (``_anchor``): while the smoothed output still
        # drifts, part of the offset may be the drift's transient, so the offset goes slower into the lift (and
        # counts less as learnt time). Judged on the output against its own band (1.14.0-beta.22), not on the
        # lift: at the seat a steep table made the averaged opening's normal wander look like a drift.
        drift = 0.0
        if self.out_fast is not None and self.out_slow is not None:
            drift = abs(self.out_fast - self.out_slow) / self.steady_band()
        steady = clamp(1.0 - drift, 0.0, 1.0)
        if steady <= 0.0:
            return
        moved = steady * min(1.0, dt / LEARN_TIME_S) * self.offset
        nodes = [(node, weight) for node, weight in weights(shown, self.seat) if node >= 1 and weight > 1e-9]
        table = self.table()
        for node, weight in nodes:
            table[node] = clamp(table[node] + weight * moved / scale, 0.0, LIFT_MAX_K)
        if nodes:
            self._set_table(table)
            self._monotone(nodes[0][0])
            self.offset -= moved
            self.learned_s += steady * dt

    def _settled(self, now: float) -> bool:
        """The output in force has shown long enough (dead time + LEARN_SETTLE_TAUS lags) to be judged.

        Only then is the offset its own: a level visited a tick or two still carries the heat
        of the step before (or misses the heat of the next), and learning from it gave step 1
        the residual heat of the step-2 pulses (live 2026-11-26: ~2.1 K learned, ~0.1 K real).
        """
        changes = [(when, value) for when, value in self.anchors if when <= now - self.dead]
        if len(changes) < 2:
            return True
        (_before_at, before), (at, value) = changes[-2], changes[-1]
        tau = self.tau_up if value > before else self.tau_down
        taus = LEARN_SETTLE_TAUS
        if abs(value - before) < LEARN_STEP_LEVELS:  # a small change of a stepless output (see LEARN_RESIDUAL_K)
            moved = self.last_scale * abs(self.lift_at(value) - self.lift_at(before))
            taus = clamp(math.log(max(moved, 1e-9) / LEARN_RESIDUAL_K), 0.0, LEARN_SETTLE_TAUS)
        return now - self.dead - at >= taus * tau

    def _monotone(self, around: int) -> None:
        """Keep the table non-decreasing in output order, moving the entries on either side of ``around``."""
        table, order = self.table(), _order(self.seat)
        at = order.index(around) if around in order else 0
        for i in range(at + 1, len(order)):
            table[order[i]] = max(table[order[i]], table[order[i - 1]])
        for i in range(at - 1, 0, -1):
            table[order[i]] = min(table[order[i]], table[order[i + 1]])
        table[0] = 0.0
        self._set_table(table)

    # --------------------------------------------------------------- re-ID
    def _log(self, now: float, air: float, output: float, scale: float, base: float, fan: float = FAN_REF,
             at: float | None = None) -> None:
        if self.last_sample is not None and now < self.last_sample:
            while self.buffer and self.buffer[-1][0] > now:
                self.buffer.pop()
            self.last_sample = None
        if self.last_sample is not None and now - self.last_sample < REID_SAMPLE_S:
            return
        self.last_sample = now
        self.buffer.append((now, air, float(output), scale, base, fan, now if at is None else at))
        while self.buffer and self.buffer[0][0] < now - REID_BUFFER_S:
            self.buffer.popleft()
        if self.reid_at is None or now < self.reid_at:
            self.reid_at = now
        elif now - self.reid_at >= (REID_EVERY_YOUNG_S if self.young() else REID_EVERY_S):
            self.reid_at = now
            self.reidentify()

    def young(self) -> bool:
        """Still learning at the Shelly's seat (see REID_YOUNG_LEARNED_S): re-fits are tried sooner and on less
        buffer. HAC1 alone (no seat) keeps the hour, as before."""
        return self.seat is not None and self.learned_s < REID_YOUNG_LEARNED_S

    def _segments(self, rows: list[tuple[float, float, float, float, float, float]]) -> list[list]:
        segments, current = [], []
        for row in rows:
            if current and (row[0] - current[-1][0] > 3 * REID_SAMPLE_S or row[0] - current[0][0] > REID_SEGMENT_S):
                if len(current) >= 12:
                    segments.append(current)
                current = []
            current.append(row)
        if len(current) >= 12:
            segments.append(current)
        return segments

    def _residuals(self, segments: list[list], tau_up: float, tau_down: float, dead: float, gain: float,
                   fan_exp: float | None = None, lift: list[float] | None = None) -> list[float]:
        """Free-run residuals (K) of the model on ``segments``, each with its own offset and drift taken out.

        Each segment starts at the measured air and gets the constant offset that fits it best
        (least squares on its sensitivity, one correction): a segment starting mid-pulse is not
        at its steady state, and assuming it was gave the lift of the level it started on all
        of that transient (a 10-minute segment is only ~2 cooling lags).
        """
        lift = self.table() if lift is None else lift
        out: list[float] = []
        change = 0.0 if fan_exp is None else fan_exp - self.fan_exp
        for segment in segments:
            if change:
                # The scale each row had, with the fan's part at the trial exponent.
                segment = [(*row[:3], row[3] * (FAN_REF / row[5]) ** change, *row[4:]) for row in segment]
            if len(segment) < 4:
                continue
            residuals, sensitivity = self._free_run(segment, tau_up, tau_down, dead, gain, lift, 0.0, self.seat)
            residuals = _detrend(residuals)
            sensitivity = _detrend(sensitivity)
            energy = sum(g * g for g in sensitivity)
            offset = clamp(sum(g * r for g, r in zip(sensitivity, residuals)) / (energy + REID_OFFSET_WEIGHT * len(sensitivity)),
                           -OFFSET_LIMIT_K, OFFSET_LIMIT_K)
            if offset:
                residuals = _detrend(self._free_run(segment, tau_up, tau_down, dead, gain, lift, offset, self.seat)[0])
            out.extend(residuals)
        return out

    @staticmethod
    def _free_run(segment: list, tau_up: float, tau_down: float, dead: float, gain: float, lift: list[float],
                  offset: float, seat: tuple[float, float] | None = None) -> tuple[list[float], list[float]]:
        """The model run open loop over one segment from its measured start: residuals and d(air)/d(offset)."""
        times = [row[0] for row in segment]
        shown_at = [row[6] if len(row) > 6 else row[0] for row in segment]  # when each output was in force
        x = segment[0][1]
        g = 0.0
        residuals, sensitivity = [], []
        shown = 0
        for i in range(1, len(segment)):
            row = segment[i]
            while shown + 1 < i and shown_at[shown + 1] <= row[0] - dead:
                shown += 1  # the output logged at or before row time - dead time
            dt = row[0] - times[i - 1]
            steady = row[4] + row[3] * gain * interp(lift, segment[shown][2], seat) + offset
            tau = tau_up if steady >= x else tau_down
            a = math.exp(-dt / tau)
            x = a * x + (1 - a) * steady
            g = a * g + (1 - a)
            residuals.append(row[1] - x)
            sensitivity.append(g)
        return residuals, sensitivity

    def _rmse(self, segments: list[list], tau_up: float, tau_down: float, dead: float, gain: float,
              fan_exp: float | None = None, lift: list[float] | None = None) -> float | None:
        """Free-run error (K) of the model on ``segments`` (see _residuals)."""
        residuals = self._residuals(segments, tau_up, tau_down, dead, gain, fan_exp, lift)
        return math.sqrt(sum(r * r for r in residuals) / len(residuals)) if residuals else None

    def _visited(self, segments: list[list]) -> list[int]:
        """The lift nodes (and the seat) the logged outputs used enough to be fitted (see REID_LIFT_MIN_SHARE)."""
        weight = [0.0] * (SEAT + 1)
        total = 0
        for segment in segments:
            for row in segment:
                for node, share in weights(clamp(row[2], 0.0, float(LEVEL_MAX)), self.seat):
                    weight[node] += share
                total += 1
        return [node for node in _order(self.seat)[1:] if total and weight[node] >= REID_LIFT_MIN_SHARE * total]

    def _fit_lift(self, segments: list[list], p: dict[str, float], lift: list[float]) -> list[float]:
        """The lift of the outputs used, fitted jointly by least squares over the whole pulse train.

        The lags and the dead time are held at ``p``; Gauss-Newton on the free-run residuals
        (numerical sensitivities), a light ridge toward ``lift`` for the nodes the data barely
        sees. Online, a level visited one tick at a time never settles, and its lift took the
        heat still on its way from the step before: live 2026-11-26 step 1 was believed to lift
        ~2.1 K where the minutes said ~0.1 K, so the model expected the air to fall ~0.45 K a
        minute at step 0/1 where it fell 1-1.7 K.
        """
        nodes = self._visited(segments)
        lift = list(lift)
        if not nodes:
            return lift

        def residuals(trial: list[float]) -> list[float]:
            return self._residuals(segments, p["tau_up"], p["tau_down"], p["dead"], p["gain"], p["fan_exp"], trial)
        for _round in range(REID_LIFT_ROUNDS):
            base = residuals(lift)
            if len(base) < 3 * len(nodes):
                return lift
            columns = []
            for node in nodes:
                trial = list(lift)
                trial[node] += REID_LIFT_STEP_K
                columns.append([(b - t) / REID_LIFT_STEP_K for b, t in zip(base, residuals(trial))])
            size = len(nodes)
            normal = [[sum(a * b for a, b in zip(columns[i], columns[j])) for j in range(size)] for i in range(size)]
            right = [sum(a * r for a, r in zip(columns[i], base)) for i in range(size)]
            ridge = REID_LIFT_RIDGE * max(1e-9, max(normal[i][i] for i in range(size)))
            for i in range(size):
                normal[i][i] += ridge
            delta = _solve(normal, right)
            if delta is None:
                return lift
            for node, step in zip(nodes, delta):
                lift[node] = clamp(lift[node] + clamp(step, -REID_LIFT_MAX_STEP_K, REID_LIFT_MAX_STEP_K),
                                   0.0, LIFT_MAX_K)
            if self.seat is not None and SEAT in nodes and math.floor(self.seat[0]) + 1 not in nodes:
                # Minutes at the seat alone say nothing of the node above it: the seat stays under it rather
                # than lifting it (a steep slope across a narrow band made HAC1's next level ~5 K too hot).
                lift[SEAT] = min(lift[SEAT], lift[math.floor(self.seat[0]) + 1])
            _rising(lift, self.seat)
        return lift

    def reidentify(self) -> dict[str, float] | None:
        """Fit the lags, the dead time and the lift of the outputs used on the training minutes;
        adopt only on a clearly better holdout."""
        rows = list(self.buffer)
        if len(rows) < 2 or rows[-1][0] - rows[0][0] < (REID_MIN_YOUNG_S if self.young() else REID_MIN_S):
            return None
        changes = sum(1 for a, b in zip(rows, rows[1:]) if a[2] != b[2])
        split = rows[-1][0] - (rows[-1][0] - rows[0][0]) * REID_HOLDOUT_SHARE
        training = self._segments([row for row in rows if row[0] < split])
        holdout = self._segments([row for row in rows if row[0] >= split])
        holdout_changes = sum(1 for segment in holdout for a, b in zip(segment, segment[1:]) if a[2] != b[2])
        if changes < REID_MIN_CHANGES or not training or not holdout or holdout_changes < 1:
            return None
        self.reid_tried += 1
        start = {"tau_up": self.tau_up, "tau_down": self.tau_down, "dead": self.dead, "gain": 1.0,
                 "fan_exp": self.fan_exp}
        params = dict(start)
        ranges = {"tau_up": TAU_RANGE_S, "tau_down": TAU_RANGE_S, "dead": DEAD_RANGE_S, "gain": (0.5, 2.0),
                  "fan_exp": FAN_EXP_RANGE}
        factors = (0.7, 0.85, 1.0, 1.18, 1.4)
        # The fan's exponent is fitted on its own (see REID_FAN_STEP_PERCENT, _refit_fan), not here: the free run
        # on all minutes hardly sees it and moved it on noise.
        keys = ["tau_up", "tau_down", "dead"]
        lift = self.table()

        def fit(p: dict[str, float], segments: list[list], trial: list[float]) -> float:
            value = self._rmse(segments, p["tau_up"], p["tau_down"], p["dead"], p["gain"], p["fan_exp"], trial)
            return math.inf if value is None else value

        for _round in range(2):
            # The lift first (with the lags held), then the lags (with the lift held): the lags
            # alone made up for a wrong lift (tau down drifted up to keep a too warm step 1).
            lift = self._fit_lift(training, params, lift)
            best = fit(params, training, lift)
            for key in keys:
                for factor in factors:
                    trial = dict(params)
                    if key == "fan_exp":
                        trial[key] = clamp(params[key] + (factor - 1.0), *ranges[key])
                    else:
                        trial[key] = clamp(params[key] * factor, *ranges[key])
                    value = fit(trial, training, lift)
                    if value < best - 1e-6:
                        best, params = value, trial
        lift = self._fit_lift(training, params, lift)
        fan = self._refit_fan(rows, start)
        prior = fit(start, holdout, self.table())
        fitted = fit(params, holdout, lift)
        finite = math.isfinite(prior) and math.isfinite(fitted)
        accepted = finite and fitted <= (1 - REID_REL_GAIN) * prior and prior - fitted >= REID_ABS_GAIN_K
        partly = finite and not accepted and fitted <= (1 - REID_PARTIAL_GAIN) * prior
        self.reid_last = {"at": rows[-1][0], "prior_rmse": round(prior, 3), "fitted_rmse": round(fitted, 3),
                          "accepted": 1.0 if accepted else (0.5 if partly else 0.0),
                          **{k: round(v, 3) for k, v in params.items()},
                          **{f"lift{node}": round(lift[node], 2) for node in range(1, 4)},
                          **({"lift_seat": round(lift[SEAT], 2)} if self.seat is not None else {}),
                          **(fan or {})}
        if partly:
            share = REID_PARTIAL_SHARE
            self.tau_up *= (params["tau_up"] / self.tau_up) ** share
            self.tau_down *= (params["tau_down"] / self.tau_down) ** share
            self.dead *= (params["dead"] / self.dead) ** share
            self._set_table([old + share * (new - old) for old, new in zip(self.table(), lift)])
            LOG.info("Afterheat model moved toward a re-fit: tau up %.0f s, down %.0f s, dead time %.0f s, "
                     "fan exponent %.2f, lift 1-3 %s K (holdout %.2f -> %.2f K)", self.tau_up, self.tau_down,
                     self.dead, self.fan_exp, "/".join(f"{v:.1f}" for v in self.lift[1:4]), prior, fitted)
        if accepted:
            self.tau_up, self.tau_down, self.dead = params["tau_up"], params["tau_down"], params["dead"]
            self._set_table([clamp(value * params["gain"], 0.0, LIFT_MAX_K) for value in lift])
            self.reid_accepted += 1
            LOG.info("Afterheat model re-fitted: tau up %.0f s, down %.0f s, dead time %.0f s, fan exponent %.2f, "
                     "lift 1-3 %s K (holdout %.2f -> %.2f K)", self.tau_up, self.tau_down, self.dead, self.fan_exp,
                     "/".join(f"{v:.1f}" for v in self.lift[1:4]), prior, fitted)
        if accepted or partly:
            self._monotone(1)
        if fan is not None and fan["fan_accepted"] > 0:
            before = self.fan_exp
            share = 1.0 if fan["fan_accepted"] >= 1.0 else REID_PARTIAL_SHARE
            self.fan_exp = clamp(self.fan_exp + share * (fan["fan_exp_fit"] - self.fan_exp), *FAN_EXP_RANGE)
            LOG.info("Afterheat model: fan exponent %.2f -> %.2f (around fan changes %.2f -> %.2f K)", before,
                     self.fan_exp, fan["fan_rmse_prior"], fan["fan_rmse_fitted"])
        self.reid_last["fan_exp"] = round(self.fan_exp, 3)
        return self.reid_last

    def _fan_segments(self, rows: list[tuple]) -> list[list]:
        """The logged rows around each change of the fan (see REID_FAN_STEP_PERCENT), one segment per change."""
        changes = [b[0] for a, b in zip(rows, rows[1:])
                   if abs(b[5] - a[5]) >= REID_FAN_STEP_PERCENT and b[0] - a[0] <= 3 * REID_SAMPLE_S]
        windows: list[list[float]] = []
        for at in changes:
            if windows and at - REID_FAN_BEFORE_S <= windows[-1][1]:
                windows[-1][1] = at + REID_FAN_AFTER_S  # (a change close after another: one window)
            else:
                windows.append([at - REID_FAN_BEFORE_S, at + REID_FAN_AFTER_S])
        segments = []
        for start, end in windows:
            segments.extend(self._segments([row for row in rows if start <= row[0] <= end]))
        return segments if len(changes) >= REID_FAN_MIN_CHANGES else []

    def _refit_fan(self, rows: list[tuple], params: dict[str, float]) -> dict[str, float] | None:
        """The fan's exponent that predicts the minutes around fan changes best, the rest held as in use.

        Returns the trial (fan_exp_fit, fan_rmse_prior / fan_rmse_fitted on those minutes, fan_accepted 1 / 0.5 /
        0 as in ``reidentify``) or None without enough fan changes in the buffer."""
        segments = self._fan_segments(rows)
        if not segments:
            return None
        table = self.table()

        def rmse(value: float) -> float:
            result = self._rmse(segments, params["tau_up"], params["tau_down"], params["dead"], 1.0, value, table)
            return math.inf if result is None else result

        low, high = FAN_EXP_RANGE
        grid = [round(low + i * REID_FAN_GRID, 3) for i in range(int(round((high - low) / REID_FAN_GRID)) + 1)]
        best = min(grid, key=rmse)
        for value in (best - REID_FAN_GRID / 2, best + REID_FAN_GRID / 2):
            value = clamp(value, low, high)
            if rmse(value) < rmse(best) - 1e-6:
                best = value
        prior, fitted = rmse(self.fan_exp), rmse(best)
        if not (math.isfinite(prior) and math.isfinite(fitted)):
            return None
        accepted = fitted <= (1 - REID_REL_GAIN) * prior and prior - fitted >= REID_ABS_GAIN_K
        partly = not accepted and fitted <= (1 - REID_PARTIAL_GAIN) * prior
        return {"fan_exp_fit": round(best, 3), "fan_rmse_prior": round(prior, 3), "fan_rmse_fitted": round(fitted, 3),
                "fan_accepted": 1.0 if accepted else (0.5 if partly else 0.0),
                "fan_segments": float(len(segments))}

    # ----------------------------------------------------------- prediction
    def steady(self, output: float, scale: float, base: float) -> float:
        return base + scale * self.lift_at(output) + self.offset

    def simulate(self, now: float, plan: list[float], spec: OutputSpec, scale: float, base: float,
                 step_s: float = 20.0) -> list[float]:
        """Air every ``step_s`` over the plan (one output per decision period, the first applied
        ``spec.apply_delay_s`` from now), from the filter's state; the dead time from the logged outputs."""
        x = self.x if self.x is not None else base
        horizon = len(plan) * spec.period
        out: list[float] = []
        t = 0.0
        while t < horizon - 1e-6:
            dt = min(step_s, horizon - t)
            at = t + dt / 2 - self.dead
            if at < spec.apply_delay_s:
                output = self.output_at(now + at)
            else:
                output = plan[min(len(plan) - 1, int((at - spec.apply_delay_s) // spec.period))]
            steady = base + scale * self.lift_at(output) + self.offset
            tau = self.tau_up if steady >= x else self.tau_down
            x += (steady - x) * (1 - math.exp(-dt / tau))
            t += dt
            out.append(x)
        return out

    def output_for(self, air: float, scale: float, base: float) -> float:
        """The output that settles the air at ``air`` (with the current offset)."""
        return inverse(self.table(), max(0.0, (air - base - self.offset) / scale), self.seat)

    def step_k(self, output: float, scale: float) -> float:
        """Kelvin one level unit around ``output`` gives now (the larger neighbour step)."""
        lower = int(clamp(math.floor(output), 0, LEVEL_MAX - 1))
        up = self.lift[lower + 1] - self.lift[lower]
        down = self.lift[lower] - self.lift[lower - 1] if lower >= 1 else up
        return max(0.2, scale * max(up, down if output == lower else up))

    # ----------------------------------------------------------- persistence
    def to_dict(self) -> dict[str, object]:
        return {"version": self.VERSION, "lift": [round(v, 4) for v in self.lift], "tau_up": round(self.tau_up, 2),
                "tau_down": round(self.tau_down, 2), "dead": round(self.dead, 2),
                "fan_exp": round(self.fan_exp, 3), "learned_s": round(self.learned_s),
                "observed_s": round(self.observed_s),
                "reid_accepted": self.reid_accepted, "reid_tried": self.reid_tried,
                "offset": round(self.offset, 3), "air_in": self.air_in_last, "samples": self.samples,
                "reid_last": self.reid_last, "lift_fit": True,
                # The minute-ahead checks of the last hour and the state word on them (1.14.0-beta.25).
                "checks": [[round(t, 1), round(e, 3)] for t, e in list(self.check_errors)[-CHECK_SAVE_MAX:]],
                "verdict": self.verdict,
                "seat": ([self.seat[0], self.seat[1], round(self.seat_lift, 4)] if self.seat is not None else None)}

    @classmethod
    def from_dict(cls, data: object) -> "CoilModel":
        """A model from saved data; anything odd gives the prior (never a broken model)."""
        model = cls()
        if not isinstance(data, dict) or data.get("version") != cls.VERSION:
            return model
        lift = data.get("lift")
        values = [num(v) for v in lift] if isinstance(lift, list) and len(lift) == LEVEL_MAX + 1 else None
        taus = [num(data.get(key)) for key in ("tau_up", "tau_down", "dead")]
        if values is None or any(v is None or not 0 <= v <= LIFT_MAX_K for v in values) or any(v is None for v in taus):
            return model
        if any(b < a - 1e-6 for a, b in zip(values, values[1:])):
            return model
        model.lift = [0.0, *values[1:]]
        if not data.get("lift_fit"):
            # Learned before the lift was fitted over the pulse train (1.13.0-beta.20): the low
            # steps took the heat of the step before (live 2026-11-26: step 1 ~2.1 K, ~0.1 K
            # real). Those start again from the prior; the re-fit takes them on.
            model.lift[1] = min(model.lift[1], PRIOR_LIFT[1])
        seat = data.get("seat")
        if isinstance(seat, list) and len(seat) == 3 and all(num(v) is not None for v in seat):
            levels = seat_levels(10.0 * float(seat[0]), 10.0 * float(seat[1]))
            if levels is not None:
                whole = math.floor(levels[0])
                model.seat = levels
                model.seat_lift = clamp(float(seat[2]), model.lift[whole], model.lift[whole + 1])
        model.tau_up = clamp(taus[0], *TAU_RANGE_S)
        model.tau_down = clamp(taus[1], *TAU_RANGE_S)
        model.dead = clamp(taus[2], *DEAD_RANGE_S)
        fan_exp = num(data.get("fan_exp"))
        model.fan_exp = FAN_EXP_PRIOR if fan_exp is None else clamp(fan_exp, *FAN_EXP_RANGE)
        model.learned_s = max(0.0, num(data.get("learned_s")) or 0.0)
        model.observed_s = max(0.0, num(data.get("observed_s")) or 0.0)
        model.reid_accepted = int(num(data.get("reid_accepted")) or 0)
        model.reid_tried = int(num(data.get("reid_tried")) or 0)
        model.offset = clamp(num(data.get("offset")) or 0.0, -OFFSET_LIMIT_K, OFFSET_LIMIT_K)
        model.samples = int(num(data.get("samples")) or 0)
        last = data.get("reid_last")
        if isinstance(last, dict) and all(num(v) is not None for v in last.values()):
            model.reid_last = {str(k): float(v) for k, v in last.items()}
        air_in = num(data.get("air_in"))
        model.air_in_last = air_in if air_in is not None and -30 < air_in < 50 else None
        checks = data.get("checks")
        if isinstance(checks, list):
            for item in checks[-CHECK_SAVE_MAX:]:
                if (isinstance(item, (list, tuple)) and len(item) == 2 and num(item[0]) is not None
                        and num(item[1]) is not None and abs(float(item[1])) < 50):
                    model.check_errors.append((float(item[0]), float(item[1])))
        verdict = data.get("verdict")
        model.verdict = verdict if verdict in ("ready", "uncertain") else None
        return model


# ----------------------------------------------------------------- safety layer
@dataclass
class SafetyFacts:
    """What the actuator knows about the frost lock right now (see SafetyLayer.apply)."""
    # Under the frost lock the air is (or settles) too close to the frost floor: more heat now.
    frost_raise: bool = False
    # Under the frost lock a lower output would settle too close to the frost floor.
    frost_no_lower: bool = False


@dataclass
class SafetyResult:
    output: float
    override: int = OVERRIDE_NONE

    @property
    def text(self) -> str | None:
        return OVERRIDE_TEXT.get(self.override)


@dataclass
class SafetyLayer:
    """The last word on every algorithm's output; no algorithm can go around it.

    In order (a later rule wins): output limits and the move limit, the ping-pong guard,
    the rate limit, then the floor (air under the soft floor, or by the model on its way
    under the hard floor: more heat, never less; no lower output that dips under the soft
    floor) and the frost lock (more heat when the air nears the frost floor, never a lower
    output that settles there).
    """
    changes: deque = field(default_factory=deque)
    last_output: float | None = None
    last_raise_at: float | None = None
    hold_output: float | None = None
    hold_until: float | None = None
    overrides: deque = field(default_factory=deque)
    # The ping-pong note in the log (1.14.0-beta.25): at most once per PINGPONG_LOG_EVERY_S, with the count.
    pingpong_logged_at: float | None = None
    pingpong_unlogged: int = 0

    def reset(self) -> None:
        self.changes.clear()
        self.last_output = None
        self.last_raise_at = None
        self.hold_output = self.hold_until = None

    def observe(self, now: float, output: float, period: float, air: float | None = None,
                target: float | None = None, warm_bias: float = WARM_BIAS_K) -> None:
        """The actuator's real output (also changes nobody asked for); starts the ping-pong guard."""
        previous = self.last_output
        self.last_output = output
        if previous is None or output == previous:
            return
        direction = 1 if output > previous else -1
        if direction > 0:
            self.last_raise_at = now
        self.changes.append((now, direction))
        while self.changes and now - self.changes[0][0] > RATE_WINDOW_S:
            self.changes.popleft()
        recent = list(self.changes)[-PINGPONG_CHANGES:]
        if len(recent) < PINGPONG_CHANGES or (self.hold_until is not None and now < self.hold_until):
            return
        consecutive = all(b[0] - a[0] <= 1.5 * period for a, b in zip(recent, recent[1:]))
        alternating = all(a[1] == -b[1] for a, b in zip(recent, recent[1:]))
        if consecutive and alternating:
            warm = air is not None and target is not None and air - target > warm_bias
            self.hold_output = min(output, previous) if warm else max(output, previous)
            self.hold_until = now + PINGPONG_HOLD_TICKS * period
            self.pingpong_unlogged += 1
            if self.pingpong_logged_at is None or not 0 <= now - self.pingpong_logged_at < PINGPONG_LOG_EVERY_S:
                LOG.info("Afterheat safety: output went back and forth every tick %d time(s) since the last note; "
                         "now %.2f kept for %d ticks", self.pingpong_unlogged, self.hold_output, PINGPONG_HOLD_TICKS)
                self.pingpong_logged_at, self.pingpong_unlogged = now, 0

    def recent_changes(self, now: float) -> int:
        while self.changes and now - self.changes[0][0] > RATE_WINDOW_S:
            self.changes.popleft()
        return len(self.changes)

    def apply(self, view: ControlView, wanted: float, facts: SafetyFacts | None = None) -> SafetyResult:
        facts = facts or SafetyFacts()
        spec, current, now = view.spec, view.output, view.now
        override = OVERRIDE_NONE
        value = num(wanted)
        if value is None:
            value, override = current, OVERRIDE_FAULT
        bounded = clamp(value, view.low, view.high)
        if bounded != value:
            override = override or OVERRIDE_LIMIT
        out = spec.limit(bounded, current, view.low, view.high)
        if out != spec.snap(bounded) and override == OVERRIDE_NONE:
            override = OVERRIDE_MOVE
        if current < view.low or current > view.high:
            # Outside the allowed range now: straight back in (one move at a time).
            out = spec.limit(clamp(current, view.low, view.high), current, view.low, view.high)
            return self._result(now, SafetyResult(out, OVERRIDE_LIMIT))
        if self.hold_until is not None and now >= self.hold_until:
            self.hold_output = self.hold_until = None
        if self.hold_output is not None and view.low <= self.hold_output <= view.high and out != current:
            # The guard stops moves; it never makes one of its own against an output being kept
            # (that move was itself a one-tick visit: live 2026-11-25 it forced step 2 -> 1 while
            # the MPC kept step 2, and HAC1's next step started it all over again).
            keep = spec.limit(self.hold_output, current, view.low, view.high)
            if keep != out:
                out, override = keep, OVERRIDE_PINGPONG
        soft = view.target - view.soft_floor_k
        hard = min(soft, view.target - view.hard_floor_k)
        model = view.model
        # The model's predictions are only so good: the hard floor is judged with its recent error as a margin.
        margin = model.floor_margin()
        raise_pending = self._raise_pending(view, margin)
        # The measured fall alone (whatever the model says), unless heat is already on its way:
        # live 2026-11-26 the model expected ~0.45 K a minute at step 0/1 where the air fell
        # 1-1.7 K, and the air went to 20.6-20.8 C three times with a hard floor at 21.2 C.
        falls_soft = not raise_pending and self._falls_below(view, soft, min(out, current))
        if out != current and self.recent_changes(now) >= RATE_LIMIT_CHANGES and not (
                (out > current and (view.air < view.target or falls_soft or self._heading_below(view, soft)))
                or (out < current and self._warm_ahead(view, view.target + RATE_WARM_K))):
            # Too many changes lately: only a change toward the target (cold, or on its way under
            # the soft floor a decision later, by the model or the measured fall: up; clearly
            # warm: down). Live 2026-11-26 the rate limit held step 0 at 22.0-22.2 C with the air
            # falling ~1 K a minute (the model saw no danger), and the air went on to 20.6 C.
            out, override = current, OVERRIDE_RATE
        # The floor: air below the soft floor, or (by the model or the measured fall) within a
        # decision of the hard floor, gets more heat, never less; a raise already on its way is
        # given time to show first. Between the two floors the algorithm decides (the MPC's cost
        # is steep there): with the raise at the soft floor plus the margin, the A/B 2026-11-26
        # had its lowest air at 21.6 C and a mean +1.65 K over the target.
        cold = (view.air < soft or self._heading_below(view, hard + margin, hard)
                or (not raise_pending and self._falls_below(view, hard + margin)))
        if cold and current < view.high:
            # A raise on its way (raise_pending) may already be ended (a pulse) when, by the
            # model, the lower output (even raised back a decision later) makes the dip no
            # deeper than keeping it: the trough comes before the change can reach the air.
            # Live 2026-11-26 step 2 was kept a second tick for an air that was only still
            # low from the dead time, and went on to 26 C.
            if out < current and not (raise_pending and self._lower_deepens(view, out) <= LOWER_DEEPENS_K):
                out, override = current, OVERRIDE_FLOOR
            if out == current and not raise_pending:
                out = spec.limit(self._raise(view), current, view.low, view.high)
                override = OVERRIDE_FLOOR if out != current else override
        elif out < current and (falls_soft or self._lower_dips(view, out, soft)):
            out, override = current, OVERRIDE_FLOOR
        if facts.frost_raise and current < view.high and out <= current:
            out, override = spec.limit(current + max(spec.resolution, 1.0), current, view.low, view.high), OVERRIDE_FROST
        elif facts.frost_no_lower and out < current:
            out, override = current, OVERRIDE_FROST
        return self._result(now, SafetyResult(spec.snap(out), override))

    def _raise_pending(self, view: ControlView, margin: float) -> bool:
        """A raise on its way that is given time to show (dead time and half a lag).

        By the model only when the output now in force settles clearly above the target:
        live 2026-11-26 the air was still under the floor the tick after step 1 -> 2 (dead
        time), the floor added step 3 on top and the air went on to 26-28.6 C. A raise that
        settles too low (step 0 -> 1 on a coil where step 1 barely heats) gets the next step
        at once. (Without a warm offset: mid pulse train the offset is mostly a transient's,
        and it made step 1 look like it settles warm enough.)
        """
        model = view.model
        if self.last_raise_at is None or view.now - self.last_raise_at >= (
                model.dead + 0.5 * model.tau_up + view.spec.apply_delay_s):
            return False
        if model.x is None:
            return True
        scale = model.scale(view.fan, view.water, view.air_in)
        return (model.steady(view.output, scale, model.base(view.air_in)) - max(0.0, model.offset)
                >= view.target + margin)

    def lower_blocked(self, view: ControlView) -> bool:
        """A step down now is one the floor would not allow by the measured fall (for HAC1's hold setpoint)."""
        return (not self._raise_pending(view, view.model.floor_margin()) and view.output > view.low
                and self._falls_below(view, view.target - view.soft_floor_k,
                                      view.spec.limit(view.output - view.spec.resolution, view.output,
                                                      view.low, view.high)))

    def _result(self, now: float, result: SafetyResult) -> SafetyResult:
        if result.override != OVERRIDE_NONE:
            self.overrides.append(now)
        while self.overrides and now - self.overrides[0] > 3600:
            self.overrides.popleft()
        return result

    @staticmethod
    def _heading_below(view: ControlView, floor: float, trend_floor: float | None = None) -> bool:
        """Waiting one more decision to raise would let the air fall below ``floor``.

        By the model: the air with the output kept one decision and raised after it (the
        dead time and the lag make the air go on falling for a while after any raise). Also
        by the measured fall, whatever the model says: the slope now, slowing down with the
        cooling lag, for a decision and the dead time. (Sim on the live coil 2026-11-26: the
        model expected ~0.45 K a minute where the air fell ~0.95, and the troughs came ~0.4 K
        under the plan.) Without a model state, by the measured trend a decision ahead.
        """
        model = view.model
        if model.x is not None:
            scale = model.scale(view.fan, view.water, view.air_in)
            raised = view.spec.limit(SafetyLayer._raise(view), view.output, view.low, view.high)
            if raised <= view.output:
                return False
            # Raised as fast as the actuator can after it (one HAC1 level a tick): from step 0 the
            # first raise (to a step 1 that may barely heat) is not the last one.
            plan = [view.output, raised]
            for _tick in range(2):
                plan.append(view.spec.limit(SafetyLayer._raise(replace(view, output=plan[-1])), plan[-1],
                                            view.low, view.high))
            path = model.simulate(view.now, plan, view.spec, scale, model.base(view.air_in))
            if min(path) < floor:
                return True
            if view.trend is None or view.trend >= 0:
                return False
            ahead = view.spec.period + view.spec.apply_delay_s + model.dead
            tau = max(1.0, model.tau_down)
            return view.air + view.trend * tau * (1.0 - math.exp(-ahead / tau)) < (
                floor if trend_floor is None else trend_floor)
        if view.trend is not None:
            return view.air + view.trend * view.spec.period < floor
        return False

    @staticmethod
    def _falls_below(view: ControlView, floor: float, output: float | None = None) -> bool:
        """The measured fall alone, kept up for the time a raise needs to reach the air, takes
        the air below ``floor``: until the decision applies, the ticks up from ``output`` (the
        output now by default) to the first output that settles above ``floor``, and the dead time.

        No model in the fall: the measured slope of the last ~30 s, slowing down as the air
        nears the measured air before the coil (a first-order cooling with the lag the slope
        itself shows), or a straight line when that air is not known. Live 2026-11-26 the air
        fell ~1 K a minute at 22 C with ~17.8 C before the coil: ~250 s, 20.3 C two minutes on.
        Only the count of ticks takes the lift per output (from step 0 the raise to step 1,
        which barely heats on the RLV-2 coil, is not the one that stops the fall).
        """
        if view.trend is None or view.trend >= 0:
            return False
        spec = view.spec
        output = view.output if output is None else output
        ahead = spec.apply_delay_s + SafetyLayer._ticks_to_heat(view, output, floor) * spec.period + view.model.dead
        air_in = num(view.air_in)
        if air_in is not None and -30 < air_in < 50 and view.air - air_in > 0.5:
            tau = (view.air - air_in) / -view.trend
            return air_in + (view.air - air_in) * math.exp(-ahead / tau) < floor
        return view.air + view.trend * ahead < floor

    @staticmethod
    def _ticks_to_heat(view: ControlView, output: float, floor: float) -> int:
        """Decisions from ``output`` up to the first output that by the lift (no offset) settles above ``floor``."""
        spec, model = view.spec, view.model
        scale = model.scale(view.fan, view.water, view.air_in)
        base = model.base(view.air_in)
        ticks, level = 1, spec.limit(output + spec.max_move, output, view.low, view.high)
        while ticks < 3 and level < view.high and base + scale * interp(model.lift, level) < floor:
            level = spec.limit(level + spec.max_move, level, view.low, view.high)
            ticks += 1
        return ticks

    @staticmethod
    def _warm_ahead(view: ControlView, above: float) -> bool:
        """The air is, or with the output kept will be within RATE_AHEAD_TICKS decisions, above ``above``.

        By the model, so a pulse up can still be ended while its heat is on its way: live
        2026-11-26 the rate limit kept step 2 a second tick with the air still at the target
        (dead time), and the air went on to 26-27 C.
        """
        if view.air > above:
            return True
        model = view.model
        if model.x is None:
            return False
        scale = model.scale(view.fan, view.water, view.air_in)
        path = model.simulate(view.now, [view.output] * RATE_AHEAD_TICKS, view.spec, scale, model.base(view.air_in))
        return bool(path) and max(path) > above

    @staticmethod
    def _lower_deepens(view: ControlView, lower: float) -> float:
        """K the lowest air comes lower by lowering to ``lower`` now (raised back a decision later) than by keeping."""
        model = view.model
        if model.x is None:
            return math.inf
        scale = model.scale(view.fan, view.water, view.air_in)
        base = model.base(view.air_in)
        kept = model.simulate(view.now, [view.output] * 5, view.spec, scale, base)
        lowered = model.simulate(view.now, [lower] + [view.output] * 4, view.spec, scale, base)
        if not kept or not lowered:
            return math.inf
        return min(kept) - min(lowered)

    @staticmethod
    def _lower_dips(view: ControlView, lower: float, floor: float) -> bool:
        """Lowering to ``lower`` now, even if raised back a decision later, lets the air fall below ``floor``."""
        model = view.model
        if model.x is None:
            return False
        scale = model.scale(view.fan, view.water, view.air_in)
        path = model.simulate(view.now, [lower, view.output, view.output, view.output, view.output], view.spec,
                              scale, model.base(view.air_in))
        return min(path) < floor

    @staticmethod
    def _raise(view: ControlView) -> float:
        """How much more output: one step for HAC1; for a stepless valve enough to settle at the target."""
        spec, current = view.spec, view.output
        if spec.discrete:
            return current + spec.resolution
        scale = view.model.scale(view.fan, view.water, view.air_in)
        need = view.model.output_for(view.target, scale, view.model.base(view.air_in))
        return max(current + 0.5, need)


__all__ = [
    "ALGORITHMS", "ALGORITHM_DEFAULT", "ALGORITHM_CODES", "ALGORITHM_LABELS", "ALGORITHM_HELP",
    "OutputSpec", "HAC1_SPEC", "DIRECT_SPEC", "ControlView", "Decision", "CoilModel", "SafetyLayer",
    "SafetyFacts", "SafetyResult", "OVERRIDE_TEXT", "interp", "inverse", "SOFT_FLOOR_DEFAULT_K",
    "HARD_FLOOR_DEFAULT_K", "SOFT_FLOOR_RANGE_K", "HARD_FLOOR_RANGE_K", "WARM_BIAS_K", "WARM_BIAS_RANGE_K",
]
