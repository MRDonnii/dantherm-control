"""Which optional parts this installation really has (1.14.0-beta.29).

An HCH 5 can run without the HAC 1 afterheat controller (Modbus slave 0x40), so
without an afterheat coil, the HAC 1's sensors (T2AH, frost sensor, valve level,
its T5) and usually without 1-Wire water sensors or a Shelly valve. The gateway,
the controller and the WebUI follow this profile instead of polling, steering
and showing parts that do not exist.

The installer's choice ``afterheat_installed`` is "auto", "yes" or "no".

Auto rule for the HAC 1:
* it answered at some point on this installation -> installed. The fact is
  saved (``hac1_ever_seen``), so a HAC 1 that later stops answering is a FAULT:
  it stays shown and raises the alarm ``hac1_lost``, it is never hidden.
* it never answered during ``OBSERVE_SECONDS`` of a healthy bus -> not
  installed. Saved as ``hac1_absent_confirmed`` so a restart does not search
  again; the gateway then only probes slave 0x40 once every ``PROBE_SECONDS``
  (one try, not counted in the bus statistics), so a HAC 1 fitted later is
  still found by itself.
* until then -> "detecting": everything stays as before.

Coil type (1.14.0-beta.33): while ``afterheat_coil_choice`` is "auto" the coil
becomes "water" as soon as a HAC 1 has been seen, a 1-Wire sensor has the role
water_flow or water_return, or a Shelly valve is set up. Auto never goes back
to "electric" by itself (a sensor that drops out must not switch the frost lock
off); only the installer's own choice does that.

The water side and the valve are hidden only when never configured: 1-Wire
sensors with a water role (t2, after_coil, water_flow, water_return), the Shelly
valve (``afterheat_actuator`` "shelly" with an address).
"""
from __future__ import annotations

import threading
import time
from typing import Callable

AFTERHEAT_INSTALLED_CHOICES = ("auto", "yes", "no")
AFTERHEAT_INSTALLED_DEFAULT = "auto"
# Healthy-bus time without a single HAC 1 answer before auto decides "no HAC 1".
OBSERVE_SECONDS = 600.0
# A known HAC 1 silent this long (bus healthy) is a fault.
LOST_SECONDS = 180.0
# How often the gateway asks a HAC 1 that was not found (one try, not counted).
PROBE_SECONDS = 600.0
WATER_ROLES = ("t2", "after_coil", "water_flow", "water_return")
# 1-Wire roles that only exist on a water coil: they set the coil type to water in auto.
WATER_COIL_ROLES = ("water_flow", "water_return")
# Gateway-state key the gateway sets (monotonic time) on every answer from slave 0x40.
ANSWER_KEY = "hac1_last_answer_monotonic"

HAC1_TEXT = {
    "yes": "HAC 1 fundet",
    "no": "Ingen HAC 1 på anlægget",
    "fault": "HAC 1 svarer ikke længere – tjek kablet og strømmen til HAC 1",
    "detecting": "Leder efter HAC 1 …",
}
AFTERHEAT_TEXT = {
    "yes": "Eftervarme er monteret",
    "no": "Ingen eftervarme – den del er skjult",
    "detecting": "Undersøger om der er eftervarme …",
}
WATER_TEXT = {
    "yes": "Vandfølere (1-Wire) i brug",
    "no": "Ingen vandfølere (1-Wire)",
    "fault": "En vandføler (1-Wire) svarer ikke",
}
VALVE_TEXT = {
    "shelly": "Ventilen styres med Shelly",
    "hac1": "Ventilen styres af HAC 1",
    "no": "Ingen ventil til eftervarme",
}


def clean_choice(value: object) -> str:
    return value if value in AFTERHEAT_INSTALLED_CHOICES else AFTERHEAT_INSTALLED_DEFAULT


class HardwareProfile:
    """Decides the profile from the gateway state; the config keeps what must survive a restart.

    ``data`` is the controller config dict (``afterheat_installed``, ``hac1_ever_seen``,
    ``hac1_absent_confirmed``, ``afterheat_actuator``, ``afterheat_shelly_host``) and ``save``
    persists it; both are used under ``lock`` (the config's lock).
    """

    def __init__(self, data: dict, save: Callable[[], None], lock=None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.data = data
        self.save = save
        self.lock = lock if lock is not None else threading.RLock()
        self.clock = clock
        self.started = clock()
        self._observed = 0.0
        self._last_update: float | None = None
        self._healthy_since: float | None = None
        self.hac1 = "detecting"
        self.coil_reason: str | None = None
        self.afterheat = "detecting"
        self.water = "no"
        self.valve = "no"

    # --- decisions ------------------------------------------------------
    def update(self, gateway_state: dict, *, bus_healthy: bool,
               onewire_sensors: list[dict] | None = None, now: float | None = None) -> dict[str, object]:
        now = self.clock() if now is None else now
        with self.lock:
            choice = clean_choice(self.data.get("afterheat_installed"))
            answer = gateway_state.get(ANSWER_KEY)
            answer = float(answer) if isinstance(answer, (int, float)) and not isinstance(answer, bool) else None
            changed = False
            if answer is not None and not self.data.get("hac1_ever_seen"):
                self.data["hac1_ever_seen"] = True
                changed = True
            if answer is not None and self.data.get("hac1_absent_confirmed"):
                self.data["hac1_absent_confirmed"] = False
                changed = True
            step = 0.0 if self._last_update is None else max(0.0, min(now - self._last_update, 30.0))
            self._last_update = now
            if bus_healthy:
                self._observed += step
                if self._healthy_since is None:
                    self._healthy_since = now
            else:
                self._healthy_since = None
            silent = (now - answer) if answer is not None else (now - self.started)
            lost = bool(bus_healthy and self._healthy_since is not None
                        and now - self._healthy_since >= LOST_SECONDS and silent >= LOST_SECONDS)
            if choice == "no":
                hac1 = "no"
            elif choice == "yes" or self.data.get("hac1_ever_seen"):
                hac1 = "fault" if lost else "yes"
            elif self.data.get("hac1_absent_confirmed"):
                hac1 = "no"
            elif self._observed >= OBSERVE_SECONDS:
                self.data["hac1_absent_confirmed"] = True
                changed = True
                hac1 = "no"
            else:
                hac1 = "detecting"
            if changed:
                try:
                    self.save()
                except Exception:  # noqa: BLE001 - a failed save is retried on the next change
                    pass
            shelly = (self.data.get("afterheat_actuator") == "shelly"
                      and bool(str(self.data.get("afterheat_shelly_host") or "").strip()))
            if choice == "no":
                afterheat = "no"
            elif choice == "yes" or hac1 in ("yes", "fault") or shelly:
                afterheat = "yes"
            elif hac1 == "detecting":
                afterheat = "detecting"
            else:
                afterheat = "no"
            water_sensors = [s for s in (onewire_sensors or []) if s.get("role") in WATER_ROLES]
            if afterheat == "no" or not water_sensors:
                water = "no"
            elif any(s.get("temperature") is None for s in water_sensors):
                water = "fault"
            else:
                water = "yes"
            evidence = self._water_coil_evidence(onewire_sensors, shelly)
            self.coil_reason = evidence
            if (choice != "no" and evidence and self.data.get("afterheat_coil_choice", "auto") == "auto"
                    and self.data.get("afterheat_coil") != "water"):
                self.data["afterheat_coil"] = "water"
                try:
                    self.save()
                except Exception:  # noqa: BLE001 - the value holds in memory and is saved on the next change
                    pass
            if afterheat == "no":
                valve = "no"
            elif shelly:
                valve = "shelly"
            elif hac1 != "no":
                valve = "hac1"
            else:
                valve = "no"
            self.hac1, self.afterheat, self.water, self.valve = hac1, afterheat, water, valve
            return self.fields()

    def _water_coil_evidence(self, onewire_sensors: list[dict] | None, shelly: bool) -> str | None:
        """What shows a water coil, in plain words, or None."""
        found = []
        if self.data.get("hac1_ever_seen") is True:
            found.append("HAC 1")
        if any(s.get("role") in WATER_COIL_ROLES for s in (onewire_sensors or [])):
            found.append("vandfølere")
        if shelly:
            found.append("Shelly-ventil")
        return " og ".join(found) if found else None

    @property
    def afterheat_present(self) -> bool:
        """False only when the installation surely has no afterheat: nothing to steer or watch."""
        return self.afterheat != "no"

    def hac1_poll_mode(self) -> str:
        """How the gateway talks to slave 0x40: "full" as always, "probe" (rare, uncounted) or "off"."""
        with self.lock:
            if clean_choice(self.data.get("afterheat_installed")) == "no":
                return "off"
            return "probe" if self.hac1 == "no" else "full"

    def fields(self) -> dict[str, object]:
        choice = clean_choice(self.data.get("afterheat_installed"))
        if self.afterheat == "no":
            summary = ("Anlæg uden eftervarme (valgt)" if choice == "no"
                       else "Anlæg uden eftervarme: der er ikke fundet nogen HAC 1")
        elif self.hac1 == "fault":
            summary = HAC1_TEXT["fault"]
        elif self.hac1 == "detecting":
            summary = "Leder efter HAC 1 de første ca. 10 minutter"
        elif self.hac1 == "yes":
            summary = "Eftervarme med HAC 1" + (" og Shelly-ventil" if self.valve == "shelly" else "")
        else:
            summary = "Eftervarme uden HAC 1 (Shelly-ventil)"
        return {
            "hw_profile_source": "auto" if choice == "auto" else "manual",
            "hw_hac1": self.hac1,
            "hw_hac1_text": HAC1_TEXT[self.hac1],
            "hw_afterheat": self.afterheat,
            "hw_afterheat_text": AFTERHEAT_TEXT[self.afterheat],
            "hw_water_sensors": self.water,
            "hw_water_sensors_text": WATER_TEXT[self.water],
            "hw_afterheat_valve": self.valve,
            "hw_afterheat_valve_text": VALVE_TEXT[self.valve],
            "hw_profile_text": summary,
            "hw_water_coil_evidence": self.coil_reason,
        }
