#!/usr/bin/env python3
"""The own extract duct sensor (1-Wire role "extract_duct", 1.14.0-beta.31).

A DS18B20 in the extract duct just before the unit measures the air the unit
takes in, without the error of the unit's own T3 (which reads too low). While
it is healthy it stands in for the corrected T3 in the duct loss (rooms minus
the air reaching the unit) and in the extract-side recovery. Its value is the
raw driver reading: no correction is ever added to a 1-Wire sensor.

It also learns what the T3 correction (duct_t3_offset_k) should be: the
median of "duct sensor minus raw T3", sampled once a minute while the unit
runs calmly (no bypass, standby, frost, fireplace or fan change, both readings
steady). The result is only offered (duct_t3_offset_suggested_k); the user
decides whether to use it. Nothing here changes a setting.
"""
from __future__ import annotations

import json
import logging
import os
import statistics
import tempfile
from collections import deque
from pathlib import Path

LOG = logging.getLogger("passivelink-extract-duct")

ROLE = "extract_duct"
STALE_S = 60.0            # a reading older than this is not used
RANGE_C = (0.0, 45.0)     # extract air outside this is a faulty sensor
DISAGREE_K = 5.0          # this far from the raw T3: the sensor is not where it should be

STABLE_S = 900.0          # the same fan pair, no bypass/frost/standby this long before samples count
STEADY_WINDOW_S = 600.0   # over this window ...
STEADY_K = 0.4            # ... neither reading may move more than this
SAMPLE_EVERY_S = 60.0
SAMPLES_MAX = 720         # 12 hours of calm running
SAMPLES_MIN = 120         # 2 hours before a suggestion is offered
OFFSET_RANGE_K = (-3.0, 3.0)  # the range duct_t3_offset_k accepts
SAVE_EVERY_S = 900.0


def sensor_status(value: float | None, age: float | None, t3_raw: float | None = None) -> str:
    """ok, none (no sensor/no reading), stale, range or disagree."""
    if value is None or age is None:
        return "none"
    if age > STALE_S:
        return "stale"
    if not RANGE_C[0] <= value <= RANGE_C[1]:
        return "range"
    if t3_raw is not None and abs(value - t3_raw) > DISAGREE_K:
        return "disagree"
    return "ok"


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


class T3OffsetLearner:
    """Learns duct sensor − raw T3 during calm running; only a suggestion."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else None
        self.samples: list[float] = []
        self.state = "no_sensor"
        self._signature: tuple | None = None
        self._stable_since: float | None = None
        self._recent: deque[tuple[float, float, float]] = deque()
        self._sampled_at = 0.0
        self._saved_at = 0.0
        self._dirty = False
        self._load()

    def _load(self) -> None:
        if not self.path:
            return
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as error:
            LOG.warning("T3 learning file unreadable, starting over: %s", error)
            return
        samples = saved.get("samples") if isinstance(saved, dict) else None
        if isinstance(samples, list):
            self.samples = [float(v) for v in samples if _number(v) is not None][-SAMPLES_MAX:]

    def save(self, now: float | None = None, *, force: bool = False) -> None:
        if not self.path or not (self._dirty or force):
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".t3-learning-", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"samples": self.samples}, handle)
            os.replace(tmp, self.path)
            self._dirty = False
            if now is not None:
                self._saved_at = now
        except OSError as error:
            LOG.warning("Unable to save the T3 learning: %s", error)

    def reset(self) -> None:
        self.samples = []
        self._dirty = True

    def _blocked(self, duct, t3_raw, *, bypass, standby, frost, fireplace) -> str | None:
        if duct is None:
            return "no_sensor"
        if t3_raw is None:
            return "no_t3"
        if standby:
            return "standby"
        if bypass:
            return "bypass"
        if frost:
            return "frost"
        if fireplace:
            return "fireplace"
        return None

    def observe(self, now: float, *, duct: float | None, t3_raw: float | None, bypass: bool = False,
                standby: bool = False, frost: bool = False, fireplace: bool = False,
                fans: tuple | None = None) -> str:
        """Feed one look at the unit; returns the learning state.

        ``duct`` must be a healthy reading (see sensor_status) and ``t3_raw``
        the unit's T3 without the user's correction.
        """
        blocked = self._blocked(duct, t3_raw, bypass=bypass, standby=standby, frost=frost, fireplace=fireplace)
        if blocked:
            self._stable_since = None
            self._signature = None
            self._recent.clear()
            self.state = blocked
            return self._finish(now)
        if fans != self._signature or self._stable_since is None:
            # A fan change moves both readings differently (different time constants): wait again.
            if self._signature is not None and fans != self._signature:
                self.state = "fan_change"
            else:
                self.state = "settling"
            self._signature = fans
            self._stable_since = now
            self._recent.clear()
        self._recent.append((now, float(duct), float(t3_raw)))
        while self._recent and now - self._recent[0][0] > STEADY_WINDOW_S:
            self._recent.popleft()
        if now - self._stable_since < STABLE_S:
            if self.state not in ("fan_change", "settling"):
                self.state = "settling"
            return self._finish(now)
        ducts = [d for _, d, _ in self._recent]
        t3s = [t for _, _, t in self._recent]
        if max(ducts) - min(ducts) > STEADY_K or max(t3s) - min(t3s) > STEADY_K:
            self.state = "unsteady"
            return self._finish(now)
        if now - self._sampled_at >= SAMPLE_EVERY_S:
            self._sampled_at = now
            self.samples = (self.samples + [round(float(duct) - float(t3_raw), 2)])[-SAMPLES_MAX:]
            self._dirty = True
        self.state = "ready" if self.suggestion() is not None else "learning"
        return self._finish(now)

    def _finish(self, now: float) -> str:
        if self._dirty and now - self._saved_at >= SAVE_EVERY_S:
            self.save(now)
        return self.state

    def suggestion(self) -> float | None:
        """Median of duct − raw T3 once there are enough calm samples, within the setting's range."""
        if len(self.samples) < SAMPLES_MIN:
            return None
        value = round(statistics.median(self.samples), 2)
        if not OFFSET_RANGE_K[0] <= value <= OFFSET_RANGE_K[1]:
            return None
        return value + 0.0  # no "-0.0"

    def status(self) -> dict[str, object]:
        return {
            "duct_t3_offset_suggested_k": self.suggestion(),
            "duct_t3_offset_samples": len(self.samples),
            "duct_t3_offset_samples_needed": SAMPLES_MIN,
            "duct_t3_offset_learning": self.state,
        }


__all__ = ["ROLE", "STALE_S", "T3OffsetLearner", "sensor_status"]
