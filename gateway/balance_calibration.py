#!/usr/bin/env python3
"""Thermal balance calibration, "Kalibrér balance" (1.14.0-beta.34). Pure logic, no I/O.

What it finds
-------------
In a counter-flow exchanger the heat the extract air gives off is the heat the
supply air takes up. With the two airflows equal the supply air warms exactly
as much as the extract air cools, so the two temperature efficiencies agree:

    eps_in  = (T2 - T1) / (T3 - T1)     supply side ("ε ind")
    eps_out = (T3 - T4) / (T3 - T1)     extract side ("ε ud")

More supply than extract gives eps_in < eps_out (and the other way round). In
general eps_out - eps_in = eps_in x (R - 1), R = supply/extract mass flow. The
calibration holds the normal step with its extract fan fixed, moves the supply
fan through 5 settings around the expected balance, waits at each until the
temperatures are steady, and fits a line of eps_out - eps_in (in %-points)
against x = supply rpm / extract rpm. Where the line crosses zero (x*) the two
airflows are equal, so k_supply x rpm_supply = k_extract x rpm_extract and the
duct ratio the air balance needs is k_supply/k_extract = 1/x*. With that ratio
the chosen "udsugning over indblæsning %" is what the house really gets.

The airflows the balance works in are room-condition m3/h (what a meter at the
valves reads), which follow the mass flow, so no density correction is needed.

Corrections (the zero point is only true when both sides count the same heat)
------------------------------------------------------------------------------
- Condensation (winter). When the exhaust leaves colder than the dew point of
  the extract air, water condenses in the core, and its latent heat warms the
  supply air without showing as an extract temperature drop. Then the extract
  side is counted in enthalpy: the exhaust is taken as saturated at T4, and
  the water it lost, (x3 - x_sat(T4)) x L / cp, is added to T3 - T4 as an
  equivalent temperature drop. x3 comes from the absolute humidity of the
  extract air (the rooms', the same water content as the extract air). Above
  the dew point the calculation is plain sensible heat. Below 0.5 °C exhaust
  the calibration does not run (ice: the heat of fusion is not modelled and the
  unit's frost protection takes over).
- Fan heat. Both fans sit at the cold end; their electrical power ends up in
  the air. At the normal step it is a few tenths of a kelvin per side, ~1-2 %
  of T3 - T1, the same size as the effect being measured, so it is NOT ignored:
  the unit's T1/T4 sensors may sit before or after the fans, so half of each
  fan's heat is taken out (air_balance.FAN_HEAT_SHARE). An own 1-Wire sensor in
  the intake duct (role "intake", before the unit) sees the supply fan's heat
  in full inside T2 - T1, and one in the exhaust duct (role "exhaust", after
  the unit) sees the extract fan's in full in T4: then the whole fan heat is
  corrected on that side.
- Heat lost through the casing and sensor differences are not corrected (no
  offsets on 1-Wire sensors, ever); a constant sensor difference shifts the
  zero point, which is why the result has a confidence and is only a proposal.

Nothing here touches the configuration: the runtime holds the fans through an
engine overlay while running, so stopping (or a restart) is all it takes to
give the house back exactly as it was.
"""
from __future__ import annotations

import math
from collections import deque

from advanced_control import AIR_HEAT_CAPACITY, DUCT_RATIO_RANGE, percent_at_rpm, rpm_at_percent
from air_balance import FAN_HEAT_SHARE, fan_powers

# When the calibration may be offered and run: T3 - T1, with hysteresis so the button does not blink.
SHOW_DELTA_T = 10.0
HIDE_DELTA_T = 8.5
AVAILABLE_AFTER_S = 600.0      # above SHOW_DELTA_T this long before it is offered ...
UNAVAILABLE_AFTER_S = 600.0    # ... and below HIDE_DELTA_T this long before it is withdrawn
ABORT_DELTA_T = 8.0            # a running calibration stops below this (smoothed) ...
ABORT_LOW_S = 300.0            # ... held this long
MIN_EXHAUST_C = 1.0            # colder exhaust: near frost, ice in the core
SENSOR_GAP_S = 120.0           # a temperature or fan speed missing this long stops the run

# The search ("frit slag" until the two sides meet, 1.14.0-beta.34). Only the supply fan moves; the
# extract fan stays on the normal step. The balance's 35-point limit (advanced_control.MAX_PERCENT_GAP)
# does not apply here: the calibration sets the supply percentage itself.
POINTS = 5                     # a run usually needs this many settings (shown as "af ca. 5")
MAX_STEPS = 8                  # never more settings than this ...
MAX_RUN_S = 3 * 3600.0         # ... nor longer than this in all
STEP_MIN_MOVE = 0.05           # each move towards the crossing: at least 5 % ...
STEP_MAX_MOVE = 0.15           # ... at most 15 % of supply/extract rpm
OVERSHOOT = 0.03               # aim this far past the expected crossing, so it gets bracketed
AT_ZERO_PP = 0.3               # a point this close to equal counts on both sides
SUPPLY_MIN_PERCENT = 10
MIN_X = 0.40                   # supply never below 40 % of the extract fan's speed (the floor)
ABOVE_EXTRACT_MAX = 15         # supply above extract (against Dantherm's rule) only when the crossing needs it
EXTREME_X = 0.50               # a setting below this, or above extract, ...
EXTREME_MAX_S = 900.0          # ... is held at most 15 min
LOW_SUPPLY_ABORT_S = 300.0     # the fan held below the floor this long (the unit held it back) ends the run
FIREPLACE_QUIET_S = 3 * 3600.0  # no start within 3 h of a fireplace (underpressure can pull smoke in)
STOVE_RISE_K = 2.0             # the stove sensor warming this much during the run ends it

# Each setting: wait until steady, measure the mean of the last part.
SAMPLE_EVERY_S = 10.0
STEP_MIN_S = 600.0
FIRST_STEP_MIN_S = 900.0       # the first setting also waits for the change from the running step
STEP_MAX_S = 1500.0
STEADY_WINDOW_S = 360.0
STEADY_D_PP_PER_10MIN = 0.3    # eps_out - eps_in may move this much per 10 min ...
STEADY_EPS_PP_PER_10MIN = 0.6  # ... and eps_in this much
MEASURE_S = 300.0
TYPICAL_STEP_S = 960.0         # for the time estimate

# The fit.
SD_FLOOR_PP = 0.15
SAME_X = 0.004                 # settings closer than this in supply/extract rpm count as the same point
MIN_SLOPE_T = 3.0
EXTRAPOLATE_MAX = 0.25         # the zero may lie this share of the tested range outside it (low confidence)
EXTEND_BEYOND = 0.10           # beyond this an extra setting is tried, when the plan has room
HIGH_REL_ERROR = 0.03
MEDIUM_REL_ERROR = 0.07
# eps_out - eps_in = eps_in x (R - 1) gives the slope the physics expects: slope x x* = 100 x eps.
SLOPE_CONSISTENT = (0.5, 2.0)

LATENT_HEAT = 2.501e6          # J/kg water
CP_DRY_AIR = 1006.0            # J/(kg K)
CP_VAPOUR = 1860.0
PRESSURE_HPA = 1013.25

CONFIDENCE_TEXT = {"high": "høj", "medium": "middel", "low": "lav"}


def saturation_hpa(temperature: float) -> float:
    """Saturation vapour pressure over water (Magnus), hPa."""
    return 6.112 * math.exp(17.67 * temperature / (temperature + 243.5))


def vapour_pressure_from_absolute(absolute_g_m3: float, temperature: float) -> float:
    """Vapour pressure (hPa) of air with this absolute humidity at this temperature."""
    return absolute_g_m3 * (273.15 + temperature) / 216.74


def mixing_ratio(vapour_hpa: float) -> float:
    """kg water per kg dry air."""
    return 0.622 * vapour_hpa / max(1.0, PRESSURE_HPA - vapour_hpa)


def dew_point_from_vapour(vapour_hpa: float) -> float | None:
    if vapour_hpa <= 0:
        return None
    gamma = math.log(vapour_hpa / 6.112)
    return 243.5 * gamma / (17.67 - gamma)


def condensation(t3: float, t4: float, absolute_g_m3: float | None) -> dict[str, object]:
    """Latent heat freed in the core, as kelvin of extract-air cooling (0 above the dew point)."""
    if absolute_g_m3 is None or absolute_g_m3 <= 0:
        return {"latent_k": 0.0, "dew_point": None, "condensing": False, "known": False}
    vapour = vapour_pressure_from_absolute(absolute_g_m3, t3)
    dew = dew_point_from_vapour(vapour)
    x3 = mixing_ratio(vapour)
    x4 = mixing_ratio(saturation_hpa(t4))
    if dew is None or t4 >= dew or x4 >= x3:
        return {"latent_k": 0.0, "dew_point": None if dew is None else round(dew, 2), "condensing": False, "known": True}
    latent_k = (x3 - x4) * LATENT_HEAT / (CP_DRY_AIR + x3 * CP_VAPOUR)
    return {"latent_k": latent_k, "dew_point": round(dew, 2), "condensing": True, "known": True}


def efficiencies(
    t1: float, t2: float, t3: float, t4: float, *,
    supply_rpm: float, extract_rpm: float, supply_m3h: float, extract_m3h: float,
    absolute_humidity: float | None = None, power_w: float | None = None, idle_w: float | None = None,
    intake_sensor: bool = False, exhaust_sensor: bool = False,
) -> dict[str, object] | None:
    """eps_in and eps_out (%) after the fan-heat and condensation corrections, and the raw ones."""
    span = t3 - t1
    if span <= 1.0 or supply_m3h <= 0 or extract_m3h <= 0:
        return None
    fans = fan_powers(supply_rpm, extract_rpm, power_w, idle_w)
    heat_supply = float(fans["supply"]) / (supply_m3h * AIR_HEAT_CAPACITY / 3600.0)
    heat_extract = float(fans["extract"]) / (extract_m3h * AIR_HEAT_CAPACITY / 3600.0)
    share_supply = 1.0 if intake_sensor else FAN_HEAT_SHARE
    share_extract = 1.0 if exhaust_sensor else FAN_HEAT_SHARE
    wet = condensation(t3, t4, absolute_humidity)
    rise = (t2 - t1) - share_supply * heat_supply
    drop = (t3 - t4) + share_extract * heat_extract + float(wet["latent_k"])
    eps_in, eps_out = rise / span * 100.0, drop / span * 100.0
    return {
        "eps_in": eps_in, "eps_out": eps_out, "d": eps_out - eps_in,
        "eps_in_raw": (t2 - t1) / span * 100.0, "eps_out_raw": (t3 - t4) / span * 100.0,
        "latent_k": float(wet["latent_k"]), "condensing": wet["condensing"], "dew_point": wet["dew_point"],
        "humidity_known": wet["known"],
        "fan_heat_supply_k": share_supply * heat_supply, "fan_heat_extract_k": share_extract * heat_extract,
        "delta_t": span,
    }


def percent_for_x(x: float, extract_percent: int, curve: dict) -> int:
    """The supply percentage that gives supply rpm = x * extract rpm."""
    return int(round(percent_at_rpm(x * rpm_at_percent(int(extract_percent), curve), curve)))


def x_for_percent(percent: float, extract_percent: int, curve: dict) -> float:
    return rpm_at_percent(percent, curve) / rpm_at_percent(int(extract_percent), curve)


def supply_limits(extract_percent: int, curve: dict, *, above: bool = False) -> tuple[int, int]:
    """Lowest and highest supply percentage the search may use (above extract only when allowed)."""
    low = max(SUPPLY_MIN_PERCENT, int(math.ceil(percent_at_rpm(MIN_X * rpm_at_percent(int(extract_percent), curve), curve))))
    high = min(100, int(extract_percent) + (ABOVE_EXTRACT_MAX if above else 0))
    return low, max(low, high)


def next_setting(points: list[dict], extract_percent: int, curve: dict, tried: list[int]) -> tuple[int | None, str]:
    """The next supply percentage of the search, or (None, why it ends).

    Not yet bracketed: move towards the crossing (from the line through the points, or with one point
    from the physics, eps_out - eps_in = eps_in x (R - 1)), a little past it, 5-15 % per move, inside the
    limits. Bracketed: fill in next to the crossing until POINTS settings are measured.
    """
    if not points:
        return None, "Ingen målinger"
    if len(tried) >= MAX_STEPS:
        return None, "max_steps"
    last = points[-1]
    above = any(int(p.get("supply_percent") or 0) > int(extract_percent) for p in points)
    pos = [p for p in points if float(p["d"]) > -AT_ZERO_PP]
    neg = [p for p in points if float(p["d"]) < AT_ZERO_PP]
    bracketed = bool(pos) and bool(neg)
    x_last = float(last["x"])
    if bracketed:
        if len(points) >= POINTS:
            return None, "done"
        # The crossing between the closest points on each side; then fill in where points are fewest.
        p_pos = min(pos, key=lambda p: float(p["d"]))
        p_neg = max(neg, key=lambda p: float(p["d"]))
        x1, d1, x2, d2 = float(p_neg["x"]), float(p_neg["d"]), float(p_pos["x"]), float(p_pos["d"])
        cross = x1 if d2 == d1 else x1 + (0.0 - d1) * (x2 - x1) / (d2 - d1)
        span = max(abs(x2 - x1), 0.04 * cross)
        candidates = [cross, cross - 0.5 * span, cross + 0.5 * span, cross - span, cross + span]
    else:
        direction = -1.0 if float(last["d"]) > 0 else 1.0
        fit = _plain_line(points)
        if fit is not None and fit[1] > 0:
            zero = -fit[0] / fit[1]
        else:
            eps = max(30.0, float(last.get("eps_in") or 85.0))
            zero = x_last * (1.0 - float(last["d"]) / eps)
        target = zero + direction * OVERSHOOT * x_last
        move = (target - x_last) * direction
        move = min(STEP_MAX_MOVE * x_last, max(STEP_MIN_MOVE * x_last, move))
        candidates = [x_last + direction * move]
        above = above or (direction > 0 and percent_for_x(candidates[0], extract_percent, curve) > int(extract_percent)
                          and int(last.get("supply_percent") or 0) >= int(extract_percent))
    low, high = supply_limits(extract_percent, curve, above=above)
    for x in candidates:
        percent = min(high, max(low, percent_for_x(x, extract_percent, curve)))
        if percent not in tried:
            return percent, "next"
    return None, "done" if bracketed else "limit"


def _plain_line(points: list[dict]) -> tuple[float, float] | None:
    """(intercept, slope) of d against x through the points, unweighted."""
    if len(points) < 2:
        return None
    xs = [float(p["x"]) for p in points]
    ds = [float(p["d"]) for p in points]
    mx, md = sum(xs) / len(xs), sum(ds) / len(ds)
    var = sum((x - mx) ** 2 for x in xs)
    if var <= 1e-9:
        return None
    slope = sum((x - mx) * (d - md) for x, d in zip(xs, ds)) / var
    return md - slope * mx, slope


def around_crossing(points: list[dict], keep: int = POINTS) -> list[dict]:
    """The points the line is fitted to: the ones closest to the crossing (interpolated)."""
    if len(points) <= keep:
        return list(points)
    line = _plain_line(points)
    if line is None or line[1] <= 0:
        return list(points)
    zero = -line[0] / line[1]
    return sorted(points, key=lambda p: abs(float(p["x"]) - zero))[:keep]


def _line(rows: list[tuple[float, float]]) -> float | None:
    """Least-squares slope of (t, value)."""
    if len(rows) < 3:
        return None
    n = len(rows)
    mt = sum(t for t, _ in rows) / n
    mv = sum(v for _, v in rows) / n
    var = sum((t - mt) ** 2 for t, _ in rows)
    if var <= 0:
        return None
    return sum((t - mt) * (v - mv) for t, v in rows) / var


class StepMeter:
    """One supply setting: collects samples, says when it is steady and what it measured."""

    def __init__(self, started: float, min_s: float = STEP_MIN_S, max_s: float = STEP_MAX_S) -> None:
        self.started = started
        self.min_s, self.max_s = min_s, max_s
        self.samples: deque = deque()
        self._last_t: float | None = None

    def add(self, now: float, row: dict[str, float]) -> None:
        if self._last_t is not None and now - self._last_t < SAMPLE_EVERY_S - 0.5:
            return
        self._last_t = now
        self.samples.append((now, row))
        while self.samples and now - self.samples[0][0] > self.max_s + 60.0:
            self.samples.popleft()

    def _window(self, now: float, span: float) -> list[tuple[float, dict]]:
        return [(t, row) for t, row in self.samples if now - t <= span]

    def steady(self, now: float) -> bool:
        if now - self.started < self.min_s:
            return False
        rows = self._window(now, STEADY_WINDOW_S)
        if len(rows) < 6 or rows[-1][0] - rows[0][0] < 0.8 * STEADY_WINDOW_S:
            return False
        slope_d = _line([(t, row["d"]) for t, row in rows])
        slope_eps = _line([(t, row["eps_in"]) for t, row in rows])
        if slope_d is None or slope_eps is None:
            return False
        return abs(slope_d) * 600.0 <= STEADY_D_PP_PER_10MIN and abs(slope_eps) * 600.0 <= STEADY_EPS_PP_PER_10MIN

    def timed_out(self, now: float) -> bool:
        return now - self.started >= self.max_s

    def result(self, now: float, steady: bool) -> dict[str, object] | None:
        rows = [row for _, row in self._window(now, MEASURE_S)]
        if len(rows) < 5:
            return None
        n = len(rows)
        mean = {key: sum(float(row[key]) for row in rows) / n for key in rows[0]}
        sd = math.sqrt(sum((float(row["d"]) - mean["d"]) ** 2 for row in rows) / max(1, n - 1))
        extra = {key: (None if math.isnan(mean[key]) else round(mean[key], 2))
                 for key in ("t2", "t3", "t_attic", "extract_m3h") if key in mean}
        return {
            **extra,
            "x": round(mean["x"], 4), "d": round(mean["d"], 3), "sd": round(sd, 3),
            "eps_in": round(mean["eps_in"], 2), "eps_out": round(mean["eps_out"], 2),
            "delta_t": round(mean.get("delta_t", 0.0), 2), "latent_k": round(mean.get("latent_k", 0.0), 3),
            "supply_rpm": round(mean.get("supply_rpm", 0.0)), "extract_rpm": round(mean.get("extract_rpm", 0.0)),
            "steady": bool(steady), "seconds": round(now - self.started), "samples": n,
        }


def _fmt(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def fit_zero(points: list[dict], *, ratio_in_use: float | None = None,
             excess_percent: float | None = None) -> dict[str, object]:
    """Line through (x, eps_out - eps_in), its zero and what it means for the duct ratio."""
    usable = [p for p in points if isinstance(p, dict) and p.get("x") and p.get("d") is not None]
    base: dict[str, object] = {"status": "none", "ratio": None, "confidence": None, "points": len(usable)}
    if len(usable) < 3:
        return {**base, "text": "For få målepunkter til en beregning."}
    # Settings that ended at the same fan speed (held back by a limit) are one point, not several.
    distinct: list[float] = []
    for x in sorted(float(p["x"]) for p in usable):
        if not distinct or x - distinct[-1] > SAME_X:
            distinct.append(x)
    base["distinct_points"] = len(distinct)
    if len(distinct) < 3:
        return {**base, "status": "unclear",
                "text": "Indblæsningen kunne ikke flyttes nok: flere skridt gav samme blæserhastighed."}
    weights = []
    for p in usable:
        sd = max(float(p.get("sd") or 0.0), SD_FLOOR_PP)
        weights.append((1.0 if p.get("steady", True) else 0.5) / sd ** 2)
    xs = [float(p["x"]) for p in usable]
    ds = [float(p["d"]) for p in usable]
    sw = sum(weights)
    mx = sum(w * x for w, x in zip(weights, xs)) / sw
    md = sum(w * d for w, d in zip(weights, ds)) / sw
    sxx = sum(w * (x - mx) ** 2 for w, x in zip(weights, xs))
    if sxx <= 0:
        return {**base, "text": "Målepunkterne ligger for tæt til en beregning."}
    slope = sum(w * (x - mx) * (d - md) for w, x, d in zip(weights, xs, ds)) / sxx
    intercept = md - slope * mx
    residuals = [d - (intercept + slope * x) for x, d in zip(xs, ds)]
    dof = len(usable) - 2
    chi2 = sum(w * r * r for w, r in zip(weights, residuals)) / dof if dof > 0 else 1.0
    scale = max(1.0, chi2)
    var_slope = scale / sxx
    var_mean = scale / sw
    total = sum(w * (d - md) ** 2 for w, d in zip(weights, ds))
    r2 = 1.0 - sum(w * r * r for w, r in zip(weights, residuals)) / total if total > 0 else 0.0
    lo, hi = min(xs), max(xs)
    span = hi - lo
    eps_mean = sum(float(p.get("eps_in") or 0.0) for p in usable) / len(usable)
    line = {"slope": round(slope, 3), "intercept": round(intercept, 3), "r2": round(r2, 3),
            "x_low": round(lo, 4), "x_high": round(hi, 4)}
    slope_t = slope / math.sqrt(var_slope) if var_slope > 0 else 0.0
    if slope <= 0 or slope_t < MIN_SLOPE_T:
        return {**base, **line, "status": "unclear",
                "text": "Temperaturerne fulgte ikke indblæsningen tydeligt nok. Prøv igen en koldere og roligere nat."}
    zero = -intercept / slope
    # The zero's uncertainty (delta method, the line written around its weighted mean).
    sigma_zero = math.sqrt(var_mean + (zero - mx) ** 2 * var_slope) / slope
    outside = max(lo - zero, zero - hi, 0.0) / span if span > 0 else 1.0
    line.update(zero_x=round(zero, 4), zero_sigma=round(sigma_zero, 4), outside_share=round(outside, 3))
    if zero <= 0.2 or outside > EXTRAPOLATE_MAX:
        direction = "mindre" if zero < lo else "mere"
        return {**base, **line, "status": "outside", "next_center_x": round(min(max(zero, lo - span), hi + span), 4),
                "text": (f"Balancepunktet ligger et stykke uden for det prøvede område (der skal {direction} "
                         "indblæsning til). Kør kalibreringen igen: næste gang flyttes området derhen.")}
    exact = 1.0 / zero
    rel_error = sigma_zero / zero
    consistency = slope * zero / max(1.0, eps_mean)
    low, high = DUCT_RATIO_RANGE
    clamped = min(high, max(low, exact))
    notes: list[str] = []
    if outside > 0:
        level = "low"
        notes.append("Punktet ligger lidt uden for det prøvede område, så det er regnet lidt videre ud")
    elif rel_error <= HIGH_REL_ERROR and len(usable) >= 4 and sum(1 for p in usable if p.get("steady", True)) >= len(usable) - 1:
        level = "high"
    elif rel_error <= MEDIUM_REL_ERROR:
        level = "medium"
    else:
        level = "low"
        notes.append("Målepunkterne spreder sig en del")
    if not SLOPE_CONSISTENT[0] <= consistency <= SLOPE_CONSISTENT[1]:
        level = "low"
        notes.append("Temperaturerne flyttede sig " + ("mindre" if consistency < 1 else "mere")
                     + " end forventet, da indblæsningen blev ændret")
    if clamped != exact:
        level = "low"
        notes.append(f"Det målte kanalforhold ({_fmt(exact)}) ligger uden for det styringen kan bruge "
                     f"({_fmt(low)}–{_fmt(high)}); forslaget er sat til grænsen")
    result = {**base, **line, "status": "ok", "ratio": round(clamped, 3), "ratio_measured": round(exact, 3),
              "confidence": level, "rel_error": round(rel_error, 4), "slope_consistency": round(consistency, 2),
              "extrapolated": outside > 0}
    text = f"Kanalforholdet er målt til {_fmt(exact)}."
    if ratio_in_use and excess_percent is not None:
        real = ((1.0 + excess_percent / 100.0) * ratio_in_use / exact - 1.0) * 100.0
        result["real_excess_percent_now"] = round(real, 1)
        if real >= 0.5:
            really = f"suger anlægget reelt ca. {_fmt(real, 0)} % mere ud, end det blæser ind"
        elif real <= -0.5:
            really = f"blæser anlægget reelt ca. {_fmt(-real, 0)} % mere ind, end det suger ud"
        else:
            really = "er der reelt lige meget luft ind og ud"
        text += (f" Med det kanalforhold, der bruges nu ({_fmt(ratio_in_use)}), {really} "
                 f"(du har valgt {_fmt(excess_percent, 0)} % mere ud).")
    text += f" Sikkerhed: {CONFIDENCE_TEXT[level]}."
    if notes:
        text += " " + ". ".join(notes) + "."
    result["text"] = text
    return result


# --- Heat lost through the casing (1.14.0-beta.34) --------------------------------------------------
# A unit on a cold loft loses heat through its casing: from the extract air after T3 and the supply air
# before T2. Both make the supply air look less warmed than the extract air is cooled, which looks like
# "more supply than extract" without any imbalance. The energy balance with the loss is
#     C_s (T2 - T1) = C_e (T3 - T4) - UA (T_warm - T_loft),   T_warm = (T2 + T3) / 2,
# divided by C_e (T3 - T1), with C_s / C_e = r x (r the duct ratio, x = supply/extract rpm):
#     eps_out = r * (x * eps_in) + u * (T_warm - T_loft) / (T3 - T1),   u = UA / C_e.
# Extract (C_e) stays fixed through a run, so u is one number; r follows from how eps_out moves with
# x * eps_in across the settings, u from what is left. That separates loss (constant in watts) from
# imbalance (moving with the supply) without a second step. A second step at another total airflow
# (the loss in kelvin scales with 1/airflow, the imbalance does not) would separate them better, at the
# price of another hour; not done. Needs the loft temperature (1-Wire role "attic").
CASING_COLD_K = 8.0            # the loft this much colder than the warm air: the loss matters
CASING_MAX_REL_SE = 0.06       # r must come out this sure ...
CASING_RATIO_RANGE = (0.5, 2.5)  # ... and physically possible
CASING_U_MIN = -0.02           # u is a loss: clearly negative is a sign the model does not fit


def loss_fit(points: list[dict]) -> dict[str, object]:
    """Duct ratio and casing loss from the energy balance of the settings (see above)."""
    rows = []
    for p in points:
        attic, t2, t3, span = p.get("t_attic"), p.get("t2"), p.get("t3"), p.get("delta_t")
        if None in (attic, t2, t3, span) or not span or p.get("eps_in") is None or p.get("eps_out") is None:
            continue
        rows.append((float(p["x"]) * float(p["eps_in"]) / 100.0, ((float(t2) + float(t3)) / 2.0 - float(attic)) / float(span),
                     float(p["eps_out"]) / 100.0, (float(t2) + float(t3)) / 2.0 - float(attic), p.get("extract_m3h")))
    if not rows:
        return {"attic_known": False, "cold_attic": False, "separable": False}
    warm_minus_attic = sum(r[3] for r in rows) / len(rows)
    result: dict[str, object] = {"attic_known": True, "cold_attic": warm_minus_attic >= CASING_COLD_K,
                                 "warm_minus_attic_k": round(warm_minus_attic, 1), "separable": False}
    if len(rows) < 3:
        return result
    # Least squares eps_out = r a + u b (no intercept).
    saa = sum(a * a for a, *_ in rows)
    sbb = sum(b * b for _, b, *_ in rows)
    sab = sum(a * b for a, b, *_ in rows)
    say = sum(a * y for a, _, y, *_ in rows)
    sby = sum(b * y for _, b, y, *_ in rows)
    det = saa * sbb - sab * sab
    if det <= 1e-12 * max(1e-12, saa * sbb):
        return {**result, "reason": "same"}
    r = (say * sbb - sby * sab) / det
    u = (saa * sby - sab * say) / det
    residual = sum((y - r * a - u * b) ** 2 for a, b, y, *_ in rows)
    dof = len(rows) - 2
    s2 = max(residual / dof if dof > 0 else 0.0, (0.15 / 100.0) ** 2)  # at least the sensors' noise
    se_r = math.sqrt(s2 * sbb / det)
    flows = [float(row[4]) for row in rows if isinstance(row[4], (int, float)) and not math.isnan(float(row[4]))]
    loss_w = (u * (sum(flows) / len(flows)) * AIR_HEAT_CAPACITY / 3600.0 * warm_minus_attic) if flows else None
    rel = se_r / abs(r) if r else math.inf
    separable = (CASING_RATIO_RANGE[0] <= r <= CASING_RATIO_RANGE[1] and rel <= CASING_MAX_REL_SE and u >= CASING_U_MIN)
    return {**result, "separable": separable, "ratio": round(r, 3), "ratio_rel_se": round(rel, 3), "u": round(u, 4),
            "loss_w": None if loss_w is None else round(loss_w)}


def correct_for_casing(fit: dict, points: list[dict]) -> dict:
    """With a cold loft: the duct ratio from loss_fit when loss and imbalance separate, else marked unresolved."""
    casing = loss_fit(points)
    fit["casing"] = casing
    if casing.get("cold_attic"):
        low, high = DUCT_RATIO_RANGE
        if casing.get("separable"):
            ratio = float(casing["ratio"])
            rel = float(casing["ratio_rel_se"])
            eps = [float(p["eps_in"]) for p in points if p.get("eps_in") is not None]
            fit.update(status="ok", ratio_measured=round(ratio, 3), ratio=round(min(high, max(low, ratio)), 3),
                       zero_x_plain=fit.get("zero_x"), zero_x=round(1.0 / ratio, 4), extrapolated=False,
                       confidence="high" if rel <= HIGH_REL_ERROR else "medium")
            if fit.get("slope") and eps:
                fit["slope_consistency"] = round(float(fit["slope"]) / ratio / (sum(eps) / len(eps)), 2)
            if clamped := (fit["ratio"] != fit["ratio_measured"]):
                fit["confidence"] = "low"
            loss = f" (ca. {casing['loss_w']} W)" if casing.get("loss_w") is not None else ""
            fit["text"] = (f"Kanalforholdet er målt til {_fmt(ratio)}, når varmetabet gennem kabinettet{loss} er "
                           f"regnet fra. Sikkerhed: {CONFIDENCE_TEXT[fit['confidence']]}."
                           + (" Det ligger uden for det, styringen kan bruge; forslaget er sat til grænsen." if clamped else ""))
        else:
            fit["casing_unresolved"] = True
            fit["text"] = (f"{fit.get('text', '')} Anlægget står koldt (ca. {casing['warm_minus_attic_k']:.0f} grader "
                           "under luften i det), og varmetabet gennem kabinettet kan ikke skilles fra en skæv "
                           "balance i denne kørsel.").strip()
    return fit


STATES = ("idle", "running", "done", "aborted")


class BalanceCalibration:
    """The run: the settings tried, the one being measured, the points, the result (kept over restarts).

    A restart while running ends the run (``aborted``): the configuration was never
    changed, so nothing has to be put back.
    """

    def __init__(self, store: dict | None = None) -> None:
        store = store if isinstance(store, dict) else {}
        self.data: dict[str, object] = {
            "state": "idle", "reason": None, "trigger": None, "started_at": None, "finished_at": None,
            "level": None, "extract_percent": None, "plan": [], "index": 0, "points": [],
            "center_x": None, "curve": None, "ratio_before": None, "excess_before": None, "watch": None,
            "stove_start": None, "end_reason": None, "report": None, "undo": None,
            "reference_ratio": None, "reference_source": None,
            "result": None, "result_at": None, "applied_at": None, "dismissed": False,
            "last_run_at": None, "next_center_x": None,
        }
        for key in self.data:
            if key in store:
                self.data[key] = store[key]
        if self.data.get("state") not in STATES:
            self.data["state"] = "idle"
        if self.data["state"] == "running":
            self.data.update(state="aborted", reason="Pi'en genstartede under kørslen. Intet er ændret.", watch=None)
        self.meter: StepMeter | None = None
        self.live: dict[str, object] | None = None
        self.available = False
        self._above_since: float | None = None
        self._below_since: float | None = None
        self._low_since: float | None = None
        self._missing_since: float | None = None
        self._weak_since: float | None = None

    # --- conditions ---------------------------------------------------------------------------------
    def track(self, delta_t: float | None, now: float) -> bool:
        """Offered only while T3 - T1 holds above SHOW_DELTA_T; withdrawn only once it holds below HIDE_DELTA_T."""
        if delta_t is None:
            self._above_since = None
            self._below_since = self._below_since or now
        elif delta_t >= SHOW_DELTA_T:
            self._below_since = None
            self._above_since = self._above_since or now
        elif delta_t < HIDE_DELTA_T:
            self._above_since = None
            self._below_since = self._below_since or now
        else:
            self._above_since = self._below_since = None
        if not self.available and self._above_since is not None and now - self._above_since >= AVAILABLE_AFTER_S:
            self.available = True
        elif self.available and self._below_since is not None and now - self._below_since >= UNAVAILABLE_AFTER_S:
            self.available = False
        return self.available

    @property
    def running(self) -> bool:
        return self.data["state"] == "running"

    # --- run ----------------------------------------------------------------------------------------
    def start(self, now: float, *, level: int, extract_percent: int, curve: dict, center_x: float,
              trigger: str, ratio_before: float | None, excess_before: float | None,
              watch: dict | None = None, stove: float | None = None) -> None:
        low, high = supply_limits(extract_percent, curve)
        first = min(high, max(low, percent_for_x(center_x, extract_percent, curve)))
        self.data.update(
            state="running", reason=None, trigger=trigger, started_at=now, finished_at=None, level=int(level),
            extract_percent=int(extract_percent), plan=[first], index=0, points=[], end_reason=None,
            center_x=round(center_x, 4), curve={k: curve[k] for k in ("rpm_at_0", "rpm_per_percent")},
            ratio_before=ratio_before, excess_before=excess_before, watch=watch, last_run_at=now, stove_start=stove,
        )
        self.meter = StepMeter(now, FIRST_STEP_MIN_S, self._step_max(first))
        self._low_since = self._missing_since = self._weak_since = None

    def _step_max(self, percent: int) -> float:
        """An extreme setting (very little supply, or supply above extract) stands at most EXTREME_MAX_S."""
        curve, extract = self.data.get("curve"), self.data.get("extract_percent")
        if not isinstance(curve, dict) or extract is None:
            return STEP_MAX_S
        if percent > int(extract) or x_for_percent(percent, int(extract), curve) < EXTREME_X:
            return EXTREME_MAX_S
        return STEP_MAX_S

    def hold(self) -> dict[str, int] | None:
        if not self.running:
            return None
        plan = list(self.data["plan"])
        index = min(int(self.data["index"]), len(plan) - 1)
        return {"level": int(self.data["level"]), "extract": int(self.data["extract_percent"]),
                "supply": int(plan[index]), "step": index + 1, "steps": max(POINTS, len(plan))}

    def abort(self, now: float, reason: str) -> None:
        if not self.running:
            return
        self.data.update(state="aborted", reason=reason, finished_at=now, watch=None)
        self.meter = None

    def check(self, now: float, sample: dict | None, stove: float | None = None) -> str | None:
        """Why the run must stop now from the measurements, or None.

        Missing sensors, too warm outside, the exhaust near frost (ice in the core), the supply fan
        held below the floor (the unit held it back), the stove warming (a fire with underpressure).
        """
        start = self.data.get("started_at")
        if isinstance(start, (int, float)) and now - float(start) > MAX_RUN_S + STEP_MAX_S:
            return "Kørslen tog for lang tid."
        start_stove = self.data.get("stove_start")
        if stove is not None and isinstance(start_stove, (int, float)) and stove - float(start_stove) >= STOVE_RISE_K:
            return "Føleren ved brændeovn eller komfur bliver varmere: der må ikke være undertryk, mens der fyres."
        if stove is not None and (start_stove is None or stove < float(start_stove)):
            self.data["stove_start"] = stove
        if sample is None:
            self._missing_since = self._missing_since or now
            if now - self._missing_since >= SENSOR_GAP_S:
                return "En temperaturføler eller blæserens omdrejninger mangler."
            return None
        self._missing_since = None
        if float(sample["t4"]) < MIN_EXHAUST_C:
            return "Afkastluften nærmer sig frost: risiko for is i veksleren."
        if float(sample["x"]) < MIN_X * 0.95:
            self._weak_since = self._weak_since or now
            if now - self._weak_since >= LOW_SUPPLY_ABORT_S:
                return "Indblæsningen kom under den laveste tilladte luftmængde."
        else:
            self._weak_since = None
        if float(sample["delta_t"]) < ABORT_DELTA_T:
            self._low_since = self._low_since or now
            if now - self._low_since >= ABORT_LOW_S:
                return "Det er ikke længere koldt nok udenfor."
        else:
            self._low_since = None
        return None

    def feed(self, now: float, sample: dict | None) -> str | None:
        """One reading while running. Returns "step" when a setting finished, "done" at the end."""
        if not self.running:
            return None
        hold = self.hold() or {}
        if self.meter is None:
            self.meter = StepMeter(now, STEP_MIN_S, self._step_max(int(hold.get("supply") or 0)))
        if sample is not None:
            row = {key: float(sample[key]) for key in
                   ("x", "d", "eps_in", "eps_out", "delta_t", "latent_k", "supply_rpm", "extract_rpm")}
            # For the casing loss (loss_fit): the warm air in the unit against the loft around it.
            for key in ("t2", "t3", "t_attic", "extract_m3h"):
                value = sample.get(key)
                row[key] = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else math.nan
            self.meter.add(now, row)
            self.live = {"eps_in": round(row["eps_in"], 1), "eps_out": round(row["eps_out"], 1),
                         "d": round(row["d"], 2), "delta_t": round(row["delta_t"], 1),
                         "condensing": bool(sample.get("condensing")), "latent_k": round(row["latent_k"], 2)}
        steady = self.meter.steady(now)
        if not steady and not self.meter.timed_out(now):
            return None
        point = self.meter.result(now, steady)
        if point is None:
            if self.meter.timed_out(now):
                self.abort(now, "For få målinger undervejs.")
                return "aborted"
            return None
        point["supply_percent"] = hold.get("supply")
        # The fan did not reach a new speed (a limit or the unit held it): noted, and the fit counts it once.
        point["same_as_earlier"] = any(abs(float(p["x"]) - float(point["x"])) <= SAME_X for p in self.data["points"])
        self.data["points"] = list(self.data["points"]) + [point]
        self.data["index"] = int(self.data["index"]) + 1
        start = float(self.data.get("started_at") or now)
        percent, why = (None, "time") if now - start >= MAX_RUN_S else next_setting(
            list(self.data["points"]), int(self.data["extract_percent"]), dict(self.data["curve"]),
            [int(value) for value in self.data["plan"]])
        if percent is not None:
            self.data["plan"] = list(self.data["plan"]) + [percent]
            self.meter = StepMeter(now, STEP_MIN_S, self._step_max(percent))
            return "step"
        self.data["end_reason"] = why
        self._finish(now, self._fit(why))
        return "done"

    def _fit(self, why: str = "done") -> dict[str, object]:
        points = list(self.data["points"])
        fit = fit_zero(around_crossing(points), ratio_in_use=self.data.get("ratio_before"),
                       excess_percent=self.data.get("excess_before"))
        extract = int(self.data.get("extract_percent") or 0)
        above = [int(p["supply_percent"]) for p in points if int(p.get("supply_percent") or 0) > extract]
        if above:
            fit["supply_above_extract"] = True
            fit["text"] = (f"{fit.get('text', '')} Bemærk: for at finde balancen skulle indblæsningen op over "
                           f"udsugningen ({max(above)} % mod {extract} %), som Dantherm ellers ikke tillader.").strip()
        lowest = min((float(p["x"]) for p in points), default=None)
        if why == "limit" and fit.get("status") != "ok":
            side = "nedad (laveste tilladte indblæsning)" if lowest is not None and lowest <= MIN_X + 0.03 else "opad"
            fit["text"] = (f"{fit.get('text', '')} Kørslen nåede grænsen {side}, før luften ind og ud mødtes.").strip()
        fit["fitted_points"] = len(around_crossing(points))
        return correct_for_casing(fit, points)

    def _finish(self, now: float, fit: dict[str, object]) -> None:
        self.data.update(state="done", finished_at=now, result=fit, result_at=now, applied_at=None,
                         dismissed=False, watch=None, reason=None, report=None,
                         next_center_x=fit.get("next_center_x") if fit.get("status") == "outside" else None)
        self.meter = None

    # --- result ---------------------------------------------------------------------------------------
    def usable_result(self) -> dict[str, object] | None:
        result = self.data.get("result")
        report = self.data.get("report") if isinstance(self.data.get("report"), dict) else {}
        if (isinstance(result, dict) and result.get("status") == "ok" and result.get("ratio") is not None
                and report.get("fix_allowed", True) and not self.data.get("applied_at") and not self.data.get("dismissed")):
            return result
        return None

    def mark_applied(self, now: float) -> None:
        self.data["applied_at"] = now

    def dismiss(self) -> None:
        self.data["dismissed"] = True

    # --- view -----------------------------------------------------------------------------------------
    def remaining_seconds(self, now: float) -> int | None:
        if not self.running or self.meter is None:
            return None
        left_steps = max(0, POINTS - int(self.data["index"]) - 1)
        in_step = now - self.meter.started
        this_step = (self.meter.min_s - in_step) if in_step < self.meter.min_s else max(0.0, self.meter.max_s - in_step) / 3
        return int(round(max(0.0, this_step) + left_steps * TYPICAL_STEP_S))

    def view(self, now: float) -> dict[str, object]:
        d = self.data
        hold = self.hold()
        return {
            "state": d["state"], "reason": d["reason"], "trigger": d["trigger"],
            "available": self.available, "started_at": d["started_at"], "finished_at": d["finished_at"],
            "step": hold["step"] if hold else None, "steps": hold["steps"] if hold else (len(d["plan"]) or None),
            "level": d["level"], "extract_percent": d["extract_percent"], "supply_percent": hold["supply"] if hold else None,
            "plan": list(d["plan"]), "step_seconds": round(now - self.meter.started) if self.running and self.meter else None,
            "remaining_seconds": self.remaining_seconds(now), "live": self.live if self.running else None,
            "points": list(d["points"]), "result": d["result"], "result_at": d["result_at"],
            "applied_at": d["applied_at"], "dismissed": bool(d["dismissed"]), "end_reason": d["end_reason"],
            "usable": self.usable_result() is not None, "last_run_at": d["last_run_at"],
            "report": d["report"], "can_undo": isinstance(d.get("undo"), dict),
            "expected_minutes": [60, 90],
        }

# --- The report after a run (what was found, and whether it looks like a fault) ---------------------
# A counter-flow plate exchanger like the HCH5's has a temperature efficiency of about 85-95 % when the
# airflows are equal (Dantherm states up to 95 %; a clean core in a cold night measures 88-92 %), the
# same on both sides within 1-2 points. Below 80 % at the balance something takes heat past the core
# (dirty or tired core, a filter or bypass flap that leaks), 80-85 % is worth a look.
RECOVERY_EXPECTED = (85.0, 95.0)
RECOVERY_FAULT_BELOW = 80.0
# The duct ratio found more than 30 % from the one in use (the starting guess) is not a fine adjustment:
# a blocked duct or valve, a full filter on one side or a weak fan changes the ratio that much; a
# normal house differs by 5-20 %.
RATIO_FAR = 0.30
# More than one setting that never settled, or a zero with more than 7 % uncertainty: the measurement
# itself is unsteady (wind, doors, a sensor that jumps).
UNSTEADY_POINTS = 2
# Attic air in the extract duct: the duct loss rooms -> duct sensor divided by rooms - attic is the share
# of attic air mixed in (a leak), or heat lost through the duct wall. A well insulated tight duct shows
# 1-3 %; above 5 % a leak is likely, and then the exchanger can be in balance while the house is not.
LEAK_WARN_PERCENT = 5.0
# The unit's T1 against an independent outdoor sensor (the house's own, the "Udeluft" room). A T1 error of
# d K moves eps_out - eps_in by about d / (T3 - T1) x 100 points: 1 K at 18 K is 5-6 points, as much as
# the whole imbalance being looked for. Above 1 K, without an own intake sensor, no fix is offered.
T1_DISAGREE_K = 1.0
# Signs of under- or overpressure the owner can check (shown in the report).
PRESSURE_CHECKLIST = (
    "En yderdør, der er svær at lukke eller suger, betyder undertryk i huset (mere luft ud end ind).",
    "En dør, der presses op eller smækker, betyder overtryk (mere luft ind end ud).",
    "Et stykke papir ved en udsugningsventil skal suges fast. Falder det af, suger ventilen næsten ikke.",
    "Trækker brændeovnen dårligt eller ryger ind ved optænding, er der undertryk.",
)


def _interp(points: list[dict], x: float, key: str) -> float | None:
    """key at x, from the line through the points around the crossing."""
    rows = [(float(p["x"]), float(p[key])) for p in points if p.get(key) is not None]
    if len(rows) < 2:
        return rows[0][1] if rows else None
    mx = sum(r[0] for r in rows) / len(rows)
    mv = sum(r[1] for r in rows) / len(rows)
    var = sum((r[0] - mx) ** 2 for r in rows)
    slope = sum((r[0] - mx) * (r[1] - mv) for r in rows) / var if var > 0 else 0.0
    return mv + slope * (x - mx)


def build_report(fit: dict, points: list[dict], *, now: float, ratio_old: float | None, end_reason: str | None,
                 airflow: dict | None = None, extract_percent: int | None = None, curve: dict | None = None,
                 reference_ratio: float | None = None, reference_source: str | None = None,
                 duct_leak: dict | None = None, t1_check: dict | None = None,
                 house_pressure_pa: float | None = None) -> dict[str, object]:
    """The report shown after a run: adjustment only, possible fault, or no result, in plain Danish.

    ``reference_ratio`` is what the ratio was MEASURED to be before (the heat-balance learning or an
    earlier calibration), not the installer's commissioning: a commissioning from before a change of the
    house (the unit sealed, new filters) may be far off without anything being wrong.
    ``t1_check``: {"difference_k": mean T1 - independent outdoor sensor, "intake_ok": an own intake sensor
    was used, "samples": n}. ``house_pressure_pa``: a measured indoor-outdoor pressure difference (negative
    is underpressure), for a later differential pressure sensor; it is reported as it is.
    """
    # Findings: what was seen, what it CAN be (most likely first, never certain), and how to find out.
    findings: list[dict[str, object]] = []
    notes: list[str] = []
    status = fit.get("status")
    zero = fit.get("zero_x")
    measured = fit.get("ratio_measured")
    casing = fit.get("casing") if isinstance(fit.get("casing"), dict) else {}
    cold = bool(casing.get("cold_attic"))
    casing_cause = ("varmetab gennem kabinettet: anlægget står koldt, og luften inde i det taber varme, før den når "
                    "følerne; det ligner mere luft ind end ud")
    eps_at = None
    if status == "ok" and zero is not None:
        around = around_crossing(points)
        eps_in = _interp(around, float(zero), "eps_in")
        eps_out = _interp(around, float(zero), "eps_out")
        if eps_in is not None and eps_out is not None:
            eps_at = round((eps_in + eps_out) / 2.0, 1)
    if status in ("outside", "unclear", "none"):
        if status == "outside" and end_reason not in ("limit", "done"):
            notes.append("Kørslen nåede ikke frem til balancepunktet (for mange skridt eller for lang tid). "
                         "Kør igen: næste gang starter den tættere på.")
        elif end_reason == "limit" or status == "outside":
            findings.append({
                "seen": "Luften ind og ud mødtes ikke, heller ikke ved yderpunkterne.",
                "causes": ([casing_cause] if cold else []) + [
                           "en føler, der måler forkert, oftest udeluften (T1) eller afkastet (T4), som sidder inde "
                           "i anlægget tæt på blæserne",
                           "at T2-føleren rører kanalvæggen eller får varme fra eftervarmen",
                           "at luft siver mellem de to sider i veksleren (utæt veksler eller pakning)"],
                "check": "Sæt egne 1-Wire-følere i indsugningen (rollen Udeluft ind) og i afkastet (rollen Afkast), "
                         "og kør igen. Hjælper det ikke, så få veksleren og pakningerne efterset."})
        else:
            findings.append({
                "seen": "Temperaturerne fulgte ikke indblæsningen tydeligt nok til et resultat.",
                "causes": ["blæst eller døre og vinduer, der blev åbnet undervejs", "en føler med dårlig forbindelse"],
                "check": "Kør igen en koldere og roligere nat."})
    if status == "ok" and measured is not None and reference_ratio:
        change = float(measured) / float(reference_ratio) - 1.0
        if abs(change) > RATIO_FAR:
            where = "en tidligere kalibrering" if reference_source == "calibration" else "varmebalancen de sidste nætter"
            findings.append({
                "seen": f"Forholdet mellem luft ind og ud er {abs(change) * 100:.0f} % fra det, {where} har målt.",
                "causes": ["at noget er ændret siden, fx filterskift, tætning af anlægget eller ventiler, der er "
                           "skruet på", "et fyldt filter på den ene side", "en lukket eller tilstoppet ventil eller kanal",
                           "en blæser, der er snavset eller svag"],
                "check": "Tjek filtrene, at alle ventiler er åbne, og at blæserne er rene. Mål gerne luften ved ventilerne."})
    elif status == "ok" and measured is not None and ratio_old and abs(float(measured) / float(ratio_old) - 1.0) > RATIO_FAR:
        notes.append("Forholdet afviger meget fra det, der bruges nu. Det kan skyldes, at forholdene er ændret siden "
                     "indreguleringen, fx at anlægget er tætnet eller filtrene skiftet. Det er ikke i sig selv en fejl.")
    leak = None
    if isinstance(duct_leak, dict) and isinstance(duct_leak.get("share_percent"), (int, float)):
        leak = float(duct_leak["share_percent"])
        if leak > LEAK_WARN_PERCENT:
            findings.append({
                "seen": (f"Udsugningsluften bliver ca. {_fmt(float(duct_leak.get('loss_k') or 0.0), 1)} grader koldere "
                         f"på vej fra rummene til anlægget, svarende til ca. {leak:.0f} % loftluft i udsugningen."),
                "causes": ["en utæt samling, T-stykke eller lyddæmper i udsugningskanalen på loftet, der suger loftluft ind",
                           "en dårligt isoleret udsugningskanal (så er det varme, der tabes, ikke luft)"],
                "check": ("Hold et stykke papir eller lidt røg ved udsugningsventilerne i rummene: suger de næsten "
                          "ikke, går luften et andet sted fra. Tætn kanalen, før balancen rettes.")})
    if eps_at is not None and eps_at < RECOVERY_FAULT_BELOW:
        findings.append({
            "seen": f"Genvindingen ved balance er kun ca. {eps_at:.0f} % (normalt 85–95 %).",
            "causes": ["en snavset veksler", "et bypass-spjæld, der ikke lukker helt",
                       "luft, der slipper uden om veksleren ved pakninger eller filtre", "en føler, der måler forkert"],
            "check": "Rens veksleren, og tjek bypass-spjældet og pakningerne."})
    elif eps_at is not None and eps_at < RECOVERY_EXPECTED[0]:
        notes.append(f"Genvindingen ved balance er ca. {eps_at:.0f} %, lidt under det normale (85–95 %).")
    unsteady = sum(1 for p in points if not p.get("steady", True))
    if unsteady >= UNSTEADY_POINTS or (fit.get("rel_error") or 0) > MEDIUM_REL_ERROR:
        findings.append({
            "seen": "Målingerne var urolige: temperaturerne faldt ikke helt til ro, eller punkterne spredte sig.",
            "causes": ["blæst på huset", "døre eller vinduer, der blev åbnet", "en føler med dårlig forbindelse"],
            "check": "Kør igen en rolig nat."})
    consistency = fit.get("slope_consistency")
    if consistency is None and fit.get("slope") and zero:
        eps_mean = [float(p["eps_in"]) for p in points if p.get("eps_in") is not None]
        if eps_mean:
            consistency = float(fit["slope"]) * float(zero) / max(1.0, sum(eps_mean) / len(eps_mean))
    if status in ("ok", "outside") and consistency is not None and not SLOPE_CONSISTENT[0] <= float(consistency) <= SLOPE_CONSISTENT[1]:
        findings.append({
            "seen": "Temperaturerne flyttede sig " + ("mindre" if float(consistency) < 1 else "mere")
                    + " end forventet, da indblæsningen blev ændret.",
            "causes": ([casing_cause] if cold else []) + [
                       "at T2-føleren rører kanalvæggen eller får varme fra eftervarmen",
                       "at T1 eller T4 ikke måler selve luften (sidder ved blæseren eller i en lomme)",
                       "luft, der siver mellem de to sider i veksleren"],
            "check": "Tjek, at T2 sidder midt i luften efter veksleren, og sæt evt. egne følere i indsugning og afkast."})
    if status == "ok" and fit.get("ratio") != measured:
        notes.append("Det målte forhold ligger uden for det, styringen kan bruge; forslaget er sat til grænsen.")
    if fit.get("supply_above_extract"):
        notes.append("Balancen krævede mere indblæsning end udsugning i procent, hvilket Dantherm normalt ikke tillader.")
    t1_doubtful = False
    if isinstance(t1_check, dict) and t1_check.get("samples") and not t1_check.get("intake_ok"):
        diff = float(t1_check.get("difference_k") or 0.0)
        if abs(diff) > T1_DISAGREE_K:
            t1_doubtful = True
            spans = [float(p["delta_t"]) for p in points if p.get("delta_t")]
            span = sum(spans) / len(spans) if spans else 18.0
            shift = abs(diff) / max(5.0, span) * 100.0
            side = ("mere luft ud end ind (undertryk)" if diff > 0 else "mere luft ind end ud (overtryk)")
            findings.insert(0, {
                "seen": (f"Anlæggets udeluftføler (T1) viser i gennemsnit {_fmt(abs(diff), 1)} grader "
                         f"{'mere' if diff > 0 else 'mindre'} end husets egen udeføler. Det flytter forskellen mellem luft ind og ud ca. {shift:.0f} procentpoint, "
                         "lige så meget som det, der skal måles."),
                "causes": ["at T1 sidder inde i anlægget og bliver varmet af blæseren eller kabinettet",
                           "at husets udeføler står i sol, i læ eller ved en varm væg",
                           f"at balancen i virkeligheden er skævere: passer T1 ikke, kan huset have {side}"],
                "check": ("Sæt en 1-Wire-føler i indsugningskanalen (rollen Udeluft ind), eller mål trykket inde og ude "
                          "med en trykføler. Indtil T1 er afklaret, rettes balancen ikke ud fra temperaturerne.")})
    casing_unresolved = bool(fit.get("casing_unresolved"))
    if casing_unresolved:
        findings.insert(1 if t1_doubtful else 0, {
            "seen": (f"Anlægget står koldt (luften i det er ca. {casing.get('warm_minus_attic_k', 0):.0f} grader varmere end "
                     "loftet). Varmetabet gennem kabinettet og en skæv balance ser ens ud i temperaturerne, og de "
                     "kunne ikke skilles ad i denne kørsel."),
            "causes": [casing_cause, "en reelt skæv balance mellem luft ind og ud"],
            "check": ("Mål trykket inde og ude med en trykføler, eller mål luften ved ventilerne. Isolér gerne "
                      "anlægget. Indtil da rettes balancen ikke ud fra temperaturerne.")})
    elif cold and casing.get("separable"):
        notes.append("Anlægget står koldt. Varmetabet gennem kabinettet"
                     + (f" (ca. {casing['loss_w']} W)" if casing.get("loss_w") is not None else "")
                     + " er regnet fra, før balancen blev fundet.")
    elif not casing.get("attic_known"):
        notes.append("Står anlægget på et koldt loft, kan varmetab gennem kabinettet få det til at se ud, som om der "
                     "er mere luft ind end ud. Med en 1-Wire-føler med rollen Loft regnes det fra.")
    pressure_disagrees = False
    if house_pressure_pa is not None:
        word = "undertryk" if house_pressure_pa < -0.5 else "overtryk" if house_pressure_pa > 0.5 else "intet tryk"
        notes.append(f"Målt tryk inde i forhold til ude: {_fmt(float(house_pressure_pa), 1)} Pa ({word}). "
                     "Trykket er det sikreste mål for balancen i huset.")
        new, old = fit.get("ratio"), ratio_old
        if status == "ok" and new and old and abs(float(house_pressure_pa)) > 1.0:
            # A higher ratio means less supply percent for the same airflow: more underpressure.
            more_under = float(new) > float(old)
            pressure_disagrees = (float(house_pressure_pa) < 0) == more_under
            if pressure_disagrees:
                findings.insert(1 if t1_doubtful else 0, {
                    "seen": ("Trykføleren viser " + word + ", men rettelsen ud fra temperaturerne ville gøre det "
                             "værre."),
                    "causes": [casing_cause, "en føler, der måler forkert", "en utæt kanal på loftet"],
                    "check": "Stol på trykket. Find årsagen i temperaturerne, før balancen rettes."})
    fix_allowed = (status == "ok" and fit.get("ratio") is not None and not t1_doubtful
                   and not casing_unresolved and not pressure_disagrees)
    leaking = leak is not None and leak > LEAK_WARN_PERCENT
    if status == "ok" and not findings:
        kind, title = "adjustment", "Kun justering"
        conclusion = (f"Anlægget ser ud til at virke, som det skal. Forholdet mellem luft ind og ud er målt til "
                      f"{_fmt(float(measured))} (bruges nu: {_fmt(float(ratio_old)) if ratio_old else '—'}). "
                      "Tryk Ret det, så passer den valgte overvægt af udsugning i virkeligheden.")
        warning = ("Sikkerheden er lav (se teksten ovenfor). Ret kun, hvis tallene ser rimelige ud, eller kør igen."
                   if fit.get("confidence") == "low" else None)
    elif status == "ok":
        kind, title = "possible_fault", "Mulig fejl"
        fix_allowed = fix_allowed and fit.get("confidence") in ("high", "medium")
        conclusion = ("T1 skal afklares, før balancen kan rettes." if t1_doubtful else
                      "Varmetabet gennem kabinettet skal skilles fra balancen, før den kan rettes." if casing_unresolved else
                      "Trykket inde og ude passer ikke med temperaturerne." if pressure_disagrees else
                      "Der er fundet et balancepunkt, men noget ser forkert ud. Se de mulige årsager nedenfor.")
        warning = None
        if fix_allowed:
            warning = ("Udsugningskanalen ser ud til at være utæt: veksleren kommer i balance, men huset får måske "
                       "alligevel overtryk. Tætn kanalen først." if leaking else
                       "Noget ser forkert ud. Ret kun balancen, hvis du har tjekket punkterne ovenfor.")
    else:
        kind, title = ("possible_fault", "Mulig fejl") if findings else ("no_result", "Intet resultat")
        conclusion = "Kalibreringen gav ikke noget forslag."
        warning = None
        fix_allowed = False
    crossing = None
    if zero is not None and extract_percent is not None and isinstance(curve, dict):
        crossing = {"x": zero, "supply_percent": round(percent_at_rpm(
            float(zero) * rpm_at_percent(int(extract_percent), curve), curve), 1), "extract_percent": extract_percent}
    flows_text = None
    if isinstance(airflow, dict) and airflow.get("extract_m3h"):
        a = airflow
        flows_text = (f"Trin {a.get('level')}: udsugning {a.get('extract_percent')} % ≈ {a['extract_m3h']:.0f} m³/h. "
                      f"Indblæsning nu {a.get('supply_percent_now')} % ≈ {a.get('supply_real_m3h', 0):.0f} m³/h "
                      f"(styringen regnede med {a.get('supply_model_m3h', 0):.0f} m³/h)")
        if a.get("supply_percent_new") is not None and a.get("supply_new_m3h"):
            flows_text += (f"; efter rettelsen {a['supply_percent_new']} % ≈ {a['supply_new_m3h']:.0f} m³/h")
        flows_text += "."
        if a.get("required_m3h"):
            flows_text += f" Huset skal have mindst ca. {a['required_m3h']:.0f} m³/h ind."
        flows_text += " Luftmængderne er skøn ud fra blæserne."
    return {
        "created_at": now, "kind": kind, "title": title, "conclusion": conclusion,
        "findings": findings, "notes": notes, "fix_allowed": fix_allowed, "fix_warning": warning,
        "points": [{key: p.get(key) for key in ("supply_percent", "x", "d", "eps_in", "eps_out", "steady", "delta_t", "latent_k")}
                   for p in points],
        "crossing": crossing, "ratio_old": ratio_old, "ratio_new": fit.get("ratio"), "ratio_measured": measured,
        "confidence": fit.get("confidence"), "recovery_at_balance": eps_at, "airflow": airflow, "airflow_text": flows_text,
        "attic_air_percent": None if leak is None else round(leak, 1),
        "t1_difference_k": (round(float(t1_check["difference_k"]), 2)
                            if isinstance(t1_check, dict) and t1_check.get("samples") else None),
        "t1_doubtful": t1_doubtful,
        "house_pressure_pa": house_pressure_pa,
        "casing": {key: casing.get(key) for key in ("attic_known", "cold_attic", "separable", "warm_minus_attic_k",
                                                    "ratio", "loss_w")} if casing else None,
        "casing_unresolved": casing_unresolved,
        "checklist": list(PRESSURE_CHECKLIST),
        "method_note": ("Kalibreringen finder balancen, altså forholdet mellem luft ind og luft ud gennem veksleren. "
                        "Den måler ikke selve luftmængden; den kræver en måling ved ventilerne. Siver der loftluft ind i "
                        "udsugningskanalen, kan veksleren være i balance, mens huset har overtryk: en sådan utæthed skal "
                        "tætnes, før kalibreringen giver balance i huset. Et stykke papir eller lidt røg ved "
                        "udsugningsventilerne viser, om de suger. Står anlægget koldt, regnes varmetabet gennem "
                        "kabinettet fra. En trykføler mellem inde og ude er det sikreste mål for balancen i huset."),
    }


__all__ = [
    "SHOW_DELTA_T", "HIDE_DELTA_T", "POINTS", "BalanceCalibration", "StepMeter", "around_crossing", "condensation",
    "build_report", "correct_for_casing", "efficiencies", "fit_zero", "loss_fit", "next_setting", "percent_for_x",
    "supply_limits",
]
