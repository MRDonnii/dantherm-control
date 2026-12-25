"""The unit's own exchanger frost protection, seen on the supply fan's speed.

When the exhaust air (T4) gets close to 0 °C the HCH5 MK1 holds its supply
fan back so the exchanger does not ice up. On this unit it does that on the
motor itself: register 67 keeps reading the percent the Pi wrote, only the
real supply speed (FC04 register 6) stays low. Seen live 2026-11-25,
2026-12-05 and 2026-12-10: T1 around 0 °C, T4 1.5-3 °C, the supply fan held
at ~885 rpm (about 14 %) whether the Pi asked for 17 % or 29 %, the extract
fan following its percent as usual, and it ends by itself as T4 rises.

The detector compares the supply speed with the speed the fans normally run
at that percent. Both fans of the HCH5 follow the same line (rpm = about
556 + 24 x percent), so the line is fitted through the extract fan's learned
speeds, which the frost protection never touches. The supply fan's own
learned speed for the percent is used instead when it agrees with that line.

Since 1.14.0-beta.24 the unit's own status word (FC04 register 8) is the first
sign: it reads 2 in normal running and 5 while the unit reduces the supply for
frost (live 2026-12-11: 5 all night during the reduction, back to 2 in the same
minute the supply speed came back, 2 in all warm Sep/Oct samples). It ends the
reduction at once, where the speed needs EXIT_SECONDS. The speed detector stays
as the reserve while the register is missing or shows a value not seen before,
and a supply fan far below even the held speed (MAX_DEFICIT) is a fault, never
frost reduction, whatever the register says.
"""
from __future__ import annotations

from advanced_control import DEFAULT_FAN_RPM_AT_0, DEFAULT_FAN_RPM_PER_PERCENT, fit_fan_curve

# A learned per-percent speed counts once it has this many samples (as diagnostics.RPM_REF_MIN).
REF_MIN_SAMPLES = 30
# The supply fan is held back when it runs this much below its normal speed ...
ENTER_DEFICIT = 0.06
ENTER_DEFICIT_RPM = 40.0
# A fan held back by the unit still turns around its frost floor (~700-900 rpm on HCH5, even when the Pi asks
# for a high boost percent like 54 %); far below idle it is stalled or broken and must keep alarming.
MAX_DEFICIT = 0.60
MIN_FROST_RPM_SHARE = 0.80   # share of rpm_at_0 below which a fan is stalled/faulty even during frost hold
MIN_FROST_RPM_FLOOR = 350.0  # absolute minimum rpm floor for unknown curves
# ... and runs free again when it is back within this.
EXIT_DEFICIT = 0.03
# The extract fan must follow its own line this well, or nothing is judged.
EXTRACT_TOLERANCE = 0.08
# Only when the exchanger can ice: T4 at or below this (T1 when there is no T4) ...
COLD_T4_C = 5.0
COLD_T1_C = 3.0
# ... and over this T4 it is over at once.
WARM_T4_C = 6.0
ENTER_SECONDS = 180.0
EXIT_SECONDS = 120.0
# FC04 register 8, the unit's status word (confirmed live 2026-12-11; docs/REGISTERS.md).
STATUS_NORMAL = 2
STATUS_FROST = 5


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def status_frost(code: object) -> bool | None:
    """Register 8 on the unit's frost reduction: True at STATUS_FROST, False at STATUS_NORMAL, None when it is
    missing or shows another value (not seen yet: the speed detector judges then)."""
    value = _num(code)
    if value is None or not value.is_integer():
        return None
    return True if int(value) == STATUS_FROST else False if int(value) == STATUS_NORMAL else None


def readback_frost(written: tuple[int, int] | None, actual: tuple[int, int] | None, state: dict[str, object]) -> bool:
    """True when registers 66/67 (``actual``) show the unit's own reduction rather than a lost write to 67."""
    if written is None or actual is None or actual[0] != written[0] or not 0 < actual[1] < written[1]:
        return False
    flag = status_frost(state.get("status_code"))
    if flag is True:
        return True
    t4, t1 = _num(state.get("exhaust_temp")), _num(state.get("outdoor_temp"))
    if flag is False:
        # During the status 5 -> 2 transition, register 67 may still be catching up: keep treating it
        # as frost only while unit_frost_protection was active and T4 is still cool or held is active.
        was_frost = state.get("unit_frost_protection") is True or state.get("unit_frost_readback") is True
        held = state.get("unit_frost_held") is True
        return was_frost and ((t4 is not None and t4 <= WARM_T4_C) or held)
    if t4 is not None:
        return t4 <= WARM_T4_C
    if t1 is not None:
        return t1 <= COLD_T1_C
    return state.get("unit_frost_held") is True or state.get("unit_frost_rpm") is True


def reference_line(rpm_ref: dict[str, dict[str, float]] | None) -> dict[str, float]:
    """rpm = rpm_at_0 + rpm_per_percent x percent, from the extract fan's learned speeds.

    Falls back to the HCH5 default line when too few percentages are learned.
    """
    points: dict[int, float] = {}
    for key, ref in (rpm_ref or {}).items():
        fan, _, pct = str(key).partition(":")
        if fan != "extract" or not isinstance(ref, dict):
            continue
        value, samples = _num(ref.get("v")), _num(ref.get("n"))
        try:
            percent = int(pct)
        except ValueError:
            continue
        if value and samples is not None and samples >= REF_MIN_SAMPLES and percent > 0:
            points[percent] = value
    fitted = fit_fan_curve(points)
    if fitted is not None:
        return {**fitted, "learned": True}
    return {"rpm_at_0": DEFAULT_FAN_RPM_AT_0, "rpm_per_percent": DEFAULT_FAN_RPM_PER_PERCENT, "learned": False}


def line_rpm(percent: float, line: dict[str, float]) -> float:
    return float(line["rpm_at_0"]) + float(line["rpm_per_percent"]) * percent


def expected_supply_rpm(percent: float, line: dict[str, float],
                        rpm_ref: dict[str, dict[str, float]] | None) -> float:
    """The supply fan's normal speed at ``percent``: its own learned speed when that agrees with the line."""
    on_line = line_rpm(percent, line)
    own = (rpm_ref or {}).get(f"supply:{int(percent)}")
    if isinstance(own, dict):
        value, samples = _num(own.get("v")), _num(own.get("n"))
        if (value and samples is not None and samples >= REF_MIN_SAMPLES
                and abs(value - on_line) / on_line <= EXTRACT_TOLERANCE):
            return value
    return on_line


def min_frost_rpm(line: dict[str, float]) -> float:
    """Minimum speed a healthy supply fan still holds under exchanger frost reduction."""
    return max(MIN_FROST_RPM_FLOOR, MIN_FROST_RPM_SHARE * float(line["rpm_at_0"]))


def supply_hold(supply_percent: object, supply_rpm: object,
                rpm_ref: dict[str, dict[str, float]] | None) -> dict[str, float] | None:
    """How far the supply fan runs below its normal speed now: the normal speed (rpm), the deficit (share of
    it) and the percent the real speed corresponds to (never above the percent written). None without data."""
    s_pct, s_rpm = _num(supply_percent), _num(supply_rpm)
    if s_pct is None or s_rpm is None or s_pct <= 0 or s_rpm < 0:
        return None
    line = reference_line(rpm_ref)
    expected = expected_supply_rpm(s_pct, line, rpm_ref)
    deficit = (expected - s_rpm) / expected if expected > 0 else 0.0
    per_percent = float(line["rpm_per_percent"])
    # Scaled to the supply fan's own normal speed at this percent.
    raw = s_pct - (expected - s_rpm) / per_percent if per_percent > 0 else s_pct
    return {
        "expected_rpm": expected,
        "deficit": deficit,
        "percent": 0 if s_rpm <= 0 else int(round(max(0.0, min(s_pct, raw)))),
        "rpm": s_rpm,
        "min_frost_rpm": min_frost_rpm(line),
    }


def effective_supply_percent(written: object, frost_active: object, held: object) -> float | None:
    """The supply fan's percent as the air sees it: the percent written, or while the unit's frost reduction
    holds the fan back the lower percent its real speed corresponds to (1.14.0-beta.24; shared with the
    replays in 1.14.0-beta.25). ``frost_active`` may be a bool or the history's 0/1."""
    value = _num(written)
    low = _num(held)
    active = frost_active is True or (not isinstance(frost_active, bool) and _num(frost_active) == 1)
    if value is not None and active and low is not None and 0 < low < value:
        return low
    return value


def combine(status_code: object, rpm_result: dict[str, object],
            hold: dict[str, float] | None) -> dict[str, object]:
    """The unit's frost reduction from both signs: register 8 first, the speed detector when it says nothing.

    ``active``: the unit holds the supply back; ``source``: "status" or "rpm" (None when not active);
    ``supply_percent``: the percent the real supply speed corresponds to; ``status`` / ``rpm``: what each
    sign says on its own; ``fan_fault``: register 8 says frost but the fan runs far below even that.
    """
    flag = status_frost(status_code)
    by_rpm = rpm_result.get("active") is True
    rpm = _num(hold.get("rpm")) if hold is not None else None
    rpm_floor = _num(hold.get("min_frost_rpm")) if hold is not None else None
    if hold is None:
        fault = False
    elif rpm is not None and rpm_floor is not None:
        fault = flag is True and (rpm <= 0 or (hold["deficit"] > MAX_DEFICIT and rpm < rpm_floor) or rpm < rpm_floor)
    else:
        fault = flag is True and hold["deficit"] > MAX_DEFICIT
    if flag is None:
        active, source = by_rpm, "rpm" if by_rpm else None
        percent = rpm_result.get("supply_percent") if by_rpm else None
    else:
        active = flag and not fault
        source = "status" if active else None
        percent = hold["percent"] if active and hold is not None else None
    return {"active": active, "source": source, "supply_percent": percent, "status": flag, "rpm": by_rpm,
            "fan_fault": fault}


def polluted_supply_refs(rpm_ref: dict[str, dict[str, float]] | None,
                         line_refs: dict[str, dict[str, float]] | None = None) -> list[str]:
    """Supply speeds learned while the frost protection held the fan back (too far below the line).

    The line comes from the extract speeds in ``line_refs`` (default ``rpm_ref``).
    """
    line = reference_line(rpm_ref if line_refs is None else line_refs)
    if not line.get("learned"):
        return []
    bad = []
    for key, ref in (rpm_ref or {}).items():
        fan, _, pct = str(key).partition(":")
        if fan != "supply" or not isinstance(ref, dict):
            continue
        try:
            percent = int(pct)
        except ValueError:
            continue
        value = _num(ref.get("v"))
        on_line = line_rpm(percent, line)
        if value is not None and percent > 0 and on_line > 0 and (on_line - value) / on_line > EXTRACT_TOLERANCE:
            bad.append(key)
    return bad


class SupplyFrostDetector:
    """Tells when the unit's frost protection holds the supply fan below the percent the Pi wrote."""

    def __init__(self) -> None:
        self.active = False
        self.enter_since: float | None = None
        self.exit_since: float | None = None
        self.result: dict[str, object] = {"active": False, "supply_percent": None,
                                          "expected_rpm": None, "deficit_percent": None}

    def reset(self) -> dict[str, object]:
        self.active = False
        self.enter_since = self.exit_since = None
        self.result = {"active": False, "supply_percent": None, "expected_rpm": None, "deficit_percent": None}
        return self.result

    def update(self, *, supply_percent: object, supply_rpm: object, extract_percent: object,
               extract_rpm: object, t1: object, t4: object, quiet: bool,
               rpm_ref: dict[str, dict[str, float]] | None, now: float) -> dict[str, object]:
        s_pct, s_rpm = _num(supply_percent), _num(supply_rpm)
        e_pct, e_rpm = _num(extract_percent), _num(extract_rpm)
        t1, t4 = _num(t1), _num(t4)
        if quiet or None in (s_pct, s_rpm, e_pct, e_rpm) or s_pct <= 0 or e_pct <= 0 or s_rpm <= 0 or e_rpm <= 0:
            # Fireplace, standby, bypass moving or no fan data: nothing to judge.
            return self.reset()
        if t4 is not None and t4 >= WARM_T4_C:
            return self.reset()
        cold = t4 <= COLD_T4_C if t4 is not None else (t1 is not None and t1 <= COLD_T1_C)
        line = reference_line(rpm_ref)
        extract_line = line_rpm(e_pct, line)
        extract_follows = extract_line > 0 and abs(e_rpm - extract_line) / extract_line <= EXTRACT_TOLERANCE
        expected = expected_supply_rpm(s_pct, line, rpm_ref)
        deficit = (expected - s_rpm) / expected if expected > 0 else 0.0
        rpm_floor = min_frost_rpm(line)
        too_low = s_rpm < rpm_floor or (deficit > MAX_DEFICIT and s_rpm < rpm_floor)
        held_back = ENTER_DEFICIT <= deficit and not too_low and expected - s_rpm >= ENTER_DEFICIT_RPM
        if not self.active:
            if cold and held_back and extract_follows:
                self.enter_since = now if self.enter_since is None else self.enter_since
                if now - self.enter_since >= ENTER_SECONDS:
                    self.active, self.exit_since = True, None
            else:
                self.enter_since = None
        else:
            # A fan the Pi turns down below the held speed is no longer held back by the unit.
            if deficit < EXIT_DEFICIT or too_low or not cold:
                self.exit_since = now if self.exit_since is None else self.exit_since
                if now - self.exit_since >= EXIT_SECONDS:
                    self.active, self.enter_since, self.exit_since = False, None, None
            else:
                self.exit_since = None
        estimated = None
        if self.active:
            hold = supply_hold(s_pct, s_rpm, rpm_ref)
            estimated = None if hold is None else hold["percent"]
        self.result = {
            "active": self.active,
            "supply_percent": estimated,
            "expected_rpm": round(expected),
            "deficit_percent": round(deficit * 100.0, 1),
        }
        return self.result
