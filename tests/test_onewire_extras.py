import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "gateway"))

from controller_core import ControllerError, HardwareAdapter
from controller_runtime import ControllerRuntime
from onewire_extras import OneWireExtras, clean_roles, read_ds18b20


def fake_bus(root: Path, sensors: dict[str, str]) -> Path:
    for sensor_id, raw in sensors.items():
        (root / sensor_id).mkdir(parents=True)
        (root / sensor_id / "w1_slave").write_text(raw, encoding="ascii")
    return root


def reading(millidegrees: int, crc_ok: bool = True) -> str:
    return f"4b 01 4b 46 7f ff 05 10 e1 : crc=e1 {'YES' if crc_ok else 'NO'}\n4b 01 4b 46 7f ff 05 10 e1 t={millidegrees}\n"


class OneWireExtrasTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bus = fake_bus(Path(temp.name), {
            "28-000000cb29ab": reading(27100),   # water return, owned by the 1-Wire service
            "28-000000cc2944": reading(34000),   # water flow
            "28-0000000a0001": reading(19450),   # new: supply duct before the coil
            "28-0000000a0002": reading(-3250),   # new: loft
            "28-0000000a0003": reading(85000),   # power-on value, not a reading
        })

    def test_reads_values_and_rejects_bad_ones(self):
        self.assertEqual(read_ds18b20("28-0000000a0001", self.bus), 19.45)
        self.assertEqual(read_ds18b20("28-0000000a0002", self.bus), -3.25)
        self.assertIsNone(read_ds18b20("28-0000000a0003", self.bus))
        self.assertIsNone(read_ds18b20("28-missing", self.bus))

    def test_water_pair_starts_from_the_service_and_can_be_chosen(self):
        roles = {"28-0000000a0001": {"role": "t2", "name": ""}, "28-0000000a0002": {"role": "attic", "name": "Loft"}}
        extras = OneWireExtras(lambda: roles, devices=self.bus, service_url=None)
        extras.water_roles = {"28-000000cb29ab": "water_flow", "28-000000cc2944": "water_return"}
        extras._water_sensor_ids = lambda: set(extras.water_roles)
        extras.read_once(now=100.0)
        by_id = {s["id"]: s for s in extras.sensors(now=110.0)}
        # No choice saved yet: the service pairing is shown, nothing is sent back.
        self.assertEqual(by_id["28-000000cb29ab"]["role"], "water_flow")
        self.assertEqual(extras.water_assignment(), {"flow_sensor": None, "return_sensor": None})
        # The owner swaps them in the WebUI; the service is told.
        roles.update({"28-000000cc2944": {"role": "water_flow", "name": ""}, "28-000000cb29ab": {"role": "water_return", "name": ""}})
        by_id = {s["id"]: s for s in extras.sensors(now=110.0)}
        self.assertEqual((by_id["28-000000cc2944"]["role"], by_id["28-000000cc2944"]["temperature"]), ("water_flow", 34.0))
        self.assertEqual(by_id["28-000000cc2944"]["name"], "Eftervarme · frem")
        self.assertEqual(extras.water_assignment(), {"flow_sensor": "28-000000cc2944", "return_sensor": "28-000000cb29ab"})
        sensors = [by_id[k] for k in ("28-0000000a0001", "28-0000000a0002")]
        self.assertEqual(sensors[0]["name"], "T2 · før eftervarme")
        self.assertEqual(sensors[1]["name"], "Loft")
        self.assertEqual(extras.by_role("t2", now=110.0), 19.45)
        self.assertEqual(extras.by_role("attic", now=110.0), -3.25)
        self.assertIsNone(extras.by_role("t2", now=100.0 + 91))  # stale

    def test_transient_crc_failure_keeps_last_fresh_reading_and_no_duplicate_water_role(self):
        roles = {"28-0000000a0001": {"role": "after_coil", "name": ""}}
        extras = OneWireExtras(lambda: roles, devices=self.bus, service_url=None)
        extras.water_roles = {"28-000000cb29ab": "water_flow", "28-000000cc2944": "water_return"}
        extras._water_sensor_ids = lambda: set(extras.water_roles)
        extras.read_once(now=100.0)
        self.assertEqual(extras.reading("after_coil", now=105.0), (19.45, 5.0))
        # A single CRC glitch keeps the fresh value (with its real age) instead of dropping immediately.
        (self.bus / "28-0000000a0001" / "w1_slave").write_text(reading(19450, crc_ok=False), encoding="ascii")
        extras.read_once(now=110.0)
        self.assertEqual(extras.reading("after_coil", now=112.0), (19.45, 12.0))
        # Partial explicit water_flow assignment must not leave a duplicate water_flow role from the service.
        roles["28-000000cc2944"] = {"role": "water_flow", "name": ""}
        flow_ids = [s["id"] for s in extras.sensors(now=112.0) if s["role"] == "water_flow"]
        self.assertEqual(flow_ids, ["28-000000cc2944"])

    def test_role_validation(self):
        self.assertEqual(clean_roles({"28-0000000A0001": {"role": "attic", "name": " Loft "}}), {"28-0000000a0001": {"role": "attic", "name": "Loft"}})
        for bad in ({"x": {"role": "t2"}}, {"28-01": {"role": "boss"}}, {"28-0000000a0001": {"role": "t2"}, "28-0000000a0002": {"role": "t2"}},
                    {"28-0000000a0001": {"role": "water_flow"}, "28-0000000a0002": {"role": "water_flow"}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                clean_roles(bad)


class MeasuredT2Tests(unittest.TestCase):
    def make_runtime(self, state):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        runtime = ControllerRuntime(gateway_state=state, hardware=HardwareAdapter(), state_path=Path(temp.name) / "c.json")
        runtime.hardware_writes_allowed = lambda: False
        return runtime

    def test_unit_t2_copy_is_not_reported_as_before_coil(self):
        runtime = self.make_runtime({"supply_temp": 27.5, "outdoor_temp": 0.0, "extract_temp": 22.0, "exhaust_temp": 2.2})
        snapshot = runtime.snapshot()
        self.assertIsNone(snapshot["actual_supply_before_heater_temperature"])
        self.assertAlmostEqual(snapshot["actual_supply_before_heater_estimate"], 19.8, places=1)

    def test_measured_t2_from_onewire_role(self):
        runtime = self.make_runtime({})
        runtime.onewire.by_role = lambda role, now=None: 19.4 if role == "t2" else (-2.0 if role == "attic" else None)
        runtime.onewire.sensors = lambda now=None: [{"id": "28-0000000a0001", "temperature": 19.4, "role": "t2", "name": "T2 · før eftervarme"}]
        snapshot = runtime.snapshot()
        self.assertEqual(snapshot["actual_supply_before_heater_temperature"], 19.4)
        self.assertEqual(snapshot["actual_supply_before_heater_temperature_source"], "onewire_t2")
        self.assertEqual(snapshot["attic_temperature"], -2.0)

    def test_roles_are_saved_and_validated_through_configure(self):
        runtime = self.make_runtime({})
        snapshot = runtime.configure({"onewire_roles": {"28-0000000a0002": {"role": "attic", "name": "Loft"}}})
        self.assertEqual(snapshot["onewire_roles"], {"28-0000000a0002": {"role": "attic", "name": "Loft"}})
        with self.assertRaises(ControllerError):
            runtime.configure({"onewire_roles": {"nope": {"role": "t2"}}})


if __name__ == "__main__":
    unittest.main()
