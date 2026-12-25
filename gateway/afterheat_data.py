"""Read-only data about the afterheat model for Home Assistant (the block ``afterheat_ha``).

Plain numbers only; every value is None when unknown. The optional step trim only reduces the extra warm bias on direct valve control.

* ``Telemetry``: one sample a minute of air/target/level for the performance over 1 h and 24 h,
  and the coil's heat in kWh today (integrated from the heat in kW, reset at local midnight).
  The kWh is kept in the algorithm store, so a restart does not lose the day.
* ``build_block``: the compact block the token (read scope) can fetch in /api/controller/state.
"""
from __future__ import annotations

import logging
import math
import time
from collections import deque

from afterheat_control import LEVEL_MAX, SOFT_FLOOR_K, CoilModel, OutputSpec, num

SAMPLE_EVERY_S = 55.0
KEEP_S = 24 * 3600
SAMPLES_SAVE_MAX = 1440
AIR_RANGE_C = (-40.0, 80.0)
POWER_RANGE_W = (0.0, 50000.0)
BACKWARD_MIDNIGHT_GRACE_S = 3600.0
GAP_S = 180.0  # a longer hole in the samples or the heat is not bridged
WINDOWS = {"1h": 3600.0, "24h": 86400.0}
STATS_CACHE_S = 30.0
PREDICT_MINUTES = 10
LOG = logging.getLogger("afterheat-control")
# HAC1 alone (afterheat_control_mode native, setpoint 22), live 2026-11-26 07:10-09:30 at 36 % fan:
# the air's spread (standard deviation) and its share under target - 0.5 K. The MPC's own
# 2 h are compared with these (MpcWatch); worse is only logged, nothing is switched.
HAC1_REF_SD_K = 1.27
HAC1_REF_UNDER_PERCENT = 24.0
WATCH_SPAN_S = 2 * 3600.0
WATCH_EVERY_S = 30 * 60.0
# Gentle per-ventilation-step temperature deviation learning (relative to the original target).
STEP_LEARN_SETTLE_S = 300.0
STEP_LEARN_OUTPUT_BAND = 0.5
STEP_LEARN_TARGET_BAND_K = 0.2
STEP_LEARN_MAX_ERROR_K = 5.0
STEP_LEARN_ALPHA = 0.05
STEP_LEARN_MAX_STEP_K = 0.15
STEP_LEARN_MIN_SAMPLES = 5


# The Shelly valve's own movements (the openings sent), counted per five minutes: the samples above hold the
# opening averaged over the pulses once a minute, so pulses at the seat never show as changes there.
MOVES_BUCKET_S = 300.0
MOVES_MIN_COVER_S = 900.0
MOVES_SAVE_MAX = int(KEEP_S // MOVES_BUCKET_S) + 1


class Telemetry:
    def __init__(self) -> None:
        self.samples: deque[tuple[float, float, float, float | None]] = deque()  # ts, air, target, level
        self.moves: deque[list[float]] = deque()  # bucket start, movements, seconds the Shelly drove
        self._valve_seen: tuple[float, float] | None = None  # last look: ts, opening sent (%)
        self.energy_date: str | None = None
        self.energy_kwh = 0.0
        self._power_at: float | None = None
        self._power_kw: float | None = None
        self._stats: tuple[float, dict] | None = None
        # Learned steady-state temperature deviation (air - target, K) per ventilation step.
        self.step_errors: dict[str, dict[str, float | int]] = {}
        self._step_anchor: tuple[str, float, float, float] | None = None  # key, since, output, target
        self._step_learned_at: float | None = None

    # ------------------------------------------------------------ samples
    def sample(self, now: float, air: float | None, target: float | None, level: float | None,
               vent_step: float | None = None) -> None:
        air_f, target_f = num(air), num(target)
        if (air_f is None or target_f is None
                or not (AIR_RANGE_C[0] <= air_f <= AIR_RANGE_C[1])
                or not (AIR_RANGE_C[0] <= target_f <= AIR_RANGE_C[1])):
            return
        if self.samples and now < self.samples[-1][0]:
            while self.samples and self.samples[-1][0] > now:
                self.samples.pop()
            self._step_anchor = None
            self._step_learned_at = None
            self._stats = None
        if self.samples and now - self.samples[-1][0] < SAMPLE_EVERY_S:
            return
        if self.samples and now - self.samples[-1][0] > 2 * SAMPLE_EVERY_S:
            self._step_anchor = None
        level_f = num(level)
        self.samples.append((now, air_f, target_f, level_f))
        while self.samples and self.samples[0][0] < now - KEEP_S:
            self.samples.popleft()
        self._learn_step_error(now, air_f, target_f, level_f, num(vent_step))

    def note_valve(self, now: float, percent: float | None) -> None:
        """One look at the opening the Pi sends the Shelly (%, None: the Shelly does not drive the valve)."""
        opening, seen = num(percent), self._valve_seen
        if opening is None:
            self._valve_seen = None
            return
        self._valve_seen = (now, opening)
        if self.moves and now < self.moves[-1][0]:  # the clock was set back
            while self.moves and self.moves[-1][0] > now:
                self.moves.pop()
            return
        if seen is None or not 0 < now - seen[0] <= GAP_S:
            return
        start = now - now % MOVES_BUCKET_S
        if not self.moves or self.moves[-1][0] != start:
            self.moves.append([start, 0, 0.0])
            while self.moves[0][0] < now - KEEP_S:
                self.moves.popleft()
        self.moves[-1][1] += opening != seen[1]
        self.moves[-1][2] += now - seen[0]

    def moves_per_hour(self, now: float, span: float) -> float | None:
        rows = [m for m in self.moves if now - span <= m[0] <= now]
        covered = sum(m[2] for m in rows)
        return round(sum(m[1] for m in rows) / (covered / 3600.0), 1) if covered >= MOVES_MIN_COVER_S else None

    def _learn_step_error(self, now: float, air: float, target: float, level: float | None,
                          vent_step: float | None) -> None:
        """Gently learn steady-state (air - target) per ventilation step on stable data only."""
        if vent_step is None or vent_step <= 0 or level is None:
            self._step_anchor = None
            return
        key = str(int(round(vent_step)))
        error = air - target
        if abs(error) > STEP_LEARN_MAX_ERROR_K:
            self._step_anchor = None
            return
        anchor = self._step_anchor
        if (anchor is None or anchor[0] != key
                or abs(level - anchor[2]) > STEP_LEARN_OUTPUT_BAND
                or abs(target - anchor[3]) > STEP_LEARN_TARGET_BAND_K
                or now < anchor[1]):
            self._step_anchor = (key, now, level, target)
            return
        if now - anchor[1] < STEP_LEARN_SETTLE_S:
            return
        if self._step_learned_at is not None and 0 <= now - self._step_learned_at < SAMPLE_EVERY_S:
            return
        self._step_learned_at = now
        entry = self.step_errors.get(key)
        if entry is None:
            self.step_errors[key] = {"mean_error_k": round(error, 4), "samples": 1}
            return
        samples = int(entry.get("samples", 0)) + 1
        prev = float(entry.get("mean_error_k", error))
        alpha = max(STEP_LEARN_ALPHA, 1.0 / samples)
        delta = max(-STEP_LEARN_MAX_STEP_K, min(STEP_LEARN_MAX_STEP_K, alpha * (error - prev)))
        entry["mean_error_k"] = round(prev + delta, 4)
        entry["samples"] = samples

    def reset_steps(self) -> None:
        self.step_errors.clear()
        self._step_anchor = self._step_learned_at = None

    def warm_trim(self, inp, bias: float, frost_guard: float) -> float:
        """Reduce only excess over the intended warm bias. No valve command or floor change."""
        fan, frost, air, target = map(num, (inp.fan_supply, inp.frost_sensor, inp.t2ah, inp.target))
        if (not inp.afterheat_on or not inp.master or inp.override or inp.fans_stopped
                or inp.frost_lock or inp.unit_frost or inp.cool_boost or inp.free_cooling
                or frost is None or frost <= frost_guard or fan is None or fan <= 0
                or air is None or target is None or air < target or bias <= 0
                or num(inp.t2ah_age) is None or not 0 <= inp.t2ah_age <= 30):
            return 0.0
        key = str(int(round(fan)))
        anchor = self._step_anchor
        last = self._step_learned_at
        if (anchor is None or anchor[0] != key or abs(anchor[3] - target) > STEP_LEARN_TARGET_BAND_K
                or inp.now - anchor[1] < STEP_LEARN_SETTLE_S or last is None
                or not anchor[1] <= last <= inp.now or inp.now - last > 2 * SAMPLE_EVERY_S):
            return 0.0
        data = self.step_errors.get(key)
        if not data or data["samples"] < 60:
            return 0.0
        extra = float(data["mean_error_k"]) - bias
        return round(min(0.10, bias, max(0.0, (extra - 0.10) * 0.5)), 3)

    def step_error_summary(self) -> dict[str, dict[str, float | int | bool]]:
        return {
            key: {
                "mean_error_k": round(float(val["mean_error_k"]), 2),
                "samples": int(val["samples"]),
                "stable": int(val["samples"]) >= STEP_LEARN_MIN_SAMPLES,
            }
            for key, val in sorted(self.step_errors.items(), key=lambda kv: int(kv[0]))
            if int(val.get("samples", 0)) > 0
        }

    def step_errors_dict(self) -> dict[str, dict[str, float | int]]:
        return {
            key: {"mean_error_k": round(float(val["mean_error_k"]), 4), "samples": int(val["samples"])}
            for key, val in self.step_errors.items()
            if int(val.get("samples", 0)) > 0
        }

    def load_step_errors(self, data: object) -> None:
        if not isinstance(data, dict):
            return
        loaded: dict[str, dict[str, float | int]] = {}
        for key, val in data.items():
            if not isinstance(val, dict):
                continue
            mean_err = num(val.get("mean_error_k"))
            samples = num(val.get("samples"))
            if mean_err is None or samples is None or samples < 1 or abs(mean_err) > STEP_LEARN_MAX_ERROR_K:
                continue
            try:
                step_key = str(int(key))
            except (TypeError, ValueError):
                continue
            loaded[step_key] = {"mean_error_k": round(float(mean_err), 4), "samples": int(samples)}
        self.step_errors = loaded

    def performance(self, now: float) -> dict[str, dict[str, float | None]]:
        if self._stats is not None and 0 <= now - self._stats[0] < STATS_CACHE_S:
            return self._stats[1]
        result: dict[str, dict[str, float | None]] = {}
        for name, span in WINDOWS.items():
            rows = [s for s in self.samples if now - span <= s[0] <= now]
            item: dict[str, float | None] = {"mean_error_k": None, "air_min_c": None, "under_percent": None,
                                             "changes_per_hour": None, "minutes": len(rows)}
            if rows:
                item["mean_error_k"] = round(sum(r[1] - r[2] for r in rows) / len(rows), 2)
                item["air_min_c"] = round(min(r[1] for r in rows), 1)
                item["under_percent"] = round(100.0 * sum(1 for r in rows if r[1] < r[2] - SOFT_FLOOR_K) / len(rows), 1)
                changes, covered = 0, 0.0
                for a, b in zip(rows, rows[1:]):
                    if 0 < b[0] - a[0] <= GAP_S:
                        covered += b[0] - a[0]
                        if a[3] is not None and b[3] is not None and round(a[3]) != round(b[3]):
                            changes += 1
                if self.moves and self.moves[-1][0] >= now - span:
                    item["changes_per_hour"] = self.moves_per_hour(now, span)  # the valve really moved this often
                elif covered >= 900:
                    item["changes_per_hour"] = round(changes / (covered / 3600.0), 1)
            result[name] = item
        self._stats = (now, result)
        return result

    # ------------------------------------------------------------- energy
    def add_power(self, now: float, power_w: float | None) -> None:
        """The coil's heat now (W, None unknown): integrate the one before over the time since."""
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        small_backward = self._power_at is not None and 0 < self._power_at - now <= BACKWARD_MIDNIGHT_GRACE_S
        if today != self.energy_date and not (small_backward and today < (self.energy_date or "")):
            self.energy_date, self.energy_kwh = today, 0.0
            self._power_at = self._power_kw = None
        if self._power_at is not None and now < self._power_at:
            self._power_at = now
        elif self._power_at is not None and now - self._power_at < 1.0:
            return
        if self._power_at is not None and self._power_kw is not None and 0 < now - self._power_at <= GAP_S:
            self.energy_kwh += self._power_kw * (now - self._power_at) / 3600.0
        self._power_at = now
        watts = num(power_w)
        if watts is not None and not (POWER_RANGE_W[0] <= watts <= POWER_RANGE_W[1]):
            watts = None
        self._power_kw = None if watts is None else watts / 1000.0

    def energy_today(self, now: float) -> float | None:
        if self.energy_date != time.strftime("%Y-%m-%d", time.localtime(now)):
            return None if self.energy_date is None else 0.0
        return round(self.energy_kwh, 3)

    def energy_dict(self) -> dict[str, object]:
        return {"date": self.energy_date, "kwh": round(self.energy_kwh, 4)}

    def load_energy(self, data: object) -> None:
        if not isinstance(data, dict):
            return
        kwh = num(data.get("kwh"))
        if isinstance(data.get("date"), str) and kwh is not None and 0 <= kwh < 1000:
            self.energy_date, self.energy_kwh = data["date"], kwh

    def samples_list(self) -> list[list[float | None]]:
        if not self.samples:
            return []
        cutoff = self.samples[-1][0] - KEEP_S
        rows = [s for s in self.samples if s[0] >= cutoff][-SAMPLES_SAVE_MAX:]
        return [[round(ts, 1), round(air, 2), round(target, 2),
                 None if level is None else round(level, 2)] for ts, air, target, level in rows]

    def load_samples(self, data: object) -> None:
        if not isinstance(data, list):
            return
        parsed: list[tuple[float, float, float, float | None]] = []
        for item in data[-SAMPLES_SAVE_MAX:]:
            if not isinstance(item, (list, tuple)) or len(item) != 4:
                continue
            ts = num(item[0])
            air = num(item[1])
            target = num(item[2])
            level = None if item[3] is None else num(item[3])
            if (ts is None or air is None or target is None
                    or not (AIR_RANGE_C[0] <= air <= AIR_RANGE_C[1])
                    or not (AIR_RANGE_C[0] <= target <= AIR_RANGE_C[1])
                    or (item[3] is not None and (level is None or not 0 <= level <= LEVEL_MAX))):
                continue
            parsed.append((ts, air, target, level))
        if not parsed:
            return
        parsed.sort(key=lambda row: row[0])
        cutoff = parsed[-1][0] - KEEP_S
        deduped: deque[tuple[float, float, float, float | None]] = deque()
        for row in parsed:
            if row[0] < cutoff:
                continue
            if deduped and row[0] <= deduped[-1][0]:
                continue
            deduped.append(row)
        while len(deduped) > SAMPLES_SAVE_MAX:
            deduped.popleft()
        self.samples = deduped
        self._step_anchor = None
        self._step_learned_at = None
        self._stats = None

    def load_moves(self, data: object) -> None:
        if not isinstance(data, list):
            return
        rows: list[list[float]] = []
        for item in data[-MOVES_SAVE_MAX:]:
            if not isinstance(item, (list, tuple)) or len(item) != 3:
                continue
            start, count, covered = map(num, item)
            if (start is None or count is None or covered is None or count < 0
                    or not 0 < covered <= MOVES_BUCKET_S + GAP_S or (rows and start <= rows[-1][0])):
                continue
            rows.append([start, int(count), covered])
        self.moves, self._valve_seen, self._stats = deque(rows), None, None

    def to_dict(self) -> dict[str, object]:
        return {
            "samples": self.samples_list(),
            "moves": [[round(m[0]), int(m[1]), round(m[2], 1)] for m in list(self.moves)[-MOVES_SAVE_MAX:]],
            "energy": self.energy_dict(),
            "step_errors": self.step_errors_dict(),
        }

    def restore(self, data: object) -> None:
        if not isinstance(data, dict):
            return
        self.load_samples(data.get("samples"))
        self.load_moves(data.get("moves"))
        self.load_energy(data.get("energy"))
        self.load_step_errors(data.get("step_errors"))


class MpcWatch:
    """The MPC's own last 2 h of steering against HAC1 alone (HAC1_REF_*): a warning in the log when worse.

    Only samples while the MPC steers count; a pause or another algorithm starts it over.
    Read-only: it never changes the mode or the algorithm.
    """

    def __init__(self) -> None:
        self.samples: deque[tuple[float, float, float]] = deque()  # ts, air, target
        self.checked_at: float | None = None
        self.last: dict[str, float] | None = None

    def reset(self) -> None:
        self.samples.clear()
        self.checked_at = None

    def sample(self, now: float, air: float | None, target: float | None) -> None:
        if num(air) is None or num(target) is None:
            return
        if self.samples and (now < self.samples[-1][0] or now - self.samples[-1][0] > GAP_S):
            if now < self.samples[-1][0]:
                self.checked_at = None
            self.samples.clear()  # a hole or clock step back: the 2 h must be the MPC's own, unbroken
        if not self.samples or now - self.samples[-1][0] >= SAMPLE_EVERY_S:
            self.samples.append((now, float(air), float(target)))
        while self.samples and self.samples[0][0] < now - WATCH_SPAN_S:
            self.samples.popleft()
        self.check(now)

    def stats(self) -> dict[str, float] | None:
        rows = list(self.samples)
        if len(rows) < 2 or rows[-1][0] - rows[0][0] < 0.95 * WATCH_SPAN_S:
            return None
        errors = [air - target for _t, air, target in rows]
        mean = sum(errors) / len(errors)
        sd = math.sqrt(sum((e - mean) ** 2 for e in errors) / len(errors))
        under = 100.0 * sum(1 for e in errors if e < -SOFT_FLOOR_K) / len(errors)
        return {"mean_k": round(mean, 2), "sd_k": round(sd, 2), "under_percent": round(under, 1),
                "air_max_c": round(max(r[1] for r in rows), 1)}

    def check(self, now: float) -> None:
        if self.checked_at is not None and now < self.checked_at:
            self.checked_at = None
        if self.checked_at is not None and now - self.checked_at < WATCH_EVERY_S:
            return
        stats = self.stats()
        if stats is None:
            return
        self.checked_at, self.last = now, stats
        worse = [f"spredning {stats['sd_k']:.2f} K > {HAC1_REF_SD_K:.2f} K"] if stats["sd_k"] > HAC1_REF_SD_K else []
        if stats["under_percent"] > HAC1_REF_UNDER_PERCENT:
            worse.append(f"under mål − 0,5 °C {stats['under_percent']:.1f} % > {HAC1_REF_UNDER_PERCENT:.1f} %")
        if worse:
            LOG.warning("Afterheat MPC-vagt: de sidste 2 timer er MPC dårligere end HAC1 alene (%s); "
                        "middel %+.2f K, højeste %.1f °C. Intet skiftes automatisk.",
                        ", ".join(worse), stats["mean_k"], stats["air_max_c"])
        else:
            LOG.info("Afterheat MPC-vagt: de sidste 2 timer spredning %.2f K, under %.1f %%, middel %+.2f K "
                     "(HAC1 alene: %.2f K, %.1f %%)", stats["sd_k"], stats["under_percent"], stats["mean_k"],
                     HAC1_REF_SD_K, HAC1_REF_UNDER_PERCENT)


# ------------------------------------------------------------- predictions
def predict(model: CoilModel, now: float) -> dict[str, object]:
    """The air 1 and 10 min ahead with the output kept (the model's own view; cheap: ~30 steps)."""
    if model.x is None or model.updated is None or now - model.updated > 300 or not model.outputs:
        return {}
    spec = OutputSpec(period=60.0, apply_delay_s=0.0)
    path = model.simulate(now, [model.outputs[-1][1]] * PREDICT_MINUTES, spec, model.last_scale, model.base(None),
                          step_s=20.0)
    per_minute = [path[i] for i in range(2, len(path), 3)]
    return {"air_1min": per_minute[0], "air_10min": per_minute[-1], "air_min": min(per_minute)}


def mean_abs_error(model: CoilModel) -> float | None:
    """Mean absolute error (K) of the minute-ahead predictions over the last hour."""
    errors = [abs(e) for _t, e in model.check_errors]
    return sum(errors) / len(errors) if len(errors) >= 5 else None


def _round(value: object, digits: int) -> float | None:
    number = num(value)
    return None if number is None else round(number, digits)


def build_block(control, telemetry: Telemetry, state: dict, forecast: list | None, prediction: dict,
                pid_parts: tuple | None, now: float) -> dict[str, object]:
    """The compact block. ``state`` is the controller snapshot (afterheat_* keys); ``forecast`` the
    algorithm's own per-minute forecast (MPC), else ``prediction`` from the model alone."""
    model = control.model
    status = control.status_summary()
    level = num(state.get("afterheat_level"))
    if state.get("afterheat_valve_active") is True and num(state.get("afterheat_valve_percent")) is not None:
        level = num(state.get("afterheat_valve_percent")) / 10  # the Shelly drives the valve (afterheat_valve)
    scale = model.last_scale
    step_now = step_next = None
    if level is not None:
        # A Shelly opening between two whole levels: the step of the segment it is in.
        lvl = int(round(level)) if abs(level - round(level)) < 1e-6 else math.ceil(level)
        if 1 <= lvl <= LEVEL_MAX:
            step_now = scale * (model.lift[lvl] - model.lift[lvl - 1])
        if 0 <= lvl < LEVEL_MAX:
            step_next = scale * (model.lift[lvl + 1] - model.lift[lvl])
    air_1 = air_10 = air_low = None
    if forecast:
        air_1, air_low = forecast[0], min(forecast)
        air_10 = forecast[9] if len(forecast) >= 10 else None
    if air_1 is None:
        air_1, air_10, air_low = prediction.get("air_1min"), prediction.get("air_10min"), prediction.get("air_min")
    last = model.reid_last
    refit = None if not last else {"at": _round(last.get("at"), 0), "adopted": last.get("accepted") == 1.0,
                                   "before_k": _round(last.get("prior_rmse"), 3), "after_k": _round(last.get("fitted_rmse"), 3)}
    power_w = num(state.get("afterheat_power_w"))
    pid = None
    if control.name == "pid" and pid_parts is not None and state.get("afterheat_algorithm_active") == "pid":
        air, target = num(state.get("heating_coil_after_temperature")), num(state.get("afterheat_target"))
        pid = {"output": _round(sum(pid_parts), 2), "error_k": _round(None if air is None or target is None else target - air, 2)}
    direct = state.get("afterheat_valve_active") is True and state.get("afterheat_valve_state") == "shelly"
    perf = telemetry.performance(now)
    return {
        "algorithm": "shelly_pi" if direct else state.get("afterheat_algorithm_active"),
        "label": "PI-regulering via Shelly" if direct else (
            state.get("afterheat_algorithm_label") if state.get("afterheat_algorithm_active") else None),
        "why": "Pi’en styrer ventilen direkte med en model af varmefladen." if direct else state.get("afterheat_algorithm_why"),
        "model_state": status["state"], "samples": model.samples,
        "step_k": _round(step_now if step_now is not None else step_next, 2), "step_next_k": _round(step_next, 2),
        "tau_up_s": round(model.tau_up), "tau_down_s": round(model.tau_down), "dead_s": round(model.dead),
        "offset_k": round(model.offset, 2),
        "refit": refit,
        "air_1min_c": _round(air_1, 2), "air_10min_c": _round(air_10, 2), "air_lowest_c": _round(air_low, 2),
        "prediction_error_k": _round(mean_abs_error(model), 2),
        "heat_kw": None if power_w is None else round(max(0.0, power_w) / 1000.0, 3),
        "energy_today_kwh": telemetry.energy_today(now),
        "pid": pid,
        "performance": perf,
        "step_errors": telemetry.step_error_summary(),
    }
