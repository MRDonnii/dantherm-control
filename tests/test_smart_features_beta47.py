"""Tests for house-pressure filter drift watch (pressure_drift.py) and soft peak-price fan cap."""
from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gateway"))

from controller_core import ControllerEngine, ControllerState  # noqa: E402
from pressure_drift import analyze_pressure_drift, quiet_pressure_samples  # noqa: E402


def _make_rows(start_ts: float, count: int, pa: float, *, level: int = 3, frost: int = 0) -> list[dict[str, object]]:
    return [
        {
            "ts": start_ts + i * 60,
            "house_pressure_pa": pa,
            "fan_level": level,
            "unit_frost_protection": frost,
            "fan_supply_percent": 45.0,
            "fan_extract_percent": 50.0,
        }
        for i in range(count)
    ]


def test_pressure_drift_collecting_until_enough_quiet_samples():
    now = 1_800_000_000.0
    rows = _make_rows(now - 6000, 60, -0.5)  # only 1 hour
    res = analyze_pressure_drift(rows, baseline_pa=-0.5, now=now)
    assert res["pressure_trend_status"] == "collecting"
    assert res["pressure_trend_samples"] == 60
    assert res["pressure_trend_current_pa"] == -0.5


def test_pressure_drift_filters_fireplace_frost_and_standby():
    now = 1_800_000_000.0
    rows = (
        _make_rows(now - 20000, 10, 3.8, level=3)           # fireplace overpressure (> 2.5 Pa) -> dropped
        + _make_rows(now - 19000, 10, -1.2, level=3, frost=1)  # frost protection -> dropped
        + _make_rows(now - 18000, 10, -0.1, level=1)        # standby/min -> dropped
        + _make_rows(now - 17000, 10, -0.6, level=3)        # calm -> kept
    )
    kept = quiet_pressure_samples(rows)
    assert len(kept) == 10
    assert all(pa == -0.6 for _, pa in kept)


def test_pressure_drift_detects_supply_and_extract_clogging():
    now = 1_800_000_000.0
    # Supply filter clogging: deeper negative pressure (-1.8 Pa vs -0.5 Pa baseline -> -1.3 Pa drift)
    rows_supply = _make_rows(now - 240 * 60, 220, -1.8)
    res_s = analyze_pressure_drift(rows_supply, baseline_pa=-0.5, now=now)
    assert res_s["pressure_trend_status"] == "supply_clogging"
    assert res_s["pressure_trend_drift_pa"] == -1.3

    # Extract filter clogging: shifting towards positive (+0.7 Pa vs -0.5 Pa baseline -> +1.2 Pa drift)
    rows_extract = _make_rows(now - 240 * 60, 220, 0.7)
    res_e = analyze_pressure_drift(rows_extract, baseline_pa=-0.5, now=now)
    assert res_e["pressure_trend_status"] == "extract_clogging"
    assert res_e["pressure_trend_drift_pa"] == 1.2

    # Stable balance
    rows_ok = _make_rows(now - 240 * 60, 220, -0.6)
    res_ok = analyze_pressure_drift(rows_ok, baseline_pa=-0.5, now=now)
    assert res_ok["pressure_trend_status"] == "ok"
    assert res_ok["pressure_trend_drift_pa"] == -0.1


def test_pressure_drift_auto_baseline_over_48h():
    now = 1_800_000_000.0
    early = _make_rows(now - 5 * 86400, 200, -0.5)
    recent = _make_rows(now - 240 * 60, 200, -1.7)
    res = analyze_pressure_drift(early + recent, baseline_pa=None, now=now)
    assert res["pressure_trend_baseline_source"] == "auto"
    assert res["pressure_trend_baseline_pa"] == -0.5
    assert res["pressure_trend_status"] == "supply_clogging"


def _make_engine(tmp_path: Path, **cfg) -> ControllerEngine:
    config = ControllerState(tmp_path / "controller.json")
    config.configure({
        "mode": "local_auto",
        "fan_step_count": 6,
        "local_normal_level": 2,
        "local_max_level": 6,
        "air_quality_max_level": 6,
        "co2_setpoint": 800,
        "rh_setpoint": 55.0,
        "peak_price_limit_enabled": True,
        "peak_price_max_level": 3,
        "peak_price_threshold_dkk": 2.5,
        "peak_price_window_enabled": True,
        "peak_price_start": "17:00",
        "peak_price_end": "20:00",
        **cfg,
    })
    return ControllerEngine(config)


def test_peak_price_caps_mild_air_quality_during_expensive_hour(tmp_path):
    engine = _make_engine(tmp_path)
    engine.external["electricity_price_dkk_kwh"] = 3.20
    # Mild CO2 demand (1060 ppm vs 800 setpoint -> < 800 + 300 = 1100 ppm!)
    engine.measurements.update({"co2": 1060, "rh": 48.0, "outdoor": 10.0, "room": 21.0})
    t_midday = datetime(2026, 12, 21, 13, 0, 0).timestamp()
    level, _source, reason, _bp, flags = engine._automation_overlay(5, "local_auto", "CO2 forhøjet", t_midday)
    assert level == 3
    assert flags["peak_price_limit_active"] is True
    assert "elpris-dæmpning" in reason.lower()


def test_peak_price_does_not_cap_severe_co2_or_bathroom_drying(tmp_path):
    engine = _make_engine(tmp_path)
    engine.external["electricity_price_dkk_kwh"] = 4.50
    # Severe CO2 (1350 ppm >= 800 + 300) MUST bypass the soft cap!
    engine.measurements.update({"co2": 1350, "rh": 48.0, "outdoor": 10.0, "room": 21.0})
    t_peak = datetime(2026, 12, 21, 18, 0, 0).timestamp()
    level, _source, _reason, _bp, flags = engine._automation_overlay(5, "local_auto", "Høj CO2", t_peak)
    assert level == 5
    assert flags["peak_price_limit_active"] is False
    assert "pause" in engine.peak_price_text.lower()


def test_peak_price_window_triggers_even_without_price_sensor(tmp_path):
    engine = _make_engine(tmp_path)
    engine.external["electricity_price_dkk_kwh"] = None
    engine.measurements.update({"co2": 1060, "rh": 48.0, "outdoor": 10.0, "room": 21.0})
    t_peak = datetime(2026, 12, 21, 18, 30, 0).timestamp()
    level, _source, _reason, _bp, flags = engine._automation_overlay(5, "local_auto", "CO2 forhøjet", t_peak)
    assert level == 3
    assert flags["peak_price_limit_active"] is True
