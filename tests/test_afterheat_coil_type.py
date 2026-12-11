"""Coil type and frost lock (1.14.0-beta.33): auto finds a water coil, a choice is never overwritten."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "gateway"))

from controller_core import ControllerError, ControllerState  # noqa: E402
from hardware_profile import ANSWER_KEY, HardwareProfile  # noqa: E402


def profile_for(state):
    return HardwareProfile(state.data, state.save, state.lock, clock=lambda: 1000.0)


class CoilTypeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "controller.json"

    def state(self, saved=None):
        if saved is not None:
            self.path.write_text(json.dumps(saved), encoding="utf-8")
        return ControllerState(self.path)

    def test_new_installation_is_auto_and_electric_until_water_is_seen(self):
        state = self.state()
        self.assertEqual(state.data["afterheat_coil_choice"], "auto")
        self.assertEqual(state.data["afterheat_coil"], "electric")
        profile_for(state).update({}, bus_healthy=True, onewire_sensors=[])
        self.assertEqual(state.data["afterheat_coil"], "electric")

    def test_auto_picks_water_from_water_sensors_hac1_or_shelly(self):
        cases = (
            ({}, [{"id": "28-x", "role": "water_flow", "temperature": 40.0}], "vandfølere"),
            ({}, [{"id": "28-x", "role": "water_return", "temperature": 30.0}], "vandfølere"),
            ({"hac1_ever_seen": True}, [], "HAC 1"),
            ({"afterheat_actuator": "shelly", "afterheat_shelly_host": "shelly-ventil.local"}, [], "Shelly-ventil"),
        )
        for extra, sensors, reason in cases:
            with self.subTest(reason=reason):
                self.path.unlink(missing_ok=True)
                state = self.state()
                state.data.update(extra)
                fields = profile_for(state).update({}, bus_healthy=True, onewire_sensors=sensors)
                self.assertEqual(state.data["afterheat_coil"], "water")
                self.assertEqual(fields["hw_water_coil_evidence"], reason)
                # Saved, so the frost lock works after a restart too.
                self.assertEqual(self.state().data["afterheat_coil"], "water")

    def test_a_hac1_answer_makes_auto_water(self):
        state = self.state()
        profile_for(state).update({ANSWER_KEY: 999.0}, bus_healthy=True, onewire_sensors=[])
        self.assertEqual(state.data["afterheat_coil"], "water")

    def test_auto_never_goes_back_to_electric_by_itself(self):
        state = self.state()
        profile = profile_for(state)
        profile.update({}, bus_healthy=True, onewire_sensors=[{"id": "28-x", "role": "water_flow", "temperature": 40.0}])
        profile.update({}, bus_healthy=True, onewire_sensors=[])
        self.assertEqual(state.data["afterheat_coil"], "water")

    def test_explicit_electric_is_not_overwritten(self):
        state = self.state()
        state.configure({"afterheat_coil_choice": "electric"})
        profile_for(state).update({}, bus_healthy=True,
                                  onewire_sensors=[{"id": "28-x", "role": "water_flow", "temperature": 40.0}])
        self.assertEqual(state.data["afterheat_coil"], "electric")
        self.assertIs(state.frost_lock_in_force(), False)

    def test_no_afterheat_chosen_does_not_pick_water(self):
        state = self.state()
        state.data["afterheat_installed"] = "no"
        profile_for(state).update({}, bus_healthy=True, onewire_sensors=[{"id": "28-x", "role": "water_flow"}])
        self.assertEqual(state.data["afterheat_coil"], "electric")

    def test_saved_water_is_kept_as_a_choice_on_upgrade(self):
        state = self.state({"afterheat_coil": "water"})
        self.assertEqual(state.data["afterheat_coil_choice"], "water")
        self.assertEqual(state.data["afterheat_coil"], "water")
        state.data.update(frost_lock_enabled=True, frost_lock_latched=True)
        self.assertIs(state.frost_lock_in_force(), True)

    def test_saved_default_electric_becomes_auto_on_upgrade(self):
        state = self.state({"afterheat_coil": "electric"})
        self.assertEqual(state.data["afterheat_coil_choice"], "auto")
        self.assertEqual(state.data["afterheat_coil"], "electric")

    def test_choice_patch_values(self):
        state = self.state()
        state.configure({"afterheat_coil_choice": "water"})
        self.assertEqual((state.data["afterheat_coil_choice"], state.data["afterheat_coil"]), ("water", "water"))
        state.configure({"afterheat_coil": "electric"})
        self.assertEqual((state.data["afterheat_coil_choice"], state.data["afterheat_coil"]), ("electric", "electric"))
        state.configure({"afterheat_coil_choice": "auto"})
        self.assertEqual(state.data["afterheat_coil_choice"], "auto")
        with self.assertRaises(ControllerError):
            state.configure({"afterheat_coil_choice": "gas"})


if __name__ == "__main__":
    unittest.main()
