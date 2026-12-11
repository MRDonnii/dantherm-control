#!/usr/bin/env python3
"""Eksempel-anlæg til skærmbilleder og video af første opsætning.

Serverer den byggede WebUI (gateway/webui) og svarer på API'et med et helt
opdigtet anlæg: 150 m², HCH 5 med HAC 1 og vandvarmeflade, fire 1-Wire-følere
med generiske navne, ingen Home Assistant, ingen IP-adresser, MAC'er, navne
eller nøgler. Indstillingerne håndteres af den rigtige ControllerState fra
gateway/controller_core.py (gemt i en midlertidig fil), så det, man gemmer i
WebUI'en, opfører sig som på en rigtig Pi.

Kør:  python3 -I scripts/guide-video/fake_backend.py --port 8765
Bruges af scripts/guide-video/record.cjs (startes automatisk af make.sh).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "gateway" / "webui"
sys.path.insert(0, str(ROOT / "gateway"))

import controller_core  # noqa: E402  (gatewayens egen indstillingslogik)

CTYPES = {".js": "text/javascript", ".css": "text/css", ".html": "text/html; charset=utf-8",
          ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2", ".json": "application/json"}

# Fire følere på Pi'ens 1-Wire-bus. ID'erne er opdigtede og vises aldrig (navnene vises i stedet).
SENSORS = [
    ("28-00000000e001", "Føler 1", 19.6),
    ("28-00000000e002", "Føler 2", 34.2),
    ("28-00000000e003", "Føler 3", 28.1),
    ("28-00000000e004", "Føler 4", 6.8),
]

AUTH = {"configured": False, "authenticated": False}
STATE: controller_core.ControllerState | None = None
STARTED = time.time()


def auth_status() -> dict:
    ok = AUTH["authenticated"]
    return {
        "configured": AUTH["configured"], "enabled": True, "authenticated": ok,
        "username": "ejer" if ok else None, "role": "admin" if ok else None,
        "role_label": "Administrator" if ok else None,
        "permissions": ["control", "configure", "diagnostics", "system", "mail", "users", "login_switch"] if ok else [],
        "csrf": "demo", "password_reset_available": False,
    }


def unit() -> dict:
    return {
        "available": True, "bus_traffic": True, "outdoor_temp": 6.8, "extract_temp": 21.6, "exhaust_temp": 9.9,
        "heating_coil_after_temperature": 20.4, "heating_coil_frost_temperature": 24.5,
        "flow_temperature": 34.2, "return_temperature": 28.1, "humidity": 44, "co2": 640,
        "filter_life_percent": 82, "filter_days_remaining": 150, "filter_hours_since_change": 790,
        "bypass_active": False, "bypass_raw": 0, "bypass_request": "AUTO",
        "bus_frame_rate": 210, "bus_last_frame_age": 0.3,
        "service_gateway_activestate": "active", "service_admin_activestate": "active",
        "service_onewire_activestate": "active",
        "system_hostname": "hch5-control", "system_model": "Raspberry Pi 4 Model B", "pi_model": "Raspberry Pi 4 Model B",
        "system_os": "Raspberry Pi OS 12 (bookworm)", "system_boot_mode": "SD-kort",
        "system_cpu_temperature": 46.0, "pi_cpu_temperature": 46.0, "system_cpu_usage_percent": 7,
        "system_memory_used_percent": 28, "system_root_used_percent": 12, "pi_undervoltage_now": False,
        "system_uptime_seconds": int(time.time() - STARTED) + 600, "pi_uptime_seconds": int(time.time() - STARTED) + 600,
        "version": (ROOT / "VERSION").read_text().strip(),
    }


def controller() -> dict:
    assert STATE is not None
    c = dict(STATE.snapshot())
    level = int(c.get("manual_level") if c.get("mode") == "manual" else c.get("local_normal_level") or 3)
    profiles = c.get("profiles") or {}
    pair = profiles.get(str(level)) or profiles.get(level) or {"supply": 64, "extract": 64}
    sup, ext = int(pair["supply"]), int(pair["extract"])
    roles = c.get("onewire_roles") or {}
    sensors = []
    for sid, name, temp in SENSORS:
        entry = roles.get(sid) or {}
        sensors.append({"id": sid, "temperature": temp, "role": entry.get("role", "none"),
                        "name": entry.get("name") or name})
    airflow = round(3.1 * ext)
    c.update({
        "active_master": "pi", "rs485_healthy": True, "hcp4_detected": False, "hcp4_active": False,
        "hcp4_detection_reason": "HCP4 frakoblet", "hardware_writes_allowed": True, "hardware_control_state": "ready",
        "hcp4_foreign_writes_10s": 0, "hcp4_foreign_writes_60s": 0, "write_failures": 0, "master_age_seconds": 0.3,
        "controller_uptime_seconds": int(time.time() - STARTED) + 600,
        "effective_level": level, "effective_source": c.get("mode"), "effective_reason": "God luft · grundtrin",
        "actual_fan_supply_percent": sup, "actual_fan_extract_percent": ext,
        "actual_fan_supply_rpm": 300 + 19 * sup, "actual_fan_extract_rpm": 300 + 19 * ext,
        "supply_airflow_estimate_m3h": round(3.1 * sup), "extract_airflow_estimate_m3h": airflow,
        "actual_bypass": False, "actual_bypass_raw": 0, "actual_bypass_request": "AUTO",
        "actual_afterheat": True, "actual_afterheat_selection": c.get("afterheat_setpoint"),
        "actual_supply_air_temperature": 20.4, "actual_supply_before_heater_temperature": 19.6,
        "actual_afterheat_frost_temperature": 24.5, "attic_temperature": None,
        "supply_recovery_percent": 84, "recovered_heat_w": 720, "afterheat_lift": 0.8, "afterheat_power_w": 40,
        "diagnostics_status": "ok", "diagnostics_alarm_count": 0, "frost_state": "ok",
        "frost_lock_active": False, "afterheat_frost_lock": False,
        "filter_reference_learning": False, "filter_reference_status": "ok", "filter_saturation_percent": 12,
        "ha_online": False, "smart_inputs_online": False, "ha_link_state": "never",
        "hw_afterheat": "yes", "hw_hac1": "yes", "hw_water_sensors": "yes", "hw_afterheat_valve": "hac1",
        "hac1_ever_seen": True, "hw_profile_text": "Eftervarme med HAC 1",
        "hw_hac1_text": "HAC 1 fundet", "hw_afterheat_text": "Eftervarme er monteret",
        "hw_water_sensors_text": "Vandfølere (1-Wire) i brug", "hw_afterheat_valve_text": "Ventilen styres af HAC 1",
        "onewire_sensors": sensors, "onewire_after_coil_suggestion": None,
    })
    fc = c.get("fan_commissioning")
    if isinstance(fc, dict):
        fc = dict(fc)
        fc.setdefault("captured", {})
        fc.setdefault("warnings", [])
        fc.setdefault("bus", {})
        c["fan_commissioning"] = fc
    return c


def history() -> dict:
    now = int(time.time())
    samples = []
    for i in range(288):
        ts = now - 86400 + i * 300
        h = (ts / 3600) % 24
        day = math.sin((h - 9) / 24 * 2 * math.pi)
        out, ext = 6 + 4 * day, 21.4 + 0.4 * day
        samples.append({
            "ts": ts, "outdoor_temp": round(out, 2), "extract_temp": round(ext, 2),
            "supply_temp": round(out + 0.84 * (ext - out) + 0.8, 2), "exhaust_temp": round(ext - 0.84 * (ext - out), 2),
            "co2": round(560 + (280 if (h > 21 or h < 7) else 90) + 40 * math.sin(i / 7)),
            "fan_supply_rpm": 1700, "fan_extract_rpm": 1820, "heat_recovery_efficiency": round(84 + 2 * math.sin(h), 1),
        })
    return {"range": "24h", "samples": samples}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # stille
        pass

    def _json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path):
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", CTYPES.get(path.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, where: str):
        self.send_response(302)
        self.send_header("Location", where)
        self.end_headers()

    def do_GET(self):
        p = urlparse(self.path).path
        if p in ("/login", "/setup"):
            return self._file(WEB / "login.html")
        if p == "/":
            if not AUTH["configured"]:
                return self._redirect("/setup")
            if not AUTH["authenticated"]:
                return self._redirect("/login")
            return self._file(WEB / "index.html")
        if p.startswith("/assets/"):
            f = WEB / p[len("/assets/"):]
            if f.is_file() and WEB in f.resolve().parents:
                return self._file(f)
            return self._json({"error": "not found"}, 404)
        if p == "/api/auth/status":
            return self._json(auth_status())
        if p == "/api/live":
            return self._json({"unit": unit(), "controller": controller(), "auth": auth_status()})
        if p == "/state.json":
            return self._json(unit())
        if p == "/api/controller/state":
            return self._json(controller())
        if p == "/history.json":
            return self._json(history())
        if p.startswith("/api/events"):
            return self._json({"events": [], "active": []})
        if p == "/api/users":
            return self._json({"users": [{"username": "ejer", "role": "admin", "email": "", "disabled": False,
                                          "expires_at": None, "expired": False}]})
        if p == "/api/access/keys":
            return self._json({"keys": [], "last_rejected": None})
        if p == "/api/balancing":
            return self._json({"project": {"rooms": [], "meta": {"site": "", "address": "", "owner": "", "technician": "",
                                                                 "company": "", "instrument": "", "notes": ""},
                                           "measure_level": None}, "reports": []})
        if p == "/api/controller/rooms":
            return self._json({"rooms": [], "ha_rooms": []})
        return self._json({})

    def do_POST(self):
        p = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        if p in ("/api/auth/setup", "/api/auth/login"):
            AUTH.update(configured=True, authenticated=True)
            return self._json({"ok": True})
        if p == "/api/controller/config":
            try:
                STATE.configure(body)
            except controller_core.ControllerError as error:
                return self._json({"error": str(error)}, 400)
            return self._json(controller())
        if p == "/api/admin/action":
            v = (ROOT / "VERSION").read_text().strip()
            return self._json({"current_version": v, "available_version": v, "channel": "stable",
                               "update_available": False})
        return self._json({"ok": True})


def main():
    global STATE
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--logged-in", action="store_true", help="spring første login over")
    args = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="hch5-guide-"))
    STATE = controller_core.ControllerState(tmp / "controller.json")
    if args.logged_in:
        AUTH.update(configured=True, authenticated=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
