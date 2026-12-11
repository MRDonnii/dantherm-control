"""The extract temperature where T3 comes in: the own duct sensor, else the unit's raw T3, never corrected.

Until 1.14.0-beta.31 the gateway added duct_t3_offset_k to T3 here. Since
1.14.0-beta.32 the own 1-Wire sensor in the extract duct is the extract
temperature while it is healthy, else the unit's raw T3; no offset is added
to either (Claude AI, 2026-12-11).
"""
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "gateway"))
sys.path.insert(0, str(Path(__file__).parent))

import extract_duct_sensor as eds
from controller_core import HardwareAdapter
from controller_runtime import ControllerRuntime

try:
    from dantherm_controller_gateway import Gateway
except ImportError:  # serial/yaml/paho missing in a bare test environment
    Gateway = None

DUCT_ID = "28-0000000000aa"


def make_runtime(test, state, **config):
    temp = tempfile.TemporaryDirectory()
    test.addCleanup(temp.cleanup)
    runtime = ControllerRuntime(gateway_state=state, hardware=HardwareAdapter(),
                                state_path=Path(temp.name) / "controller.json")
    if config:
        runtime.configure(config, apply=False)
    return runtime


def make_gateway(runtime, state):
    gateway = Gateway.__new__(Gateway)
    gateway.state = state
    gateway.controller = runtime
    gateway.mqtt_enabled = False
    return gateway


def with_duct_sensor(runtime, value, age=5.0):
    runtime.configure({"onewire_roles": {DUCT_ID: {"role": "extract_duct", "name": ""}}}, apply=False)
    runtime.onewire.readings = {DUCT_ID: (value, time.monotonic() - age)}


def publish_t3(gateway, raw):
    gateway.publish_temperature("extract_temp", raw)
    gateway.publish_temperature("extract_temperature", raw)


@unittest.skipIf(Gateway is None, "gateway dependencies not installed")
class ExtractAirGatewayTests(unittest.TestCase):
    def test_no_offset_is_added_any_more_and_raw_is_kept(self):
        state = {}
        runtime = make_runtime(self, state, duct_t3_offset_k=0.35)  # an old setting is ignored
        gateway = make_gateway(runtime, state)
        for _ in range(3):
            publish_t3(gateway, 20.0)
        self.assertEqual(state["extract_temp"], 20.0)
        self.assertEqual(state["extract_temperature"], 20.0)
        self.assertEqual(state["extract_temp_raw"], 20.0)
        self.assertEqual(state["extract_temperature_raw"], 20.0)
        self.assertEqual(state["extract_air_source"], "t3")
        self.assertEqual(state["extract_air_status"], "not_configured")
        snapshot = runtime.snapshot()
        self.assertEqual(snapshot["extract_temp_raw"], 20.0)
        self.assertEqual(snapshot["extract_air_status"], "not_configured")
        self.assertFalse(snapshot["extract_air_fallback"])

    def test_healthy_duct_sensor_is_the_extract_temperature_everywhere(self):
        state = {"outdoor_temp": 0.0}
        runtime = make_runtime(self, state)
        with_duct_sensor(runtime, 21.1)
        gateway = make_gateway(runtime, state)
        publish_t3(gateway, 20.3)
        self.assertEqual((state["extract_temp"], state["extract_temperature"]), (21.1, 21.1))
        self.assertEqual((state["extract_temp_raw"], state["extract_temperature_raw"]), (20.3, 20.3))
        self.assertEqual(state["extract_air_source"], "onewire_extract_duct")
        self.assertEqual(state["extract_air_from_duct"], 1.0)
        runtime.onewire.by_role = lambda role: 15.0 if role == "t2" else None
        runtime.refresh_measurements()
        snapshot = runtime.snapshot()
        # Control, recovery and the API all get the duct sensor, without any correction.
        self.assertEqual(runtime.engine.external.get("extract_temp"), 21.1)
        self.assertEqual(snapshot["extract_air_temperature"], 21.1)
        self.assertEqual(snapshot["extract_air_temperature_source"], "onewire_extract_duct")
        self.assertEqual(snapshot["extract_air_status"], "ok")
        self.assertEqual(snapshot["supply_recovery_percent"], round(15.0 / 21.1 * 100, 1))
        self.assertEqual(snapshot["extract_temp_raw"], 20.3)
        feed = runtime.update_diagnostics(now=1000.0)
        self.assertNotIn("extract_duct_fallback", {alarm["code"] for alarm in feed.get("diagnostics_alarms") or []})

    def test_falls_back_to_raw_t3_visibly_and_returns_after_a_wait(self):
        state = {}
        runtime = make_runtime(self, state)
        with_duct_sensor(runtime, 21.1)
        gateway = make_gateway(runtime, state)
        publish_t3(gateway, 20.3)
        self.assertEqual(state["extract_temp"], 21.1)
        # The sensor stops answering: raw T3, and it says why.
        runtime.onewire.readings = {DUCT_ID: (21.1, time.monotonic() - eds.STALE_S - 5)}
        publish_t3(gateway, 20.4)
        self.assertEqual(state["extract_temp"], 20.4)
        self.assertEqual(state["extract_air_source"], "t3")
        self.assertEqual(state["extract_air_status"], "stale")
        self.assertEqual(state["extract_air_from_duct"], 0.0)
        snapshot = runtime.snapshot()
        self.assertTrue(snapshot["extract_air_fallback"])
        self.assertEqual(snapshot["extract_air_temperature_source"], "t3")
        # Healthy again: it waits RETURN_AFTER_S before it is used again.
        runtime.onewire.readings = {DUCT_ID: (21.2, time.monotonic())}
        publish_t3(gateway, 20.4)
        self.assertEqual(state["extract_temp"], 20.4)
        self.assertEqual(state["extract_air_status"], "returning")
        runtime.extract_air_chooser.fault_at -= eds.RETURN_AFTER_S + 1
        publish_t3(gateway, 20.4)
        self.assertEqual(state["extract_temp"], 21.2)
        self.assertEqual(state["extract_air_status"], "ok")

    def test_a_sensor_far_from_t3_is_not_used(self):
        state = {}
        runtime = make_runtime(self, state)
        with_duct_sensor(runtime, 31.0)  # 10 K from T3: not in the extract duct
        gateway = make_gateway(runtime, state)
        publish_t3(gateway, 21.0)
        self.assertEqual(state["extract_temp"], 21.0)
        self.assertEqual(state["extract_air_status"], "disagree")

    def test_role_without_a_reading_is_missing_not_silent(self):
        state = {}
        runtime = make_runtime(self, state)
        runtime.configure({"onewire_roles": {DUCT_ID: {"role": "extract_duct", "name": ""}}}, apply=False)
        gateway = make_gateway(runtime, state)
        publish_t3(gateway, 21.0)
        self.assertEqual(state["extract_temp"], 21.0)
        self.assertEqual(state["extract_air_status"], "missing")
        self.assertTrue(runtime.snapshot()["extract_air_fallback"])

    def test_a_broken_choice_never_loses_t3(self):
        state = {}
        runtime = make_runtime(self, state)
        gateway = make_gateway(runtime, state)
        runtime.extract_air_for = lambda _raw: 1 / 0
        publish_t3(gateway, 21.0)
        self.assertEqual(state["extract_temp"], 21.0)
        self.assertEqual(state["extract_air_status"], "error")

    def test_other_temperatures_are_not_touched(self):
        state = {}
        runtime = make_runtime(self, state)
        with_duct_sensor(runtime, 21.1)
        gateway = make_gateway(runtime, state)
        gateway.publish_temperature("exhaust_temp", 8.0)
        gateway.publish_temperature("outdoor_temp", 3.0)
        self.assertEqual((state["exhaust_temp"], state["outdoor_temp"]), (8.0, 3.0))
        self.assertNotIn("exhaust_temp_raw", state)

    def test_missing_controller_leaves_t3_as_is(self):
        bare = Gateway.__new__(Gateway)
        bare.state, bare.mqtt_enabled = {}, False
        bare.publish_temperature("extract_temp", 21.5)
        self.assertEqual(bare.state["extract_temp"], 21.5)
        self.assertEqual(bare.state["extract_air_source"], "t3")

    def test_hac1_gets_the_raw_t3_so_the_round_trip_keeps_it_raw(self):
        from types import SimpleNamespace
        from test_bypass_and_discovery import make_gateway as make_base_gateway

        gateway = make_base_gateway()
        gateway.controller = SimpleNamespace(engine=SimpleNamespace(frost_lock_active=False),
                                             extract_air_for=lambda raw: (21.8, "ok"))
        gateway.read_register_block = lambda _ser, slave, start, count: [0, 0, 0, 0, 2200]
        for key, value in (("outdoor_temp", 3.0), ("supply_temp", 18.0), ("extract_temp", 21.0),
                           ("exhaust_temp", 6.0)):
            gateway.publish_temperature(key, value)
        self.assertEqual(gateway.state["extract_temp"], 21.8)  # the duct sensor
        words = gateway._afterheat_temperature_words(None)
        self.assertEqual(words[2], 2100)  # register 182: the unit's own T3, not the duct sensor
        # HAC1's register 182 is read back as T3: the raw value stays the unit's.
        gateway.publish_temperature("extract_temp", words[2] / 100)
        self.assertEqual(gateway.state["extract_temp_raw"], 21.0)
        self.assertEqual(gateway._afterheat_temperature_words(None)[2], 2100)


class ExtractAirRuntimeTests(unittest.TestCase):
    def test_duct_loss_uses_the_extract_temperature_as_given(self):
        state = {"extract_temp": 20.35, "extract_temp_raw": 20.0, "extract_air_source": "onewire_extract_duct"}
        runtime = make_runtime(self, state, duct_extract_source="room:Udsugningsrum",
                               duct_rooms_offset_k=-0.6, duct_t3_offset_k=0.35)
        runtime.onewire.by_role = lambda role: 10.0 if role == "attic" else None
        runtime.room_inputs({"source": "home_assistant", "valid_for_s": 180, "rooms": {
            "Udsugningsrum": {"temperature": 23.0, "control": False}}})
        snapshot = runtime.snapshot()
        self.assertEqual(snapshot["extract_rooms_temperature"], 22.4)  # rooms offset stays duct-only
        self.assertEqual(snapshot["extract_duct_loss_k"], 2.05)  # 22.4 - 20.35, nothing added
        self.assertEqual(snapshot["extract_air_temperature_source"], "onewire_extract_duct")

    def test_suggestion_action_is_refused(self):
        from controller_core import ControllerError
        runtime = make_runtime(self, {})
        with self.assertRaises(ControllerError):
            runtime.configure({"duct_t3_offset_use_suggestion": True}, apply=False)
        runtime.configure({"duct_t3_offset_use_suggestion": False}, apply=False)  # harmless no-op
        self.assertNotIn("duct_t3_offset_use_suggestion", runtime.config.data)


if __name__ == "__main__":
    unittest.main()
