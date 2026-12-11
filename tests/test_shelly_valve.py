"""The Shelly client, link and driver thread for the afterheat valve (gateway/shelly_valve.py, 1.14.0-beta.8)."""
import io
import json
import socket
import sys
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gateway"))

from shelly_valve import (HOST_ERROR, READBACK_AFTER_S, RETRY_S, WISH_STALE_S, ShellyError,  # noqa: E402
                          ShellyRefused, ShellyRpc, ShellyValveDriver, ValveLink, clean_host, clean_mac,
                          light_set_on, parse_status, round_whole)

HOST = "192.168.1.50"
STATUS = {"id": 0, "output": True, "brightness": 25.0, "timer_started_at": 1796838825.39, "timer_duration": 300.0,
          "temperature": {"tC": 43.6}, "apower": 1.8, "current": 0.012, "voltage": 228.7}


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    def __init__(self, answers):
        self.answers = list(answers)
        self.urls = []

    def open(self, url, timeout):
        self.urls.append((url, timeout))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return FakeResponse(answer if isinstance(answer, bytes) else json.dumps(answer).encode())


# Firmware 2.2.0 (live 2026-12-09) refuses a decimal opening.
REFUSED_103 = {"code": -103, "message": "Invalid argument 'brightness': should be a valid integer!"}
MAC = "AA:BB:CC:DD:EE:FF"


def http_refusal(body):
    """An RPC error over HTTP GET: an error status with the JSON error as the body."""
    return HTTPError("u", 500, "Internal Server Error", {}, io.BytesIO(json.dumps(body).encode()))


def brightness_sent(opener):
    return [url.split("brightness=")[1].split("&")[0] for url, _t in opener.urls]


class RpcTests(unittest.TestCase):
    def test_urls_and_answers(self):
        opener = FakeOpener([{"was_on": False}, {"was_on": True}, STATUS])
        rpc = ShellyRpc(HOST, opener=opener)
        rpc.set_on(14.6, 90)
        rpc.set_off()
        status = rpc.status()
        self.assertEqual([url for url, _t in opener.urls], [
            f"http://{HOST}/rpc/Light.Set?id=0&on=true&brightness=14.6&toggle_after=90&transition_duration=0.5",
            f"http://{HOST}/rpc/Light.Set?id=0&on=false",
            f"http://{HOST}/rpc/Light.GetStatus?id=0"])
        self.assertTrue(all(timeout == 2.5 for _u, timeout in opener.urls))
        self.assertEqual(status, {"output": True, "brightness": 25.0, "timer_duration": 300.0, "temperature": 43.6,
                                  "apower": 1.8, "errors": []})

    def test_one_decimal(self):
        opener = FakeOpener([{}, {}])
        rpc = ShellyRpc(HOST, opener=opener)
        rpc.set_on(1, 60)
        rpc.set_on(14.64, 60)
        self.assertIn("brightness=1.0&", opener.urls[0][0])
        self.assertIn("brightness=14.6&", opener.urls[1][0])

    def test_light_set_answering_null_or_nothing_is_done(self):
        # Gen2+/Gen3 Light.Set answers ``null`` on success (Switch.Set is the one with was_on).
        opener = FakeOpener([b"null", b"", b"null"])
        rpc = ShellyRpc(HOST, opener=opener)
        self.assertEqual(rpc.set_on(14.6, 90), {})
        self.assertEqual(rpc.set_off(), {})
        with self.assertRaises(ShellyError):
            rpc.status()  # a status must have values
        for answer in (HTTPError("u", 500, "x", {}, None), b"not json", {"code": -103, "message": "Bad"}):
            with self.subTest(answer=answer), self.assertRaises(ShellyError):
                ShellyRpc(HOST, opener=FakeOpener([answer])).set_off()

    def test_zero_and_over_100_are_refused(self):
        rpc = ShellyRpc(HOST, opener=FakeOpener([]))
        for bad in (0, 0.9, 100.1, 101, float("nan"), None, True, "14"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rpc.set_on(bad, 90)
        with self.assertRaises(ValueError):
            rpc.set_on(20, 0)

    def test_every_failure_is_a_shelly_error(self):
        for answer in (HTTPError("u", 500, "x", {}, None), URLError("down"), socket.timeout("slow"), OSError("x"),
                       b"not json", b"[1, 2]", {"code": -103, "message": "Bad id"}):
            with self.subTest(answer=answer), self.assertRaises(ShellyError):
                ShellyRpc(HOST, opener=FakeOpener([answer])).status()

    def test_whole_percent_firmware_is_retried_at_once_and_remembered(self):
        for refusal in (http_refusal(REFUSED_103), REFUSED_103, {"id": 1, "src": "shelly", "error": REFUSED_103}):
            with self.subTest(refusal=refusal):
                opener = FakeOpener([refusal, b"null", b"null", b"null", b"null"])
                rpc = ShellyRpc(HOST, opener=opener)
                self.assertFalse(rpc.whole_percent)
                self.assertEqual(rpc.set_on(14.6, 90), {})  # refused, then sent again at once as 15
                self.assertTrue(rpc.whole_percent)
                rpc.set_on(14.4, 90)   # whole percent at once from now on (rounded half up)
                rpc.set_on(14.5, 90)
                rpc.set_on(1.0, 90)    # never 0 (that would turn the Shelly off)
                self.assertEqual(brightness_sent(opener), ["14.6", "15", "14", "15", "1"])

    def test_every_opening_has_a_short_explicit_transition(self):
        # beta.20: the dimmer fades by default (3 s); the pulses need sharp edges.
        opener = FakeOpener([b"null"])
        ShellyRpc(HOST, opener=opener).set_on(40.0, 90)
        self.assertTrue(opener.urls[0][0].endswith("&transition_duration=0.5"))

    def test_refused_transition_is_sent_again_without_it_and_remembered(self):
        refused = {"code": -103, "message": "Invalid argument 'transition_duration'!"}
        opener = FakeOpener([refused, b"null", b"null"])
        rpc = ShellyRpc(HOST, opener=opener)
        self.assertEqual(rpc.set_on(14.6, 90), {})
        self.assertTrue(rpc.no_transition)
        self.assertFalse(rpc.whole_percent)  # a refused transition is not "whole percent"
        rpc.set_on(20.0, 90)
        urls = [url for url, _t in opener.urls]
        self.assertIn("transition_duration", urls[0])
        self.assertNotIn("transition_duration", urls[1])
        self.assertNotIn("transition_duration", urls[2])
        self.assertEqual(brightness_sent(opener), ["14.6", "14.6", "20.0"])

    def test_refused_transition_then_whole_percent(self):
        refused = {"code": -103, "message": "Invalid argument 'transition_duration'!"}
        opener = FakeOpener([refused, REFUSED_103, b"null"])
        rpc = ShellyRpc(HOST, opener=opener)
        self.assertEqual(rpc.set_on(14.6, 90), {})
        self.assertTrue(rpc.no_transition and rpc.whole_percent)
        self.assertEqual(brightness_sent(opener), ["14.6", "14.6", "15"])

    def test_firmware_1x_keeps_tenths(self):
        opener = FakeOpener([b"null", b"null", b"null"])
        rpc = ShellyRpc(HOST, opener=opener)
        for value in (14.6, 14.64, 15.0):
            rpc.set_on(value, 90)
        self.assertEqual(brightness_sent(opener), ["14.6", "14.6", "15.0"])
        self.assertFalse(rpc.whole_percent)

    def test_other_refusals_are_not_retried(self):
        for body in ({"code": -105, "message": "Argument 'id', value 0 not found!"},
                     {"code": -103, "message": "Invalid argument 'toggle_after'"},
                     {"code": -103, "message": "Invalid argument 'toggle_after': should be a valid integer!"},
                     {"code": -103, "message": "Invalid argument 'id': should be a valid integer!"}):
            with self.subTest(body=body):
                opener = FakeOpener([http_refusal(body)])
                rpc = ShellyRpc(HOST, opener=opener)
                with self.assertRaises(ShellyRefused) as caught:
                    rpc.set_on(14.6, 90)
                self.assertEqual(caught.exception.code, body["code"])
                self.assertIn("Shellyen afviste kaldet", str(caught.exception))
                self.assertEqual((len(opener.urls), rpc.whole_percent), (1, False))
        # Refused in whole percent too: one retry only, and the refusal is raised.
        opener = FakeOpener([http_refusal(REFUSED_103), http_refusal(REFUSED_103)])
        rpc = ShellyRpc(HOST, opener=opener)
        with self.assertRaises(ShellyRefused):
            rpc.set_on(14.6, 90)
        self.assertEqual(brightness_sent(opener), ["14.6", "15"])
        # An HTTP error without an RPC body stays a plain error.
        with self.assertRaises(ShellyError) as caught:
            ShellyRpc(HOST, opener=FakeOpener([HTTPError("u", 500, "x", {}, None)])).set_off()
        self.assertNotIsInstance(caught.exception, ShellyRefused)

    def test_whole_percent_rounds_half_up_and_never_to_0(self):
        for value, whole in ((0.4, 1), (0.5, 1), (1.0, 1), (1.49, 1), (1.5, 2), (14.5, 15), (14.45, 14),
                             (99.6, 100), (100.4, 100)):
            with self.subTest(value=value):
                self.assertEqual(round_whole(value), whole)
        rpc = ShellyRpc(HOST, opener=FakeOpener([]))
        rpc.whole_percent = True
        with self.assertRaises(ValueError):
            rpc.set_on(0.4, 90)  # refused before any call, as with tenths

    def test_status_without_values(self):
        self.assertEqual(parse_status({"output": "yes", "errors": ["overtemp"]}),
                         {"output": None, "brightness": None, "timer_duration": None, "temperature": None,
                          "apower": None, "errors": ["overtemp"]})


class AddressTests(unittest.TestCase):
    def test_hosts(self):
        for good, cleaned in (("", ""), ("  192.168.1.50 ", "192.168.1.50"), ("shelly-valve", "shelly-valve"),
                              ("shelly.local:8080", "shelly.local:8080"), ("192.168.1.50:80", "192.168.1.50:80")):
            with self.subTest(good=good):
                self.assertEqual(clean_host(good), cleaned)
        for bad in ("http://192.168.1.50", "192.168.1.50/rpc", "user@host", "256.1.1.1", "1.2.3", "-bad.local",
                    "a b", "host:0", "host:99999", "::1", "x" * 254, None, 5):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as caught:
                clean_host(bad)
            self.assertEqual(str(caught.exception), HOST_ERROR)

    def test_macs(self):
        self.assertEqual(clean_mac("aa:bb:cc:dd:ee:ff"), "AA:BB:CC:DD:EE:FF")
        self.assertEqual(clean_mac(""), "")
        for bad in ("AA:BB:CC:DD:EE", "AA-BB-CC-DD-EE-FF", "GG:BB:CC:DD:EE:FF", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                clean_mac(bad)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class FakeShelly:
    """A transport: records calls and answers like the dimmer (or fails on demand)."""

    def __init__(self, channel="wifi"):
        self.channel = channel
        self.calls = []
        self.fail = False
        self.on, self.brightness, self.timer = False, 0.0, None
        self.apower = 1.8
        self.disobey = False
        self.arm_timer = True
        self.errors = []
        self.closed = False

    def _check(self):
        if self.fail:
            raise ShellyError("Shellyen kan ikke nås")

    def set_on(self, brightness, toggle_after):
        self.calls.append(("on", brightness, toggle_after))
        self._check()
        if not self.disobey:
            self.on, self.brightness = True, brightness
            self.timer = toggle_after if self.arm_timer else None
        return {"was_on": self.on}

    def set_off(self):
        self.calls.append(("off",))
        self._check()
        self.on, self.timer = False, None
        return {"was_on": True}

    def status(self):
        self.calls.append(("status",))
        self._check()
        return parse_status({"output": self.on, "brightness": self.brightness, "timer_duration": self.timer,
                             "temperature": {"tC": 40.0}, "apower": self.apower if self.on else 0.0,
                             "errors": self.errors})

    def close(self):
        self.closed = True


class Firmware2Shelly(FakeShelly):
    """Firmware 2.x: a decimal opening is refused with -103 (the transport sends it again in whole
    percent through the shared light_set_on); ``refuse_all``: every opening is refused."""

    def __init__(self, channel="wifi"):
        super().__init__(channel)
        self.whole_percent = False
        self.refuse_all = False

    def set_on(self, brightness, toggle_after):
        return light_set_on(self, self._send_on, brightness, toggle_after)

    def _send_on(self, value, seconds, transition=None):
        if self.refuse_all or not isinstance(value, int):
            self.calls.append(("refused", value, seconds))
            raise ShellyRefused(REFUSED_103["code"], REFUSED_103["message"])
        return FakeShelly.set_on(self, value, seconds)


class DriverTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.link = ValveLink(clock=self.clock)
        self.shellies = {}

        def factory(host, ble_mac):
            made = [FakeShelly("wifi")]
            if ble_mac:
                made.append(FakeShelly("bluetooth"))
            self.shellies[host] = made
            return made
        self.driver = ShellyValveDriver(self.link, transport_factory=factory, clock=self.clock)

    def want(self, percent, **kw):
        self.link.want(percent, **{"host": HOST, "watchdog_s": 90, "renew_s": 20, "session": 1, **kw})

    def tick(self, seconds=1.0, renew=True, **want):
        """One driver pass after ``seconds``; the controller renews its wish (every 2 s in reality)."""
        self.clock.now += seconds
        if renew and want.get("percent", "keep") != "keep":
            self.want(want.pop("percent"), **want)
        self.driver.run_pass()
        return self.link.status()

    def wifi(self, host=HOST):
        return self.shellies[host][0]

    def test_renew_cadence_and_readback(self):
        self.want(15.0)
        self.driver.run_pass()  # address known: transports made
        times = []
        for _ in range(50):
            self.tick(percent=15.0)
            times.append((self.clock.now, self.wifi().calls[-1] if self.wifi().calls else None))
        calls = [(t, c) for (t, c), (_t0, previous) in zip(times, [(None, None)] + times) if c is not previous]
        sets = [t for t, c in calls if c[0] == "on"]
        reads = [t for t, c in calls if c[0] == "status"]
        self.assertEqual(self.wifi().calls[0], ("on", 15.0, 90))
        self.assertTrue(all(b - a == 20 for a, b in zip(sets, sets[1:])), sets)
        self.assertTrue(all(any(r - s == READBACK_AFTER_S for s in sets) for r in reads), (sets, reads))
        status = self.link.status()
        self.assertEqual((status["is_on"], status["sent"], status["ok_readbacks"] > 0, status["channel"]),
                         (True, 15.0, True, "wifi"))
        self.assertTrue(status["relay_ok"])

    def test_a_new_opening_is_sent_on_the_next_pass(self):
        self.want(15.0)
        self.driver.run_pass()
        self.tick(percent=15.0)
        self.tick(percent=15.3)
        self.assertEqual(self.wifi().calls[-1], ("on", 15.3, 90))

    def test_readback_mismatch_and_timer_not_armed(self):
        self.want(15.0)
        self.driver.run_pass()
        self.tick(percent=15.0)
        shelly = self.wifi()
        shelly.brightness = 18.0  # someone else changed it
        status = self.tick(seconds=READBACK_AFTER_S, percent=15.0)
        self.assertEqual(status["mismatches"], 1)
        # Right opening, but the off-timer is not armed (no toggle_after): still not obeying.
        shelly.brightness, shelly.arm_timer = 15.0, False
        shelly.timer = None
        self.tick(seconds=20, percent=15.0)  # renew
        status = self.tick(seconds=READBACK_AFTER_S, percent=15.0)
        self.assertEqual(status["mismatches"], 2)
        # A good readback resets the count.
        shelly.arm_timer = True
        self.tick(seconds=20, percent=15.0)
        status = self.tick(seconds=READBACK_AFTER_S, percent=15.0)
        self.assertEqual(status["mismatches"], 0)
        # Off although told on: a mismatch, and it is set again at once.
        shelly.disobey, shelly.on = True, False
        self.tick(seconds=20, percent=15.0)
        status = self.tick(seconds=READBACK_AFTER_S, percent=15.0)
        self.assertEqual((status["mismatches"], status["is_on"]), (1, False))
        self.tick(percent=15.0)
        self.assertEqual(shelly.calls[-1][0], "on")

    def test_relay_check(self):
        self.want(15.0)
        self.driver.run_pass()
        self.tick(percent=15.0)
        self.wifi().apower = 0.0
        status = self.tick(seconds=READBACK_AFTER_S, percent=15.0)
        self.assertEqual((status["relay_low"], status["relay_ok"], status["ok_readbacks"]), (1, False, 0))
        self.tick(seconds=20, percent=15.0)
        status = self.tick(seconds=READBACK_AFTER_S, percent=15.0)
        self.assertEqual(status["relay_low"], 2)
        # Switched off with 0 W.
        self.tick(seconds=20, percent=15.0, relay_min_w=0.0)
        status = self.tick(seconds=READBACK_AFTER_S, percent=15.0, relay_min_w=0.0)
        self.assertEqual((status["relay_low"], status["relay_ok"]), (0, None))

    def test_stale_wish_turns_it_off(self):
        self.want(15.0)
        self.driver.run_pass()
        self.tick(percent=15.0)
        self.assertTrue(self.wifi().on)
        self.clock.now += WISH_STALE_S + 1
        self.driver.run_pass()
        self.assertEqual(self.wifi().calls[-1], ("off",))
        self.assertFalse(self.wifi().on)
        self.assertFalse(self.link.status()["is_on"])

    def test_no_wish_turns_it_off_once_then_polls(self):
        self.want(None)
        self.driver.run_pass()
        self.wifi().on = True  # left on by a crash
        for _ in range(70):
            self.tick(percent=None)
        calls = self.wifi().calls
        self.assertEqual(calls[0], ("off",))
        self.assertEqual(calls.count(("off",)), 1)
        self.assertIn(calls.count(("status",)), (3, 4))  # every 30 s
        self.assertEqual(self.link.status()["online"], True)

    def test_off_poll_turns_off_a_shelly_found_on(self):
        self.want(None)
        self.driver.run_pass()
        self.tick(percent=None)
        self.wifi().on = True
        for _ in range(35):
            self.tick(percent=None)
        self.assertEqual(self.wifi().calls.count(("off",)), 2)  # found on by the poll: off again
        self.assertFalse(self.wifi().on)

    def test_stop_turns_it_off(self):
        self.want(15.0)
        self.driver.run_pass()
        self.tick(percent=15.0)
        self.driver.stop()
        self.assertEqual(self.wifi().calls[-1], ("off",))
        self.assertFalse(self.wifi().on)
        self.assertTrue(self.wifi().closed)

    def test_a_set_with_its_answer_lost_is_never_taken_for_off(self):
        # The Shelly turned on, but the answer never came back: stop() must still turn it off.
        self.want(15.0)
        self.driver.run_pass()
        shelly = self.wifi()
        real_set_on = shelly.set_on

        def lost_answer(brightness, toggle_after):
            real_set_on(brightness, toggle_after)
            raise ShellyError("Shellyen svarer ikke (for længe om at svare)")
        shelly.set_on = lost_answer
        self.tick(percent=15.0)
        self.assertTrue(shelly.on)
        self.assertIsNone(self.link.status()["is_on"])
        self.driver.stop()
        self.assertEqual(shelly.calls[-1], ("off",))
        self.assertFalse(shelly.on)

    def test_a_lost_set_answer_then_no_wish_turns_it_off(self):
        self.want(None)
        self.driver.run_pass()
        self.tick(percent=None)  # off once
        self.tick(seconds=31, percent=None)  # polled: off
        shelly = self.wifi()
        real_set_on = shelly.set_on

        def lost_answer(brightness, toggle_after):
            real_set_on(brightness, toggle_after)
            raise ShellyError("Shellyen svarer ikke (for længe om at svare)")
        shelly.set_on = lost_answer
        self.tick(percent=15.0)
        self.assertTrue(shelly.on)
        self.tick(seconds=5, percent=None)
        self.assertEqual(shelly.calls[-1], ("off",))
        self.assertFalse(shelly.on)

    def test_renewal_goes_before_a_failing_readback(self):
        self.want(15.0, watchdog_s=30, renew_s=10)
        self.driver.run_pass()
        shelly = self.wifi()

        def failing_status():
            shelly.calls.append(("status",))
            raise ShellyError("Shellyen kan ikke nås")
        shelly.status = failing_status  # the readback stays due, every time
        sets = []
        for _ in range(240):
            before = len(shelly.calls)
            self.tick(percent=15.0, watchdog_s=30, renew_s=10)
            if len(shelly.calls) > before and shelly.calls[-1][0] == "on":
                sets.append(self.clock.now)
        gaps = [b - a for a, b in zip(sets, sets[1:])]
        self.assertTrue(gaps)
        self.assertLessEqual(max(gaps), 10 + 5, gaps)  # renew_s + one retry, far inside 30 s

    def test_stop_is_bounded_and_skips_a_transport_that_does_not_fit(self):
        self.want(15.0, ble_mac="AA:BB:CC:DD:EE:FF")
        self.driver.run_pass()
        self.tick(percent=15.0, ble_mac="AA:BB:CC:DD:EE:FF")
        wifi, ble = self.shellies[HOST]
        wifi.fail = True
        ble.budget_s = 4.0
        self.driver.stop(deadline_s=3.0)
        self.assertEqual(wifi.calls[-1], ("off",))
        self.assertNotIn(("off",), ble.calls)  # 4 s does not fit in what was left
        self.assertTrue(wifi.closed and ble.closed)

    def test_failures_retry_after_5_s_and_count_passes(self):
        self.want(15.0)
        self.driver.run_pass()
        self.wifi().fail = True
        status = self.tick(percent=15.0)
        self.assertEqual((status["failures"], status["online"]), (1, False))
        calls = len(self.wifi().calls)
        self.tick(percent=15.0)
        self.assertEqual(len(self.wifi().calls), calls)  # waits 5 s
        for _ in range(2):
            status = self.tick(seconds=5, percent=15.0)
        self.assertEqual(status["failures"], 3)
        self.assertTrue(status["error"])
        self.wifi().fail = False
        status = self.tick(seconds=5, percent=15.0)
        self.assertEqual((status["failures"], status["online"]), (0, True))

    def test_bluetooth_is_tried_for_the_same_call_only_when_wifi_fails(self):
        self.want(15.0, ble_mac="AA:BB:CC:DD:EE:FF")
        self.driver.run_pass()
        wifi, ble = self.shellies[HOST]
        status = self.tick(percent=15.0, ble_mac="AA:BB:CC:DD:EE:FF")
        self.assertEqual((len(wifi.calls), len(ble.calls), status["channel"]), (1, 0, "wifi"))
        self.assertEqual(status["ble_state"], "Klar som reserve")
        wifi.fail = True
        status = self.tick(seconds=20, percent=15.0, ble_mac="AA:BB:CC:DD:EE:FF")
        # The same call (here the renewal that was due) went through Bluetooth after WiFi failed.
        self.assertEqual(len(ble.calls), 1)
        self.assertEqual(ble.calls[-1], wifi.calls[-1])
        self.assertEqual((status["channel"], status["failures"]), ("bluetooth", 0))
        self.assertEqual(status["ble_state"], "Bluetooth bruges, fordi WiFi ikke svarer")
        ble.fail = True
        status = self.tick(seconds=READBACK_AFTER_S, percent=15.0, ble_mac="AA:BB:CC:DD:EE:FF")
        self.assertEqual(status["failures"], 1)  # both failed: one failed pass
        self.assertEqual(status["ble_state"], "Bluetooth svarede heller ikke")

    def test_missing_bluetooth_module_is_reported(self):
        driver = ShellyValveDriver(self.link, transport_factory=lambda host, mac: [FakeShelly()], clock=self.clock)
        self.want(None, ble_mac="AA:BB:CC:DD:EE:FF")
        driver.run_pass()
        self.assertEqual(self.link.status()["ble_state"], "Bluetooth-reserven er ikke installeret")

    def test_address_change_turns_the_old_one_off_first(self):
        self.want(15.0)
        self.driver.run_pass()
        self.tick(percent=15.0)
        old = self.wifi()
        self.tick(percent=15.0, host="192.168.1.51")
        self.assertEqual(old.calls[-1], ("off",))
        self.assertTrue(old.closed)
        self.assertEqual(self.link.status()["host"], "192.168.1.51")
        self.tick(percent=15.0, host="192.168.1.51")
        self.assertEqual(self.wifi("192.168.1.51").calls[-1], ("on", 15.0, 90))

    def test_a_new_session_gets_fresh_counters(self):
        self.want(15.0)
        self.driver.run_pass()
        self.tick(percent=15.0)
        self.wifi().brightness = 30.0
        status = self.tick(seconds=READBACK_AFTER_S, percent=15.0)
        self.assertEqual((status["mismatches"], status["session"]), (1, 1))
        status = self.tick(percent=15.0, session=2)
        self.assertEqual((status["mismatches"], status["session"]), (0, 2))

    def test_shelly_timer_runs_out_when_unreachable(self):
        self.want(15.0, watchdog_s=60)
        self.driver.run_pass()
        self.tick(percent=15.0, watchdog_s=60)
        self.wifi().fail = True
        self.clock.now += 61
        self.assertFalse(self.link.status()["is_on"])

    def test_refused_opening_in_the_wish_means_off(self):
        self.link.want(0.0, host=HOST)
        self.assertIsNone(self.link.desired().percent)
        self.link.want(0.4, host=HOST)  # never rounded up to an 'on'
        self.assertIsNone(self.link.desired().percent)

    def test_firmware_1x_keeps_tenths(self):
        self.want(14.6)
        self.driver.run_pass()
        status = self.tick(percent=14.6)
        self.assertEqual((self.wifi().calls[-1], status["sent"], status["resolution"]), (("on", 14.6, 90), 14.6, 0.1))
        self.tick(percent=14.9)
        self.assertEqual(self.wifi().calls[-1], ("on", 14.9, 90))

    def test_other_rpc_errors_still_count_as_failed(self):
        self.want(15.0)
        self.driver.run_pass()
        self.wifi().set_on = lambda *_a: (_ for _ in ()).throw(ShellyRefused(-105, "Argument 'id' not found"))
        status = self.tick(percent=15.0)
        self.assertEqual((status["failures"], status["online"], status["mismatches"]), (1, False, 0))


class WholePercentDriverTests(unittest.TestCase):
    """A Shelly on firmware 2.x (whole percent only) behind the driver."""

    def setUp(self):
        self.clock = Clock()
        self.link = ValveLink(clock=self.clock)
        self.shellies = {}

        def factory(host, ble_mac):
            made = [Firmware2Shelly("wifi")] + ([Firmware2Shelly("bluetooth")] if ble_mac else [])
            self.shellies[host] = made
            return made
        self.driver = ShellyValveDriver(self.link, transport_factory=factory, clock=self.clock)

    def want(self, percent, **kw):
        self.link.want(percent, **{"host": HOST, "watchdog_s": 90, "renew_s": 20, "session": 1, **kw})

    def tick(self, seconds=1.0, percent=None, **kw):
        self.clock.now += seconds
        self.want(percent, **kw)
        self.driver.run_pass()
        return self.link.status()

    def start(self, percent=14.6, **kw):
        self.want(percent, **kw)
        self.driver.run_pass()  # transports made
        return self.tick(percent=percent, **kw)

    def sets(self, shelly=None):
        return [call for call in (shelly or self.shellies[HOST][0]).calls if call[0] in ("on", "refused")]

    def test_103_is_sent_again_at_once_in_whole_percent(self):
        status = self.start(14.6)
        self.assertEqual(self.sets(), [("refused", 14.6, 90), ("on", 15, 90)])
        # What went out is what the driver remembers; a -103 is no failure and no "svarer ikke".
        self.assertEqual((status["is_on"], status["sent"], status["resolution"]), (True, 15.0, 1))
        self.assertEqual((status["online"], status["failures"], status["error"], status["mismatches"]),
                         (True, 0, None, 0))
        # The Shelly reads back 14 for 14 (here 15 for 15): a good readback.
        status = self.tick(seconds=READBACK_AFTER_S, percent=14.6)
        self.assertEqual((status["brightness"], status["ok_readbacks"], status["mismatches"]), (15.0, 1, 0))

    def test_whole_percent_is_sticky_on_every_channel(self):
        self.start(14.6, ble_mac=MAC)
        wifi, ble = self.shellies[HOST]
        self.assertTrue(ble.whole_percent)  # the same Shelly: Bluetooth sends whole percent too
        self.tick(seconds=READBACK_AFTER_S, percent=14.6, ble_mac=MAC)
        self.tick(percent=13.8, ble_mac=MAC)
        self.tick(seconds=20, percent=13.8, ble_mac=MAC)  # the renewal
        self.assertEqual(self.sets(wifi)[2:], [("on", 14, 90), ("on", 14, 90)])
        wifi.fail = True
        status = self.tick(seconds=20, percent=13.2, ble_mac=MAC)
        self.assertEqual((self.sets(ble), status["channel"], status["sent"]), ([("on", 13, 90)], "bluetooth", 13.0))
        self.assertEqual(sum(1 for call in self.sets(wifi) if call[0] == "refused"), 1)

    def test_no_flapping_for_a_wish_around_x5(self):
        self.start(14.6)
        hover = [14.5, 14.36, 14.64, 14.4, 14.6, 14.45, 14.55, 14.37, 14.63] * 4
        for i, wish in enumerate(hover):
            status = self.tick(seconds=READBACK_AFTER_S if i == 0 else 2.0, percent=wish)
        self.assertEqual({call[1] for call in self.sets()[1:]}, {15})
        self.assertEqual((status["sent"], status["mismatches"]), (15.0, 0))
        status = self.tick(percent=14.3)  # 0.7 % away: the next whole percent
        self.assertEqual((self.sets()[-1], status["sent"]), (("on", 14, 90), 14.0))
        count = len(self.sets())
        for wish in hover:
            self.tick(seconds=2.0, percent=wish)
        self.assertEqual({call[1] for call in self.sets()[count:]}, {14})  # renewals only, at 14

    def test_a_103_that_stays_is_an_answer_that_does_not_obey(self):
        self.start(14.6, ble_mac=MAC)
        self.tick(seconds=READBACK_AFTER_S, percent=14.6, ble_mac=MAC)
        wifi, ble = self.shellies[HOST]
        wifi.refuse_all = True
        status = self.tick(seconds=20, percent=14.6, ble_mac=MAC)  # the renewal is refused
        self.assertEqual((status["online"], status["failures"], status["mismatches"]), (True, 0, 1))
        self.assertIn("Shellyen afviste kaldet", status["error"])
        self.assertEqual(self.sets(ble), [])  # an answer: Bluetooth is not asked the same
        calls = len(wifi.calls)
        self.tick(percent=14.6, ble_mac=MAC)
        self.assertEqual(len(wifi.calls), calls)  # waits RETRY_S before asking again
        status = self.tick(seconds=RETRY_S, percent=14.6, ble_mac=MAC)
        self.assertEqual((status["failures"], status["mismatches"]), (0, 2))  # the supervisor hands back
        wifi.refuse_all = False
        status = self.tick(seconds=RETRY_S, percent=14.6, ble_mac=MAC)
        self.assertEqual((status["error"], status["sent"]), (None, 15.0))

    def test_a_new_address_starts_in_tenths_again(self):
        self.start(14.6)
        self.assertEqual(self.link.status()["resolution"], 1)
        self.want(14.6, host="192.168.1.51")
        self.driver.run_pass()  # the old one off, new transports
        status = self.tick(percent=14.6, host="192.168.1.51")
        self.assertEqual(self.sets(self.shellies["192.168.1.51"][0]), [("refused", 14.6, 90), ("on", 15, 90)])
        self.assertEqual(status["resolution"], 1)


class FirmwareWatchTests(unittest.TestCase):
    """Shelly.GetDeviceInfo: the firmware is watched, a change makes the driver try decimals again."""

    def setUp(self):
        self.clock = Clock()
        self.link = ValveLink(clock=self.clock)
        self.shelly = None

        def factory(host, ble_mac):
            shelly = Firmware2Shelly("wifi")
            shelly.ver, shelly.info_fails, shelly.decimals = "2.2.0", False, False
            shelly.info_calls = 0
            send = shelly._send_on

            def device_info():
                shelly.info_calls += 1
                if shelly.info_fails:
                    raise ShellyError("Shellyen kan ikke nås")
                return {"ver": shelly.ver, "fw_id": "id-" + shelly.ver}

            def send_on(value, seconds, transition=None):
                if shelly.decimals:  # firmware 1.x: any opening is accepted
                    return FakeShelly.set_on(shelly, value, seconds)
                return send(value, seconds, transition)
            shelly.device_info, shelly._send_on = device_info, send_on
            self.shelly = shelly
            return [shelly]
        self.driver = ShellyValveDriver(self.link, transport_factory=factory, clock=self.clock)

    def tick(self, seconds=1.0, percent=14.6):
        self.clock.now += seconds
        self.link.want(percent, host=HOST, watchdog_s=90, renew_s=20, session=1)
        self.driver.run_pass()
        return self.link.status()

    def sets(self):
        return [c for c in self.shelly.calls if c[0] in ("on", "refused")]

    def test_first_connect_reads_firmware_then_2x_learns_whole(self):
        self.tick()  # transports made
        self.assertIsNone(self.link.status()["firmware"])
        status = self.tick()
        self.assertEqual((status["firmware"], self.shelly.info_calls, self.sets()), ("2.2.0", 1, []))
        status = self.tick()
        self.assertEqual(self.sets(), [("refused", 14.6, 90), ("on", 15, 90)])
        self.assertEqual((status["resolution"], status["firmware"], status["online"]), (1, "2.2.0", True))

    def test_rollback_to_1x_tries_decimals_again(self):
        for _ in range(3):
            self.tick()
        self.assertEqual(self.link.status()["resolution"], 1)
        self.shelly.ver, self.shelly.decimals = "1.7.1", True
        self.clock.now += 3600
        with self.assertLogs("shelly-valve", "WARNING") as logged:
            self.tick(seconds=1)  # the check (a pass of its own)
        self.assertIn("Shelly firmware 2.2.0 -> 1.7.1; resolution will be re-learnt", logged.output[0])
        self.assertEqual(self.link.status()["firmware"], "1.7.1")
        status = self.tick(percent=14.6)
        self.assertEqual(self.sets()[-1], ("on", 14.6, 90))
        self.assertEqual((status["resolution"], status["sent"]), (0.1, 14.6))

    def test_2x_that_accepts_decimals_again_works_in_tenths(self):
        for _ in range(3):
            self.tick()
        self.shelly.ver, self.shelly.decimals = "2.3.0", True
        self.tick(seconds=3600)
        status = self.tick()
        self.assertEqual((status["resolution"], status["sent"], status["firmware"]), (0.1, 14.6, "2.3.0"))

    def test_same_version_keeps_whole_and_is_read_at_most_hourly(self):
        for _ in range(3):
            self.tick()
        for _ in range(100):
            self.tick(seconds=30)  # 50 minutes
        self.assertEqual(self.shelly.info_calls, 1)
        self.tick(seconds=900)
        self.tick()
        self.assertEqual(self.shelly.info_calls, 2)
        self.assertEqual(self.link.status()["resolution"], 1)
        self.assertEqual(sum(1 for c in self.sets() if c[0] == "refused"), 1)

    def test_reboot_after_offline_rereads_firmware(self):
        for _ in range(3):
            self.tick()
        self.shelly.fail = True
        self.tick(seconds=20)
        self.shelly.fail = False
        self.tick(seconds=RETRY_S)
        self.tick()
        self.assertEqual(self.shelly.info_calls, 2)

    def test_a_failed_read_is_harmless_and_retried_later(self):
        self.shelly_fail_first = True
        self.tick()
        self.shelly.info_fails = True
        status = self.tick()
        self.assertEqual((status["firmware"], status["online"], status["error"], status["failures"]),
                         (None, None, None, 0))
        status = self.tick()
        self.assertEqual(self.sets()[0][0], "refused")  # control goes on, still learning whole percent
        self.assertEqual((status["online"], status["error"], status["resolution"]), (True, None, 1))
        calls = self.shelly.info_calls
        self.tick(seconds=60)
        self.assertEqual(self.shelly.info_calls, calls)  # not on every tick
        self.shelly.info_fails = False
        self.tick(seconds=300)
        self.assertEqual(self.link.status()["firmware"], "2.2.0")


if __name__ == "__main__":
    unittest.main()
