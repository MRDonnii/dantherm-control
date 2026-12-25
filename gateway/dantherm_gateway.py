#!/usr/bin/env python3
"""Dantherm HCH5/HAC1 RS485 -> MQTT gateway.

Programmet aflytter den eksisterende Modbus RTU-trafik mellem HAC1 og
hovedprintet. Det publicerer verificerede værdier og skriver kun via særskilt
verificerede og readback-beskyttede registersekvenser.
"""

from __future__ import annotations

import argparse
import contextlib
import html
import json
import logging
import math
import os
import queue
import selectors
import shutil
import signal
import socket
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import paho.mqtt.client as mqtt
import serial
import yaml

from controller_core import FROST_LOCK_OUTDOOR_WORD_CAP_C, HardwareAdapter
from controller_dashboard_server import ControllerDashboardHttpServer
from controller_runtime import ControllerRuntime
from sensor_freshness import SENSOR_SAMPLE_TIMESTAMPS, CONTROL_SENSOR_TIMESTAMPS, fresh_sensor_value, sensor_sample_age
from diagnostics import WATCHDOG_RESTART_FILE, record_watchdog_restart
from hardware_profile import ANSWER_KEY as HAC1_ANSWER_KEY, PROBE_SECONDS as HAC1_PROBE_SECONDS
from unit_frost import readback_frost

LOG = logging.getLogger("dantherm_gateway")
# Watchdog: a running controller must finish a cycle this often; the first
# cycle gets longer for MQTT and startup. After a watchdog exit the process is
# killed hard if the cleanup has not finished in HARD_EXIT_SECONDS.
CONTROLLER_STALL_SECONDS = 120.0
# The serial main loop normally turns over in well under a second; its longest
# legitimate step (a queued hardware action plus block reads) is a few seconds.
MAIN_LOOP_STALL_SECONDS = 90.0
MAIN_LOOP_WATCHDOG_INTERVAL_SECONDS = 5.0
# A write on a healthy RS485 adapter takes milliseconds; never block forever.
SERIAL_WRITE_TIMEOUT_SECONDS = 1.0
CONTROLLER_HARDWARE_TIMEOUT_SECONDS = 4.0
# A dead USB adapter never comes back on the same handle: exit after 2 s of
# consecutive read errors so systemd reopens the port in ~3 s.
SERIAL_LOST_SECONDS = 2.0
MAIN_LOOP_WARNING_REPEAT_SECONDS = 60.0
# An MKII on RS485 that stays silent for this long triggers a clean restart.
MK2_SILENT_SECONDS = 120.0
# The duplicate filter only needs frames from the last dedupe window.
SNIFFER_LAST_SEEN_PRUNE_AT = 256
CONTROLLER_FIRST_CYCLE_GRACE_SECONDS = 300.0
HARD_EXIT_SECONDS = 20.0
EXIT_LOCK_TIMEOUT_SECONDS = 2.0

# High-frequency measurements can change every few seconds. Keep them at
# DEBUG so journald remains useful for lifecycle events and real faults.
INFO_STATE_KEYS = {
    "availability",
    "bus_traffic",
    "control_status",
    "gateway_mode",
    "hac1_connected",
    "operating_mode",
    "current_level",
    "bypass_active",
    "bypass_raw",
    "bypass_travel_direction",
    "fireplace",
    "standby",
    "night_mode",
    "filter_status",
    "filter_alarm",
}
KNOWN_SLAVES = {1, 0x40}
# FC04 register 7 is the damper's status, not its position (captured on the
# live HCH5 2026-09-23): 0 closed, 64 opening, 32 closing, 255 open. The unit
# runs the damper for a fixed ~180 s in either direction.
BYPASS_TRAVEL_CODES = {64: "opening", 32: "closing"}
FIREPLACE_DURATION_SECONDS = 15 * 60
FILTER_INTERVAL_MIN_DAYS = 90
FILTER_INTERVAL_MAX_DAYS = 360
# HAC1 block 1024 (slave 1, FC3, 6 words) holds the unit's own filter counter,
# verified 2026-10-02 with the reset button on the unit: [1, period months,
# life (255 = 100 %), hours since reset, 0, 0]. The button reset it from
# [1, 12, 249, 235] to [1, 12, 255, 0] with nothing on the bus; a power cut
# leaves it alone. Life falls by one per period/255 (34.4 h at 12 months),
# like FILTER_LIFE on the Dantherm-built Danfoss Air units.
FILTER_HOURS_PER_MONTH = 730
FILTER_UNIT_FRESH_SECONDS = 3 * 3600
CONTROL_STEPS = {
    "manual_1": (25, 13),
    "manual_2": (55, 43),
    "manual_3": (85, 73),
    "boost": (100, 88),
}
MODE_LABELS = {
    "auto": "AUTO",
    "manual_1": "Trin 1",
    "manual_2": "Trin 2",
    "manual_3": "Trin 3",
    "boost": "Boost",
}
MODE_COMMANDS = {label.lower(): mode for mode, label in MODE_LABELS.items()}
MODE_COMMANDS.update({mode: mode for mode in MODE_LABELS})
LEVEL_TARGETS = {
    "OFF (Trin 0)": (0, 0),
    "Trin 1": (25, 13),
    "Trin 2": (55, 43),
    "Trin 3": (85, 73),
    "Boost": (100, 88),
}


def decode_temperature(raw: int) -> float | None:
    """Decode a Dantherm temperature register (signed hundredths of a degree).

    Negative temperatures arrive as two's complement (−0.01 °C = 0xFFFF). Read
    unsigned they became 655.35 °C as soon as it froze. 0x7FFF/0x8000 mean no
    sensor, and values outside −35..100 °C are treated as invalid.
    """
    if raw in (0x7FFF, 0x8000):
        return None
    value = (raw - 65536 if raw >= 32768 else raw) / 100.0
    return value if -35 <= value <= 100 else None


def temperature_in(raw: int, low: float, high: float) -> float | None:
    """Signed decode plus a plausibility window for one particular sensor."""
    value = decode_temperature(raw)
    return value if value is not None and low <= value <= high else None


# Plausible windows for the registers whose frames can be misidentified on the
# passive bus. Outdoor air (T1) and exhaust (T4) really go below zero; indoor
# air and the air after the coil do not drop below +5 °C in normal running, but
# the after-coil air and the coil's water-side frost sensor are kept visible
# down to −35 °C, because a low value there is exactly the frost danger.
PASSIVE_180_WINDOWS = {
    "outdoor_temp": (-35.0, 40.0),
    "supply_temp": (5.0, 40.0),
    "extract_temp": (5.0, 40.0),
    "exhaust_temp": (-35.0, 40.0),
    "hrc2_t5_temperature": (5.0, 40.0),
}
T2AH_WINDOW = (-35.0, 40.0)
# The unit's extract-air temperature (T3) under both names; see Gateway.publish.
T3_KEYS = ("extract_temp", "extract_temperature")
FROST_SENSOR_WINDOW = (-35.0, 60.0)

# HAC1 sometimes reports its NTC inputs (205 T2AH, 206 frost sensor) several
# degrees too WARM for 3-9 s, often both at once (seen several times a day; CRC-
# valid replies, so not a decoding error). Such glitches are always upward, so
# the published value is the lowest raw reading of the last SPIKE_WINDOW_SECONDS:
# a glitch shorter than the window never shows, a real drop (e.g. towards frost)
# shows at once, and a real rise is delayed by at most the window and can never
# freeze. Readings already older than the window do not count.
SPIKE_FILTERS = {
    "heating_coil_after_temperature": (2.0, "t2ah"),
    "heating_coil_frost_temperature": (1.5, "frost"),
}
SPIKE_WINDOW_SECONDS = 15.0


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


class DirectionCapture:
    """Non-blocking serial-boundary capture with independent RX framing."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.records: queue.SimpleQueue[dict | None] = queue.SimpleQueue()
        self.running = False
        self.thread: threading.Thread | None = None
        self.rx_buffer = bytearray()
        self.recent_tx: deque[tuple[int, bytes, str]] = deque(maxlen=64)
        self.path: Path | None = None

    @staticmethod
    def _timestamp() -> tuple[int, str]:
        return time.monotonic_ns(), datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _fields(frame: bytes) -> dict[str, object]:
        result: dict[str, object] = {
            "slave": frame[0] if frame else None,
            "function": frame[1] if len(frame) > 1 else None,
            "raw_hex": frame.hex(" "),
            "crc_ok": len(frame) >= 4
            and crc16(frame[:-2]) == int.from_bytes(frame[-2:], "little"),
            "frame_length": len(frame),
        }
        if len(frame) >= 6 and frame[1] == 6:
            result["frame_kind"] = "request_or_response"
            result.update(
                register=int.from_bytes(frame[2:4], "big"),
                value=int.from_bytes(frame[4:6], "big"),
            )
        elif len(frame) >= 6 and frame[1] in (3, 4):
            is_response = len(frame) > 8 and frame[2] == len(frame) - 5
            result["frame_kind"] = "response" if is_response else "request"
            if is_response:
                result["byte_count"] = frame[2]
                result["payload"] = frame[3:-2].hex(" ")
            else:
                result.update(
                    start_register=int.from_bytes(frame[2:4], "big"),
                    count=int.from_bytes(frame[4:6], "big"),
                )
        elif len(frame) >= 6 and frame[1] == 16:
            is_request = len(frame) > 8
            result["frame_kind"] = "request" if is_request else "response"
            result.update(
                start_register=int.from_bytes(frame[2:4], "big"),
                count=int.from_bytes(frame[4:6], "big"),
            )
            if is_request:
                result["payload"] = frame[7:-2].hex(" ")
        return result

    @staticmethod
    def _frame_length(buffer: bytearray) -> int | None:
        if len(buffer) < 5:
            return None
        function = buffer[1]
        candidates: list[int] = []
        if function in (3, 4):
            byte_count = buffer[2]
            if 0 < byte_count <= 250 and byte_count % 2 == 0:
                candidates.append(5 + byte_count)
            candidates.append(8)
        elif function == 6:
            candidates.append(8)
        elif function == 16:
            if len(buffer) >= 7:
                count = int.from_bytes(buffer[4:6], "big")
                byte_count = buffer[6]
                if byte_count == count * 2 and 0 < byte_count <= 246:
                    candidates.append(9 + byte_count)
            candidates.append(8)
        for length in candidates:
            if len(buffer) >= length and crc16(buffer[: length - 2]) == int.from_bytes(
                buffer[length - 2 : length], "little"
            ):
                return length
        return -1 if len(buffer) >= max(candidates, default=5) else None

    def start(self) -> None:
        if self.running:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.path = self.directory / f"direction-{stamp}.jsonl"
        from sniffer import prune_captures

        prune_captures([*self.directory.glob("direction-*.jsonl"), self.path])
        self.started_monotonic = time.monotonic()
        self.running = True
        self.thread = threading.Thread(
            target=self._writer, name="rs485-direction-capture", daemon=True
        )
        self.thread.start()
        LOG.info("Direction-aware capture startet: %s", self.path)

    def stop(self) -> None:
        if not self.running:
            return
        self.running = False
        self.records.put(None)
        if self.thread is not None:
            self.thread.join(timeout=3)
        LOG.info("Direction-aware capture stoppet: %s", self.path)

    def _writer(self) -> None:
        assert self.path is not None
        from sniffer import CAPTURE_MAX_BYTES, CAPTURE_MAX_SECONDS

        written = 0
        with self.path.open("a", encoding="utf-8", buffering=1) as output:
            while True:
                record = self.records.get()
                if record is None:
                    break
                line = json.dumps(record, separators=(",", ":")) + "\n"
                output.write(line)
                written += len(line)
                if (written >= CAPTURE_MAX_BYTES
                        or time.monotonic() - getattr(self, "started_monotonic", time.monotonic()) >= CAPTURE_MAX_SECONDS):
                    # A forgotten capture stops by itself before it fills the SD card.
                    self.running = False
                    LOG.warning("Direction-aware capture stoppet automatisk (grænse nået): %s", self.path)
                    break

    def record_tx(self, data: bytes, reason: str) -> None:
        if not self.running:
            return
        monotonic_ns, wall = self._timestamp()
        self.recent_tx.append((monotonic_ns, data, reason))
        self.records.put(
            {
                "record_type": "frame",
                "monotonic_ns": monotonic_ns,
                "wall_clock": wall,
                "direction": "TX-GATEWAY",
                "source": reason,
                "echo_candidate": False,
                **self._fields(data),
            }
        )

    def record_rx(self, data: bytes) -> None:
        if not self.running or not data:
            return
        monotonic_ns, wall = self._timestamp()
        self.records.put(
            {
                "record_type": "raw_chunk",
                "monotonic_ns": monotonic_ns,
                "wall_clock": wall,
                "direction": "RX",
                "source": "SERIAL_READ",
                "raw_hex": data.hex(" "),
                "frame_length": len(data),
            }
        )
        self.rx_buffer.extend(data)
        while len(self.rx_buffer) >= 5:
            length = self._frame_length(self.rx_buffer)
            if length is None:
                break
            if length < 0:
                del self.rx_buffer[0]
                continue
            frame = bytes(self.rx_buffer[:length])
            del self.rx_buffer[:length]
            echo_reason = None
            echo_delta_ns = None
            for tx_ns, tx_frame, reason in reversed(self.recent_tx):
                delta = monotonic_ns - tx_ns
                if delta > 100_000_000:
                    break
                if tx_frame == frame:
                    echo_reason = reason
                    echo_delta_ns = delta
                    break
            self.records.put(
                {
                    "record_type": "frame",
                    "monotonic_ns": monotonic_ns,
                    "wall_clock": wall,
                    "direction": "RX",
                    "source": "SERIAL_READ",
                    "echo_candidate": echo_reason is not None,
                    "echo_of_source": echo_reason,
                    "echo_delta_ns": echo_delta_ns,
                    **self._fields(frame),
                }
            )


class ReadOnlyTcpMirror:
    """Mirror inbound serial bytes to TCP clients, never TCP back to RS485."""

    def __init__(self, host: str, port: int, max_clients: int = 4):
        self.host = host
        self.port = port
        self.max_clients = max_clients
        self.selector = selectors.DefaultSelector()
        self.clients: set[socket.socket] = set()
        self.lock = threading.Lock()
        self.running = False
        self.listener: socket.socket | None = None
        self.thread: threading.Thread | None = None

    def start(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((self.host, self.port))
        listener.listen(self.max_clients)
        listener.setblocking(False)
        self.listener = listener
        self.selector.register(listener, selectors.EVENT_READ)
        self.running = True
        self.thread = threading.Thread(
            target=self._serve, name="rs485-read-only-tcp", daemon=True
        )
        self.thread.start()
        LOG.info("Read-only RS485 TCP-spejl lytter på %s:%s", self.host, self.port)

    def _drop(self, client: socket.socket):
        with self.lock:
            self.clients.discard(client)
        try:
            self.selector.unregister(client)
        except Exception:
            pass
        try:
            client.close()
        except OSError:
            pass

    def _serve(self):
        while self.running:
            try:
                events = self.selector.select(timeout=0.5)
            except (OSError, ValueError):
                break
            for key, _ in events:
                if key.fileobj is self.listener:
                    try:
                        client, address = self.listener.accept()
                        client.setblocking(False)
                    except OSError:
                        continue
                    with self.lock:
                        if len(self.clients) >= self.max_clients:
                            client.close()
                            continue
                        self.clients.add(client)
                    self.selector.register(client, selectors.EVENT_READ)
                    LOG.debug("TCP-læser tilsluttet fra %s", address[0])
                    continue

                client = key.fileobj
                try:
                    received = client.recv(1024)
                except BlockingIOError:
                    continue
                except OSError:
                    received = b""
                if received:
                    # This service has deliberately no path to serial.write().
                    LOG.warning("Afviser data fra TCP-klient; forbindelsen lukkes")
                self._drop(client)

    def broadcast(self, data: bytes):
        if not data:
            return
        with self.lock:
            clients = tuple(self.clients)
        for client in clients:
            try:
                client.sendall(data)
            except (BlockingIOError, BrokenPipeError, ConnectionResetError, OSError):
                self._drop(client)

    def stop(self):
        self.running = False
        with self.lock:
            clients = tuple(self.clients)
        for client in clients:
            self._drop(client)
        if self.listener is not None:
            try:
                self.selector.unregister(self.listener)
            except Exception:
                pass
            self.listener.close()
            self.listener = None
        if self.thread is not None:
            self.thread.join(timeout=2)
        self.selector.close()


class DashboardHttpServer:
    """Serve one merged, human-readable status page for the whole gateway.

    Combines the decoded RS485 state (self.state, populated regardless of
    whether MQTT is enabled) with a live fetch of the optional Pi/water
    diagnostics endpoint, so everything is visible on a single port instead
    of being split across 4196 (raw RS485 TCP) and 4197 (onewire JSON).
    """

    def __init__(
        self,
        host: str,
        port: int,
        state: dict[str, object],
        device_name: str,
        preheater_url: str | None,
    ):
        self.host = host
        self.port = port
        self.state = state
        self.device_name = device_name
        self.preheater_url = preheater_url
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    def start(self):
        dashboard = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                if self.path in ("/", "/index.html"):
                    body = dashboard.render_html().encode("utf-8")
                    content_type = "text/html; charset=utf-8"
                elif self.path in ("/state.json", "/api"):
                    body = json.dumps(
                        dashboard.snapshot(), separators=(",", ":")
                    ).encode("utf-8")
                    content_type = "application/json"
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format_: str, *args) -> None:
                LOG.debug(format_, *args)

        server = ThreadingHTTPServer((self.host, self.port), Handler)
        self.server = server
        self.thread = threading.Thread(
            target=server.serve_forever, name="dashboard-http", daemon=True
        )
        self.thread.start()
        LOG.info("Web-dashboard lytter på %s:%s", self.host, self.port)

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self.thread is not None:
            self.thread.join(timeout=2)
            self.thread = None

    def _fetch_preheater(self) -> dict[str, object]:
        if not self.preheater_url:
            return {}
        try:
            with urllib.request.urlopen(self.preheater_url, timeout=2) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (OSError, ValueError, urllib.error.URLError):
            return {"preheater_diagnostics_reachable": False}
        if not isinstance(payload, dict):
            return {"preheater_diagnostics_reachable": False}
        payload["preheater_diagnostics_reachable"] = True
        return payload

    def snapshot(self) -> dict[str, object]:
        merged = dict(self.state)
        merged.update(self._fetch_preheater())
        return merged

    @staticmethod
    def _label(key: str) -> str:
        return key.replace("_", " ").capitalize()

    @staticmethod
    def _format(value: object) -> str:
        if isinstance(value, bool):
            return "Ja" if value else "Nej"
        if value is None:
            return "-"
        return html.escape(str(value))

    def render_html(self) -> str:
        data = self.snapshot()
        rows = "\n".join(
            f"<tr><td>{html.escape(self._label(key))}</td><td>{self._format(value)}</td></tr>"
            for key, value in sorted(data.items())
        )
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        return f"""<!DOCTYPE html>
<html lang="da">
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="5">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(self.device_name)} - status</title>
<style>
  body {{ font-family: system-ui, sans-serif; background: #111; color: #eee; margin: 2rem; }}
  h1 {{ font-weight: 600; }}
  table {{ border-collapse: collapse; width: 100%; max-width: 720px; }}
  td {{ padding: 0.4rem 0.8rem; border-bottom: 1px solid #333; }}
  td:first-child {{ color: #9ad; white-space: nowrap; }}
  caption {{ text-align: left; color: #888; margin-bottom: 0.5rem; font-weight: normal; }}
  a {{ color: #9ad; }}
</style>
</head>
<body>
<h1>{html.escape(self.device_name)}</h1>
<table>
<caption>Opdateres automatisk hvert 5. sekund &mdash; {timestamp} &mdash; <a href="/state.json">rå JSON</a></caption>
{rows}
</table>
</body>
</html>
"""


class RtuSniffer:
    def __init__(self, port: str, baudrate: int, parity: str, deduplicate_ms: int):
        self.port = port
        self.baudrate = baudrate
        self.parity = parity
        self.dedupe_s = deduplicate_ms / 1000.0
        self.buffer = bytearray()
        self.last_seen: dict[bytes, float] = {}

    def open(self) -> serial.Serial:
        ser = serial.Serial(
            self.port,
            self.baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_EVEN if self.parity.upper() == "E" else serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.05,
            write_timeout=SERIAL_WRITE_TIMEOUT_SECONDS,
            exclusive=True,
        )
        # FTDI control lines holdes passive. Der kaldes aldrig write().
        try:
            ser.rts = False
            ser.dtr = False
        except (AttributeError, OSError):
            pass
        return ser

    def feed(self, data: bytes):
        self.buffer.extend(data)
        offset = 0
        while offset + 5 <= len(self.buffer):
            if self.buffer[offset] not in KNOWN_SLAVES:
                offset += 1
                continue
            fn = self.buffer[offset + 1]
            lengths: list[int] = []
            if fn in (3, 4):
                lengths.append(8)  # request
                byte_count = self.buffer[offset + 2]
                if byte_count and byte_count <= 250 and byte_count % 2 == 0:
                    lengths.insert(0, 5 + byte_count)  # response
            elif fn in (6, 16):
                lengths.append(8)
            else:
                offset += 1
                continue

            frame = None
            for length in lengths:
                if offset + length > len(self.buffer):
                    continue
                candidate = bytes(self.buffer[offset : offset + length])
                if crc16(candidate[:-2]) == int.from_bytes(candidate[-2:], "little"):
                    frame = candidate
                    break
            if frame is None:
                offset += 1
                continue
            offset += len(frame)
            now = time.monotonic()
            previous = self.last_seen.get(frame, 0.0)
            self.last_seen[frame] = now
            if now - previous >= self.dedupe_s:
                yield frame

        if offset:
            del self.buffer[:offset]
        if len(self.buffer) > 1024:
            del self.buffer[:-16]
        if len(self.last_seen) > SNIFFER_LAST_SEEN_PRUNE_AT:
            cutoff = time.monotonic() - self.dedupe_s
            self.last_seen = {key: seen for key, seen in self.last_seen.items() if seen >= cutoff}


class Gateway:
    def __init__(self, config: dict):
        self.cfg = config
        self.mqtt_enabled = bool(config.get("mqtt", {}).get("enabled", True))
        self.prefix = config["mqtt"].get("topic_prefix", "dantherm").rstrip("/")
        self.discovery = config["mqtt"].get("discovery_prefix", "homeassistant").rstrip("/")
        self.device_id = config["device"].get("id", "dantherm_hch5")
        self.device_name = config["device"].get("name", "Dantherm HCH5")
        self.retain = bool(config["mqtt"].get("retain", True))
        self.state_lock = threading.RLock()
        self.state: dict[str, object] = {"sensor_freshness_tracking": True}
        serial_cfg = config.get("serial", {})
        # On by default; serial.spike_filter_enabled (or the older
        # t2ah_spike_filter_enabled) set to false turns it off.
        self.t2ah_spike_filter_enabled = bool(serial_cfg.get(
            "spike_filter_enabled", serial_cfg.get("t2ah_spike_filter_enabled", True)))
        self.state["t2ah_spike_filter_enabled"] = self.t2ah_spike_filter_enabled
        # key -> recent (monotonic time, raw value) readings for the spike filter
        self._spike_window: dict[str, list[tuple[float, float]]] = {}
        self.running = True
        self.last_manual_write = 0.0
        self.control_enabled = bool(config.get("control", {}).get("enabled", False))
        self.fireplace_enabled = bool(
            config.get("control", {}).get("fireplace_enabled", False)
        )
        self.active_reads_enabled = bool(
            config.get("serial", {}).get("active_reads_enabled", False)
        )
        self.master_mode = bool(config.get("serial", {}).get("master_mode", False))
        capture_cfg = config.get("diagnostic_capture", {})
        self.direction_capture = DirectionCapture(
            Path(capture_cfg.get("directory", "/var/lib/dantherm-hch5-ha/direction-captures"))
        )
        self.capture_toggle_requested = False
        self.controller_reload_requested = False
        self.control_queue: queue.SimpleQueue[str] = queue.SimpleQueue()
        self.controller_hardware_queue: queue.SimpleQueue[tuple[str, object, threading.Event, dict]] = queue.SimpleQueue()
        self.fireplace_queue: queue.SimpleQueue[bool] = queue.SimpleQueue()
        self.filter_reset_queue: queue.SimpleQueue[bool] = queue.SimpleQueue()
        self.filter_interval_queue: queue.SimpleQueue[int] = queue.SimpleQueue()
        self.override_mode: str | None = None
        self.restore_pair: tuple[int, int] | None = None
        self.startup_mode: str | None = None
        self.external_mode: str | None = None
        self.pending_external_auto_until = 0.0
        self.pending_external_manual3_until = 0.0
        self.auto_command_pending = False
        self.auto_command_until = 0.0
        self.auto_command_start_pair: tuple[int, int] | None = None
        self.control_state_path = Path(
            config.get("control", {}).get(
                "state_file", "/var/lib/dantherm-hch5-ha/control-state.json"
            )
        )
        self.fireplace_state_path = Path(
            config.get("control", {}).get(
                "fireplace_state_file",
                "/var/lib/dantherm-hch5-ha/fireplace-state.json",
            )
        )
        self.external_mode_state_path = Path(
            config.get("control", {}).get(
                "external_mode_state_file",
                "/var/lib/dantherm-hch5-ha/external-mode-state.json",
            )
        )
        self.fireplace_gateway_active = False
        self.fireplace_restore: tuple[int, int, int, int] | None = None
        # Controlled overpressure (1.14.0-beta.42): the supply percent written inside the
        # fireplace pattern instead of the one the fireplace started with (None = that one).
        self.fireplace_supply_override: int | None = None
        self.fireplace_until_monotonic = 0.0
        self.fireplace_until_epoch = 0.0
        self.startup_fireplace: dict | None = None
        self.last_fireplace_write = 0.0
        # Unit off (standby): the HRC2/HCP4 standby pattern, rewritten every second.
        self.standby_gateway_active = False
        self.standby_restore: tuple[int, int, int, int] | None = None
        self.last_standby_write = 0.0
        self.special_mode_flag: int | None = None
        self.filter_enabled = bool(config.get("filter", {}).get("enabled", False))
        self.filter_state_path = Path(
            config.get("filter", {}).get(
                "state_file", "/var/lib/dantherm-hch5-ha/filter-state.json"
            )
        )
        self.filter_reset_epoch = time.time()
        self.filter_interval_days = FILTER_INTERVAL_MAX_DAYS
        self.last_filter_publish = 0.0
        self.last_override_write = 0.0
        self.last_control_verify = 0.0
        self.last_afterheat_poll = 0.0
        self.last_afterheat_temperature_refresh = 0.0
        self.last_unit_supply_feed = 0.0
        self.last_afterheat_block_at: float | None = None
        self.last_hrc2_t5_poll = 0.0
        self.last_temperature_snapshot_poll = 0.0
        self.last_bypass_request_poll = 0.0
        self.last_bus_frame = 0.0
        self.reader_started_at = 0.0
        self.last_bus_health_publish = 0.0
        self.last_master_poll = 0.0
        self.filter_command_until = 0.0
        # Latest block 1024 from the unit: months, life (0..255), hours, time read.
        self.filter_unit: dict[str, float] | None = None
        self.last_explicit_mode_command = 0.0
        self.pending_night_transition_until = 0.0
        self.night_mode_state_path = Path(
            config.get("state", {}).get(
                "night_mode_file",
                "/var/lib/dantherm-hch5-ha/night-mode-state.json",
            )
        )
        self.night_mode_active: bool | None = None
        self.hold_interval = float(config.get("control", {}).get("hold_interval_seconds", 0.8))
        self.load_control_state()
        self.load_external_mode_state()
        self.load_fireplace_state()
        self.load_filter_state()
        self.load_night_mode_state()

        controller_cfg = config.get("controller", {})
        self.controller = ControllerRuntime(
            gateway_state=self.state,
            hardware=HardwareAdapter(
                write_fan_pair=lambda extract, supply: self.queue_controller_hardware("fan_pair", (extract, supply)),
                set_bypass=lambda value: self.queue_controller_hardware("bypass", str(value)),
                set_fireplace=lambda enabled: self.queue_controller_hardware("fireplace", bool(enabled)),
                set_afterheat_setpoint=lambda value: self.queue_controller_hardware("afterheat_setpoint", value),
                set_standby=lambda enabled: self.queue_controller_hardware("standby", bool(enabled)),
                set_fireplace_supply=lambda percent: self.queue_controller_hardware("fireplace_supply", percent),
                standby_active=lambda: self.standby_gateway_active,
            ),
            state_path=controller_cfg.get("state_file", "/var/lib/dantherm-hch5-ha/controller.json"),
            tick_seconds=float(controller_cfg.get("tick_seconds", 2.0)),
        )

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{self.device_id}_gateway")
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message
        user = os.getenv("MQTT_USER") or config["mqtt"].get("username")
        if user:
            password = os.getenv("MQTT_PASS") or config["mqtt"].get("password")
            self.client.username_pw_set(user, password)
        self.client.will_set(f"{self.prefix}/availability", "offline", retain=True)

    def queue_controller_hardware(self, action: str, value: object):
        """Serialize controller writes onto the gateway's sole RS485 thread."""
        done = threading.Event()
        result: dict[str, object] = {}
        # The caller gives up after the timeout; the serial thread must then
        # not carry the stale request out later (result "expired").
        result["deadline"] = time.monotonic() + CONTROLLER_HARDWARE_TIMEOUT_SECONDS
        self.controller_hardware_queue.put((action, value, done, result))
        if not done.wait(CONTROLLER_HARDWARE_TIMEOUT_SECONDS):
            raise TimeoutError(f"controller hardware timeout: {action}")
        if result.get("error"):
            raise RuntimeError(str(result["error"]))
        return result.get("value")

    def process_controller_hardware(self, ser: serial.Serial):
        while not self.controller_hardware_queue.empty():
            action, value, done, result = self.controller_hardware_queue.get()
            deadline = result.pop("deadline", None)
            if deadline is not None and time.monotonic() > deadline:
                result["error"] = "expired"
                state = getattr(self, "state", None)
                if isinstance(state, dict):
                    state["controller_hardware_expired"] = int(state.get("controller_hardware_expired") or 0) + 1
                LOG.warning("Udløbet styrekommando sprunget over: %s", action)
                done.set()
                continue
            try:
                bridge = getattr(self, "mk2_bridge", None)
                if bridge is not None:
                    # HCH5 MKII: the unit's own controller carries out the action.
                    result["value"] = bridge.apply(action, value)
                elif action == "fan_pair":
                    extract, supply = value
                    if getattr(self, "fireplace_gateway_active", False) and int(extract) > 0:
                        raise RuntimeError("fan_pair rejected while fireplace is active")
                    self.write_pair(ser, int(extract), int(supply))
                    self.written_fan_pair = (int(extract), int(supply))
                    actual = self.read_fan_pair(ser)
                    if actual is not None and actual[0] == int(extract) and actual[1] < int(supply):
                        # Suspect lost write to register 67: retry reg 67 once before judging.
                        self.write_one(ser, 67, int(supply))
                        actual = self.read_fan_pair(ser)
                    if actual != (int(extract), int(supply)) and not self.update_unit_frost_protection(actual):
                        raise RuntimeError(f"fan readback mismatch: {actual}")
                    self.publish("fan_extract_percent", actual[0])
                    self.publish("fan_supply_percent", actual[1])
                    result["value"] = actual
                elif action == "fireplace":
                    if value and self.fireplace_gateway_active:
                        # The controller confirms a running fireplace: push the
                        # safety timer on, so it only ends one the controller forgot.
                        self.extend_fireplace()
                    elif value:
                        self.adopt_or_clear_saved_fireplace(ser, keep=True)
                        if not self.fireplace_gateway_active:
                            self.start_fireplace(ser)
                        if not self.fireplace_gateway_active:
                            raise RuntimeError("verified fireplace sequence rejected")
                    elif self.fireplace_gateway_active:
                        self.stop_fireplace(ser)
                    else:
                        # After a restart the unit may still be in a fireplace
                        # pattern the gateway no longer knows: put it back.
                        self.adopt_or_clear_saved_fireplace(ser, keep=False)
                    result["value"] = self.fireplace_gateway_active
                elif action == "fireplace_supply":
                    result["value"] = self.set_fireplace_supply(ser, value)
                elif action == "standby":
                    if value and not self.standby_gateway_active:
                        self.start_standby(ser)
                    elif not value and self.standby_gateway_active:
                        self.stop_standby(ser)
                    result["value"] = self.standby_gateway_active
                elif action == "bypass":
                    result["value"] = self.write_bypass_request(ser, str(value))
                elif action == "afterheat_setpoint":
                    result["value"] = self.write_afterheat_setpoint(
                        ser, None if value is None else float(value)
                    )
                else:
                    raise RuntimeError(f"unknown controller hardware action: {action}")
            except Exception as error:
                # A missing HAC1 ack is routine and retried; the controller
                # runtime logs it rate-limited, so no traceback per attempt.
                if "missing FC16 acknowledgement" in str(error):
                    LOG.debug("Controller hardware action failed: %s: %s", action, error)
                else:
                    LOG.exception("Controller hardware action failed: %s", action)
                result["error"] = str(error)
            finally:
                done.set()

    def load_night_mode_state(self):
        try:
            saved = json.loads(self.night_mode_state_path.read_text(encoding="utf-8"))
            if isinstance(saved.get("active"), bool):
                self.night_mode_active = saved["active"]
        except (OSError, ValueError, TypeError):
            self.night_mode_active = None

    def save_night_mode_state(self):
        if self.night_mode_active is None:
            return
        try:
            self.night_mode_state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.night_mode_state_path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps({"active": self.night_mode_active}), encoding="utf-8"
            )
            temporary.replace(self.night_mode_state_path)
        except OSError as exc:
            LOG.error("Kunne ikke gemme natdriftstilstand: %s", exc)

    def load_control_state(self):
        try:
            saved = json.loads(self.control_state_path.read_text(encoding="utf-8"))
            mode = saved.get("mode")
            pair = saved.get("restore_pair")
            if mode not in CONTROL_STEPS or not isinstance(pair, list) or len(pair) != 2:
                raise ValueError("ugyldig gemt styringstilstand")
            restore_pair = tuple(int(value) for value in pair)
            if any(value < 0 or value > 100 for value in restore_pair):
                raise ValueError("ugyldigt gemt AUTO-sætpunkt")
            self.startup_mode = mode
            self.restore_pair = restore_pair
            LOG.info("Indlæste gemt mode %s med AUTO-værdier %s/%s", mode, *restore_pair)
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            LOG.warning("Ignorerer ugyldig gemt styringstilstand: %s", exc)

    def save_control_state(self):
        if self.override_mode is None or self.restore_pair is None:
            try:
                self.control_state_path.unlink(missing_ok=True)
            except OSError as exc:
                LOG.warning("Kunne ikke rydde gemt styringstilstand: %s", exc)
            return
        try:
            self.control_state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.control_state_path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(
                    {"mode": self.override_mode, "restore_pair": list(self.restore_pair)},
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
            temporary.replace(self.control_state_path)
        except OSError as exc:
            LOG.error("Kunne ikke gemme styringstilstand: %s", exc)

    def load_external_mode_state(self):
        try:
            saved = json.loads(self.external_mode_state_path.read_text(encoding="utf-8"))
            mode = saved.get("mode")
            if mode not in {"auto", "manual_3"}:
                raise ValueError("ukendt ekstern mode")
            self.external_mode = mode
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            LOG.warning("Ignorerer ugyldig gemt HRC-mode: %s", exc)

    def save_external_mode_state(self):
        if self.external_mode not in {"auto", "manual_3"}:
            return
        try:
            self.external_mode_state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.external_mode_state_path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps({"mode": self.external_mode}), encoding="utf-8"
            )
            temporary.replace(self.external_mode_state_path)
        except OSError as exc:
            LOG.error("Kunne ikke gemme observeret HRC-mode: %s", exc)

    def load_fireplace_state(self):
        try:
            saved = json.loads(self.fireplace_state_path.read_text(encoding="utf-8"))
            restore = saved.get("restore")
            until = float(saved.get("until", 0))
            if not isinstance(restore, list) or len(restore) != 4:
                raise ValueError("ugyldig gemt Pejs-gendannelse")
            restore_values = tuple(int(value) for value in restore)
            if any(value < 0 or value > 100 for value in restore_values):
                raise ValueError("ugyldige gemte Pejs-værdier")
            if until <= time.time():
                self.fireplace_state_path.unlink(missing_ok=True)
                return
            self.startup_fireplace = {"restore": restore_values, "until": until}
            if self.startup_mode is not None:
                LOG.warning("Pejs-genoptagelse har prioritet over gemt ventilatortrin")
                self.startup_mode = None
                self.restore_pair = None
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            LOG.warning("Ignorerer ugyldig gemt Pejs-tilstand: %s", exc)

    def save_fireplace_state(self):
        if not self.fireplace_gateway_active or self.fireplace_restore is None:
            try:
                self.fireplace_state_path.unlink(missing_ok=True)
            except OSError as exc:
                LOG.warning("Kunne ikke rydde gemt Pejs-tilstand: %s", exc)
            return
        try:
            self.fireplace_state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.fireplace_state_path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(
                    {
                        "restore": list(self.fireplace_restore),
                        "until": self.fireplace_until_epoch,
                    },
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
            temporary.replace(self.fireplace_state_path)
        except OSError as exc:
            LOG.error("Kunne ikke gemme Pejs-tilstand: %s", exc)

    def _parse_filter_state_file(self, path: Path) -> tuple[float, int]:
        saved = json.loads(path.read_text(encoding="utf-8"))
        reset_epoch = float(saved["reset_epoch"])
        interval_days = max(
            FILTER_INTERVAL_MIN_DAYS,
            min(FILTER_INTERVAL_MAX_DAYS, int(saved.get("interval_days", 360))),
        )
        return reset_epoch, interval_days

    def load_filter_state(self):
        bak_path = self.filter_state_path.with_name(self.filter_state_path.name + ".bak")
        try:
            self.filter_reset_epoch, self.filter_interval_days = self._parse_filter_state_file(self.filter_state_path)
        except FileNotFoundError:
            if bak_path.exists():
                try:
                    self.filter_reset_epoch, self.filter_interval_days = self._parse_filter_state_file(bak_path)
                    LOG.warning("Gendannet filtertimer fra backup %s", bak_path)
                except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                    pass
            self.save_filter_state()
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            corrupt_path = self.filter_state_path.with_name(
                f"{self.filter_state_path.name}.corrupt.{int(time.time())}"
            )
            if corrupt_path.exists():
                corrupt_path = self.filter_state_path.with_name(
                    f"{self.filter_state_path.name}.corrupt.{time.time_ns()}"
                )
            try:
                shutil.copy2(self.filter_state_path, corrupt_path)
            except OSError:
                pass
            if bak_path.exists():
                try:
                    self.filter_reset_epoch, self.filter_interval_days = self._parse_filter_state_file(bak_path)
                    LOG.warning("Ugyldig filtertimer (%s; gemt som %s); gendannet fra backup", exc, corrupt_path)
                    self.save_filter_state()
                    return
                except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                    pass
            LOG.warning("Nulstiller ugyldig gateway-filtertimer (gemt som %s): %s", corrupt_path, exc)
            self.filter_reset_epoch = time.time()
            self.save_filter_state()

    def save_filter_state(self):
        try:
            self.filter_state_path.parent.mkdir(parents=True, exist_ok=True)
            if self.filter_state_path.exists():
                try:
                    self._parse_filter_state_file(self.filter_state_path)
                    bak_path = self.filter_state_path.with_name(self.filter_state_path.name + ".bak")
                    bak_tmp = self.filter_state_path.with_name(self.filter_state_path.name + ".bak.tmp")
                    shutil.copy2(self.filter_state_path, bak_tmp)
                    bak_tmp.replace(bak_path)
                except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                    pass
            temporary = self.filter_state_path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(
                    {
                        "reset_epoch": self.filter_reset_epoch,
                        "interval_days": self.filter_interval_days,
                    }
                ),
                encoding="utf-8",
            )
            temporary.replace(self.filter_state_path)
        except OSError as exc:
            LOG.error("Kunne ikke gemme gateway-filtertimer: %s", exc)

    def on_connect(self, client, _userdata, _flags, reason_code, _properties):
        if reason_code != 0:
            LOG.error("MQTT-forbindelse afvist: %s", reason_code)
            return
        LOG.info("MQTT forbundet; publicerer availability og seneste tilstand igen")
        client.publish(f"{self.prefix}/availability", "online", retain=True)
        self.publish_discovery()
        lock = getattr(self, "state_lock", None)
        with (lock if lock is not None else contextlib.nullcontext()):
            items = list(self.state.items())
        for key, value in items:
            client.publish(
                f"{self.prefix}/{key}", self.format_payload(value), retain=self.retain
            )
        client.subscribe(f"{self.prefix}/restart_gateway/set")
        client.subscribe(f"{self.prefix}/bypass_request/set")
        if self.control_enabled:
            client.subscribe(f"{self.prefix}/mode/set")
            if self.fireplace_enabled:
                client.subscribe(f"{self.prefix}/fireplace_gateway/set")

    def on_disconnect(
        self, _client, _userdata, _disconnect_flags, reason_code, _properties
    ):
        if self.running:
            LOG.warning("MQTT afbrudt (%s); Paho genforbinder automatisk", reason_code)

    def on_message(self, _client, _userdata, message):
        if message.topic not in {
            f"{self.prefix}/mode/set",
            f"{self.prefix}/fireplace_gateway/set",
            f"{self.prefix}/filter_reset/set",
            f"{self.prefix}/filter_interval/set",
            f"{self.prefix}/restart_gateway/set",
            f"{self.prefix}/bypass_request/set",
        }:
            return
        if message.retain:
            LOG.warning("Ignorerer retained modekommando af hensyn til genstartssikkerhed")
            return
        command = message.payload.decode("utf-8", errors="replace").strip().lower()
        if not command:
            return
        if message.topic == f"{self.prefix}/restart_gateway/set":
            LOG.warning("MQTT-genstart anmodet")
            self.running = False
            return
        if message.topic == f"{self.prefix}/bypass_request/set":
            if command not in {"on", "off"}:
                LOG.warning("Afviser ukendt bypasskommando: %r", command)
                return
            try:
                self.controller.configure({"bypass": command})
            except Exception as error:
                LOG.error("Bypasskommando mislykkedes: %s", error)
            return
        if message.topic == f"{self.prefix}/filter_reset/set":
            self.filter_reset_queue.put(True)
            return
        if message.topic == f"{self.prefix}/filter_interval/set":
            try:
                interval = int(round(float(command)))
            except ValueError:
                LOG.warning("Afviser ugyldigt filterinterval: %r", command)
                return
            if FILTER_INTERVAL_MIN_DAYS <= interval <= FILTER_INTERVAL_MAX_DAYS:
                self.filter_interval_queue.put(interval)
            else:
                LOG.warning("Afviser filterinterval uden for 90-360 dage: %s", interval)
            return
        if message.topic == f"{self.prefix}/fireplace_gateway/set":
            if command in {"on", "1", "true"}:
                self.fireplace_queue.put(True)
            elif command in {"off", "0", "false"}:
                self.fireplace_queue.put(False)
            else:
                LOG.warning("Afviser ukendt pejsekommando: %r", command)
            return
        mode = MODE_COMMANDS.get(command)
        if mode is not None:
            self.control_queue.put(mode)
        else:
            LOG.warning("Afviser ukendt modekommando: %r", command)

    def connect(self):
        if not self.mqtt_enabled:
            LOG.info("MQTT-publicering er deaktiveret; rå RS485-TCP-spejl fortsætter")
            return
        m = self.cfg["mqtt"]
        host = os.getenv("MQTT_HOST") or m["host"]
        port = int(os.getenv("MQTT_PORT") or m.get("port", 1883))
        self.client.connect(host, port, 60)
        self.client.loop_start()

    def publish_discovery(self):
        device = {
            "identifiers": [self.device_id],
            "name": self.device_name,
            "manufacturer": "Dantherm",
            "model": "HCH5 MK1 + HAC1",
        }
        entities = {
            "outdoor_temp": ("sensor", "Temperatur – Udeluft", "°C", "temperature", "measurement"),
            "supply_temp": ("sensor", "Temperatur – Indblæsning", "°C", "temperature", "measurement"),
            "extract_temp": ("sensor", "Temperatur – Udsugning", "°C", "temperature", "measurement"),
            "exhaust_temp": ("sensor", "Temperatur – Afkast", "°C", "temperature", "measurement"),
            "co2": ("sensor", "Luftkvalitet – CO₂", "ppm", "carbon_dioxide", "measurement"),
            "afterheat_setpoint": ("sensor", "Eftervarme – Setpunkt", "°C", "temperature", "measurement"),
            "afterheat_active": ("binary_sensor", "Eftervarme – Aktiv", None, "heat", None),
            "fan_extract_rpm": ("sensor", "Ventilator – Udsugning RPM", "rpm", None, "measurement"),
            "fan_supply_rpm": ("sensor", "Ventilator – Indblæsning RPM", "rpm", None, "measurement"),
            "fan_extract_percent": ("sensor", "Ventilator – Udsugning styring", "%", None, "measurement"),
            "fan_supply_percent": ("sensor", "Ventilator – Indblæsning styring", "%", None, "measurement"),
            # Registerets betydning/skala er endnu ikke verificeret. Værdier
            # over 100 er observeret, så den må ikke vises som en procent.
            "heat_recovery_efficiency": ("sensor", "Diagnostik – Varmegenvinding råværdi", None, None, None),
            "bypass_active": ("binary_sensor", "Drift – Bypass aktiv", None, "opening", None),
            "bypass_raw": ("sensor", "Diagnostik – Bypass råstatus", None, None, None),
            "bypass_request_raw": ("sensor", "Diagnostik – Bypass-request råværdi", None, None, None),
            "status_code": ("sensor", "Diagnostik – Statuskode", None, None, None),
            "operating_mode": ("sensor", "Drift – Registreret tilstand", None, None, None),
            "current_level": ("sensor", "Drift – Aktuelt trin", None, None, None),
            "fireplace_remaining": ("sensor", "Pejs-ventilation – Resterende tid", "min", None, "measurement"),
            "filter_days_remaining": ("sensor", "Filter – Resterende tid", "d", "duration", "measurement"),
            "filter_life_percent": ("sensor", "Filter – Levetid", "%", None, "measurement"),
            "filter_status": ("sensor", "Filter – Status", None, None, None),
            "filter_source": ("sensor", "Filter – Datakilde", None, None, None),
            "filter_hours_since_change": ("sensor", "Filter – Timer siden skift", "h", "duration", "measurement"),
            "filter_period_months": ("sensor", "Filter – Periode (måneder)", None, None, None),
            "filter_life_raw": ("sensor", "Diagnostik – Filterlevetid råværdi", None, None, "measurement"),
            "filter_alarm": ("binary_sensor", "Filter – Alarm", None, "problem", None),
            "hac1_connected": ("binary_sensor", "Diagnostik – HAC1 forbindelse", None, "connectivity", None),
            "fireplace": ("binary_sensor", "Drift – Pejsefunktion", None, None, None),
            "standby": ("binary_sensor", "Drift – Standby", None, None, None),
            "night_mode": ("binary_sensor", "Drift – Natdrift", None, None, None),
            "command_raw": ("sensor", "Diagnostik – Betjeningskommando rå", None, None, None),
            "control_status": ("sensor", "Diagnostik – Styringsstatus", None, None, None),
            "gateway_mode": ("sensor", "Diagnostik – Gatewaytilstand", None, None, None),
            "bus_last_frame_age": ("sensor", "Diagnostik – Seneste bustrafik", "s", "duration", "measurement"),
            "bus_traffic": ("binary_sensor", "Diagnostik – Bustrafik", None, "connectivity", None),
        }
        diagnostic_entities = {
            "hac1_connected",
            "bypass_raw",
            "bypass_request_raw",
            "status_code",
            "command_raw",
            "control_status",
            "gateway_mode",
            "bus_last_frame_age",
            "bus_traffic",
        }
        disabled_raw_entities = {"bypass_raw", "bypass_request_raw", "status_code", "command_raw"}
        for key, (component, name, unit, device_class, state_class) in entities.items():
            payload = {
                "name": name,
                "unique_id": f"{self.device_id}_{key}",
                "state_topic": f"{self.prefix}/{key}",
                "availability_topic": f"{self.prefix}/availability",
                "device": device,
            }
            if component == "binary_sensor":
                payload.update({"payload_on": "ON", "payload_off": "OFF"})
            if unit:
                payload["unit_of_measurement"] = unit
            if device_class:
                payload["device_class"] = device_class
            if state_class:
                payload["state_class"] = state_class
            if key in diagnostic_entities:
                payload["entity_category"] = "diagnostic"
            if key in disabled_raw_entities:
                payload["enabled_by_default"] = False
            topic = f"{self.discovery}/{component}/{self.device_id}/{key}/config"
            self.client.publish(topic, json.dumps(payload), retain=True)
        # Discovery describes permanent device capabilities. A temporary
        # fallback or missing RS485 value must never delete an HA entity.
        payload = {
            "name": "Drift – Styring",
            "unique_id": f"{self.device_id}_mode",
            "command_topic": f"{self.prefix}/mode/set",
            "state_topic": f"{self.prefix}/mode",
            "availability_topic": f"{self.prefix}/availability",
            "options": list(MODE_LABELS.values()),
            "icon": "mdi:fan-auto",
            "device": device,
        }
        topic = f"{self.discovery}/select/{self.device_id}/mode/config"
        self.client.publish(topic, json.dumps(payload), retain=True)
        fireplace_payload = {
            "name": "Drift – Pejs-ventilation (15 min)",
            "unique_id": f"{self.device_id}_fireplace_gateway",
            "command_topic": f"{self.prefix}/fireplace_gateway/set",
            "state_topic": f"{self.prefix}/fireplace_gateway",
            "availability_topic": f"{self.prefix}/availability",
            "payload_on": "ON",
            "payload_off": "OFF",
            "icon": "mdi:fireplace",
            "device": device,
        }
        topic = f"{self.discovery}/switch/{self.device_id}/fireplace_gateway/config"
        self.client.publish(topic, json.dumps(fireplace_payload), retain=True)
        bypass_payload = {
            "name": "Drift – Bypass-request",
            "unique_id": f"{self.device_id}_bypass_request",
            "command_topic": f"{self.prefix}/bypass_request/set",
            "state_topic": f"{self.prefix}/bypass_request",
            "availability_topic": f"{self.prefix}/availability",
            "payload_on": "ON",
            "payload_off": "OFF",
            "icon": "mdi:valve",
            "device": device,
        }
        topic = f"{self.discovery}/switch/{self.device_id}/bypass_request/config"
        self.client.publish(topic, json.dumps(bypass_payload), retain=True)

        filter_interval_payload = {
            "name": "Filter – Interval",
            "unique_id": f"{self.device_id}_filter_interval",
            "command_topic": f"{self.prefix}/filter_interval/set",
            "state_topic": f"{self.prefix}/filter_interval",
            "availability_topic": f"{self.prefix}/availability",
            "min": FILTER_INTERVAL_MIN_DAYS,
            "max": FILTER_INTERVAL_MAX_DAYS,
            "step": 1,
            "unit_of_measurement": "d",
            "mode": "box",
            "icon": "mdi:calendar-range",
            "device": device,
        }
        topic = f"{self.discovery}/number/{self.device_id}/filter_interval/config"
        self.client.publish(topic, json.dumps(filter_interval_payload), retain=True)

        filter_reset_payload = {
            "name": "Filter – Synkroniser nulstilling",
            "unique_id": f"{self.device_id}_filter_reset",
            "command_topic": f"{self.prefix}/filter_reset/set",
            "payload_press": "PRESS",
            "availability_topic": f"{self.prefix}/availability",
            "icon": "mdi:air-filter",
            "device": device,
        }
        topic = f"{self.discovery}/button/{self.device_id}/filter_reset/config"
        self.client.publish(topic, json.dumps(filter_reset_payload), retain=True)
        restart_payload = {
            "name": "Gateway – Genstart",
            "unique_id": f"{self.device_id}_restart_gateway",
            "command_topic": f"{self.prefix}/restart_gateway/set",
            "payload_press": "PRESS",
            "availability_topic": f"{self.prefix}/availability",
            "icon": "mdi:restart",
            "entity_category": "diagnostic",
            "device": device,
        }
        restart_topic = (
            f"{self.discovery}/button/{self.device_id}/restart_gateway/config"
        )
        self.client.publish(
            restart_topic, json.dumps(restart_payload), retain=True
        )

    @staticmethod
    def format_payload(value: object) -> str:
        if isinstance(value, bool):
            return "ON" if value else "OFF"
        if isinstance(value, float):
            return f"{value:.2f}"
        return str(value)

    def _extract_air(self, raw: object) -> object:
        """The extract temperature the Pi uses and sends for this raw T3 sample (1.14.0-beta.32).

        The own 1-Wire sensor in the extract duct (role "extract_duct") while
        it is healthy, else the unit's raw T3. Neither gets a correction.
        ``extract_air_source`` ("onewire_extract_duct"/"t3") and
        ``extract_air_status`` (see extract_duct_sensor.ExtractAirChooser) say
        which, so a fall back to T3 is never silent.
        """
        if not isinstance(raw, (int, float)) or isinstance(raw, bool) or not math.isfinite(raw):
            return raw
        duct, status = None, "not_configured"
        choose = getattr(getattr(self, "controller", None), "extract_air_for", None)
        if choose is not None:
            try:
                duct, status = choose(float(raw))
            except Exception as error:  # noqa: BLE001 - a broken choice must never lose T3
                LOG.debug("Extract air choice unavailable: %s", error)
                duct, status = None, "error"
        self.state["extract_air_source"] = "onewire_extract_duct" if duct is not None else "t3"
        self.state["extract_air_status"] = status
        # 0/1 for the history, so a change of basis can be seen there.
        self.state["extract_air_from_duct"] = 1.0 if duct is not None else 0.0
        return duct if duct is not None else raw

    def publish(self, key: str, value: object, *, source: str | None = None):
        # The extract temperature (T3) is chosen here, once, where every T3
        # sample enters, so control, learning, MQTT/HA, the API, history and
        # the WebUI all see the same value: the own extract duct sensor while
        # it is healthy, else the unit's raw T3 (1.14.0-beta.32; until beta.31
        # the user's duct_t3_offset_k was added here, it no longer is). The
        # unit's own value is always kept as extract_temp_raw /
        # extract_temperature_raw; that raw value is what the Pi writes back
        # to HAC1 (register 182).
        lock = getattr(self, "state_lock", None)
        with (lock if lock is not None else contextlib.nullcontext()):
            if key in T3_KEYS:
                self.state[f"{key}_raw"] = value
                value = self._extract_air(value)
            # Stamp every received sample, including unchanged values. Status/ACK
            # traffic must never refresh a different measurement's lifetime.
            if key in CONTROL_SENSOR_TIMESTAMPS:
                stamp = CONTROL_SENSOR_TIMESTAMPS[key][0]
                self.state[stamp] = (time.monotonic() if isinstance(value, (int, float))
                                     and not isinstance(value, bool) and math.isfinite(value) else None)
            if self.state.get(key) == value:
                return
            self.state[key] = value
            if source:
                self.state[f"{key}_source"] = source
                self.state[f"{key}_updated_at"] = time.time()
        payload = self.format_payload(value)
        if self.mqtt_enabled:
            self.client.publish(f"{self.prefix}/{key}", payload, retain=self.retain)
        log = LOG.info if key in INFO_STATE_KEYS else LOG.debug
        log("%s=%s", key, payload)

    def _filtered_temperature(self, key: str, raw: float) -> float:
        """Lowest raw reading of the last SPIKE_WINDOW_SECONDS for HAC1 205/206.

        Counts a suppressed glitch when the raw value is at least the key's
        threshold above what is published.
        """
        threshold, prefix = SPIKE_FILTERS[key]
        now = time.monotonic()
        self.state[f"{prefix}_last_raw_temperature"] = raw
        self.state[f"{prefix}_last_raw_sample_monotonic"] = now
        windows = getattr(self, "_spike_window", None)
        if windows is None:
            windows = self._spike_window = {}
        window = [(at, value) for at, value in windows.get(key, []) if 0 <= now - at <= SPIKE_WINDOW_SECONDS]
        window.append((now, raw))
        windows[key] = window
        filtered = min(value for _at, value in window)
        if raw - filtered >= threshold:
            self.state[f"{prefix}_rejected_samples"] = int(self.state.get(f"{prefix}_rejected_samples") or 0) + 1
        return filtered

    def publish_temperature(self, key: str, value: object, *, source: str | None = None):
        if (key in SPIKE_FILTERS and getattr(self, "t2ah_spike_filter_enabled", False)
                and isinstance(value, (int, float)) and not isinstance(value, bool)):
            value = self._filtered_temperature(key, float(value))
        self.publish(key, value, source=source)
        timestamp_keys = SENSOR_SAMPLE_TIMESTAMPS.get(key)
        if (
            timestamp_keys
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
            and -35 <= float(value) <= 100
        ):
            self.state[timestamp_keys[0]] = time.monotonic()
            if key in {"supply_temp", "supply_temperature"}:
                self.state["temperature_sample_monotonic"] = time.monotonic()

    def _note_status_code(self, code) -> None:
        """Log every change of FC04 reg 8 (unit status word) with the supply fan and T4.

        2026-12-10: it read 5 during the unit's exchanger frost reduction against 2 in all Sep/Oct
        samples; confirmed 2026-12-11 04:08 (5 -> 2 in the minute the supply speed came back). Since
        1.14.0-beta.24 it is the first sign of the unit's frost reduction (unit_frost.status_frost).
        """
        previous = self.state.get("status_code")
        if code is None or previous is None or code == previous:
            return
        LOG.info("Unit status code %s -> %s (supply %s %% at %s rpm, T4 %s °C, T1 %s °C)", previous, code,
                 self.state.get("fan_supply_percent"), self.state.get("fan_supply_rpm"),
                 self.state.get("exhaust_temp"), self.state.get("outdoor_temp"))

    def publish_bypass_raw(self, raw: int):
        """Publish the damper status and remember when a travel started.

        A travel only has a known start when the damper was seen leaving an
        end position; after a restart mid-travel the elapsed time is unknown.
        """
        previous = self.state.get("bypass_raw")
        self.publish("bypass_raw", raw)
        self.publish("bypass_active", raw == 255)
        if raw == previous:
            return
        if raw in (0, 255):
            self.state["bypass_travel_started_monotonic"] = None
            self.publish("bypass_travel_direction", None)
        elif previous in (0, 255):
            self.state["bypass_travel_started_monotonic"] = time.monotonic()
            self.publish("bypass_travel_direction", "opening" if previous == 0 else "closing")
        else:
            self.state["bypass_travel_started_monotonic"] = None
            self.publish("bypass_travel_direction", BYPASS_TRAVEL_CODES.get(raw))

    def apply_filter_block(self, values: list[int], source: str):
        """Take the unit's filter counter from block 1024 (see FILTER_HOURS_PER_MONTH)."""
        if (
            len(values) != 6 or values[0] != 1 or not 3 <= values[1] <= 12
            or not 0 <= values[2] <= 255 or not 0 <= values[3] <= 20000
        ):
            return
        months, life, hours = values[1], values[2], values[3]
        previous = self.filter_unit
        self.filter_unit = {"months": months, "life": life, "hours": hours, "read_at": time.time()}
        changed_at = time.time() - hours * 3600
        if previous is not None and hours + 1 < previous["hours"]:
            LOG.info("Filter nulstillet på anlægget: %s -> %s timer", previous["hours"], hours)
            self.publish("filter_changed_at", round(changed_at), source=source)
        elif self.state.get("filter_changed_at") is None:
            self.publish("filter_changed_at", round(changed_at), source=source)
        self.publish("filter_period_months", months, source=source)
        self.publish("filter_life_raw", life, source=source)
        self.publish("filter_hours_since_change", hours, source=source)
        # Keep the Pi's own timer in step, so it is right if the block goes quiet.
        interval = max(FILTER_INTERVAL_MIN_DAYS, min(FILTER_INTERVAL_MAX_DAYS, round(months * FILTER_HOURS_PER_MONTH / 24)))
        if interval != self.filter_interval_days or abs(self.filter_reset_epoch - changed_at) > 2 * 3600:
            self.filter_interval_days = interval
            self.filter_reset_epoch = changed_at
            self.save_filter_state()
        self.publish_filter_status()

    def publish_filter_status(self):
        unit = self.filter_unit
        if unit is not None and time.time() - unit["read_at"] <= FILTER_UNIT_FRESH_SECONDS:
            period_hours = unit["months"] * FILTER_HOURS_PER_MONTH
            remaining = max(0, math.ceil((period_hours - unit["hours"]) / 24))
            percent = max(0, min(100, round(unit["life"] * 100 / 255)))
            status = "overskredet" if remaining <= 0 else "skift_snart" if remaining <= 30 else "ok"
            self.publish("filter_interval", round(period_hours / 24))
            self.publish("filter_days_remaining", remaining)
            self.publish("filter_life_percent", percent)
            self.publish("filter_status", status)
            self.publish("filter_alarm", remaining <= 0)
            self.publish("filter_source", "Anlæg (HAC1)")
            return
        if not self.filter_enabled:
            return
        elapsed_days = max(0.0, (time.time() - self.filter_reset_epoch) / 86400.0)
        remaining = max(0, math.ceil(self.filter_interval_days - elapsed_days))
        percent = max(
            0,
            min(100, round(remaining / self.filter_interval_days * 100)),
        )
        if remaining <= 0:
            status = "overskredet"
        elif remaining <= 30:
            status = "skift_snart"
        else:
            status = "ok"
        self.publish("filter_interval", self.filter_interval_days)
        self.publish("filter_days_remaining", remaining)
        self.publish("filter_life_percent", percent)
        self.publish("filter_status", status)
        self.publish("filter_alarm", remaining <= 0)
        self.publish("filter_source", "HCP4 synkroniseret")
        self.last_filter_publish = time.monotonic()

    def decode(self, frame: bytes):
        self.last_bus_frame = time.monotonic()
        slave = frame[0]
        fn = frame[1]
        if fn in (3, 4) and len(frame) == 8:
            return  # request, no data payload
        if slave == 0x40 and (fn in (3, 4) or (fn == 16 and len(frame) == 8)):
            # A read answer or a write ack from slave 0x40 (HCP 4 asking it): the HAC 1 is there.
            self.note_hac1_answer()
        if slave == 0x40 and fn == 16 and len(frame) >= 19:
            register = int.from_bytes(frame[2:4], "big")
            count = int.from_bytes(frame[4:6], "big")
            byte_count = frame[6]
            if register == 180 and count == 5 and byte_count == 10:
                values = [
                    int.from_bytes(frame[index:index + 2], "big")
                    for index in range(7, 17, 2)
                ]
                for key, raw in zip(
                    (
                        "outdoor_temp", "supply_temp", "extract_temp",
                        "exhaust_temp", "hrc2_t5_temperature",
                    ),
                    values,
                ):
                    value = temperature_in(raw, *PASSIVE_180_WINDOWS[key])
                    if value is not None:
                        self.publish_temperature(
                            key, value,
                            source="passive_hcp4_hac1_register_180",
                        )
                self.publish_temperature(
                    "supply_temperature", decode_temperature(values[1]),
                    source="passive_hcp4_hac1_register_181",
                )
            elif register == 185 and count == 5 and byte_count == 10:
                values = [
                    int.from_bytes(frame[index:index + 2], "big")
                    for index in range(7, 17, 2)
                ]
                if (
                    values[0] & 1 == 1
                    and values[2:] == [15, 0x17FE, 0xFF03]
                    and values[1] % 256 == 0
                    and 0 <= values[1] // 256 <= 35
                ):
                    selection = values[1] // 256
                    self.publish(
                        "afterheat_selection",
                        "off" if selection == 0 else selection,
                        source="passive_hcp4_hac1_register_186",
                    )
                    if selection:
                        self.publish(
                            "afterheat_setpoint", selection,
                            source="passive_hcp4_hac1_register_186",
                        )
            return
        if slave == 1 and fn == 3 and len(frame) == 17 and frame[2] == 12:
            # Only block 1024 is read as six holding registers from slave 1.
            self.apply_filter_block(
                [int.from_bytes(frame[i : i + 2], "big") for i in range(3, 15, 2)],
                "hac1_block_1024_passive",
            )
            return
        if slave == 0x40 and fn == 3 and len(frame) == 15 and frame[2] == 10:
            values = [int.from_bytes(frame[i : i + 2], "big") for i in range(3, 13, 2)]
            # Verificeret mod HRC2-displayet 2026-07-15:
            # 2008/2010 -> 970 -> 710 ppm under naturligt CO2-fald.
            if values[:3] == [0x3000, 0x1100, 0] and 300 <= values[3] <= 10000:
                self.publish("co2", values[3])
            # Registerblok 185-189. Register 186 er verificeret med
            # 20 °C=5120 og 21 °C=5376, altså heltal °C * 256. Register 185
            # er kun verificeret på bit 0 (=1); resten af ordet er ustabile
            # HAC1-statusflag (fx 8193 = 0x2001 observeret i drift), så kun
            # bit 0 kontrolleres.
            elif (
                values[0] & 1 == 1
                and values[2] == 15
                and values[1] % 256 == 0
                and 0 <= values[1] // 256 <= 40
            ):
                selection = values[1] // 256
                self.publish(
                    "afterheat_selection",
                    "off" if selection == 0 else selection,
                    source="passive_hcp4_hac1_register_186",
                )
                if selection:
                    self.publish(
                        "afterheat_setpoint", selection,
                        source="passive_hcp4_hac1_register_186",
                    )
            elif values[2] == 32768 and values[3] == 32768 and values[4] in (0, 16):
                # Registerblok 205-209. Register 209 skifter mellem 0 og 16 og
                # matcher taendt/slukket eftervarme-kald 1:1 i observerede
                # manuelle test (2026-08-31, aabn/luk/setpunkt-test). Det er
                # IKKE en glidende positionsvaerdi -- kun to stabile tilstande
                # er nogensinde set trods gentagne delvise fysiske aabninger.
                if temperature_in(values[0], *T2AH_WINDOW) is not None:
                    self.publish_temperature(
                        "heating_coil_after_temperature", temperature_in(values[0], *T2AH_WINDOW),
                        source="passive_hcp4_hac1_register_205",
                    )
                if temperature_in(values[1], *FROST_SENSOR_WINDOW) is not None:
                    self.publish_temperature(
                        "heating_coil_frost_temperature", temperature_in(values[1], *FROST_SENSOR_WINDOW),
                        source="passive_hcp4_hac1_register_206",
                    )
                self.publish(
                    "afterheat_active", values[4] == 16,
                    source="passive_hcp4_hac1_register_209",
                )
            return
        if slave != 1:
            return
        if fn == 4:
            values = [int.from_bytes(frame[i : i + 2], "big") for i in range(3, len(frame) - 2, 2)]
            if len(values) == 4:
                # Eksperimentelt matchet mod HRC2-displayet 2026-07-15.
                for legacy_key, canonical_key, raw in zip(
                    ("outdoor_temp", "supply_temp", "extract_temp", "exhaust_temp"),
                    ("outdoor_temperature", "supply_temperature", "extract_temperature", "exhaust_temperature"),
                    values,
                ):
                    value = decode_temperature(raw)
                    self.publish_temperature(legacy_key, value)
                    self.publish_temperature(canonical_key, value)
                self.state["temperature_sample_monotonic"] = time.monotonic()
                self.state["temperature_source"] = "hch5_fc04"
            elif len(values) == 5:
                efficiency, extract_rpm, supply_rpm, bypass_raw, status = values
                self.publish("heat_recovery_efficiency", efficiency)
                self.publish("fan_extract_rpm", extract_rpm)
                self.publish("fan_supply_rpm", supply_rpm)
                # Verificeret 2026-07-17 mod fysisk auto-bypass: 0 = lukket,
                # 255 = helt åben; 64/32 = åbner/lukker (målt 2026-09-23).
                self.publish_bypass_raw(bypass_raw)
                self._note_status_code(status)
                self.publish("status_code", status)
        elif fn == 6:
            register = int.from_bytes(frame[2:4], "big")
            value = int.from_bytes(frame[4:6], "big")
            if register == 66:
                # HAC1 fortsætter med at udsende sit AUTO-sætpunkt, selv når
                # hovedprintet er verificeret på en aktiv gateway-override.
                # Under override publiceres derfor kun den aktive tilbagemåling.
                if self.override_mode is None and not self.fireplace_gateway_active:
                    self.publish("fan_extract_percent", value)
                self.last_manual_write = time.monotonic()
                if time.monotonic() <= self.pending_night_transition_until:
                    extract = self.state.get("fan_extract_percent")
                    supply = self.state.get("fan_supply_percent")
                    if isinstance(extract, int) and isinstance(supply, int):
                        self.night_mode_active = (extract, supply) == (25, 13)
                        self.save_night_mode_state()
                        self.publish("night_mode", self.night_mode_active)
                        self.pending_night_transition_until = 0.0
            elif register == 67:
                if self.override_mode is None and not self.fireplace_gateway_active:
                    self.publish("fan_supply_percent", value)
                self.last_manual_write = time.monotonic()
            elif register == 68:
                self.publish("bypass_request_raw", value)
                if value in (0, 255):
                    self.publish("bypass_request", "ON" if value == 255 else "OFF")
            elif register == 76:
                self.special_mode_flag = value
            elif register == 143 and value:
                self.publish("command_raw", value)
                now = time.monotonic()
                # 176 er kun en generisk afslutning og må ikke blokere en
                # efterfølgende, ægte natdriftskommando. Auto-bypass viste
                # derimod live 205 -> 172 den 2026-07-15 og må ikke
                # fejlklassificeres som natdrift.
                if value in (189, 200, 205):
                    self.last_explicit_mode_command = now
                elif value == 172 and now - self.last_explicit_mode_command > 10.0:
                    # Controlled HCP4 test: a bare 172 followed by 25/13
                    # enabled night mode; the next bare 172 restored 51/39.
                    self.pending_night_transition_until = now + 2.0
                if value == 168:
                    self.filter_command_until = time.monotonic() + 2.0
                # Verificeret i komplette live-overgange 2026-07-15:
                # AUTO indeholder 172 før fanparret forlader manuel trin 3;
                # manuel trin 3 indeholder 189 før fanparret bliver 85/73.
                # 176 er en generisk afslutning og ignoreres som modeflag.
                if value == 172 and self.override_mode is None:
                    self.pending_external_auto_until = time.monotonic() + 5.0
                    self.pending_external_manual3_until = 0.0
                elif value == 189 and self.override_mode is None:
                    self.pending_external_manual3_until = time.monotonic() + 5.0
                    self.pending_external_auto_until = 0.0
            elif register == 168:
                # Verified live: HCP4 writes 3 for 90 days and 12 for 360
                # days, bracketed by command register 143=168.
                if (
                    self.filter_enabled
                    and time.monotonic() <= self.filter_command_until
                    and 3 <= value <= 12
                ):
                    self.filter_interval_days = value * 30
                    self.filter_reset_epoch = time.time()
                    self.save_filter_state()
                    self.publish_filter_status()
                    LOG.info(
                        "HCP4 filter reset observed: %s days",
                        self.filter_interval_days,
                    )
            elif register == 146 and value in (0, 1):
                # 146=3 is the T2 feed selector the Pi itself writes every
                # 3 s (feed_unit_supply_temperature_if_due), not a HAC1 state.
                self.publish("hac1_connected", value == 1)
            self.update_mode()

    def update_mode(self):
        extract = self.state.get("fan_extract_percent")
        supply = self.state.get("fan_supply_percent")
        if isinstance(extract, int) and isinstance(supply, int):
            if self.auto_command_pending and self.auto_command_start_pair is not None:
                start_extract, start_supply = self.auto_command_start_pair
                changed = (
                    (extract - start_extract) ** 2 + (supply - start_supply) ** 2
                    > 16
                )
                if changed:
                    self.auto_command_pending = False
                    self.auto_command_start_pair = None
                    self.external_mode = "auto"
                    self.save_external_mode_state()
                    self.publish("control_status", "idle")
                    LOG.info("HRC-AUTO bekræftet af HAC1 fanpar-readback")
                elif time.monotonic() > self.auto_command_until:
                    self.auto_command_pending = False
                    self.auto_command_start_pair = None
                    self.publish("control_status", "auto_readback_failed")
                    LOG.error("HRC-AUTO blev ikke bekræftet af ændret fanpar")
            manual3_distance = (extract - 85) ** 2 + (supply - 73) ** 2
            if (
                time.monotonic() <= self.pending_external_manual3_until
                and manual3_distance <= 100
            ):
                self.external_mode = "manual_3"
                self.pending_external_manual3_until = 0.0
                self.save_external_mode_state()
                LOG.info("Ekstern manuel trin 3 verificeret af kommando og fanpar")
            if (
                self.external_mode == "manual_3"
                and time.monotonic() <= self.pending_external_auto_until
                and manual3_distance > 100
            ):
                self.external_mode = "auto"
                self.pending_external_auto_until = 0.0
                self.save_external_mode_state()
                LOG.info("Ekstern AUTO verificeret af kommando og ændret fanpar")
            if self.fireplace_gateway_active:
                self.publish("fireplace", True)
                self.publish("standby", False)
                self.publish("operating_mode", "fireplace_gateway")
                return
            current_level = min(
                LEVEL_TARGETS,
                key=lambda label: (
                    (extract - LEVEL_TARGETS[label][0]) ** 2
                    + (supply - LEVEL_TARGETS[label][1]) ** 2
                ),
            )
            self.publish("current_level", current_level)
            if self.auto_command_pending:
                return
        pairs = {
            (25, 13): "manual_1",
            (55, 43): "manual_2",
            (85, 73): "manual_3",
        }
        fireplace = extract == 0 and supply > 0 and self.special_mode_flag == 1
        standby = extract == 0 and supply == 0 and self.special_mode_flag == 1
        if self.fireplace_gateway_active:
            fireplace = True
        self.publish("fireplace", fireplace)
        self.publish("standby", standby)
        if fireplace:
            mode = "fireplace"
        elif standby:
            mode = "standby"
        elif (extract, supply) == (100, 88):
            # AUTO kan nå samme maksimale setpunkt som manuelt boost.
            mode = "boost" if self.override_mode == "boost" else "auto_or_boost"
        elif self.override_mode is not None:
            mode = self.override_mode
        elif self.external_mode == "manual_3":
            mode = "manual_3"
        elif self.external_mode == "auto":
            mode = "auto_or_scheduled"
        else:
            mode = pairs.get((extract, supply), "auto_or_scheduled")
        self.publish("operating_mode", mode)
        if self.override_mode is None:
            if mode == "standby":
                selected = "auto"
            else:
                selected = mode if mode in CONTROL_STEPS else "auto"
            self.publish("mode", MODE_LABELS[selected])

    @staticmethod
    def write_frame(register: int, value: int) -> bytes:
        body = bytes([1, 6, register >> 8, register & 0xFF, value >> 8, value & 0xFF])
        return body + crc16(body).to_bytes(2, "little")

    @staticmethod
    def read_frame(start: int, count: int, slave: int = 1, function: int = 3) -> bytes:
        body = bytes([slave, function, start >> 8, start & 0xFF, count >> 8, count & 0xFF])
        return body + crc16(body).to_bytes(2, "little")

    @staticmethod
    def write_multiple_frame(slave: int, start: int, values: list[int]) -> bytes:
        payload = b"".join(int(value).to_bytes(2, "big") for value in values)
        body = bytes([
            slave, 16, start >> 8, start & 0xFF,
            len(values) >> 8, len(values) & 0xFF, len(payload),
        ]) + payload
        return body + crc16(body).to_bytes(2, "little")

    def request_capture_toggle(self) -> None:
        self.capture_toggle_requested = True

    def request_controller_reload(self) -> None:
        self.controller_reload_requested = True

    def serial_read(self, ser: serial.Serial, size: int) -> bytes:
        data = ser.read(size)
        self.direction_capture.record_rx(data)
        return data

    def serial_write(self, ser: serial.Serial, data: bytes, reason: str) -> int:
        written = ser.write(data)
        if written:
            self.direction_capture.record_tx(data[:written], reason)
        return written

    def wait_quiet(self, ser: serial.Serial, seconds: float = 0.015) -> bool:
        deadline = time.monotonic() + 0.3
        quiet_since = time.monotonic()
        while time.monotonic() < deadline:
            waiting = ser.in_waiting
            if waiting:
                self.serial_read(ser, waiting)
                quiet_since = time.monotonic()
            elif time.monotonic() - quiet_since >= seconds:
                return True
            time.sleep(0.001)
        return False

    def write_one(self, ser: serial.Serial, register: int, value: int):
        if not self.wait_quiet(ser):
            raise RuntimeError("RS485-bussen blev ikke stille")
        self.serial_write(ser, self.write_frame(register, value), "CONTROL")
        ser.flush()
        time.sleep(0.035)
        if ser.in_waiting:
            self.serial_read(ser, ser.in_waiting)

    def update_unit_frost_protection(self, actual: tuple[int, int] | None) -> bool:
        """Recognise the unit's own frost protection and report it, not fight it.

        When the exchanger risks icing, the HCH5 holds the supply fan back and
        keeps the extract fan. That is the unit defrosting, not a failed write:
        the Pi shows it and leaves the unit alone. Some units lower register 67
        below the value the Pi wrote (seen here); the MK1 at hand keeps 67 and
        holds only the motor speed back, which the controller sees on register 8
        (status 5) or, as the reserve, on the rpm (unit_frost.py, ``unit_frost_held``;
        before 1.14.0-beta.24 ``unit_frost_rpm``). Either counts.
        Returns True while the register readback shows it (only that explains
        a readback that differs from the write).
        """
        written = getattr(self, "written_fan_pair", None)
        readback = readback_frost(written, actual, self.state)
        if readback != (self.state.get("unit_frost_readback") is True):
            if readback:
                LOG.info("The unit's frost protection lowers the supply fan to %s %% (Pi wants %s %%)",
                         actual[1], written[1])
            else:
                LOG.info("The unit's frost protection no longer lowers register 67")
        self.state["unit_frost_readback"] = readback
        self.state["unit_frost_readback_percent"] = actual[1] if readback else None
        if "unit_frost_held" in self.state:
            held, held_percent = self.state.get("unit_frost_held") is True, self.state.get("unit_frost_held_percent")
        else:  # the controller has not judged yet (or an older state): the rpm detector alone
            held, held_percent = self.state.get("unit_frost_rpm") is True, self.state.get("unit_frost_rpm_percent")
        self.publish("unit_frost_protection", readback or held)
        self.publish("unit_frost_supply_percent", actual[1] if readback else held_percent if held else None)
        return readback

    def write_pair(self, ser: serial.Serial, extract: int, supply: int):
        if getattr(self, "fireplace_gateway_active", False) and int(extract) > 0:
            raise RuntimeError("fan_pair rejected while fireplace is active")
        # Samme rækkefølge som observeret fra HAC1.
        self.write_one(ser, 67, supply)
        self.write_one(ser, 66, extract)

    def _write_afterheat_block(
        self, ser: serial.Serial, start: int, values: list[int], reason: str
    ) -> None:
        last_block_at = getattr(self, "last_afterheat_block_at", None)
        if last_block_at is not None:
            remaining = 0.8 - (time.monotonic() - last_block_at)
            if remaining > 0:
                time.sleep(remaining)
        frame = self.write_multiple_frame(0x40, start, values)
        # HAC1 answers ~50 ms later with the standard 8-byte FC16 ack
        # (40 10 00 B4 00 05 4F 3D). Captures 2026-09-23 showed its last CRC
        # byte intermittently garbled (4F FF / 4F CF) or missing entirely,
        # so the six header bytes identify the ack. The ack must be read
        # immediately: read later, a valid ack falls outside the own-echo
        # window and master arbitration mistakes it for an HCP4 write and
        # releases the bus. After the header, one more read collects the
        # CRC bytes so they are never left in the buffer.
        header = frame[:6]
        # Captured 2026-10-02 (457 writes in 30 min): HAC1 always answered
        # after ~51 ms, but in ~5 % of the acks the FIRST bytes were garbled
        # on the line turnaround (10 00 B9.., 40 41 00 B9.., C0 10 00 B9..),
        # so the strict header match failed, the write was repeated and both
        # tries could fail. The register, count and first CRC byte of the
        # proper ack identify it as well. Our own frame continues with the
        # byte count after register and count, so it never matches (guarded
        # for the rare CRC byte equal to the byte count).
        crc = crc16(header).to_bytes(2, "little")
        tail = frame[2:6] + crc[:1] if crc[0] != frame[6] else None
        for attempt in range(2):
            if not self.wait_quiet(ser):
                raise RuntimeError("RS485 bus did not become quiet")
            if attempt:
                self.count_bus(0x40, "retry")
            self.serial_write(ser, frame, reason)
            ser.flush()
            deadline = time.monotonic() + 0.5
            received = bytearray()
            header_seen = False
            while time.monotonic() < deadline:
                received.extend(self.serial_read(ser, 256))
                index = received.find(header)
                if index >= 0 and (header_seen or len(received) >= index + 8):
                    self.last_afterheat_block_at = time.monotonic()
                    self.count_bus(0x40, "ok")
                    return
                header_seen = index >= 0
                if tail is not None and tail in received:
                    self.last_afterheat_block_at = time.monotonic()
                    self.count_bus(0x40, "ok")
                    return
            self.count_bus(0x40, "timeout")
        raise RuntimeError(f"missing FC16 acknowledgement for register {start}")

    def _afterheat_temperature_words(self, ser: serial.Serial) -> list[int]:
        def fresh_temp(key: str) -> float | None:
            tracked = (self.state.get("sensor_freshness_tracking") is True
                       or sensor_sample_age(self.state, key) is not None)
            value = fresh_sensor_value(self.state, key) if tracked else self.state.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None
            return float(value) if -35 <= float(value) <= 100 else None

        # HRC2 is disconnected when Pi is master. Preserve HAC1's raw T5 word;
        # substituting T3 here would invent a room measurement in register 184.
        current = self.read_register_block(ser, 0x40, 180, 5)
        if current is not None and len(current) == 5:
            self.last_t5_word = (current[4], time.monotonic())
        else:
            # A single missed read is common on the bus; HAC1's T5 changes
            # slowly, so its last word is reused for up to 10 minutes.
            cached = getattr(self, "last_t5_word", None)
            if cached is None or time.monotonic() - cached[1] > 600:
                raise RuntimeError("afterheat T5 source word unavailable")
            current = [0, 0, 0, 0, cached[0]]
        keys = ("outdoor_temp", "supply_temp", "extract_temp", "exhaust_temp")
        frost_lock = self._afterheat_frost_lock_active()
        words: list[int] = []
        for key in keys:
            value = fresh_temp(key)
            if value is None:
                raise RuntimeError(f"afterheat temperature unavailable: {key}")
            raw = self.state.get(f"{key}_raw")
            if key in T3_KEYS and isinstance(raw, (int, float)) and not isinstance(raw, bool):
                # HAC1 gets the unit's own T3, never the extract duct sensor
                # (1.14.0-beta.32) or a corrected value: HAC1's register 182 is
                # read back as T3, so anything else would replace the unit's raw
                # T3 (extract_temp_raw) and the duct sensor would be compared
                # with itself.
                value = float(raw)
            if key == "outdoor_temp" and frost_lock:
                # HAC1 locks the afterheat out at 15 C outdoor. While it freezes a
                # stale or glitched T1 must never reach that, so it is capped.
                value = min(value, FROST_LOCK_OUTDOOR_WORD_CAP_C)
            # Signed hundredths as a 16-bit word: -0.35 °C is 0xFFDD (two's complement).
            words.append(round(value * 100) & 0xFFFF)
        return [*words, current[4]]

    def _afterheat_frost_lock_active(self) -> bool:
        engine = getattr(getattr(self, "controller", None), "engine", None)
        return getattr(engine, "frost_lock_active", False) is True

    def write_afterheat_temperature_block(self, ser: serial.Serial) -> list[int]:
        """Refresh the verified live T1..T5 telemetry block independently."""
        temperatures = self._afterheat_temperature_words(ser)
        self._write_afterheat_block(
            ser, 180, temperatures, "CONTROL_AFTERHEAT_TEMPERATURES"
        )
        return temperatures

    def refresh_afterheat_temperature_block_if_due(
        self, ser: serial.Serial, *, now: float | None = None
    ) -> bool:
        now = time.monotonic() if now is None else now
        if now - self.last_afterheat_temperature_refresh < 4.0:
            return False
        if self.hac1_poll_mode() != "full":
            return False  # no HAC 1 to give the temperatures to
        if not self.controller.hardware_writes_allowed():
            return False
        self.last_afterheat_temperature_refresh = now
        try:
            self.write_afterheat_temperature_block(ser)
        except Exception as error:
            now_log = time.monotonic()
            if now_log - getattr(self, "last_afterheat_refresh_error_log", -1e9) >= 900:
                LOG.error("Afterheat temperature refresh failed: %s", error)
                self.last_afterheat_refresh_error_log = now_log
            return False
        return True

    def feed_unit_supply_temperature_if_due(
        self, ser: serial.Serial, *, now: float | None = None
    ) -> bool:
        """Give the unit its supply temperature the way HCP4 did.

        With the external HAC1 afterheater the HCH5 has no live T2 of its own:
        HCP4 read HAC1's T2AH (register 205) and every ~3 s wrote register
        146=3 and then 147=that raw value to the unit, which the unit then
        reports as T2 (FC04 register 1). Captures 2026-09-23 07:41-08:15:
        402 of 415 writes were read back as the next T2. Without this the
        unit's T2 stays frozen at the last HCP4 value once Pi is master.

        Since 1.14.0-beta.18 the value is the chosen air after the coil
        (``controller.supply_air_display``): the own 1-Wire sensor when
        ``afterheat_air_source`` is "onewire" and it is healthy, else T2AH,
        so the unit's T2, MQTT, the history and HA show the same air.
        """
        now = time.monotonic() if now is None else now
        if now - self.last_unit_supply_feed < 3.0:
            return False
        if self.hac1_poll_mode() != "full":
            # Without a HAC 1 the unit measures its own T2 (HCP 4 fed it only from HAC 1's T2AH).
            return False
        if not self.controller.hardware_writes_allowed():
            return False
        value = None
        display = getattr(self.controller, "supply_air_display", None)
        if display is not None:
            try:
                value = display()[0]
            except Exception as error:  # noqa: BLE001 - the feed falls back to T2AH
                LOG.debug("Supply air choice unavailable: %s", error)
        if value is None:
            value = fresh_sensor_value(self.state, "heating_coil_after_temperature")
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not -35 <= float(value) <= 100:
            return False
        self.last_unit_supply_feed = now
        raw = int(round(float(value) * 100)) & 0xFFFF
        try:
            self.write_one(ser, 146, 3)
            self.write_one(ser, 147, raw)
        except Exception as error:
            LOG.error("Unit supply temperature feed failed: %s", error)
            return False
        return True

    def write_afterheat_setpoint(self, ser: serial.Serial, value: float | None) -> float | None:
        """Write only the verified HAC1 thermostat block.

        HCP4 refreshes FC16 blocks 180..184 and 185..189 every four seconds.
        The 180..184 telemetry block is refreshed separately so a setpoint
        update cannot rewrite temperature data. Register 180 carries the live
        outdoor temperature used by HAC1's 15 C afterheat lockout.
        The enabled 185 block is CRC-verified at 10 C. OFF uses the same
        verified constants with register 186 set to zero; repeated OFF
        captures reconstructed the complete frame including CRC E5 E1.
        """
        if value is not None and not 10 <= value <= 35:
            raise ValueError("afterheat setpoint must be 10..35 C or OFF")
        # Register 186 is the setpoint in 1/256 °C (8.8 fixed point).
        command = [1, 0 if value is None else int(round(value * 256)), 15, 0x17FE, 0xFF03]
        self._write_afterheat_block(
            ser, 185, command, "CONTROL_AFTERHEAT_THERMOSTAT"
        )
        if value is None:
            self.publish("afterheat_selection", "off", source="pi_active_hac1_off_command")
        else:
            self.publish("afterheat_selection", value, source="pi_active_hac1_command")
            self.publish("afterheat_setpoint", value, source="pi_active_hac1_command")
        return value

    def write_hrc_auto_sequence(
        self, ser: serial.Serial, restore_pair: tuple[int, int]
    ):
        # To komplette passive HRC2-optagelser viste samme afslutning:
        # register 143=200 gentages, derefter 143=172, hvorefter HAC1 selv
        # overtager register 66/67. Ingen fanværdier antages her.
        for _ in range(3):
            self.write_one(ser, 143, 200)
        for _ in range(3):
            self.write_one(ser, 143, 172)
        self.write_pair(ser, *restore_pair)
        time.sleep(0.15)
        self.write_pair(ser, *restore_pair)
        self.auto_command_start_pair = CONTROL_STEPS.get(
            self.override_mode or "", self.read_fan_pair(ser) or restore_pair
        )
        self.auto_command_pending = True
        self.auto_command_until = time.monotonic() + 8.0

    def write_hrc_manual_sequence(
        self, ser: serial.Serial, target: tuple[int, int], entering_manual: bool
    ):
        # Den komplette HRC2-optagelse viste 176 før hvert manuelt valg,
        # derefter 172 ved indgang til manuel og 189 ved det valgte trin.
        self.write_one(ser, 143, 176)
        time.sleep(0.35)
        if entering_manual:
            self.write_one(ser, 143, 172)
        self.write_one(ser, 143, 189)
        self.write_pair(ser, *target)
        time.sleep(0.15)
        self.write_pair(ser, *target)

    def count_bus(self, slave: int, outcome: str) -> None:
        """Per-slave RS485 counters (unit = 1, HAC1 = 0x40) for the diagnostics.

        ``outcome`` is ok, retry, timeout (no answer) or crc_error (an answer
        with the right header but a broken checksum).
        """
        state = getattr(self, "state", None)
        if not isinstance(state, dict):
            return
        name = {1: "unit", 0x40: "hac1"}.get(int(slave), f"slave{int(slave)}")
        key = f"rs485_{name}_{outcome}"
        state[key] = int(state.get(key) or 0) + 1
        if int(slave) == 0x40 and outcome == "ok":
            self.note_hac1_answer()

    def note_hac1_answer(self) -> None:
        """Slave 0x40 answered: the HAC 1 is there (hardware_profile.ANSWER_KEY)."""
        state = getattr(self, "state", None)
        if isinstance(state, dict):
            state[HAC1_ANSWER_KEY] = time.monotonic()

    def hac1_poll_mode(self) -> str:
        """"full" (as always), "probe" (no HAC 1 found: rarely, one try, not counted) or "off" (none fitted)."""
        controller = getattr(self, "controller", None)
        mode_of = getattr(controller, "hac1_poll_mode", None)
        if mode_of is None:
            return "full"
        try:
            mode = mode_of()
        except Exception:  # noqa: BLE001 - polling as always beats polling nothing
            return "full"
        return mode if mode in ("full", "probe", "off") else "full"

    def probe_hac1_if_due(self, ser: serial.Serial, *, now: float | None = None) -> bool | None:
        """Ask a HAC 1 that was not found whether it is there after all (one read, not counted).

        A HAC 1 fitted later is then found by itself. Returns None when not due.
        """
        now = time.monotonic() if now is None else now
        last = getattr(self, "last_hac1_probe", None)
        if last is not None and now - last < HAC1_PROBE_SECONDS:
            return None
        self.last_hac1_probe = now
        values = self.read_register_block(ser, 0x40, 200, 5, attempts=1, counted=False)
        if values is None:
            return False
        self.note_hac1_answer()
        LOG.info("HAC 1 svarede på en prøve-forespørgsel: eftervarmen tages i brug igen")
        return True

    def read_fan_pair(self, ser: serial.Serial) -> tuple[int, int] | None:
        request = self.read_frame(66, 2)
        sent = 0
        for _attempt in range(4):
            if not self.wait_quiet(ser):
                continue
            # Zero bytes written: the master gate kept it off the wire (not counted).
            wrote_bytes = self.serial_write(ser, request, "ACTIVE_READ")
            if wrote_bytes == 0:
                return None
            wrote = wrote_bytes != 0
            if wrote and sent:
                self.count_bus(1, "retry")
            sent += wrote
            ser.flush()
            deadline = time.monotonic() + 0.4
            received = bytearray()
            crc_bad = False
            while time.monotonic() < deadline:
                received.extend(self.serial_read(ser, 256))
                for offset in range(max(0, len(received) - 256), len(received) - 8):
                    frame = bytes(received[offset : offset + 9])
                    if frame[:3] != b"\x01\x03\x04":
                        continue
                    if crc16(frame[:-2]) != int.from_bytes(frame[-2:], "little"):
                        crc_bad = True
                        continue
                    self.count_bus(1, "ok")
                    return (
                        int.from_bytes(frame[3:5], "big"),
                        int.from_bytes(frame[5:7], "big"),
                    )
            if wrote:
                self.count_bus(1, "crc_error" if crc_bad else "timeout")
        return None

    def read_register_block(
        self, ser: serial.Serial, slave: int, start: int, count: int, function: int = 3,
        *, attempts: int = 4, counted: bool = True,
    ) -> list[int] | None:
        """One FC03/FC04 block. ``counted`` False keeps a probe out of the per-slave bus counters."""
        request = self.read_frame(start, count, slave=slave, function=function)
        expected_length = 5 + count * 2
        sent = 0
        count_bus = self.count_bus if counted else (lambda *_args: None)
        for _attempt in range(attempts):
            if not self._active_read_allowed():
                return None
            if not self.wait_quiet(ser):
                continue
            if not self._active_read_allowed():
                return None
            # Zero bytes written: the master gate kept it off the wire (not counted).
            wrote_bytes = self.serial_write(ser, request, "ACTIVE_READ")
            if wrote_bytes == 0:
                return None
            wrote = wrote_bytes != 0
            if wrote and sent:
                count_bus(slave, "retry")
            sent += wrote
            ser.flush()
            deadline = time.monotonic() + 0.18
            received = bytearray()
            crc_bad = False
            while time.monotonic() < deadline:
                received.extend(self.serial_read(ser, 256))
                for offset in range(
                    max(0, len(received) - 256),
                    len(received) - expected_length + 1,
                ):
                    frame = bytes(received[offset : offset + expected_length])
                    if frame[:3] != bytes([slave, function, count * 2]):
                        continue
                    if crc16(frame[:-2]) != int.from_bytes(frame[-2:], "little"):
                        crc_bad = True
                        continue
                    # A CRC-valid response to an active read also proves that the
                    # RS485 bus is alive. Without this, installations with no
                    # unsolicited frames are restarted by the watchdog every 60 s.
                    self.last_bus_frame = time.monotonic()
                    count_bus(slave, "ok")
                    return [
                        int.from_bytes(frame[index : index + 2], "big")
                        for index in range(3, len(frame) - 2, 2)
                    ]
            if wrote:
                count_bus(slave, "crc_error" if crc_bad else "timeout")
        return None

    def _active_read_allowed(self) -> bool:
        return True

    # --- Read-only register scan (diagnostics) ---------------------------
    # Put a JSON request in REGISTER_SCAN_REQUEST, e.g.
    #   {"slave": 64, "function": 3, "ranges": [[0, 179]], "block": 10}
    # and the gateway reads one block per master poll (FC03/FC04 only, never
    # a write) and appends each answer to REGISTER_SCAN_RESULT. The request
    # file is removed when the scan is done. Used to find unnamed registers.
    REGISTER_SCAN_REQUEST = Path(
        os.getenv("DANTHERM_REGISTER_SCAN_FILE", "/var/lib/dantherm-hch5-ha/register-scan.json")
    )
    REGISTER_SCAN_RESULT = REGISTER_SCAN_REQUEST.with_suffix(".result.jsonl")

    @staticmethod
    def parse_register_scan(request: object) -> list[tuple[int, int, int, int]]:
        """Return the (slave, function, start, count) reads of a scan request."""
        if not isinstance(request, dict):
            return []
        jobs = request.get("jobs") if isinstance(request.get("jobs"), list) else [request]
        reads: list[tuple[int, int, int, int]] = []
        for job in jobs:
            try:
                slave, function = int(job.get("slave", 0x40)), int(job.get("function", 3))
                block = int(job.get("block", 10))
                passes = int(job.get("passes", 1))
                ranges = [(int(low), int(high)) for low, high in job["ranges"]]
            except (AttributeError, KeyError, TypeError, ValueError):
                continue
            if function not in (3, 4) or not 1 <= slave <= 247 or not 1 <= block <= 30:
                continue
            for _ in range(max(1, min(passes, 500))):
                for low, high in ranges:
                    if not 0 <= low <= high <= 0xFFFF:
                        continue
                    for start in range(low, high + 1, block):
                        reads.append((slave, function, start, min(block, high - start + 1)))
        return reads[:20000]

    def scan_read(
        self, ser: serial.Serial, slave: int, function: int, start: int, count: int
    ) -> dict[str, object]:
        """One read-only FC03/FC04 request; also recognises exception replies."""
        request = self.read_frame(start, count, slave=slave, function=function)
        expected_length = 5 + count * 2
        for _attempt in range(2):
            if not self.wait_quiet(ser):
                continue
            self.serial_write(ser, request, "ACTIVE_READ")
            ser.flush()
            deadline = time.monotonic() + 0.18
            received = bytearray()
            while time.monotonic() < deadline:
                received.extend(self.serial_read(ser, 256))
                for offset in range(len(received) - 4):
                    head = bytes(received[offset : offset + 3])
                    if head[:2] == bytes([slave, function | 0x80]):
                        frame = bytes(received[offset : offset + 5])
                        if len(frame) == 5 and crc16(frame[:-2]) == int.from_bytes(frame[-2:], "little"):
                            return {"exception": frame[2]}
                    if head != bytes([slave, function, count * 2]):
                        continue
                    frame = bytes(received[offset : offset + expected_length])
                    if len(frame) != expected_length:
                        continue
                    if crc16(frame[:-2]) != int.from_bytes(frame[-2:], "little"):
                        continue
                    self.last_bus_frame = time.monotonic()
                    return {
                        "values": [
                            int.from_bytes(frame[index : index + 2], "big")
                            for index in range(3, len(frame) - 2, 2)
                        ]
                    }
        return {"timeout": True}

    def register_scan_step(self, ser: serial.Serial) -> None:
        """Run the next read of a requested register scan, if there is one."""
        queue = getattr(self, "_register_scan_queue", None)
        if not queue:
            now = time.monotonic()
            if now - getattr(self, "_register_scan_checked", 0.0) < 5.0:
                return
            self._register_scan_checked = now
            if not self.REGISTER_SCAN_REQUEST.exists():
                return
            try:
                request = json.loads(self.REGISTER_SCAN_REQUEST.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                request = None
            queue = self._register_scan_queue = self.parse_register_scan(request)
            LOG.info("Register scan requested: %d read-only blocks", len(queue))
            if not queue:
                self.REGISTER_SCAN_REQUEST.unlink(missing_ok=True)
                return
        slave, function, start, count = queue.pop(0)
        row = {
            "time": round(time.time(), 1), "slave": slave, "function": function,
            "start": start, "count": count,
            "afterheat_active": self.state.get("afterheat_active"),
            **self.scan_read(ser, slave, function, start, count),
        }
        try:
            with self.REGISTER_SCAN_RESULT.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, separators=(",", ":")) + "\n")
        except OSError as error:
            LOG.warning("Register scan stopped: %s", error)
            queue.clear()
        if not queue:
            self.REGISTER_SCAN_REQUEST.unlink(missing_ok=True)
            LOG.info("Register scan finished: %s", self.REGISTER_SCAN_RESULT)

    def _mirror_active_block(self, slave: int, function: int, start: int, values: list[int]) -> None:
        """Re-broadcast a successful active read so HA's passive parser still
        sees it, exactly as it would have from HCP4's own polling traffic.

        Without this, Home Assistant's receive-only integration loses these
        fields the moment Pi becomes bus master, because it decodes the raw
        RS485 stream itself and never calls this gateway's own state/API.
        """
        if getattr(self, "tcp_mirror", None) is None:
            return
        request = self.read_frame(start, len(values), slave=slave, function=function)
        body = bytes([slave, function, len(values) * 2]) + b"".join(
            value.to_bytes(2, "big") for value in values
        )
        self.tcp_mirror.broadcast(request + body + crc16(body).to_bytes(2, "little"))

    def poll_master_blocks(self, ser: serial.Serial):
        """Poll only blocks verified on HCH5 MK1 with HCP4 disconnected."""
        fan_pair = self.read_fan_pair(ser)
        temperatures = self.read_register_block(ser, 1, 0, 4, function=4)
        if temperatures is not None:
            self._mirror_active_block(1, 4, 0, temperatures)
        status = self.read_register_block(ser, 1, 4, 5, function=4)
        if status is not None:
            self._mirror_active_block(1, 4, 4, status)
        # No HAC 1 on this installation (hardware_profile): slave 0x40 is not polled, only
        # probed now and then (one try, outside the bus counters) in case one is fitted later.
        hac1_mode = self.hac1_poll_mode()
        hac1_full = hac1_mode == "full"
        hac200 = self.read_register_block(ser, 0x40, 200, 5) if hac1_full else None
        if hac200 is not None:
            self._mirror_active_block(0x40, 3, 200, hac200)
        if hac1_mode == "probe":
            self.probe_hac1_if_due(ser)
        # Keep the two remaining native HCP4 blocks alive even though their
        # individual fields are not named yet.
        main1024 = self.read_register_block(ser, 1, 1024, 6)
        if main1024 is not None:
            self._mirror_active_block(1, 3, 1024, main1024)
        main1032 = self.read_register_block(ser, 1, 1032, 4)
        if main1032 is not None:
            self._mirror_active_block(1, 3, 1032, main1032)
        # HAC1 register 101 is its afterheat output level (0..n, one step per
        # ~60 s controller tick); read for diagnostics and Pi-side control.
        hac100 = self.read_register_block(ser, 0x40, 100, 2) if hac1_full else None
        if hac100 is not None and len(hac100) == 2:
            if self.state.get("hac1_output_level") != hac100[1]:
                self.state["hac1_output_level_changed_monotonic"] = time.monotonic()
            self.state["hac1_output_level"] = hac100[1]
            self.state["hac1_output_level_monotonic"] = time.monotonic()
        hac205 = self.read_register_block(ser, 0x40, 205, 5) if hac1_full else None
        if hac205 is not None:
            self._mirror_active_block(0x40, 3, 205, hac205)
        if fan_pair is not None:
            self.publish("fan_extract_percent", fan_pair[0])
            self.publish("fan_supply_percent", fan_pair[1])
            self.update_unit_frost_protection(fan_pair)
        if temperatures is not None:
            for legacy_key, canonical_key, raw in zip(
                ("outdoor_temp", "supply_temp", "extract_temp", "exhaust_temp"),
                ("outdoor_temperature", "supply_temperature", "extract_temperature", "exhaust_temperature"),
                temperatures,
            ):
                value = decode_temperature(raw)
                self.publish_temperature(legacy_key, value)
                self.publish_temperature(canonical_key, value)
            self.state["temperature_sample_monotonic"] = time.monotonic()
            self.state["temperature_source"] = "hch5_fc04_active"
        if status is not None:
            humidity_raw, extract_rpm, supply_rpm, bypass_raw, status_code = status
            self.publish("heat_recovery_efficiency", humidity_raw)
            self.publish("fan_extract_rpm", extract_rpm)
            self.publish("fan_supply_rpm", supply_rpm)
            self.publish_bypass_raw(bypass_raw)
            self._note_status_code(status_code)
            self.publish("status_code", status_code)
            measured_rh = round(humidity_raw * 100 / 255, 1) if 0 < humidity_raw <= 255 else None
            # MK1 FC04 register 4 already tracks extract humidity. Applying
            # T4/T3 compensation introduced a strong outdoor-temperature bias.
            self.publish("measured_relative_humidity", measured_rh)
            self.publish("relative_humidity", measured_rh)
            self.publish("humidity", measured_rh)
        if hac200 is not None and hac200[:3] == [0x3000, 0x1100, 0]:
            if 300 <= hac200[3] <= 10000:
                self.publish("co2", hac200[3])
            self.publish("hac1_connected", True)
        elif hac200 is None and (hac1_full or self.state.get("hac1_connected") is not False):
            self.publish("hac1_connected", False)
        if main1024 is not None:
            self.publish("mk1_block_1024", ",".join(map(str, main1024)))
            self.apply_filter_block(main1024, "hac1_block_1024_active")
        if main1032 is not None:
            self.publish("mk1_block_1032", ",".join(map(str, main1032)))
        if hac205 is not None:
            self.publish("hac1_block_205", ",".join(map(str, hac205)))
            # Register 205 is T2AH: air temperature after the HAC1 heating
            # coil. Ordinary unit T2 (supply_temp) is the temperature before
            # the coil, so together they form the valid air-side delta.
            t2ah = temperature_in(hac205[0], *T2AH_WINDOW) if len(hac205) == 5 else None
            frost = temperature_in(hac205[1], *FROST_SENSOR_WINDOW) if len(hac205) == 5 else None
            if t2ah is not None:
                self.publish_temperature("heating_coil_after_temperature", t2ah)
            if frost is not None:
                self.publish_temperature("heating_coil_frost_temperature", frost)
            # Same verified register-209 semantics as decode(): 0 is inactive
            # and 16 is active when words 207/208 contain the HAC1 markers.
            if len(hac205) == 5 and hac205[2:4] == [0x8000, 0x8000]:
                self.publish("afterheat_active", hac205[4] == 16)
        if any(value is not None for value in (temperatures, status, hac200)):
            self.last_bus_frame = time.monotonic()
        try:
            self.register_scan_step(ser)
        except Exception:  # diagnostics must never interrupt control
            LOG.exception("Register scan step failed")
            self._register_scan_queue = []
        self.last_master_poll = time.monotonic()

    def poll_afterheat_setpoint(self, ser: serial.Serial):
        if self.hac1_poll_mode() != "full":
            return
        values = self.read_register_block(ser, 0x40, 185, 5)
        if values is None:
            return
        # read_register_block consumes the response internally. Reconstruct
        # the same valid RTU response for receive-only raw-TCP consumers.
        if getattr(self, "tcp_mirror", None) is not None:
            body = bytes([0x40, 0x03, len(values) * 2]) + b"".join(
                value.to_bytes(2, "big") for value in values
            )
            self.tcp_mirror.broadcast(body + crc16(body).to_bytes(2, "little"))
        if (
            values[0] & 1 == 1
            and values[2] == 15
            and values[1] % 256 == 0
            and 0 <= values[1] <= 40 * 256
        ):
            selection = values[1] // 256
            self.publish(
                "afterheat_selection",
                "off" if selection == 0 else selection,
                source="pi_active_hac1_register_186",
            )
            if selection:
                self.publish(
                    "afterheat_setpoint", selection,
                    source="pi_active_hac1_register_186",
                )

    def poll_hrc2_t5(self, ser: serial.Serial):
        # Register 184 on slave 0x40 er HRC2-fjernbetjeningens egen
        # temperaturføler (T5). Verificeret 2026-08-28 mod HRC2-displayet
        # (rå 2190 = 21.90 stemte med skærmens 21 grader). Bussen
        # udsender aldrig dette register af sig selv, så det skal
        # forespørges aktivt her og genudsendes til raw-TCP-lytterne.
        if self.hac1_poll_mode() != "full":
            return
        values = self.read_register_block(ser, 0x40, 184, 1)
        if values is None:
            return
        if getattr(self, "tcp_mirror", None) is not None:
            body = bytes([0x40, 0x03, len(values) * 2]) + b"".join(
                value.to_bytes(2, "big") for value in values
            )
            self.tcp_mirror.broadcast(body + crc16(body).to_bytes(2, "little"))
        value = temperature_in(values[0], 5.0, 40.0)
        if value is not None:
            self.publish_temperature("hrc2_t5_temperature", value)

    def poll_temperature_snapshot(self, ser: serial.Serial):
        """Read all seven temperatures in one FC03 transaction, without writes."""
        if self.hac1_poll_mode() != "full":
            return  # without a HAC 1 the unit's own FC04 block carries T1..T4
        values = self.read_register_block(ser, 0x40, 180, 30)
        if values is None:
            return
        if getattr(self, "tcp_mirror", None) is not None:
            # Pair the request and response for unambiguous decoder routing.
            request = self.read_frame(180, 30, slave=0x40)
            body = bytes([0x40, 3, 60]) + b"".join(
                value.to_bytes(2, "big") for value in values
            )
            self.tcp_mirror.broadcast(request + body + crc16(body).to_bytes(2, "little"))

        temperature = decode_temperature

        # 180=T1, 181=T2 before the external afterheater, 182=T3, 183=T4,
        # 184=T5, 205=T2AH after the coil, 206=frost/water-side sensor.
        snapshot = {
            "outdoor_temperature": temperature(values[0]),
            "supply_temperature": temperature(values[1]),
            "extract_temperature": temperature(values[2]),
            "exhaust_temperature": temperature(values[3]),
            "room_temperature": temperature(values[4]),
            "heating_coil_after_temperature": temperature_in(values[25], *T2AH_WINDOW),
            "heating_coil_frost_temperature": temperature_in(values[26], *FROST_SENSOR_WINDOW),
        }
        aliases = {
            "outdoor_temperature": "outdoor_temp",
            "supply_temperature": "supply_temp",
            "extract_temperature": "extract_temp",
            "exhaust_temperature": "exhaust_temp",
            "room_temperature": "hrc2_t5_temperature",
        }
        for key, value in snapshot.items():
            if value is None:
                continue
            self.publish_temperature(key, value)
            if key in aliases:
                self.publish_temperature(aliases[key], value)
        if snapshot["supply_temperature"] is not None:
            self.state["temperature_sample_monotonic"] = time.monotonic()
            self.state["temperature_source"] = "hac1_snapshot_180_209"
        if len(values) >= 30:
            self.publish("afterheat_active", values[29] == 16)

    def poll_bypass_request(self, ser: serial.Serial):
        # Physical HCP4 capture: slave 1, register 68, 0=OFF and 255=ON.
        # This request is separate from the physical damper readback.
        values = self.read_register_block(ser, 1, 68, 1)
        if values is None:
            return
        if getattr(self, "tcp_mirror", None) is not None:
            body = bytes([1, 0x03, len(values) * 2]) + b"".join(
                value.to_bytes(2, "big") for value in values
            )
            self.tcp_mirror.broadcast(body + crc16(body).to_bytes(2, "little"))
        raw = values[0]
        self.publish("bypass_request_raw", raw)
        if raw in (0, 255):
            self.publish("bypass_request", "ON" if raw == 255 else "OFF")
        else:
            LOG.error("Ugyldig bypass-request readback fra register 68: %s", raw)

    def write_bypass_request(self, ser: serial.Serial, requested: str):
        requested = requested.lower()
        if requested not in {"off", "on"}:
            raise ValueError("bypass request must be off or on")
        if requested == "on" and self.fireplace_gateway_active:
            raise RuntimeError("bypass cannot be enabled during fireplace mode")
        desired = 255 if requested == "on" else 0
        current_values = self.read_register_block(ser, 1, 68, 1)
        if current_values is None or current_values[0] not in (0, 255):
            raise RuntimeError(f"unsafe bypass pre-read: {current_values}")
        if current_values[0] != desired:
            self.write_one(ser, 68, desired)
        actual = None
        for _attempt in range(3):
            values = self.read_register_block(ser, 1, 68, 1)
            if values is not None:
                actual = values[0]
                if actual == desired:
                    break
            time.sleep(0.1)
        if actual != desired:
            self.publish("control_status", "bypass_readback_mismatch")
            raise RuntimeError(f"bypass readback mismatch: {actual}, expected {desired}")
        self.publish("bypass_request_raw", actual)
        self.publish("bypass_request", "ON" if actual == 255 else "OFF")
        return requested

    def verify_control_pair(self, ser: serial.Serial):
        if self.override_mode is None:
            return
        actual = self.read_fan_pair(ser)
        if actual is None:
            self.publish("control_status", "readback_failed")
            return
        extract, supply = actual
        self.publish("fan_extract_percent", extract)
        self.publish("fan_supply_percent", supply)
        self.update_mode()
        expected = CONTROL_STEPS[self.override_mode]
        self.publish("control_status", "active" if actual == expected else "readback_mismatch")
        LOG.info(
            "Kontrol læst tilbage: %s/%s (forventet %s/%s)",
            extract,
            supply,
            *expected,
        )

    def write_fireplace_pattern(
        self,
        ser: serial.Serial,
        bypass_request: int,
        reg76: int,
        extract: int,
        supply: int,
    ):
        # Nøjagtig rækkefølge fra den rene passive HRC2-optagelse.
        self.write_one(ser, 68, bypass_request)
        self.write_one(ser, 76, reg76)
        self.write_one(ser, 67, supply)
        self.write_one(ser, 66, extract)

    def publish_fireplace_timer(self):
        if not self.fireplace_gateway_active:
            self.publish("fireplace_remaining", 0)
            return
        remaining = max(0.0, self.fireplace_until_monotonic - time.monotonic())
        self.publish("fireplace_remaining", math.ceil(remaining / 60.0))

    def fireplace_supply(self) -> int:
        """The supply percent of the running fireplace pattern: the overpressure's, else its own."""
        assert self.fireplace_restore is not None
        override = getattr(self, "fireplace_supply_override", None)
        return int(override) if override is not None else int(self.fireplace_restore[3])

    def _note_fireplace_base(self, supply: int | None) -> None:
        """The supply percent the fireplace runs with by itself, for the controlled overpressure."""
        self.fireplace_supply_override = None
        state = getattr(self, "state", None)
        if isinstance(state, dict):
            state["fireplace_base_supply_percent"] = supply

    def set_fireplace_supply(self, ser: serial.Serial, percent: object) -> int | None:
        """Controlled overpressure: write this supply percent inside the running fireplace pattern.

        None gives the fireplace its own supply (the one it started with) back. Outside a fireplace
        nothing is written. The value is written at once and then every second by the fireplace
        loop; stopping the fireplace restores the saved pair as always, so nothing outlasts it.
        """
        if not self.fireplace_gateway_active or self.fireplace_restore is None:
            self.fireplace_supply_override = None
            return None
        if percent is None:
            override = None
        else:
            override = int(percent)
            if not 0 < override <= 100:
                raise RuntimeError(f"fireplace supply out of range: {percent}")
        if override == self.fireplace_supply_override:
            return self.fireplace_supply()
        self.fireplace_supply_override = override
        supply = self.fireplace_supply()
        self.write_fireplace_pattern(ser, 0, 1, 0, supply)
        self.last_fireplace_write = time.monotonic()
        self.publish("fan_supply_percent", supply)
        LOG.info("Pejs: indblæsning %s %% (%s)", supply, "styret overtryk" if override is not None else "pejsens egen")
        return supply

    def start_fireplace(self, ser: serial.Serial):
        if self.fireplace_gateway_active:
            return
        if self.override_mode is not None:
            self.publish("control_status", "fireplace_rejected_fan_override")
            return
        pair = self.read_fan_pair(ser)
        bypass_request_values = self.read_register_block(ser, 1, 68, 1)
        reg76_values = self.read_register_block(ser, 1, 76, 1)
        if pair is None or bypass_request_values is None or reg76_values is None:
            self.publish("control_status", "fireplace_read_failed")
            return
        bypass_request = bypass_request_values[0]
        reg76 = reg76_values[0]
        extract, supply = pair
        standby_active = bool(getattr(self, "standby_gateway_active", False))
        if reg76 == 1 and not standby_active:
            if extract > 0 and supply > 0:
                # Left over from a previous mode that ended while the gateway was away; fans run.
                reg76 = 0
            elif extract == 0 and supply == 0:
                # Leftover standby pattern when standby is not active: clear reg 76 with safe pair.
                reg76 = 0
                extract, supply = 55, 43
                self.publish("standby", False)
        if bypass_request != 0 or reg76 != 0 or not (0 < supply <= 100):
            LOG.error(
                "Pejs afvist fra uventet tilstand: bypass_request=%s reg76=%s pair=%s/%s",
                bypass_request,
                reg76,
                extract,
                supply,
            )
            self.publish("control_status", "fireplace_invalid_start_state")
            return
        self.fireplace_restore = (bypass_request, reg76, extract, supply)
        self._note_fireplace_base(supply)
        self.fireplace_until_epoch = time.time() + FIREPLACE_DURATION_SECONDS
        self.fireplace_until_monotonic = time.monotonic() + FIREPLACE_DURATION_SECONDS
        try:
            self.write_fireplace_pattern(ser, 0, 1, 0, supply)
        except Exception:
            LOG.exception("Pejs kunne ikke startes; gendanner")
            controller = getattr(self, "controller", None)
            if controller is None or controller.hardware_writes_allowed():
                try:
                    self.write_fireplace_pattern(ser, bypass_request, reg76, extract, supply)
                except Exception as restore_error:
                    LOG.warning("Pejs-gendannelse efter fejl sprunget over: %s", restore_error)
            self.fireplace_restore = None
            self._note_fireplace_base(None)
            self.publish("control_status", "fireplace_write_failed")
            return
        self.fireplace_gateway_active = True
        self.last_fireplace_write = time.monotonic()
        self.special_mode_flag = 1
        self.save_fireplace_state()
        self.publish("fireplace_gateway", "ON")
        self.publish("fireplace", True)
        self.publish("fan_extract_percent", 0)
        self.publish("fan_supply_percent", supply)
        self.publish("operating_mode", "fireplace_gateway")
        self.publish("control_status", "fireplace_active")
        self.publish_fireplace_timer()
        LOG.info("Pejs-ventilation startet i 15 minutter med indblæsning %s", supply)

    def start_standby(self, ser: serial.Serial):
        """Stop both fans with the standby pattern HRC2/HCP4 use (fireplace pattern, supply 0)."""
        if self.standby_gateway_active:
            return
        if self.fireplace_gateway_active:
            self.stop_fireplace(ser)
        pair = self.read_fan_pair(ser)
        bypass_values = self.read_register_block(ser, 1, 68, 1)
        reg76_values = self.read_register_block(ser, 1, 76, 1)
        if pair is None or bypass_values is None or reg76_values is None:
            raise RuntimeError("standby: unit state could not be read")
        extract, supply = pair
        bypass_request = bypass_values[0] if bypass_values[0] in (0, 255) else 0
        # After a restart during standby the unit already reads 0/0: restore a
        # valid pair; the controller writes the wanted pair right after anyway.
        if extract <= 0 or supply <= 0:
            extract, supply = 55, 43
        self.standby_restore = (bypass_request, 0, extract, supply)
        self.write_fireplace_pattern(ser, 0, 1, 0, 0)
        self.standby_gateway_active = True
        self.last_standby_write = time.monotonic()
        self.special_mode_flag = 1
        self.publish("standby", True)
        self.publish("fan_extract_percent", 0)
        self.publish("fan_supply_percent", 0)
        self.publish("operating_mode", "standby")
        self.publish("control_status", "standby_active")
        LOG.info("Anlæg slukket (standby); gendannes til %s/%s", extract, supply)

    def stop_standby(self, ser: serial.Serial):
        restored_pair: tuple[int, int] | None = None
        if self.standby_restore is not None:
            bypass_request, reg76, extract, supply = self.standby_restore
            restored_pair = (extract, supply)
            self.write_fireplace_pattern(ser, bypass_request, reg76, extract, supply)
            time.sleep(0.15)
            self.write_fireplace_pattern(ser, bypass_request, reg76, extract, supply)
        self.standby_gateway_active = False
        self.standby_restore = None
        self.special_mode_flag = 0
        self.publish("standby", False)
        if restored_pair is not None:
            self.publish("fan_extract_percent", restored_pair[0])
            self.publish("fan_supply_percent", restored_pair[1])
            self.update_mode()
        self.publish("control_status", "idle")
        LOG.info("Anlæg tændt igen efter standby")

    def extend_fireplace(self):
        self.fireplace_until_epoch = time.time() + FIREPLACE_DURATION_SECONDS
        self.fireplace_until_monotonic = time.monotonic() + FIREPLACE_DURATION_SECONDS
        self.save_fireplace_state()
        self.publish_fireplace_timer()

    def adopt_or_clear_saved_fireplace(self, ser: serial.Serial, *, keep: bool):
        """Handle a fireplace pattern left on the unit by a restart (controller mode).

        Uses the saved restore values when there are any, else accepts the plain
        fireplace pattern read from the unit (76=1, extract 0, supply on). With
        ``keep`` the fireplace carries on under the gateway; without it the unit
        gets its fans back. A restart during standby (supply 0) is left alone.
        """
        saved, self.startup_fireplace = self.startup_fireplace, None
        restore = tuple(saved["restore"]) if saved else None
        if restore is None:
            if getattr(self, "fireplace_pattern_checked", False):
                return
            self.fireplace_pattern_checked = True
            pair = self.read_fan_pair(ser)
            bypass_values = self.read_register_block(ser, 1, 68, 1)
            reg76_values = self.read_register_block(ser, 1, 76, 1)
            if pair is None or bypass_values is None or reg76_values is None:
                return
            extract, supply = pair
            standby_active = bool(getattr(self, "standby_gateway_active", False))
            if reg76_values[0] != 1 or standby_active:
                return
            bypass = bypass_values[0] if bypass_values[0] in (0, 255) else 0
            if extract > 0 and supply > 0:
                restore, keep = (bypass, 0, extract, supply), False
            elif extract == 0 and 0 <= supply <= 100:
                # The extract value before the restart is unknown: any valid pair does,
                # the controller writes the wanted pair right after.
                restore = (bypass, 0, supply, supply)
                if supply == 0:
                    restore, keep = (bypass, 0, 55, 43), False
                    self.publish("standby", False)
            else:
                return
        self.fireplace_pattern_checked = True
        bypass_request, reg76, extract, supply = restore
        if keep:
            self.fireplace_restore = restore
            self._note_fireplace_base(supply)
            self.fireplace_gateway_active = True
            self.write_fireplace_pattern(ser, 0, 1, 0, supply)
            self.last_fireplace_write = time.monotonic()
            self.special_mode_flag = 1
            self.extend_fireplace()
            self.publish("fireplace_gateway", "ON")
            self.publish("fireplace", True)
            self.publish("operating_mode", "fireplace_gateway")
            self.publish("control_status", "fireplace_active")
            LOG.info("Pejs fra før genstarten fortsætter")
            return
        self.write_fireplace_pattern(ser, bypass_request, reg76, extract, supply)
        time.sleep(0.15)
        self.write_fireplace_pattern(ser, bypass_request, reg76, extract, supply)
        self.fireplace_restore = None
        self._note_fireplace_base(None)
        self.save_fireplace_state()
        self.special_mode_flag = 0
        self.publish("fireplace_gateway", "OFF")
        self.publish("fireplace", False)
        self.publish("fireplace_remaining", 0)
        LOG.warning("Pejsemønster fra før genstarten fjernet; ventilatorerne kører igen")

    def resume_fireplace(self, ser: serial.Serial):
        if self.startup_fireplace is None:
            return
        saved = self.startup_fireplace
        self.startup_fireplace = None
        remaining = float(saved["until"]) - time.time()
        if remaining <= 0:
            self.save_fireplace_state()
            return
        self.fireplace_restore = tuple(saved["restore"])
        bypass_request, reg76, _extract, supply = self.fireplace_restore
        self._note_fireplace_base(supply)
        self.fireplace_gateway_active = True
        self.fireplace_until_epoch = float(saved["until"])
        self.fireplace_until_monotonic = time.monotonic() + remaining
        self.write_fireplace_pattern(ser, 0, 1, 0, supply)
        self.last_fireplace_write = time.monotonic()
        self.special_mode_flag = 1
        self.publish("fireplace_gateway", "ON")
        self.publish("fireplace", True)
        self.publish("fan_extract_percent", 0)
        self.publish("fan_supply_percent", supply)
        self.publish("operating_mode", "fireplace_gateway")
        self.publish("control_status", "fireplace_active")
        self.publish_fireplace_timer()
        LOG.info("Gemt Pejs-ventilation genoptaget efter opstart")

    def stop_fireplace(self, ser: serial.Serial, clear_saved_state: bool = True):
        restored_pair: tuple[int, int] | None = None
        if self.fireplace_restore is not None:
            bypass_request, reg76, extract, supply = self.fireplace_restore
            restored_pair = (extract, supply)
            self.write_fireplace_pattern(ser, bypass_request, reg76, extract, supply)
            time.sleep(0.15)
            self.write_fireplace_pattern(ser, bypass_request, reg76, extract, supply)
        self.fireplace_gateway_active = False
        self.fireplace_restore = None
        self._note_fireplace_base(None)
        self.special_mode_flag = 0
        if clear_saved_state:
            self.save_fireplace_state()
        self.publish("fireplace_gateway", "OFF")
        self.publish("fireplace", False)
        self.publish("fireplace_remaining", 0)
        if restored_pair is not None:
            self.publish("fan_extract_percent", restored_pair[0])
            self.publish("fan_supply_percent", restored_pair[1])
            self.update_mode()
        self.publish("mode", MODE_LABELS["auto"])
        self.publish("control_status", "idle")
        LOG.info("Pejs-ventilation stoppet og AUTO-værdier gendannet")

    def apply_control_command(self, ser: serial.Serial, mode: str):
        if self.fireplace_gateway_active:
            if mode == "auto":
                self.stop_fireplace(ser)
            else:
                self.publish("control_status", "fan_mode_rejected_fireplace_active")
            return
        if mode == "auto":
            restore_pair = self.restore_pair
            previous_override = self.override_mode
            if restore_pair is None or previous_override is None:
                self.publish("control_status", "auto_no_saved_pair")
                self.update_mode()
                LOG.error("HRC-AUTO afvist: intet gemt AUTO-fanpar")
                return
            self.override_mode = None
            try:
                # write_hrc_auto_sequence bruger previous_override som
                # readback-startpunkt, så sæt det kortvarigt under kaldet.
                self.override_mode = previous_override
                self.write_hrc_auto_sequence(ser, restore_pair)
            except Exception:
                self.override_mode = previous_override
                LOG.exception("HRC-AUTO-sekvens kunne ikke sendes")
                self.publish("control_status", "auto_command_failed")
                self.update_mode()
                return
            self.override_mode = None
            self.restore_pair = None
            self.save_control_state()
            self.publish("fan_extract_percent", restore_pair[0])
            self.publish("fan_supply_percent", restore_pair[1])
            self.publish("control_status", "auto_command_sent")
            self.update_mode()
            LOG.info("Verificeret HRC-AUTO-sekvens sendt; afventer fysisk readback")
            return
        if self.restore_pair is None:
            self.restore_pair = self.read_fan_pair(ser)
            if self.restore_pair is None:
                LOG.error("Mode %s afvist: aktuelle AUTO-værdier kunne ikke læses", mode)
                self.publish("control_status", "read_failed")
                return
            LOG.info("Gemmer værdier til AUTO-gendannelse: %s/%s", *self.restore_pair)
        self.override_mode = mode
        self.write_pair(ser, *CONTROL_STEPS[mode])
        self.last_override_write = time.monotonic()
        self.save_control_state()
        self.publish("mode", MODE_LABELS[mode])
        self.verify_control_pair(ser)
        self.last_control_verify = time.monotonic()
        LOG.info("Mode aktiveret: %s", mode)

    def warn_main_loop(self, text: str) -> None:
        """Log the same main-loop warning at most once a minute."""
        now = time.monotonic()
        recent = {
            key: at for key, at in getattr(self, "main_loop_warnings", {}).items()
            if now - at < MAIN_LOOP_WARNING_REPEAT_SECONDS
        }
        if text not in recent:
            recent[text] = now
            LOG.warning("%s", text)
        self.main_loop_warnings = recent

    def watchdog_exit(self, reason: str) -> RuntimeError:
        """Record a watchdog exit and arm a hard exit, so a hung cleanup cannot keep the process alive.

        systemd's Restart=always only acts once the process is gone. The
        cleanup in the finally (controller stop, afterheat restore) may block
        on a lock held by the very thread that stalled.
        """
        # Arm the hard exit first: a hung disk must not keep the process alive.
        self.arm_hard_exit()
        LOG.error("Vagthund: %s", reason)
        controller = getattr(self, "controller", None)
        config = getattr(controller, "config", None)
        if config is not None:
            try:
                record_watchdog_restart(Path(config.path).parent / WATCHDOG_RESTART_FILE, reason)
            except Exception:  # noqa: BLE001 - the restart itself matters more than the log
                LOG.exception("Vagthund: kunne ikke skrive genstartsloggen")
        return RuntimeError(reason)

    def arm_hard_exit(self, seconds: float | None = None) -> threading.Timer:
        timer = getattr(self, "hard_exit_timer", None)
        if timer is None:
            timer = threading.Timer(HARD_EXIT_SECONDS if seconds is None else seconds, os._exit, (1,))
            timer.daemon = True
            timer.start()
            self.hard_exit_timer = timer
        return timer

    def main_loop_stalled(self, now: float | None = None) -> float | None:
        """Seconds since the serial main loop last turned over, when that is too long."""
        stamp = getattr(self, "last_main_loop_monotonic", None)
        if stamp is None:
            return None
        age = (time.monotonic() if now is None else now) - stamp
        return age if age > MAIN_LOOP_STALL_SECONDS else None

    def start_main_loop_watchdog(self) -> threading.Event:
        """Watch the serial main loop from its own thread.

        The main loop watches the controller thread, but nothing watched the
        main loop: a blocked serial call would leave the process alive with
        the bus dead. On a stall the hard exit is armed (systemd restarts).
        """
        stop = threading.Event()

        def watch():
            while not stop.wait(MAIN_LOOP_WATCHDOG_INTERVAL_SECONDS):
                age = self.main_loop_stalled()
                if age is not None:
                    self.running = False
                    self.watchdog_exit(f"Hovedløkken på RS485 har stået stille i {age:.0f} sekunder; genstarter gateway")
                    return

        thread = threading.Thread(target=watch, name="main-loop-watchdog", daemon=True)
        thread.start()
        return stop

    def restore_on_exit(self, ser: serial.Serial):
        # The last will runs for every entry point: the controller entry point
        # sets control_enabled=False, yet ControllerRuntime drives the HAC1
        # setpoint and the fireplace pattern through the hardware queue.
        # It runs once only, even if a second stop path reaches it.
        if getattr(self, "exit_restore_done", False):
            return
        self.exit_restore_done = True
        self.restore_afterheat_on_exit(ser)
        if self.fireplace_gateway_active:
            # A fireplace the gateway runs is ended, so the unit never stays
            # without extract while the Pi is down. The saved state lets the
            # controller pick it up again after a restart. In controller mode
            # the write goes through the master gate (HCP4 always wins).
            controller = getattr(self, "controller", None)
            master = getattr(controller, "master", None)
            if self.control_enabled or master is None or master.writes_allowed():
                try:
                    self.stop_fireplace(ser, clear_saved_state=False)
                except Exception:
                    LOG.exception("Kunne ikke gendanne Pejs-værdier ved stop")
        if not self.control_enabled or self.restore_pair is None:
            return
        try:
            self.write_pair(ser, *self.restore_pair)
            time.sleep(0.15)
            self.write_pair(ser, *self.restore_pair)
            LOG.info("Værdier gendannet ved stop: %s/%s", *self.restore_pair)
        except Exception:
            LOG.exception("Kunne ikke gendanne værdier ved stop")

    def restore_afterheat_on_exit(self, ser: serial.Serial):
        """Leave HAC1 the plain whole-degree target so it keeps control on its own.

        Under the Pi afterheat control the setpoint in HAC1 is a step command
        (e.g. 2 K above the air); after a stop it would otherwise stay there.
        """
        controller = getattr(self, "controller", None)
        if controller is None:
            return
        try:
            if not controller.master.writes_allowed():
                return
            if not getattr(controller.engine, "hac1_hardware", True) or self.hac1_poll_mode() != "full":
                return
            # A stalled controller thread may hold the engine lock: wait only briefly.
            target = controller.engine.afterheat_native_setpoint(lock_timeout=EXIT_LOCK_TIMEOUT_SECONDS)
            if target is None or controller.engine.last_applied.get("afterheat_setpoint") == target:
                return
            self.write_afterheat_setpoint(ser, target)
            LOG.info("Eftervarme-setpunkt sat til %s °C ved stop (HAC1 styrer selv)", target)
        except Exception:
            LOG.exception("Kunne ikke sætte eftervarme-setpunktet ved stop")

    def unit_generation(self) -> str:
        unit_cfg = self.cfg.get("unit") if isinstance(self.cfg.get("unit"), dict) else {}
        return str(unit_cfg.get("generation", "mk1")).lower()

    def run_mk2(self):
        """HCH5 MKII: poll the unit over Modbus (RS485 or TCP) instead of listening to an MK1 bus."""
        import mk2
        from mk2_bridge import Mk2Bridge, ReadOnlyModbusProxy

        unit_cfg = self.cfg.get("unit") or {}
        serial_cfg = self.cfg.get("serial", {})
        unit_id = int(unit_cfg.get("unit_id", 1))
        ser = None
        if str(unit_cfg.get("transport", "rtu")).lower() == "tcp":
            transport = mk2.ModbusTcp(str(unit_cfg["host"]), int(unit_cfg.get("port", 502)), unit_id)
        else:
            ser = serial.Serial(
                port=serial_cfg["port"], baudrate=int(serial_cfg.get("baudrate", 19200)),
                bytesize=serial.EIGHTBITS, parity=serial_cfg.get("parity", "E"),
                stopbits=serial.STOPBITS_ONE, timeout=0.2, exclusive=True,
            )
            transport = mk2.ModbusRtu(ser, unit_id, timeout=1.0)
        self.mk2_bridge = Mk2Bridge(
            mk2.Mk2Unit(transport),
            self.publish,
            lambda: (self.controller.config.data.get("profiles") or {}),
        )
        proxy = None
        if int(unit_cfg.get("proxy_port", 0) or 0) > 0:
            proxy = ReadOnlyModbusProxy(transport, str(unit_cfg.get("proxy_bind", "0.0.0.0")), int(unit_cfg["proxy_port"]))
            proxy.start()
        dashboard_cfg = self.cfg.get("dashboard", {})
        dashboard = None
        if bool(dashboard_cfg.get("enabled", False)):
            dashboard = ControllerDashboardHttpServer(
                str(dashboard_cfg.get("bind", "0.0.0.0")),
                int(dashboard_cfg.get("port", 8080)),
                self.state,
                self.device_name,
                dashboard_cfg.get("preheater_url", "http://127.0.0.1:4197/temperatures"),
                controller_runtime=self.controller,
            )
            dashboard.start()
        self.dashboard = dashboard
        self.connect()
        self.publish("gateway_mode", "mk2_controller")
        self.publish("control_status", "idle")
        self.reader_started_at = time.monotonic()
        try:
            self.mk2_bridge.poll()
        except Exception as error:
            LOG.warning("MK2 initial poll failed: %s", error)
        self.controller.start()
        self.last_main_loop_monotonic = time.monotonic()
        main_loop_watchdog = self.start_main_loop_watchdog()
        last_poll = last_answer = time.monotonic()
        try:
            while self.running:
                self.last_main_loop_monotonic = time.monotonic()
                loop_health = getattr(self.controller, "loop_health", None)
                if callable(loop_health):
                    health = loop_health()
                    if getattr(self.controller, "thread", None) is not None and not health["thread_alive"]:
                        raise self.watchdog_exit("Controller thread stopped; restarting gateway")
                    age = health["last_success_age_seconds"]
                    started = getattr(self.controller, "started_monotonic", None)
                    if age is not None and age > CONTROLLER_STALL_SECONDS:
                        raise self.watchdog_exit("Controller has not completed a cycle for 120 s; restarting gateway")
                    if (age is None and started is not None
                            and time.monotonic() - started > CONTROLLER_FIRST_CYCLE_GRACE_SECONDS):
                        raise self.watchdog_exit(
                            "Controller has not completed its first cycle in 300 s; restarting gateway")
                if self.controller_reload_requested:
                    self.controller_reload_requested = False
                    with self.controller.config.lock:
                        self.controller.config.load()
                    LOG.info("Controller configuration reloaded")
                self.process_controller_hardware(ser)
                if time.monotonic() - last_poll >= 3.0:
                    try:
                        if self.mk2_bridge.poll():
                            last_answer = time.monotonic()
                    except Exception as error:
                        LOG.warning("MK2 poll failed: %s", error)
                    last_poll = time.monotonic()
                    if ser is not None and last_poll - last_answer >= MK2_SILENT_SECONDS:
                        raise self.watchdog_exit(
                            f"HCH5 MKII har ikke svaret i {last_poll - last_answer:.0f} sekunder; genstarter gateway")
                time.sleep(0.2)
        finally:
            main_loop_watchdog.set()
            try:
                self.controller.stop()
            except Exception:
                LOG.exception("MK2: fejl ved stop af controller")
            try:
                bridge = getattr(self, "mk2_bridge", None)
                if bridge is not None:
                    engine = getattr(self.controller, "engine", None)
                    last_applied = getattr(engine, "last_applied", {}) or {}
                    if (getattr(self, "fireplace_gateway_active", False)
                            or getattr(self, "state", {}).get("fireplace") is True
                            or last_applied.get("fireplace") is True):
                        try:
                            bridge.apply("fireplace", False)
                        except Exception:
                            LOG.exception("MK2: kunne ikke slukke pejs ved stop")
                    if (getattr(bridge, "standby", False)
                            or getattr(self, "standby_gateway_active", False)
                            or getattr(self, "state", {}).get("standby") is True
                            or last_applied.get("standby") is True):
                        try:
                            bridge.apply("standby", False)
                        except Exception:
                            LOG.exception("MK2: kunne ikke afslutte standby ved stop")
            except Exception:
                LOG.exception("MK2: fejl under oprydning ved stop")
            for cleanup_fn in (
                lambda: proxy.stop() if proxy is not None else None,
                lambda: dashboard.stop() if dashboard is not None else None,
                lambda: self.controller.save_afterheat_store() if callable(getattr(self.controller, "save_afterheat_store", None)) else None,
                transport.close,
                lambda: ser.close() if ser is not None else None,
            ):
                try:
                    cleanup_fn()
                except Exception:
                    LOG.exception("MK2: oprydningsfejl ved stop")
            if self.mqtt_enabled:
                try:
                    self.client.publish(f"{self.prefix}/availability", "offline", retain=True)
                    self.client.loop_stop()
                    self.client.disconnect()
                except Exception:
                    LOG.exception("MK2: fejl ved MQTT-nedlukning")

    def run(self):
        if self.unit_generation() == "mk2":
            return self.run_mk2()
        serial_cfg = self.cfg["serial"]
        tcp_cfg = self.cfg.get("raw_tcp", {})
        tcp_mirror = None
        if bool(tcp_cfg.get("enabled", False)):
            tcp_mirror = ReadOnlyTcpMirror(
                str(tcp_cfg.get("bind", "127.0.0.1")),
                int(tcp_cfg.get("port", 4196)),
                int(tcp_cfg.get("max_clients", 4)),
            )
            tcp_mirror.start()
        self.tcp_mirror = tcp_mirror
        dashboard_cfg = self.cfg.get("dashboard", {})
        dashboard = None
        if bool(dashboard_cfg.get("enabled", False)):
            dashboard = ControllerDashboardHttpServer(
                str(dashboard_cfg.get("bind", "0.0.0.0")),
                int(dashboard_cfg.get("port", 8080)),
                self.state,
                self.device_name,
                dashboard_cfg.get("preheater_url", "http://127.0.0.1:4197/temperatures"),
                controller_runtime=self.controller,
            )
            dashboard.start()
        self.dashboard = dashboard
        sniffer = RtuSniffer(
            serial_cfg["port"],
            int(serial_cfg.get("baudrate", 19200)),
            serial_cfg.get("parity", "E"),
            int(serial_cfg.get("deduplicate_ms", 250)),
        )
        self.connect()
        if self.master_mode:
            gateway_mode = "hcp4_replacement_test"
        else:
            gateway_mode = "experimental_control" if self.control_enabled else "passive_listener"
        self.publish("gateway_mode", gateway_mode)
        self.publish("control_status", "idle" if self.control_enabled else "read_only")
        self.publish_filter_status()
        if self.night_mode_active is not None:
            self.publish("night_mode", self.night_mode_active)
        if self.startup_fireplace is None:
            self.publish("fireplace_gateway", "OFF")
            self.publish("fireplace_remaining", 0)
        with sniffer.open() as ser:
            self.reader_started_at = time.monotonic()
            LOG.info("Aflæsning startet på %s", serial_cfg["port"])
            self.controller.start()
            self.last_main_loop_monotonic = time.monotonic()
            main_loop_watchdog = self.start_main_loop_watchdog()
            serial_failed_since: float | None = None
            try:
                if self.control_enabled and self.startup_mode is not None:
                    startup_mode = self.startup_mode
                    self.startup_mode = None
                    self.apply_control_command(ser, startup_mode)
                    LOG.info("Gemt mode genanvendt efter opstart: %s", startup_mode)
                if self.control_enabled:
                    self.resume_fireplace(ser)
                while self.running:
                    self.last_main_loop_monotonic = time.monotonic()
                    # A dead regulator must not be masked by a working HTTP server.
                    health = self.controller.loop_health()
                    if self.controller.thread is not None and not health["thread_alive"]:
                        raise self.watchdog_exit("Controller thread stopped; restarting gateway")
                    age = health["last_success_age_seconds"]
                    started = self.controller.started_monotonic
                    if age is not None and age > CONTROLLER_STALL_SECONDS:
                        raise self.watchdog_exit("Controller has not completed a cycle for 120 s; restarting gateway")
                    if (age is None and started is not None
                            and time.monotonic() - started > CONTROLLER_FIRST_CYCLE_GRACE_SECONDS):
                        raise self.watchdog_exit(
                            "Controller has not completed its first cycle in 300 s; restarting gateway")
                    if self.controller_reload_requested:
                        self.controller_reload_requested = False
                        with self.controller.config.lock:
                            self.controller.config.load()
                        LOG.info("Controller configuration reloaded")
                    self.process_controller_hardware(ser)
                    if self.capture_toggle_requested:
                        self.capture_toggle_requested = False
                        if self.direction_capture.running:
                            self.direction_capture.stop()
                        else:
                            self.direction_capture.start()
                    while not self.filter_interval_queue.empty():
                        self.filter_interval_days = self.filter_interval_queue.get()
                        self.save_filter_state()
                        self.publish_filter_status()
                        LOG.info("Filterinterval sat til %s dage", self.filter_interval_days)
                    while not self.filter_reset_queue.empty():
                        self.filter_reset_queue.get()
                        self.filter_reset_epoch = time.time()
                        self.save_filter_state()
                        self.publish_filter_status()
                        LOG.info(
                            "Gateway-filtertimer synkroniseret til %s dage",
                            self.filter_interval_days,
                        )
                    while self.control_enabled and not self.fireplace_queue.empty():
                        requested = self.fireplace_queue.get()
                        if requested:
                            self.start_fireplace(ser)
                        elif self.fireplace_gateway_active:
                            self.stop_fireplace(ser)
                    while self.control_enabled and not self.control_queue.empty():
                        self.apply_control_command(ser, self.control_queue.get())
                    try:
                        data = self.serial_read(ser, 4096)
                        serial_failed_since = None
                        if data:
                            if tcp_mirror is not None:
                                tcp_mirror.broadcast(data)
                            for frame in sniffer.feed(data):
                                try:
                                    self.decode(frame)
                                except Exception as error:
                                    self.warn_main_loop(f"RS485-telegram kunne ikke afkodes: {error!r}")
                        if (
                            (self.master_mode or bool(self.cfg.get("controller")))
                            and time.monotonic() - self.last_master_poll >= 3.0
                            and self._active_read_allowed()
                        ):
                            self.poll_master_blocks(ser)
                        if (
                            self.override_mode is not None
                            and time.monotonic() - self.last_override_write >= self.hold_interval
                            and self.controller.hardware_writes_allowed()
                        ):
                            self.write_pair(ser, *CONTROL_STEPS[self.override_mode])
                            self.last_override_write = time.monotonic()
                        if (
                            self.override_mode is not None
                            and time.monotonic() - self.last_control_verify >= 5.0
                            and self.controller.hardware_writes_allowed()
                        ):
                            self.verify_control_pair(ser)
                            self.last_control_verify = time.monotonic()
                        if (
                            self.standby_gateway_active
                            and time.monotonic() - self.last_standby_write >= 1.0
                            and self.controller.hardware_writes_allowed()
                        ):
                            self.write_fireplace_pattern(ser, 0, 1, 0, 0)
                            self.last_standby_write = time.monotonic()
                        if self.fireplace_gateway_active and self.controller.hardware_writes_allowed():
                            if time.monotonic() >= self.fireplace_until_monotonic:
                                self.stop_fireplace(ser)
                            elif time.monotonic() - self.last_fireplace_write >= 1.0:
                                assert self.fireplace_restore is not None
                                supply = self.fireplace_supply()
                                self.write_fireplace_pattern(ser, 0, 1, 0, supply)
                                self.last_fireplace_write = time.monotonic()
                                self.publish_fireplace_timer()
                        self.refresh_afterheat_temperature_block_if_due(ser)
                        self.feed_unit_supply_temperature_if_due(ser)
                        if (
                            self.active_reads_enabled
                            and time.monotonic() - self.last_afterheat_poll >= 15.0
                        ):
                            self.poll_afterheat_setpoint(ser)
                            self.last_afterheat_poll = time.monotonic()
                        if (
                            self.active_reads_enabled
                            and time.monotonic() - self.last_hrc2_t5_poll >= 15.0
                        ):
                            self.poll_hrc2_t5(ser)
                            self.last_hrc2_t5_poll = time.monotonic()
                        if (
                            self.active_reads_enabled
                            and time.monotonic() - self.last_temperature_snapshot_poll >= 10.0
                        ):
                            self.poll_temperature_snapshot(ser)
                            self.last_temperature_snapshot_poll = time.monotonic()
                        if (
                            self.active_reads_enabled
                            and time.monotonic() - self.last_bypass_request_poll >= 10.0
                        ):
                            self.poll_bypass_request(ser)
                            self.last_bypass_request_poll = time.monotonic()
                    except RuntimeError as error:
                        self.warn_main_loop(f"Seriel hovedløkke-fejl (fortsætter): {error}")
                        time.sleep(0.2)
                    except (serial.SerialTimeoutException, serial.SerialException, OSError) as error:
                        self.warn_main_loop(f"Seriel hovedløkke-fejl (fortsætter): {error}")
                        now = time.monotonic()
                        serial_failed_since = now if serial_failed_since is None else serial_failed_since
                        if now - serial_failed_since >= SERIAL_LOST_SECONDS:
                            raise self.watchdog_exit(
                                f"RS485-porten er tabt ({error}); genstarter gateway"
                            ) from error
                        time.sleep(0.2)
                    if time.monotonic() - self.last_bus_health_publish >= 5.0:
                        now = time.monotonic()
                        age = round(now - self.last_bus_frame, 1) if self.last_bus_frame else 9999
                        self.publish("bus_last_frame_age", age)
                        self.publish("bus_traffic", age < 10)
                        self.last_bus_health_publish = now
                        if now - self.reader_started_at >= 60 and age >= 60:
                            raise self.watchdog_exit(
                                f"Ingen RS485-frames i {age:.1f} sekunder; genstarter gateway"
                            )
                    if time.monotonic() - self.last_filter_publish >= 60.0:
                        self.publish_filter_status()
            finally:
                main_loop_watchdog.set()
                self.controller.stop_event.set()
                drain_deadline = time.monotonic() + getattr(self.controller, "tick_seconds", 2.0) + 2.0
                while (
                    self.controller.thread is not None
                    and self.controller.thread.is_alive()
                    and time.monotonic() < drain_deadline
                ):
                    try:
                        self.process_controller_hardware(ser)
                    except Exception:
                        break
                    time.sleep(0.02)
                self.controller.stop()
                self.direction_capture.stop()
                self.restore_on_exit(ser)
                if tcp_mirror is not None:
                    tcp_mirror.stop()
                if dashboard is not None:
                    dashboard.stop()
                save_store = getattr(self.controller, "save_afterheat_store", None)
                if save_store is not None:
                    save_store()
        if self.mqtt_enabled:
            self.client.publish(f"{self.prefix}/availability", "offline", retain=True)
            self.client.loop_stop()
            self.client.disconnect()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-c", "--config", default="config.yaml")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    from journal_logging import configure_logging

    configure_logging(args.log_level)
    config = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    gateway = Gateway(config)
    signal.signal(signal.SIGTERM, lambda *_: setattr(gateway, "running", False))
    signal.signal(signal.SIGINT, lambda *_: setattr(gateway, "running", False))
    signal.signal(signal.SIGUSR1, lambda *_: gateway.request_capture_toggle())
    signal.signal(signal.SIGHUP, lambda *_: gateway.request_controller_reload())
    gateway.run()


if __name__ == "__main__":
    main()
