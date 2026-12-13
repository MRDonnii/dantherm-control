#!/usr/bin/env python3
"""Extra DS18B20 sensors on the Pi's 1-Wire bus, read in the background.

The separate 1-Wire service keeps owning the afterheat water flow and return
sensors. Any further DS18B20 on the same bus is read here and given a role
chosen in the WebUI: T2 in the supply duct before the afterheat coil, the
supply duct after the coil (1.14.0-beta.13, see afterheat_air_source), the loft
space, the extract duct just before the unit (1.14.0-beta.31, see
extract_duct_sensor) or a free name. Every value is the raw driver reading: no
correction is ever added here. Nothing here talks to RS485.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from pathlib import Path

LOG = logging.getLogger("passivelink-onewire-extras")

W1_DEVICES = Path("/sys/bus/w1/devices")
ONEWIRE_SERVICE_URL = "http://127.0.0.1:4197/temperatures"
READ_INTERVAL_SECONDS = 10.0
# A reading older than this is treated as missing.
FRESH_SECONDS = 90.0
# "intake"/"exhaust" (1.14.0-beta.34): outdoor air in the duct before the unit and exhaust air in the duct
# after it; while healthy they stand in for T1/T4 in the recovery figures and the balance calibration.
ROLES = ("none", "t2", "after_coil", "attic", "extract_duct", "intake", "exhaust", "water_flow", "water_return", "other")
# Roles only one sensor can have at a time.
UNIQUE_ROLES = ("t2", "after_coil", "extract_duct", "intake", "exhaust", "water_flow", "water_return")
ROLE_LABELS = {"t2": "T2 · før eftervarme", "after_coil": "Efter eftervarmeflade",
               "attic": "Loftrum", "extract_duct": "Udsugningskanal", "other": "Føler",
               "intake": "Udeluft ind (før veksleren)", "exhaust": "Afkast (efter veksleren)",
               "water_flow": "Eftervarme · frem", "water_return": "Eftervarme · retur"}
# The afterheat water pair. The 1-Wire service reads them for Home Assistant and
# follows the choice made here (see water_assignment); until one is made it
# keeps its own automatic pairing, which is shown as the starting point.
WATER_ROLES = ("water_flow", "water_return")


def read_ds18b20(sensor_id: str, devices: Path = W1_DEVICES) -> float | None:
    """Temperature in °C from the kernel w1_therm driver, or None."""
    try:
        lines = (devices / sensor_id / "w1_slave").read_text(encoding="ascii").splitlines()
    except (FileNotFoundError, OSError, UnicodeDecodeError):
        return None
    if len(lines) < 2 or not lines[0].strip().endswith("YES"):
        return None
    position = lines[1].find("t=")
    if position < 0:
        return None
    try:
        value = int(lines[1][position + 2:]) / 1000.0
    except ValueError:
        return None
    # 85.0 is the power-on value before a conversion; outside the range is a fault.
    if value == 85.0 or not -55.0 < value < 125.0:
        return None
    return round(value, 2)


def clean_roles(value: object) -> dict[str, dict[str, str]]:
    """Validate the WebUI role map: {sensor_id: {"role": ..., "name": ...}}."""
    if value in (None, ""):
        return {}
    if not isinstance(value, dict) or len(value) > 16:
        raise ValueError("onewire_roles skal være et objekt med højst 16 følere")
    cleaned: dict[str, dict[str, str]] = {}
    seen: set[str] = set()
    for raw_id, entry in value.items():
        sensor_id = str(raw_id).strip().lower()
        if not sensor_id.startswith("28-") or not 6 <= len(sensor_id) <= 20 or not all(c in "0123456789abcdef-" for c in sensor_id):
            raise ValueError(f"Ugyldigt føler-id: {raw_id}")
        if not isinstance(entry, dict):
            raise ValueError(f"Føler {sensor_id} skal have role og name")
        role = str(entry.get("role", "none"))
        if role not in ROLES:
            raise ValueError(f"Ugyldig rolle for {sensor_id}")
        if role in UNIQUE_ROLES:
            if role in seen:
                raise ValueError(f"Kun én føler kan være {ROLE_LABELS[role]}")
            seen.add(role)
        name = str(entry.get("name") or "").strip()[:32]
        cleaned[sensor_id] = {"role": role, "name": name}
    return cleaned


class OneWireExtras:
    """Background reader for DS18B20 sensors beyond the water flow/return pair."""

    def __init__(self, roles: callable, *, devices: Path = W1_DEVICES, service_url: str | None = ONEWIRE_SERVICE_URL) -> None:
        self._roles = roles
        self.devices = devices
        self.service_url = service_url
        self.lock = threading.Lock()
        self.readings: dict[str, tuple[float | None, float]] = {}
        self.water_ids: set[str] = set()
        self.water_roles: dict[str, str] = {}
        # Temperatures of the water pair from the service's latest answer.
        self.water_values: dict[str, float] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _water_sensor_ids(self) -> set[str]:
        """Flow/return sensors owned by the 1-Wire service; their roles stay fixed.

        The service has already read them, so their temperatures are taken from
        its answer. Reading them again here doubles the time the shared bus is
        busy (about 0.75 s per sensor), and every other reader has to wait.
        """
        self.water_values = {}
        if not self.service_url:
            return set()
        try:
            with urllib.request.urlopen(self.service_url, timeout=4) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (OSError, ValueError):
            return self.water_ids
        pairs = (("flow_sensor", "water_flow", "flow_temperature"), ("return_sensor", "water_return", "return_temperature"))
        self.water_roles = {str(payload[key]).lower(): role for key, role, _ in pairs if payload.get(key)}
        self.water_values = {
            str(payload[key]).lower(): round(float(payload[value]), 2)
            for key, _, value in pairs
            if payload.get(key) and isinstance(payload.get(value), (int, float)) and not isinstance(payload.get(value), bool)
        }
        return set(self.water_roles)

    def discovered(self) -> list[str]:
        try:
            return sorted(path.name for path in self.devices.glob("28-*") if (path / "w1_slave").exists())
        except OSError:
            return []

    def read_once(self, now: float | None = None) -> None:
        self.water_ids = self._water_sensor_ids()
        # The water pair is listed with the others. It is only read here when
        # the service had no value for it.
        active_ids = set(self.discovered()) | self.water_ids
        with self.lock:
            previous = dict(self.readings)
        values: dict[str, tuple[float | None, float]] = {}
        for sensor_id in sorted(active_ids):
            value = self.water_values.get(sensor_id)
            if value is None:
                value = read_ds18b20(sensor_id, self.devices)
            stamp = time.monotonic() if now is None else now
            if value is None:
                prev = previous.get(sensor_id)
                if prev is not None and prev[0] is not None and 0.0 <= stamp - prev[1] <= FRESH_SECONDS:
                    values[sensor_id] = prev
                else:
                    values[sensor_id] = (None, stamp)
            else:
                values[sensor_id] = (value, stamp)
                # Publish fresh readings immediately so callers (e.g. after_coil) do not wait for the rest of the bus.
                with self.lock:
                    self.readings[sensor_id] = (value, stamp)
        with self.lock:
            self.readings = values

    def _run(self) -> None:
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                self.read_once()
            except Exception as error:  # noqa: BLE001 - never stop the reader
                LOG.warning("1-Wire read failed: %s", error)
            elapsed = time.monotonic() - started
            self._stop.wait(max(1.0, READ_INTERVAL_SECONDS - elapsed))

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="onewire-extras", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _effective_role(self, sensor_id: str, roles: dict, taken_water: set[str]) -> str:
        entry = roles.get(sensor_id) or {}
        if entry.get("role"):
            return str(entry["role"])
        fallback = self.water_roles.get(sensor_id, "none")
        if fallback in taken_water:
            return "none"
        return fallback

    def sensors(self, now: float | None = None) -> list[dict[str, object]]:
        """Every extra sensor with its role, name and fresh temperature."""
        now = time.monotonic() if now is None else now
        roles = self._roles() or {}
        taken_water = {
            str(entry.get("role"))
            for entry in roles.values()
            if isinstance(entry, dict) and entry.get("role") in WATER_ROLES
        }
        with self.lock:
            readings = dict(self.readings)
        result = []
        for sensor_id, (value, read_at) in sorted(readings.items()):
            fresh = value if now - read_at <= FRESH_SECONDS else None
            entry = roles.get(sensor_id, {})
            # Without a saved choice the service's own pairing is the starting role.
            role = self._effective_role(sensor_id, roles, taken_water)
            result.append({
                "id": sensor_id,
                "temperature": fresh,
                "role": role,
                "name": entry.get("name") or ROLE_LABELS.get(role) or sensor_id,
            })
        return result

    def water_assignment(self) -> dict[str, str | None]:
        """Flow/return chosen in the WebUI, for the 1-Wire service; None where not chosen."""
        chosen = {entry.get("role"): sensor_id for sensor_id, entry in (self._roles() or {}).items()}
        return {"flow_sensor": chosen.get("water_flow"), "return_sensor": chosen.get("water_return")}

    def reading(self, role: str, now: float | None = None) -> tuple[float | None, float | None]:
        """(temperature, age in seconds) of the sensor with this role, whatever its age.

        (None, None) when no sensor has the role or it gave no reading; the caller
        decides what is too old (the after-coil air: afterheat_air_source).
        """
        now = time.monotonic() if now is None else now
        roles = self._roles() or {}
        taken_water = {
            str(entry.get("role"))
            for entry in roles.values()
            if isinstance(entry, dict) and entry.get("role") in WATER_ROLES
        }
        with self.lock:
            readings = dict(self.readings)
        for sensor_id, (value, read_at) in sorted(readings.items()):
            role_here = self._effective_role(sensor_id, roles, taken_water)
            if role_here == role:
                return (None, None) if value is None else (float(value), max(0.0, now - read_at))
        return None, None

    def has_role(self, role: str) -> bool:
        """True when a sensor was given this role in the WebUI, whether or not it answers."""
        return any(isinstance(entry, dict) and entry.get("role") == role for entry in (self._roles() or {}).values())

    def by_role(self, role: str, now: float | None = None) -> float | None:
        for sensor in self.sensors(now):
            if sensor["role"] == role and sensor["temperature"] is not None:
                return float(sensor["temperature"])
        return None


__all__ = ["OneWireExtras", "ROLES", "clean_roles", "read_ds18b20"]
