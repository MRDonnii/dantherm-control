"""Shelly valve settings, the engine's use of the supervisor and the runtime hooks (1.14.0-beta.8)."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

import controller_core  # noqa: E402
from controller_core import ControllerEngine, ControllerError, ControllerState, HardwareAdapter  # noqa: E402
from controller_runtime import ControllerRuntime  # noqa: E402
from dashboard_server import HISTORY_FIELDS  # noqa: E402
from shelly_valve import HOST_ERROR, MAC_ERROR, parse_status  # noqa: E402
from webui_permissions import USER_CONFIG_KEYS, config_allowed  # noqa: E402

HOST = "192.168.1.50"
KEYS = ("afterheat_actuator", "afterheat_shelly_host", "afterheat_shelly_watchdog_s", "afterheat_shelly_renew_s",
        "afterheat_valve_min_percent", "afterheat_valve_max_percent", "afterheat_shelly_relay_min_w",
        "afterheat_shelly_ble", "afterheat_shelly_ble_mac")
SHELLY = {"afterheat_control_mode": "pi", "afterheat_setpoint": 22, "afterheat_enabled": True,
          "afterheat_actuator": "shelly", "afterheat_shelly_host": HOST}


def hardware():
    return HardwareAdapter(set_afterheat_setpoint=lambda *_: None, set_fireplace=lambda *_: None,
                           set_standby=lambda *_: None, write_fan_pair=lambda *_: None, set_bypass=lambda *_: None)


class SettingsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.state = ControllerState(self.dir / "controller.json")

    def test_defaults_ship_off(self):
        self.assertEqual([self.state.data[key] for key in KEYS], ["hac1", "", 90, 20, 1.0, 100.0, 0.8, False, ""])
        self.assertTrue(set(KEYS) <= set(ControllerState.ADVANCED_KEYS))
        for key, *_ in (*ControllerState.ADVANCED_FLOATS, *ControllerState.ADVANCED_INTS):
            self.assertIn(key, ControllerState.ADVANCED_LABELS)

    def test_errors_in_plain_danish(self):
        cases = [
            ({"afterheat_actuator": "shelly"}, "Shellyens adresse mangler"),
            ({"afterheat_actuator": "relay"}, "Ventilstyring skal være hac1 eller shelly"),
            ({"afterheat_shelly_host": "http://192.168.1.50"}, HOST_ERROR),
            ({"afterheat_shelly_host": 5}, HOST_ERROR),
            ({"afterheat_shelly_watchdog_s": 20}, "Shelly: sikkerhedstid (sekunder) skal være 30..300"),
            ({"afterheat_shelly_renew_s": 31}, "Shelly: \"Forny hvert\" må højst være en tredjedel af sikkerhedstiden"),
            ({"afterheat_shelly_watchdog_s": 30, "afterheat_shelly_renew_s": 20},
             "Shelly: \"Forny hvert\" må højst være en tredjedel af sikkerhedstiden"),
            ({"afterheat_valve_min_percent": 30, "afterheat_valve_max_percent": 30},
             "Shelly: største åbning skal være mindst 5 % over mindste åbning"),
            ({"afterheat_valve_min_percent": 0.5}, "Shelly: mindste åbning (%) skal være 1..30"),
            ({"afterheat_shelly_relay_min_w": -1}, "Shelly: relæet trækker mindst (W) skal være 0..20"),
            ({"afterheat_shelly_ble": True}, "Bluetooth-reserven kræver Shellyens Bluetooth-adresse"),
            ({"afterheat_shelly_ble": "ja"}, "afterheat_shelly_ble skal være boolean"),
            ({"afterheat_shelly_ble_mac": "AA-BB-CC-DD-EE-FF"}, MAC_ERROR),
        ]
        for patch, text in cases:
            with self.subTest(patch=patch), self.assertRaises(ControllerError) as caught:
                self.state.configure(patch)
            self.assertEqual(str(caught.exception), text)
        self.assertEqual(self.state.data["afterheat_actuator"], "hac1")

    def test_a_plain_user_may_not_set_them(self):
        self.assertFalse(set(KEYS) & USER_CONFIG_KEYS)
        self.assertEqual(config_allowed("user", {"afterheat_actuator": "shelly"}), ["afterheat_actuator"])
        self.assertEqual(config_allowed("technician", {"afterheat_actuator": "shelly"}), [])

    def test_save_and_load(self):
        self.state.configure({**SHELLY, "afterheat_shelly_host": " shelly-valve.local:80 ",
                              "afterheat_shelly_watchdog_s": 60, "afterheat_shelly_renew_s": 15,
                              "afterheat_valve_min_percent": 2.5, "afterheat_valve_max_percent": 60,
                              "afterheat_shelly_relay_min_w": 0.5, "afterheat_shelly_ble": True,
                              "afterheat_shelly_ble_mac": "aa:bb:cc:dd:ee:ff"})
        loaded = ControllerState(self.dir / "controller.json").data
        self.assertEqual([loaded[key] for key in KEYS],
                         ["shelly", "shelly-valve.local:80", 60, 15, 2.5, 60.0, 0.5, True, "AA:BB:CC:DD:EE:FF"])
        self.assertEqual(self.state.snapshot()["afterheat_actuator"], "shelly")

    def test_odd_saved_values_fall_back(self):
        path = self.dir / "edited.json"
        path.write_text(json.dumps({"afterheat_actuator": "shelly", "afterheat_shelly_host": ["x"],
                                    "afterheat_shelly_watchdog_s": 45, "afterheat_shelly_renew_s": 40,
                                    "afterheat_valve_min_percent": 30, "afterheat_valve_max_percent": 20,
                                    "afterheat_shelly_ble": True, "afterheat_shelly_ble_mac": "nope"}))
        data = ControllerState(path).data
        self.assertEqual([data[key] for key in KEYS], ["hac1", "", 45, 15, 1.0, 100.0, 0.8, False, ""])
        path.write_text(json.dumps({"afterheat_actuator": "triac", "afterheat_shelly_host": "192.168.1.50/x"}))
        data = ControllerState(path).data
        self.assertEqual((data["afterheat_actuator"], data["afterheat_shelly_host"]), ("hac1", ""))

    def test_saves_of_valve_settings_are_counted(self):
        self.state.configure({"afterheat_pi_gain": 1.2})
        self.assertEqual(self.state.valve_saves, 0)
        self.state.configure({"afterheat_shelly_renew_s": 25})
        self.assertEqual(self.state.valve_saves, 1)
        with self.assertRaises(ControllerError):
            self.state.configure({"afterheat_shelly_renew_s": 59})
        self.assertEqual(self.state.valve_saves, 1)


PULSE_KEYS = ("afterheat_valve_pulse_enabled", "afterheat_valve_pulse_low_percent",
              "afterheat_valve_pulse_high_percent", "afterheat_valve_pulse_period_s",
              "afterheat_valve_pulse_auto")
PULSE_GAP_ERROR = "Shelly: varmestødets åbning skal være mindst 2 % over den lukkede"


class PulseSettingsTests(unittest.TestCase):
    """Pulses at the valve's seat (1.14.0-beta.11): off by default, administrators only."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.state = ControllerState(self.dir / "controller.json")

    def test_defaults_ship_off_and_are_admin_only(self):
        from controller_dashboard_server import API_ADMIN_ONLY_KEYS
        self.assertEqual([self.state.data[key] for key in PULSE_KEYS], [False, 11, 16, 120, False])
        self.assertTrue(set(PULSE_KEYS) <= set(ControllerState.ADVANCED_KEYS))
        self.assertTrue(set(PULSE_KEYS) <= ControllerState.VALVE_KEYS)
        self.assertTrue(set(PULSE_KEYS) <= API_ADMIN_ONLY_KEYS)
        self.assertFalse(set(PULSE_KEYS) & USER_CONFIG_KEYS)
        for key in PULSE_KEYS:
            self.assertIn(key, ControllerState.ADVANCED_LABELS)

    def test_errors_in_plain_danish(self):
        cases = [
            ({"afterheat_valve_pulse_enabled": "ja"}, "afterheat_valve_pulse_enabled skal være boolean"),
            ({"afterheat_valve_pulse_low_percent": 0}, "Shelly: lukket under varmestød (%) skal være 1..30"),
            ({"afterheat_valve_pulse_low_percent": 11.5}, "Shelly: lukket under varmestød (%) skal være et heltal"),
            ({"afterheat_valve_pulse_high_percent": 41}, "Shelly: åben under varmestød (%) skal være 2..40"),
            ({"afterheat_valve_pulse_period_s": 19}, "Shelly: varmestød hvert (sekunder) skal være 20..300"),
            ({"afterheat_valve_pulse_period_s": 301}, "Shelly: varmestød hvert (sekunder) skal være 20..300"),
            ({"afterheat_valve_pulse_low_percent": 15}, PULSE_GAP_ERROR),
            ({"afterheat_valve_pulse_low_percent": 12, "afterheat_valve_pulse_high_percent": 13}, PULSE_GAP_ERROR),
        ]
        for patch, text in cases:
            with self.subTest(patch=patch), self.assertRaises(ControllerError) as caught:
                self.state.configure(patch)
            self.assertEqual(str(caught.exception), text)
        self.assertEqual([self.state.data[key] for key in PULSE_KEYS], [False, 11, 16, 120, False])

    def test_save_load_and_count_as_a_valve_save(self):
        self.state.configure({"afterheat_valve_pulse_enabled": True, "afterheat_valve_pulse_low_percent": 12,
                              "afterheat_valve_pulse_high_percent": 17, "afterheat_valve_pulse_period_s": 90})
        self.assertEqual(self.state.valve_saves, 1)
        loaded = ControllerState(self.dir / "controller.json").data
        self.assertEqual([loaded[key] for key in PULSE_KEYS], [True, 12, 17, 90, False])

    def test_odd_saved_values_fall_back(self):
        path = self.dir / "edited.json"
        path.write_text(json.dumps({"afterheat_valve_pulse_enabled": True, "afterheat_valve_pulse_low_percent": 20,
                                    "afterheat_valve_pulse_high_percent": 21, "afterheat_valve_pulse_period_s": 9}))
        data = ControllerState(path).data
        self.assertEqual([data[key] for key in PULSE_KEYS], [False, 11, 16, 20, False])


class EngineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        patcher = mock.patch.object(controller_core, "AFTERHEAT_OVERRIDE_PATH", Path(temp.name) / "override.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = ControllerState(Path(temp.name) / "controller.json")
        self.state.configure(SHELLY)
        self.engine = ControllerEngine(self.state, hardware())
        self.t = 2_000_000_000.0

    def feed(self, level=2, air=21.7, **extra):
        self.engine.set_afterheat_inputs({"level": level, "level_at": self.t - 1, "level_changed_at": None,
                                          "t2ah": air, "t2ah_at": self.t - 1, "t2ah_raw": air, "fan_supply": 36,
                                          "master": True, "before_heater": 17.9, "frost_sensor": 25.0, **extra})

    def resolve(self, seconds=4.0, **feed):
        self.t += seconds
        self.feed(**feed)
        return self.engine.resolve(self.t)

    def obey(self):
        """The driver's report for the supervisor's session: on, read back, relay pulled."""
        valve = self.engine.afterheat_valve
        self.engine.valve_link.report(host=HOST, online=True, failures=0, session=valve.session, ok_readbacks=1,
                                      is_on=True, relay_ok=True, output=True, sent=valve.command,
                                      brightness=valve.command, readback_after_set=True, apower=1.8)

    def test_hac1_mode_is_unchanged(self):
        self.state.configure({"afterheat_actuator": "hac1"})
        result = self.resolve()
        self.assertEqual(result["afterheat_valve_state"], "hac1")
        self.assertFalse(result["afterheat_valve_active"])
        self.assertEqual(result["afterheat_valve_percent"], 20)  # HAC1 level 2 x 10
        self.assertNotEqual(result["afterheat_control_reason"], "Pi'en styrer ventilen direkte (Shelly)")

    def test_shelly_drives_hac1_shadows_and_the_model_learns_the_opening(self):
        result = self.resolve()
        self.assertEqual(result["afterheat_valve_reason"], "Venter på svar fra Shellyen")
        self.engine.valve_link.report(host=HOST, online=True, failures=0)
        result = self.resolve()
        self.assertEqual(result["afterheat_valve_state"], "starting")
        # 1.14.0-beta.21: no model and no HAC1 mean: closed, not HAC1's level 2 (20 %).
        self.assertEqual(result["afterheat_valve_command"], 1.0)
        self.assertEqual(result["afterheat_valve_start_source"], "safe")
        self.obey()
        for _ in range(10):
            obeyed = self.engine.afterheat_valve.command
            result = self.resolve()
            self.obey()
            self.assertEqual(result["afterheat_valve_state"], "shelly")
            self.assertTrue(20 <= result["afterheat_command"] <= 24)  # target 22 +- 2
            self.assertEqual(result["afterheat_command"], result["afterheat_valve_shadow_setpoint"])
            self.assertEqual(result["afterheat_hac1_setpoint"], result["afterheat_command"])
            self.assertEqual(result["afterheat_control_reason"], "Pi'en styrer ventilen direkte (Shelly)")
        model = self.engine.afterheat_pilot.control.model
        self.assertAlmostEqual(model.outputs[-1][1], result["afterheat_valve_percent"] / 10)
        # The opening in force is the one the Shelly read back (the law opens from closed, step by step).
        self.assertEqual(result["afterheat_valve_percent"], obeyed)

    def test_frost_floor_still_clamps_the_shadow(self):
        self.engine.valve_link.report(host=HOST, online=True, failures=0)
        with mock.patch.object(self.engine, "_update_frost_lock", return_value=True):
            self.state.data["frost_lock_min_setpoint_c"] = 23.0
            result = self.resolve()
            self.obey()
            result = self.resolve()
        self.assertTrue(result["afterheat_valve_active"])
        self.assertGreaterEqual(result["afterheat_command"], 23)

    def test_saturation_comes_from_the_valve(self):
        self.engine.valve_link.report(host=HOST, online=True, failures=0)
        self.resolve()
        self.obey()
        self.resolve()
        self.engine.last_valve.update(afterheat_valve_active=True, afterheat_valve_percent=100.0,
                                      afterheat_valve_low_percent=1.0, afterheat_valve_high_percent=100.0)
        self.engine.last_pilot.update(afterheat_level=2, afterheat_control_error=-2.0)
        self.assertEqual(self.engine._afterheat_saturation(), "high")
        self.engine.last_valve.update(afterheat_valve_percent=1.0)
        self.engine.last_pilot.update(afterheat_control_error=2.0)
        self.assertEqual(self.engine._afterheat_saturation(), "low")
        self.engine.last_valve.update(afterheat_valve_percent=15.0)
        self.assertIsNone(self.engine._afterheat_saturation())

    def test_apply_hands_the_wish_to_the_driver(self):
        self.engine.valve_link.report(host=HOST, online=True, failures=0)
        self.t = time.time()
        self.feed()
        self.engine.apply()
        wish = self.engine.valve_link.desired()
        self.assertEqual((wish.percent, wish.host, wish.watchdog_s, wish.renew_s, wish.relay_min_w, wish.ble_mac),
                         (1.0, HOST, 90, 20, 0.8, None))
        self.assertEqual(wish.session, self.engine.afterheat_valve.session)
        self.engine.want_valve("Pi er ikke master")
        self.assertIsNone(self.engine.valve_link.desired().percent)
        self.assertEqual(self.engine.valve_link.desired().host, HOST)  # still watched

    def test_a_host_without_the_shelly_chosen_is_only_watched(self):
        self.state.configure({"afterheat_actuator": "hac1"})
        self.t = time.time()
        self.feed()
        self.engine.apply()
        wish = self.engine.valve_link.desired()
        self.assertEqual((wish.percent, wish.host), (None, HOST))


class FakeShelly:
    channel = "wifi"

    def __init__(self):
        self.calls = []
        self.on = False

    def set_on(self, brightness, toggle_after):
        self.calls.append(("on", brightness, toggle_after))
        self.on = True
        return {}

    def set_off(self):
        self.calls.append(("off",))
        self.on = False
        return {}

    def status(self):
        self.calls.append(("status",))
        return parse_status({"output": self.on, "brightness": 20.0, "timer_duration": 90.0, "apower": 1.8})


class RuntimeTests(unittest.TestCase):
    def make_runtime(self, gateway_state=None, **config):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.shelly = FakeShelly()
        runtime = ControllerRuntime(gateway_state=gateway_state if gateway_state is not None else {},
                                    hardware=hardware(), state_path=Path(temp.name) / "controller.json",
                                    valve_transport=lambda host, mac: [self.shelly])
        if config:
            runtime.config.configure(config)
        return runtime

    def test_not_master_turns_the_shelly_off(self):
        runtime = self.make_runtime(**SHELLY)
        runtime.tick()  # the arbitrator starts without a master
        wish = runtime.engine.valve_link.desired()
        self.assertIsNone(wish.percent)
        self.assertEqual((wish.reason, wish.host), ("Pi er ikke master", HOST))

    def test_stop_turns_the_shelly_off(self):
        runtime = self.make_runtime(**SHELLY)
        runtime.engine.valve_link.want(20.0, host=HOST, session=1)
        runtime.valve_driver.run_pass()  # address: transports made
        runtime.valve_driver.run_pass()
        self.assertEqual(self.shelly.calls[-1], ("on", 20.0, 90))
        runtime.stop()
        self.assertEqual(self.shelly.calls[-1], ("off",))

    def test_a_planned_stop_while_the_law_drives_keeps_the_opening(self):
        # 1.14.0-beta.21: the supervisor's hold reaches the Shelly (its own timer), not an off.
        runtime = self.make_runtime(**SHELLY)
        self.assertIsNotNone(runtime.engine.afterheat_valve.state_path)  # the opening is kept on disk
        runtime.engine.valve_link.want(20.0, host=HOST, session=1)
        runtime.valve_driver.run_pass()
        runtime.valve_driver.run_pass()
        runtime.engine.valve_stop_hold = lambda: (12.0, 180)
        runtime.stop()
        self.assertEqual(self.shelly.calls[-1], ("on", 12.0, 180))
        # HAC1 driving (no hold): off as before.
        self.assertIsNone(self.make_runtime(**SHELLY).engine.valve_stop_hold())

    def test_the_shellys_opening_is_the_valve_and_reaches_the_history(self):
        state = {"hac1_output_level": 2, "hac1_output_level_monotonic": time.monotonic() - 1}
        runtime = self.make_runtime(state, **SHELLY)
        engine = runtime.engine
        engine.afterheat_valve.state, engine.afterheat_valve.command = "shelly", 14.6
        engine.valve_link.report(host=HOST, online=True, is_on=True, relay_ok=True, output=True, brightness=14.6,
                                 sent=14.6, readback_after_set=True)
        snapshot = runtime.snapshot()
        self.assertEqual(snapshot["actual_afterheat_level"], 2)  # HAC1's own level, unchanged
        self.assertEqual(snapshot["actual_afterheat_valve_percent"], 14.6)
        self.assertIn("afterheat_valve_percent", HISTORY_FIELDS)
        self.assertIn("afterheat_valve_percent", ControllerRuntime.HISTORY_KEYS)
        runtime._publish_history_values({"afterheat_valve_percent": 14.6})
        self.assertEqual(state["afterheat_valve_percent"], 14.6)

    def test_change_log_gets_the_valve_events(self):
        runtime = self.make_runtime()
        runtime.change_log_path = Path(tempfile.mkdtemp()) / "log.jsonl"
        runtime.engine.afterheat_valve.events.append((123.0, "shelly", "cooldown", "Shellyen svarer ikke"))
        runtime._note_valve_events()
        event = runtime.change_log[-1]
        self.assertEqual((event["source"], event["changes"], event["reason"]),
                         ("Eftervarme", {"afterheat_valve_state": ["shelly", "cooldown"]}, "Shellyen svarer ikke"))


if __name__ == "__main__":
    unittest.main()
