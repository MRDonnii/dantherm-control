"""The afterheat valve driven steplessly by the Pi through a Shelly 0-10 V dimmer (1.14.0-beta.8 .. beta.11).

A changeover relay on the Shelly's switched output decides who drives the valve: Shelly off,
HAC1's own 0-10 V; Shelly on, the Shelly's. This module is pure logic (no I/O):

* ``ValveLaw``: the control law. A PI on a Smith predictor with the shared coil model's
  feed-forward, fan/water gain schedule and lift linearisation, slew limits, anti-windup and
  a 0.1 % output with 0.3 % hysteresis. It never sends 0 (that turns the Shelly off). A takeover
  starts from the model's steady opening, else HAC1's mean opening while it drove (1.14.0-beta.9).
  With a Shelly firmware that takes whole percent only (the driver reports ``resolution`` 1) the
  output is whole percent, rounded half up, with 0.65 % hysteresis (1.14.0-beta.10): the output in
  force is then exactly what the Shelly has, so the predictor sees the real opening.
  Optionally (``pulse``, 1.14.0-beta.11, off by default) the valve pulses at its seat: between a
  surely closed and a surely open whole percent, for the share of each period that gives the PI's
  continuous opening (the valve sticks at its seat and has play, so a steady small opening cannot
  be held). A dip filter holds the air sensor's short downward glitches, and `low` lowers itself
  when the valve did not close there.
* ``ValveSupervisor``: when the Shelly may drive and when it hands back to HAC1 (the table in
  the design: settings, Køl, master, stale values, frost, a Shelly that does not answer or obey,
  a relay that does not pull, a fault in the law). It also keeps HAC1's setpoint next to the
  Shelly's opening (``shadow_setpoint``) so HAC1 lands softly whenever it takes over.
* ``shadow_setpoint``: the whole-degree setpoint that keeps HAC1's own level near the valve.

The HTTP side (gateway/shelly_valve.py) runs in its own thread; the supervisor only reads the
link's report (ages and counters), never the network.
"""
from __future__ import annotations

import logging
import math
from collections import deque
from dataclasses import dataclass

from afterheat_control import (HARD_FLOOR_DEFAULT_K, SOFT_FLOOR_DEFAULT_K, WARM_BIAS_K, CoilModel, clamp, danish,
                               interp, inverse, num)
from afterheat_pilot import (FROST_TARGET_MARGIN_K, LEVEL_MAX, PI_GAIN_DEFAULT, PI_INTEGRAL_MINUTES_DEFAULT,
                             SETPOINT_MAX, SETPOINT_MIN, STALE_S, SUMMER_EXTRACT_C, SUMMER_OUTDOOR_C, AfterheatPilot,
                             PilotInputs, hac1_action, hac1_setpoint)
from shelly_valve import WHOLE_HYSTERESIS, round_whole

LOG = logging.getLogger("afterheat-valve")

ACTUATORS = ("hac1", "shelly")
ACTUATOR_DEFAULT = "hac1"

# ------------------------------------------------------------------ the law
UPDATE_S = 4.0                # at most one update this often
DT_MAX_S = 10.0               # a longer gap counts as this
COLD_WEIGHT = 1.5             # an error on the cold side costs this much more
KP_GAIN_RANGE = (0.3, 2.0)    # the owner's gain, clamped
KP_TAU_REF_S = 150.0          # Kp = gain * tau_up / KP_TAU_REF_S (about 0.73 with the prior)
TI_MINUTES_RANGE = (1.0, 20.0)
Y_FILTER_S = 20.0             # small wiggles of the measured air are smoothed this much for the PI ...
Y_NOISE_K = 0.15              # ... a move larger than this passes at once
SLEW_K_PER_MIN = 1.0          # the air may be moved this fast by the valve (K/min) ...
SLEW_COLD_K_PER_MIN = 4.0     # ... upwards this fast while it is too cold
SLEW_HOT_K_PER_MIN = 4.0      # ... and downwards this fast while it is clearly too warm (1.14.0-beta.17)
HOT_K = 1.0                   # clearly too warm: the air, also as predicted, this far above what the law aims at ...
HOT_HOLD_S = 30.0             # ... for this long (a false high reading of up to ~15 s, held 15 s more by the dip filter, is not enough)
HOT_BLEED_S = 90.0            # while clearly too warm a positive integral fades with this time constant
SLEW_PERCENT_PER_MIN = 15.0   # and the valve at most this many % a minute
OUTPUT_MIN_PERCENT = 1.0      # 0 % turns the Shelly off (= HAC1 drives): 1 % is "closed"
OUTPUT_STEP = 0.1             # the valve is set in 0.1 % (the Shelly reads it back exactly)
OUTPUT_HYSTERESIS = 0.3       # a new opening only when the wish moved this far from the one in force
WHOLE_STEP = 1.0              # firmware 2.x takes whole percent only (the driver's resolution 1): then
                              # whole percent with shelly_valve.WHOLE_HYSTERESIS (0.65), as the driver
FROST_MIN_PERCENT = 10.0      # under the frost lock with a cold coil (HAC1's level 1)
FROST_GUARD_PERCENT = 20.0    # while the frost sensor is within FROST_GUARD_K of the frost limit
FROST_GUARD_K = 4.0
FROST_RAISE_MARGIN_K = 0.2    # air under ceil(frost floor) + this: open 2 % more every update
FROST_RAISE_PERCENT = 2.0
AIR_STEER_DOWN_C = 29.0       # the air after the coil: from here never open more ...
AIR_MAX_C = 30.0              # ... and from here close every update
AIR_TARGET_MAX_C = 28.0       # the law never aims higher than this
CEILING_STEP_PERCENT = 1.0

# ------------------------------------------------- pulses at the seat (1.14.0-beta.11)
# The valve sticks at its seat and has about 2 % play: a steady opening just above the seat cannot be
# held (live 2026-12-09: a 10-14 min cycle, air 20.5-23.5 °C), and whole percent (firmware 2.x) is far
# too coarse for it anyway. In the zone between `low` (surely closed) and `high` (surely open) the PI's
# continuous opening u becomes short pulses: `high` for (u - low) / (high - low) of each period, `low`
# the rest. The coil's lags smooth the pulses to a ripple of about +-0.3 K.
PULSE_MIN_ON_S = 5.0          # a shorter pulse is carried to the next period
PULSE_MIN_OFF_S = 10.0        # a shorter pause becomes continuous `high`
GLITCH_DROP_K = 0.3           # a fall larger than this in one look ...
GLITCH_HOLD_S = 15.0          # ... is held at the last good air this long (rises pass at once)
PULSE_LOW_CHECK_S = 600.0     # at `low` this long with the air clearly warm: the valve did not close
PULSE_LOW_WARM_K = 0.5        # warm = smoothed air > r + this ...
PULSE_LOW_OVER_BEFORE_K = 2.5  # ... and > air before the coil + this (more than the leak alone)
PULSE_LOW_MAX_DROP = 3        # lower `low` by 1 % at a time, at most this much below the setting
PULSE_LOW_NOTE_S = 600.0      # the "lowered" reason is shown at most this long
PULSE_DEFAULTS = {"low": 11, "high": 16, "period_s": 120}

# ------------------------------------------------------------ the takeover
# HAC1's level alone is a poor start: while it drives it saw-tooths between whole levels (12 % shows
# as 0, 10 or 20), and while it cannot see its own effect it drifts (live 2026-12-09: level 4, so the
# first takeover opened 40 % where about 12 % was needed, and the air rose from 21.4 to 27 °C).
START_MODEL_MINUTES = 30.0    # the model's opening starts a takeover once it has learned this long ...
START_MODEL_ERROR_K = 2.0     # ... and its minute-ahead predictions are this good (live "uncertain": 0.8-1.4 K)
HAC1_MEAN_S = 600.0           # else HAC1's time-weighted mean opening over this long ...
HAC1_MEAN_MIN_S = 180.0       # ... when HAC1 really drove the valve at least this long of it
HAC1_GAP_S = float(STALE_S)   # a longer gap between two looks is not counted
START_SOURCES = ("model", "hac1_avg", "hac1_level")
START_WORDS = {"model": "beregnet", "hac1_avg": "HAC1's gennemsnit", "hac1_level": "HAC1's trin"}

# ------------------------------------------------------------ the supervisor
START_TIMEOUT_S = 15.0        # a good readback within this long after starting, or hand back
FAULT_COOLDOWN_S = 600.0      # after a Shelly fault HAC1 drives this long
FROST_HOLD_S = 1800.0         # after a cold frost sensor or too cold air, HAC1 drives at least this long
COLD_AIR_BELOW_FLOOR_K = 0.5
LATCH_FAULTS = 3              # this many faults ...
LATCH_WINDOW_S = 7200.0       # ... within this long: off until the next save
FAILED_PASSES = 3
MISMATCH_LIMIT = 2
RELAY_LOW_LIMIT = 2
FROST_WATCHDOG_MAX_S = 60     # the Shelly's own timer under the frost lock

STATE_HAC1, STATE_STARTING, STATE_SHELLY, STATE_COOLDOWN, STATE_LATCHED = (
    "hac1", "starting", "shelly", "cooldown", "latched")
DRIVING_STATES = (STATE_STARTING, STATE_SHELLY)

# Settings (controller_core.ControllerState): key -> default.
SETTING_DEFAULTS = {
    "afterheat_actuator": ACTUATOR_DEFAULT,
    "afterheat_shelly_host": "",
    "afterheat_shelly_watchdog_s": 90,
    "afterheat_shelly_renew_s": 20,
    "afterheat_valve_min_percent": 1.0,
    "afterheat_valve_max_percent": 100.0,
    "afterheat_shelly_relay_min_w": 0.8,
    "afterheat_shelly_ble": False,
    "afterheat_shelly_ble_mac": "",
    "afterheat_valve_pulse_enabled": False,
    "afterheat_valve_pulse_low_percent": PULSE_DEFAULTS["low"],
    "afterheat_valve_pulse_high_percent": PULSE_DEFAULTS["high"],
    "afterheat_valve_pulse_period_s": PULSE_DEFAULTS["period_s"],
}
PULSE_KEYS = ("afterheat_valve_pulse_enabled", "afterheat_valve_pulse_low_percent",
              "afterheat_valve_pulse_high_percent", "afterheat_valve_pulse_period_s")
SETTING_KEYS = tuple(SETTING_DEFAULTS)

ERROR_WORDS = {"overtemp": "for varm", "overpower": "for høj effekt", "overvoltage": "for høj spænding",
               "undervoltage": "for lav spænding", "overcurrent": "for høj strøm", "cal_abort": "kalibrering afbrudt"}


def _air_high(y: float, other: object) -> float:
    """The warmer of the steering air and the other fresh after-coil reading (the air ceiling)."""
    value = num(other)
    return max(y, value) if value is not None and math.isfinite(y) else y


def _air_low(y: float, other: object) -> float:
    """The colder of the steering air and the other fresh after-coil reading (frost checks)."""
    value = num(other)
    return min(y, value) if value is not None and math.isfinite(y) else y


def _pct(value: float | None) -> str:
    return "–" if value is None else f"{danish(float(value), 1)} %"


@dataclass(frozen=True)
class ValveSettings:
    actuator: str = ACTUATOR_DEFAULT
    host: str = ""
    watchdog_s: int = 90
    renew_s: int = 20
    min_percent: float = 1.0
    max_percent: float = 100.0
    relay_min_w: float = 0.8
    ble: bool = False
    ble_mac: str = ""
    coil_c: float = 8.0
    pulse: bool = False
    pulse_low: int = PULSE_DEFAULTS["low"]
    pulse_high: int = PULSE_DEFAULTS["high"]
    pulse_period_s: int = PULSE_DEFAULTS["period_s"]

    @property
    def pulse_key(self) -> tuple[bool, int, int, int]:
        return self.pulse, self.pulse_low, self.pulse_high, self.pulse_period_s

    @classmethod
    def from_config(cls, data: dict) -> "ValveSettings":
        """The settings as stored (already cleaned by ControllerState); odd values fall back."""
        def number(key: str, default: float) -> float:
            value = num(data.get(key))
            return default if value is None else value

        actuator = data.get("afterheat_actuator")
        host = data.get("afterheat_shelly_host")
        mac = data.get("afterheat_shelly_ble_mac")
        watchdog = int(clamp(number("afterheat_shelly_watchdog_s", 90), 30, 300))
        low = clamp(number("afterheat_valve_min_percent", 1.0), 1.0, 30.0)
        high = clamp(number("afterheat_valve_max_percent", 100.0), 20.0, 100.0)
        if high < low + 5:
            low, high = 1.0, 100.0
        pulse_low = int(clamp(round(number("afterheat_valve_pulse_low_percent", PULSE_DEFAULTS["low"])), 1, 30))
        pulse_high = int(clamp(round(number("afterheat_valve_pulse_high_percent", PULSE_DEFAULTS["high"])), 2, 40))
        period = int(clamp(round(number("afterheat_valve_pulse_period_s", PULSE_DEFAULTS["period_s"])), 60, 300))
        pulse = data.get("afterheat_valve_pulse_enabled") is True and pulse_high >= pulse_low + 2
        return cls(
            actuator=actuator if actuator in ACTUATORS else ACTUATOR_DEFAULT,
            host=host.strip() if isinstance(host, str) else "",
            watchdog_s=watchdog,
            renew_s=int(clamp(number("afterheat_shelly_renew_s", 20), 5, max(5, watchdog // 3))),
            min_percent=low, max_percent=high,
            relay_min_w=clamp(number("afterheat_shelly_relay_min_w", 0.8), 0.0, 20.0),
            ble=data.get("afterheat_shelly_ble") is True and isinstance(mac, str) and bool(mac),
            ble_mac=mac if isinstance(mac, str) else "",
            coil_c=number("frost_lock_coil_c", 8.0),
            pulse=pulse, pulse_low=pulse_low, pulse_high=pulse_high, pulse_period_s=period)


# ------------------------------------------------------------------ helpers
def shadow_setpoint(level: int | None, b: float, raw: float | None, target: float, frost_lock: bool,
                    floor: float, min_level: int, prev: int | None) -> int | None:
    """The whole-degree HAC1 setpoint that keeps HAC1's own level next to the Shelly's opening ``b`` (%).

    HAC1 is not connected to the valve while the Shelly drives, but it keeps stepping its own level
    after its setpoint. Should the Pi die, HAC1 takes over from that level and that setpoint, so
    both stay close: the level near b/10 (rounded to the warm side), the setpoint within
    round(target) +-2 (never 10 or 35), at least ceil(floor) under the frost lock.
    """
    if raw is None:
        return prev
    if level is None:
        setpoint = math.floor(raw)
    else:
        want = int(clamp(math.ceil(b / 10.0 - 0.2), min_level, LEVEL_MAX))
        action = "up" if level < want else "down" if level > want + 1 else "hold"
        if prev is not None and hac1_action(prev, raw) == action:
            setpoint = prev
        else:
            setpoint = hac1_setpoint(action, raw)
            if setpoint is None:  # no whole degree holds: lean to the warm side
                setpoint = hac1_setpoint("up" if level <= want else "down", raw)
    centre = math.floor(float(target) + 0.5)
    setpoint = clamp(setpoint, centre - 2, centre + 2)
    if frost_lock:
        setpoint = max(setpoint, math.ceil(float(floor)))
    return int(clamp(setpoint, SETPOINT_MIN, SETPOINT_MAX))


def shelly_percent(link: dict, driving: bool, command: float | None) -> float | None:
    """The valve opening (%) when the Shelly is the one driving the valve right now, else None.

    The Shelly is driving when it is on and its relay has pulled. The opening is its read-back
    brightness when read after the last set, else the last brightness it accepted. While the Pi
    drives and nothing says the Shelly is off, the opening sent is used until it is confirmed.
    """
    is_on, relay_ok = link.get("is_on"), link.get("relay_ok")
    if is_on is True and relay_ok is not False:
        brightness = num(link.get("brightness"))
        if link.get("readback_after_set") and brightness is not None:
            return round(brightness, 1)
        sent = num(link.get("sent"))
        if sent is not None:
            return round(sent, 1)
    if driving and is_on is not False and relay_ok is not False and command is not None:
        return round(float(command), 1)
    return None


def output_step(link: dict) -> float:
    """The Shelly's resolution from the driver's report: WHOLE_STEP when it takes whole percent only."""
    return WHOLE_STEP if num(link.get("resolution")) == WHOLE_STEP else OUTPUT_STEP


def _on_grid(value: float, whole: bool) -> float:
    """The opening on the Shelly's grid: one decimal, or whole percent rounded half up."""
    return float(round_whole(value)) if whole else round(value, 1)


def _grid_limits(u_lo: float, u_hi: float, whole: bool) -> tuple[float, float]:
    """The lowest and highest opening on the grid inside the limits (never under OUTPUT_MIN_PERCENT)."""
    if whole:
        low = max(OUTPUT_MIN_PERCENT, float(math.ceil(u_lo - 1e-9)))
        return low, max(low, float(math.floor(u_hi + 1e-9)))
    low = max(OUTPUT_MIN_PERCENT, math.ceil(u_lo * 10 - 1e-9) / 10)
    return low, max(low, math.floor(u_hi * 10 + 1e-9) / 10)


def next_output(command: float, held: float, low: float, high: float, whole: bool = False) -> float:
    """The opening to send for the continuous ``command`` while ``held`` is in force: the command on
    the grid once it moved the hysteresis away (0.3 % in 0.1 %, WHOLE_HYSTERESIS in whole percent),
    else ``held``; a command at a limit is followed all the way (fully closed / the most allowed)."""
    hysteresis = WHOLE_HYSTERESIS if whole else OUTPUT_HYSTERESIS
    at_limit = command <= low + 1e-9 or command >= high - 1e-9
    b = _on_grid(command, whole) if at_limit or abs(command - held) >= hysteresis - 1e-9 else held
    return _on_grid(clamp(b, low, high), whole)


def hac1_percent(level: object, level_age: object) -> int | None:
    """HAC1's level as the valve opening (1 V = 10 %), None while unknown or older than STALE_S."""
    level, age = num(level), num(level_age)
    if level is None or age is None or not 0 <= age <= STALE_S:
        return None
    return int(clamp(round(level * 10), 0, 100))


def error_text(errors: object) -> str:
    """The Shelly's own error words in plain Danish."""
    if not isinstance(errors, (list, tuple)) or not errors:
        return ""
    return ", ".join(ERROR_WORDS.get(str(e), str(e)) for e in errors)


# ------------------------------------------------------------------ the law
class ValveLaw:
    """PI on a Smith predictor with the coil model's feed-forward; output in % (1..100, 0.1 steps).

    ``update`` takes the keywords of tests/afterheat_sim.run_direct plus the owner's settings and
    limits, and returns {output_percent, wanted_percent, override, why}. With ``learn`` (the
    simulator only) the law teaches its model itself; in the gateway the pilot feeds the shared
    model and the law only reads it.
    """

    def __init__(self, learn: bool = False, model: CoilModel | None = None) -> None:
        self.learn = learn
        self.model = model if model is not None else CoilModel()
        # How far the pulse's `low` was lowered because the valve did not close there (kept over a
        # reset; cleared by forget_pulse_low when the pulse settings change).
        self.pulse_low_drop = 0
        self.low_note: tuple[float, str, str] | None = None  # (since, override, text) of the last lowering
        self.reset()

    def reset(self) -> None:
        """The next update starts afresh (bumpless) from the start opening (``_start_opening``)."""
        self.started = False
        self.last_update: float | None = None
        self.u: float | None = None          # the continuous command (%)
        self.b: float | None = None          # the output in force (%)
        self.z_f = self.z_d = 0.0            # predictor: undelayed and delayed model response (K)
        self.y_f: float | None = None        # the smoothed air for the PI
        self.history: deque[tuple[float, float]] = deque()
        self.integral = 0.0
        self.kp: float | None = None
        self.limits = (OUTPUT_MIN_PERCENT, 100.0)
        self.start_source: str | None = None  # where this run started (START_SOURCES)
        self.goal: float | None = None       # the air target of the last update (°C) ...
        self.r: float | None = None          # ... and what the law aims at (goal + warm bias)
        self.hot = False                     # the air is clearly too warm (HOT_K above r) ...
        self.hot_since: float | None = None  # ... since when (it must hold HOT_HOLD_S first)
        # Pulses at the seat (``pulse=True``).
        self.pulsing = False
        self.p_start: float | None = None    # start of the current period
        self.p_on = 0.0                      # on-time of the current period (s)
        self.p_acc = 0.0                     # sigma-delta carry (s)
        self.p_duty = 0.0                    # the duty of the current period (0..1)
        self.b_law: float | None = None      # the PI's own output on its grid
        self.y_good: float | None = None     # the dip filter: the last air it accepted ...
        self.dip_since: float | None = None  # ... and since when a dip is held
        self.low_since: float | None = None  # at `low` with the air clearly warm since
        self.glitches = 0                    # dips held since the takeover
        self.pulse_low_eff: float | None = None
        self.pulse_high: float | None = None
        self.result: dict[str, object] = {"output_percent": None, "wanted_percent": None, "override": "none",
                                          "why": ""}

    # -------------------------------------------------------------- parts
    def _lift(self, model: CoilModel, percent: float) -> float:
        return interp(model.lift, percent / 10.0)

    def _percent(self, model: CoilModel, lift: float) -> float:
        return 10.0 * inverse(model.lift, max(0.0, lift))

    @staticmethod
    def _kp(gain: float, model: CoilModel) -> float:
        return clamp(gain, *KP_GAIN_RANGE) * model.tau_up / KP_TAU_REF_S

    def _delayed(self, now: float, dead: float) -> float:
        """The output that was in force ``dead`` seconds ago."""
        value = self.history[0][1]
        for when, output in self.history:
            if when > now - dead:
                break
            value = output
        while len(self.history) > 2 and self.history[1][0] < now - dead - 60.0:
            self.history.popleft()
        return value

    def update(self, *, now: float, air: float, output: float | None, target: float, fan: float | None = None,
               water: float | None = None, air_in: float | None = None, frost_lock: bool = False,
               frost_floor: float = 18.0, gain: float = PI_GAIN_DEFAULT,
               integral_minutes: float = PI_INTEGRAL_MINUTES_DEFAULT, warm_bias_k: float = WARM_BIAS_K,
               soft_floor_k: float = SOFT_FLOOR_DEFAULT_K, hard_floor_k: float = HARD_FLOOR_DEFAULT_K,
               min_percent: float = OUTPUT_MIN_PERCENT, max_percent: float = 100.0, coil_warm: bool = False,
               frost_guard: bool = False, no_raise: bool = False, model: CoilModel | None = None,
               trend: float | None = None, hac1_mean: float | None = None,
               step: float = OUTPUT_STEP, pulse: bool = False, pulse_low: float = PULSE_DEFAULTS["low"],
               pulse_high: float = PULSE_DEFAULTS["high"],
               pulse_period_s: float = PULSE_DEFAULTS["period_s"], air_high: float | None = None,
               air_low: float | None = None) -> dict[str, object]:
        """One look at the coil; ``output`` is the opening in force (%). The result holds the one to send.

        ``hac1_mean`` (the first update only): HAC1's mean opening while it drove the valve lately, a
        better start than its level now when the model is not trusted (see ``_start_opening``).
        ``step``: the Shelly's resolution, OUTPUT_STEP (0.1 %) or WHOLE_STEP (whole percent only).
        ``pulse``: pulses at the seat between ``pulse_low`` and ``pulse_high`` (whole %) every
        ``pulse_period_s`` (``_pulsed``); False is the law exactly as before.
        ``air_high`` / ``air_low`` (1.14.0-beta.13): the warmer / colder of the fresh after-coil readings
        (HAC1's T2AH and the own 1-Wire sensor). The air ceiling looks at the warmer, the frost raise at
        the colder, whichever reading ``air`` is; None: ``air`` alone.
        """
        args = dict(now=now, air=air, output=output, target=target, fan=fan, water=water, air_in=air_in,
                    frost_lock=frost_lock, frost_floor=frost_floor, gain=gain, integral_minutes=integral_minutes,
                    warm_bias_k=warm_bias_k, soft_floor_k=soft_floor_k, hard_floor_k=hard_floor_k,
                    min_percent=min_percent, max_percent=max_percent, coil_warm=coil_warm,
                    frost_guard=frost_guard, no_raise=no_raise, model=model, trend=trend, hac1_mean=hac1_mean,
                    step=step, air_high=air_high, air_low=air_low)
        if not pulse:
            if self.pulsing:
                self._pulse_stop()
            self.pulse_low_eff = self.pulse_high = None
            return self._law(**args)
        return self._pulsed(args, float(pulse_low), float(pulse_high), float(pulse_period_s))

    # ------------------------------------------------------ pulses at the seat
    def forget_pulse_low(self) -> None:
        """Forget that `low` was lowered (the owner changed the pulse settings)."""
        self.pulse_low_drop = 0
        self.low_since = None
        self.low_note = None

    def _pulse_stop(self) -> None:
        self.pulsing = False
        self.p_start = None
        self.p_acc = 0.0
        self.p_on = 0.0

    def _dip_filter(self, now: float, y: float, frost_lock: bool) -> float:
        """A fall of more than GLITCH_DROP_K in one look is held at the last good air for up to
        GLITCH_HOLD_S (the T2AH's short downward glitches); rises pass at once. Off under the frost lock."""
        if (not frost_lock and self.y_good is not None and y < self.y_good - GLITCH_DROP_K):
            if self.dip_since is None:
                self.dip_since = now
                self.glitches += 1
            if now - self.dip_since < GLITCH_HOLD_S:
                return self.y_good
        self.dip_since = None
        self.y_good = y
        return y

    def _pulsed(self, args: dict, low: float, high: float, period: float) -> dict[str, object]:
        """The law with pulses at the seat (1.14.0-beta.11): the PI runs as always on the continuous
        opening u; while u is between `low` and `high` and nothing else rules (frost, the ceiling, the
        summer lock, a minimum above `low`) the valve gets `high` for the duty (u - low) / (high - low)
        of each period and `low` the rest."""
        now = float(args["now"])
        y = float(args["air"])
        if math.isfinite(y):
            y = args["air"] = self._dip_filter(now, y, bool(args["frost_lock"]))
        low_eff = max(OUTPUT_MIN_PERCENT, low - self.pulse_low_drop)
        self.pulse_low_eff, self.pulse_high = low_eff, high
        min_percent = float(args["min_percent"])
        cold_coil = bool(args["frost_lock"]) and not args["coil_warm"]
        u_lo_raw = max(clamp(min_percent, OUTPUT_MIN_PERCENT, 30.0), FROST_MIN_PERCENT if cold_coil else 0.0,
                       FROST_GUARD_PERCENT if args["frost_guard"] else 0.0)
        # Below `low` the valve is closed anyway: the floor keeps the PI out of that dead band. Not
        # under the summer lock or the air ceiling: those may close the valve further than `low`
        # (and must never open it, as a floor above the opening in force would).
        y_hi = _air_high(y, args.get("air_high"))
        if not args["no_raise"] and not (math.isfinite(y_hi) and y_hi >= AIR_STEER_DOWN_C):
            args["min_percent"] = max(min_percent, low_eff)
        # The PI sees its own state: the continuous opening and its own output, not the pulses.
        if self.started:
            if self.pulsing and self.u is not None:
                args["output"] = self.u
            if self.b_law is not None:
                self.b = self.b_law
        result = dict(self._law(**args))
        self.b_law = self.b
        override = result.get("override")
        zone = (self.started and self.u is not None and override in ("none", "low", "cold")
                and not args["no_raise"] and y_hi < AIR_STEER_DOWN_C
                and u_lo_raw <= low_eff + 1e-9 and high <= clamp(float(args["max_percent"]), 20.0, 100.0) + 1e-9
                and self.u < high and (self.pulsing or self.u > low_eff + 1e-6))
        if not zone:
            self._pulse_stop()
            result.update(pulse_active=False, pulse_duty=None)
        else:
            if not self.pulsing or self.p_start is None or now - self.p_start >= period - 1e-9:
                self.p_start = now if not self.pulsing or self.p_start is None else self.p_start + period
                if now - self.p_start >= period:  # a gap: start the clock afresh
                    self.p_start = now
                self.p_duty = clamp((self.u - low_eff) / (high - low_eff), 0.0, 1.0)
                self.p_acc = min(self.p_acc + self.p_duty * period, period)
                on = self.p_acc if self.p_acc >= PULSE_MIN_ON_S else 0.0
                if on > 0 and period - on < PULSE_MIN_OFF_S:
                    on = period
                self.p_on = on
                self.p_acc = max(-period, self.p_acc - on)
            self.pulsing = True
            if self.hot:  # clearly too warm: no more heat this period, and none owed to the next
                self.p_on = min(self.p_on, now - self.p_start)
                self.p_acc = min(self.p_acc, 0.0)
                self.p_duty = 0.0
            out = high if now - self.p_start < self.p_on else low_eff
            self.b = out
            where = f"luft {danish(y)} °C, mål {danish(self.goal)} °C"
            every = (f"hvert {period / 60:g}. minut" if period % 60 == 0 and period > 60 else
                     "hvert minut" if period == 60 else f"hvert {period:.0f}. sekund")
            why = (f"Luften er for varm: holder ventilen lukket ({low_eff:g} %) · {where}" if self.hot else
                   f"Korte varmestød: {high:g} % i {self.p_on:.0f} sek. {every} · {where}" if self.p_on > 0
                   else f"Holder ventilen lukket ({low_eff:g} %) · {where}")
            result.update(output_percent=out, override="pulse", why=why, pulse_active=True,
                          pulse_duty=round(100.0 * self.p_duty, 1))
        self._check_low(now, float(result["output_percent"]), low, low_eff, args["air_in"], str(result["override"]),
                        result)
        result.update(pulse_low_percent=self.pulse_low_eff, pulse_high_percent=high,
                      pulse_low_lowered=self.pulse_low_drop, continuous_percent=(
                          round(self.u, 2) if self.u is not None else result.get("continuous_percent")))
        return result

    def _check_low(self, now: float, sent: float, low: float, low_eff: float, air_in: object, override: str,
                   result: dict) -> None:
        """The valve sits at `low` for PULSE_LOW_CHECK_S and the air stays clearly warm (more than the
        leak can give): the valve does not close there, so `low` goes 1 % down (at most PULSE_LOW_MAX_DROP)."""
        before = num(air_in)
        at_low = self.started and abs(sent - low_eff) < 1e-6
        warm = (before is not None and self.y_f is not None and self.r is not None
                and self.y_f > self.r + PULSE_LOW_WARM_K and self.y_f > before + PULSE_LOW_OVER_BEFORE_K)
        if at_low and warm:
            if self.low_since is None:
                self.low_since = now
            elif now - self.low_since >= PULSE_LOW_CHECK_S - 1e-9 and self.pulse_low_drop < PULSE_LOW_MAX_DROP:
                self.pulse_low_drop += 1
                self.low_since = now
                new = max(OUTPUT_MIN_PERCENT, low - self.pulse_low_drop)
                text = f"Ventilen lukkede ikke helt ved {low_eff:g} %: lukker nu ved {new:g} %"
                self.low_note = (now, override, text)
                self.pulse_low_eff = new
                LOG.warning("Afterheat valve: the air stays warm at %.0f %%; the pulses now close at %.0f %%",
                            low_eff, new)
        else:
            self.low_since = None
        if self.low_note is not None:
            since, seen, text = self.low_note
            if seen != override or now - since > PULSE_LOW_NOTE_S:
                self.low_note = None
            else:
                result["why"] = text

    def _law(self, *, now: float, air: float, output: float | None, target: float, fan: float | None,
             water: float | None, air_in: float | None, frost_lock: bool, frost_floor: float, gain: float,
             integral_minutes: float, warm_bias_k: float, soft_floor_k: float, hard_floor_k: float,
             min_percent: float, max_percent: float, coil_warm: bool, frost_guard: bool, no_raise: bool,
             model: CoilModel | None, trend: float | None, hac1_mean: float | None,
             step: float, air_high: float | None = None, air_low: float | None = None) -> dict[str, object]:
        """The PI law (unchanged by the pulses): see ``update``."""
        del trend  # same keywords as DirectValveController.update
        model = model if model is not None else self.model
        y = float(air)
        if not math.isfinite(y) or num(target) is None:
            raise ValueError("ingen gyldig lufttemperatur eller mål")
        # The safety limits on the air: the warmer reading for the ceiling, the colder for frost.
        y_hi, y_lo = _air_high(y, air_high), _air_low(y, air_low)
        u_in = num(output)
        if self.learn and u_in is not None:
            model.observe(now, y, u_in / 10.0, fan, water, air_in)
        if self.started and self.last_update is not None and 0 <= now - self.last_update < UPDATE_S - 1e-6:
            return self.result
        dt = 0.0 if self.last_update is None else clamp(now - self.last_update, 0.0, DT_MAX_S)
        self.last_update = now

        scale = model.scale(fan, water, air_in)
        base = model.base(air_in)
        cold_coil = frost_lock and not coil_warm
        goal = float(target)
        if cold_coil:
            goal = max(goal, math.ceil(float(frost_floor)) + FROST_TARGET_MARGIN_K)
        goal = min(goal, AIR_TARGET_MAX_C)
        r = goal + clamp(float(warm_bias_k), 0.0, 1.0)
        self.goal, self.r = goal, r
        u_lo = max(clamp(float(min_percent), OUTPUT_MIN_PERCENT, 30.0),
                   FROST_MIN_PERCENT if cold_coil else 0.0, FROST_GUARD_PERCENT if frost_guard else 0.0)
        u_hi = max(u_lo, clamp(float(max_percent), 20.0, 100.0))
        kp = self._kp(float(gain), model)
        ti = 60.0 * clamp(float(integral_minutes), *TI_MINUTES_RANGE)

        whole = float(step) >= WHOLE_STEP - 1e-9
        if not self.started:
            return self._start(now, y, u_in, r, base, scale, kp, u_lo, u_hi, model, hac1_mean, no_raise, whole,
                               y_high=y_hi)

        u0 = u_in if u_in is not None else self.b
        u_prev = self.u if self.u is not None else u0
        b_prev = self.b if self.b is not None else u0
        # 4. Smith predictor: the model's lag without and with the dead time, in kelvin.
        steady_f = scale * self._lift(model, u0)
        tau = model.tau_up if steady_f > self.z_f else model.tau_down
        self.z_f += (steady_f - self.z_f) * (1 - math.exp(-dt / tau))
        self.history.append((now, u0))
        steady_d = scale * self._lift(model, self._delayed(now, model.dead))
        tau = model.tau_up if steady_d > self.z_d else model.tau_down
        self.z_d += (steady_d - self.z_d) * (1 - math.exp(-dt / tau))
        if self.y_f is None or abs(y - self.y_f) > Y_NOISE_K:
            self.y_f = y
        else:
            self.y_f += (1 - math.exp(-dt / Y_FILTER_S)) * (y - self.y_f)
        predicted = self.y_f + self.z_f - self.z_d
        # 5.-6. Error with the cold side weighted, and the gains.
        e = r - predicted
        e_w = COLD_WEIGHT * e if e > 0 else e
        if self.kp is not None and abs(kp - self.kp) > 1e-12:
            self.integral += (self.kp - kp) * e_w  # bumpless gain change
        self.kp = kp
        # 7. Feed-forward + PI in kelvin of lift, linearised through the model's lift table.
        v = (r - base) + kp * e_w + self.integral
        wanted = clamp(self._percent(model, v / scale), 0.0, 100.0)
        # 8. Limits: summer lock and the air ceiling never open further than now.
        override = "none"
        if no_raise:
            capped = min(u_hi, max(u0, u_lo))
            if wanted > capped + 1e-9:
                override = "summer"
            u_hi = capped
        if y_hi >= AIR_STEER_DOWN_C:
            u_hi = min(u_hi, max(u0, u_lo))
            override = "ceiling"
        # 9. Too cold now (or soon): never close.
        cold = y < goal - float(soft_floor_k) or predicted < goal - float(hard_floor_k)
        u_c = max(wanted, u_prev) if cold else wanted
        # 9b. Clearly too warm now and as predicted (live 2026-12-10: after a cold start the air ran
        # 6.5 K past the goal while the valve closed at the normal pace): close as fast as it opens when cold.
        hot_now = not cold and self.y_f > r + HOT_K and predicted > r + HOT_K
        if not hot_now:
            self.hot_since = None
        elif self.hot_since is None:
            self.hot_since = now
        hot = hot_now and now - self.hot_since >= HOT_HOLD_S - 1e-9
        self.hot = hot
        # 10. Slew: the air moves at most so fast, the valve at most so far.
        rate = (SLEW_COLD_K_PER_MIN if cold and u_c > u_prev else
                SLEW_HOT_K_PER_MIN if hot and u_c < u_prev else SLEW_K_PER_MIN)
        step_k = rate * dt / 60.0 / scale
        lift_prev = self._lift(model, u_prev)
        low_u = min(u_prev, self._percent(model, lift_prev - step_k))
        high_u = max(u_prev, self._percent(model, lift_prev + step_k))
        move = SLEW_PERCENT_PER_MIN * dt / 60.0
        u_s = clamp(u_c, max(low_u, u_prev - move), min(high_u, u_prev + move))
        if y_hi >= AIR_MAX_C:
            u_s = min(u_s, u_prev - CEILING_STEP_PERCENT)
        u_star = clamp(u_s, u_lo, u_hi)
        if not math.isfinite(u_star) or not math.isfinite(v):
            raise ValueError("ventilstyringen regnede et ugyldigt tal")
        # 11. Anti-windup: no integration against a limit, nor towards cold while cold.
        up_blocked = u_c > u_star + 1e-9 or u_star >= u_hi - 1e-9
        down_blocked = u_c < u_star - 1e-9 or u_star <= u_lo + 1e-9
        if not ((e_w > 0 and up_blocked) or (e_w < 0 and down_blocked) or (cold and e_w < 0)):
            self.integral += kp * e_w * dt / ti
        if hot and self.integral > 0:  # windup from a cold start fades instead of holding the valve open;
            # not cut to 0 at once, or the air dips well below the goal afterwards (review of beta.17)
            self.integral *= math.exp(-dt / HOT_BLEED_S)
        self._clamp_integral(model, scale, r, base, u_lo, u_hi)
        # 12. 0.1 % output (whole percent when the Shelly takes nothing else), changed only when the
        # wish moved the hysteresis away. The continuous command u stays as it is: only b is rounded.
        low_b, high_b = _grid_limits(u_lo, u_hi, whole)
        if whole:
            b_prev = _on_grid(b_prev, True)  # an opening from before the Shelly said "whole percent"
        b = next_output(u_star, b_prev, low_b, high_b, whole)
        # 13. Frost: the air is at the frost floor and will still be so (the predictor sees what is
        # already on its way through the dead time): open 2 % more this update, and the PI goes on
        # from the raised opening instead of steering it back down afterwards.
        frost_limit = math.ceil(float(frost_floor)) + FROST_RAISE_MARGIN_K
        # On the colder reading (the other after-coil sensor), its offset carried into the prediction.
        if cold_coil and y_lo < frost_limit and predicted + (y_lo - y) < frost_limit:
            b = round(min(high_b, max(b, b_prev + FROST_RAISE_PERCENT)), 1)
            override = "frost"
            self.integral = max(self.integral, scale * self._lift(model, b) - (r - base) - kp * e_w)
            self._clamp_integral(model, scale, r, base, u_lo, u_hi)
        self.u = max(u_star, b) if override == "frost" else u_star
        self.b = b
        self.limits = (u_lo, u_hi)
        if override == "none":
            override = ("cold" if cold and u_c > wanted + 1e-9 else
                        "low" if b <= low_b + 1e-9 and wanted < b else "high" if b >= high_b - 1e-9 and wanted > b
                        else "none")
        self.result = {"output_percent": b, "wanted_percent": round(wanted, 1), "override": override,
                       "why": self._why(override, b, b_prev, y, goal, u_lo, cold_coil, frost_guard, hot),
                       "continuous_percent": round(u_star, 2), "limits": (round(low_b, 1), round(high_b, 1))}
        return self.result

    @staticmethod
    def model_trust(model: CoilModel) -> tuple[bool, bool]:
        """(learned, trusted): the model has learned long enough to be used at all, and its
        minute-ahead predictions are good enough for its opening to start a takeover."""
        learned = model.learned_s >= START_MODEL_MINUTES * 60.0
        error = model.prediction_error()
        return learned, learned and error is not None and error <= START_MODEL_ERROR_K

    def _start_opening(self, model: CoilModel, u_in: float | None, r: float, base: float, scale: float,
                       hac1_mean: float | None) -> tuple[float | None, str]:
        """Where a takeover starts (%) and why: the model's steady opening for the control target
        when it is trusted; else HAC1's mean opening while it drove lately; else the model's opening
        anyway once it has learned; else HAC1's level now."""
        learned, trusted = self.model_trust(model)
        u_model = self._percent(model, max(0.0, r - base) / scale) if learned else None
        if u_model is not None and not math.isfinite(u_model):
            u_model = None
        mean = num(hac1_mean)
        if u_model is not None and trusted:
            return u_model, "model"
        if mean is not None:
            return mean, "hac1_avg"
        if u_model is not None:
            return u_model, "model"
        return u_in, "hac1_level"

    def _start(self, now: float, y: float, u_in: float | None, r: float, base: float, scale: float, kp: float,
               u_lo: float, u_hi: float, model: CoilModel, hac1_mean: float | None = None,
               no_raise: bool = False, whole: bool = False, y_high: float | None = None) -> dict[str, object]:
        """Bumpless: from the start opening, the predictor settled on it, the integral matching it."""
        low_b, high_b = _grid_limits(u_lo, u_hi, whole)
        u0, source = self._start_opening(model, u_in, r, base, scale, hac1_mean)
        if u_in is not None and u0 is not None and (no_raise or _air_high(y, y_high) >= AIR_STEER_DOWN_C) and u_in < u0:
            u0, source = u_in, "hac1_level"  # the summer lock and the air ceiling: never more open than HAC1 had it
        u0 = _on_grid(clamp(u0 if u0 is not None else low_b, low_b, high_b), whole)
        self.z_f = self.z_d = scale * self._lift(model, u0)
        self.history = deque([(now, u0)])
        self.y_f = y
        e = r - y
        e_w = COLD_WEIGHT * e if e > 0 else e
        self.kp = kp
        self.integral = scale * self._lift(model, u0) - (r - base) - kp * e_w
        self._clamp_integral(model, scale, r, base, u_lo, u_hi)
        self.u = self.b = u0
        self.limits = (u_lo, u_hi)
        self.started = True
        self.start_source = source
        self.result = {"output_percent": u0, "wanted_percent": u0, "override": "start",
                       "why": f"Overtager fra HAC1 ved {_pct(u0)} ({START_WORDS[source]})", "continuous_percent": u0,
                       "limits": (round(low_b, 1), round(high_b, 1)), "start_source": source}
        return self.result

    def _clamp_integral(self, model: CoilModel, scale: float, r: float, base: float, u_lo: float,
                        u_hi: float) -> None:
        low = scale * self._lift(model, u_lo) - (r - base) - 1.0
        high = scale * self._lift(model, u_hi) - (r - base) + 1.0
        self.integral = clamp(self.integral, low, high)

    @staticmethod
    def _why(override: str, b: float, b_prev: float, y: float, goal: float, u_lo: float, cold_coil: bool,
             frost_guard: bool, hot: bool = False) -> str:
        where = f"luft {danish(y)} °C, mål {danish(goal)} °C"
        if override == "frost":
            return f"Frostsikring: luften er for kold, åbner til {_pct(b)}"
        if override == "ceiling":
            return f"Luften er over {danish(AIR_STEER_DOWN_C, 0)} °C: åbner ikke mere · {where}"
        if override == "summer":
            return f"Sommerspærre: åbner ikke mere · {where}"
        if override == "cold":
            return f"Luften er for kold: åbner hurtigere · {where}"
        if override == "low" and frost_guard and u_lo >= FROST_GUARD_PERCENT:
            return f"Frostføleren er kølig: mindst {_pct(u_lo)} åben · {where}"
        if override == "low" and cold_coil and u_lo >= FROST_MIN_PERCENT:
            return f"Frostsikring: mindst {_pct(u_lo)} åben · {where}"
        if override == "low":
            return f"Ventilen står på det mindste · {where}"
        if override == "high":
            return f"Ventilen står på det højeste · {where}"
        if b > b_prev:
            return f"Åbner lidt mere · {where}"
        if hot and b <= b_prev:
            return f"Luften er for varm: lukker hurtigere · {where}"
        if b < b_prev:
            return f"Lukker lidt · {where}"
        return f"Holder ventilen · {where}"


# ------------------------------------------------------------ the supervisor
class ValveSupervisor:
    """Decides whether the Shelly drives the valve, runs the law and keeps HAC1's shadow setpoint."""

    def __init__(self) -> None:
        self.law = ValveLaw()
        self.state = STATE_HAC1
        self.command: float | None = None
        self.shadow: int | None = None
        self.reason = "HAC1 styrer ventilen (valgt)"
        self.handback_reason: str | None = None
        self.handback_at: float | None = None
        self.retry_at: float | None = None
        self.started_at: float | None = None
        self.start_output = 0.0
        self.start_mean: float | None = None
        # HAC1's opening while it really drove the valve: (from, to, %) spans and the last look (clock, %).
        self.hac1_spans: deque[tuple[float, float, float]] = deque()
        self.hac1_last: tuple[float, float] | None = None
        # Each takeover is a new session; the driver reports its counters per session.
        self.session = 0
        self.host = ""
        self.faults: deque[float] = deque()
        self.frost_hold_until: float | None = None
        self.cold_hold_until: float | None = None
        self.saves_seen: int | None = None
        self.watchdog_s = SETTING_DEFAULTS["afterheat_shelly_watchdog_s"]
        self.renew_s = SETTING_DEFAULTS["afterheat_shelly_renew_s"]
        self.settings = ValveSettings()
        self.pulse_key: tuple[bool, int, int, int] | None = None  # the pulse settings last seen
        # (wall time, old state, new state, reason) for the change log; drained by the runtime.
        self.events: list[tuple[float, str, str, str]] = []
        self.last_result: dict[str, object] = {}
        self.status: dict[str, object] = self._status({}, None, None)

    @property
    def driving(self) -> bool:
        return self.state in DRIVING_STATES

    # ---------------------------------------------------------------- rules
    def _blocker(self, inp: PilotInputs, s: ValveSettings, frost: float | None, clock: float) -> str | None:
        """Rows 1-8: why the Shelly must not drive right now (HAC1 drives), or None."""
        if s.actuator != "shelly" or not s.host or inp.mode != "pi":
            return "HAC1 styrer ventilen (valgt)"
        if not inp.afterheat_on or inp.target is None:
            return "HAC1 styrer ventilen (eftervarmen er slukket)"
        if inp.override:
            return "HAC1 styrer ventilen (forsøg i gang)"
        if inp.fans_stopped:
            return "HAC1 styrer ventilen (anlægget er slukket)"
        if inp.cool_boost:
            return "Køl: HAC1 lukker ventilen"
        if inp.free_cooling:
            return "Frikøling: HAC1 styrer ventilen"
        if not inp.master:
            return "Pi er ikke master"
        if not AfterheatPilot._fresh(inp.level, inp.level_age) or not AfterheatPilot._fresh(inp.t2ah, inp.t2ah_age):
            return "Forældet måling"
        if self.frost_hold_until is not None:
            if clock >= self.frost_hold_until and frost is not None and frost >= s.coil_c + FROST_GUARD_K:
                self.frost_hold_until = None
            else:
                return "Frostføleren er kold – HAC1 tager over"
        if inp.frost_lock and frost is None:
            return "Frostføleren svarer ikke"
        if self.cold_hold_until is not None:
            if clock >= self.cold_hold_until:
                self.cold_hold_until = None
            else:
                return "For kold luft efter varmefladen"
        return None

    def _fault(self, link: dict, s: ValveSettings, clock: float, wall: float) -> str | None:
        """Rows 9-11 and the relay check, judged on the driver's report for this session."""
        if int(num(link.get("failures")) or 0) >= FAILED_PASSES:
            return "Shellyen svarer ikke"
        if link.get("host") not in (None, s.host):
            return None  # the driver has not caught up with a new address yet
        if link.get("session") == self.session:
            errors = error_text(link.get("errors"))
            if errors:
                return f"Shellyen melder fejl: {errors}"
            if int(num(link.get("mismatches")) or 0) >= MISMATCH_LIMIT:
                return "Shellyen gør ikke, som den får besked på"
            if s.relay_min_w > 0 and int(num(link.get("relay_low")) or 0) >= RELAY_LOW_LIMIT:
                return "Relæet trækker ikke – HAC1 styrer"
            if self.state == STATE_STARTING and int(num(link.get("ok_readbacks")) or 0) > 0:
                self._set_state(STATE_SHELLY, "Shellyen styrer ventilen", wall)
        if self.state == STATE_STARTING and self.started_at is not None and clock - self.started_at > START_TIMEOUT_S:
            # One low readback is all a start gets in time (the next comes with the renewal).
            if (s.relay_min_w > 0 and link.get("session") == self.session
                    and (link.get("relay_ok") is False or int(num(link.get("relay_low")) or 0) >= 1)):
                return "Relæet trækker ikke – HAC1 styrer"
            return "Shellyen gør ikke, som den får besked på"
        return None

    @staticmethod
    def _not_ready(link: dict, s: ValveSettings) -> str | None:
        """Why the Shelly cannot take over yet (no count towards the latch), or None."""
        if link.get("host") != s.host or link.get("online") is None:
            return "Venter på svar fra Shellyen"
        if link.get("online") is not True:
            return "Shellyen svarer ikke"
        errors = error_text(link.get("errors"))
        if errors:
            return f"Shellyen melder fejl: {errors}"
        return None

    # ---------------------------------------------------------- transitions
    def _set_state(self, state: str, reason: str, wall: float | None = None) -> None:
        if state != self.state:
            self.events.append((wall if wall is not None else 0.0, self.state, state, reason))
            del self.events[:-20]
            self.state = state

    def _handback(self, reason: str, clock: float, wall: float, fault: bool) -> None:
        old = self.state
        self.handback_reason, self.handback_at = reason, wall
        self.command, self.shadow = None, None
        self.law.reset()
        if fault:
            self.faults.append(clock)
            while self.faults and clock - self.faults[0] > LATCH_WINDOW_S:
                self.faults.popleft()
            if len(self.faults) >= LATCH_FAULTS:
                self.retry_at = None
                self._set_state(STATE_LATCHED, f"{reason} · slået fra til næste gem", wall)
            else:
                self.retry_at = clock + FAULT_COOLDOWN_S
                self._set_state(STATE_COOLDOWN, reason, wall)
        else:
            self.retry_at = None
            self._set_state(STATE_HAC1, reason, wall)
        LOG.warning("Afterheat valve: %s -> %s (%s)", old, self.state, reason)

    def _start(self, inp: PilotInputs, s: ValveSettings, clock: float, wall: float) -> None:
        self.law.reset()
        self.started_at = clock
        self.session += 1
        self.host = s.host
        self.shadow = None
        self.start_output = 10.0 * float(int(num(inp.level) or 0))
        self.start_mean = self.hac1_mean(clock)
        self._set_state(STATE_STARTING, "Shellyen tager over", wall)
        LOG.warning("Afterheat valve: the Shelly takes over from HAC1 level %s (HAC1 mean %s %%)", inp.level,
                    "-" if self.start_mean is None else f"{self.start_mean:.1f}")

    # ------------------------------------------------------- HAC1's opening
    def _note_hac1(self, inp: PilotInputs, link: dict, clock: float) -> None:
        """Keep HAC1's opening (level x 10) for the spans it really drove the valve: not while the
        Pi drives, nor while the Shelly is on with its relay pulled (also when driven from outside).
        Only while HAC1 regulates the afterheat itself: not while it is off, under Køl or free cooling
        (HAC1 closes the valve), with the fans stopped or during a test (a forced setpoint)."""
        percent = hac1_percent(inp.level, inp.level_age)
        shelly_on = link.get("is_on") is True and link.get("relay_ok") is not False
        regulating = (inp.afterheat_on and inp.target is not None and not inp.override and not inp.fans_stopped
                      and not inp.cool_boost and not inp.free_cooling)
        drives = regulating and not self.driving and percent is not None and not shelly_on
        last, self.hac1_last = self.hac1_last, ((clock, float(percent)) if drives else None)
        if drives and last is not None and 0.0 < clock - last[0] <= HAC1_GAP_S:
            self.hac1_spans.append((last[0], clock, last[1]))  # the level seen held until this look
        while self.hac1_spans and self.hac1_spans[0][1] <= clock - HAC1_MEAN_S:
            self.hac1_spans.popleft()

    def hac1_mean(self, clock: float) -> float | None:
        """HAC1's time-weighted mean opening (%) over the last HAC1_MEAN_S while it drove the valve,
        None with less than HAC1_MEAN_MIN_S of it."""
        since = clock - HAC1_MEAN_S
        total = weighted = 0.0
        for begin, end, percent in self.hac1_spans:
            span = min(end, clock) - max(begin, since)
            if span > 0:
                total += span
                weighted += span * percent
        return weighted / total if total >= HAC1_MEAN_MIN_S else None

    # --------------------------------------------------------------- update
    def update(self, inp: PilotInputs, cfg: dict, link: dict | None, model: CoilModel, *,
               tolerance: dict | None = None, clock: float | None = None, saves: int = 0) -> dict[str, object]:
        """One look: the state, the opening to send (``command``), HAC1's setpoint (``shadow``), the status."""
        clock = inp.now if clock is None else clock
        wall = inp.now
        link = dict(link or {})
        s = self.settings = ValveSettings.from_config(cfg)
        if self.pulse_key is not None and s.pulse_key != self.pulse_key:
            self.law.forget_pulse_low()  # new pulse settings: start again from the owner's `low`
        self.pulse_key = s.pulse_key
        tolerance = tolerance or {}
        self._note_hac1(inp, link, clock)  # who drove since the last look (before any change of state)
        if self.saves_seen is None:
            self.saves_seen = saves
        elif saves != self.saves_seen:
            self.saves_seen = saves
            self.faults.clear()
            if self.state == STATE_LATCHED:
                self._set_state(STATE_HAC1, "Indstillingerne er gemt igen", wall)
        fresh_air = AfterheatPilot._fresh(inp.t2ah, inp.t2ah_age)
        raw = AfterheatPilot._raw(inp) if fresh_air else None
        frost = num(inp.frost_sensor)
        coil_warm = AfterheatPilot.coil_warm(inp)
        # Rows 6 and 8 hold HAC1 for a while after their condition (refreshed while it lasts).
        if frost is not None and frost <= s.coil_c:
            self.frost_hold_until = clock + FROST_HOLD_S
        # The colder of the after-coil readings (the own 1-Wire sensor may steer): frost is never hidden.
        cold_air = _air_low(raw, num(inp.air_low)) if raw is not None else None
        if (inp.frost_lock and not coil_warm and cold_air is not None
                and cold_air < float(inp.frost_floor) - COLD_AIR_BELOW_FLOOR_K):
            self.cold_hold_until = clock + FROST_HOLD_S
        block = self._blocker(inp, s, frost, clock)
        if self.driving:
            fault = self._fault(link, s, clock, wall)
            if fault is not None:
                self._handback(fault, clock, wall, fault=True)
            elif block is not None:
                self._handback(block, clock, wall, fault=False)
            elif s.host != self.host:
                self._handback("Shellyens adresse er ændret", clock, wall, fault=False)
        if self.state == STATE_COOLDOWN and self.retry_at is not None and clock >= self.retry_at:
            self.retry_at = None
            self._set_state(STATE_HAC1, "Pausen er forbi", wall)
        waiting = None
        if self.state == STATE_HAC1 and block is None:
            waiting = self._not_ready(link, s)
            if waiting is None:
                self._start(inp, s, clock, wall)
        # The Shelly's own timer: shorter under the frost lock, renewed well inside it.
        self.watchdog_s = min(s.watchdog_s, FROST_WATCHDOG_MAX_S) if inp.frost_lock else s.watchdog_s
        self.renew_s = max(1, min(s.renew_s, self.watchdog_s // 3))
        result = None
        if self.driving:
            try:
                result = self._drive(inp, s, raw, coil_warm, frost, model, tolerance, output_step(link))
            except Exception as error:  # noqa: BLE001 - a fault in the law hands back, never leaves the valve unsteered
                LOG.exception("Afterheat valve law failed: %s", error)
                self._handback("Fejl i ventilstyringen", clock, wall, fault=True)
                result = None
        if self.driving and result is not None:
            self.command = float(result["output_percent"])
            min_level = AfterheatPilot.frost_min_level(inp)
            level = int(inp.level) if AfterheatPilot._fresh(inp.level, inp.level_age) else None
            # HAC1 is kept next to the equivalent opening, not the pulses.
            opening = self.equivalent_percent() if self.law.pulsing else None
            self.shadow = shadow_setpoint(level, self.command if opening is None else opening, raw,
                                          float(inp.target), inp.frost_lock,
                                          float(inp.frost_floor), min_level, self.shadow)
            self.reason = str(result.get("why") or "Pi'en styrer ventilen")
        else:
            self.command, self.shadow = None, None
            self.reason = self._idle_reason(block, waiting, clock)
        self.last_result = result or {}
        self.status = self._status(link, inp, clock)
        return self.status

    def _drive(self, inp: PilotInputs, s: ValveSettings, raw: float | None, coil_warm: bool, frost: float | None,
               model: CoilModel, tolerance: dict, step: float = OUTPUT_STEP) -> dict[str, object]:
        if raw is None:
            raise ValueError("ingen frisk lufttemperatur")
        no_raise = not inp.frost_lock and (
            (num(inp.outdoor) is not None and float(inp.outdoor) >= SUMMER_OUTDOOR_C)
            or (num(inp.extract) is not None and float(inp.extract) >= SUMMER_EXTRACT_C))
        starting = not self.law.started
        output = self.start_output if starting else self.law.b
        result = self.law.update(
            now=inp.now, air=raw, output=output, target=float(inp.target), fan=inp.fan_supply,
            water=num(inp.water_flow), air_in=num(inp.before_heater), frost_lock=inp.frost_lock,
            frost_floor=float(inp.frost_floor), gain=float(inp.gain), integral_minutes=float(inp.integral_minutes),
            warm_bias_k=float(tolerance.get("warm_bias_k", WARM_BIAS_K)),
            soft_floor_k=float(tolerance.get("soft_floor_k", SOFT_FLOOR_DEFAULT_K)),
            hard_floor_k=float(tolerance.get("hard_floor_k", HARD_FLOOR_DEFAULT_K)),
            min_percent=s.min_percent, max_percent=s.max_percent, coil_warm=coil_warm,
            frost_guard=frost is not None and frost <= s.coil_c + FROST_GUARD_K, no_raise=no_raise, model=model,
            hac1_mean=self.start_mean if starting else None, step=step, pulse=s.pulse, pulse_low=s.pulse_low,
            pulse_high=s.pulse_high, pulse_period_s=s.pulse_period_s,
            air_high=num(inp.air_high), air_low=num(inp.air_low))
        output = num(result.get("output_percent"))
        if output is None or not OUTPUT_MIN_PERCENT <= output <= 100.0:
            raise ValueError(f"ugyldig åbning {result.get('output_percent')!r}")
        if starting:
            LOG.warning("Afterheat valve: starts at %.1f %% (%s)", output, self.law.start_source)
        return result

    def _idle_reason(self, block: str | None, waiting: str | None, clock: float) -> str:
        if self.state == STATE_LATCHED:
            return f"Slået fra til næste gem: {self.handback_reason or 'for mange fejl'}"
        if block is not None:
            return block
        if self.state == STATE_COOLDOWN and self.retry_at is not None:
            left = max(1, math.ceil((self.retry_at - clock) / 60))
            return f"{self.handback_reason} · HAC1 styrer {left} min endnu"
        return waiting or "HAC1 styrer ventilen"

    def retry_seconds(self, clock: float) -> int | None:
        """Seconds until the Shelly may take over again (cooldown or a frost hold), None when not waiting."""
        until = [t for t in (self.retry_at if self.state == STATE_COOLDOWN else None,
                             self.frost_hold_until, self.cold_hold_until) if t is not None and t > clock]
        if not until:
            return None
        return max(0, int(math.ceil(max(until) - clock)))

    def equivalent_percent(self) -> float | None:
        """The law's continuous opening u (%), one decimal, while the Shelly drives."""
        return round(float(self.law.u), 1) if self.driving and self.law.u is not None else None

    def model_percent(self, link: dict | None) -> float | None:
        """The opening to teach the coil model while the Shelly drives it (None: HAC1's level). While
        the valve pulses at its seat this is the equivalent opening u, as the law's predictor sees it
        (at both ends u is the real opening: `low` closed, `high` all the time)."""
        if self.driving and self.law.pulsing and self.law.u is not None:
            return self.equivalent_percent()
        return shelly_percent(dict(link or {}), self.driving, self.command)

    def _status(self, link: dict, inp: PilotInputs | None, clock: float | None) -> dict[str, object]:
        s = self.settings
        hac1 = hac1_percent(inp.level, inp.level_age) if inp is not None else None
        shelly = shelly_percent(link, self.driving, self.command)
        result = self.last_result if self.driving else {}
        limits = result.get("limits") if isinstance(result.get("limits"), tuple) else (None, None)
        has_host = bool(link.get("host"))
        last_ok = num(link.get("last_ok_age"))
        pulse = self.driving and s.pulse
        duty = num(result.get("pulse_duty")) if pulse else None
        return {
            "afterheat_actuator": s.actuator,
            "afterheat_valve_state": self.state,
            "afterheat_valve_active": self.driving,
            # The valve's real opening: the Shelly's while it drives (0.1 % or 1 %), else HAC1's level x 10.
            "afterheat_valve_percent": shelly if shelly is not None else hac1,
            "afterheat_valve_wanted": result.get("wanted_percent"),
            "afterheat_valve_command": self.command if self.driving else None,
            "afterheat_valve_low_percent": limits[0],
            "afterheat_valve_high_percent": limits[1],
            "afterheat_valve_reason": self.reason,
            "afterheat_valve_handback_reason": self.handback_reason,
            "afterheat_valve_handback_at": self.handback_at,
            "afterheat_valve_retry_seconds": self.retry_seconds(clock) if clock is not None else None,
            "afterheat_valve_shadow_setpoint": self.shadow if self.driving else None,
            # Where this takeover started: "model", "hac1_avg" or "hac1_level" (START_SOURCES).
            "afterheat_valve_start_source": self.law.start_source if self.driving else None,
            # Pulses at the seat (1.14.0-beta.11): on/off, the duty (%) of this period, the levels in
            # force (`low` after any lowering), how often `low` was lowered, the equivalent opening u.
            "afterheat_valve_pulse_active": (result.get("pulse_active") is True) if self.driving else None,
            "afterheat_valve_pulse_duty": duty if pulse and result.get("pulse_active") is True else None,
            "afterheat_valve_pulse_low_percent": (num(result.get("pulse_low_percent")) if pulse else None),
            "afterheat_valve_pulse_high_percent": (num(result.get("pulse_high_percent")) if pulse else None),
            "afterheat_valve_pulse_low_lowered": self.law.pulse_low_drop if pulse else None,
            "afterheat_valve_equivalent_percent": self.equivalent_percent(),
            "afterheat_valve_air_glitches": self.law.glitches if pulse else None,
            "afterheat_valve_relay_ok": link.get("relay_ok") if has_host else None,
            "afterheat_shelly_online": link.get("online") if has_host else None,
            "afterheat_shelly_output": link.get("output") if has_host else None,
            "afterheat_shelly_brightness": (round(num(link.get("brightness")), 1)
                                            if has_host and num(link.get("brightness")) is not None else None),
            "afterheat_shelly_temperature": num(link.get("temperature")) if has_host else None,
            "afterheat_shelly_power_w": num(link.get("apower")) if has_host else None,
            "afterheat_shelly_error": (link.get("error") or error_text(link.get("errors")) or None) if has_host else None,
            "afterheat_shelly_last_ok_seconds": int(round(last_ok)) if has_host and last_ok is not None else None,
            "afterheat_shelly_channel": link.get("channel") if has_host else None,
            # 0.1 (firmware 1.x) or 1 (a firmware that takes whole percent only), learnt by the driver.
            "afterheat_shelly_resolution": (None if not has_host or num(link.get("resolution")) is None
                                            else 1 if output_step(link) == WHOLE_STEP else 0.1),
            "afterheat_shelly_ble_state": (link.get("ble_state") if s.ble
                                           else "Ikke slået til" if has_host else None),
        }

    def drain_events(self) -> list[tuple[float, str, str, str]]:
        events, self.events = self.events, []
        return events


__all__ = ["ACTUATORS", "ACTUATOR_DEFAULT", "PULSE_KEYS", "SETTING_DEFAULTS", "SETTING_KEYS", "ValveLaw",
           "ValveSettings",
           "ValveSupervisor", "error_text", "hac1_percent", "next_output", "output_step", "shadow_setpoint",
           "shelly_percent"]
