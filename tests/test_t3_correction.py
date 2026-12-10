"""T3 correction (duct_t3_offset_k) applied once, where T3 comes in (Claude AI, 2026-12-10)."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "gateway"))
sys.path.insert(0, str(Path(__file__).parent))

from controller_core import HardwareAdapter
from controller_runtime import ControllerRuntime

try:
    from dantherm_controller_gateway import Gateway
except ImportError:  # serial/yaml/paho missing in a bare test environment
    Gateway = None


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


@unittest.skipIf(Gateway is None, "gateway dependencies not installed")
class T3CorrectionGatewayTests(unittest.TestCase):
    def test_offset_is_added_once_and_raw_is_kept(self):
        state = {}
        runtime = make_runtime(self, state, duct_t3_offset_k=0.35)
        gateway = make_gateway(runtime, state)
        for _ in range(3):  # repeated samples never add the offset again
            gateway.publish_temperature("extract_temp", 20.0)
            gateway.publish_temperature("extract_temperature", 20.0)
        self.assertEqual(state["extract_temp"], 20.35)
        self.assertEqual(state["extract_temperature"], 20.35)
        self.assertEqual(state["extract_temp_raw"], 20.0)
        self.assertEqual(state["extract_temperature_raw"], 20.0)
        snapshot = runtime.snapshot()
        self.assertEqual(snapshot["extract_temp_raw"], 20.0)

    def test_other_temperatures_are_not_touched(self):
        state = {}
        gateway = make_gateway(make_runtime(self, state, duct_t3_offset_k=0.35), state)
        gateway.publish_temperature("exhaust_temp", 8.0)
        gateway.publish_temperature("outdoor_temp", 3.0)
        self.assertEqual((state["exhaust_temp"], state["outdoor_temp"]), (8.0, 3.0))
        self.assertNotIn("exhaust_temp_raw", state)

    def test_zero_offset_and_missing_controller_leave_t3_as_is(self):
        state = {}
        gateway = make_gateway(make_runtime(self, state), state)
        gateway.publish_temperature("extract_temp", 21.5)
        self.assertEqual(state["extract_temp"], 21.5)
        bare = Gateway.__new__(Gateway)
        bare.state, bare.mqtt_enabled = {}, False
        bare.publish_temperature("extract_temp", 21.5)
        self.assertEqual(bare.state["extract_temp"], 21.5)

    def test_hac1_gets_the_raw_t3_so_the_round_trip_does_not_add_up(self):
        from types import SimpleNamespace
        from test_bypass_and_discovery import make_gateway as make_base_gateway

        gateway = make_base_gateway()
        gateway.controller = SimpleNamespace(engine=SimpleNamespace(frost_lock_active=False),
                                             config=SimpleNamespace(data={"duct_t3_offset_k": 0.35}))
        gateway.read_register_block = lambda _ser, slave, start, count: [0, 0, 0, 0, 2200]
        for key, value in (("outdoor_temp", 3.0), ("supply_temp", 18.0), ("extract_temp", 21.0),
                           ("exhaust_temp", 6.0)):
            gateway.publish_temperature(key, value)
        self.assertEqual(gateway.state["extract_temp"], 21.35)
        words = gateway._afterheat_temperature_words(None)
        self.assertEqual(words[2], 2100)  # register 182: the unit's own T3
        # HAC1's register 182 is read back as T3: still corrected only once.
        gateway.publish_temperature("extract_temp", words[2] / 100)
        self.assertEqual(gateway.state["extract_temp"], 21.35)
        self.assertEqual(gateway._afterheat_temperature_words(None)[2], 2100)


class T3CorrectionRuntimeTests(unittest.TestCase):
    def test_duct_loss_uses_the_corrected_t3_without_adding_it_again(self):
        # The gateway has already corrected T3: 20.0 raw + 0.35 = 20.35.
        state = {"extract_temp": 20.35, "extract_temp_raw": 20.0}
        runtime = make_runtime(self, state, duct_extract_source="room:Udsugningsrum",
                               duct_rooms_offset_k=-0.6, duct_t3_offset_k=0.35)
        runtime.onewire.by_role = lambda role: 10.0 if role == "attic" else None
        runtime.room_inputs({"source": "home_assistant", "valid_for_s": 180, "rooms": {
            "Udsugningsrum": {"temperature": 23.0, "control": False}}})
        snapshot = runtime.snapshot()
        self.assertEqual(snapshot["extract_rooms_temperature"], 22.4)  # rooms offset stays duct-only
        self.assertEqual(snapshot["extract_duct_loss_k"], 2.05)  # 22.4 - 20.35, not 22.4 - 20.70

    def test_supply_recovery_uses_the_corrected_t3(self):
        state = {"outdoor_temp": 0.0, "extract_temp": 20.0, "extract_temp_raw": 19.65}
        runtime = make_runtime(self, state, duct_t3_offset_k=0.35)
        runtime.onewire.by_role = lambda role: 15.0 if role == "t2" else None
        snapshot = runtime.snapshot()
        self.assertEqual(snapshot["supply_recovery_percent"], 75.0)  # 15 / 20, not 15 / 19.65
        self.assertEqual(runtime.engine.external.get("extract_temp"), 20.0)


if __name__ == "__main__":
    unittest.main()
