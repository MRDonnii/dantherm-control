"""The Shelly 0-10 V dimmer that drives the afterheat valve: client, shared link and driver thread (1.14.0-beta.8).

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
"""
from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from dataclasses import dataclass
from socket import timeout as SocketTimeout
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, build_opener

LOG = logging.getLogger("shelly-valve")

RPC_TIMEOUT_S = 2.5          # one WiFi call
BLE_CALL_BUDGET_S = 4.0      # what a Bluetooth transport may take per call (a whole pass stays <= ~7 s)
LOOP_S = 1.0
READBACK_AFTER_S = 4.0       # read back this long after a set (the Shelly's 3 s transition is over)
OFF_POLL_S = 30.0            # while off: look every 30 s (so the WebUI can show the connection)
RETRY_S = 5.0                # after a failed pass
WISH_STALE_S = 15.0          # a wish not renewed this long turns the Shelly off
STOP_JOIN_S = RPC_TIMEOUT_S + BLE_CALL_BUDGET_S + 0.5  # a call in flight (WiFi, then Bluetooth) ends first
STOP_DEADLINE_S = 10.0       # stop() as a whole: the gateway restores HAC1 after it, inside its hard-exit time
BRIGHTNESS_TOLERANCE = 0.3   # read back further from the sent opening than this: it did not obey
PASS_WARN_S = 7.0
WATCHDOG_RANGE_S = (5, 3600)

HOST_ERROR = "Shellyens adresse skal være et IP-nummer eller et navn, fx 192.168.1.50"
MAC_ERROR = "Shellyens Bluetooth-adresse skal skrives som AA:BB:CC:DD:EE:FF"
_LABEL = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")
_MAC = re.compile(r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$")


class ShellyError(Exception):
    """A Shelly call failed (no answer, an odd answer or an error from the Shelly); the text is plain Danish."""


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

    def _get(self, method: str, query: str, need_dict: bool = True) -> dict:
        """One RPC. ``need_dict`` False (Light.Set): the Shelly answers ``null`` on success, so any
        answer that is not an error counts as done and gives {}."""
        url = f"http://{self.host}/rpc/{method}?{query}"
        try:
            with self.opener.open(url, timeout=self.timeout) as response:
                body = response.read(65536)
        except HTTPError as error:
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
        if isinstance(data, dict) and "code" in data and "message" in data and len(data) <= 3:
            raise ShellyError(f"Shellyen afviste kaldet: {data.get('message')}")
        if not isinstance(data, dict):
            if need_dict:
                raise ShellyError("Uventet svar fra Shellyen")
            return {}
        return data

    def set_on(self, brightness: float, toggle_after: int) -> dict:
        value = check_brightness(brightness)
        seconds = int(toggle_after)
        if not WATCHDOG_RANGE_S[0] <= seconds <= WATCHDOG_RANGE_S[1]:
            raise ValueError(f"Sikkerhedstiden skal være {WATCHDOG_RANGE_S[0]}..{WATCHDOG_RANGE_S[1]} s")
        return self._get("Light.Set", f"id=0&on=true&brightness={value:.1f}&toggle_after={seconds}", need_dict=False)

    def set_off(self) -> dict:
        return self._get("Light.Set", "id=0&on=false", need_dict=False)

    def status(self) -> dict[str, object]:
        return parse_status(self._get("Light.GetStatus", "id=0"))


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


class ValveLink:
    """The controller's wish and the driver's report, behind one lock (memory only)."""

    REPORT_DEFAULTS = {
        "host": None, "ble_mac": None, "channel": None, "online": None, "failures": 0, "error": None,
        "output": None, "brightness": None, "timer_duration": None, "temperature": None, "apower": None,
        "errors": [], "is_on": None, "sent": None, "sent_watchdog": None, "readback_after_set": False,
        "session": None, "ok_readbacks": 0, "mismatches": 0, "relay_low": 0, "relay_ok": None,
        "ble_state": None, "ok_at": None, "readback_at": None, "sent_at": None, "pass_seconds": None,
    }

    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self._lock = threading.Lock()
        self._wish: ValveWish | None = None
        self._report: dict[str, object] = dict(self.REPORT_DEFAULTS)

    def want(self, percent: float | None, *, watchdog_s: int = 90, renew_s: int = 20, host: str = "",
             reason: str = "", relay_min_w: float = 0.8, ble_mac: str | None = None, session: int = 0) -> None:
        """What the Shelly should do now (None: off). Must be renewed within WISH_STALE_S."""
        if percent is not None:
            try:
                percent = check_brightness(percent)
            except ValueError:
                LOG.error("Afterheat valve: refused opening %r; the Shelly is turned off", percent)
                percent = None
        wish = ValveWish(percent=percent, watchdog_s=int(watchdog_s), renew_s=int(renew_s), host=host or "",
                         reason=reason, relay_min_w=float(relay_min_w), ble_mac=ble_mac or None,
                         session=int(session), at=self.clock())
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

    def __init__(self, link: ValveLink, transport_factory=None, clock=None) -> None:
        self.link = link
        self.factory = transport_factory or default_transports
        self.clock = clock or link.clock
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

    def _reset_shelly(self) -> None:
        """Forget what was known about the Shelly (a new address)."""
        self.on: bool | None = None
        self.sent: float | None = None
        self.sent_at: float | None = None
        self.sent_watchdog: int | None = None
        self.readback_after_set = False
        self.need_set = True
        self.polled_at: float | None = None
        self.off_tried_at: float | None = None
        self.ok_readbacks = self.mismatches = self.relay_low = 0
        self.relay_ok: bool | None = None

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

    def stop(self, deadline_s: float = STOP_DEADLINE_S) -> None:
        """Stop the thread and turn the Shelly off once (the relay gives the valve back to HAC1).

        Always sends the off, after any call still in flight (a set whose answer was lost may have
        turned it on), and never takes longer than ``deadline_s``: what does not fit is left to the
        Shelly's own timer.
        """
        end = time.monotonic() + max(0.0, float(deadline_s))
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(max(0.0, min(STOP_JOIN_S, end - time.monotonic())))
            self.thread = None
        if self.transports and self.call_lock.acquire(timeout=max(0.0, end - time.monotonic())):
            try:
                ok, _ = self._call_locked("set_off", deadline=end)
            finally:
                self.call_lock.release()
            if ok:
                self.on, self.sent = False, None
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
        limit no longer fits is skipped."""
        errors = []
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
            # WiFi answering again ends "Bluetooth bruges"; the reserve is ready once more.
            self.last_ble = "used" if channel == "bluetooth" else None
            self.failures, self.retry_at = 0, None
            self.link.report(online=True, failures=0, error=None, channel=channel, ok_at=self.clock())
            return True, result
        self.failures += 1
        self.retry_at = self.clock() + RETRY_S
        text = errors[0] if errors else "Shellyen svarer ikke"
        if len(errors) > 1:
            text = f"{errors[0]} (Bluetooth: {errors[-1]})"
        self.link.report(online=False, failures=self.failures, error=text)
        return False, None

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
                         relay_ok=self.relay_ok, ble_state=self._ble_state())

    def _read(self, now: float) -> dict | None:
        ok, status = self._call("status")
        if not ok:
            return None
        if not isinstance(status, dict):
            status = parse_status(status)
        self.polled_at = now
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
        want_on = not stale and wish is not None and wish.percent is not None
        if want_on and (not self.wish_on or wish.session != self.session):
            # A new takeover: fresh counters, set at once.
            self.session = wish.session
            self.ok_readbacks = self.mismatches = self.relay_low = 0
            self.relay_ok = None
            self.need_set = True
        self.wish_on = want_on
        if not want_on:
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
        if self.need_set or self.sent != wish.percent or renew:
            ok, _ = self._call("set_on", wish.percent, wish.watchdog_s)
            if ok:
                self.on, self.sent, self.sent_at, self.sent_watchdog = True, wish.percent, now, wish.watchdog_s
                self.readback_after_set, self.need_set = False, False
            elif self.on is not True:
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


__all__ = ["HOST_ERROR", "MAC_ERROR", "ShellyError", "ShellyRpc", "ShellyValveDriver", "ValveLink", "ValveWish",
           "check_brightness", "clean_host", "clean_mac", "default_transports", "parse_status"]
