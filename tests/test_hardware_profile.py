"""Installations without a HAC 1 (1.14.0-beta.29): the hardware profile and what it switches off."""
import importlib.machinery
import json
import sys
import tempfile
import types
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "gateway"))

if "paho.mqtt.client" not in sys.modules:
    paho = types.ModuleType("paho")
    mqtt_package = types.ModuleType("paho.mqtt")
    mqtt_client = types.ModuleType("paho.mqtt.client")
    mqtt_client.__spec__ = importlib.machinery.ModuleSpec("paho.mqtt.client", loader=None)
    paho.mqtt = mqtt_package
    mqtt_package.client = mqtt_client
    sys.modules.update({"paho": paho, "paho.mqtt": mqtt_package, "paho.mqtt.client": mqtt_client})

import hardware_profile as hp
from controller_core import ControllerError, ControllerState, HardwareAdapter
from controller_runtime import ControllerRuntime
from dantherm_gateway import Gateway, crc16
from diagnostics import Diagnostics
from hardware_profile import ANSWER_KEY, LOST_SECONDS, OBSERVE_SECONDS, HardwareProfile

T0 = datetime(2026, 1, 15, 12, 0).timestamp()


class Clock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now


def make_profile(data=None, clock=None):
    data = {"afterheat_installed": "auto", "hac1_ever_seen": False, "hac1_absent_confirmed": False,
            "afterheat_actuator": "hac1", "afterheat_shelly_host": "", **(data or {})}
    saves = []
    clock = clock or Clock()
    return HardwareProfile(data, lambda: saves.append(dict(data)), clock=clock), data, saves, clock


def run(profile, clock, state, seconds, healthy=True, step=10.0, sensors=None):
    fields = None
    end = clock.now + seconds
    while clock.now < end:
        clock.now += step
        fields = profile.update(state, bus_healthy=healthy, onewire_sensors=sensors)
    return fields


class AutoRuleTests(unittest.TestCase):
    def test_never_seen_becomes_not_installed_and_is_remembered(self):
        profile, data, saves, clock = make_profile()
        state = {}
        fields = profile.update(state, bus_healthy=True)
        self.assertEqual((fields["hw_hac1"], fields["hw_afterheat"]), ("detecting", "detecting"))
        self.assertEqual(profile.hac1_poll_mode(), "full")
        fields = run(profile, clock, state, OBSERVE_SECONDS - 30)
        self.assertEqual(fields["hw_hac1"], "detecting")
        fields = run(profile, clock, state, 60)
        self.assertEqual((fields["hw_hac1"], fields["hw_afterheat"]), ("no", "no"))
        self.assertEqual((fields["hw_water_sensors"], fields["hw_afterheat_valve"]), ("no", "no"))
        self.assertIn("uden eftervarme", fields["hw_profile_text"])
        self.assertTrue(data["hac1_absent_confirmed"])
        self.assertEqual(len(saves), 1)
        self.assertEqual(profile.hac1_poll_mode(), "probe")
        self.assertFalse(profile.afterheat_present)
        # After a restart the decision stands at once (no new search).
        again = HardwareProfile(data, lambda: None, clock=clock)
        self.assertEqual(again.update(state, bus_healthy=True)["hw_hac1"], "no")

    def test_an_unhealthy_bus_does_not_count_as_observed(self):
        profile, data, _saves, clock = make_profile()
        fields = run(profile, clock, {}, OBSERVE_SECONDS * 2, healthy=False)
        self.assertEqual(fields["hw_hac1"], "detecting")
        self.assertFalse(data["hac1_absent_confirmed"])

    def test_a_hac1_fitted_later_is_found_by_the_probe(self):
        profile, data, _saves, clock = make_profile({"hac1_absent_confirmed": True})
        state = {}
        self.assertEqual(profile.update(state, bus_healthy=True)["hw_hac1"], "no")
        state[ANSWER_KEY] = clock.now
        fields = profile.update(state, bus_healthy=True)
        self.assertEqual((fields["hw_hac1"], fields["hw_afterheat"]), ("yes", "yes"))
        self.assertTrue(data["hac1_ever_seen"])
        self.assertFalse(data["hac1_absent_confirmed"])
        self.assertEqual(profile.hac1_poll_mode(), "full")

    def test_seen_then_lost_is_a_fault_never_hidden(self):
        profile, data, _saves, clock = make_profile()
        state = {ANSWER_KEY: clock.now}
        self.assertEqual(profile.update(state, bus_healthy=True)["hw_hac1"], "yes")
        self.assertTrue(data["hac1_ever_seen"])
        fields = run(profile, clock, state, LOST_SECONDS - 20)
        self.assertEqual(fields["hw_hac1"], "yes")
        fields = run(profile, clock, state, OBSERVE_SECONDS * 3)
        self.assertEqual((fields["hw_hac1"], fields["hw_afterheat"]), ("fault", "yes"))
        self.assertEqual(fields["hw_afterheat_valve"], "hac1")
        self.assertIn("svarer ikke", fields["hw_profile_text"])
        self.assertFalse(data["hac1_absent_confirmed"])
        self.assertEqual(profile.hac1_poll_mode(), "full")
        # After a restart a known HAC 1 that stays silent is still a fault, never "not installed".
        restarted = HardwareProfile(data, lambda: None, clock=clock)
        fields = run(restarted, clock, {}, LOST_SECONDS + 20)
        self.assertEqual(fields["hw_hac1"], "fault")
        # A whole dead bus is the bus alarm's business, not a HAC 1 fault.
        fields = run(restarted, clock, {}, 60, healthy=False)
        self.assertEqual(fields["hw_hac1"], "yes")
        state[ANSWER_KEY] = clock.now
        self.assertEqual(restarted.update(state, bus_healthy=True)["hw_hac1"], "yes")

    def test_installer_choice_overrides(self):
        profile, data, _saves, clock = make_profile({"afterheat_installed": "no", "hac1_ever_seen": True})
        fields = profile.update({ANSWER_KEY: clock.now}, bus_healthy=True)
        self.assertEqual((fields["hw_hac1"], fields["hw_afterheat"], fields["hw_profile_source"]),
                         ("no", "no", "manual"))
        self.assertEqual(profile.hac1_poll_mode(), "off")
        data["afterheat_installed"] = "yes"
        fields = profile.update({}, bus_healthy=True)
        self.assertEqual((fields["hw_hac1"], fields["hw_afterheat"]), ("yes", "yes"))
        fields = run(profile, clock, {}, LOST_SECONDS + 30)
        self.assertEqual(fields["hw_hac1"], "fault")

    def test_shelly_valve_and_water_sensors_without_hac1(self):
        sensors = [{"role": "water_flow", "temperature": 40.0}, {"role": "after_coil", "temperature": 21.0},
                   {"role": "attic", "temperature": 3.0}]
        profile, _data, _saves, clock = make_profile(
            {"hac1_absent_confirmed": True, "afterheat_actuator": "shelly", "afterheat_shelly_host": "shelly-x"})
        fields = profile.update({}, bus_healthy=True, onewire_sensors=sensors)
        self.assertEqual((fields["hw_hac1"], fields["hw_afterheat"]), ("no", "yes"))
        self.assertEqual((fields["hw_water_sensors"], fields["hw_afterheat_valve"]), ("yes", "shelly"))
        self.assertTrue(profile.afterheat_present)
        sensors[0]["temperature"] = None
        self.assertEqual(profile.update({}, bus_healthy=True, onewire_sensors=sensors)["hw_water_sensors"], "fault")
        # Only an attic sensor: no water side.
        fields = profile.update({}, bus_healthy=True, onewire_sensors=sensors[2:])
        self.assertEqual(fields["hw_water_sensors"], "no")


class ConfigTests(unittest.TestCase):
    def test_setting_is_validated_and_internal_flags_are_not_patchable(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "controller.json"
            config = ControllerState(path)
            self.assertEqual(config.data["afterheat_installed"], "auto")
            config.configure({"afterheat_installed": "no"})
            self.assertEqual(config.data["afterheat_installed"], "no")
            with self.assertRaises(ControllerError):
                config.configure({"afterheat_installed": "maybe"})
            with self.assertRaises(ControllerError):
                config.configure({"hac1_ever_seen": True})
            saved = json.loads(path.read_text(encoding="utf-8"))
            saved["afterheat_installed"] = "bogus"
            saved["hac1_ever_seen"] = True
            path.write_text(json.dumps(saved), encoding="utf-8")
            again = ControllerState(path)
            self.assertEqual(again.data["afterheat_installed"], "auto")
            self.assertIs(again.data["hac1_ever_seen"], True)


class EngineTests(unittest.TestCase):
    def make_runtime(self, state=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        written = []
        runtime = ControllerRuntime(
            gateway_state=state if state is not None else {"bus_traffic": True, "bus_last_frame_age": 1},
            hardware=HardwareAdapter(set_afterheat_setpoint=written.append,
                                     write_fan_pair=lambda *_a: None, set_bypass=lambda *_a: None,
                                     set_fireplace=lambda *_a: None, set_standby=lambda *_a: None),
            state_path=Path(temp.name) / "controller.json")
        return runtime, written

    def test_no_afterheat_writes_nothing_to_hac1(self):
        runtime, written = self.make_runtime()
        runtime.config.data["hac1_absent_confirmed"] = True
        runtime.refresh_measurements()
        self.assertFalse(runtime.engine.afterheat_hardware)
        snapshot = runtime.engine.apply()
        self.assertEqual(written, [])
        self.assertIsNone(snapshot.get("afterheat_command"))
        self.assertIs(snapshot.get("afterheat_frost_lock"), False)
        self.assertEqual(runtime.hac1_poll_mode(), "probe")

    def test_installed_hac1_is_steered_as_before(self):
        state = {"bus_traffic": True, "bus_last_frame_age": 1}
        runtime, written = self.make_runtime(state)
        state[ANSWER_KEY] = hp.time.monotonic()
        runtime.refresh_measurements()
        self.assertTrue(runtime.engine.afterheat_hardware and runtime.engine.hac1_hardware)
        runtime.engine.apply()
        self.assertEqual(len(written), 1)
        self.assertTrue(runtime.config.data["hac1_ever_seen"])

    def test_shelly_without_hac1_never_writes_slave_0x40(self):
        runtime, written = self.make_runtime()
        runtime.config.data.update({"hac1_absent_confirmed": True, "afterheat_actuator": "shelly",
                                    "afterheat_shelly_host": "shelly-x"})
        runtime.refresh_measurements()
        self.assertTrue(runtime.engine.afterheat_hardware)
        self.assertFalse(runtime.engine.hac1_hardware)
        runtime.engine.apply()
        self.assertEqual(written, [])

    def test_state_fields_full_and_compact(self):
        runtime, _written = self.make_runtime()
        runtime.config.data["hac1_absent_confirmed"] = True
        snapshot = runtime.snapshot()
        for key in ("hw_afterheat", "hw_hac1", "hw_water_sensors", "hw_afterheat_valve", "hw_profile_text",
                    "hw_hac1_text", "hw_afterheat_text", "hw_water_sensors_text", "hw_afterheat_valve_text",
                    "afterheat_installed", "hac1_ever_seen"):
            self.assertIn(key, snapshot)
        self.assertEqual(snapshot["hw_afterheat"], "no")
        from controller_dashboard_server import COMPACT_OMITTED_KEYS
        self.assertFalse({"hw_afterheat", "hw_hac1", "hw_profile_text"} & set(COMPACT_OMITTED_KEYS))


class DiagnosticsTests(unittest.TestCase):
    @staticmethod
    def feed(**extra):
        s = {"outdoor_temperature": -5.0, "extract_temperature": 22.0, "exhaust_temperature": 8.0,
             "actual_supply_before_heater_temperature": 18.0, "supply_recovery_percent": 85.0,
             "actual_bypass": False, "rs485_healthy": True, "effective_level": 2,
             "supply_airflow_estimate_m3h": 120.0, "filter_life_percent": 80}
        s.update(extra)
        return s

    def test_no_afterheat_raises_no_afterheat_alarms(self):
        bad = {"coil_frost_temperature": 2.0, "afterheat_fallbacks_6h": 9, "afterheat_rate_warnings_1h": 9,
               "afterheat_status_stale": True}
        d = Diagnostics()
        for offset in (0, 4000):
            r = d.update(self.feed(hw_afterheat="no", hw_hac1="no", **bad), T0 + offset)
        from diagnostics import AFTERHEAT_ONLY_ALARMS
        self.assertFalse({a["code"] for a in r["diagnostics_alarms"]} & set(AFTERHEAT_ONLY_ALARMS))
        d = Diagnostics()
        for offset in (0, 4000):
            r = d.update(self.feed(hw_afterheat="yes", hw_hac1="yes", **bad), T0 + offset)
        self.assertIn("coil_frost", {a["code"] for a in r["diagnostics_alarms"]})

    def test_lost_hac1_raises_its_alarm(self):
        d = Diagnostics()
        d.update(self.feed(hw_afterheat="yes", hw_hac1="fault"), T0)
        r = d.update(self.feed(hw_afterheat="yes", hw_hac1="fault"), T0 + 121)
        alarms = {a["code"]: a for a in r["diagnostics_alarms"]}
        self.assertIn("hac1_lost", alarms)
        self.assertIn("HAC 1", alarms["hac1_lost"]["text"])


class _Mqtt:
    def publish(self, *_args, **_kwargs):
        return None


class FakeBus:
    """The unit (slave 1) answers every read; slave 0x40 never answers."""

    def __init__(self):
        self.pending = b""
        self.requests: list[int] = []

    def write(self, _ser, data, _reason):
        self.requests.append(data[0])
        if data[0] == 1 and data[1] in (3, 4) and len(data) == 8:
            start = int.from_bytes(data[2:4], "big")
            count = int.from_bytes(data[4:6], "big")
            words = [30, 30] if (data[1], start) == (3, 66) else [2000 + i for i in range(count)]
            body = bytes([1, data[1], count * 2]) + b"".join(w.to_bytes(2, "big") for w in words)
            self.pending = body + crc16(body).to_bytes(2, "little")
        else:
            self.pending = b""
        return len(data)

    def read(self, _ser, _size):
        data, self.pending = self.pending, b""
        return data

    def to_hac1(self):
        return sum(1 for slave in self.requests if slave == 0x40)


class Ser:
    def flush(self):
        pass


class GatewayWithoutHac1Tests(unittest.TestCase):
    def make(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        gateway = Gateway.__new__(Gateway)
        gateway.device_id, gateway.device_name, gateway.prefix = "dantherm_hch5", "Dantherm HCH5", "dantherm/hch5"
        gateway.discovery, gateway.client, gateway.retain = "homeassistant", _Mqtt(), True
        gateway.control_enabled = gateway.fireplace_enabled = gateway.filter_enabled = False
        gateway.fireplace_gateway_active = False
        gateway.mqtt_enabled = False
        gateway.t2ah_spike_filter_enabled = True
        gateway.state = {"bus_traffic": True, "bus_last_frame_age": 1}
        gateway.tcp_mirror = None
        gateway.last_master_poll = 0.0
        gateway.last_bus_frame = 0.0
        gateway._register_scan_queue = []
        bus = FakeBus()
        gateway.serial_write, gateway.serial_read = bus.write, bus.read
        gateway.wait_quiet = lambda _ser, seconds=0.015: True
        runtime = ControllerRuntime(gateway_state=gateway.state, hardware=HardwareAdapter(),
                                    state_path=Path(temp.name) / "controller.json")
        clock = Clock()
        runtime.hardware_profile = HardwareProfile(runtime.config.data, runtime.config.save,
                                                   runtime.config.lock, clock=clock)
        gateway.controller = runtime
        return gateway, runtime, bus, clock

    def cycle(self, gateway):
        ser = Ser()
        gateway.poll_master_blocks(ser)
        gateway.poll_afterheat_setpoint(ser)
        gateway.poll_hrc2_t5(ser)
        gateway.poll_temperature_snapshot(ser)

    def test_mk1_humidity_is_independent_of_cold_exhaust(self):
        gateway, _, _, _ = self.make()
        read = gateway.read_register_block
        for raw, expected in ((118, 46.3), (0, None), (256, None)):
            def read_block(ser, unit, start, count, **kw):
                if (unit, start, count) == (1, 4, 5):
                    return [raw, 1500, 1150, 0, 0]
                if (unit, start, count) == (1, 0, 4):
                    return [400, 1800, 2200, 800]
                return read(ser, unit, start, count, **kw)
            gateway.read_register_block = read_block
            gateway.poll_master_blocks(Ser())
            self.assertEqual(gateway.state.get("humidity"), expected)
            self.assertEqual(gateway.state.get("relative_humidity"), expected)

    def test_runs_cleanly_and_stops_polling_slave_0x40(self):
        gateway, runtime, bus, clock = self.make()
        self.cycle(gateway)
        # While searching the HAC 1 is asked as always (and its timeouts are counted, but never
        # used for the bus health: the unit answers).
        self.assertGreater(bus.to_hac1(), 0)
        self.assertGreater(gateway.state.get("rs485_hac1_timeout", 0), 0)
        self.assertEqual(gateway.state["fan_supply_percent"], 30)
        snapshot = runtime.snapshot()
        self.assertIs(snapshot["rs485_healthy"], True)
        self.assertEqual(snapshot["hw_hac1"], "detecting")
        for _ in range(int(OBSERVE_SECONDS // 30) + 2):
            clock.now += 30
            runtime.refresh_measurements()
        self.assertEqual(runtime.hac1_poll_mode(), "probe")
        self.assertTrue(runtime.config.data["hac1_absent_confirmed"])
        counters = {k: v for k, v in gateway.state.items() if k.startswith("rs485_hac1_")}
        before = bus.to_hac1()
        for _ in range(3):
            self.cycle(gateway)
        # One uncounted probe at most, nothing else on slave 0x40.
        self.assertLessEqual(bus.to_hac1() - before, 1)
        self.assertEqual({k: v for k, v in gateway.state.items() if k.startswith("rs485_hac1_")}, counters)
        self.assertGreater(gateway.state.get("rs485_unit_ok", 0), 0)
        # No writes to HAC 1 and no T2 feed either, even as bus master.
        gateway.last_afterheat_temperature_refresh = gateway.last_unit_supply_feed = 0.0
        runtime.hardware_writes_allowed = lambda: True
        gateway.state["heating_coil_after_temperature"] = 21.0
        before = bus.to_hac1()
        self.assertFalse(gateway.refresh_afterheat_temperature_block_if_due(Ser(), now=1e9))
        self.assertFalse(gateway.feed_unit_supply_temperature_if_due(Ser(), now=1e9))
        self.assertEqual(bus.to_hac1(), before)
        del runtime.hardware_writes_allowed
        snapshot = runtime.snapshot()
        self.assertEqual((snapshot["hw_afterheat"], snapshot["hw_hac1"]), ("no", "no"))
        self.assertIs(snapshot["rs485_healthy"], True)
        runtime.tick()
        diagnostics = runtime.update_diagnostics()
        codes = {a["code"] for a in diagnostics.get("diagnostics_alarms") or []}
        self.assertFalse(codes & {"afterheat_no_lift", "coil_frost", "afterheat_water_cold", "hac1_lost",
                                  "afterheat_status_stale", "bus_unhealthy", "sensor_missing"})

    def test_installer_no_means_slave_0x40_is_never_asked(self):
        gateway, runtime, bus, _clock = self.make()
        runtime.config.configure({"afterheat_installed": "no"})
        runtime.refresh_measurements()
        self.cycle(gateway)
        self.assertEqual(bus.to_hac1(), 0)
        self.assertNotIn("rs485_hac1_timeout", gateway.state)

    def test_passive_hcp4_traffic_from_hac1_counts_as_an_answer(self):
        gateway, runtime, _bus, _clock = self.make()
        body = bytes([0x40, 3, 10]) + b"".join(w.to_bytes(2, "big") for w in (0x3000, 0x1100, 0, 700, 0))
        gateway.decode(body + crc16(body).to_bytes(2, "little"))
        runtime.refresh_measurements()
        self.assertTrue(runtime.config.data["hac1_ever_seen"])
        self.assertEqual(runtime.snapshot()["hw_hac1"], "yes")


if __name__ == "__main__":
    unittest.main()
