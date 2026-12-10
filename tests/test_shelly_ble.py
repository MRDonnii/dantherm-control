"""The Shelly Bluetooth reserve (gateway/shelly_ble.py, 1.14.0-beta.8) against a fake bleak."""
import asyncio
import json
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gateway"))

import shelly_ble  # noqa: E402

shelly_ble.LOG.setLevel(50)  # the state changes are logged as warnings; keep the test output clean
from shelly_ble import (DATA_UUID, RX_CTL_UUID, STATE_BAD_REPLY, STATE_CONNECTED, STATE_NO_ADAPTER,  # noqa: E402
                        STATE_NO_BLEAK, STATE_NO_RPC, STATE_NOT_FOUND, STATE_NOT_PAIRED, STATE_READY, STATE_TIMEOUT,
                        TX_CTL_UUID, ShellyBleRpc, classify)
from shelly_valve import (READBACK_AFTER_S, ShellyError, ShellyRpc, ShellyValveDriver, ValveLink,  # noqa: E402
                          default_transports)

MAC = "AA:BB:CC:DD:EE:FF"
STATUS = {"id": 0, "source": "init", "output": True, "brightness": 14.6, "timer_started_at": 1796838825.39,
          "timer_duration": 90.0, "temperature": {"tC": 43.6, "tF": 110.5}, "apower": 1.8, "voltage": 228.7,
          "current": 0.012, "aenergy": {"total": 1.234, "by_minute": [0.0, 0.0, 0.0], "minute_ts": 1796838840}}


class BleakDBusError(Exception):
    """Named like bleak's, so classify() sees the same type name."""


class BleakDeviceNotFoundError(Exception):
    pass


class FakeShelly:
    """The Shelly's GATT side: tx_ctl/data/rx_ctl with knobs for the odd cases."""

    def __init__(self):
        self.on, self.brightness = False, 0.0
        self.requests = []
        self.chunk = 20
        self.not_ready = 0          # rx_ctl reads that say 0 before the length
        self.empty_first = 0        # empty data reads before the first chunk
        self.length_delta = 0       # announced length minus the real one
        self.truncate = 0           # bytes cut off the end of the answer
        self.id_delta = 0
        self.error = None           # answer with an RPC error
        self.whole_only = False     # firmware 2.x: a decimal brightness is refused with -103
        self.null_set = False       # Light.Set answers "result": null (as the Gen3 dimmer documents)
        self.null_status = False
        self.read_delay = 0.0
        self.connect_delay = 0.0
        self.connect_error = None
        self.write_error = None
        self.found = True
        self.characteristics = {DATA_UUID, TX_CTL_UUID, RX_CTL_UUID}
        self.clients = []
        self.scans = 0
        self._out = b""
        self._rx_reads = 0
        self._empty = 0
        self.tx_lengths = []

    def answer(self, request):
        method, params = request["method"], request.get("params") or {}
        if self.error:
            return {"id": request["id"] + self.id_delta, "src": "shelly", "error": self.error}
        if method == "Light.Set" and self.whole_only and not isinstance(params.get("brightness", 0), int):
            return {"id": request["id"], "src": "shelly", "error": {
                "code": -103, "message": "Invalid argument 'brightness': should be a valid integer!"}}
        if method == "Light.Set":
            was_on = self.on
            self.on = bool(params.get("on"))
            if "brightness" in params:
                self.brightness = params["brightness"]
            result = None if self.null_set else {"was_on": was_on}
        elif method == "Light.GetStatus":
            result = None if self.null_status else {**STATUS, "output": self.on, "brightness": self.brightness}
        else:
            return {"id": request["id"], "error": {"code": 404, "message": "No handler"}}
        return {"id": request["id"] + self.id_delta, "src": "shelly", "dst": request.get("src"), "result": result}

    def write(self, uuid, data):
        if self.write_error:
            raise self.write_error
        if uuid == TX_CTL_UUID:
            self.tx_lengths.append(int.from_bytes(bytes(data), "big"))
            return
        if uuid != DATA_UUID:
            raise BleakDBusError("org.bluez.Error.NotSupported", ["write"])
        request = json.loads(bytes(data))
        self.requests.append(request)
        body = json.dumps(self.answer(request)).encode()
        self._real = len(body)
        self._out = body[:len(body) - self.truncate] if self.truncate else body
        self._rx_reads = 0
        self._empty = 0

    def read(self, uuid):
        if uuid == RX_CTL_UUID:
            self._rx_reads += 1
            if self._rx_reads <= self.not_ready:
                return bytearray(4)
            return bytearray((self._real + self.length_delta).to_bytes(4, "big"))
        if self._empty < self.empty_first:
            self._empty += 1
            return bytearray()
        chunk, self._out = self._out[:self.chunk], self._out[self.chunk:]
        return bytearray(chunk)


def fake_bleak(shelly):
    class Services:
        def get_characteristic(self, uuid):
            return object() if uuid in shelly.characteristics else None

    class Client:
        def __init__(self, device, disconnected_callback=None, **kwargs):
            self.device, self.callback = device, disconnected_callback
            self.is_connected = False
            self.services = None
            self.disconnects = 0
            shelly.clients.append(self)

        async def connect(self, timeout=10.0):
            if shelly.connect_delay:
                await asyncio.sleep(shelly.connect_delay)
            if shelly.connect_error:
                raise shelly.connect_error
            self.is_connected, self.services = True, Services()
            return True

        async def disconnect(self):
            self.disconnects += 1
            self.is_connected = False
            return True

        def drop(self):
            """The Shelly ends the connection."""
            self.is_connected = False
            if self.callback:
                self.callback(self)

        async def write_gatt_char(self, uuid, data, response=False):
            assert self.is_connected and response is True
            shelly.write(uuid, data)

        async def read_gatt_char(self, uuid):
            assert self.is_connected
            if shelly.read_delay:
                await asyncio.sleep(shelly.read_delay)
            return shelly.read(uuid)

    class Scanner:
        @classmethod
        async def find_device_by_address(cls, address, timeout=10.0, **kwargs):
            shelly.scans += 1
            return types.SimpleNamespace(address=address, details={"path": "/org/bluez/hci0/dev_x"}) \
                if shelly.found else None

    return types.SimpleNamespace(BleakClient=Client, BleakScanner=Scanner, __version__="0.20.2")


class BleTestCase(unittest.TestCase):
    def make(self, shelly=None, **kw):
        self.shelly = shelly or FakeShelly()
        options = {"loader": lambda: fake_bleak(self.shelly), "adapter_check": lambda: True, "probe": False,
                   "budget_s": 1.5, "rx_poll_s": 0.001, **kw}
        ble = ShellyBleRpc(MAC, **options)
        self.addCleanup(ble.close)
        return ble


class FramingTests(BleTestCase):
    def test_set_on_writes_length_then_frame_with_one_decimal(self):
        ble = self.make()
        self.assertEqual(ble.channel, "bluetooth")
        self.assertEqual(ble.set_on(14.64, 90), {"was_on": False})
        request = self.shelly.requests[-1]
        self.assertEqual((request["method"], request["params"]),
                         ("Light.Set", {"id": 0, "on": True, "brightness": 14.6, "toggle_after": 90,
                                       "transition_duration": 0.5}))
        frame = json.dumps(request, separators=(",", ":")).encode()
        self.assertEqual(self.shelly.tx_lengths[-1], len(frame))
        self.assertEqual(ble.state_text, STATE_CONNECTED)
        self.assertIs(ble.state_ok, True)
        self.assertEqual(ble.set_off(), {"was_on": True})
        self.assertEqual(self.shelly.requests[-1]["params"], {"id": 0, "on": False})

    def test_status_over_many_chunks_after_not_ready(self):
        ble = self.make()
        ble.set_on(25.0, 90)
        self.shelly.not_ready, self.shelly.empty_first, self.shelly.chunk = 3, 2, 7
        status = ble.status()
        self.assertEqual((status["output"], status["brightness"], status["apower"], status["temperature"]),
                         (True, 25.0, 1.8, 43.6))
        self.assertEqual(status["timer_duration"], 90.0)

    def test_request_ids_increase_and_one_connection_is_kept(self):
        ble = self.make()
        for _ in range(3):
            ble.status()
        ids = [r["id"] for r in self.shelly.requests]
        self.assertEqual(ids, sorted(set(ids)))
        self.assertEqual((len(self.shelly.clients), self.shelly.scans), (1, 1))

    def test_longer_announced_length_but_whole_json_is_accepted(self):
        ble = self.make()
        self.shelly.length_delta = 25
        self.assertEqual(ble.status()["output"], False)

    def test_shorter_announced_length_reads_on_until_whole(self):
        ble = self.make()
        self.shelly.length_delta = -30
        self.assertEqual(ble.status()["brightness"], 0.0)

    def test_cut_off_answer_fails_and_reconnects_next_time(self):
        ble = self.make()
        ble.status()
        self.shelly.truncate = 5
        with self.assertRaises(ShellyError) as caught:
            ble.status()
        self.assertEqual(str(caught.exception), STATE_BAD_REPLY)
        self.assertEqual((ble.state_text, ble.state_ok), (STATE_BAD_REPLY, False))
        self.shelly.truncate = 0
        ble.status()
        self.assertEqual(len(self.shelly.clients), 2)  # a fresh connection after the bad one
        self.assertEqual(ble.state_text, STATE_CONNECTED)

    def test_light_set_answering_null_is_done_but_status_must_have_values(self):
        ble = self.make()
        self.shelly.null_set = True
        self.assertEqual(ble.set_on(15.0, 90), {})
        self.assertTrue(self.shelly.on)
        self.assertEqual(ble.set_off(), {})
        self.assertFalse(self.shelly.on)
        self.shelly.null_status = True
        with self.assertRaises(ShellyError):
            ble.status()

    def test_wrong_answer_id_is_refused(self):
        ble = self.make()
        self.shelly.id_delta = 1
        with self.assertRaises(ShellyError) as caught:
            ble.set_on(15.0, 90)
        self.assertEqual(str(caught.exception), STATE_BAD_REPLY)
        self.shelly.id_delta = 0
        ble.set_on(15.0, 90)
        self.assertEqual(len(self.shelly.clients), 2)

    def test_rpc_error_keeps_the_connection(self):
        ble = self.make()
        ble.status()
        self.shelly.error = {"code": -105, "message": "Argument 'id', value 0 not found!"}
        with self.assertRaises(ShellyError) as caught:
            ble.set_on(15.0, 90)
        self.assertIn("Shellyen afviste kaldet", str(caught.exception))
        self.assertEqual((caught.exception.code, ble.whole_percent, len(self.shelly.requests)), (-105, False, 2))
        self.assertEqual((ble.state_text, len(self.shelly.clients)), (STATE_CONNECTED, 1))

    def test_whole_percent_firmware_is_retried_at_once_and_remembered(self):
        ble = self.make()
        self.shelly.whole_only = True
        self.assertFalse(ble.whole_percent)
        self.assertEqual(ble.set_on(14.6, 90), {"was_on": False})
        self.assertTrue(ble.whole_percent)
        ble.set_on(14.4, 90)
        sent = [request["params"]["brightness"] for request in self.shelly.requests]
        self.assertEqual(sent, [14.6, 15, 14])
        self.assertEqual([type(value) for value in sent[1:]], [int, int])  # JSON integers, not 15.0
        self.assertEqual((ble.state_text, len(self.shelly.clients)), (STATE_CONNECTED, 1))

    def test_firmware_1x_keeps_tenths(self):
        ble = self.make()
        ble.set_on(14.6, 90)
        ble.set_on(15.0, 90)
        self.assertEqual([request["params"]["brightness"] for request in self.shelly.requests], [14.6, 15.0])
        self.assertIsInstance(self.shelly.requests[-1]["params"]["brightness"], float)
        self.assertFalse(ble.whole_percent)

    def test_bad_values_are_refused_before_any_call(self):
        ble = self.make()
        for value in (0.5, 100.5, float("nan"), None):
            with self.assertRaises(ValueError):
                ble.set_on(value, 90)
        with self.assertRaises(ValueError):
            ble.set_on(15.0, 1)
        self.assertEqual(self.shelly.requests, [])


class FailureTests(BleTestCase):
    def assert_fails(self, call, text, within=2.0):
        started = time.monotonic()
        with self.assertRaises(ShellyError) as caught:
            call()
        self.assertEqual(str(caught.exception), text)
        self.assertLess(time.monotonic() - started, within)

    def test_slow_answer_is_cut_at_the_budget(self):
        ble = self.make(budget_s=0.6)
        ble.status()
        self.shelly.read_delay = 5.0
        self.assert_fails(ble.status, STATE_TIMEOUT, within=0.9)
        self.assertEqual((ble.state_text, ble.state_ok), (STATE_TIMEOUT, False))
        self.shelly.read_delay = 0.0
        ble.status()  # reconnects
        self.assertEqual(ble.state_text, STATE_CONNECTED)

    def test_slow_connect_is_cut_at_the_budget(self):
        shelly = FakeShelly()
        shelly.connect_delay = 5.0
        ble = self.make(shelly, budget_s=0.6)
        self.assert_fails(ble.set_off, STATE_TIMEOUT, within=0.9)

    def test_missing_bleak(self):
        def loader():
            raise ImportError("No module named 'bleak'")
        ble = self.make(loader=loader)
        self.assert_fails(ble.status, STATE_NO_BLEAK, within=1.0)
        self.assertEqual((ble.state_text, ble.state_ok), (STATE_NO_BLEAK, False))
        self.assert_fails(ble.set_off, STATE_NO_BLEAK, within=0.1)

    def test_no_adapter(self):
        ble = self.make(adapter_check=lambda: False)
        self.assert_fails(ble.status, STATE_NO_ADAPTER)
        self.assertEqual(ble.state_text, "Bluetooth mangler på Pi'en – se vejledningen")

    def test_not_paired(self):
        shelly = FakeShelly()
        shelly.write_error = BleakDBusError("org.bluez.Error.NotPermitted", ["Insufficient authentication"])
        ble = self.make(shelly)
        self.assert_fails(ble.status, STATE_NOT_PAIRED)
        self.assertEqual(ble.state_text, "Ikke parret – se vejledningen")

    def test_rpc_not_offered(self):
        shelly = FakeShelly()
        shelly.characteristics = {DATA_UUID}
        ble = self.make(shelly)
        self.assert_fails(ble.status, STATE_NO_RPC)

    def test_not_found_then_found(self):
        shelly = FakeShelly()
        shelly.found = False
        ble = self.make(shelly)
        self.assert_fails(ble.status, STATE_NOT_FOUND)
        shelly.found = True
        ble.status()
        self.assertEqual(ble.state_text, STATE_CONNECTED)

    def test_connect_error_forgets_the_device(self):
        shelly = FakeShelly()
        shelly.connect_error = BleakDeviceNotFoundError("Device with address AA:BB:CC:DD:EE:FF was not found.")
        ble = self.make(shelly)
        self.assert_fails(ble.status, STATE_NOT_FOUND)
        shelly.connect_error = None
        ble.status()
        self.assertEqual(shelly.scans, 2)

    def test_reconnects_after_the_shelly_drops_the_connection(self):
        ble = self.make()
        ble.status()
        client = self.shelly.clients[-1]
        ble._loop.call_soon_threadsafe(client.drop)
        deadline = time.monotonic() + 1.0
        while ble.state_text != STATE_READY and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual((ble.state_text, ble.state_ok), (STATE_READY, True))
        ble.status()
        self.assertEqual((len(self.shelly.clients), self.shelly.scans), (2, 1))  # the known device, no new scan

    def test_invalid_mac_never_starts(self):
        ble = ShellyBleRpc("AA-BB", loader=lambda: self.fail("no import"), probe=False)
        self.addCleanup(ble.close)
        with self.assertRaises(ShellyError):
            ble.status()
        self.assertIs(ble.state_ok, False)

    def test_close_is_safe_and_final(self):
        ble = self.make()
        ble.status()
        client = self.shelly.clients[-1]
        ble.close()
        ble.close()
        self.assertFalse(client.is_connected)
        self.assertFalse(ble._thread.is_alive())
        self.assert_fails(ble.status, "Bluetooth er lukket", within=0.1)

    def test_classify(self):
        cases = [
            (BleakDBusError("org.bluez.Error.Failed", ["Operation failed with ATT error: 0x05"]), STATE_NOT_PAIRED),
            (BleakDBusError("org.freedesktop.DBus.Error.AccessDenied", ["Rejected send message"]),
             shelly_ble.STATE_NO_ACCESS),
            (Exception("No Bluetooth adapters found."), STATE_NO_ADAPTER),
            (Exception("No powered Bluetooth adapters found."), shelly_ble.STATE_ADAPTER_OFF),
            (BleakDBusError("org.freedesktop.DBus.Error.ServiceUnknown",
                            ["The name org.bluez was not provided by any .service files"]),
             shelly_ble.STATE_NO_SERVICE),
            (FileNotFoundError(2, "No such file or directory"), shelly_ble.STATE_NO_SERVICE),
            (Exception(f"Characteristic {DATA_UUID} was not found!"), STATE_NO_RPC),
            (asyncio.TimeoutError(), STATE_TIMEOUT),
            (ImportError("bleak"), STATE_NO_BLEAK),
            (RuntimeError("something else"), shelly_ble.STATE_FAILED),
        ]
        for error, text in cases:
            self.assertEqual(classify(error), text, error)


class ProbeTests(BleTestCase):
    def wait_for(self, ble, text):
        deadline = time.monotonic() + 2.0
        while ble.state_text != text and time.monotonic() < deadline:
            time.sleep(0.01)
        return ble.state_text

    def test_check_shows_connected_before_any_call(self):
        ble = self.make(probe=True, probe_first_s=0.01, probe_tick_s=0.01)
        self.assertEqual(self.wait_for(ble, STATE_CONNECTED), STATE_CONNECTED)
        self.assertEqual(self.shelly.requests[0]["method"], "Light.GetStatus")

    def test_check_shows_not_paired(self):
        shelly = FakeShelly()
        shelly.write_error = BleakDBusError("org.bluez.Error.Failed", ["Operation failed with ATT error: 0x05"])
        ble = self.make(shelly, probe=True, probe_first_s=0.01, probe_tick_s=0.01)
        self.assertEqual(self.wait_for(ble, STATE_NOT_PAIRED), STATE_NOT_PAIRED)


class FailingWifi:
    channel = "wifi"

    def __init__(self):
        self.fail = True
        self.calls = 0

    def _go(self, answer):
        self.calls += 1
        if self.fail:
            raise ShellyError("Shellyen kan ikke nås")
        return answer

    def set_on(self, brightness, toggle_after):
        return self._go({"was_on": False})

    def set_off(self):
        return self._go({"was_on": True})

    def status(self):
        return self._go({"output": True, "brightness": 15.0, "timer_duration": 90.0, "temperature": 40.0,
                         "apower": 1.8, "errors": []})


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class DriverWithBluetoothTests(BleTestCase):
    """The driver with a WiFi transport that fails and the real Bluetooth transport on a fake bleak."""

    def setUp(self):
        self.clock = Clock()
        self.link = ValveLink(clock=self.clock)
        self.wifi = FailingWifi()
        self.ble = self.make()
        self.driver = ShellyValveDriver(self.link, transport_factory=lambda host, mac: [self.wifi, self.ble],
                                        clock=self.clock)

    def tick(self, seconds=1.0, percent=15.0):
        self.clock.now += seconds
        self.link.want(percent, host="192.168.1.50", ble_mac=MAC, watchdog_s=90, renew_s=20, session=1)
        self.driver.run_pass()
        return self.link.status()

    def test_wifi_down_bluetooth_up_counts_as_success(self):
        self.tick()  # transports made
        status = self.tick()
        self.assertEqual(self.shelly.requests[-1]["params"], {"id": 0, "on": True, "brightness": 15.0,
                                                              "toggle_after": 90, "transition_duration": 0.5})
        self.assertEqual((status["online"], status["failures"], status["channel"], status["is_on"]),
                         (True, 0, "bluetooth", True))
        self.assertEqual(status["ble_state"], "Bluetooth bruges, fordi WiFi ikke svarer")
        status = self.tick(seconds=READBACK_AFTER_S)
        self.assertEqual((status["brightness"], status["relay_ok"], status["ok_readbacks"]), (15.0, True, 1))
        # WiFi back: the reserve is only a reserve again and shows its own state.
        self.wifi.fail = False
        status = self.tick(seconds=20)
        self.assertEqual((status["channel"], status["ble_state"]), ("wifi", STATE_CONNECTED))

    def test_both_down_is_one_failed_pass(self):
        self.tick()
        self.shelly.write_error = BleakDBusError("org.bluez.Error.Failed", ["Operation failed with ATT error: 0x05"])
        status = self.tick()
        self.assertEqual((status["online"], status["failures"]), (False, 1))
        self.assertIn("Ikke parret", status["error"])
        self.assertEqual(status["ble_state"], STATE_NOT_PAIRED)

    def test_pass_stays_bounded_when_bluetooth_hangs(self):
        self.tick()
        self.shelly.connect_delay = 30.0
        started = time.monotonic()
        status = self.tick()
        self.assertLess(time.monotonic() - started, self.ble.budget_s + 0.5)
        self.assertEqual(status["failures"], 1)


class FactoryTests(unittest.TestCase):
    def test_bluetooth_only_when_switched_on(self):
        self.assertEqual([t.channel for t in default_transports("192.168.1.50", None)], ["wifi"])

        def no_bleak():
            raise ImportError("bleak")
        with mock.patch.object(shelly_ble, "load_bleak", no_bleak):
            transports = default_transports("192.168.1.50", MAC)
            try:
                self.assertIsInstance(transports[0], ShellyRpc)
                self.assertIsInstance(transports[1], ShellyBleRpc)
                with self.assertRaises(ShellyError):
                    transports[1].status()
                self.assertEqual(transports[1].state_text, STATE_NO_BLEAK)
            finally:
                transports[1].close()

    def test_status_says_off_when_bluetooth_is_not_chosen(self):
        from afterheat_valve import ValveSettings, ValveSupervisor
        supervisor = ValveSupervisor()
        supervisor.settings = ValveSettings.from_config({"afterheat_shelly_host": "192.168.1.50"})
        status = supervisor._status({"host": "192.168.1.50"}, None, None)
        self.assertEqual(status["afterheat_shelly_ble_state"], "Ikke slået til")
        self.assertIsNone(supervisor._status({}, None, None)["afterheat_shelly_ble_state"])


if __name__ == "__main__":
    unittest.main()
