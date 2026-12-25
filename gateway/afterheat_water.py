"""The water side of the afterheat coil (1.14.0-beta.20). Pure logic (no I/O).

The coil model scales its lift by the water's warmth over the air before the coil
(afterheat_control.CoilModel.scale: (supply - air in) / WATER_LIFT_REF), so the supply temperature
the law uses is its disturbance feed-forward: when the district-heating unit lowers its supply, the
law opens at once, before the air after the coil falls. ``WaterSide.update`` gives that supply:

1. the own 1-Wire sensor on the coil's supply pipe (role water_flow), when it is fresh: "coil";
2. else the district-heating unit's own measured heating supply from Home Assistant (optional, fresh
   only: the runtime drops it DISTRICT_FRESH_S after it came) less the pipe's learnt loss to the coil
   (the difference while both were known, smoothed over LOSS_TAU_S; used only after LOSS_MIN_S of
   learning): "district";
3. else the coil sensor's last reading for at most HOLD_S (a late 1-Wire round must not make the
   coil look 30-60 % stronger, as the fan-only scale would): "held";
4. else None: the model's fan-only scale, as before 1.14.0-beta.20.

The unit's wanted supply is only shown: its own control follows it with a lag of its own, and the
coil sensor already sees the real supply about a minute after the unit (live 2026-12-10: 3-4 K lower,
~1 min later), so a forecast from it would add more doubt than lead.

It also gives the WebUI the water side: supply, return and their difference (the heat the coil takes).
"""
from __future__ import annotations

import math

HOLD_S = 600.0               # a missing coil supply reading: its last value this long
DISTRICT_FRESH_S = 120.0     # the unit's values from Home Assistant count this long after they came
LOSS_TAU_S = 1800.0          # the pipe's loss (unit supply - coil supply), smoothed this slowly ...
LOSS_MIN_S = 600.0           # ... and used only after this long with both readings
LOSS_RANGE_K = (-2.0, 12.0)  # a difference outside this is not the same water (a wrong entity, a fault)
WATER_RANGE_C = (-20.0, 95.0)  # a plausible water temperature (keep cold readings near freezing visible)
LEARN_DT_MAX_S = 60.0
# The leased signals Home Assistant may send (controller_runtime.external_signals), °C.
WATER_SIGNAL_FIELDS = ("heating_supply_c", "heating_supply_wanted_c")
# The heating circulation pump (1.14.0-beta.54, optional, from Home Assistant): True runs, False stands still.
PUMP_SIGNAL_FIELD = "heating_pump_running"
PUMP_STOP_S = 15.0     # "stopped" counts after this long (a short gap in the reading is no stop) ...
PUMP_SETTLE_S = 420.0  # ... and this long after it started again the coil is still warming up: nothing is learnt


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and WATER_RANGE_C[0] <= value <= WATER_RANGE_C[1] else None


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


class PumpWatch:
    """Whether the heating pump stands still, from an optional reading: True / False, None = not known.

    Without water moving no opening of the valve warms the air, so the valve's law rests while ``stopped``
    (afterheat_valve.ValveSupervisor) and the coil model learns nothing until the coil is warm again
    (``settling``). A reading that is missing or too old is never "stopped"."""

    def __init__(self) -> None:
        self.running: bool | None = None
        self.stopped = False
        self.settling = False
        self.off_since: float | None = None
        self.settle_until: float | None = None

    def update(self, now: float, running: object) -> None:
        self.running = running if isinstance(running, bool) else None
        if self.running is False:
            if self.off_since is None or now < self.off_since:
                self.off_since = now
            self.stopped = self.stopped or now - self.off_since >= PUMP_STOP_S
            self.settling, self.settle_until = False, None
            return
        if self.stopped:
            self.settle_until = now + PUMP_SETTLE_S
        self.off_since, self.stopped = None, False
        if self.settle_until is not None and not 0.0 < self.settle_until - now <= PUMP_SETTLE_S:
            self.settle_until = None  # over (or the clock was set back)
        self.settling = self.settle_until is not None

    @property
    def status(self) -> dict[str, object]:
        return {"afterheat_heating_pump_running": self.running}


class WaterSide:
    """The supply the coil gets (for the law's feed-forward) and the water side for the WebUI."""

    def __init__(self) -> None:
        self.last_flow: float | None = None
        self.last_at: float | None = None
        self.loss: float | None = None
        self.loss_s = 0.0
        self.learned_at: float | None = None
        self.value: float | None = None
        self.source: str | None = None
        self.status: dict[str, object] = self._status(None, None, None, None)

    @property
    def loss_known(self) -> bool:
        return self.loss is not None and self.loss_s >= LOSS_MIN_S

    def update(self, now: float, flow: object, ret: object = None, district_supply: object = None,
               district_wanted: object = None) -> tuple[float | None, str | None]:
        """One look: (the supply to use, its source) - see the module. ``flow`` / ``ret``: the coil's own
        fresh 1-Wire readings (None: missing); ``district_*``: the unit's values when fresh, else None."""
        flow, ret, supply, wanted = _num(flow), _num(ret), _num(district_supply), _num(district_wanted)
        if flow is not None and supply is not None:
            self._learn(now, supply - flow)
        else:
            self.learned_at = None
        if flow is not None:
            self.last_flow, self.last_at = flow, now
            value, source = flow, "coil"
        else:
            if self.last_at is not None and now < self.last_at:
                self.last_flow, self.last_at = None, None
            if supply is not None and self.loss_known:
                value, source = supply - float(self.loss), "district"
            elif self.last_at is not None and 0.0 <= now - self.last_at <= HOLD_S:
                value, source = self.last_flow, "held"
            else:
                value, source = None, None
        self.value, self.source = value, source
        self.status = self._status(flow, ret, supply, wanted)
        return value, source

    def _learn(self, now: float, diff: float) -> None:
        if not LOSS_RANGE_K[0] <= diff <= LOSS_RANGE_K[1]:
            self.learned_at = None
            return
        if self.loss is None:
            self.loss, self.learned_at = diff, now
            return
        dt = 0.0 if self.learned_at is None else min(max(0.0, now - self.learned_at), LEARN_DT_MAX_S)
        self.learned_at = now
        if dt <= 0:
            return
        # Faster at first (a plain mean over the time seen), then the slow LOSS_TAU_S filter.
        tau = min(LOSS_TAU_S, max(self.loss_s, dt))
        self.loss += (diff - self.loss) * (1.0 - math.exp(-dt / tau))
        self.loss_s += dt

    def _status(self, flow: float | None, ret: float | None, supply: float | None,
                wanted: float | None) -> dict[str, object]:
        return {
            "afterheat_water_flow_c": _round(flow),
            "afterheat_water_return_c": _round(ret),
            # The heat the coil takes from the water shows as supply minus return.
            "afterheat_water_delta_k": _round(flow - ret) if flow is not None and ret is not None else None,
            "afterheat_water_used_c": _round(self.value) if self.source is not None else None,
            "afterheat_water_source": self.source,
            "afterheat_heating_supply_c": _round(supply, 1),
            "afterheat_heating_supply_wanted_c": _round(wanted, 1),
            "afterheat_heating_supply_loss_k": _round(self.loss, 1) if self.loss_known else None,
        }


__all__ = ["DISTRICT_FRESH_S", "HOLD_S", "PUMP_SIGNAL_FIELD", "PumpWatch", "WATER_SIGNAL_FIELDS", "WaterSide"]
