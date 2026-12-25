#!/usr/bin/env python3
"""Read-only HCH5 Control dashboard, asset server and bounded history store."""
from __future__ import annotations
import hmac, importlib.util, json, logging, os, platform, shutil, socket, sqlite3, subprocess, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
WEBUI_CSP = (
    "default-src 'self'; style-src 'self'; script-src 'self'; "
    "connect-src 'self' https://api.open-meteo.com "
    "https://air-quality-api.open-meteo.com https://geocoding-api.open-meteo.com; "
    "img-src 'self' data:"
)
try:
    from webui_auth import AuthManager
except ModuleNotFoundError:
    _auth_spec=importlib.util.spec_from_file_location("webui_auth",Path(__file__).with_name("webui_auth.py")); _auth_module=importlib.util.module_from_spec(_auth_spec); _auth_spec.loader.exec_module(_auth_module); AuthManager=_auth_module.AuthManager
try:
    from sensor_freshness import fresh_sensor_value, hide_stale_sensor_values, local_sensor_value
except ModuleNotFoundError:
    _sensor_spec=importlib.util.spec_from_file_location("sensor_freshness",Path(__file__).with_name("sensor_freshness.py")); _sensor_module=importlib.util.module_from_spec(_sensor_spec); _sensor_spec.loader.exec_module(_sensor_module); fresh_sensor_value=_sensor_module.fresh_sensor_value; hide_stale_sensor_values=_sensor_module.hide_stale_sensor_values; local_sensor_value=_sensor_module.local_sensor_value
LOGGER = logging.getLogger("passivelink-dashboard")
ASSET_TYPES = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2"}
# The 1-Wire service caches for 10 s as well; refreshing more often gains nothing.
AUXILIARY_REFRESH_SECONDS = 5
PREHEATER_STALE_SECONDS = 60
RANGES = {"1h": 3600, "6h": 21600, "24h": 86400, "7d": 604800, "30d": 2592000}
HISTORY_FIELDS = ("humidity", "outdoor_temp", "supply_temp", "extract_temp", "exhaust_temp", "hrc2_t5_temperature", "heating_coil_after_temperature", "heating_coil_frost_temperature", "flow_temperature", "return_temperature", "co2", "fan_supply_rpm", "fan_extract_rpm", "fan_supply_percent", "fan_extract_percent", "heat_recovery_efficiency", "system_cpu_usage_percent", "pi_cpu_temperature", "system_memory_used_percent", "system_load_1m", "afterheat_setpoint", "afterheat_active", "afterheat_level", "afterheat_level_target", "afterheat_level_wanted", "afterheat_target", "afterheat_context", "afterheat_before_temperature", "afterheat_algorithm_code", "afterheat_algorithm_wanted", "afterheat_safety_override",
                  # Added 1.13.0-beta.13: what drove the level and the unit's own protection, and the room values it steered by.
                  "fan_level", "level_source_code", "bypass_active", "unit_frost_protection", "unit_frost_supply_percent",
                  "frost_lock_active", "unit_power_w", "indoor_rh_average", "indoor_rh_lowest", "outdoor_rh", "max_room_co2",
                  # Added 1.13.0-beta.16: the dry-air protection holding the level down (0/1) and its tier (0, 1, 2).
                  "dry_limit_active", "dry_tier",
                  # Added 1.14.0-beta.8: the valve's real opening (%), the Shelly's in 0.1 % while it drives.
                  "afterheat_valve_percent",
                  # Added 1.14.0-beta.13: the own 1-Wire sensor after the afterheat coil.
                  "afterheat_after_onewire_temperature",
                  # Added 1.14.0-beta.18: the air after the coil as shown (own 1-Wire when chosen and healthy, else T2AH).
                  "supply_air_temperature",
                  # Added 1.14.0-beta.22: the unit's status word (FC04 reg 8): 2 normally, 5 seen during frost reduction.
                  "status_code",
                  # Added 1.14.0-beta.32: extract_temp is the own duct sensor while it is healthy; the unit's own T3
                  # and whether the duct sensor was in use (0/1), so a change of basis shows in the history.
                  "extract_temp_raw", "extract_air_from_duct",
                  # Added 1.14.0-beta.46: optional I2C differential pressure meter (indoor minus outdoor, Pa) and its temperature.
                  "house_pressure_pa", "house_pressure_temperature")
# Values outside these limits are sensor glitches (T1 read 655 C for a day before the signed decode): they are
# never stored, and rows stored before are read as missing and cleaned when the history is opened.
AIR_RANGE, WATER_RANGE, PRESSURE_RANGE = (-50.0, 60.0), (-20.0, 110.0), (-150.0, 150.0)
HISTORY_RANGES = {**{field: AIR_RANGE for field in ("outdoor_temp", "supply_temp", "extract_temp", "exhaust_temp",
                                                      "heating_coil_after_temperature", "heating_coil_frost_temperature",
                                                      "afterheat_before_temperature",
                                                      "afterheat_after_onewire_temperature",
                                                      "supply_air_temperature", "extract_temp_raw",
                                                      "house_pressure_temperature")},
                  **{field: WATER_RANGE for field in ("flow_temperature", "return_temperature")},
                  "house_pressure_pa": PRESSURE_RANGE}
HISTORY_SENSOR_MARKERS = {
    "humidity": "humidity_sample_fresh",
    "co2": "co2_sample_fresh",
    "outdoor_temp": "outdoor_temp_sample_fresh",
    "extract_temp": "extract_temp_sample_fresh",
    "exhaust_temp": "exhaust_temp_sample_fresh",
    "supply_temp": "supply_temp_sample_fresh",
    "heating_coil_after_temperature": "heating_coil_after_temperature_sample_fresh",
    "heating_coil_frost_temperature": "heating_coil_frost_temperature_sample_fresh",
    "hrc2_t5_temperature": "hrc2_t5_temperature_sample_fresh",
}

def classify_boot_mode(cmdline: str) -> str:
    if "root=/dev/nfs" in cmdline:
        return "Netboot (NFS)"
    if "root=/dev/mmcblk" in cmdline:
        return "SD-kort"
    if "root=PARTUUID=" in cmdline:
        return "Lokal disk/SD"
    return "Andet"

# After a failed history write the next attempt waits this long, doubling up to the maximum
# (as control_history.ControlHistory), so a disk that works again is picked up by itself.
HISTORY_RETRY_FIRST_SECONDS = 60
HISTORY_RETRY_MAX_SECONDS = 30 * 60

class HistoryStore:
    """Bounded sample history. Optional: a failure never takes down the controller,
    RS485, WebUI or auth. A failed write pauses recording; it is retried with growing
    pauses and resumes by itself (the table is recreated if the file was deleted)."""
    def __init__(self, path: str | Path, retention_days: int = 30, sample_seconds: int = 60):
        self.path, self.retention_seconds = Path(path), max(1, retention_days) * 86400
        self.sample_seconds, self.lock, self.last_sample = max(10, sample_seconds), threading.Lock(), 0.0
        self.available, self.error = False, None
        self.ready = False  # the table has been created at least once
        self.failures, self.failed_at, self.retry_at, self.recovered_at = 0, None, None, None
        self.last_recorded_at: float | None = None
        self.read_error: str | None = None
        try:
            self._prepare()
            self.available = True
        except (OSError, sqlite3.Error) as error:
            self._fail(error, time.time())
    def _prepare(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            columns = ",".join(f'"{field}" REAL' for field in HISTORY_FIELDS)
            db.execute(f"CREATE TABLE IF NOT EXISTS samples (ts INTEGER PRIMARY KEY,{columns})")
            existing = {row[1] for row in db.execute("PRAGMA table_info(samples)")}
            for field in (*HISTORY_FIELDS, *HISTORY_SENSOR_MARKERS.values()):
                if field not in existing: db.execute(f'ALTER TABLE samples ADD COLUMN "{field}" REAL')
            # Glitch rows stored before the range check: make them missing (cheap, runs when the file is opened).
            for field, (low, high) in HISTORY_RANGES.items():
                db.execute(f'UPDATE samples SET "{field}" = NULL WHERE "{field}" < ? OR "{field}" > ?', (low, high))
        self.ready = True
    def _fail(self, error: Exception, now: float) -> None:
        """Pause recording until the next retry; only the first failure in a row is logged."""
        self.failures += 1
        self.available, self.error, self.failed_at = False, str(error), now
        self.retry_at = now + min(HISTORY_RETRY_MAX_SECONDS, HISTORY_RETRY_FIRST_SECONDS * 2 ** min(self.failures - 1, 16))
        if self.failures == 1: LOGGER.warning("History recording paused, retrying automatically: %s", error)
        else: LOGGER.debug("History recording still failing (%d): %s", self.failures, error)
    def _retry_due(self, now: float) -> bool:
        # A clock set back never postpones the retry.
        return self.retry_at is None or now >= self.retry_at or (self.failed_at is not None and now < self.failed_at)
    def status(self) -> dict[str, object]:
        """Recording status for diagnostics and the weekly report (same shape as ControlHistory)."""
        return {"available": self.available, "state": "recording" if self.available else "retrying",
                "error": self.error, "failures": self.failures, "last_failure_at": self.failed_at,
                "next_retry_at": None if self.available else self.retry_at, "recovered_at": self.recovered_at,
                "last_recorded_at": self.last_recorded_at, "read_error": self.read_error,
                "sample_seconds": self.sample_seconds, "retention_days": self.retention_seconds // 86400}
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=3)
        if str(self.path) != ":memory:":
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
        return db
    def record(self, state: dict[str, object], now: float | None = None) -> None:
        now = now or time.time()
        if not self.available and not self._retry_due(now): return
        if 0 <= now - self.last_sample < self.sample_seconds: return
        sample_freshness = {
            field: int(local_sensor_value(state, field) is not None)
            for field in HISTORY_SENSOR_MARKERS
        }
        state = hide_stale_sensor_values(state)
        values = []
        for field in HISTORY_FIELDS:
            try: value = float(state[field])
            except (KeyError, TypeError, ValueError): value = None
            if field == "heat_recovery_efficiency" and value is not None and not 0 <= value <= 100: value = None
            limits = HISTORY_RANGES.get(field)
            if limits is not None and value is not None and not limits[0] <= value <= limits[1]: value = None
            values.append(value)
        all_fields = (*HISTORY_FIELDS, *HISTORY_SENSOR_MARKERS.values())
        values.extend(sample_freshness[field] for field in HISTORY_SENSOR_MARKERS)
        timestamp = int(now); placeholders = ",".join("?" for _ in range(len(all_fields) + 1)); columns = ",".join(["ts", *(f'"{field}"' for field in all_fields)])
        with self.lock:
            if not self.available and not self._retry_due(now): return
            try:
                # A retry, or a file deleted underneath us, recreates the table first.
                if not self.ready or not self.available or not self.path.exists(): self._prepare()
                with self._connect() as db:
                    db.execute(f"INSERT OR REPLACE INTO samples ({columns}) VALUES ({placeholders})", [timestamp, *values])
                    db.execute("DELETE FROM samples WHERE ts < ?", (timestamp - self.retention_seconds,))
                self.last_sample = self.last_recorded_at = now
                if not self.available:
                    LOGGER.warning("History recording resumed after %d failed attempt(s)", self.failures)
                    self.recovered_at = now
                self.available, self.error, self.failures, self.retry_at = True, None, 0, None
            except (OSError, sqlite3.Error) as error:
                self._fail(error, now)
    @staticmethod
    def _fresh_column(field: str) -> str:
        """SQL for a field; a sample recorded as stale reads as NULL."""
        marker = HISTORY_SENSOR_MARKERS.get(field)
        limits = HISTORY_RANGES.get(field)
        inside = f' AND "{field}" BETWEEN {limits[0]} AND {limits[1]}' if limits else ""
        if marker:
            legacy = f'"{marker}" IS NULL OR ' if field in ("humidity", "co2", "outdoor_temp", "extract_temp", "exhaust_temp") else ""
            return f'CASE WHEN ({legacy}"{marker}" = 1){inside} THEN "{field}" END'
        if limits:
            return f'CASE WHEN "{field}" BETWEEN {limits[0]} AND {limits[1]} THEN "{field}" END'
        return f'"{field}"'
    MAX_RAW_SECONDS = 31 * 86400
    def rows(self, seconds: int, fields: tuple[str, ...], *, markers: bool = False, now: float | None = None) -> list[dict[str, object]]:
        """Raw one-minute samples (oldest first) of the last ``seconds`` for analyses.

        Read-only: a failed read never pauses the recording; ``read_error`` tells.
        Stored rows stay readable while recording is paused.
        With ``markers`` the freshness markers come along as recorded (1, 0 or None).
        """
        if not self.ready: return []
        known = (*HISTORY_FIELDS, *HISTORY_SENSOR_MARKERS.values())
        fields = tuple(field for field in fields if field in HISTORY_FIELDS)
        extra = tuple(HISTORY_SENSOR_MARKERS.values()) if markers else ()
        columns = ", ".join(["ts", *(f'{self._fresh_column(field)} AS "{field}"' for field in fields),
                             *(f'"{marker}"' for marker in extra if marker in known)])
        until = int(time.time() if now is None else now)
        since = until - max(0, min(int(seconds), self.MAX_RAW_SECONDS))
        try:
            with self.lock, self._connect() as db:
                db.row_factory = sqlite3.Row
                rows = db.execute(f"SELECT {columns} FROM samples WHERE ts >= ? AND ts <= ? ORDER BY ts", (since, until)).fetchall()
        except (OSError, sqlite3.Error) as error:
            if self.read_error is None: LOGGER.warning("History analysis read failed: %s", error)
            self.read_error = str(error)
            return []
        self.read_error = None
        return [dict(row) for row in rows]
    # Fields whose spread inside a bucket is worth showing (min/max band).
    HISTORY_SPREAD_FIELDS = ("heating_coil_after_temperature",)
    MAX_POINTS = 720
    def query(self, range_name: str) -> list[dict[str, object]]:
        """Samples for a range, averaged into at most MAX_POINTS time buckets.

        Averaging (instead of keeping every n-th row) keeps short swings in the
        mean, gives afterheat_active as the share of time the valve was open,
        and HISTORY_SPREAD_FIELDS also get their min/max per bucket.
        """
        if not self.ready: return []
        span = RANGES.get(range_name, RANGES["24h"])
        since = int(time.time()) - span
        bucket = max(self.sample_seconds, -(-span // self.MAX_POINTS))
        value = self._fresh_column
        columns = [
            (f'CASE WHEN MIN("{field}") = MAX("{field}") AND COUNT("{field}") = COUNT(*) '
             f'THEN MIN("{field}") END AS "{field}"') if field in ("afterheat_context", "afterheat_algorithm_code", "level_source_code") else
            f'MAX("{field}") AS "{field}"' if field in ("afterheat_safety_override", "unit_frost_protection") else
            f'AVG({value(field)}) AS "{field}"' for field in HISTORY_FIELDS]
        for field in self.HISTORY_SPREAD_FIELDS:
            columns.append(f'MIN({value(field)}) AS "{field}_min"')
            columns.append(f'MAX({value(field)}) AS "{field}_max"')
        sql = (f"SELECT CAST(MIN(ts) AS INTEGER) AS ts, {', '.join(columns)} FROM samples "
               "WHERE ts >= ? GROUP BY ts / ? ORDER BY ts")
        try:
            with self.lock, self._connect() as db:
                db.row_factory = sqlite3.Row
                rows = db.execute(sql, (since, bucket)).fetchall()
        except (OSError, sqlite3.Error) as error:
            # A failed read never pauses the recording (the next write tells if the disk is gone).
            if self.read_error is None: LOGGER.warning("History read failed: %s", error)
            self.read_error = str(error)
            return []
        self.read_error = None
        samples = []
        for row in rows:
            sample = {key: row[key] for key in row.keys()}
            for key, item in sample.items():
                if isinstance(item, float): sample[key] = round(item, 3)
            samples.append(sample)
        # A range starting mid-bucket includes both partial edge buckets.
        # Keep the newest points and enforce the advertised bound exactly.
        return samples[-self.MAX_POINTS:]

class DashboardHttpServer:
    """Serve the UI without exposing any write/control endpoint."""
    def __init__(self, host: str, port: int, state: dict[str, object], device_name: str, preheater_url: str | None, *, web_root: str | Path | None = None, history_path: str | Path = "/var/lib/dantherm-hch5-ha/history.sqlite3"):
        self.host, self.port, self.state, self.device_name, self.preheater_url = host, port, state, device_name, preheater_url
        self.web_root = Path(web_root or Path(__file__).with_name("webui")).resolve(); self.history = HistoryStore(history_path); self.server = None; self.thread = None
        self._preheater_cache = {}; self._preheater_last_fetch = 0.0; self._preheater_lock = threading.Lock()
        self._system_cache = {}; self._system_last_fetch = 0.0; self._cpu_sample = None
        self.auth = AuthManager(os.getenv("DANTHERM_WEBUI_AUTH_FILE","/var/lib/dantherm-hch5-ha/webui-auth.json")); self.admin_token = os.getenv("DANTHERM_REBOOT_TOKEN"); self.admin_url=os.getenv("DANTHERM_ADMIN_URL","http://127.0.0.1:4198")
        self.history_thread = None; self.history_stop = threading.Event()
        # Set by start(): from then on a background thread refreshes the 1-Wire
        # and system values, and a request only reads what it has cached.
        self.background_refresh = False; self.refresh_thread = None
    def _fetch_preheater(self) -> dict[str, object]:
        if not self.preheater_url: return {}
        with self._preheater_lock:
            now = time.monotonic()
            if self._preheater_cache and now - self._preheater_last_fetch < 10: return dict(self._preheater_cache)
            try:
                with urllib.request.urlopen(self.preheater_url, timeout=4) as response: payload = json.loads(response.read().decode("utf-8"))
            except (OSError, ValueError, urllib.error.URLError):
                payload = {**self._preheater_cache, "preheater_diagnostics_reachable": False}
                self._preheater_cache = payload; self._preheater_last_fetch = now; return dict(payload)
            if not isinstance(payload, dict): return {"preheater_diagnostics_reachable": False}
            payload["onewire_available"] = payload.pop("available", None)
            payload["preheater_diagnostics_reachable"] = True; self._preheater_cache = dict(payload); self._preheater_last_fetch = now; return payload
    def _cached_preheater(self) -> dict[str, object]:
        # A 1-Wire service that has not answered for a minute is shown as
        # unreachable rather than with its last temperatures.
        if time.monotonic() - self._preheater_last_fetch > PREHEATER_STALE_SECONDS:
            return {"preheater_diagnostics_reachable": False} if self.preheater_url else {}
        return dict(self._preheater_cache)
    def _auxiliary_values(self) -> dict[str, object]:
        """1-Wire and Pi system values for a snapshot.

        The 1-Wire service can take several seconds to answer and the system
        probe starts a dozen subprocesses. Neither may hold up /state.json,
        or the WebUI times out and shows the unit as offline. While the
        background refresher runs, only the caches are read here.
        """
        if not self.background_refresh:
            return {**self._fetch_preheater(), **self._system_snapshot()}
        return {**self._cached_preheater(), **self._system_cache}
    def snapshot(self) -> dict[str, object]:
        merged = self._compose_snapshot()
        # Without the background threads (tests, one-off use) history is
        # recorded inline as before; otherwise only the history thread writes.
        if not self.background_refresh: self.history.record(merged)
        return merged
    def _compose_snapshot(self) -> dict[str, object]:
        merged = dict(self.state); merged.update(self._auxiliary_values())
        merged = hide_stale_sensor_values(merged)
        age = merged.get("bus_last_frame_age")
        merged["available"] = merged.get("bus_traffic") is True and isinstance(age, (int, float)) and age <= 5
        merged["heat_recovery_efficiency_raw"] = merged.get("heat_recovery_efficiency")
        try:
            outdoor, extract, exhaust = (float(merged[key]) for key in ("outdoor_temp", "extract_temp", "exhaust_temp"))
            span = extract - outdoor
            recovery = (extract - exhaust) / span * 100 if abs(span) >= 0.5 and not merged.get("bypass_active") else None
            merged["heat_recovery_efficiency"] = round(recovery, 1) if recovery is not None and 0 <= recovery <= 105 else None
        except (KeyError, TypeError, ValueError):
            merged["heat_recovery_efficiency"] = None
        if merged.get("pi_cpu_temperature") is None: merged["pi_cpu_temperature"] = merged.get("system_cpu_temperature")
        return merged
    def _refresh_auxiliary(self) -> None:
        for refresh in (self._fetch_preheater, self._system_snapshot):
            try: refresh()
            except Exception:  # noqa: BLE001 - a failing probe must never stop the refresher
                LOGGER.exception("Background refresh failed: %s", getattr(refresh, "__name__", refresh))
    def start_background(self) -> None:
        """Start the auxiliary refresher and the history recorder."""
        self.background_refresh = True
        def refresh_auxiliary():
            while True:
                self._refresh_auxiliary()
                if self.history_stop.wait(AUXILIARY_REFRESH_SECONDS): return
        def record_history():
            while not self.history_stop.is_set():
                self.history.record(self.snapshot())
                self.record_additional_history()
                self.history_stop.wait(self.history.sample_seconds)
        self.history_stop.clear()
        self.refresh_thread = threading.Thread(target=refresh_auxiliary, name="dashboard-refresh", daemon=True); self.refresh_thread.start()
        self.history_thread = threading.Thread(target=record_history, name="dashboard-history", daemon=True); self.history_thread.start()
    def record_additional_history(self) -> None:
        """Optional companion history, recorded only by dashboard-history."""

    @staticmethod
    def _read(path: str) -> str | None:
        try: return Path(path).read_text(encoding="utf-8").rstrip("\x00\n ") or None
        except OSError: return None
    @staticmethod
    def _run(*args: str) -> str | None:
        try: return subprocess.run(list(args), capture_output=True, text=True, timeout=2, check=True).stdout.strip() or None
        except (OSError, subprocess.SubprocessError): return None
    def _system_snapshot(self) -> dict[str, object]:
        now = time.monotonic()
        if self._system_cache and now - self._system_last_fetch < 10: return dict(self._system_cache)
        data: dict[str, object] = {"system_hostname": socket.gethostname(), "system_os": platform.freedesktop_os_release().get("PRETTY_NAME"), "system_architecture": platform.machine(), "system_time": time.strftime("%Y-%m-%d %H:%M:%S %Z"), "system_timezone": self._read("/etc/timezone"), "system_cpu_frequency_mhz": None, "system_cpu_usage_percent": None, "system_kernel": platform.release(), "system_python_version": platform.python_version(), "system_model": self._read("/proc/device-tree/model"), "system_hch5_version": self._read(str(Path(__file__).resolve().parent / "VERSION")) or self._read(str(Path(__file__).resolve().parent.parent / "VERSION"))}
        cmdline = self._read("/proc/cmdline") or ""
        data["system_boot_mode"] = classify_boot_mode(cmdline)
        try: data["system_cpu_frequency_mhz"] = round(int(self._read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq") or 0) / 1000)
        except ValueError: pass
        try:
            fields = [int(value) for value in (self._read("/proc/stat") or "").splitlines()[0].split()[1:]]; total, idle = sum(fields), fields[3] + fields[4]
            if self._cpu_sample:
                total_delta, idle_delta = total - self._cpu_sample[0], idle - self._cpu_sample[1]
                if total_delta > 0: data["system_cpu_usage_percent"] = round((1 - idle_delta / total_delta) * 100, 1)
            self._cpu_sample = (total, idle)
        except (ValueError, IndexError): pass
        try:
            loads = os.getloadavg(); data.update({"system_load_1m": round(loads[0], 2), "system_load_5m": round(loads[1], 2), "system_load_15m": round(loads[2], 2), "system_cpu_count": os.cpu_count()})
        except OSError: pass
        try:
            uptime = float((self._read("/proc/uptime") or "").split()[0]); data["system_uptime_seconds"] = int(uptime); data["system_boot_time"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - uptime))
        except (ValueError, IndexError): pass
        try: data["system_cpu_temperature"] = round(int(self._read("/sys/class/thermal/thermal_zone0/temp") or "") / 1000, 1)
        except ValueError: data["system_cpu_temperature"] = None
        mem = {}
        try:
            for line in (self._read("/proc/meminfo") or "").splitlines():
                key, _, value = line.partition(":"); mem[key] = int(value.strip().split()[0])
            data["system_memory_total_bytes"] = mem.get("MemTotal", 0) * 1024
            data["system_memory_used_bytes"] = (mem.get("MemTotal", 0) - mem.get("MemAvailable", 0)) * 1024
            data["system_memory_used_percent"] = round(data["system_memory_used_bytes"] / data["system_memory_total_bytes"] * 100, 1) if data["system_memory_total_bytes"] else None
            data["system_swap_used_percent"] = round((mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)) / mem["SwapTotal"] * 100, 1) if mem.get("SwapTotal") else 0
        except (ValueError, IndexError): data["system_swap_used_percent"] = None
        try:
            usage = shutil.disk_usage("/"); data["system_root_total_gb"] = round(usage.total / 1073741824, 1); data["system_root_used_gb"] = round(usage.used / 1073741824, 1); data["system_root_free_gb"] = round(usage.free / 1073741824, 1); data["system_root_used_percent"] = round(usage.used / usage.total * 100, 1)
        except OSError: pass
        root = next((line.split() for line in (self._read("/proc/mounts") or "").splitlines() if len(line.split()) > 3 and line.split()[1] == "/"), None)
        if root: data.update({"system_root_source": root[0], "system_rootfs_type": root[2], "system_root_read_only": "ro" in root[3].split(",")})
        sub_cache = getattr(self, "_system_subproc_cache", None)
        sub_at = getattr(self, "_system_subproc_at", 0.0)
        if sub_cache is not None and 0.0 <= now - sub_at < 60.0:
            data.update(sub_cache)
        else:
            sub_data: dict[str, object] = {}
            route_text = self._run("/usr/sbin/ip", "-j", "route", "show", "default") or self._run("/usr/bin/ip", "-j", "route", "show", "default")
            try: route = json.loads(route_text or "[]")[0]
            except (ValueError, IndexError): route = {}
            interface = route.get("dev"); sub_data["network_interface"] = interface; sub_data["network_gateway"] = route.get("gateway"); sub_data["network_default_route"] = bool(route)
            if interface and all(ch.isalnum() or ch in "_.-" for ch in interface):
                addr_text = self._run("/usr/sbin/ip", "-j", "address", "show", "dev", interface) or self._run("/usr/bin/ip", "-j", "address", "show", "dev", interface)
                try: link = json.loads(addr_text or "[]")[0]
                except (ValueError, IndexError): link = {}
                ipv4 = next((item for item in link.get("addr_info", []) if item.get("family") == "inet"), {})
                base = f"/sys/class/net/{interface}"
                sub_data.update({"network_link_status": link.get("operstate"), "network_mac": link.get("address"), "network_ipv4": ipv4.get("local"), "network_prefix": ipv4.get("prefixlen"), "network_link_speed_mbps": self._read(f"{base}/speed"), "network_rx_bytes": self._read(f"{base}/statistics/rx_bytes"), "network_tx_bytes": self._read(f"{base}/statistics/tx_bytes"), "network_rx_errors": self._read(f"{base}/statistics/rx_errors"), "network_tx_errors": self._read(f"{base}/statistics/tx_errors")})
            resolv = self._read("/etc/resolv.conf") or ""; sub_data["network_dns"] = ", ".join(line.split()[1] for line in resolv.splitlines() if line.startswith("nameserver ")) or None
            stack = "unknown"
            for service, label in (("NetworkManager", "NetworkManager"), ("systemd-networkd", "systemd-networkd"), ("dhcpcd", "dhcpcd"), ("networking", "ifupdown")):
                if self._run("/usr/bin/systemctl", "is-active", service) == "active": stack = label; break
            sub_data["network_stack"] = stack
            onewire_service = os.getenv("DANTHERM_ONEWIRE_SERVICE")
            if not onewire_service:
                candidates = ("dantherm-passivelink-onewire.service", "dantherm-webui-onewire.service")
                onewire_service = next((name for name in candidates if self._run("/usr/bin/systemctl", "is-active", name) == "active"), candidates[0])
            for service, prefix in ((os.getenv("DANTHERM_GATEWAY_SERVICE","dantherm-webui-gateway.service"), "gateway"), (onewire_service, "onewire"), (os.getenv("DANTHERM_ADMIN_SERVICE","dantherm-webui-admin.service"), "admin"), ("ssh.service", "ssh")):
                output = self._run("/usr/bin/systemctl", "show", service, "-p", "ActiveState", "-p", "SubState", "-p", "MainPID", "-p", "NRestarts", "-p", "MemoryCurrent") or ""
                values = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
                for key, value in values.items(): sub_data[f"service_{prefix}_{key.lower()}"] = value
            try:
                with socket.create_connection(("127.0.0.1", 22), timeout=.3): sub_data["diagnostic_ssh_port_listening"] = True
            except OSError: sub_data["diagnostic_ssh_port_listening"] = False
            sub_data["diagnostic_failed_units"] = self._run("/usr/bin/systemctl", "--failed", "--no-legend", "--plain") or "Ingen"
            self._system_subproc_cache = dict(sub_data)
            self._system_subproc_at = now
            data.update(sub_data)
        self._system_cache, self._system_last_fetch = data, now; return dict(data)
    def start(self) -> None:
        dashboard = self
        class Handler(BaseHTTPRequestHandler):
            def _session(self): return dashboard.auth.authenticate_cookie(self.headers.get("Cookie",""))
            def _require_auth(self):
                session=self._session()
                if session is not None: return session
                self.send_response(401); self.send_header("Content-Type","application/json"); self.send_header("Content-Length","0"); self.end_headers(); return None
            def _read_json(self):
                try: return json.loads(self.rfile.read(min(int(self.headers.get("Content-Length","0")),4096)))
                except (ValueError,TypeError,json.JSONDecodeError): return None
            def _csrf(self,session): return session is not None and hmac.compare_digest(self.headers.get("X-CSRF-Token",""),session.get("csrf") or "")
            def do_GET(self):
                parsed = urlparse(self.path)
                if parsed.path == "/api/auth/status":
                    session=self._session(); self._json({"configured":dashboard.auth.configured(),"enabled":dashboard.auth.enabled(),"authenticated":session is not None,"username":session.get("username") if session else None,"csrf":session.get("csrf") if session else None}); return
                if parsed.path == "/manifest.webmanifest": self._file(dashboard.web_root / "manifest.webmanifest", "application/manifest+json; charset=utf-8"); return
                if parsed.path in ("/login","/setup"): self._file(dashboard.web_root / "login.html","text/html; charset=utf-8"); return
                if parsed.path in ("/assets/auth.css","/assets/auth.js","/assets/favicon.svg","/assets/apple-touch-icon.png","/assets/icon-192.png","/assets/icon-512.png","/assets/brand-mark.svg"):
                    target=dashboard.web_root/Path(parsed.path).name; self._file(target,ASSET_TYPES.get(target.suffix)); return
                if not dashboard.auth.configured(): self.send_response(302); self.send_header("Location","/setup"); self.end_headers(); return
                if self._session() is None and dashboard.auth.enabled(): self.send_response(302); self.send_header("Location","/login"); self.end_headers(); return
                if parsed.path in ("/", "/index.html"): self._file(dashboard.web_root / "index.html", "text/html; charset=utf-8")
                elif parsed.path in ("/state.json", "/api"): self._json(dashboard.snapshot())
                elif parsed.path == "/api/diagnostics/report": self._diagnostic_report()
                elif parsed.path == "/history.json":
                    name = parse_qs(parsed.query).get("range", ["24h"])[0]; self._json({"range": name, "samples": dashboard.history.query(name), "available": dashboard.history.available, "error": dashboard.history.error, "recording": dashboard.history.status()})
                elif parsed.path.startswith("/assets/"):
                    target = dashboard.web_root / Path(parsed.path).name; content_type = ASSET_TYPES.get(target.suffix); self._file(target, content_type) if content_type else self.send_error(404)
                else: self.send_error(404)
            def _diagnostic_report(self):
                if not dashboard.admin_token: return self.send_error(503,"Diagnostic helper unavailable")
                request=urllib.request.Request(f"{dashboard.admin_url.rstrip('/')}/diagnostics",headers={"Authorization":f"Bearer {dashboard.admin_token}"})
                try:
                    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,timeout=60) as response:
                        helper_payload=response.read(8*1024*1024+1); disposition=response.headers.get("Content-Disposition","")
                except (OSError,urllib.error.URLError): return self.send_error(503,"Diagnostic helper unavailable")
                if len(helper_payload)>8*1024*1024: return self.send_error(413,"Diagnostic report too large")
                snapshot=dashboard.snapshot(); safe_snapshot={key:("[REDACTED]" if any(word in key.lower() for word in ("token","password","secret","cookie","authorization")) else value) for key,value in snapshot.items()}
                state=json.dumps(safe_snapshot,indent=2,ensure_ascii=False,default=str).encode("utf-8")
                body=helper_payload+b"\n\n==================== PASSIVELINK CURRENT STATE ====================\n"+state+b"\n"
                filename="dantherm-debug.txt"
                if 'filename="' in disposition: filename=disposition.split('filename="',1)[1].split('"',1)[0]
                self.send_response(200); self.send_header("Content-Type","text/plain; charset=utf-8"); self.send_header("Content-Disposition",f'attachment; filename="{filename}"'); self.send_header("Cache-Control","no-store"); self.send_header("X-Content-Type-Options","nosniff"); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
            def do_POST(self):
                if self.path == "/api/auth/setup":
                    if dashboard.auth.configured(): return self._json_error(409,"Allerede konfigureret")
                    data=self._read_json() or {}
                    try: dashboard.auth.save(data.get("username",""),data.get("password",""),True)
                    except ValueError as error: return self._json_error(400,str(error))
                    sid,csrf=dashboard.auth.session(data["username"].strip()); return self._login_reply(sid,csrf)
                if self.path == "/api/auth/login":
                    data=self._read_json() or {}; ip=self.client_address[0]
                    if not dashboard.auth.allow_attempt(ip): return self._json_error(429,"For mange forsøg. Vent fem minutter.")
                    if not dashboard.auth.verify(data.get("username",""),data.get("password","")): dashboard.auth.failed(ip); return self._json_error(401,"Forkert brugernavn eller adgangskode")
                    sid,csrf=dashboard.auth.session(data["username"]); return self._login_reply(sid,csrf)
                session=self._require_auth()
                if session is None: return
                if not self._csrf(session): return self._json_error(403,"Ugyldig sikkerhedstoken")
                if self.path == "/api/auth/logout": dashboard.auth.logout(self.headers.get("Cookie","")); return self._json({"ok":True})
                if self.path == "/api/auth/settings":
                    data=self._read_json() or {}
                    try: dashboard.auth.update(data.get("current_password",""),data.get("username",""),data.get("password",""),data.get("enabled",True))
                    except PermissionError as error: return self._json_error(401,str(error))
                    except ValueError as error: return self._json_error(400,str(error))
                    return self._json({"ok":True})
                if self.path != "/api/admin/action" or not dashboard.admin_token: return self.send_error(405)
                body=json.dumps(self._read_json() or {}).encode()
                request=urllib.request.Request(f"{dashboard.admin_url.rstrip('/')}/action",data=body,method="POST",headers={"Authorization":f"Bearer {dashboard.admin_token}","Content-Type":"application/json"})
                try:
                    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,timeout=4) as response: payload=response.read(); status=response.status
                except urllib.error.HTTPError as error: payload=error.read(); status=error.code
                except OSError: return self.send_error(503,"Admin helper unavailable")
                self.send_response(status); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(payload))); self.end_headers(); self.wfile.write(payload)
            def _login_reply(self,sid,csrf):
                body=json.dumps({"ok":True,"csrf":csrf}).encode(); self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Set-Cookie",f"dantherm_session={sid}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200"); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
            def _json_error(self,status,message): self.send_response(status); body=json.dumps({"error":message}).encode(); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
            def _json(self, payload): self._body(json.dumps(payload, separators=(",", ":")).encode(), "application/json")
            def _file(self, path, content_type):
                try: body = path.read_bytes()
                except OSError: self.send_error(404); return
                self._body(body, content_type)
            def _body(self, body, content_type):
                self.send_response(200); self.send_header("Content-Type", content_type); self.send_header("Cache-Control", "no-store"); self.send_header("X-Content-Type-Options", "nosniff"); self.send_header("Content-Security-Policy", WEBUI_CSP); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            def log_message(self, format_, *args): LOGGER.debug(format_, *args)
        self.server = ThreadingHTTPServer((self.host, self.port), Handler); self.thread = threading.Thread(target=self.server.serve_forever, name="dashboard-http", daemon=True); self.thread.start()
        self.start_background()
        LOGGER.info("Web-dashboard lytter på %s:%s", self.host, self.port)
    def stop(self):
        self.history_stop.set()
        if self.server: self.server.shutdown(); self.server.server_close(); self.server = None
        if self.thread: self.thread.join(timeout=2); self.thread = None
        if self.history_thread: self.history_thread.join(timeout=2); self.history_thread = None
        if self.refresh_thread: self.refresh_thread.join(timeout=5); self.refresh_thread = None
        self.background_refresh = False
