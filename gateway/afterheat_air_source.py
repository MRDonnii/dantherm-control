#!/usr/bin/env python3
"""Which measurement of the air after the afterheat coil the Pi steers by (1.14.0-beta.13).

HAC1's own after-coil sensor (T2AH) is noisy: short dips and spikes of up to
2 K in single samples (live 2026-12-10: 11 single-sample outliers over 0.5 K
in 6 h). A DS18B20 on the Pi's 1-Wire bus, 20-30 cm after the coil, had none.
With ``afterheat_air_source`` = "onewire" the Shelly valve law and the Pi
afterheat control steer by that sensor (role "after_coil"); HAC1's T2AH stays
as the cross-check and is used automatically whenever the own sensor is
missing, old, out of range or disagrees with T2AH for a while.

Safety is never left to one sensor: the 29/30 °C air ceiling of the valve law
looks at the warmer of the two fresh readings and the valve's frost checks on
the air at the colder one (see ``AirChoice.high`` / ``AirChoice.low``).
Nothing here reads hardware; the caller passes the values in.
"""
from __future__ import annotations

from dataclasses import dataclass

AIR_SOURCES = ("hac1", "onewire")
AIR_SOURCE_DEFAULT = "hac1"
AIR_SOURCE_LABELS = {"hac1": "HAC1", "onewire": "Egen føler (1-wire)"}

ONEWIRE_STALE_S = 60.0       # an own reading older than this: back to T2AH
BRIDGE_AGE_S = 25.0          # older than this (the control calls the air stale at 30 s): T2AH for this look only
AIR_RANGE_C = (-20.0, 60.0)  # outside: a faulty reading
DISAGREE_K = 3.0             # the two readings this far apart ...
DISAGREE_S = 120.0           # ... for this long: back to T2AH
RETURN_S = 300.0             # healthy this long after a fall back: back to the own sensor
# 1.14.0-beta.25: right after a start the own sensor has not been read yet. That is no fall back (which waits
# RETURN_S before trusting it again): live 2026-12-11 06:15 every restart steered 5 min by T2AH, ~1.2 K under
# the own sensor, and the coil model took the two steps for its own error. For this long after the first look
# a missing reading only uses T2AH for that look.
STARTUP_GRACE_S = 120.0

# Suggesting a sensor for the after-coil role (never assigned without the owner).
SUGGEST_TRACK_K = 1.5        # within this of T2AH
SUGGEST_MIN_LIFT_K = 1.0     # the coil must lift the air at least this much to tell before from after
SUGGEST_LIFT_SHARE = 0.5     # and the candidate must sit at least this share of the lift above the before sensor


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number == number and abs(number) != float("inf") else None


def _fresh(value: object, age: object, limit: float) -> float | None:
    number, seconds = _num(value), _num(age)
    if number is None or seconds is None or seconds > limit or seconds < -5.0:
        return None
    return number


def danish(value: float) -> str:
    return f"{value:.1f}".replace(".", ",")


@dataclass(frozen=True)
class AirChoice:
    """The air the control uses this look, and both readings for the safety limits."""
    setting: str
    active: str                 # "hac1" or "onewire"
    value: float | None         # the chosen reading (None: none fresh)
    age: float | None           # its age in seconds
    reason: str | None          # plain Danish, None when all is as chosen
    high: float | None          # the warmer of the fresh readings (the air ceiling)
    low: float | None           # the colder of the fresh readings (frost checks on the air)
    onewire: float | None       # the own sensor's reading (any age within ONEWIRE_STALE_S)
    onewire_age: float | None


class AirSourceSelector:
    """Picks HAC1's T2AH or the own 1-Wire after-coil sensor, with fall back and return.

    Times are the caller's clock (monotonic in the runtime). ``hac1_limit``: the
    age above which T2AH is not fresh (the control's own STALE_S).
    """

    def __init__(self) -> None:
        self.fallen_back = False
        self.disagree_since: float | None = None
        self.healthy_since: float | None = None
        self.fallback_reason: str | None = None
        self.fallbacks = 0
        self.first_look: float | None = None
        self.seen_own = False  # a fresh own reading has been seen since the start

    def reset(self) -> None:
        self.fallen_back = False
        self.disagree_since = self.healthy_since = None
        self.fallback_reason = None

    def _problem(self, now: float, own: float | None, has_reading: bool, hac1: float | None) -> str | None:
        """Why the own sensor cannot be used now (None: it can)."""
        if own is None and not has_reading:
            self.disagree_since = None
            return "Egen føler efter fladen svarer ikke"
        if own is None:
            self.disagree_since = None
            return "Egen føler efter fladen har ikke målt i over et minut"
        if not AIR_RANGE_C[0] <= own <= AIR_RANGE_C[1]:
            self.disagree_since = None
            return f"Egen føler efter fladen viser {danish(own)} °C, det kan ikke passe"
        if hac1 is not None and abs(own - hac1) > DISAGREE_K:
            if self.disagree_since is None:
                self.disagree_since = now
            if now - self.disagree_since >= DISAGREE_S:
                return (f"Egen føler ({danish(own)} °C) og HAC1 ({danish(hac1)} °C) er mere end "
                        f"{DISAGREE_K:g} grader fra hinanden")
            return None
        self.disagree_since = None
        return None

    def select(self, now: float, setting: object, onewire: object, onewire_age: object,
               hac1: object, hac1_age: object, hac1_limit: float = 30.0) -> AirChoice:
        setting = setting if setting in AIR_SOURCES else AIR_SOURCE_DEFAULT
        raw_own, own_age = _num(onewire), _num(onewire_age)
        own = _fresh(raw_own, own_age, ONEWIRE_STALE_S)
        own_in_range = own if own is not None and AIR_RANGE_C[0] <= own <= AIR_RANGE_C[1] else None
        t2ah = _fresh(hac1, hac1_age, hac1_limit)
        t2ah_age = _num(hac1_age) if t2ah is not None else None
        # For the safety limits both fresh readings count, whichever steers (a cold or warm
        # own reading never hides what HAC1 sees, and the other way round).
        # Without a fresh own reading both stay None: the control uses its own air exactly as before
        # (the gateway's spike-filtered T2AH must not change the valve's checks on the raw T2AH).
        own_safe = own_in_range if own_age is not None and own_age <= BRIDGE_AGE_S else None
        safety = [value for value in (t2ah, own_safe) if value is not None] if own_safe is not None else []
        high = max(safety) if safety else None
        low = min(safety) if safety else None
        hac1_choice = dict(setting=setting, active="hac1", value=_num(hac1), age=_num(hac1_age), high=high, low=low,
                           onewire=own, onewire_age=own_age if own is not None else None)
        if self.first_look is None:
            self.first_look = now
        if own is not None:
            self.seen_own = True
        if setting != "onewire":
            self.reset()
            return AirChoice(reason=None, **hac1_choice)
        problem = self._problem(now, own, raw_own is not None and own_age is not None, t2ah)
        if problem is not None and own is None and not self.seen_own and now - self.first_look < STARTUP_GRACE_S:
            return AirChoice(reason="Egen føler er ikke læst endnu efter start: HAC1's føler bruges et øjeblik",
                             **hac1_choice)
        if problem is not None:
            if not self.fallen_back:
                self.fallbacks += 1
            self.fallen_back, self.healthy_since, self.fallback_reason = True, None, problem
            return AirChoice(reason=f"{problem}: HAC1's føler bruges", **hac1_choice)
        if self.fallen_back:
            if self.healthy_since is None:
                self.healthy_since = now
            if now - self.healthy_since < RETURN_S:
                left = max(1, int(round((RETURN_S - (now - self.healthy_since)) / 60.0)))
                return AirChoice(reason=(f"{self.fallback_reason}. Egen føler er i orden igen: "
                                         f"bruges om ca. {left} min"), **hac1_choice)
            self.fallen_back, self.healthy_since, self.fallback_reason = False, None, None
        if own_age is not None and own_age > BRIDGE_AGE_S and t2ah is not None:
            # A late 1-Wire round (the bus is shared): T2AH for this look, the own sensor at the next.
            return AirChoice(reason="Egen føler er lidt forsinket: HAC1's føler bruges et øjeblik", **hac1_choice)
        return AirChoice(setting=setting, active="onewire", value=own, age=own_age, reason=None, high=high, low=low,
                         onewire=own, onewire_age=own_age)


def suggest_after_coil(sensors: list[dict], before: object, t2ah: object) -> str | None:
    """The id of a 1-Wire sensor that looks like it sits after the coil, or None.

    Only sensors without a role (no saved choice, not the water pair) are looked at.
    It must read within SUGGEST_TRACK_K of T2AH and, when the before-coil sensor is
    known, sit clearly above it while the coil lifts the air (otherwise before and
    after cannot be told apart). The closest to T2AH wins. Never assigned here.
    """
    hac1, below = _num(t2ah), _num(before)
    if hac1 is None:
        return None
    if below is not None:
        lift = hac1 - below
        if lift < SUGGEST_MIN_LIFT_K:
            return None
        minimum = below + max(0.5, SUGGEST_LIFT_SHARE * lift)
    else:
        minimum = None
    best: tuple[float, str] | None = None
    for sensor in sensors or []:
        if not isinstance(sensor, dict) or sensor.get("role") not in (None, "none"):
            continue
        value = _num(sensor.get("temperature"))
        if value is None or abs(value - hac1) > SUGGEST_TRACK_K or (minimum is not None and value < minimum):
            continue
        candidate = (abs(value - hac1), str(sensor.get("id")))
        if best is None or candidate < best:
            best = candidate
    return best[1] if best else None


__all__ = ["AIR_SOURCES", "AIR_SOURCE_DEFAULT", "AIR_SOURCE_LABELS", "AirChoice", "AirSourceSelector",
           "suggest_after_coil"]
