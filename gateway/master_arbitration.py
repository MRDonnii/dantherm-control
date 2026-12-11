#!/usr/bin/env python3
"""Fail-safe RS485 master arbitration between HCP4 and Raspberry Pi.

Raspberry Pi is the automatic controller whenever the bus is healthy and HCP4
is not active. Foreign read requests and FC06/FC16 writes identify HCP4 bus
activity. HCP4 is released only after a quiet timeout while the bus remains
healthy. There is intentionally no user-facing controller disable.
"""
from __future__ import annotations

import functools
import logging
import threading
import time
from collections import deque

LOG = logging.getLogger("passivelink-master")
KNOWN_SLAVES = {1, 0x40}
WRITE_FUNCTIONS = {6, 16}
# Fan setpoints on slave 1 written by HCP4/HRC2 (docs/REGISTERS.md).
FAN_EXTRACT_REGISTER = 66
FAN_SUPPLY_REGISTER = 67
# Two writes closer than this belong to one change (the HCP 4 writes 67, then 66).
HCP4_FAN_PAIR_SETTLE_S = 2.0


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def valid_crc(frame: bytes) -> bool:
    return len(frame) >= 4 and crc16(frame[:-2]) == int.from_bytes(frame[-2:], "little")


def write_signature(frame: bytes):
    if len(frame) < 8 or frame[0] not in KNOWN_SLAVES or not valid_crc(frame):
        return None
    fn = frame[1]
    if fn == 6 and len(frame) == 8:
        return (6, frame[0], int.from_bytes(frame[2:4], "big"), int.from_bytes(frame[4:6], "big"))
    # An 8-byte FC16 frame is the slave's acknowledgement, never a write: a
    # late HAC1 ack of our own block was counted as a foreign write and made
    # the Pi hand the bus to HCP4 (2026-09-27, ~10 times a day).
    if fn == 16 and len(frame) > 8:
        return (16, frame[0], int.from_bytes(frame[2:4], "big"), int.from_bytes(frame[4:6], "big"))
    return None


def read_request_signature(frame: bytes):
    if len(frame) != 8 or frame[0] not in KNOWN_SLAVES or not valid_crc(frame):
        return None
    fn = frame[1]
    if fn not in (3, 4):
        return None
    start = int.from_bytes(frame[2:4], "big")
    count = int.from_bytes(frame[4:6], "big")
    if not 1 <= count <= 125:
        return None
    return (fn, frame[0], start, count)


class RtuFrameStream:
    """Small RTU stream parser used only for master detection."""

    def __init__(self):
        self.buffer = bytearray()

    @staticmethod
    def _candidates(buffer: bytearray) -> list[int]:
        if len(buffer) < 5:
            return []
        fn = buffer[1]
        lengths: list[int] = []
        if fn in (3, 4):
            byte_count = buffer[2]
            if 0 < byte_count <= 250 and byte_count % 2 == 0:
                lengths.append(5 + byte_count)
            lengths.append(8)
        elif fn == 6:
            lengths.append(8)
        elif fn == 16:
            if len(buffer) >= 7:
                count = int.from_bytes(buffer[4:6], "big")
                byte_count = buffer[6]
                if byte_count == count * 2 and 0 < byte_count <= 246:
                    lengths.append(9 + byte_count)
            lengths.append(8)
        return lengths

    def feed(self, data: bytes) -> list[bytes]:
        if data:
            self.buffer.extend(data)
        frames: list[bytes] = []
        while len(self.buffer) >= 5:
            if self.buffer[0] not in KNOWN_SLAVES:
                del self.buffer[0]
                continue
            candidates = self._candidates(self.buffer)
            if not candidates:
                del self.buffer[0]
                continue
            matched = None
            need_more = False
            for length in candidates:
                if len(self.buffer) < length:
                    need_more = True
                    continue
                candidate = bytes(self.buffer[:length])
                if valid_crc(candidate):
                    matched = candidate
                    break
            if matched is not None:
                frames.append(matched)
                del self.buffer[:len(matched)]
                continue
            if need_more:
                break
            del self.buffer[0]
        if len(self.buffer) > 2048:
            del self.buffer[:-32]
        return frames


def _locked(method):
    """Serialise access to the arbitration deques.

    The serial thread (observe_frame/note_own_frame), the controller thread
    (evaluate) and HTTP threads (snapshot) all touch the same deques.  Every
    call is microseconds of work, so one re-entrant lock is enough.
    """

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


class MasterArbitrator:
    UNKNOWN = "unknown"
    HCP4 = "hcp4"
    PI = "pi"

    def __init__(self, *, detection_window: float = 2.0,
                 detection_min_foreign_writes: int = 2,
                 release_timeout: float = 10.0,
                 startup_observation: float = 10.0,
                 own_echo_ttl: float = 0.20,
                 foreign_echo_dedupe: float = 0.12):
        self._lock = threading.RLock()
        self.detection_window = max(0.5, float(detection_window))
        self.detection_min_foreign_writes = max(1, int(detection_min_foreign_writes))
        self.release_timeout = max(3.0, float(release_timeout))
        self.startup_observation = max(3.0, float(startup_observation))
        # An RTU echo for the verified writes arrives in a few tens of
        # milliseconds.  Keeping this window transaction-local is critical:
        # a later identical HCP4 write must not be mistaken for our echo.
        self.own_echo_ttl = min(0.25, max(0.05, float(own_echo_ttl)))
        self.foreign_echo_dedupe = max(0.02, float(foreign_echo_dedupe))
        self.started_monotonic = time.monotonic()
        self.master = self.UNKNOWN
        self.master_since_monotonic = self.started_monotonic
        self.master_since_epoch = time.time()
        self.reason = "startup_observation"
        self.last_bus_frame: float | None = None
        self.last_foreign_write: float | None = None
        self.last_foreign_read: float | None = None
        self.last_foreign_activity: float | None = None
        self.foreign_events: deque[tuple[float, tuple]] = deque()
        self.foreign_read_events: deque[tuple[float, tuple]] = deque()
        self.pending_own: deque[tuple[float, tuple]] = deque()
        self.own_write_count = 0
        self.own_read_count = 0
        self.own_echo_count = 0
        self.foreign_write_count = 0
        self.foreign_read_count = 0
        self._last_foreign_signature: tuple | None = None
        self._last_foreign_signature_at = 0.0
        # Newest fan setpoint the HCP 4 / HRC 2 wrote: register -> (value, monotonic time).
        # The commissioning guide fetches step 3 from here (fan_commissioning.capture).
        self.hcp4_fan_values: dict[int, tuple[int, float]] = {}
        # The (supply, extract) pair and since when it has been unchanged. The HCP 4 ramps softly
        # (steps of 10 gear about every 30 s), so the guide only takes a pair that has settled.
        self.hcp4_fan_pair: tuple[int, int] | None = None
        self.hcp4_fan_pair_since: float | None = None
        self.hcp4_fan_pair_previous: tuple[int, int] | None = None

    @_locked
    def configure(self, cfg: dict | None) -> None:
        cfg = cfg or {}
        for attr, key, minimum in (
            ("detection_window", "detection_window_seconds", 0.5),
            ("release_timeout", "release_timeout_seconds", 3.0),
            ("startup_observation", "startup_observation_seconds", 3.0),
        ):
            if key in cfg:
                setattr(self, attr, max(minimum, float(cfg[key])))
        if "own_echo_ttl_seconds" in cfg:
            self.own_echo_ttl = min(
                0.25, max(0.05, float(cfg["own_echo_ttl_seconds"]))
            )
        if "detection_min_foreign_writes" in cfg:
            self.detection_min_foreign_writes = max(1, int(cfg["detection_min_foreign_writes"]))

    def _transition(self, master: str, reason: str, now: float) -> bool:
        if master == self.master:
            self.reason = reason
            return False
        old = self.master
        self.master = master
        self.master_since_monotonic = now
        self.master_since_epoch = time.time()
        self.reason = reason
        LOG.warning("MASTER %s -> %s reason=%s", old.upper(), master.upper(), reason)
        return True

    @_locked
    def note_own_frame(self, frame: bytes, now: float | None = None) -> None:
        write = write_signature(frame)
        read = read_request_signature(frame)
        signature = write or read
        if signature is None:
            return
        now = time.monotonic() if now is None else float(now)
        self.pending_own.append((now + self.own_echo_ttl, signature))
        if write is not None:
            self.own_write_count += 1
        else:
            self.own_read_count += 1
        self._purge(now)

    def _purge(self, now: float) -> None:
        while self.pending_own and self.pending_own[0][0] < now:
            self.pending_own.popleft()
        while self.foreign_events and now - self.foreign_events[0][0] > 60.0:
            self.foreign_events.popleft()
        while self.foreign_read_events and now - self.foreign_read_events[0][0] > 60.0:
            self.foreign_read_events.popleft()

    def _consume_own(self, signature: tuple, now: float) -> bool:
        self._purge(now)
        for index, (expires, candidate) in enumerate(self.pending_own):
            if expires >= now and candidate == signature:
                del self.pending_own[index]
                self.own_echo_count += 1
                return True
        return False

    @_locked
    def observe_frame(self, frame: bytes, now: float | None = None) -> str:
        now = time.monotonic() if now is None else float(now)
        if not valid_crc(frame):
            return "invalid"
        self.last_bus_frame = now
        write = write_signature(frame)
        read = read_request_signature(frame)
        signature = write or read
        if signature is None:
            return "read_or_response"
        if self._consume_own(signature, now):
            return "own"
        if read is not None:
            self.last_foreign_read = now
            self.last_foreign_activity = now
            self.foreign_read_count += 1
            self.foreign_read_events.append((now, read))
            if self.master != self.HCP4:
                self._transition(self.HCP4, "foreign_read_request", now)
            return "foreign_read"
        self._note_fan_write(frame, write, now)
        if signature == self._last_foreign_signature and now - self._last_foreign_signature_at <= self.foreign_echo_dedupe:
            self.last_foreign_write = now
            self.last_foreign_activity = now
            return "foreign_echo"
        self._last_foreign_signature = signature
        self._last_foreign_signature_at = now
        self.last_foreign_write = now
        self.last_foreign_activity = now
        self.foreign_write_count += 1
        self.foreign_events.append((now, signature))
        self._purge(now)
        if self.master == self.PI:
            self._transition(self.HCP4, "foreign_write_while_pi_master", now)
        else:
            recent = [event for event in self.foreign_events if now - event[0] <= self.detection_window]
            if len(recent) >= self.detection_min_foreign_writes:
                self._transition(self.HCP4, "foreign_write_activity", now)
        return "foreign"

    def _note_fan_write(self, frame: bytes, write: tuple, now: float) -> None:
        """Keep a foreign write to the fan setpoints (slave 1, registers 66/67)."""
        fn, slave, start, value = write
        if slave != 1:
            return
        if fn == 6:
            values = {start: value}
        else:
            count = value
            data = frame[7:-2]
            if len(data) < 2 * count:
                return
            values = {start + i: int.from_bytes(data[2 * i:2 * i + 2], "big") for i in range(count)}
        for register in (FAN_EXTRACT_REGISTER, FAN_SUPPLY_REGISTER):
            if register in values:
                self.hcp4_fan_values[register] = (int(values[register]), now)
        supply = self.hcp4_fan_values.get(FAN_SUPPLY_REGISTER)
        extract = self.hcp4_fan_values.get(FAN_EXTRACT_REGISTER)
        if supply is None or extract is None:
            return
        pair = (supply[0], extract[0])
        if pair != self.hcp4_fan_pair:
            # Supply and extract come as two writes a few ms apart: the half-changed pair in
            # between is not kept as the "previous" pair.
            if self.hcp4_fan_pair is not None and now - float(self.hcp4_fan_pair_since or now) >= HCP4_FAN_PAIR_SETTLE_S:
                self.hcp4_fan_pair_previous = self.hcp4_fan_pair
            self.hcp4_fan_pair = pair
            self.hcp4_fan_pair_since = now

    @_locked
    def hcp4_fan_writes(self, now: float | None = None) -> dict[str, object]:
        """Newest supply/extract gear the HCP 4 wrote and their age in seconds (None when never seen)."""
        now = time.monotonic() if now is None else float(now)
        result: dict[str, object] = {}
        for side, register in (("supply", FAN_SUPPLY_REGISTER), ("extract", FAN_EXTRACT_REGISTER)):
            seen = self.hcp4_fan_values.get(register)
            result[side] = seen[0] if seen else None
            result[f"{side}_age"] = round(max(0.0, now - seen[1]), 1) if seen else None
        since = self.hcp4_fan_pair_since
        result["stable_seconds"] = round(max(0.0, now - since), 1) if since is not None else None
        previous = self.hcp4_fan_pair_previous
        result["previous"] = {"supply": previous[0], "extract": previous[1]} if previous else None
        return result

    @_locked
    def evaluate(self, *, bus_healthy: bool, now: float | None = None) -> bool:
        """Choose the only safe active master."""
        now = time.monotonic() if now is None else float(now)
        self._purge(now)
        if not bus_healthy:
            return self._transition(self.UNKNOWN, "bus_unhealthy", now)
        foreign_age = (
            None if self.last_foreign_activity is None
            else now - self.last_foreign_activity
        )
        if foreign_age is not None and foreign_age <= self.release_timeout:
            if self.master == self.HCP4:
                self.reason = "hcp4_recent_bus_activity"
            return False
        if now - self.started_monotonic < self.startup_observation:
            return self._transition(self.UNKNOWN, "startup_observation", now)
        if self.master == self.HCP4:
            return self._transition(self.PI, "hcp4_quiet_timeout_bus_healthy", now)
        if self.master == self.UNKNOWN:
            return self._transition(self.PI, "no_foreign_writes_bus_healthy", now)
        self.reason = "pi_master_bus_healthy"
        return False

    def writes_allowed(self) -> bool:
        return self.master == self.PI

    @_locked
    def bus_age(self, now: float | None = None):
        now = time.monotonic() if now is None else float(now)
        return None if self.last_bus_frame is None else max(0.0, now - self.last_bus_frame)

    @_locked
    def snapshot(self, now: float | None = None) -> dict[str, object]:
        now = time.monotonic() if now is None else float(now)
        self._purge(now)
        age = None if self.last_foreign_write is None else max(0.0, now - self.last_foreign_write)
        read_age = None if self.last_foreign_read is None else max(0.0, now - self.last_foreign_read)
        activity_age = (
            None if self.last_foreign_activity is None
            else max(0.0, now - self.last_foreign_activity)
        )
        foreign_10 = sum(1 for when, _ in self.foreign_events if now - when <= 10.0)
        foreign_60 = sum(1 for when, _ in self.foreign_events if now - when <= 60.0)
        foreign_reads_10 = sum(
            1 for when, _ in self.foreign_read_events if now - when <= 10.0
        )
        foreign_reads_60 = sum(
            1 for when, _ in self.foreign_read_events if now - when <= 60.0
        )
        return {
            "active_master": self.master,
            "hcp4_detected": self.master == self.HCP4,
            "hcp4_active": self.master == self.HCP4,
            "hcp4_last_foreign_write_age": round(age, 2) if age is not None else None,
            "hcp4_last_foreign_read_age": round(read_age, 2) if read_age is not None else None,
            "hcp4_last_bus_activity_age": round(activity_age, 2) if activity_age is not None else None,
            "hcp4_foreign_writes_10s": foreign_10,
            "hcp4_foreign_writes_60s": foreign_60,
            "hcp4_foreign_reads_10s": foreign_reads_10,
            "hcp4_foreign_reads_60s": foreign_reads_60,
            "hcp4_detection_reason": self.reason,
            "hcp4_release_timeout_seconds": self.release_timeout,
            "hcp4_detection_window_seconds": self.detection_window,
            "hcp4_detection_min_foreign_writes": self.detection_min_foreign_writes,
            "own_write_count": self.own_write_count,
            "own_read_count": self.own_read_count,
            "own_echo_count": self.own_echo_count,
            "foreign_write_count": self.foreign_write_count,
            "foreign_read_count": self.foreign_read_count,
            "master_since_epoch": self.master_since_epoch,
            "master_age_seconds": round(max(0.0, now - self.master_since_monotonic), 1),
            "master_bus_frame_age": round(self.bus_age(now), 2) if self.bus_age(now) is not None else None,
        }
