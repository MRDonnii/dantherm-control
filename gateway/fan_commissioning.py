"""The fans' commissioning ("indregulering") when the HCP 4 panel is removed.

The installer sets step 3 on the HCP 4 with two 16-position rotary switches on
its rear, one per fan: left = extract ("Exhaust / Udblæsning"), right = supply,
printed 46, 49 .. 91. Measured on one HCP 4 the panel writes the printed value
+ 1 to the unit (knob 73 -> gear 74 in register 67). Steps 2 and 1 lie one and
two offsets below (25 from the factory, 10..30 only on the HRC 2 remote; the
offset is not on the HCP 4's rear). Step 4: the higher fan goes to gear 100 and
the other keeps the step-3 difference (measured: knobs 85/73, offset 30 ->
steps 14/26, 44/56, 74/86, 88/100 supply/extract). The HCP 4 has one button
that cycles the steps and ramps softly (10 gear about every 30 s), so a fetched
step is only taken once the pair has settled. That commissioning lives in the HCP 4: once the panel is gone the Pi only has
the factory 64/64, which rarely fits a house. Until the owner has either
fetched the values over the bus, typed them in or confirmed the current ones,
the record stays "pending" and the WebUI keeps asking.

Record (controller.json "fan_commissioning"):
    {"status": "pending" | "done",
     "source": "hcp4_bus" | "manual" | "confirmed_current" | None,
     "supply_gear", "extract_gear", "offset": int | None,
     "at": epoch seconds | None}
"""
from __future__ import annotations

import math
import time
from datetime import datetime

import fan_steps

STATUSES = ("pending", "done")
SOURCES = ("hcp4_bus", "manual", "confirmed_current")
CAPTURE_KEY = "fan_commissioning_capture"
SAVE_KEY = "fan_commissioning_save"
CAPTURE_STEPS = ("step1", "step2", "step3", "step4")
CAPTURE_ACTIONS = CAPTURE_STEPS + ("clear",)
# An HCP 4 write older than this is not taken: the owner presses the button and fetches soon after.
CAPTURE_MAX_AGE_S = 180.0
# The pair must have been unchanged this long: the HCP 4 ramps softly between steps.
CAPTURE_STABLE_S = 15.0
# One ramp step (gear) and how long to wait after one: the ramp moves about every 30 s,
# so a pair reached by a ramp-sized change may still be the middle of the ramp.
RAMP_STEP = 10
RAMP_SETTLE_S = 45.0
# The 16 values printed around each rotary switch on the HCP 4's rear, clockwise from the bottom.
KNOB_VALUES = tuple(range(46, 92, 3))
# Measured on one HCP 4: it writes the printed value + 1 (73 -> 74, 85 -> 86).
KNOB_GEAR_OFFSET = 1
SIDE_LABELS = {"supply": "Indblæsning", "extract": "Udsugning"}
KNOB_LABELS = {"supply": "Knappen for indblæsning", "extract": "Knappen for udsugning"}
FACTORY_TEXT = "trin 3 = gear 64 på begge ventilatorer"


def knob_to_gear(side: str, value: object) -> int:
    """Gear (as written on the bus) for a rotary switch setting on the HCP 4's rear.

    ``value`` is the number printed where the switch's arrow points (46, 49 .. 91).
    Measured on one HCP 4: the panel writes that value + 1. Raises ValueError
    with a plain Danish text for anything that is not one of the 16 values.
    """
    if side not in fan_steps.SIDES:
        raise ValueError("side skal være supply eller extract")
    label = KNOB_LABELS[side]
    if value is None or value == "":
        raise ValueError(f"{label}: tallet mangler")
    if isinstance(value, bool):
        raise ValueError(f"{label} skal stå på et af tallene {KNOB_VALUES[0]}, {KNOB_VALUES[1]} ... {KNOB_VALUES[-1]}")
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = -1.0
    if number != int(number) or int(number) not in KNOB_VALUES:
        raise ValueError(f"{label} skal stå på et af tallene {KNOB_VALUES[0]}, {KNOB_VALUES[1]} ... {KNOB_VALUES[-1]}")
    return int(number) + KNOB_GEAR_OFFSET


def step4_for(supply: int, extract: int) -> dict[str, int]:
    """Step 4 as the HCP 4 runs it: the higher fan at gear 100, the other keeps the step-3 difference."""
    difference = abs(int(extract) - int(supply))
    if int(extract) >= int(supply):
        return {"supply": 100 - difference, "extract": 100}
    return {"supply": 100, "extract": 100 - difference}


def pending_record() -> dict[str, object]:
    return {"status": "pending", "source": None, "supply_gear": None, "extract_gear": None, "offset": None, "at": None}


def done_record(source: str, settings: dict, now: float | None = None) -> dict[str, object]:
    if source not in SOURCES:
        raise ValueError("Ukendt kilde til indreguleringen")
    return {
        "status": "done",
        "source": source,
        "supply_gear": int(settings["supply"]),
        "extract_gear": int(settings["extract"]),
        "offset": int(settings["offset"]),
        "at": float(now if now is not None else time.time()),
    }


def clean_record(value: object) -> dict[str, object] | None:
    """A saved record, or None when it is missing or broken."""
    if not isinstance(value, dict) or value.get("status") not in STATUSES:
        return None
    if value["status"] == "pending":
        return pending_record()
    if value.get("source") not in SOURCES:
        return None
    try:
        return {
            "status": "done",
            "source": value["source"],
            "supply_gear": int(value["supply_gear"]),
            "extract_gear": int(value["extract_gear"]),
            "offset": int(value["offset"]),
            "at": float(value["at"]) if value.get("at") is not None else None,
        }
    except (KeyError, TypeError, ValueError):
        return None


def migrate(saved: dict) -> dict[str, object]:
    """Record for a controller file written before the record existed.

    An installation whose fan settings were tuned (they differ from the
    factory values) or that runs the six-step table is already set up by its
    owner: it is marked done with source "confirmed_current" so it is not
    nagged. Only a file still on the factory values is asked.
    """
    try:
        settings = fan_steps.clean_fan_settings(saved.get("fan_settings") or {})
    except ValueError:
        settings = dict(fan_steps.DEFAULT_FAN_SETTINGS)
    tuned = settings != fan_steps.DEFAULT_FAN_SETTINGS
    if tuned or saved.get("fan_step_count") == 6:
        return done_record("confirmed_current", settings)
    return pending_record()


def _date(at: object) -> str:
    try:
        return datetime.fromtimestamp(float(at)).strftime("%d-%m-%Y")
    except (TypeError, ValueError, OverflowError, OSError):
        return "ukendt dato"


def status_text(record: dict) -> str:
    if record.get("status") != "done":
        return ("Husets indregulering mangler. Pi'en kører med fabrikkens tal "
                f"({FACTORY_TEXT}), og de passer sjældent. Åbn guiden og hent eller skriv husets egne tal.")
    values = (f"indblæsning {record['supply_gear']}, udsugning {record['extract_gear']}, "
              f"afstand mellem trinene {record['offset']}")
    when = _date(record.get("at"))
    if record.get("source") == "hcp4_bus":
        return f"Hentet fra HCP 4 den {when}: trin 3 {values}."
    if record.get("source") == "manual":
        return f"Skrevet ind i hånden den {when}: trin 3 {values}."
    return f"De nuværende tal er beholdt den {when}: trin 3 {values}."


def _step_number(step: str) -> str:
    return step.replace("step", "")


def capture(step: str, bus: dict | None, captures: dict | None, now: float | None = None) -> dict[str, dict]:
    """Take the HCP 4's newest supply/extract pair as ``step``; returns the new captures.

    ``bus`` is MasterArbitrator.hcp4_fan_writes(): the newest value per fan
    and its age in seconds. Raises ValueError with a plain Danish text.
    """
    result = {key: dict(value) for key, value in (captures or {}).items() if key in CAPTURE_STEPS}
    if step == "clear":
        return {}
    if step not in CAPTURE_STEPS:
        raise ValueError("Hent: vælg trin 1, 2, 3 eller 4")
    number = _step_number(step)
    bus = bus or {}
    fresh = all(
        bus.get(side) is not None and bus.get(f"{side}_age") is not None
        and float(bus[f"{side}_age"]) <= CAPTURE_MAX_AGE_S
        for side in fan_steps.SIDES
    )
    if not fresh:
        raise ValueError(f"Pi'en har ikke set HCP 4 sende et trin de sidste {round(CAPTURE_MAX_AGE_S / 60)} minutter. "
                         f"Tryk på knappen på HCP 4, til lampen for trin {number} lyser, vent 15 sekunder, og tryk Hent.")
    supply, extract = int(bus["supply"]), int(bus["extract"])
    wait = settle_seconds_left(bus)
    if wait > 0:
        raise ValueError(f"HCP 4 er ved at skifte trin (den skruer langsomt op eller ned). "
                         f"Vent ca. {wait} sekunder mere, og tryk Hent igen.")
    if step == "step3":
        low, high = fan_steps.NOMINAL_RANGE
        if not (low <= supply <= high and low <= extract <= high):
            raise ValueError(f"Trin 3 skal ligge mellem gear {low} og {high}, men HCP 4 sendte indblæsning {supply} "
                             f"og udsugning {extract}. Tryk på knappen, til lampen for trin 3 lyser, og prøv igen.")
    elif not (1 <= supply <= 100 and 1 <= extract <= 100):
        raise ValueError(f"HCP 4 sendte ikke et ventilatortrin (indblæsning {supply}, udsugning {extract}). "
                         f"Tryk på knappen, til lampen for trin {number} lyser, og prøv igen.")
    result[step] = {"supply": supply, "extract": extract, "at": float(now if now is not None else time.time())}
    return result


def settle_seconds_left(bus: dict | None) -> int:
    """Seconds until the newest HCP 4 pair counts as settled (0 = settled now).

    The pair must have been unchanged for CAPTURE_STABLE_S. When it was reached
    by a ramp-sized change (both fans moved RAMP_STEP the same way), it may be
    the middle of the soft ramp, so it must stand for RAMP_SETTLE_S instead.
    """
    bus = bus or {}
    stable = bus.get("stable_seconds")
    needed = CAPTURE_STABLE_S
    previous = bus.get("previous")
    if isinstance(previous, dict) and bus.get("supply") is not None and bus.get("extract") is not None:
        try:
            moves = [int(bus[side]) - int(previous[side]) for side in fan_steps.SIDES]
        except (KeyError, TypeError, ValueError):
            moves = []
        if len(moves) == 2 and moves[0] == moves[1] and abs(moves[0]) == RAMP_STEP:
            needed = RAMP_SETTLE_S
    if stable is None:
        return int(needed)
    return max(0, math.ceil(needed - float(stable)))


def derive_offset(captures: dict | None) -> tuple[int | None, list[str]]:
    """Offset from captured steps 1/2 against step 3, with plain warnings."""
    captures = captures or {}
    top = captures.get("step3")
    if not top:
        return None, []
    candidates: list[float] = []
    for step, factor in (("step2", 1), ("step1", 2)):
        values = captures.get(step)
        if not values:
            continue
        for side in fan_steps.SIDES:
            low = int(values[side])
            if step == "step1" and low <= fan_steps.GEAR_RANGE[0]:
                continue  # clamped at gear 1: says nothing about the offset
            candidates.append((int(top[side]) - low) / factor)
    if not candidates:
        return None, []
    if max(candidates) - min(candidates) > 1:
        shown = " og ".join(sorted({f"{value:g}" for value in candidates}))
        return None, [f"Trinene giver ikke samme afstand ({shown}). Tjek at du trykkede på det rigtige trin, og hent igen."]
    offset = round(sum(candidates) / len(candidates))
    low, high = fan_steps.OFFSET_RANGE
    if not low <= offset <= high:
        return None, [f"Afstanden mellem trinene blev {offset}, men den skal være {low} til {high}. "
                      "Tjek at du trykkede på det rigtige trin, og hent igen."]
    return offset, []


def capture_warnings(captures: dict | None) -> list[str]:
    warnings: list[str] = []
    top = (captures or {}).get("step3")
    if top and int(top["supply"]) > int(top["extract"]):
        warnings.append("Indblæsningen er højere end udsugningen på trin 3. Sådan må anlægget ikke køre. "
                        "Få installatøren til at se på indreguleringen, før du gemmer.")
    four = (captures or {}).get("step4")
    if top and four and any(int(four[side]) < int(top[side]) for side in fan_steps.SIDES):
        warnings.append("Trin 4 er lavere end trin 3. Hent trin 4 igen: tryk på knappen, til lampen for trin 4 lyser, "
                        "vent 15 sekunder, og tryk Hent trin 4.")
    return warnings


def save_values(payload: object, current: dict) -> tuple[str, dict[str, int] | None]:
    """Source and the four-step values to write for a save action.

    ``current`` is the saved fan_settings (no longer used for the values).
    "confirmed_current" writes nothing. A manual save gives step 3 as gear (``supply``/``extract``) or, with
    ``"input": "knobs"``, as the numbers at the rotary switches
    (``supply_knob``/``extract_knob``, turned into gear by knob_to_gear).
    Step 4 follows step4_for(), or a step 4 fetched from the HCP 4 (``step4``,
    only for source hcp4_bus, which the runtime fills from its own captures).
    """
    if not isinstance(payload, dict):
        raise ValueError("Gem indregulering: skal være et objekt")
    source = payload.get("source")
    if source not in SOURCES:
        raise ValueError("Gem indregulering: kilden skal være hcp4_bus, manual eller confirmed_current")
    if source == "confirmed_current":
        return source, None
    values: dict[str, int] = {}
    labels = SIDE_LABELS
    entry = payload.get("input", "gears") if source == "manual" else "gears"
    if entry not in ("gears", "knobs"):
        raise ValueError("Gem indregulering: input skal være gears eller knobs")
    for side in fan_steps.SIDES:
        if entry == "knobs":
            values[side] = knob_to_gear(side, payload.get(f"{side}_knob"))
            continue
        raw = payload.get(side)
        if isinstance(raw, bool) or raw is None:
            raise ValueError(f"{labels[side]} på trin 3 mangler")
        try:
            number = float(raw)
        except (TypeError, ValueError) as error:
            raise ValueError(f"{labels[side]} på trin 3 skal være et helt tal") from error
        if number != int(number):
            raise ValueError(f"{labels[side]} på trin 3 skal være et helt tal")
        values[side] = int(number)
        low, high = fan_steps.NOMINAL_RANGE
        if not low <= values[side] <= high:
            raise ValueError(f"{labels[side]} på trin 3 skal være mellem {low} og {high}")
    offset = payload.get("offset")
    if offset is None or offset == "":
        offset = fan_steps.OFFSET_DEFAULT
    if isinstance(offset, bool):
        raise ValueError("Afstanden mellem trinene skal være et helt tal")
    try:
        offset_number = float(offset)
    except (TypeError, ValueError) as error:
        raise ValueError("Afstanden mellem trinene skal være et helt tal") from error
    if offset_number != int(offset_number):
        raise ValueError("Afstanden mellem trinene skal være et helt tal")
    low, high = fan_steps.OFFSET_RANGE
    if not low <= int(offset_number) <= high:
        raise ValueError(f"Afstanden mellem trinene skal være {low} til {high}")
    values["offset"] = int(offset_number)
    four = payload.get("step4") if source == "hcp4_bus" else None
    if four:
        try:
            top = {side: int(four[side]) for side in fan_steps.SIDES}
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("Trin 4 fra HCP 4 kunne ikke læses. Hent trin 4 igen.") from error
        if any(not values[side] <= top[side] <= fan_steps.GEAR_RANGE[1] for side in fan_steps.SIDES):
            raise ValueError("Trin 4 fra HCP 4 er lavere end trin 3. Hent trin 4 igen, eller ryd de hentede trin.")
    else:
        # As the HCP 4: the higher fan at 100, the other keeps the step-3 difference.
        top = step4_for(values["supply"], values["extract"])
    for side in fan_steps.SIDES:
        values[f"max_{side}"] = top[side]
    return source, values


def summary(record: dict) -> dict[str, object]:
    """The record as shown in the controller state."""
    result = dict(record)
    result["pending"] = record.get("status") != "done"
    result["text"] = status_text(record)
    return result
