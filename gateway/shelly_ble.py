"""Bluetooth reserve for the Shelly valve dimmer: Shelly RPC over BLE GATT (1.14.0-beta.8; whole percent beta.10).

``ShellyBleRpc`` has the same calls as ``shelly_valve.ShellyRpc`` (``set_on``, ``set_off``,
``status``; every failure is a ``ShellyError`` with plain Danish text) and is only made when the
Bluetooth reserve is switched on and a Bluetooth address is set (``shelly_valve.default_transports``).
The driver tries it only when WiFi failed for the same call.

How it works:

* bleak (0.20.x, Debian ``python3-bleak``) is imported lazily in the transport's own thread. If it
  is missing, or the Pi has no Bluetooth, every call fails at once with a plain reason and
  ``state_text`` says what is wrong. The gateway never crashes over Bluetooth.
* One daemon thread runs a private asyncio loop. The connection is kept open and made again when
  needed. One call at a time (an asyncio lock); a call takes at most ``BLE_CALL_BUDGET_S`` (4 s)
  including the wait for the lock and a reconnect, so a driver pass stays bounded.
* A light check (Light.GetStatus) shortly after start and then every 10 min (every 2 min while it
  fails) keeps the connection warm and ``state_text`` true ("Forbundet", "Ikke parret – se
  vejledningen", ...), so the reserve is known to work before WiFi ever fails.

Shelly's RPC over GATT (service 5f6d4f53-5f52-5043-5f53-56435f49445f): write the 4-byte big-endian
length of the JSON request to tx_ctl, write the request to data, read the 4-byte answer length
from rx_ctl (0: not ready, ask again 0.1 s later), then read data in chunks until the length is
reached. The Shelly must be paired with the Pi once (see docs/installation.da.md).
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import os
import sys
import threading

from shelly_valve import BLE_CALL_BUDGET_S, ShellyError, ShellyRefused, clean_mac, light_set_on, parse_status

LOG = logging.getLogger("shelly-ble")

SERVICE_UUID = "5f6d4f53-5f52-5043-5f53-56435f49445f"
DATA_UUID = "5f6d4f53-5f52-5043-5f64-6174615f5f5f"
TX_CTL_UUID = "5f6d4f53-5f52-5043-5f74-785f63746c5f"
RX_CTL_UUID = "5f6d4f53-5f52-5043-5f72-785f63746c5f"

SYNC_MARGIN_S = 0.2          # the loop's own timeout ends this much before the caller gives up
RX_POLL_S = 0.1              # rx_ctl 0 = not ready: ask again after this
RX_POLL_MAX = 50
EMPTY_READ_MAX = 50          # empty data reads before the first byte (not ready yet)
EXTRA_READS_MAX = 4          # reads past the announced length when the JSON is not complete yet
MAX_RESPONSE_BYTES = 32768
SCAN_MAX_S = 8.0             # looking for the Shelly when its Bluetooth address is not known to the Pi yet
DISCONNECT_WAIT_S = 2.0
CLOSE_WAIT_S = 3.0
PROBE_FIRST_S = 3.0
PROBE_OK_S = 600.0
PROBE_FAIL_S = 120.0
PROBE_BUDGET_S = 12.0        # the check runs in the background, so it may scan and connect at leisure
PROBE_TICK_S = 5.0
SYSTEM_PACKAGES = "/usr/lib/python3/dist-packages"

STATE_OFF = "Ikke slået til"
STATE_STARTING = "Prøver at forbinde"
STATE_CONNECTED = "Forbundet"
STATE_READY = "Klar som reserve"
STATE_NO_BLEAK = "Bluetooth-pakken mangler på Pi'en – se vejledningen"
STATE_NO_ADAPTER = "Bluetooth mangler på Pi'en – se vejledningen"
STATE_ADAPTER_OFF = "Bluetooth er slukket på Pi'en – se vejledningen"
STATE_NO_SERVICE = "Bluetooth-tjenesten kører ikke på Pi'en – se vejledningen"
STATE_NO_ACCESS = "Pi'ens program må ikke bruge Bluetooth – se vejledningen"
STATE_NOT_PAIRED = "Ikke parret – se vejledningen"
STATE_NOT_FOUND = "Shellyen kan ikke findes over Bluetooth"
STATE_NO_RPC = "Shellyen tager ikke imod styring over Bluetooth – se vejledningen"
STATE_TIMEOUT = "Bluetooth svarer ikke (for længe om at svare)"
STATE_BUSY = "Bluetooth var optaget af et tjek – prøver igen"
STATE_BAD_REPLY = "Uventet svar over Bluetooth"
STATE_FAILED = "Bluetooth-forbindelsen fejlede"
STATE_BAD_MAC = "Shellyens Bluetooth-adresse er ugyldig"
STATE_CLOSED = "Bluetooth er lukket"


def load_bleak():
    """Import bleak; inside the gateway's virtualenv fall back to Debian's python3-bleak."""
    try:
        import bleak  # noqa: PLC0415 - optional, only when the Bluetooth reserve is on
    except ImportError:
        in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
        if not in_venv or not os.path.isdir(SYSTEM_PACKAGES) or SYSTEM_PACKAGES in sys.path:
            raise
        # The gateway runs in a virtualenv without the system packages; python3-bleak (apt) lives
        # there. Appended last, so nothing the virtualenv has is shadowed.
        sys.path.append(SYSTEM_PACKAGES)
        try:
            import bleak  # noqa: PLC0415
        except ImportError:
            sys.path.remove(SYSTEM_PACKAGES)
            raise
        LOG.info("Shelly Bluetooth: bleak %s from %s", getattr(bleak, "__version__", "?"), SYSTEM_PACKAGES)
    return bleak


def adapter_present() -> bool:
    """False when Linux shows no Bluetooth adapter (onboard Bluetooth switched off, no dongle)."""
    if not sys.platform.startswith("linux"):
        return True
    try:
        return any(name.startswith("hci") for name in os.listdir("/sys/class/bluetooth"))
    except OSError:
        return False


def classify(error: BaseException) -> str:
    """A bleak/D-Bus/asyncio error as plain Danish."""
    if isinstance(error, ShellyError):
        return str(error) or STATE_FAILED
    if isinstance(error, (asyncio.TimeoutError, TimeoutError)):
        return STATE_TIMEOUT
    if isinstance(error, ImportError):
        return STATE_NO_BLEAK
    name = type(error).__name__
    if name == "BleakDeviceNotFoundError":
        return STATE_NOT_FOUND
    parts = [str(part) for part in getattr(error, "args", ()) if part is not None]
    text = " ".join([name, str(error), *parts]).lower()
    if isinstance(error, PermissionError) or "accessdenied" in text or "access denied" in text:
        return STATE_NO_ACCESS
    if "no powered bluetooth adapters" in text or "notready" in text or "not ready" in text:
        return STATE_ADAPTER_OFF
    if "no bluetooth adapters" in text:
        return STATE_NO_ADAPTER
    if "org.bluez was not provided" in text or "serviceunknown" in text or "name has no owner" in text:
        return STATE_NO_SERVICE
    if isinstance(error, (FileNotFoundError, ConnectionRefusedError)):
        return STATE_NO_SERVICE  # no D-Bus system bus socket
    if any(word in text for word in ("authentication", "authorization", "encryption", "notpermitted",
                                     "not permitted", "notauthorized", "not authorized", "att error: 0x05",
                                     "att error: 0x08", "att error: 0x0f", "att error: 0x0c")):
        return STATE_NOT_PAIRED
    if "characteristic" in text and ("not found" in text or "could not be found" in text):
        return STATE_NO_RPC
    if "was not found" in text or "unknownobject" in text or "does not exist" in text:
        return STATE_NOT_FOUND
    return STATE_FAILED


class _Refused(ShellyRefused):
    """The Shelly answered with an RPC error: the connection is fine."""


def _complete_json(buffer: bytes | bytearray):
    """The answer if the buffer holds one whole JSON object (NUL/space padding allowed), else None."""
    try:
        text = bytes(buffer).decode("utf-8")
    except UnicodeDecodeError:
        return None
    text = text.strip("\x00 \t\r\n")
    if not text:
        return None
    try:
        value, end = json.JSONDecoder().raw_decode(text)
    except ValueError:
        return None
    if text[end:].strip("\x00 \t\r\n"):
        return None
    return value if isinstance(value, dict) else None


class ShellyBleRpc:
    """The Shelly's RPC over Bluetooth (see module doc). Never raises from ``__init__``."""

    channel = "bluetooth"

    def __init__(self, mac: str, *, budget_s: float = BLE_CALL_BUDGET_S, loader=None,
                 adapter_check=None, probe: bool = True, probe_first_s: float = PROBE_FIRST_S,
                 probe_ok_s: float = PROBE_OK_S, probe_fail_s: float = PROBE_FAIL_S,
                 probe_tick_s: float = PROBE_TICK_S, rx_poll_s: float = RX_POLL_S) -> None:
        self.budget_s = float(budget_s)
        self.loader = loader  # None: load_bleak / adapter_present, looked up when used
        self.adapter_check = adapter_check
        self.probe_first_s, self.probe_ok_s = float(probe_first_s), float(probe_ok_s)
        self.probe_fail_s, self.probe_tick_s = float(probe_fail_s), float(probe_tick_s)
        self.rx_poll_s = float(rx_poll_s)
        self._state: tuple[str, bool | None] = (STATE_STARTING, None)
        self._fatal: str | None = None
        self._closed = False
        self._close_lock = threading.Lock()
        self._bleak = None
        self._client = None
        self._connecting = None
        self._device = None
        self._alock: asyncio.Lock | None = None
        self._drops: set = set()
        self._probe_task = None
        self._last_activity: float | None = None
        self._next_id = 1
        self.whole_percent = False  # the firmware takes whole percent only (light_set_on; the driver keeps it in step)
        self.no_transition = False  # the firmware refused the explicit short transition (light_set_on)
        self.mac = ""
        try:
            self.mac = clean_mac(mac)
        except ValueError:
            self._fatal = STATE_BAD_MAC
        if not self.mac and self._fatal is None:
            self._fatal = STATE_BAD_MAC
        if self._fatal:
            self._state = (self._fatal, False)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._thread_main, args=(probe and self._fatal is None,),
                                        name="shelly-ble", daemon=True)
        self._thread.start()

    # ------------------------------------------------------------ status
    @property
    def state_text(self) -> str:
        """Plain Danish: how the Bluetooth reserve is doing."""
        return self._state[0]

    @property
    def state_ok(self) -> bool | None:
        """True: it worked last time; False: it does not work now (see state_text); None: not tried yet."""
        return self._state[1]

    def _set_state(self, text: str, ok: bool | None) -> None:
        changed = self._state != (text, ok)
        self._state = (text, ok)
        if changed:
            LOG.log(logging.INFO if ok is not False else logging.WARNING, "Shelly Bluetooth %s: %s",
                    self.mac or "?", text)

    # ------------------------------------------------------------- calls
    def set_on(self, brightness: float, toggle_after: int) -> dict:
        # 0.1 % as a JSON float, or a JSON integer once the firmware has refused decimals (shelly_valve).
        # With the explicit short transition (shelly_valve.SET_TRANSITION_S) unless the firmware refused it.
        def send(value, seconds, transition=None):
            params = {"id": 0, "on": True, "brightness": value, "toggle_after": seconds}
            if transition is not None:
                params["transition_duration"] = transition
            return self._call("Light.Set", params)
        return light_set_on(self, send, brightness, toggle_after)

    def set_off(self) -> dict:
        return self._call("Light.Set", {"id": 0, "on": False})

    def status(self) -> dict[str, object]:
        return parse_status(self._call("Light.GetStatus", {"id": 0}))

    def _call(self, method: str, params: dict) -> dict:
        """One call from another thread, at most budget_s long; ShellyError on any failure."""
        if self._closed:
            raise ShellyError(STATE_CLOSED)
        if self._fatal:
            raise ShellyError(self._fatal)
        try:
            future = asyncio.run_coroutine_threadsafe(
                self._rpc(method, params, max(0.5, self.budget_s - SYNC_MARGIN_S)), self._loop)
        except RuntimeError as error:  # the loop is closed
            raise ShellyError(STATE_CLOSED) from error
        try:
            return future.result(timeout=self.budget_s)
        except ShellyError:
            raise
        except concurrent.futures.CancelledError as error:
            raise ShellyError(STATE_CLOSED) from error
        except (concurrent.futures.TimeoutError, TimeoutError) as error:
            future.cancel()
            self._set_state(STATE_TIMEOUT, False)
            raise ShellyError(STATE_TIMEOUT) from error
        except Exception as error:  # noqa: BLE001 - every failure is a ShellyError
            raise ShellyError(classify(error)) from error

    # ------------------------------------------------------- loop thread
    def _thread_main(self, probe: bool) -> None:
        asyncio.set_event_loop(self._loop)
        if self._fatal is None:
            try:
                self._bleak = (self.loader or load_bleak)()
            except Exception as error:  # noqa: BLE001 - ImportError or a broken install: no Bluetooth
                LOG.warning("Shelly Bluetooth reserve: bleak is not available (%s)", error)
                self._set_state(STATE_NO_BLEAK, False)
                self._fatal = STATE_NO_BLEAK
        if probe and self._fatal is None and not self._closed:
            self._probe_task = self._loop.create_task(self._probe_loop())
        try:
            self._loop.run_forever()
        finally:
            pending = [task for task in asyncio.all_tasks(self._loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                try:
                    self._loop.run_until_complete(asyncio.wait(pending, timeout=1.0))
                except Exception:  # noqa: BLE001 - shutting down
                    LOG.debug("Shelly Bluetooth: tasks did not stop cleanly", exc_info=True)
            self._loop.close()

    async def _rpc(self, method: str, params: dict, budget: float) -> dict:
        """One request and its answer inside the loop, with the whole call bounded by ``budget``."""
        if self._fatal:
            raise ShellyError(self._fatal)
        if self._closed:
            raise ShellyError(STATE_CLOSED)
        loop = asyncio.get_running_loop()
        self._last_activity = loop.time()
        if self._alock is None:
            self._alock = asyncio.Lock()
        turn = {"has_lock": False}
        try:
            result = await asyncio.wait_for(self._locked(method, params, loop.time() + budget, turn), budget)
        except _Refused:
            raise
        except (asyncio.TimeoutError, TimeoutError, asyncio.CancelledError) as error:
            # Timed out while still waiting for the background check: the connection itself is fine.
            if turn["has_lock"]:
                self._broken(STATE_TIMEOUT)
            if isinstance(error, asyncio.CancelledError):
                raise
            raise ShellyError(STATE_TIMEOUT if turn["has_lock"] else STATE_BUSY) from error
        except ShellyError as error:
            self._broken(str(error))
            raise
        except Exception as error:  # noqa: BLE001 - bleak/D-Bus errors in plain Danish
            text = classify(error)
            LOG.debug("Shelly Bluetooth %s failed: %r", method, error)
            self._broken(text)
            raise ShellyError(text) from error
        self._last_activity = loop.time()
        self._set_state(STATE_CONNECTED, True)
        return result

    async def _locked(self, method: str, params: dict, deadline: float, turn: dict) -> dict:
        async with self._alock:
            turn["has_lock"] = True
            client = await self._ensure_connected(deadline)
            return await self._exchange(client, method, params)

    def _broken(self, text: str) -> None:
        """A failed call: show why and drop the connection (in the background), so the next call starts clean."""
        if self._fatal:
            text = self._fatal
        self._set_state(text, False)
        clients = [c for c in (self._client, self._connecting) if c is not None]
        self._client = self._connecting = None
        for client in clients:
            self._drop(client)

    def _drop(self, client) -> None:
        if self._closed:
            return  # close() disconnects what is left
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._disconnect(client))
        self._drops.add(task)
        task.add_done_callback(self._drops.discard)

    @staticmethod
    async def _disconnect(client) -> None:
        try:
            await asyncio.wait_for(client.disconnect(), DISCONNECT_WAIT_S)
        except Exception:  # noqa: BLE001 - it is going away anyway
            LOG.debug("Shelly Bluetooth disconnect failed", exc_info=True)

    def _on_disconnected(self, client) -> None:
        if client is self._client:
            self._client = None
            if self._state[1] is True:
                self._set_state(STATE_READY, True)

    async def _ensure_connected(self, deadline: float):
        loop = asyncio.get_running_loop()
        client = self._client
        if client is not None:
            if getattr(client, "is_connected", False):
                return client
            self._client = None
        if not (self.adapter_check or adapter_present)():
            raise ShellyError(STATE_NO_ADAPTER)
        if self._drops:
            await asyncio.wait(list(self._drops), timeout=max(0.05, min(DISCONNECT_WAIT_S, deadline - loop.time())))
        bleak = self._bleak
        device = self._device
        if device is None:
            seconds = max(0.5, min(SCAN_MAX_S, deadline - loop.time() - 0.5))
            device = await bleak.BleakScanner.find_device_by_address(self.mac, timeout=seconds)
            if device is None:
                raise ShellyError(STATE_NOT_FOUND)
            self._device = device
        client = bleak.BleakClient(device, disconnected_callback=self._on_disconnected)
        self._connecting = client
        try:
            await client.connect(timeout=max(0.5, deadline - loop.time()))
        except BaseException as error:
            self._connecting = None
            if not isinstance(error, (asyncio.TimeoutError, TimeoutError, asyncio.CancelledError)):
                self._device = None  # look for it afresh next time (removed from the Pi, new address, ...)
            self._drop(client)
            raise
        self._connecting = None
        services = getattr(client, "services", None)
        missing = services is None or any(services.get_characteristic(uuid) is None
                                          for uuid in (DATA_UUID, TX_CTL_UUID, RX_CTL_UUID))
        self._client = client
        if missing:
            raise ShellyError(STATE_NO_RPC)
        if self._state[1] is not True:
            self._set_state(STATE_CONNECTED, True)
        return client

    def _request_id(self) -> int:
        rid = self._next_id
        self._next_id = 1 if rid >= 2**31 - 1 else rid + 1
        return rid

    async def _exchange(self, client, method: str, params: dict) -> dict:
        rid = self._request_id()
        frame = json.dumps({"id": rid, "src": "dantherm-control", "method": method, "params": params},
                           separators=(",", ":")).encode("utf-8")
        await client.write_gatt_char(TX_CTL_UUID, len(frame).to_bytes(4, "big"), response=True)
        await client.write_gatt_char(DATA_UUID, frame, response=True)
        expected = await self._answer_length(client)
        reply = await self._read_answer(client, expected)
        if reply.get("id") != rid:
            LOG.warning("Shelly Bluetooth: answer id %r for request %d", reply.get("id"), rid)
            raise ShellyError(STATE_BAD_REPLY)
        error = reply.get("error")
        if error is not None:
            if isinstance(error, dict):
                raise _Refused(error.get("code"), error.get("message"))
            raise _Refused(None, error)
        result = reply.get("result")
        if isinstance(result, dict):
            return result
        if method.endswith(".Set"):
            return {}  # Light.Set answers null on success
        raise ShellyError(STATE_BAD_REPLY)

    async def _answer_length(self, client) -> int:
        for _ in range(RX_POLL_MAX):
            raw = bytes(await client.read_gatt_char(RX_CTL_UUID) or b"")
            if len(raw) > 4:
                raise ShellyError(STATE_BAD_REPLY)
            length = int.from_bytes(raw, "big") if raw else 0
            if length > MAX_RESPONSE_BYTES:
                raise ShellyError(STATE_BAD_REPLY)
            if length > 0:
                return length
            await asyncio.sleep(self.rx_poll_s)
        raise ShellyError(STATE_TIMEOUT)

    async def _read_answer(self, client, expected: int) -> dict:
        """Chunks until the announced length; tolerant of a wrong length when the JSON is whole."""
        buffer = bytearray()
        empty = extra = 0
        while True:
            if len(buffer) >= expected:
                reply = _complete_json(buffer)
                if reply is not None:
                    if len(buffer) != expected:
                        LOG.debug("Shelly Bluetooth: %d bytes for an announced %d", len(buffer), expected)
                    return reply
                extra += 1
                if extra > EXTRA_READS_MAX:
                    raise ShellyError(STATE_BAD_REPLY)
            chunk = bytes(await client.read_gatt_char(DATA_UUID) or b"")
            if not chunk:
                if not buffer:  # not ready yet
                    empty += 1
                    if empty > EMPTY_READ_MAX:
                        raise ShellyError(STATE_TIMEOUT)
                    await asyncio.sleep(self.rx_poll_s)
                    continue
                reply = _complete_json(buffer)  # shorter than announced, but whole
                if reply is not None:
                    LOG.debug("Shelly Bluetooth: %d bytes for an announced %d", len(buffer), expected)
                    return reply
                raise ShellyError(STATE_BAD_REPLY)
            buffer.extend(chunk)
            if len(buffer) > MAX_RESPONSE_BYTES:
                raise ShellyError(STATE_BAD_REPLY)

    async def _probe_loop(self) -> None:
        """Check the connection shortly after start and then when nothing else has used it for a while."""
        loop = asyncio.get_running_loop()
        await asyncio.sleep(self.probe_first_s)
        while not self._closed:
            interval = self.probe_ok_s if self._state[1] is True else self.probe_fail_s
            last = self._last_activity
            if last is None or loop.time() - last >= interval:
                try:
                    await self._rpc("Light.GetStatus", {"id": 0}, PROBE_BUDGET_S)
                except ShellyError:
                    pass
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - the check never ends the thread
                    LOG.debug("Shelly Bluetooth check failed", exc_info=True)
            await asyncio.sleep(self.probe_tick_s)

    # ------------------------------------------------------------ close
    async def _shutdown(self) -> None:
        if self._probe_task is not None:
            self._probe_task.cancel()
        clients = [c for c in (self._client, self._connecting) if c is not None]
        self._client = self._connecting = None
        for client in clients:
            await self._disconnect(client)

    def close(self) -> None:
        """Disconnect and stop the thread (bounded; safe from any thread, more than once)."""
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        loop, thread = self._loop, self._thread
        if not thread.is_alive() or loop.is_closed():
            return
        try:
            future = asyncio.run_coroutine_threadsafe(self._shutdown(), loop)
            future.result(timeout=CLOSE_WAIT_S)
        except Exception:  # noqa: BLE001 - closing never stops the caller
            LOG.debug("Shelly Bluetooth close: disconnect did not finish", exc_info=True)
        try:
            loop.call_soon_threadsafe(loop.stop)
        except RuntimeError:
            return
        if thread is not threading.current_thread():
            thread.join(CLOSE_WAIT_S)


ShellyBle = ShellyBleRpc  # the name shelly_valve.default_transports looked for first

__all__ = ["DATA_UUID", "RX_CTL_UUID", "SERVICE_UUID", "STATE_CONNECTED", "STATE_NOT_PAIRED", "STATE_NO_ADAPTER",
           "STATE_NO_BLEAK", "STATE_OFF", "STATE_READY", "TX_CTL_UUID", "ShellyBle", "ShellyBleRpc", "adapter_present",
           "classify", "load_bleak"]
