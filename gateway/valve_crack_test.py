"""The owner's measurement of where the afterheat valve starts to pass water (1.14.0-beta.19). Pure logic (no I/O).

The valve's motor is fast (live 2026-12-10: about 30 s from closed to fully open, 0.3 s per %), so what
matters for the short pulses is the opening point: the opening where water starts to flow (the plug
leaves its seat), and how much warmer the air gets per % above it. The measurement finds both:

1. hold `low` until the air after the coil is steady (slope under SETTLE_SLOPE_K_PER_MIN over
   SETTLE_WINDOW_S, at most SETTLE_MAX_S); the mean over BASELINE_S is the baseline;
2. hold steady, continuous openings `low` + 1, `low` + 2, ... up to `high`. The coil answers late (a dead
   time, then a lag: the coil model's dead/tau_up, the prior 60 s / 110 s before it has learnt), so a step
   is judged only on the air after its dead time: it is held at least dead + tau (and dead +
   STEP_WINDOW_S), at most dead + STEP_MAX_TAUS x tau (STEP_MAX_S at most), and ends once the rest still
   to come is small. The step's rise is its end value: the line's value at the middle of the last
   STEP_WINDOW_S plus slope x tau (a first-order lag ends there; older steps' tails included), minus
   the baseline;
   the air is measured against the air before the coil (when it is known, smoothed over INLET_TAU_S):
   a drifting inlet (outdoor air, the heat exchanger) cancels; a change of the fan stops the measurement
   (the supervisor: the gain holds for one fan speed);
3. it ends early when a step gives STOP_RISE_K (enough to see the gain), when the air comes
   FINISH_OVER_TARGET_K above the target (before the supervisor's hot abort), or when the time left
   would not fit another step;
4. ``fit_crack``: the opening point is where the rise-vs-opening line of the first clearly rising steps
   (over CRACK_RISE_K) crosses the baseline, kept between the last silent step and the first rising
   one; the gain (K per % above it) is that line's slope. From them a suggestion: the opening point,
   and a pulse pair (`low` one below the opening point, `high` the first opening that gives about
   PULSE_RISE_K). Nothing is applied by itself.

The coil's return water (1-Wire role water_return, 1.14.0-beta.20) is a second, faster sign of flow: it
warms within seconds of water passing the seat, long before the air after the coil has answered. Each
step notes the return's rise over its own baseline (``return_k``, the mean over the step's last
STEP_MEAN_S); ``fit_crack`` keeps the opening point between the last step without and the first step
with a clear return rise (RETURN_FLOW_K) when the air agrees within a step, and then trusts the
result one level more. The return alone (the air did not rise) gives the opening point, but no pulse pair.

The supervisor (afterheat_valve.ValveSupervisor) decides when the measurement may start and when it
must stop (frost, too warm air, a stale sensor, a handback ...); this module runs the sequence.
"""
from __future__ import annotations

import math
from collections import deque

SETTLE_WINDOW_S = 60.0          # steady at `low`: the air's slope over this long ...
SETTLE_SLOPE_K_PER_MIN = 0.05   # ... is under this
SETTLE_MAX_S = 300.0            # never wait longer than this for a steady air
BASELINE_S = 30.0               # the baseline: the mean air over this long before the first step
DEAD_DEFAULT_S = 60.0           # the coil's dead time and lag when the model gives none (its prior,
TAU_DEFAULT_S = 110.0           # afterheat_control DEAD_PRIOR_S / TAU_UP_PRIOR_S)
DEAD_RANGE_S = (10.0, 120.0)    # the model's values are kept inside these
TAU_RANGE_S = (20.0, 200.0)
STEP_WINDOW_S = 60.0            # a step's slope: over its last this long (only air after the dead time)
STEP_EXTRA_K = 0.25             # a step ends once the rise still to come (slope x tau) is under this ...
STEP_MAX_TAUS = 2.5             # ... at most dead + this many tau ...
STEP_MAX_S = 360.0              # ... and never longer than this
STEP_MEAN_S = 15.0              # a step cut short (too warm): the mean over its last this long
INLET_TAU_S = 120.0             # the air before the coil, smoothed (a slow drift; its 0.1 K steps hidden)
FAN_CHANGE_PERCENT = 5.0        # the fan moving more than this stops the measurement (the supervisor)
CRACK_RISE_K = 0.3              # a step clearly passes water: its rise is over this
STOP_RISE_K = 4.0               # a step this much above the baseline is enough: no higher steps
PULSE_RISE_K = 3.5              # the suggested `high` gives about this much (3-4 K at the fan now)
FINISH_OVER_TARGET_K = 2.0      # the air this far above the target ends the steps (with a result)
TOTAL_MAX_S = 1800.0            # the whole measurement at most this long
START_OVER_TARGET_K = 1.0       # starts only with the air at most this far above the target
ABORT_OVER_TARGET_K = 2.5       # stops at once (no result) when the air gets this far above the target
SOURCE_GAP_S = 20.0             # the own sensor may be missing (a late 1-Wire round) this long
RETURN_FLOW_K = 1.0            # the return water this much over its baseline: water passes the seat
PULSE_LOW_RANGE = (1, 30)       # the settings' limits for the suggested pair
PULSE_HIGH_RANGE = (2, 40)

IDLE, RUNNING, DONE, ABORTED, REFUSED = "idle", "running", "done", "aborted", "refused"
PHASE_WORDS = {"settle": "venter på rolig luft", "step": "venter på at luften falder til ro"}
CONFIDENCE_WORDS = {"high": "høj", "medium": "middel", "low": "lav"}


def _line(samples) -> tuple[float, float] | None:
    """The least-squares line through (time, value, ...): (the mean value, the slope in K/s), None with too
    few samples. The line passes through the mean at the window's middle."""
    if len(samples) < 3:
        return None
    n = len(samples)
    mt = sum(r[0] for r in samples) / n
    my = sum(r[1] for r in samples) / n
    var = sum((r[0] - mt) ** 2 for r in samples)
    if var <= 0:
        return None
    return my, sum((r[0] - mt) * (r[1] - my) for r in samples) / var


def _slope_per_min(samples) -> float | None:
    """The least-squares slope of (time, value, ...) in K/min, None with too few samples."""
    line = _line(samples)
    return None if line is None else 60.0 * line[1]


def _d(value: float, digits: int = 1) -> str:
    """Danish decimal comma."""
    return f"{value:.{digits}f}".replace(".", ",")


def _none(text: str, **extra: object) -> dict[str, object]:
    result: dict[str, object] = {"crack_percent": None, "gain_k_per_percent": None, "pulse_low_percent": None,
                                 "pulse_high_percent": None, "confidence": "low",
                                 "confidence_text": CONFIDENCE_WORDS["low"], "text": text}
    result.update(extra)
    return result


def fit_crack(results: list[dict], low: float, high: float, settled: bool = True) -> dict[str, object]:
    """The suggestion from the steps' results [{"percent", "rise_k", "settled", "full"}] (in rising order).

    The opening point: the x-intercept of the line through the first two clearly rising steps (one
    rising step: through it and the last silent one), kept between the last silent step and the first
    rising one. The gain: that line's slope (K per % above the opening point). A step cut short (the
    air too warm: ``full`` False) only shows that water flows there; it never sets the gain.
    """
    rows = [r for r in results if r.get("percent") is not None and r.get("rise_k") is not None]
    steps = [(float(r["percent"]), float(r["rise_k"])) for r in rows]
    full = [r.get("full", True) is not False for r in rows]
    if not steps:
        return _none("Ingen af trinnene blev målt færdig. Prøv igen.")
    rising = [(x, y) for x, y in steps if y > CRACK_RISE_K]
    returns = [(float(r["percent"]), r.get("return_k")) for r in rows]
    by_return = [x for x, k in returns if isinstance(k, (int, float)) and k >= RETURN_FLOW_K]
    return_known = any(isinstance(k, (int, float)) for _x, k in returns)
    if not rising and by_return:
        x_r = by_return[0]
        before = [x for x, _k in returns if x < x_r]
        crack_r = round(max(x_r - 0.5, before[-1] if before else float(low)), 1)
        return _none(f"Returvandet blev varmere fra {_d(x_r, 0)} % (vandet begynder at løbe ved ca. "
                     f"{_d(crack_r)} %), men luften blev ikke varmere nok til et forslag til varmestød. "
                     f"Sæt \"Åben under varmestød\" højere og prøv igen.", crack_percent=crack_r)
    if not rising:
        top = max(x for x, _ in steps)
        return _none(f"Vandet begyndte ikke at løbe op til {_d(top, 0)} %: luften blev ikke varmere. "
                     f"Sæt \"Åben under varmestød\" højere og prøv igen.")
    first = steps.index(rising[0])
    silent = steps[first - 1] if first > 0 else None
    x1, y1 = rising[0]
    second = (steps[first + 1] if first + 1 < len(steps) and steps[first + 1][1] > CRACK_RISE_K
              and full[first] and full[first + 1] else None)
    if second is not None and second[0] > x1:
        gain = (second[1] - y1) / (second[0] - x1)
        line_from = "two"
    elif silent is not None and x1 > silent[0]:
        gain = (y1 - max(0.0, silent[1])) / (x1 - silent[0])
        line_from = "silent"
    else:
        gain = None
        line_from = "one"
    if gain is not None and gain > 1e-6:
        crack = x1 - y1 / gain
    else:
        gain, crack = None, None
    lo_bound = silent[0] if silent is not None else float(low)
    if crack is None:
        crack = lo_bound if silent is not None else x1 - 0.5
    crack = min(max(crack, lo_bound), x1)
    # The return water: water passes from its first clear rise, and not at the step before it. It is the
    # faster sign, so it narrows the point only when it rose at the air's first rise or one step before
    # (a return rising after the air contradicts nothing the air showed, and confirms nothing either).
    agree = False
    if by_return:
        x_r = by_return[0]
        index_r = next(i for i, (x, _y) in enumerate(steps) if x == x_r)
        if first - 1 <= index_r <= first:
            agree = True
            lo_r = steps[index_r - 1][0] if index_r > 0 else float(low)
            crack = min(max(crack, lo_r), x_r)
    if gain is None or gain <= 0:
        gain = y1 / max(0.5, x1 - crack)
    # The suggested pair: `low` one under the opening point, `high` the first opening giving ~PULSE_RISE_K.
    pulse_low = int(min(max(math.floor(crack) - 1, PULSE_LOW_RANGE[0]), PULSE_LOW_RANGE[1]))
    reach = next((x for x, y in steps if y >= PULSE_RISE_K - 0.5), None)
    if reach is None:  # from the gain, but never beyond the highest opening measured
        reach = min(math.ceil(crack + PULSE_RISE_K / gain), max(x for x, _ in steps))
    pulse_high = int(min(max(round(reach), pulse_low + 2, math.floor(crack) + 1), PULSE_HIGH_RANGE[1]))
    crack_out = round(crack, 1)
    if not pulse_low <= crack_out < pulse_high:
        crack_out = round(min(max(crack_out, float(pulse_low)), pulse_high - 0.5), 1)
    if silent is None:
        confidence = "low"
        why = (f"Vandet løb allerede ved det første trin ({_d(x1, 0)} %), så punktet ligger lavere. "
               f"Sæt \"Lukket under varmestød\" lavere og prøv igen for et sikkert svar.")
    elif line_from == "two" and settled and all(r.get("settled", True) for r in results[: first + 2]):
        confidence, why = "high", ""
    elif line_from in ("two", "silent"):
        confidence, why = "medium", ""
    else:
        confidence, why = "low", ""
    if agree and silent is not None and confidence != "high":
        confidence = "medium" if confidence == "low" else "high"
    if return_known:
        why = (f"{why} Returvandet bekræfter punktet." if agree else
               f"{why} Returvandet viste ikke det samme punkt." if by_return else
               f"{why} Returvandet blev ikke varmere.").strip()
    text = (f"Vandet begynder at løbe ved ca. {_d(crack_out)} %. Over det bliver luften ca. {_d(gain)} grader "
            f"varmere pr. %. Forslag til varmestød: lukket {pulse_low} %, åben {pulse_high} %. "
            f"Sikkerhed: {CONFIDENCE_WORDS[confidence]}.")
    if why:
        text = f"{text} {why}"
    return {"crack_percent": crack_out, "gain_k_per_percent": round(gain, 2), "pulse_low_percent": pulse_low,
            "pulse_high_percent": pulse_high, "confidence": confidence,
            "confidence_text": CONFIDENCE_WORDS[confidence], "text": text}


class CrackTest:
    """The measurement's sequence: settle at `low`, then rising steady openings `low` + 1 ... `high`."""

    def __init__(self) -> None:
        self.status = IDLE
        self.reason: str | None = None
        self.started_at: float | None = None      # wall time, for the view
        self.ended_at: float | None = None
        self.results: list[dict] = []
        self.suggestion: dict | None = None
        self.low = self.high = 0.0
        self.end_note: str | None = None          # why the steps ended early (shown with the result)
        self._clear()

    def _clear(self) -> None:
        self.phase: str | None = None
        self.since = 0.0                          # the clock at the start of the measurement
        self.phase_since = 0.0
        self.opening = 0.0                        # the opening held now
        # (clock, value, air): value = the air after the coil less the smoothed air before it (or the air
        # itself when the inlet is unknown at the start), during the current phase
        self.samples: deque[tuple[float, float, float]] = deque()
        self.returns: deque[tuple[float, float]] = deque()  # (clock, return water) during the current phase
        self.return_base: float | None = None
        self.base: float | None = None
        self.base_air: float | None = None        # the baseline as air (°C), for the view
        self.inlet: float | None = None           # the smoothed air before the coil
        self.use_inlet: bool | None = None        # decided by the first sample
        self.last_clock: float | None = None
        self.dead_s, self.tau_s = DEAD_DEFAULT_S, TAU_DEFAULT_S
        self.fan: float | None = None             # the fan at the start (the supervisor stops on a change)
        self.settled = False
        self.last_air_at: float | None = None
        self.key: tuple | None = None             # the settings the measurement started with
        # The fan level the controller holds while this runs (controller_core._crack_fan_hold, 1.14.0-beta.25).
        self.fan_hold_level: int | None = None

    @property
    def running(self) -> bool:
        return self.status == RUNNING

    @property
    def steps(self) -> list[float]:
        """The openings to hold after `low`: `low` + 1, + 2 ... up to `high`."""
        out, value = [], self.low + 1.0
        while value <= self.high + 1e-9:
            out.append(value)
            value += 1.0
        return out

    @property
    def step_min_s(self) -> float:
        return min(self.dead_s + max(self.tau_s, STEP_WINDOW_S), STEP_MAX_S)

    @property
    def step_max_s(self) -> float:
        return max(self.step_min_s, min(self.dead_s + STEP_MAX_TAUS * self.tau_s, STEP_MAX_S))

    def start(self, clock: float, wall: float, low: float, high: float, key: tuple | None = None,
              dead_s: float | None = None, tau_s: float | None = None, fan: float | None = None) -> None:
        """``dead_s`` / ``tau_s``: the coil's dead time and rising lag (the coil model's), None: the prior;
        ``fan``: the supply fan at the start (kept for the supervisor's check)."""
        self._clear()
        if dead_s is not None and math.isfinite(dead_s):
            self.dead_s = min(max(float(dead_s), DEAD_RANGE_S[0]), DEAD_RANGE_S[1])
        if tau_s is not None and math.isfinite(tau_s):
            self.tau_s = min(max(float(tau_s), TAU_RANGE_S[0]), TAU_RANGE_S[1])
        self.fan = fan
        self.status, self.reason, self.end_note = RUNNING, None, None
        self.started_at, self.ended_at = wall, None
        self.results, self.suggestion = [], None
        self.low, self.high = float(low), float(high)
        self.since = self.phase_since = clock
        self.last_air_at = clock
        self.phase = "settle"
        self.opening = self.low
        self.key = key

    def refuse(self, reason: str, wall: float) -> None:
        """A start that may not run now: the last result stays."""
        self.status, self.reason, self.ended_at = REFUSED, reason, wall

    def abort(self, reason: str, wall: float) -> None:
        if self.status == RUNNING:
            self.status, self.reason, self.ended_at = ABORTED, reason, wall
            self._clear()

    def end_hot(self, reason: str, wall: float) -> bool:
        """The air got too warm: with a step that already clearly passed water, the opening point is found,
        so finish with the suggestion (1.14.0-beta.27: the measurement on 2026-12-11 found it between 12 and
        13 % and was then thrown away). Without one: an abort as before. True when it finished."""
        if self.status == RUNNING and any(isinstance(r.get("rise_k"), (int, float)) and r["rise_k"] > CRACK_RISE_K
                                          for r in self.results):
            self.end_note = "Luften blev for varm til flere trin"
            self._done(wall)
            return True
        self.abort(reason, wall)
        return False

    def check(self, clock: float, air_ok: bool) -> str | None:
        """Why the measurement must stop on its own (time, a missing sensor), or None."""
        if clock - self.since > TOTAL_MAX_S:
            return "Målingen tog for lang tid"
        if air_ok:
            self.last_air_at = clock
        elif self.last_air_at is not None and clock - self.last_air_at > SOURCE_GAP_S:
            return "Egen føler efter fladen svarer ikke"
        return None

    def _sample(self, clock: float, air: float | None, air_in: float | None) -> None:
        dt = 1.0 if self.last_clock is None else max(0.0, clock - self.last_clock)
        self.last_clock = clock
        if air_in is not None and math.isfinite(air_in):
            if self.inlet is None:
                self.inlet = float(air_in)
            else:
                self.inlet += (float(air_in) - self.inlet) * (1.0 - math.exp(-dt / INLET_TAU_S))
        if air is None or not math.isfinite(air):
            return
        if self.use_inlet is None:
            self.use_inlet = self.inlet is not None
        value = float(air) - self.inlet if self.use_inlet and self.inlet is not None else float(air)
        self.samples.append((clock, value, float(air)))

    def step(self, clock: float, wall: float, air: float | None, target: float | None = None,
             air_in: float | None = None, water_return: float | None = None) -> float:
        """One look: the opening to send now. ``air``: the own sensor's fresh reading, else None;
        ``target``: the air target (the steps end with a result FINISH_OVER_TARGET_K above it);
        ``air_in``: the air before the coil (None: unknown; the rise is then the air's own);
        ``water_return``: the coil's return water (None: unknown)."""
        if self.status != RUNNING:
            return self.low
        self._sample(clock, air, air_in)
        if water_return is not None and math.isfinite(water_return):
            self.returns.append((clock, float(water_return)))
        waited = clock - self.phase_since
        if self.phase == "settle":
            window = [s for s in self.samples if s[0] >= clock - SETTLE_WINDOW_S]
            slope = _slope_per_min(window)
            while self.samples and self.samples[0][0] < clock - SETTLE_MAX_S:
                self.samples.popleft()
            while self.returns and self.returns[0][0] < clock - SETTLE_MAX_S:
                self.returns.popleft()
            steady = (waited >= SETTLE_WINDOW_S and slope is not None and abs(slope) < SETTLE_SLOPE_K_PER_MIN
                      and bool(window) and window[-1][0] - window[0][0] >= 0.75 * SETTLE_WINDOW_S)
            if not (steady or waited >= SETTLE_MAX_S):
                return self.low
            base = self._mean(clock, BASELINE_S)
            if base is None:
                return self.low  # no air yet: keep waiting (check() stops a silent sensor)
            self.base, self.settled = base, bool(steady)
            self.base_air = self._mean(clock, BASELINE_S, column=2)
            recent = [v for t, v in self.returns if t >= clock - BASELINE_S]
            self.return_base = sum(recent) / len(recent) if recent else None
            return self._next(clock, wall)
        # a step
        hot = (target is not None and self.samples and self.samples[-1][2] > float(target) + FINISH_OVER_TARGET_K)
        if hot:
            self._finish_step(clock)
            self.end_note = "Luften blev for varm til flere trin"
            return self._done(wall)
        if waited < self.step_min_s:
            return self.opening
        # Only the air after this step's dead time tells its answer (before it: the step before).
        window = [r for r in self.samples if r[0] >= max(clock - STEP_WINDOW_S, self.phase_since + self.dead_s)]
        line = _line(window) if window and window[-1][0] - window[0][0] >= 0.75 * STEP_WINDOW_S else None
        extra = None if line is None else line[1] * self.tau_s
        calm = extra is not None and abs(extra) <= STEP_EXTRA_K
        if calm or waited >= self.step_max_s:
            final = None if line is None else line[0] + extra
            rise = self._finish_step(clock, settled=calm, final=final)
            if rise is not None and rise >= STOP_RISE_K:
                self.end_note = None
                return self._done(wall)
            return self._next(clock, wall)
        return self.opening

    def _next(self, clock: float, wall: float) -> float:
        """The next opening, or the end (the last one done, or no time left for another)."""
        nxt = [v for v in self.steps if v > self.opening + 1e-9] if self.phase == "step" else self.steps
        if not nxt:
            return self._done(wall)
        if clock - self.since + self.step_max_s > TOTAL_MAX_S:
            self.end_note = "Tiden slap op før alle trin"
            return self._done(wall)
        self.phase, self.phase_since, self.opening = "step", clock, nxt[0]
        self.samples = deque(s for s in self.samples if s[0] >= clock)
        self.returns = deque(r for r in self.returns if r[0] >= clock)
        return self.opening

    def _mean(self, clock: float, span: float, column: int = 1) -> float | None:
        recent = [r[column] for r in self.samples if r[0] >= clock - span]
        return sum(recent) / len(recent) if recent else None

    def _finish_step(self, clock: float, settled: bool = False, final: float | None = None) -> float | None:
        """Note the step's rise: ``final`` (the end value from the line) or, without it, the recent mean."""
        value = final if final is not None else self._mean(clock, STEP_MEAN_S)
        air = self._mean(clock, STEP_MEAN_S, column=2)
        if value is None or self.base is None:
            return None
        rise = value - self.base
        held = clock - self.phase_since
        recent = [v for t, v in self.returns if t >= clock - STEP_MEAN_S]
        return_k = (round(sum(recent) / len(recent) - self.return_base, 2)
                    if recent and self.return_base is not None else None)
        self.results.append({"percent": round(self.opening, 1), "rise_k": round(rise, 2), "return_k": return_k,
                             "air_c": None if air is None else round(air, 2), "held_s": round(held),
                             "settled": bool(settled), "full": held >= self.step_min_s - 1e-9})
        return rise

    def _done(self, wall: float) -> float:
        self.suggestion = fit_crack(self.results, self.low, self.high, self.settled)
        self.suggestion["baseline_c"] = None if self.base_air is None else round(self.base_air, 2)
        if self.end_note and self.suggestion.get("text"):
            self.suggestion["text"] = f"{self.end_note}. {self.suggestion['text']}"
        self.status, self.reason, self.ended_at = DONE, None, wall
        self._clear()
        return self.low

    def view(self) -> dict[str, object]:
        """The state for the WebUI and the API (afterheat_valve_crack_test)."""
        if self.status == RUNNING and self.phase is not None:
            if self.phase == "settle":
                step = f"Forbereder: {PHASE_WORDS['settle']} ved {_d(self.low, 0)} %"
            else:
                steps = self.steps
                index = next((i for i, v in enumerate(steps) if abs(v - self.opening) < 1e-6), 0)
                step = f"Trin {index + 1} af {len(steps)}: {_d(self.opening, 0)} % · {PHASE_WORDS['step']}"
        else:
            step = None
        hold = self.fan_hold_level if self.status == RUNNING else None
        return {"status": self.status, "step": step,
                "fan_hold_level": hold,
                "fan_hold_text": None if hold is None else f"Blæseren holdes på trin {hold} under målingen", "reason": self.reason, "started_at": self.started_at,
                "ended_at": self.ended_at, "low_percent": self.low or None, "high_percent": self.high or None,
                "baseline_c": None if self.base_air is None else round(self.base_air, 2),  # (while running)
                "results": [dict(r) for r in self.results], "suggestion": self.suggestion}


__all__ = ["ABORT_OVER_TARGET_K", "START_OVER_TARGET_K", "CrackTest", "fit_crack"]
