"""Controlled overpressure while the fireplace mode runs (1.14.0-beta.42, off by default).

The HCH5 MK1 fireplace pattern is written by the Pi every second: register 68 = 0 (no
bypass), 76 = 1 (special mode), 67 = supply percent, 66 = 0 (extract stopped). The supply
percent is normally the one the unit ran with when the fireplace started. With
``overpressure_enabled`` the Pi moves that supply percent, and only that, so the measured
pressure indoor minus outdoor stays at ``overpressure_target_pa`` (1..5 Pa) within 0.5 Pa:

- slowly: a change waits ADJUST_INTERVAL_S for the 10 s mean to show its effect, and moves
  at most MAX_STEP_PERCENT points (1 point per Pa of error, at least 1); a change that
  overshot is only turned back (1 point) when the pressure is more than
  REVERSAL_TOLERANCE_PA off, so it never swings back and forth;
- above HARD_MAX_PA the supply always goes down, faster (FAST_STEP_PERCENT every FAST_INTERVAL_S);
- within the supply of the lowest and the highest fan step (never below
  ABSOLUTE_MIN_SUPPLY_PERCENT; 0 would be the standby pattern);
- never up while the frost lock or the unit's own frost protection runs, or while the supply
  air is cold;
- only with a fresh measurement: without one nothing is changed, and after
  NO_MEASUREMENT_RELEASE_S the fireplace gets its own supply back;
- at most ``overpressure_max_minutes`` per fireplace run; then, and whenever it stops for
  another reason, the fireplace runs with its own supply exactly as before.

The class only decides; ControllerEngine.apply() sends the wish to the gateway, which keeps
writing it inside the fireplace pattern (``set_fireplace_supply``).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

TARGET_RANGE = (1.0, 5.0)
MAX_MINUTES_RANGE = (5, 180)
TOLERANCE_PA = 0.5
# After a change that overshot the target (the next change would go back), the band is this wide,
# so a house where one percentage point moves more than 1 Pa does not swing back and forth.
REVERSAL_TOLERANCE_PA = 1.0
HARD_MAX_PA = 5.0
ADJUST_INTERVAL_S = 30.0
FAST_INTERVAL_S = 10.0
MAX_STEP_PERCENT = 2
FAST_STEP_PERCENT = 3
GAIN_PERCENT_PER_PA = 1.0
NO_MEASUREMENT_RELEASE_S = 30.0
ABSOLUTE_MIN_SUPPLY_PERCENT = 20


@dataclass
class OverpressureInputs:
    enabled: bool
    target_pa: float
    max_minutes: int
    fireplace: bool
    # The 10 s mean indoor minus outdoor; None without a fresh measurement.
    pressure_pa: float | None
    # The supply percent the fireplace runs with by itself (None until the gateway runs it).
    base_supply: int | None
    # Supply percent of the lowest and the highest fan step.
    min_supply: int
    max_supply: int
    writes_allowed: bool = True
    standby: bool = False
    bonfire: bool = False
    frost: bool = False
    cold_supply: bool = False
    supported: bool = True


def _fmt(value: float) -> str:
    return f"{value:.1f}".replace(".", ",")


class OverpressureControl:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        # Monotonic time the current fireplace run's regulation started, the supply wish
        # (None: the fireplace's own), the last change, and whether max time has stopped it.
        self.started_at: float | None = None
        self.supply: int | None = None
        self.last_change_at: float | None = None
        self.stopped = False
        self.no_measurement_since: float | None = None
        # Direction of the last change (+1 up, -1 down, 0 none), for the overshoot rule.
        self.last_direction = 0

    def _result(self, status: str, text: str, *, active: bool = False, shown_supply: int | None = None,
                remaining: float | None = None) -> dict[str, object]:
        return {
            "overpressure_active": active,
            "overpressure_status": status,
            "overpressure_text": text,
            # What the gateway is asked for (None: the fireplace's own supply).
            "overpressure_supply_wish": self.supply if active else None,
            "overpressure_supply_percent": shown_supply,
            "overpressure_remaining_seconds": None if remaining is None else max(0, math.ceil(remaining)),
        }

    def _stand_down(self, status: str, text: str, *, keep_run: bool = True) -> dict[str, object]:
        """Not regulating now: the fireplace gets its own supply back."""
        self.supply = None
        self.last_change_at = None
        self.no_measurement_since = None
        self.last_direction = 0
        if not keep_run:
            self.started_at = None
            self.stopped = False
        return self._result(status, text)

    def update(self, now: float, inputs: OverpressureInputs) -> dict[str, object]:
        i = inputs
        if not i.supported:
            return self._stand_down("unsupported", "Kan ikke bruges på dette anlæg: anlægget styrer selv "
                                    "pejsefunktionen.", keep_run=False)
        if not i.enabled:
            return self._stand_down("off", "Slået fra.", keep_run=False)
        if not i.fireplace:
            return self._stand_down("waiting_fireplace", "Venter: kører kun, mens pejsefunktionen er tændt.",
                                    keep_run=False)
        if i.standby:
            return self._stand_down("standby", "Anlægget er slukket.")
        if i.bonfire:
            return self._stand_down("bonfire", "Bål i haven: anlægget er slukket.")
        if not i.writes_allowed:
            return self._stand_down("panel", "Panelet styrer anlægget lige nu. Pi'en ændrer ikke noget.")
        max_seconds = max(MAX_MINUTES_RANGE[0], int(i.max_minutes)) * 60
        if self.stopped or (self.started_at is not None and now - self.started_at >= max_seconds):
            self.stopped = True
            return self._stand_down("max_time", f"Stoppet efter {max_seconds // 60} min. Pejsefunktionen kører "
                                    "videre som normalt, til den slutter.")
        if i.base_supply is None or not 0 < int(i.base_supply) <= 100:
            return self._stand_down("waiting_base", "Venter på, at pejsefunktionen er startet.")
        base = int(i.base_supply)
        remaining = None if self.started_at is None else self.started_at + max_seconds - now
        if i.pressure_pa is None:
            # No change without a measurement; after a while the fireplace gets its own supply back.
            if self.supply is None:
                return self._stand_down("no_measurement", "Ingen frisk trykmåling. Pejsefunktionen kører som normalt.")
            if self.no_measurement_since is None:
                self.no_measurement_since = now
            if now - self.no_measurement_since >= NO_MEASUREMENT_RELEASE_S:
                return self._stand_down("no_measurement", "Ingen frisk trykmåling. Pejsefunktionen kører som normalt.")
            return self._result("no_measurement", "Trykmålingen er væk lige nu. Indblæsningen holdes, som den er.",
                                active=True, shown_supply=self.supply, remaining=remaining)
        self.no_measurement_since = None
        if self.started_at is None:
            self.started_at = now
            remaining = max_seconds
        target = min(TARGET_RANGE[1], max(TARGET_RANGE[0], float(i.target_pa)))
        pressure = float(i.pressure_pa)
        current = self.supply if self.supply is not None else base
        low = (min(ABSOLUTE_MIN_SUPPLY_PERCENT, base) if base < ABSOLUTE_MIN_SUPPLY_PERCENT
               else max(ABSOLUTE_MIN_SUPPLY_PERCENT, min(int(i.min_supply), base)))
        hard_floor = min(ABSOLUTE_MIN_SUPPLY_PERCENT, base)
        high = max(int(i.max_supply), base)
        no_rise = i.frost or i.cold_supply
        since = math.inf if self.last_change_at is None else now - self.last_change_at
        error = target - pressure
        wanted = current
        if pressure > HARD_MAX_PA:
            if since >= FAST_INTERVAL_S:
                wanted = max(min(current, hard_floor), current - FAST_STEP_PERCENT)
            text = f"Over {_fmt(HARD_MAX_PA)} Pa: skruer ned for indblæsningen."
            status = "too_high"
        elif no_rise and current > base:
            # Frost or cold supply air after the supply was raised: back to the fireplace's own, slowly.
            status = "frost"
            text = ("Frostsikring: indblæsningen skrues tilbage." if i.frost
                    else "Kold indblæsning: indblæsningen skrues tilbage.")
            if since >= ADJUST_INTERVAL_S:
                wanted = max(base, current - MAX_STEP_PERCENT)
        elif abs(error) <= TOLERANCE_PA:
            status, text = "holding", f"Holder {_fmt(target)} Pa."
        elif self.last_direction == (-1 if error > 0 else 1) and abs(error) <= REVERSAL_TOLERANCE_PA:
            # The last change went the other way and overshot a little: one percentage point
            # moves the pressure more than the band is wide, so stay instead of going back and forth.
            status, text = "holding", f"Holder så tæt på {_fmt(target)} Pa, som indblæsningen kan."
        else:
            step = max(1, min(MAX_STEP_PERCENT, round(abs(error) * GAIN_PERCENT_PER_PA)))
            if self.last_direction == (-1 if error > 0 else 1):
                step = 1  # turning back: the smallest step
            if error > 0:
                status = "raising"
                if no_rise:
                    text = ("Frostsikring: indblæsningen skrues ikke op." if i.frost
                            else "Kold indblæsning: indblæsningen skrues ikke op.")
                elif current >= high:
                    text = f"Indblæsningen er allerede på det højeste ({high} %)."
                else:
                    text = "For lidt overtryk: skruer langsomt op for indblæsningen."
                    if since >= ADJUST_INTERVAL_S:
                        wanted = min(high, current + step)
            else:
                status = "lowering"
                if current <= low:
                    text = f"Indblæsningen er allerede på det laveste ({low} %)."
                else:
                    text = "For meget overtryk: skruer langsomt ned for indblæsningen."
                    if since >= ADJUST_INTERVAL_S:
                        wanted = max(low, current - step)
        if wanted != current:
            self.last_direction = 1 if wanted > current else -1
            self.supply = int(wanted)
            self.last_change_at = now
        shown = self.supply if self.supply is not None else base
        text = f"{text} Måler {_fmt(pressure)} Pa, mål {_fmt(target)} Pa, indblæsning {shown} %."
        return self._result(status, text, active=True, shown_supply=shown, remaining=remaining)


__all__ = ["OverpressureControl", "OverpressureInputs", "TARGET_RANGE", "MAX_MINUTES_RANGE", "HARD_MAX_PA"]
