"""The fans' commissioning ("indregulering") when the HCP 4 panel is removed.

The installer sets step 3 on the HCP 4 with two potentiometers behind its rear
cover, one per fan, gear 46..91. Steps 2 and 1 lie one and two offsets below
(25 from the factory, 10..30 only on the HRC 2 remote) and step 4 is gear 100.
That commissioning lives in the HCP 4: once the panel is gone the Pi only has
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

import time
from datetime import datetime

import fan_steps

STATUSES = ("pending", "done")
SOURCES = ("hcp4_bus", "manual", "confirmed_current")
CAPTURE_KEY = "fan_commissioning_capture"
SAVE_KEY = "fan_commissioning_save"
CAPTURE_STEPS = ("step1", "step2", "step3")
CAPTURE_ACTIONS = CAPTURE_STEPS + ("clear",)
# An HCP 4 write older than this is not taken: the owner presses a step and fetches right after.
CAPTURE_MAX_AGE_S = 60.0
FACTORY_TEXT = "trin 3 = gear 64 på begge ventilatorer"


def knob_to_gear(side: str, value: object) -> int | None:
    """Gear for a potentiometer setting on the HCP 4's rear.

    NOT KNOWN YET: the scale printed at the two potentiometers behind the
    HCP 4 cover is still to be read from a real panel. Until then this returns
    None and the WebUI asks for the gear (46..91) directly. When the scale is
    known, map ``value`` (as printed at the knob) for ``side`` ("supply" or
    "extract") to gear 46..91 here.
    """
    if side not in fan_steps.SIDES:
        raise ValueError("side skal være supply eller extract")
    return None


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
        raise ValueError("Hent værdierne: vælg trin 1, 2 eller 3")
    number = _step_number(step)
    bus = bus or {}
    fresh = all(
        bus.get(side) is not None and bus.get(f"{side}_age") is not None
        and float(bus[f"{side}_age"]) <= CAPTURE_MAX_AGE_S
        for side in fan_steps.SIDES
    )
    if not fresh:
        raise ValueError(f"Pi'en har ikke set HCP 4 sende et trin det sidste minut. "
                         f"Tryk på trin {number} på HCP 4 og prøv igen inden for et minut.")
    supply, extract = int(bus["supply"]), int(bus["extract"])
    if step == "step3":
        low, high = fan_steps.NOMINAL_RANGE
        if not (low <= supply <= high and low <= extract <= high):
            raise ValueError(f"Trin 3 skal ligge mellem gear {low} og {high}, men HCP 4 sendte indblæsning {supply} "
                             f"og udsugning {extract}. Tryk på trin 3 (ikke trin 4) og prøv igen.")
    elif not (1 <= supply <= 100 and 1 <= extract <= 100):
        raise ValueError(f"HCP 4 sendte ikke et ventilatortrin (indblæsning {supply}, udsugning {extract}). "
                         f"Tryk på trin {number} og prøv igen.")
    result[step] = {"supply": supply, "extract": extract, "at": float(now if now is not None else time.time())}
    return result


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
    return warnings


def save_values(payload: object, current: dict) -> tuple[str, dict[str, int] | None]:
    """Source and the four-step values to write for a save action.

    ``current`` is the saved fan_settings. "confirmed_current" writes nothing.
    """
    if not isinstance(payload, dict):
        raise ValueError("Gem indregulering: skal være et objekt")
    source = payload.get("source")
    if source not in SOURCES:
        raise ValueError("Gem indregulering: kilden skal være hcp4_bus, manual eller confirmed_current")
    if source == "confirmed_current":
        return source, None
    values: dict[str, int] = {}
    labels = {"supply": "Indblæsning", "extract": "Udsugning"}
    for side in fan_steps.SIDES:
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
    # Step 4 stays as it was (gear 100 from the factory), never below the new step 3.
    for side in fan_steps.SIDES:
        values[f"max_{side}"] = max(values[side], int(current.get(f"max_{side}") or 100))
    return source, values


def summary(record: dict) -> dict[str, object]:
    """The record as shown in the controller state."""
    result = dict(record)
    result["pending"] = record.get("status") != "done"
    result["text"] = status_text(record)
    return result
