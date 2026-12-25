"""The Shelly 0-10 V dimmer that drives the afterheat valve: client, shared link and driver thread (1.14.0-beta.10).

* ``ShellyRpc``: the Shelly's HTTP RPC (Light.Set / Light.GetStatus, id 0). Every call has a short
  timeout and raises ``ShellyError`` on any transport, JSON or RPC error.
* ``ValveLink``: what the controller wants (memory only, stamped with the monotonic clock) and what
  the driver last saw. The controller writes the wish under its own lock; the driver never takes it.
* ``ShellyValveDriver``: daemon thread "shelly-valve", one pass a second, at most one Shelly call a
  pass. It sets the opening with the Shelly's own off-timer (toggle_after) renewed every renew_s,
  reads it back 4 s after each set, turns the Shelly off when no fresh wish says otherwise, and
  turns it off once more when stopped. Should the Pi die, the Shelly's timer turns it off and the
  relay gives the valve back to HAC1.

Transports: the driver is given a factory ``factory(host, ble_mac) -> [transport, ...]``. Each
transport has ``channel`` ("wifi" or "bluetooth"), ``set_on(brightness, toggle_after)``,
``set_off()`` and ``status()`` (the dict ``parse_status`` returns) and raises ``ShellyError``; an
optional ``close()`` is called when it is replaced. Every call tries the transports in order and
moves to the next only when one fails, so WiFi is always first and Bluetooth only a reserve.

Whole percent (1.14.0-beta.10): firmware 1.x takes the opening in 0.1 %, firmware 2.x (2.2.0) only
in whole percent (Light.Set with 14.6 is refused with -103 "Invalid argument 'brightness': should
be a valid integer!"). Both transports set the opening through ``light_set_on``: a decimal refused
like that marks the transport ``whole_percent`` and the same call is sent again at once in whole
percent (rounded half up, never under 1). The driver then sends whole percent on every channel,
holds the one in force until the wish is WHOLE_HYSTERESIS away from it, and reports
``resolution`` (0.1 or 1). A -103 is an answer, never "Shellyen svarer ikke".

Firmware watch (1.14.0-beta.29): the whole-percent flags would otherwise live as long as the process,
so a Shelly rolled back to 1.x would stay at 1 %. The driver reads ``Shelly.GetDeviceInfo`` (``ver``,
``fw_id``) when it first connects, then at most once an hour and whenever the Shelly seems to have
rebooted (it was offline and came back, or a status carries an ``uptime`` that went down). A changed
(or first) ``ver`` resets the whole-percent flags on all transports, so the next opening tries a
decimal once more; the -103 path stays the only authority and re-learns whole percent on 2.x. A failed
read is just "unknown" (no error state, retried after FIRMWARE_RETRY_S); it is made in a pass of its
own, so no pass ever makes more than one call. Reported as ``firmware`` (the ``ver`` string).
"""
from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from dataclasses import dataclass
import os
from pathlib import Path
from socket import timeout as SocketTimeout
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, build_opener

LOG = logging.getLogger("shelly-valve")

RPC_TIMEOUT_S = 2.5          # one WiFi call
BLE_CALL_BUDGET_S = 4.0      # what a Bluetooth transport may take per call (a whole pass stays <= ~7 s)
LOOP_S = 1.0
READBACK_AFTER_S = 4.0       # read back this long after a set (any transition is long over)
# Light.Set fades by default (the dimmer's own transition, 3 s in its config): every opening is sent
# with this explicit short transition (1.14.0-beta.20) so short pulses are sharp edges. A firmware that
# refuses the argument (-103 naming it) gets the opening again at once without it (``no_transition``).
SET_TRANSITION_S = 0.5
OFF_POLL_S = 30.0            # while off: look every 30 s (so the WebUI can show the connection)
HOLD_POLL_S = 5.0            # while holding the opening from before a restart: look this often
RETRY_S = 5.0                # after a failed pass
WISH_STALE_S = 15.0          # a wish not renewed this long turns the Shelly off
FIRMWARE_CHECK_S = 3600.0    # read the firmware at most this often (plus after a reboot)
FIRMWARE_RETRY_S = 300.0     # after a failed read
STOP_JOIN_S = RPC_TIMEOUT_S + BLE_CALL_BUDGET_S + 0.5  # a call in flight (WiFi, then Bluetooth) ends first
STOP_DEADLINE_S = 10.0       # stop() as a whole: the gateway restores HAC1 after it, inside its hard-exit time
BRIGHTNESS_TOLERANCE = 0.3   # read back further from the sent opening than this: it did not obey
# Whole percent only: a new opening when the wish is this far from the one in force. A turn back then
# needs the wish to move 2 x 0.65 - 1 = 0.3 %, as in 0.1 % (0.3 % hysteresis): a wish wandering
# +-0.15 % around x.5 never flips the valve between two neighbours.
WHOLE_HYSTERESIS = 0.65
INVALID_ARGUMENT = -103      # the Shelly's RPC error for an argument it does not take
PASS_WARN_S = 7.0
WATCHDOG_RANGE_S = (5, 3600)

HOST_ERROR = "Shellyens adresse skal være et IP-nummer eller et navn, fx 192.168.1.50"
MAC_ERROR = "Shellyens Bluetooth-adresse skal skrives som AA:BB:CC:DD:EE:FF"
_LABEL = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")
_MAC = re.compile(r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$")


class ShellyError(Exception):
    """A Shelly call failed (no answer, an odd answer or an error from the Shelly); the text is plain Danish."""


class ShellyRefused(ShellyError):
    """The Shelly answered, with an RPC error (``code``, ``detail``: its own message)."""

    def __init__(self, code: object, message: object) -> None:
        self.code = code if isinstance(code, int) and not isinstance(code, bool) else None
        self.detail = "" if message is None else str(message)
        super().__init__(f"Shellyen afviste kaldet: {self.detail}")


def rpc_refusal(data: object) -> ShellyRefused | None:
    """The RPC error in an answer ({"code", "message"} or a frame's {"error": {...}}), else None."""
    if not isinstance(data, dict):
        return None
    if "code" in data and "message" in data and len(data) <= 3:
        return ShellyRefused(data.get("code"), data.get("message"))
    error = data.get("error")
    if isinstance(error, dict) and "code" in error:
        return ShellyRefused(error.get("code"), error.get("message"))
    return None


def is_answer(error: BaseException) -> bool:
    """A refusal that proves the Shelly is there: -103 (an argument it does not take). The driver
    never counts it as "Shellyen svarer ikke"; other RPC errors count as failed calls as before."""
    return isinstance(error, ShellyRefused) and error.code == INVALID_ARGUMENT


_NAMED_ARGUMENT = re.compile(r"argument\s+['\"]([^'\"]+)['\"]")


def wants_whole_percent(error: BaseException) -> bool:
    """The Shelly refused a decimal opening (firmware 2.x takes whole percent only): a -103 about
    'brightness', or about an integer without naming another argument (toggle_after, id, ...)."""
    if not is_answer(error):
        return False
    text = error.detail.lower()
    named = _NAMED_ARGUMENT.findall(text)
    if named:
        return "brightness" in named
    return "brightness" in text or ("integer" in text and "toggle_after" not in text)


def wants_no_transition(error: BaseException) -> bool:
    """The Shelly refused the explicit transition (-103 naming 'transition_duration')."""
    return is_answer(error) and "transition" in error.detail.lower()


def clean_host(value: object) -> str:
    """'' or an IPv4 address / RFC-1123 name with an optional :port; raises ValueError(HOST_ERROR)."""
    if not isinstance(value, str):
        raise ValueError(HOST_ERROR)
    host = value.strip()
    if not host:
        return ""
    if len(host) > 253 or any(c in host for c in "/@?#\\ \t") or "://" in host:
        raise ValueError(HOST_ERROR)
    name, port = host, None
    if host.count(":") == 1:
        name, port = host.split(":")
        if not port.isdigit() or not 1 <= int(port) <= 65535:
            raise ValueError(HOST_ERROR)
    elif ":" in host:
        raise ValueError(HOST_ERROR)
    if not name:
        raise ValueError(HOST_ERROR)
    if re.fullmatch(r"[0-9.]+", name):
        parts = name.split(".")
        if len(parts) != 4 or not all(p.isdigit() and len(p) <= 3 and int(p) <= 255 for p in parts):
            raise ValueError(HOST_ERROR)
    elif not all(_LABEL.match(label) for label in name.split(".")):
        raise ValueError(HOST_ERROR)
    return host if port is None else f"{name}:{int(port)}"


def clean_mac(value: object) -> str:
    """'' or a Bluetooth address AA:BB:CC:DD:EE:FF (upper case); raises ValueError(MAC_ERROR)."""
    if not isinstance(value, str):
        raise ValueError(MAC_ERROR)
    mac = value.strip()
    if not mac:
        return ""
    if not _MAC.match(mac):
        raise ValueError(MAC_ERROR)
    return mac.upper()


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def check_brightness(brightness: object) -> float:
    """The opening to send: a number 1.0..100.0 (0 would turn the Shelly off), one decimal."""
    value = _number(brightness)
    if value is None or not 1.0 <= value <= 100.0:
        raise ValueError(f"Åbningen skal være 1..100 %, ikke {brightness!r}")
    return round(value, 1)


def round_whole(percent: float) -> int:
    """The opening in whole percent: rounded half up, 1..100 (an 'on' never becomes 0 = off)."""
    return int(min(100, max(1, math.floor(float(percent) + 0.5 + 1e-9))))


def check_watchdog(toggle_after: object) -> int:
    seconds = int(toggle_after)
    if not WATCHDOG_RANGE_S[0] <= seconds <= WATCHDOG_RANGE_S[1]:
        raise ValueError(f"Sikkerhedstiden skal være {WATCHDOG_RANGE_S[0]}..{WATCHDOG_RANGE_S[1]} s")
    return seconds


def light_set_on(transport: object, send, brightness: float, toggle_after: int) -> dict:
    """Light.Set on through ``send(brightness, seconds, transition)`` (the transport's own call), shared
    by WiFi and Bluetooth: 0.1 % (a float), or whole percent (an int) once the transport is
    ``whole_percent``; ``transition`` SET_TRANSITION_S, or None once the transport is ``no_transition``.
    A decimal refused as not whole marks the transport and is sent again at once in whole percent; a
    refused transition likewise marks it and is sent again at once without one."""
    value = check_brightness(brightness)
    seconds = check_watchdog(toggle_after)
    for _attempt in range(3):
        whole = getattr(transport, "whole_percent", False) is True
        transition = None if getattr(transport, "no_transition", False) is True else SET_TRANSITION_S
        try:
            return send(round_whole(value) if whole else value, seconds, transition)
        except ShellyRefused as error:
            if transition is not None and wants_no_transition(error):
                transport.no_transition = True
                LOG.warning("Shelly %s: the firmware takes no transition (%s); openings are sent without one",
                            getattr(transport, "channel", "?"), error.detail)
                continue
            if whole or not wants_whole_percent(error):
                raise
            transport.whole_percent = True
            LOG.warning("Shelly %s: the firmware takes whole percent only (%s); %.1f %% is sent as %d %%",
                        getattr(transport, "channel", "?"), error.detail, value, round_whole(value))
    raise ShellyError("Shellyen afviste åbningen")


def parse_status(data: object) -> dict[str, object]:
    """Light.GetStatus (or a Bluetooth transport's answer) as {output, brightness, timer_duration,
    temperature, apower, errors}; a missing value is None (errors: a list of words)."""
    if not isinstance(data, dict):
        raise ShellyError("Uventet svar fra Shellyen")
    temperature = data.get("temperature")
    errors = data.get("errors")
    return {
        "output": data.get("output") if isinstance(data.get("output"), bool) else None,
        "brightness": _number(data.get("brightness")),
        "timer_duration": _number(data.get("timer_duration")),
        "temperature": _number(temperature.get("tC")) if isinstance(temperature, dict) else _number(temperature),
        "apower": _number(data.get("apower")),
        "errors": [str(e) for e in errors] if isinstance(errors, list) else [],
    }


class ShellyRpc:
    """The Shelly's HTTP RPC on the local network (no proxy, no login: the dimmer has none set)."""

    channel = "wifi"

    def __init__(self, host: str, timeout: float = RPC_TIMEOUT_S, opener=None) -> None:
        self.host = host
        self.timeout = timeout
        self.opener = opener if opener is not None else build_opener(ProxyHandler({}))
        self.whole_percent = False  # the firmware takes whole percent only (learnt from a -103)
        self.no_transition = False  # the firmware refused the explicit short transition (light_set_on)

    def _get(self, method: str, query: str, need_dict: bool = True) -> dict:
        """One RPC. ``need_dict`` False (Light.Set): the Shelly answers ``null`` on success, so any
        answer that is not an error counts as done and gives {}."""
        url = f"http://{self.host}/rpc/{method}?{query}"
        try:
            with self.opener.open(url, timeout=self.timeout) as response:
                body = response.read(65536)
        except HTTPError as error:
            refused = rpc_refusal(self._error_body(error))  # an RPC error comes with an HTTP error status
            if refused is not None:
                raise refused from error
            raise ShellyError(f"Shellyen svarede med fejl {error.code}") from error
        except (SocketTimeout, TimeoutError) as error:
            raise ShellyError("Shellyen svarer ikke (for længe om at svare)") from error
        except (URLError, OSError, ValueError) as error:
            raise ShellyError("Shellyen kan ikke nås") from error
        if not need_dict and not body.strip():
            return {}
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as error:
            raise ShellyError("Uventet svar fra Shellyen") from error
        refused = rpc_refusal(data)
        if refused is not None:
            raise refused
        if not isinstance(data, dict):
            if need_dict:
                raise ShellyError("Uventet svar fra Shellyen")
            return {}
        return data

    @staticmethod
    def _error_body(error: HTTPError) -> object:
        try:
            return json.loads(error.read(65536).decode("utf-8"))
        except Exception:  # noqa: BLE001 - no body, or not JSON: only the status is known
            return None

    def set_on(self, brightness: float, toggle_after: int) -> dict:
        return light_set_on(self, self._send_on, brightness, toggle_after)

    def _send_on(self, value: float | int, seconds: int, transition: float | None = None) -> dict:
        number = str(value) if isinstance(value, int) else f"{value:.1f}"
        fade = "" if transition is None else f"&transition_duration={transition:g}"
        return self._get("Light.Set", f"id=0&on=true&brightness={number}&toggle_after={seconds}{fade}",
                         need_dict=False)

    def set_off(self) -> dict:
        return self._get("Light.Set", "id=0&on=false", need_dict=False)

    def status(self) -> dict[str, object]:
        return parse_status(self._get("Light.GetStatus", "id=0"))

    def device_info(self) -> dict[str, object]:
        """Shelly.GetDeviceInfo as {ver, fw_id} (the firmware the Shelly runs)."""
        data = self._get("Shelly.GetDeviceInfo", "")
        return {"ver": data.get("ver"), "fw_id": data.get("fw_id")}


def default_transports(host: str, ble_mac: str | None) -> list:
    """WiFi first; the Bluetooth reserve (gateway/shelly_ble.py, ShellyBleRpc(mac)) only when it is
    switched on and has an address (the controller passes ble_mac=None otherwise)."""
    transports: list = [ShellyRpc(host)] if host else []
    if ble_mac:
        try:
            from shelly_ble import ShellyBleRpc  # noqa: PLC0415 - optional; bleak itself is imported lazily
        except ImportError:
            LOG.warning("Shelly Bluetooth reserve chosen but gateway/shelly_ble.py is not installed")
        else:
            try:
                transports.append(ShellyBleRpc(ble_mac))
            except Exception:  # noqa: BLE001 - a broken reserve must never take WiFi with it
                LOG.exception("Shelly Bluetooth reserve could not be started")
    return transports


@dataclass(frozen=True)
class ValveWish:
    percent: float | None
    watchdog_s: int
    renew_s: int
    host: str
    reason: str
    relay_min_w: float
    ble_mac: str | None
    session: int
    at: float
    # Seconds (from ``at``) the Shelly keeps the opening it was left at by a planned stop: no off before then
    # (1.14.0-beta.21; the supervisor decides, the Shelly's own timer is the net).
    hold_s: float = 0.0


class ValveLink:
    """The controller's wish and the driver's report, behind one lock (memory only)."""

    REPORT_DEFAULTS = {
        "host": None, "ble_mac": None, "channel": None, "online": None, "failures": 0, "error": None,
        "output": None, "brightness": None, "timer_duration": None, "temperature": None, "apower": None,
        "errors": [], "is_on": None, "sent": None, "sent_watchdog": None, "readback_after_set": False,
        "session": None, "ok_readbacks": 0, "mismatches": 0, "relay_low": 0, "relay_ok": None,
        "ble_state": None, "ok_at": None, "readback_at": None, "sent_at": None, "pass_seconds": None,
        "resolution": None, "firmware": None,
    }

    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self._lock = threading.Lock()
        self._wish: ValveWish | None = None
        self._report: dict[str, object] = dict(self.REPORT_DEFAULTS)

    def want(self, percent: float | None, *, watchdog_s: int = 90, renew_s: int = 20, host: str = "",
             reason: str = "", relay_min_w: float = 0.8, ble_mac: str | None = None, session: int = 0,
             hold_s: float = 0.0) -> None:
        """What the Shelly should do now (None: off). Must be renewed within WISH_STALE_S."""
        if percent is not None:
            try:
                percent = check_brightness(percent)
            except ValueError:
                LOG.error("Afterheat valve: refused opening %r; the Shelly is turned off", percent)
                percent = None
        wish = ValveWish(percent=percent, watchdog_s=int(watchdog_s), renew_s=int(renew_s), host=host or "",
                         reason=reason, relay_min_w=float(relay_min_w), ble_mac=ble_mac or None,
                         session=int(session), at=self.clock(), hold_s=max(0.0, float(hold_s or 0.0)))
        with self._lock:
            self._wish = wish

    def desired(self) -> ValveWish | None:
        with self._lock:
            return self._wish

    def report(self, **fields: object) -> None:
        with self._lock:
            self._report.update(fields)

    def status(self) -> dict[str, object]:
        """A copy of the report with ages (s) instead of monotonic stamps."""
        now = self.clock()
        with self._lock:
            report = dict(self._report)
            report["errors"] = list(report.get("errors") or [])
        for key, age in (("ok_at", "last_ok_age"), ("readback_at", "readback_age"), ("sent_at", "sent_age")):
            stamp = report.pop(key, None)
            report[age] = None if stamp is None else round(max(0.0, now - float(stamp)), 1)
        # The Shelly's own timer has run out since the last accepted set: it is off by now.
        watchdog = report.get("sent_watchdog")
        if (report.get("is_on") is True and report["sent_age"] is not None and watchdog
                and report["sent_age"] > float(watchdog)):
            report["is_on"] = False
        return report


class ShellyValveDriver:
    """The thread that carries out the link's wish on the Shelly (see module doc)."""

    def __init__(self, link: ValveLink, transport_factory=None, clock=None,
                 state_path: Path | str | None = None) -> None:
        self.link = link
        self.factory = transport_factory or default_transports
        self.clock = clock or link.clock
        self.state_path = Path(state_path) if state_path is not None else None
        self._saved_caps: dict[str, dict[str, object]] = self._load_caps()
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.call_lock = threading.Lock()
        self.transports: list = []
        self.key: tuple[str, str | None] | None = None
        self._reset_shelly()
        self.failures = 0
        self.retry_at: float | None = None
        self.session: int | None = None
        self.wish_on = False
        self.last_ble: str | None = None

    def _load_caps(self) -> dict[str, dict[str, object]]:
        if self.state_path is None:
            return {}
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def _save_caps(self) -> None:
        if self.state_path is None or not self.key or not self.key[0]:
            return
        host = self.key[0]
        entry = {"ver": self.fw_ver, "whole": bool(self.whole)}
        if self._saved_caps.get(host) == entry:
            return
        self._saved_caps[host] = entry
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_name(self.state_path.name + ".tmp")
            tmp.write_text(json.dumps(self._saved_caps, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, self.state_path)
        except OSError:
            LOG.debug("Could not persist Shelly capability cache", exc_info=True)

    def _reset_shelly(self) -> None:
        """Forget what was known about the Shelly (a new address)."""
        self.on: bool | None = None
        self.sent: float | None = None
        self.sent_at: float | None = None
        self.sent_watchdog: int | None = None
        self.readback_after_set = False
        self.need_set = True
        self.whole = False  # the Shelly takes whole percent only (its firmware; learnt from a -103)
        self.refused: str | None = None  # the last call was refused with -103 (an answer, not a failure)
        self.polled_at: float | None = None
        self.off_tried_at: float | None = None
        self.ok_readbacks = self.mismatches = self.relay_low = 0
        self.relay_ok: bool | None = None
        self.fw_ver: str | None = None  # the firmware last read (None: unknown)
        self.fw_id: str | None = None
        self.fw_checked_at: float | None = None
        self.fw_recheck = False  # the Shelly seems to have rebooted: read the firmware again
        self.uptime: float | None = None

    # ------------------------------------------------------------- thread
    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, name="shelly-valve", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        while not self.stop_event.is_set():
            started = time.monotonic()
            try:
                self.run_pass()
            except Exception:  # noqa: BLE001 - the driver must keep running; the Shelly timer is the net
                LOG.exception("Shelly valve driver pass failed")
            took = time.monotonic() - started
            if took > PASS_WARN_S:
                LOG.warning("Shelly valve driver pass took %.1f s", took)
            self.stop_event.wait(LOOP_S)

    def stop(self, deadline_s: float = STOP_DEADLINE_S, hold: tuple[float, int] | None = None) -> None:
        """Stop the thread and turn the Shelly off once (the relay gives the valve back to HAC1).

        Always sends the off, after any call still in flight (a set whose answer was lost may have
        turned it on), and never takes longer than ``deadline_s``: what does not fit is left to the
        Shelly's own timer. ``hold`` (opening %, seconds): a planned stop while the law drives; the Shelly,
        when on, keeps that opening with its own timer set to the seconds instead (the off if that fails).
        """
        end = time.monotonic() + max(0.0, float(deadline_s))
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(max(0.0, min(STOP_JOIN_S, end - time.monotonic())))
            self.thread = None
        if self.transports and self.call_lock.acquire(timeout=max(0.0, end - time.monotonic())):
            try:
                ok = False
                if hold is not None and self.on is True:
                    target, seconds = self._target(float(hold[0])), int(hold[1])
                    ok, _ = self._call_locked("set_on", target, seconds, deadline=end)
                    if ok:
                        self.sent = float(round_whole(target)) if self.whole else target
                        self.sent_at, self.sent_watchdog = self.clock(), seconds
                if not ok:
                    ok, _ = self._call_locked("set_off", deadline=end)
                    if ok:
                        self.on, self.sent = False, None
            finally:
                self.call_lock.release()
            self._report()
        # Closed in the background, waited for only until the deadline; a later start makes new ones.
        transports, self.transports, self.key = self.transports, [], None
        if transports:
            closer = threading.Thread(target=self._close_all, args=(transports,), name="shelly-valve-close",
                                      daemon=True)
            closer.start()
            closer.join(max(0.0, end - time.monotonic()))

    # --------------------------------------------------------------- pass
    @staticmethod
    def _close(transport: object) -> None:
        close = getattr(transport, "close", None)
        if close is not None:
            try:
                close()
            except Exception:  # noqa: BLE001 - closing never stops the driver
                LOG.debug("Closing a Shelly transport failed", exc_info=True)

    @classmethod
    def _close_all(cls, transports: list) -> None:
        for transport in transports:
            cls._close(transport)

    def _switch(self, key: tuple[str, str | None]) -> None:
        for transport in self.transports:
            self._close(transport)
        host, ble_mac = key
        try:
            self.transports = list(self.factory(host, ble_mac)) if host or ble_mac else []
        except Exception:  # noqa: BLE001 - a broken factory means no Shelly, never a dead driver
            LOG.exception("Shelly transports could not be made")
            self.transports = []
        self.key = key
        self._reset_shelly()
        cap = self._saved_caps.get(host) if host else None
        if isinstance(cap, dict):
            ver = cap.get("ver")
            if isinstance(ver, str) and ver.strip():
                self.fw_ver = ver.strip()
            if cap.get("whole") is True:
                self.whole = True
                for transport in self.transports:
                    if getattr(transport, "whole_percent", None) is False:
                        transport.whole_percent = True
        self.failures, self.retry_at, self.session, self.wish_on = 0, None, None, False
        self.last_ble = None
        self.link.report(**{**ValveLink.REPORT_DEFAULTS, "host": host or None, "ble_mac": ble_mac,
                            "ble_state": self._ble_state()})

    def _call(self, op: str, *args) -> tuple[bool, object]:
        """One call, through each transport in order until one answers. False: all failed."""
        with self.call_lock:
            return self._call_locked(op, *args)

    def _call_locked(self, op: str, *args, deadline: float | None = None) -> tuple[bool, object]:
        """``_call`` with call_lock held; with a ``deadline`` (monotonic) a transport whose own time
        limit no longer fits is skipped. A -103 is the Shelly's answer: no failure, no next transport
        (the same Shelly would refuse it there too); ``refused`` says so to the caller."""
        errors = []
        self.refused = None
        for transport in self.transports:
            channel = getattr(transport, "channel", "wifi")
            if deadline is not None:
                budget = _number(getattr(transport, "budget_s", None)) or _number(getattr(transport, "timeout", None))
                budget = budget or (BLE_CALL_BUDGET_S if channel == "bluetooth" else RPC_TIMEOUT_S)
                if time.monotonic() + budget > deadline:
                    errors.append("Ingen tid til at spørge Shellyen")
                    continue
            try:
                result = getattr(transport, op)(*args)
            except ShellyError as error:
                self._sync_whole()
                if is_answer(error):
                    self.refused = str(error)
                    self.last_ble = "used" if channel == "bluetooth" else None
                    break
                errors.append(str(error))
                if channel == "bluetooth":
                    self.last_ble = "failed"
                continue
            except Exception as error:  # noqa: BLE001 - a transport's bug counts as a failed call
                LOG.exception("Shelly %s transport failed on %s", channel, op)
                errors.append(f"Fejl i forbindelsen ({type(error).__name__})")
                if channel == "bluetooth":
                    self.last_ble = "failed"
                continue
            self._sync_whole()
            if self.failures:
                self.fw_recheck = True  # it was offline and is back: maybe rebooted or updated
            # WiFi answering again ends "Bluetooth bruges"; the reserve is ready once more.
            self.last_ble = "used" if channel == "bluetooth" else None
            self.failures, self.retry_at = 0, None
            self.link.report(online=True, failures=0, error=None, channel=channel, ok_at=self.clock())
            return True, result
        if self.refused is not None:
            if self.failures:
                self.fw_recheck = True
            # It answered: online, no "svarer ikke"; a refused set counts as not obeying (_pass_on).
            self.failures, self.retry_at = 0, self.clock() + RETRY_S
            self.link.report(online=True, failures=0, error=self.refused, channel=channel, ok_at=self.clock())
            return False, None
        self.failures += 1
        self.retry_at = self.clock() + RETRY_S
        text = errors[0] if errors else "Shellyen svarer ikke"
        if len(errors) > 1:
            text = f"{errors[0]} (Bluetooth: {errors[-1]})"
        self.link.report(online=False, failures=self.failures, error=text)
        return False, None

    def _sync_whole(self) -> None:
        """Whole percent belongs to the Shelly (its firmware), not to a channel: once one transport has
        learnt it, the driver and every transport use it, until the address changes."""
        if not self.whole and any(getattr(t, "whole_percent", False) is True for t in self.transports):
            self.whole = True
            LOG.warning("Shelly valve: the Shelly takes whole percent only; the valve is set in 1 % steps")
            self._save_caps()
        if self.whole:
            for transport in self.transports:
                if getattr(transport, "whole_percent", None) is False:
                    transport.whole_percent = True

    def _target(self, percent: float) -> float:
        """The opening to send for the wish: the wish itself (0.1 %), or in whole percent the nearest
        one, while the one in force is kept until the wish is WHOLE_HYSTERESIS away (no flapping
        between two neighbours for a wish near x.5)."""
        if not self.whole:
            return percent
        sent = self.sent
        if sent is not None and float(sent).is_integer() and abs(percent - sent) < WHOLE_HYSTERESIS - 1e-9:
            return float(sent)
        return float(round_whole(percent))

    def _ble_state(self) -> str | None:
        if not self.key or not self.key[1]:
            return None
        ble = next((t for t in self.transports if getattr(t, "channel", "") == "bluetooth"), None)
        if ble is None:
            return "Bluetooth-reserven er ikke installeret"
        if self.last_ble == "used":
            return "Bluetooth bruges, fordi WiFi ikke svarer"
        # The transport's own words when it has them ("Forbundet", "Ikke parret – se vejledningen", ...).
        text = getattr(ble, "state_text", None)
        text = text if isinstance(text, str) and text else None
        if self.last_ble == "failed":
            return text if text and getattr(ble, "state_ok", None) is False else "Bluetooth svarede heller ikke"
        return text or "Klar som reserve"

    def _report(self) -> None:
        self.link.report(is_on=self.on, sent=self.sent, sent_at=self.sent_at, sent_watchdog=self.sent_watchdog,
                         readback_after_set=self.readback_after_set, session=self.session,
                         ok_readbacks=self.ok_readbacks, mismatches=self.mismatches, relay_low=self.relay_low,
                         relay_ok=self.relay_ok, ble_state=self._ble_state(), resolution=1 if self.whole else 0.1,
                         firmware=self.fw_ver)

    def _firmware_due(self, now: float) -> bool:
        if not any(callable(getattr(t, "device_info", None)) for t in self.transports):
            return False
        if self.fw_checked_at is None or self.fw_recheck:
            return True
        return now - self.fw_checked_at >= FIRMWARE_CHECK_S

    def _check_firmware(self, now: float) -> None:
        """Read Shelly.GetDeviceInfo through the first transport that can and answers. A failure only
        leaves the firmware as it was (unknown at first) and tries again after FIRMWARE_RETRY_S."""
        self.fw_recheck = False
        info = None
        with self.call_lock:
            for transport in self.transports:
                read = getattr(transport, "device_info", None)
                if read is None:
                    continue
                try:
                    answer = read()
                except Exception as error:  # noqa: BLE001 - unknown is fine, never an error state
                    LOG.debug("Shelly firmware not read (%s): %s", getattr(transport, "channel", "?"), error)
                    continue
                version = answer.get("ver") if isinstance(answer, dict) else None
                if isinstance(version, str) and version.strip():
                    fw_id = answer.get("fw_id")
                    info = (version.strip(), fw_id if isinstance(fw_id, str) else None)
                    break
        if info is None:
            self.fw_checked_at = now - FIRMWARE_CHECK_S + FIRMWARE_RETRY_S
            return
        self.fw_checked_at = now
        version, self.fw_id = info
        if version != self.fw_ver:
            if self.fw_ver is not None:
                LOG.warning("Shelly firmware %s -> %s; resolution will be re-learnt", self.fw_ver, version)
            self.fw_ver = version
            # The next opening tries a decimal once more; a -103 puts whole percent back (the authority).
            self.whole = False
            for transport in self.transports:
                if getattr(transport, "whole_percent", None) is not None:
                    transport.whole_percent = False
            self._save_caps()

    def _read(self, now: float) -> dict | None:
        ok, status = self._call("status")
        if not ok:
            return None
        if not isinstance(status, dict):
            status = parse_status(status)
        self.polled_at = now
        uptime = _number(status.get("uptime"))
        if uptime is not None:
            if self.uptime is not None and uptime < self.uptime:
                self.fw_recheck = True  # its uptime went down: it rebooted
            self.uptime = uptime
        self.link.report(output=status.get("output"), brightness=status.get("brightness"),
                         timer_duration=status.get("timer_duration"), temperature=status.get("temperature"),
                         apower=status.get("apower"), errors=list(status.get("errors") or []), readback_at=now)
        return status

    def run_pass(self) -> None:
        """One pass: at most one Shelly call (two only on an address change: the old one off first)."""
        now = self.clock()
        started = time.monotonic()
        wish = self.link.desired()
        stale = wish is None or now - wish.at > WISH_STALE_S
        key = (wish.host, wish.ble_mac) if wish is not None else (self.key or ("", None))
        if key != self.key:
            if self.transports and self.on is not False:
                self._call("set_off")  # the old Shelly off first; its own timer covers a failure
            self._switch(key)
            return
        if not self.transports:
            return
        if self.retry_at is not None and now < self.retry_at:
            return
        if self._firmware_due(now):
            self._check_firmware(now)  # a pass of its own: never two Shelly calls in one pass
            self._report()
            return
        want_on = not stale and wish is not None and wish.percent is not None
        if want_on and (not self.wish_on or wish.session != self.session):
            # A new takeover: fresh counters, set at once.
            self.session = wish.session
            self.ok_readbacks = self.mismatches = self.relay_low = 0
            self.relay_ok = None
            self.need_set = True
        self.wish_on = want_on
        if not want_on and not stale and wish is not None and now - wish.at < wish.hold_s:
            self._pass_hold(now)
        elif not want_on:
            self._pass_off(now)
        else:
            self._pass_on(now, wish)
        self._report()
        self.link.report(pass_seconds=round(time.monotonic() - started, 2))

    def _pass_off(self, now: float) -> None:
        if self.on is not False and (self.off_tried_at is None or now - self.off_tried_at >= RETRY_S):
            self.off_tried_at = now
            ok, _ = self._call("set_off")
            if ok:
                self.on, self.sent, self.sent_at, self.readback_after_set = False, None, None, False
                self.polled_at = None  # look at it once more soon
            return
        if self.polled_at is None or now - self.polled_at >= OFF_POLL_S:
            status = self._read(now)
            if status is not None:
                self.on = status.get("output") if isinstance(status.get("output"), bool) else None
                self.relay_ok = None

    def _pass_hold(self, now: float) -> None:
        """The opening from before a planned stop stays (its own timer is running): only look at it, so the
        supervisor sees the Shelly answer and can take over from it."""
        if self.polled_at is None or now - self.polled_at >= HOLD_POLL_S:
            status = self._read(now)
            if status is not None:
                self.on = status.get("output") if isinstance(status.get("output"), bool) else None

    def _pass_on(self, now: float, wish: ValveWish) -> None:
        # Renewing the Shelly's timer comes before a readback still pending (failed readbacks must
        # never let the timer run out); a new opening waits for the readback of the last one.
        renew = self.sent_at is None or now - self.sent_at >= wish.renew_s
        due = (self.sent is not None and not self.readback_after_set and self.sent_at is not None
               and now - self.sent_at >= READBACK_AFTER_S)
        if due and not renew:
            status = self._read(now)
            if status is not None:
                self._classify(status, wish)
            return
        target = self._target(wish.percent)
        if self.need_set or self.sent != target or renew:
            ok, _ = self._call("set_on", target, wish.watchdog_s)
            if ok:
                # What went out: whole percent also when this very call learnt it (light_set_on).
                sent = float(round_whole(target)) if self.whole else target
                self.on, self.sent, self.sent_at, self.sent_watchdog = True, sent, now, wish.watchdog_s
                self.readback_after_set, self.need_set = False, False
                return
            if self.refused is not None:
                self.mismatches += 1  # it answered, but will not do it: the supervisor hands back
            if self.on is not True:
                # The set may have reached the Shelly even though its answer was lost: it could be
                # on now, so an off is always sent before the driver believes it off again.
                self.on = None

    def _classify(self, status: dict, wish: ValveWish) -> None:
        """A readback after a set: did the Shelly obey, is its timer armed, did the relay pull?"""
        self.readback_after_set = True
        output = status.get("output")
        brightness = _number(status.get("brightness"))
        obeyed = (output is True and brightness is not None and self.sent is not None
                  and abs(brightness - self.sent) <= BRIGHTNESS_TOLERANCE + 1e-9
                  and bool(_number(status.get("timer_duration"))))
        if output is not True:
            self.on = output if isinstance(output, bool) else None
            self.need_set = True  # set it again at once
        relay_low = False
        if wish.relay_min_w > 0 and output is True:
            power = _number(status.get("apower"))
            relay_low = power is None or power < wish.relay_min_w
            self.relay_low = self.relay_low + 1 if relay_low else 0
            self.relay_ok = not relay_low
        elif wish.relay_min_w <= 0:
            self.relay_low, self.relay_ok = 0, None
        if obeyed:
            self.mismatches = 0
            if not relay_low:
                self.ok_readbacks += 1
        else:
            self.mismatches += 1


__all__ = ["HOST_ERROR", "MAC_ERROR", "ShellyError", "ShellyRefused", "ShellyRpc", "ShellyValveDriver", "ValveLink",
           "ValveWish", "check_brightness", "check_watchdog", "clean_host", "clean_mac", "default_transports",
           "is_answer", "light_set_on", "parse_status", "round_whole", "rpc_refusal", "wants_whole_percent"]
