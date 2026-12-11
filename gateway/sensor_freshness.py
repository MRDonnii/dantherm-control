"""Freshness checks for live HCH5/HAC1 temperature readings."""
from __future__ import annotations

import time
import math

# The unit's own humidity below this is a sensor that reads too low (9-14 % where the rooms have 30 %), not dry air.
UNIT_RH_MIN_PLAUSIBLE = 20.0

SENSOR_FRESHNESS_SECONDS = 45.0

# Added in 1.13. Gateways opt in so older embedded producers keep working;
# production always opts in and never accepts an unstamped local measurement.
CONTROL_SENSOR_TIMESTAMPS = {
    "outdoor_temp": ("outdoor_temperature_sample_monotonic",),
    "outdoor_temperature": ("outdoor_temperature_sample_monotonic",),
    "extract_temp": ("extract_temperature_sample_monotonic",),
    "extract_temperature": ("extract_temperature_sample_monotonic",),
    # The unit's own T3 (since 1.14.0-beta.32 extract_temp is the duct sensor while it is healthy).
    "extract_temp_raw": ("extract_temperature_sample_monotonic",),
    "extract_temperature_raw": ("extract_temperature_sample_monotonic",),
    "exhaust_temp": ("exhaust_temperature_sample_monotonic",),
    "exhaust_temperature": ("exhaust_temperature_sample_monotonic",),
    "humidity": ("humidity_sample_monotonic",),
    "relative_humidity": ("humidity_sample_monotonic",),
    "co2": ("co2_sample_monotonic",),
}

SENSOR_SAMPLE_TIMESTAMPS = {
    "supply_temp": ("supply_temperature_sample_monotonic",),
    "supply_temperature": ("supply_temperature_sample_monotonic",),
    "heating_coil_after_temperature": ("heating_coil_after_temperature_sample_monotonic",),
    "heating_coil_frost_temperature": ("heating_coil_frost_temperature_sample_monotonic",),
    "hrc2_t5_temperature": ("hrc2_t5_temperature_sample_monotonic",),
    "room_temperature": ("hrc2_t5_temperature_sample_monotonic",),
    "room_temp": ("hrc2_t5_temperature_sample_monotonic",),
}


def sensor_sample_age(
    state: dict[str, object], field: str, *, now: float | None = None
) -> float | None:
    now = time.monotonic() if now is None else now
    for timestamp_key in {**SENSOR_SAMPLE_TIMESTAMPS, **CONTROL_SENSOR_TIMESTAMPS}.get(field, ()):
        sampled_at = state.get(timestamp_key)
        if isinstance(sampled_at, (int, float)) and not isinstance(sampled_at, bool):
            age = now - float(sampled_at)
            return age if math.isfinite(age) and age >= 0 else None
    return None


def fresh_sensor_value(
    state: dict[str, object], field: str, *, now: float | None = None
) -> object | None:
    value = state.get(field)
    age = sensor_sample_age(state, field, now=now)
    return value if value is not None and age is not None and age <= SENSOR_FRESHNESS_SECONDS else None


def hide_stale_sensor_values(
    state: dict[str, object], *, now: float | None = None
) -> dict[str, object]:
    result = dict(state)
    for field in SENSOR_SAMPLE_TIMESTAMPS:
        if fresh_sensor_value(state, field, now=now) is None:
            result[field] = None
    for field in CONTROL_SENSOR_TIMESTAMPS:
        result[field] = local_sensor_value(state, field, now=now)
    return result


def local_sensor_value(state: dict[str, object], field: str, *, now: float | None = None):
    if field in CONTROL_SENSOR_TIMESTAMPS:
        tracked = state.get("sensor_freshness_tracking") is True or any(
            key in state for key in CONTROL_SENSOR_TIMESTAMPS[field])
        if not tracked:
            return state.get(field)  # compatibility with pre-1.13 embedded producers
    return fresh_sensor_value(state, field, now=now)
