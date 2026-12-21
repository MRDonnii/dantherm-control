"""Filter and air-balance drift watch from the I2C house differential pressure meter.

Over weeks and months the supply (pollen/F7) filter usually clogs faster than the
extract (G4) filter, which gradually pulls the house into deeper negative pressure
at the same normal fan steps. Comparing a 7-day quiet-operation median against a
stored baseline (or the earliest calm samples in the 14-day window) detects real
imbalance drift without reacting to fireplace bursts, frost protection or standby.
"""
from __future__ import annotations

import math
from statistics import median

PRESSURE_TREND_FIELDS = (
    "house_pressure_pa",
    "fan_level",
    "unit_frost_protection",
    "fan_supply_percent",
    "fan_extract_percent",
)

# Minimum quiet-operation 1-minute samples needed before evaluating drift.
MIN_CURRENT_SAMPLES = 180   # 3 hours of calm operation
MIN_AUTO_BASELINE_SAMPLES = 180
RECENT_WINDOW_SECONDS = 7 * 86400
LOOKBACK_SECONDS = 14 * 86400

# Drift thresholds (Pa, current median minus baseline):
#   <= -1.0 Pa -> deeper negative pressure (supply filter clogging)
#   >= +1.0 Pa -> shifting towards overpressure (extract filter clogging)
DRIFT_WATCH_PA = 0.7
DRIFT_WARN_PA = 1.0


def _clean_float(value: object, low: float, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if math.isfinite(val) and low <= val <= high else None


def quiet_pressure_samples(rows: list[dict[str, object]]) -> list[tuple[float, float]]:
    """Filter history rows down to calm normal-operation (ts, house_pressure_pa) pairs.

    Drops standby/off (level 0/1), high boost (level >= 5), unit frost reduction,
    and obvious fireplace/overpressure spikes (> +2.5 Pa) or extreme wind glitches
    (< -15 Pa).
    """
    samples: list[tuple[float, float]] = []
    for row in rows:
        ts = _clean_float(row.get("ts"), 1.0, 1e12)
        pa = _clean_float(row.get("house_pressure_pa"), -15.0, 2.5)
        if ts is None or pa is None:
            continue
        if row.get("unit_frost_protection") == 1:
            continue
        level = row.get("fan_level")
        if isinstance(level, (int, float)) and not isinstance(level, bool):
            if int(level) < 2 or int(level) > 4:
                continue
        supply = _clean_float(row.get("fan_supply_percent"), 0.0, 100.0)
        extract = _clean_float(row.get("fan_extract_percent"), 0.0, 100.0)
        if supply is not None and supply < 10.0:
            continue
        if extract is not None and extract < 10.0:
            continue
        samples.append((ts, pa))
    samples.sort(key=lambda item: item[0])
    return samples


def analyze_pressure_drift(
    rows: list[dict[str, object]],
    *,
    baseline_pa: float | None = None,
    now: float | None = None,
    min_samples: int = MIN_CURRENT_SAMPLES,
) -> dict[str, object]:
    """Evaluate 7-day house-pressure drift against a saved or automatic baseline."""
    samples = quiet_pressure_samples(rows)
    total = len(samples)
    saved_baseline = _clean_float(baseline_pa, -50.0, 50.0)

    if total == 0:
        return {
            "pressure_trend_status": "collecting",
            "pressure_trend_drift_pa": None,
            "pressure_trend_current_pa": None,
            "pressure_trend_baseline_pa": round(saved_baseline, 2) if saved_baseline is not None else None,
            "pressure_trend_baseline_source": "saved" if saved_baseline is not None else None,
            "pressure_trend_samples": 0,
            "pressure_trend_text": "Indsamler stille driftsdata fra trykmåleren.",
        }

    end_ts = float(now) if now is not None else samples[-1][0]
    recent_cutoff = end_ts - RECENT_WINDOW_SECONDS
    recent = [pa for ts, pa in samples if ts >= recent_cutoff]
    current_pa = round(float(median(recent)), 2) if recent else None

    if len(recent) < min_samples:
        hours = round(len(recent) / 60.0, 1)
        need_h = round(min_samples / 60.0, 1)
        return {
            "pressure_trend_status": "collecting",
            "pressure_trend_drift_pa": None,
            "pressure_trend_current_pa": current_pa,
            "pressure_trend_baseline_pa": round(saved_baseline, 2) if saved_baseline is not None else None,
            "pressure_trend_baseline_source": "saved" if saved_baseline is not None else None,
            "pressure_trend_samples": len(recent),
            "pressure_trend_text": f"Indsamler stille drift ({hours:.1f} / {need_h:.1f} timer).",
        }

    # Determine reference baseline: explicit saved baseline wins, otherwise earliest
    # calm block in the 14-day window (needs at least 48 hours between baseline and now),
    # and compare against the latest samples excluding the baseline block!
    baseline_source: str | None = None
    ref_pa: float | None = None
    if saved_baseline is not None:
        ref_pa = round(saved_baseline, 2)
        baseline_source = "saved"
    else:
        span_seconds = samples[-1][0] - samples[0][0]
        if span_seconds >= 48 * 3600 and len(samples) >= min_samples * 2:
            early = [pa for _, pa in samples[:min_samples]]
            later = [pa for _, pa in samples[min_samples:]]
            ref_pa = round(float(median(early)), 2)
            current_pa = round(float(median(later)), 2)
            baseline_source = "auto"

    if ref_pa is None or current_pa is None:
        return {
            "pressure_trend_status": "collecting",
            "pressure_trend_drift_pa": None,
            "pressure_trend_current_pa": current_pa,
            "pressure_trend_baseline_pa": None,
            "pressure_trend_baseline_source": None,
            "pressure_trend_samples": len(recent),
            "pressure_trend_text": (
                f"Nuværende 7-dages snit er {current_pa:+.2f} Pa — venter på udgangspunkt "
                "(gem nuværende som udgangspunkt eller vent 2 døgn)."
            ),
        }

    drift = round(current_pa - ref_pa, 2)
    abs_drift = abs(drift)

    if drift <= -DRIFT_WARN_PA:
        status = "supply_clogging"
        text = (
            f"Undertrykket er {abs_drift:.1f} Pa dybere end udgangspunktet ({current_pa:+.2f} mod {ref_pa:+.2f} Pa) "
            "— indblæsningsfilteret er sandsynligvis ved at sætte sig."
        )
    elif drift >= DRIFT_WARN_PA:
        status = "extract_clogging"
        text = (
            f"Trykket er steget {abs_drift:.1f} Pa over udgangspunktet ({current_pa:+.2f} mod {ref_pa:+.2f} Pa) "
            "— tjek udsugningsfilter eller luftbalance."
        )
    elif abs_drift >= DRIFT_WATCH_PA:
        status = "watch"
        direction = "dybere undertryk" if drift < 0 else "mindre undertryk"
        text = (
            f"Let ændring ({drift:+.2f} Pa mod {direction}) i forhold til udgangspunktet "
            f"({ref_pa:+.2f} Pa) — hold øje ved næste filtertjek."
        )
    else:
        status = "ok"
        text = (
            f"Stabil luftbalance ({current_pa:+.2f} Pa mod udgangspunkt {ref_pa:+.2f} Pa, "
            f"afvigelse {drift:+.2f} Pa)."
        )

    return {
        "pressure_trend_status": status,
        "pressure_trend_drift_pa": drift,
        "pressure_trend_current_pa": current_pa,
        "pressure_trend_baseline_pa": ref_pa,
        "pressure_trend_baseline_source": baseline_source,
        "pressure_trend_samples": len(recent),
        "pressure_trend_text": text,
    }
