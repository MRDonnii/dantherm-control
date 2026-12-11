import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "gateway"))

import fan_commissioning  # noqa: E402
import fan_steps  # noqa: E402
from controller_core import ControllerError, ControllerState, HardwareAdapter  # noqa: E402
from controller_runtime import ControllerRuntime  # noqa: E402
from master_arbitration import MasterArbitrator, crc16  # noqa: E402


def fc06(slave, register, value):
    body = bytes([slave, 6]) + register.to_bytes(2, "big") + value.to_bytes(2, "big")
    return body + crc16(body).to_bytes(2, "little")


def fc16(slave, start, values):
    body = bytes([slave, 16]) + start.to_bytes(2, "big") + len(values).to_bytes(2, "big") + bytes([2 * len(values)])
    body += b"".join(value.to_bytes(2, "big") for value in values)
    return body + crc16(body).to_bytes(2, "little")


def press(arbitrator, supply, extract, now):
    """The HCP 4 writes 67 before 66 when a step is pressed."""
    arbitrator.observe_frame(fc06(1, 67, supply), now=now)
    arbitrator.observe_frame(fc06(1, 66, extract), now=now + 0.05)


def settled(supply, extract, age=3.0, stable=20.0, previous=None):
    """An HCP 4 pair as hcp4_fan_writes() reports it, settled unless told otherwise."""
    return {"supply": supply, "extract": extract, "supply_age": age, "extract_age": age,
            "stable_seconds": stable, "previous": previous}


# Measured live on an HCH 5 MK1 + HCP 4: knobs extract 85 / supply 73, offset 30 (set by an HRC 2).
MEASURED = {1: (14, 26), 2: (44, 56), 3: (74, 86), 4: (88, 100)}


class StateMigrationTests(unittest.TestCase):
    def state(self, saved=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "controller.json"
        if saved is not None:
            path.write_text(json.dumps(saved))
        return ControllerState(path), path

    def test_new_install_is_pending(self):
        state, _ = self.state()
        record = state.snapshot()["fan_commissioning"]
        self.assertEqual(record["status"], "pending")
        self.assertTrue(record["pending"])
        self.assertIn("fabrikkens", record["text"])

    def test_existing_factory_file_is_pending(self):
        state, path = self.state({"fan_settings": dict(fan_steps.DEFAULT_FAN_SETTINGS), "fan_step_count": 4})
        self.assertEqual(state.data["fan_commissioning"]["status"], "pending")
        # The decision is saved, so it is made once.
        self.assertEqual(json.loads(path.read_text())["fan_commissioning"]["status"], "pending")

    def test_existing_tuned_file_is_done(self):
        state, path = self.state({"fan_settings": {"supply": 73, "extract": 85, "offset": 30}})
        record = state.data["fan_commissioning"]
        self.assertEqual((record["status"], record["source"]), ("done", "confirmed_current"))
        self.assertEqual((record["supply_gear"], record["extract_gear"], record["offset"]), (73, 85, 30))
        self.assertEqual(json.loads(path.read_text())["fan_commissioning"]["source"], "confirmed_current")

    def test_existing_six_step_file_is_done(self):
        state, _ = self.state({"fan_step_count": 6, "fan_settings": dict(fan_steps.DEFAULT_FAN_SETTINGS)})
        self.assertEqual(state.data["fan_commissioning"]["status"], "done")

    def test_changed_step_four_alone_counts_as_tuned(self):
        settings = dict(fan_steps.DEFAULT_FAN_SETTINGS, max_supply=90)
        self.assertEqual(fan_commissioning.migrate({"fan_settings": settings})["status"], "done")

    def test_saved_record_is_kept(self):
        record = {"status": "pending", "source": None, "supply_gear": None, "extract_gear": None, "offset": None, "at": None}
        state, _ = self.state({"fan_settings": {"supply": 73, "extract": 85, "offset": 30}, "fan_commissioning": record})
        self.assertEqual(state.data["fan_commissioning"]["status"], "pending")

    def test_broken_record_is_migrated_again(self):
        state, _ = self.state({"fan_settings": {"supply": 73, "extract": 85}, "fan_commissioning": {"status": "x"}})
        self.assertEqual(state.data["fan_commissioning"]["source"], "confirmed_current")


class SaveTests(unittest.TestCase):
    def state(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return ControllerState(Path(temp.name) / "controller.json")

    def test_manual_entry_writes_four_steps(self):
        state = self.state()
        state.configure({"fan_commissioning_save": {"source": "manual", "supply": 73, "extract": 85, "offset": 30}})
        self.assertEqual(state.data["fan_settings"]["supply"], 73)
        self.assertEqual(state.data["fan_settings"]["extract"], 85)
        self.assertEqual(state.data["fan_settings"]["offset"], 30)
        ladder = state.snapshot()["fan_steps"]["ladder"]
        self.assertEqual((ladder[1]["supply"], ladder[1]["extract"]), (13, 25))
        # Step 4: extract (the higher fan) at 100, supply keeps the difference of 12.
        self.assertEqual((ladder[4]["supply"], ladder[4]["extract"]), (88, 100))
        record = state.snapshot()["fan_commissioning"]
        self.assertEqual((record["status"], record["source"]), ("done", "manual"))
        self.assertIn("i hånden", record["text"])

    def test_manual_offset_defaults_to_25(self):
        state = self.state()
        state.configure({"fan_commissioning_save": {"source": "manual", "supply": 60, "extract": 70}})
        self.assertEqual(state.data["fan_settings"]["offset"], 25)

    def test_manual_entry_rejects_out_of_range(self):
        state = self.state()
        for bad in ({"supply": 45, "extract": 70}, {"supply": 60, "extract": 93}, {"supply": 60, "extract": 70, "offset": 31},
                    {"supply": 60.5, "extract": 70}, {"supply": True, "extract": 70}, {"extract": 70}):
            with self.subTest(bad=bad), self.assertRaises(ControllerError):
                state.configure({"fan_commissioning_save": {"source": "manual", **bad}})
        self.assertEqual(state.data["fan_commissioning"]["status"], "pending")
        self.assertEqual(state.data["fan_settings"], fan_steps.DEFAULT_FAN_SETTINGS)

    def test_supply_above_extract_is_refused(self):
        state = self.state()
        with self.assertRaises(ControllerError):
            state.configure({"fan_commissioning_save": {"source": "manual", "supply": 80, "extract": 60}})
        self.assertEqual(state.data["fan_commissioning"]["status"], "pending")

    def test_keep_current(self):
        state = self.state()
        state.configure({"fan_commissioning_save": {"source": "confirmed_current"}})
        record = state.data["fan_commissioning"]
        self.assertEqual((record["status"], record["source"], record["supply_gear"]), ("done", "confirmed_current", 64))
        self.assertEqual(state.data["fan_settings"], fan_steps.DEFAULT_FAN_SETTINGS)

    def test_unknown_source_and_shape(self):
        state = self.state()
        for bad in ({"source": "guess"}, "manual", None):
            with self.subTest(bad=bad), self.assertRaises(ControllerError):
                state.configure({"fan_commissioning_save": bad})

    def test_step_four_higher_fan_100_same_difference(self):
        _, values = fan_commissioning.save_values({"source": "manual", "supply": 80, "extract": 90},
                                                  {"max_supply": 70, "max_extract": 100})
        self.assertEqual((values["max_supply"], values["max_extract"]), (90, 100))
        _, values = fan_commissioning.save_values({"source": "manual", "supply": 64, "extract": 64}, {})
        self.assertEqual((values["max_supply"], values["max_extract"]), (100, 100))
        self.assertEqual(fan_commissioning.step4_for(86, 74), {"supply": 100, "extract": 88})

    def test_manual_knobs_give_the_measured_steps(self):
        state = self.state()
        state.configure({"fan_commissioning_save": {"source": "manual", "input": "knobs",
                                                    "supply_knob": 73, "extract_knob": 85, "offset": 30}})
        settings = state.data["fan_settings"]
        self.assertEqual((settings["supply"], settings["extract"], settings["offset"]), (74, 86, 30))
        self.assertEqual((settings["max_supply"], settings["max_extract"]), (88, 100))
        ladder = state.snapshot()["fan_steps"]["ladder"]
        self.assertEqual({level: (ladder[level]["supply"], ladder[level]["extract"]) for level in (1, 2, 3, 4)}, MEASURED)
        record = state.data["fan_commissioning"]
        self.assertEqual((record["source"], record["supply_gear"], record["extract_gear"]), ("manual", 74, 86))

    def test_manual_knobs_refuse_other_values(self):
        state = self.state()
        for bad in ({"supply_knob": 74, "extract_knob": 85}, {"supply_knob": 73}, {"supply_knob": 73, "extract_knob": 94},
                    {"supply_knob": True, "extract_knob": 85}, {"supply_knob": "x", "extract_knob": 85}):
            with self.subTest(bad=bad), self.assertRaises(ControllerError):
                state.configure({"fan_commissioning_save": {"source": "manual", "input": "knobs", **bad}})
        with self.assertRaises(ControllerError):
            state.configure({"fan_commissioning_save": {"source": "manual", "input": "dials", "supply": 60, "extract": 70}})
        self.assertEqual(state.data["fan_settings"], fan_steps.DEFAULT_FAN_SETTINGS)

    def test_six_steps_use_the_new_step_four(self):
        state = self.state()
        state.configure({"fan_step_count": 6, "six_step_source": "saved"})
        state.configure({"fan_commissioning_save": {"source": "manual", "input": "knobs", "supply_knob": 73,
                                                    "extract_knob": 85, "offset": 30, "rebuild_six": True}})
        six = state.data["six_step_profiles"]
        self.assertEqual((six[6]["supply"], six[6]["extract"]), (88, 100))
        self.assertEqual((six[5]["supply"], six[5]["extract"]), (81, 93))


class KnobTests(unittest.TestCase):
    def test_sixteen_printed_values_plus_one(self):
        self.assertEqual(len(fan_commissioning.KNOB_VALUES), 16)
        self.assertEqual(fan_commissioning.KNOB_VALUES[0], 46)
        self.assertEqual(fan_commissioning.KNOB_VALUES[-1], 91)
        self.assertEqual(fan_commissioning.knob_to_gear("supply", 73), 74)
        self.assertEqual(fan_commissioning.knob_to_gear("extract", 85), 86)
        self.assertEqual(fan_commissioning.knob_to_gear("extract", "70"), 71)
        self.assertEqual(fan_commissioning.knob_to_gear("supply", 91), 92)
        for bad in (45, 47, 92, 73.5, None, "", True, "C"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fan_commissioning.knob_to_gear("supply", bad)
        with self.assertRaises(ValueError):
            fan_commissioning.knob_to_gear("left", 73)


class CaptureTests(unittest.TestCase):
    def test_arbitrator_keeps_foreign_fan_writes(self):
        arbitrator = MasterArbitrator()
        press(arbitrator, 73, 85, now=100.0)
        bus = arbitrator.hcp4_fan_writes(now=110.0)
        self.assertEqual((bus["supply"], bus["extract"]), (73, 85))
        self.assertEqual(bus["supply_age"], 10.0)

    def test_arbitrator_ignores_own_writes_and_other_slaves(self):
        arbitrator = MasterArbitrator()
        frame = fc06(1, 67, 50)
        arbitrator.note_own_frame(frame, now=10.0)
        arbitrator.observe_frame(frame, now=10.01)
        arbitrator.observe_frame(fc06(0x40, 66, 50), now=10.02)
        self.assertIsNone(arbitrator.hcp4_fan_writes(now=11.0)["supply"])
        self.assertIsNone(arbitrator.hcp4_fan_writes(now=11.0)["extract"])

    def test_arbitrator_reads_fc16_block(self):
        arbitrator = MasterArbitrator()
        arbitrator.observe_frame(fc16(1, 66, [85, 73]), now=5.0)
        bus = arbitrator.hcp4_fan_writes(now=6.0)
        self.assertEqual((bus["supply"], bus["extract"]), (73, 85))

    def test_capture_step3(self):
        captures = fan_commissioning.capture("step3", settled(73, 85), {})
        self.assertEqual((captures["step3"]["supply"], captures["step3"]["extract"]), (73, 85))

    def test_capture_needs_a_fresh_write(self):
        for bus in (None, {"supply": None, "extract": None, "supply_age": None, "extract_age": None},
                    {"supply": 73, "extract": 85, "supply_age": 181, "extract_age": 2, "stable_seconds": 181}):
            with self.subTest(bus=bus), self.assertRaises(ValueError) as caught:
                fan_commissioning.capture("step3", bus, {})
            self.assertIn("til lampen for trin 3 lyser", str(caught.exception))

    def test_capture_waits_until_the_pair_has_settled(self):
        with self.assertRaises(ValueError) as caught:
            fan_commissioning.capture("step3", settled(74, 86, stable=9.2), {})
        self.assertIn("Vent ca. 6 sekunder", str(caught.exception))
        with self.assertRaises(ValueError):
            fan_commissioning.capture("step3", {"supply": 74, "extract": 86, "supply_age": 1, "extract_age": 1}, {})
        self.assertIn("step3", fan_commissioning.capture("step3", settled(74, 86, stable=15.0), {}))
        # A direct jump (not ramp-sized) only needs 15 s.
        self.assertIn("step2", fan_commissioning.capture("step2", settled(44, 56, stable=16, previous={"supply": 74, "extract": 86}), {}))

    def test_ramp_values_are_not_captured(self):
        """HCP 4 step 3 -> 2, measured: 74/86, then 64/76, 54/66 and 44/56 about every 30 s."""
        arbitrator = MasterArbitrator()
        press(arbitrator, 74, 86, now=1000.0)
        self.assertIn("step3", fan_commissioning.capture("step3", arbitrator.hcp4_fan_writes(now=1020.0), {}))
        for at, pair in ((1100.0, (64, 76)), (1130.0, (54, 66)), (1160.0, (44, 56))):
            press(arbitrator, *pair, now=at)
            # 20 s after each ramp step: stable longer than 15 s, but still possibly mid-ramp.
            bus = arbitrator.hcp4_fan_writes(now=at + 20)
            self.assertEqual((bus["supply"], bus["extract"], bus["stable_seconds"]), (*pair, 20.0))
            with self.subTest(pair=pair), self.assertRaises(ValueError) as caught:
                fan_commissioning.capture("step2", bus, {})
            self.assertIn("ved at skifte trin", str(caught.exception))
        bus = arbitrator.hcp4_fan_writes(now=1206.0)
        self.assertEqual(bus["previous"], {"supply": 54, "extract": 66})
        captures = fan_commissioning.capture("step2", bus, {})
        self.assertEqual((captures["step2"]["supply"], captures["step2"]["extract"]), MEASURED[2])

    def test_arbitrator_pair_ignores_the_half_written_pair(self):
        arbitrator = MasterArbitrator()
        press(arbitrator, 74, 86, now=10.0)
        press(arbitrator, 88, 100, now=40.0)
        bus = arbitrator.hcp4_fan_writes(now=50.0)
        self.assertEqual(bus["previous"], {"supply": 74, "extract": 86})
        self.assertEqual(bus["stable_seconds"], 10.0)

    def test_capture_step3_range(self):
        with self.assertRaises(ValueError) as caught:
            fan_commissioning.capture("step3", settled(*MEASURED[4]), {})
        self.assertIn("lampen for trin 3", str(caught.exception))
        with self.assertRaises(ValueError):
            fan_commissioning.capture("step9", settled(60, 60), {})
        self.assertIn("step4", fan_commissioning.capture("step4", settled(*MEASURED[4]), {}))

    def test_supply_above_extract_warns(self):
        captures = fan_commissioning.capture("step3", settled(80, 70), {})
        self.assertTrue(fan_commissioning.capture_warnings(captures))

    def test_step_four_below_step_three_warns(self):
        captures = {"step3": {"supply": 74, "extract": 86}, "step4": {"supply": 64, "extract": 76}}
        self.assertIn("Trin 4 er lavere", fan_commissioning.capture_warnings(captures)[0])

    def test_offset_from_the_measured_steps(self):
        captures = {f"step{level}": {"supply": pair[0], "extract": pair[1]} for level, pair in MEASURED.items()}
        self.assertEqual(fan_commissioning.derive_offset(captures), (30, []))

    def test_offset_from_steps_one_and_two(self):
        captures = {"step3": {"supply": 73, "extract": 85}, "step2": {"supply": 43, "extract": 55},
                    "step1": {"supply": 13, "extract": 25}}
        self.assertEqual(fan_commissioning.derive_offset(captures), (30, []))
        self.assertEqual(fan_commissioning.derive_offset({"step3": captures["step3"]}), (None, []))

    def test_offset_skips_step_one_clamped_at_gear_one(self):
        captures = {"step3": {"supply": 46, "extract": 85}, "step1": {"supply": 1, "extract": 35}}
        self.assertEqual(fan_commissioning.derive_offset(captures), (25, []))

    def test_offset_disagreement_and_range_warn(self):
        offset, warnings = fan_commissioning.derive_offset(
            {"step3": {"supply": 73, "extract": 85}, "step2": {"supply": 43, "extract": 65}})
        self.assertIsNone(offset)
        self.assertTrue(warnings)
        offset, warnings = fan_commissioning.derive_offset(
            {"step3": {"supply": 73, "extract": 85}, "step2": {"supply": 73, "extract": 85}})
        self.assertIsNone(offset)
        self.assertIn("10 til 30", warnings[0])


class SixFromCommissioningTests(unittest.TestCase):
    def state(self, saved=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "controller.json"
        if saved is not None:
            path.write_text(json.dumps(saved))
        return ControllerState(path)

    @staticmethod
    def pairs(profiles):
        return {int(level): (int(v["extract"]), int(v["supply"])) for level, v in profiles.items()}

    def test_table_keeps_the_four_points_and_adds_two(self):
        six = fan_steps.six_from_commissioning({"supply": 73, "extract": 85, "offset": 30, "max_supply": 100, "max_extract": 100})
        # extract 25/55/85/100, supply 13/43/73/100; nominal step 3 becomes step 4.
        self.assertEqual(self.pairs(six), {1: (25, 13), 2: (55, 43), 3: (70, 58), 4: (85, 73), 5: (93, 87), 6: (100, 100)})
        self.assertEqual(six[4]["name"], "Nominel")

    def test_factory_values_and_rounding_half_up(self):
        six = fan_steps.six_from_commissioning(dict(fan_steps.DEFAULT_FAN_SETTINGS))
        self.assertEqual([v["extract"] for v in six.values()], [14, 39, 52, 64, 82, 100])

    def test_supply_clamped_to_extract_on_every_step(self):
        six = fan_steps.six_from_commissioning({"supply": 70, "extract": 70, "offset": 25, "max_supply": 100, "max_extract": 90})
        for values in six.values():
            self.assertLessEqual(values["supply"], values["extract"])
        fan_steps.validate_ladder({level: dict(v) for level, v in six.items()})

    def test_switch_four_to_six_builds_from_commissioning_and_moves_choices(self):
        state = self.state()
        state.configure({"fan_commissioning_save": {"source": "manual", "supply": 73, "extract": 85, "offset": 30}})
        state.configure({"local_normal_level": 3, "night_level": 2, "vacation_level": 1, "local_max_level": 4})
        state.configure({"fan_step_count": 6})
        self.assertEqual(self.pairs(state.data["six_step_profiles"])[4], (85, 73))
        self.assertEqual(self.pairs(state.data["profiles"])[4], (85, 73))
        self.assertEqual(state.data["local_normal_level"], 4)
        self.assertEqual(state.data["night_level"], 2)
        self.assertEqual(state.data["vacation_level"], 1)
        self.assertEqual(state.data["local_max_level"], 6)
        # Back to four steps: the commissioning itself, nominal back on step 3.
        state.configure({"fan_step_count": 4})
        self.assertEqual(self.pairs(state.data["profiles"])[3], (85, 73))
        self.assertEqual(state.data["local_normal_level"], 3)

    def test_switch_with_air_balance_on(self):
        state = self.state()
        state.configure({"fan_commissioning_save": {"source": "manual", "supply": 60, "extract": 80, "offset": 25},
                         "balance_enabled": True, "local_normal_level": 3})
        state.configure({"fan_step_count": 6})
        self.assertEqual(state.data["local_normal_level"], 4)
        self.assertEqual([v["extract"] for v in state.data["profiles"].values()], [30, 55, 68, 80, 90, 100])
        for values in state.data["profiles"].values():
            self.assertLessEqual(values["supply"], values["extract"])

    def test_saved_six_table_can_be_kept_on_switch(self):
        state = self.state()
        state.configure({"fan_step_count": 6, "six_step_source": "saved"})
        self.assertEqual(self.pairs(state.data["six_step_profiles"]), self.pairs(fan_steps.SIX_DEFAULT_PROFILES))
        with self.assertRaises(ControllerError):
            state.configure({"six_step_source": "guess"})

    def test_live_six_step_table_is_not_touched_by_migration(self):
        table = {"1": {"extract": 30, "supply": 20, "name": "a"}, "2": {"extract": 45, "supply": 33, "name": "b"},
                 "3": {"extract": 60, "supply": 45, "name": "c"}, "4": {"extract": 70, "supply": 55, "name": "d"},
                 "5": {"extract": 85, "supply": 67, "name": "e"}, "6": {"extract": 100, "supply": 80, "name": "f"}}
        state = self.state({"fan_step_count": 6, "six_step_profiles": table,
                            "fan_settings": {"supply": 55, "extract": 70, "offset": 25}})
        self.assertEqual(self.pairs(state.data["six_step_profiles"]), self.pairs(table))
        self.assertEqual(state.data["fan_commissioning"]["source"], "confirmed_current")

    def test_commissioning_save_on_six_steps_rebuilds_only_when_asked(self):
        state = self.state()
        state.configure({"fan_step_count": 6, "six_step_source": "saved"})
        before = self.pairs(state.data["six_step_profiles"])
        state.configure({"fan_commissioning_save": {"source": "manual", "supply": 73, "extract": 85, "offset": 30}})
        self.assertEqual(self.pairs(state.data["six_step_profiles"]), before)
        state.configure({"fan_commissioning_save": {"source": "manual", "supply": 73, "extract": 85, "offset": 30,
                                                    "rebuild_six": True}})
        self.assertEqual(self.pairs(state.data["six_step_profiles"])[4], (85, 73))


class RuntimeFlowTests(unittest.TestCase):
    def runtime(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return ControllerRuntime(gateway_state={}, hardware=HardwareAdapter(), state_path=Path(temp.name) / "controller.json")

    def test_capture_and_save_from_bus(self):
        runtime = self.runtime()
        now = time.monotonic()
        press(runtime.master, 43, 55, now=now - 60)
        runtime.configure({"fan_commissioning_capture": "step2"})
        press(runtime.master, 73, 85, now=now - 30)
        state = runtime.configure({"fan_commissioning_capture": "step3"})
        record = state["fan_commissioning"]
        self.assertEqual(record["status"], "pending")
        self.assertEqual(record["captured"]["step3"]["supply"], 73)
        self.assertEqual(record["derived_offset"], 30)
        self.assertEqual((record["bus"]["supply"], record["bus"]["extract"]), (73, 85))
        # A caller cannot pass its own numbers as "from the bus".
        state = runtime.configure({"fan_commissioning_save": {"source": "hcp4_bus", "supply": 50, "extract": 50}})
        record = state["fan_commissioning"]
        self.assertEqual((record["status"], record["source"]), ("done", "hcp4_bus"))
        self.assertEqual((record["supply_gear"], record["extract_gear"], record["offset"]), (73, 85, 30))
        self.assertEqual(runtime.config.data["fan_settings"]["offset"], 30)
        self.assertEqual(record["captured"], {})

    def test_save_from_bus_passes_rebuild_six(self):
        runtime = self.runtime()
        runtime.config.configure({"fan_step_count": 6, "six_step_source": "saved"})
        press(runtime.master, 73, 85, now=time.monotonic() - 20)
        runtime.configure({"fan_commissioning_capture": "step3"})
        runtime.configure({"fan_commissioning_save": {"source": "hcp4_bus", "rebuild_six": True}})
        six = runtime.config.data["six_step_profiles"]
        self.assertEqual((six[4]["extract"], six[4]["supply"]), (85, 73))

    def test_save_from_bus_without_capture(self):
        runtime = self.runtime()
        with self.assertRaises(ControllerError) as caught:
            runtime.configure({"fan_commissioning_save": {"source": "hcp4_bus"}})
        self.assertIn("Hent trin 3", str(caught.exception))

    def test_capture_without_hcp4_write(self):
        runtime = self.runtime()
        with self.assertRaises(ControllerError) as caught:
            runtime.configure({"fan_commissioning_capture": "step3"})
        self.assertIn("lampen for trin 3 lyser", str(caught.exception))

    def test_capture_too_soon_after_a_press(self):
        runtime = self.runtime()
        press(runtime.master, 74, 86, now=time.monotonic() - 3)
        with self.assertRaises(ControllerError) as caught:
            runtime.configure({"fan_commissioning_capture": "step3"})
        self.assertIn("Vent ca.", str(caught.exception))
        self.assertGreater(runtime.snapshot()["fan_commissioning"]["settle_seconds_left"], 0)

    def test_all_four_steps_from_the_bus_give_the_measured_table(self):
        runtime = self.runtime()
        now = time.monotonic()
        for index, level in enumerate((1, 2, 3, 4)):
            press(runtime.master, *MEASURED[level], now=now - 170 + 20 * index)
            runtime.configure({"fan_commissioning_capture": f"step{level}"})
        record = runtime.snapshot()["fan_commissioning"]
        self.assertEqual(record["derived_offset"], 30)
        self.assertEqual(record["warnings"], [])
        runtime.configure({"fan_commissioning_save": {"source": "hcp4_bus"}})
        settings = runtime.config.data["fan_settings"]
        self.assertEqual((settings["supply"], settings["extract"], settings["offset"]), (74, 86, 30))
        self.assertEqual((settings["max_supply"], settings["max_extract"]), (88, 100))
        ladder = runtime.snapshot()["fan_steps"]["ladder"]
        self.assertEqual({level: (ladder[level]["supply"], ladder[level]["extract"]) for level in (1, 2, 3, 4)}, MEASURED)

    def test_fetched_step_four_wins_over_the_rule(self):
        runtime = self.runtime()
        now = time.monotonic()
        press(runtime.master, 74, 86, now=now - 60)
        runtime.configure({"fan_commissioning_capture": "step3"})
        press(runtime.master, 95, 100, now=now - 30)  # an HRC 2 may set step 4 differently
        runtime.configure({"fan_commissioning_capture": "step4"})
        runtime.configure({"fan_commissioning_save": {"source": "hcp4_bus"}})
        settings = runtime.config.data["fan_settings"]
        self.assertEqual((settings["max_supply"], settings["max_extract"]), (95, 100))

    def test_state_reports_pending_then_done(self):
        runtime = self.runtime()
        self.assertTrue(runtime.snapshot()["fan_commissioning"]["pending"])
        runtime.configure({"fan_commissioning_save": {"source": "confirmed_current"}})
        self.assertFalse(runtime.snapshot()["fan_commissioning"]["pending"])


if __name__ == "__main__":
    unittest.main()
