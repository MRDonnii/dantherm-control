"""The own 1-Wire sensor after the afterheat coil and the choice of air source (1.14.0-beta.13)."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

from afterheat_air_source import (DISAGREE_S, ONEWIRE_STALE_S, RETURN_S, STARTUP_GRACE_S, AirSourceSelector,  # noqa: E402
                                  suggest_after_coil)
from afterheat_valve import AIR_STEER_DOWN_C, UPDATE_S, ValveLaw  # noqa: E402
from controller_core import ControllerError, ControllerState, HardwareAdapter  # noqa: E402
from controller_runtime import ControllerRuntime  # noqa: E402
from dashboard_server import HISTORY_FIELDS  # noqa: E402
from onewire_extras import ROLE_LABELS, OneWireExtras, clean_roles  # noqa: E402
from webui_permissions import USER_CONFIG_KEYS  # noqa: E402
import test_afterheat_valve as valve_tests  # noqa: E402
from afterheat_control import CoilModel  # noqa: E402
from afterheat_valve import ValveSupervisor  # noqa: E402

law_run = valve_tests.law_run

AFTER = "28-0000000a0009"


def reading(millidegrees: int) -> str:
    return f"4b 01 4b 46 7f ff 05 10 e1 : crc=e1 YES\n4b 01 4b 46 7f ff 05 10 e1 t={millidegrees}\n"


class RoleTests(unittest.TestCase):
    def test_after_coil_is_a_unique_role_with_a_danish_label(self):
        roles = clean_roles({AFTER: {"role": "after_coil", "name": ""}, "28-0000000a0001": {"role": "t2"}})
        self.assertEqual(roles[AFTER]["role"], "after_coil")
        self.assertEqual(ROLE_LABELS["after_coil"], "Efter eftervarmeflade")
        with self.assertRaisesRegex(ValueError, "Kun én føler kan være Efter eftervarmeflade"):
            clean_roles({AFTER: {"role": "after_coil"}, "28-0000000a0002": {"role": "after_coil"}})

    def test_reading_by_role_gives_value_and_age(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / AFTER).mkdir()
            (root / AFTER / "w1_slave").write_text(reading(23400), encoding="ascii")
            roles = {}
            extras = OneWireExtras(lambda: roles, devices=root, service_url=None)
            extras.read_once(now=100.0)
            self.assertEqual(extras.reading("after_coil", now=110.0), (None, None))  # not assigned
            roles[AFTER] = {"role": "after_coil", "name": ""}
            self.assertEqual(extras.reading("after_coil", now=110.0), (23.4, 10.0))
            # Old readings keep their age (the selector decides what is too old).
            self.assertEqual(extras.reading("after_coil", now=200.0), (23.4, 100.0))
            self.assertIsNone(extras.by_role("after_coil", now=200.0))

    def test_suggestion_only_for_an_unassigned_sensor_that_tracks_t2ah(self):
        sensors = [{"id": "28-a", "temperature": 12.0, "role": "t2"},
                   {"id": "28-b", "temperature": 21.2, "role": "none"},
                   {"id": "28-c", "temperature": 13.0, "role": "none"},      # another duct/loft sensor
                   {"id": "28-d", "temperature": 21.9, "role": "attic"}]     # already has a role
        self.assertEqual(suggest_after_coil(sensors, before=12.0, t2ah=22.0), "28-b")
        # Too far from T2AH.
        self.assertIsNone(suggest_after_coil(sensors, before=12.0, t2ah=24.0))
        # No lift (coil off): before and after cannot be told apart.
        self.assertIsNone(suggest_after_coil(sensors, before=21.5, t2ah=22.0))
        # Without a before sensor tracking T2AH is enough; without T2AH nothing is suggested.
        self.assertEqual(suggest_after_coil(sensors, before=None, t2ah=21.0), "28-b")
        self.assertIsNone(suggest_after_coil(sensors, before=12.0, t2ah=None))


class SelectorTests(unittest.TestCase):
    def setUp(self):
        self.sel = AirSourceSelector()

    def pick(self, now, own=22.5, own_age=5.0, hac1=22.0, hac1_age=2.0, setting="onewire"):
        return self.sel.select(now, setting, own, own_age, hac1, hac1_age)

    def test_hac1_is_the_default_and_keeps_todays_behaviour(self):
        for setting in (None, "hac1", "x"):
            choice = self.pick(0.0, setting=setting)
            self.assertEqual((choice.setting, choice.active, choice.value, choice.reason), ("hac1", "hac1", 22.0, None))

    def test_onewire_steers_when_healthy(self):
        choice = self.pick(0.0)
        self.assertEqual((choice.active, choice.value, choice.age, choice.reason), ("onewire", 22.5, 5.0, None))

    def test_missing_stale_and_out_of_range_fall_back_at_once(self):
        cases = [((None, None), "svarer ikke"), ((22.5, ONEWIRE_STALE_S + 1), "ikke målt i over et minut"),
                 ((84.0, 5.0), "kan ikke passe")]
        for (own, age), words in cases:
            with self.subTest(words=words):
                sel = AirSourceSelector()
                sel.select(0.0, "hac1", None, None, 22.0, 2.0)  # running a while (past the start's grace)
                choice = sel.select(STARTUP_GRACE_S, "onewire", own, age, 22.0, 2.0)
                self.assertEqual((choice.active, choice.value), ("hac1", 22.0))
                self.assertIn(words, choice.reason)
                self.assertIn("HAC1's føler bruges", choice.reason)

    def test_no_reading_yet_after_a_start_is_no_fall_back(self):
        """1.14.0-beta.25: every restart steered 5 min by T2AH (~1.2 K under the own sensor): the own sensor
        had simply not been read yet at the first look, which counted as a fall back (RETURN_S)."""
        sel = AirSourceSelector()
        first = sel.select(0.0, "onewire", None, None, 22.0, 2.0)
        self.assertEqual(first.active, "hac1")
        self.assertIn("ikke læst endnu", first.reason)
        self.assertFalse(sel.fallen_back)
        self.assertEqual(sel.fallbacks, 0)
        later = sel.select(10.0, "onewire", 23.4, 1.0, 22.2, 2.0)
        self.assertEqual((later.active, later.value), ("onewire", 23.4))  # at once, not after 5 min
        # Once the own sensor has been seen, missing it is a real fall back again (also inside the grace).
        gone = sel.select(20.0, "onewire", None, None, 22.2, 2.0)
        self.assertEqual(gone.active, "hac1")
        self.assertTrue(sel.fallen_back)
        # ... and a sensor that never answers falls back once the grace is over.
        sel = AirSourceSelector()
        sel.select(0.0, "onewire", None, None, 22.0, 2.0)
        self.assertFalse(sel.fallen_back)
        late = sel.select(STARTUP_GRACE_S, "onewire", None, None, 22.0, 2.0)
        self.assertIn("svarer ikke", late.reason)
        self.assertTrue(sel.fallen_back)

    def test_disagreement_falls_back_after_two_minutes_and_returns_after_five_healthy(self):
        self.assertEqual(self.pick(0.0, own=26.0).active, "onewire")         # 4 K apart: not yet
        self.assertEqual(self.pick(DISAGREE_S - 1, own=26.0).active, "onewire")
        choice = self.pick(DISAGREE_S, own=26.0)
        self.assertEqual(choice.active, "hac1")
        self.assertIn("mere end 3 grader", choice.reason)
        self.assertEqual(self.sel.fallbacks, 1)
        # Healthy again: still HAC1 for RETURN_S, with the reason and the time left.
        t = DISAGREE_S + 10
        choice = self.pick(t)
        self.assertEqual(choice.active, "hac1")
        self.assertIn("bruges om ca. 5 min", choice.reason)
        self.assertEqual(self.pick(t + RETURN_S - 1).active, "hac1")
        self.assertEqual(self.pick(t + RETURN_S).active, "onewire")
        self.assertIsNone(self.pick(t + RETURN_S + 1).reason)

    def test_a_short_disagreement_or_glitch_does_not_count(self):
        self.pick(0.0, own=26.0)
        self.pick(60.0, own=22.4)          # agrees again: the clock restarts
        self.assertEqual(self.pick(130.0, own=26.0).active, "onewire")
        self.assertEqual(self.pick(130.0 + DISAGREE_S - 1, own=26.0).active, "onewire")

    def test_a_problem_during_the_return_wait_restarts_it(self):
        self.pick(0.0, own=None, own_age=None)
        self.pick(100.0)
        self.pick(200.0, own=None, own_age=None)
        self.assertEqual(self.pick(250.0).active, "hac1")              # the wait begins again here
        self.assertEqual(self.pick(100.0 + RETURN_S).active, "hac1")
        self.assertEqual(self.pick(250.0 + RETURN_S - 1).active, "hac1")
        self.assertEqual(self.pick(250.0 + RETURN_S).active, "onewire")

    def test_a_late_round_uses_t2ah_for_that_look_only(self):
        choice = self.pick(0.0, own_age=40.0)
        self.assertEqual(choice.active, "hac1")
        self.assertIn("forsinket", choice.reason)
        self.assertFalse(self.sel.fallen_back)
        self.assertEqual(self.pick(15.0, own_age=3.0).active, "onewire")

    def test_safety_limits_use_both_fresh_readings(self):
        choice = self.pick(0.0, own=27.5, hac1=29.6)
        self.assertEqual((choice.value, choice.high, choice.low), (27.5, 29.6, 27.5))
        # T2AH stale: only the own reading.
        choice = self.pick(10.0, own=27.5, hac1=29.6, hac1_age=60.0)
        self.assertEqual((choice.high, choice.low), (27.5, 27.5))
        # In HAC1 mode the own sensor still counts for the limits when it is fresh.
        choice = self.pick(20.0, own=29.8, hac1=28.0, setting="hac1")
        self.assertEqual((choice.value, choice.high, choice.low), (28.0, 29.8, 28.0))
        # A stale own reading never counts.
        choice = self.pick(30.0, own=35.0, own_age=ONEWIRE_STALE_S + 5, hac1=28.0, setting="hac1")
        self.assertIsNone(choice.high)
        # No own sensor at all: no extra limits, the valve's checks run on its own air as before.
        choice = self.pick(40.0, own=None, own_age=None, hac1=28.0, setting="hac1")
        self.assertEqual((choice.high, choice.low), (None, None))


class LawLimitTests(unittest.TestCase):
    def test_ceiling_uses_the_warmer_reading(self):
        law = ValveLaw()
        law_run(law, 5, air=26.0, output=60.0, target=32.0)
        before = law.b
        # The own sensor (steering) reads 27.5, HAC1 29.4: the ceiling holds.
        results = law_run(law, 20, air=27.5, output=before, target=32.0, start=2000.0, air_high=29.4)
        self.assertLessEqual(max(r["output_percent"] for r in results), before)
        self.assertEqual(results[-1]["override"], "ceiling")
        # Over 30 °C on the other reading: closes every update.
        results = law_run(law, 6, air=27.5, output=law.b, target=32.0, start=3000.0, air_high=30.5)
        outputs = [r["output_percent"] for r in results]
        self.assertTrue(all(b < a for a, b in zip(outputs, outputs[1:])))
        # Without the other reading the same air is not at the ceiling.
        free = ValveLaw()
        law_run(free, 5, air=26.0, output=60.0, target=32.0)
        results = law_run(free, 20, air=27.5, output=free.b, target=32.0, start=2000.0)
        self.assertNotIn("ceiling", [r["override"] for r in results])

    def test_ceiling_also_in_pulse_mode(self):
        law = ValveLaw()
        kw = dict(pulse=True, pulse_low=11, pulse_high=16, pulse_period_s=120, target=32.0)
        law_run(law, 5, air=26.0, output=13.0, **kw)
        result = law_run(law, 3, air=27.0, output=law.b, start=2000.0, air_high=AIR_STEER_DOWN_C + 0.5, **kw)[-1]
        self.assertFalse(result["pulse_active"])

    def test_frost_raise_uses_the_colder_reading(self):
        law = ValveLaw()
        results = law_run(law, 3, air=19.0, output=12.0, frost_lock=True, frost_floor=18.0, air_low=17.9)
        self.assertEqual(results[1]["override"], "frost")
        law = ValveLaw()
        results = law_run(law, 3, air=19.0, output=12.0, frost_lock=True, frost_floor=18.0)
        self.assertNotEqual(results[1]["override"], "frost")


class SupervisorColdAirTests(unittest.TestCase):
    """Row 8 (too cold air under the frost lock) looks at the colder reading."""

    def setUp(self):
        self.sup = ValveSupervisor()
        self.model = CoilModel()
        self.t = 10_000.0

    def step(self, link=None, **kw):
        self.t += UPDATE_S
        link = valve_tests.online(self.sup) if link is None else link
        return self.sup.update(valve_tests.inputs(self.t, **kw), valve_tests.CFG, link, self.model)

    def take_over(self):
        self.step(link=valve_tests.online())
        self.step()
        self.assertEqual(self.sup.state, "shelly")

    def test_row8_sees_a_cold_hac1_reading_while_the_own_sensor_steers(self):
        from afterheat_valve import COLD_HOLD_DEBOUNCE_S
        self.take_over()
        for _ in range(int(COLD_HOLD_DEBOUNCE_S // UPDATE_S) + 1):
            status = self.step(frost_lock=True, t2ah=18.5, t2ah_raw=18.5, air_low=17.3, air_high=18.5,
                               before_heater=5.0, frost_sensor=20.0)
        self.assertEqual(status["afterheat_valve_state"], "hac1", status["afterheat_valve_reason"])
        self.assertEqual(status["afterheat_valve_reason"], "For kold luft efter varmefladen")

    def test_row8_without_the_cold_reading_keeps_driving(self):
        self.take_over()
        status = self.step(frost_lock=True, t2ah=18.5, t2ah_raw=18.5, before_heater=5.0, frost_sensor=20.0)
        self.assertEqual(status["afterheat_valve_state"], "shelly", status["afterheat_valve_reason"])


class SettingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.state = ControllerState(self.dir / "controller.json")

    def test_default_off_admin_only_and_labelled(self):
        from controller_dashboard_server import API_ADMIN_ONLY_KEYS
        self.assertEqual(self.state.data["afterheat_air_source"], "hac1")
        self.assertIn("afterheat_air_source", ControllerState.ADVANCED_KEYS)
        self.assertIn("afterheat_air_source", API_ADMIN_ONLY_KEYS)
        self.assertNotIn("afterheat_air_source", USER_CONFIG_KEYS)
        self.assertEqual(ControllerState.ADVANCED_LABELS["afterheat_air_source"], "Luft efter flade måles med")
        # Not a valve key: choosing the air never lifts a latched valve by itself.
        self.assertNotIn("afterheat_air_source", ControllerState.VALVE_KEYS)
        self.assertIn("afterheat_after_onewire_temperature", HISTORY_FIELDS)

    def test_save_load_and_errors(self):
        self.state.configure({"afterheat_air_source": "onewire"})
        self.assertEqual(ControllerState(self.dir / "controller.json").data["afterheat_air_source"], "onewire")
        with self.assertRaises(ControllerError) as caught:
            self.state.configure({"afterheat_air_source": "t2ah"})
        self.assertIn("HAC1 eller Egen føler", str(caught.exception))
        path = self.dir / "edited.json"
        path.write_text(json.dumps({"afterheat_air_source": "nonsense"}))
        self.assertEqual(ControllerState(path).data["afterheat_air_source"], "hac1")


class RuntimeTests(unittest.TestCase):
    def make_runtime(self, source):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        now = time.monotonic()
        state = {"heating_coil_after_temperature": 22.0, "heating_coil_after_temperature_sample_monotonic": now,
                 "outdoor_temp": 0.0, "extract_temp": 22.0}
        runtime = ControllerRuntime(gateway_state=state, hardware=HardwareAdapter(),
                                    state_path=Path(temp.name) / "c.json")
        runtime.hardware_writes_allowed = lambda: False
        runtime.config.data["afterheat_air_source"] = source
        runtime.config.data["onewire_roles"] = {AFTER: {"role": "after_coil", "name": ""}}
        runtime.onewire.readings = {AFTER: (23.1, now - 4.0)}
        return runtime

    def test_inputs_follow_the_own_sensor_and_fall_back_when_stale(self):
        runtime = self.make_runtime("onewire")
        inputs = runtime._afterheat_inputs()
        self.assertEqual(runtime.air_choice.active, "onewire", runtime.air_choice.reason)
        self.assertEqual((inputs["t2ah"], inputs["t2ah_raw"]), (23.1, 23.1))
        self.assertAlmostEqual(time.time() - inputs["t2ah_at"], 4.0, delta=1.0)
        status = runtime._air_source_status(runtime.onewire.sensors(), None, 22.0)
        self.assertEqual(status["afterheat_air_source_active"], "onewire")
        self.assertEqual(status["afterheat_after_onewire_temperature"], 23.1)
        self.assertTrue(status["afterheat_after_onewire_assigned"])
        self.assertIsNone(status["onewire_after_coil_suggestion"])
        # The bus stops answering: T2AH is used, and the status says why.
        runtime.onewire.readings = {AFTER: (23.1, time.monotonic() - ONEWIRE_STALE_S - 5)}
        inputs = runtime._afterheat_inputs()
        self.assertEqual(inputs["t2ah"], 22.0)
        status = runtime._air_source_status(runtime.onewire.sensors(), None, 22.0)
        self.assertEqual(status["afterheat_air_source_active"], "hac1")
        self.assertIn("ikke målt i over et minut", status["afterheat_air_source_reason"])
        self.assertIsNone(status["afterheat_after_onewire_temperature"])

    def test_hac1_setting_changes_nothing_but_adds_the_ceiling_value(self):
        runtime = self.make_runtime("hac1")
        inputs = runtime._afterheat_inputs()
        self.assertEqual(inputs["t2ah"], 22.0)
        status = runtime._air_source_status(runtime.onewire.sensors(), None, 22.0)
        self.assertEqual((status["afterheat_air_source"], status["afterheat_air_source_active"]), ("hac1", "hac1"))
        self.assertIsNone(status["afterheat_air_source_reason"])


class SupplyAirDisplayTests(unittest.TestCase):
    """1.14.0-beta.18: the chosen after-coil air is what is shown everywhere and fed to the unit."""

    make_runtime = RuntimeTests.make_runtime

    def test_own_sensor_is_shown_when_chosen_and_healthy(self):
        runtime = self.make_runtime("onewire")
        runtime._afterheat_inputs()
        self.assertEqual(runtime.supply_air_display(), (23.1, "onewire_after_coil"))
        snap = runtime.snapshot()
        self.assertEqual(snap["actual_supply_air_temperature"], 23.1)
        self.assertEqual(snap["actual_supply_air_temperature_source"], "onewire_after_coil")
        self.assertEqual(snap["hac1_t2ah_temperature"], 22.0)

    def test_a_late_round_still_shows_the_own_sensor(self):
        # 30 s old: the control bridges to T2AH for one look, the shown value does not flicker.
        runtime = self.make_runtime("onewire")
        runtime.onewire.readings = {AFTER: (23.1, time.monotonic() - 30.0)}
        runtime._afterheat_inputs()
        self.assertEqual(runtime.air_choice.active, "hac1")
        self.assertEqual(runtime.supply_air_display(), (23.1, "onewire_after_coil"))

    def test_falls_back_to_t2ah_when_stale_and_stays_while_returning(self):
        runtime = self.make_runtime("onewire")
        runtime.air_source.first_look = time.monotonic() - STARTUP_GRACE_S - 1  # running a while (beta.25)
        runtime.onewire.readings = {AFTER: (23.1, time.monotonic() - ONEWIRE_STALE_S - 5)}
        runtime._afterheat_inputs()
        self.assertEqual(runtime.supply_air_display(), (22.0, "hac1_t2ah_fallback"))
        # Fresh again, but the selector waits RETURN_S before the own sensor steers: the display follows it.
        runtime.onewire.readings = {AFTER: (23.1, time.monotonic() - 2.0)}
        runtime._afterheat_inputs()
        self.assertEqual(runtime.supply_air_display(), (22.0, "hac1_t2ah_fallback"))

    def test_impossible_own_reading_is_never_shown(self):
        runtime = self.make_runtime("onewire")
        runtime.onewire.readings = {AFTER: (85.0, time.monotonic() - 2.0)}
        self.assertEqual(runtime.supply_air_display(), (22.0, "hac1_t2ah_fallback"))

    def test_hac1_setting_shows_t2ah(self):
        runtime = self.make_runtime("hac1")
        runtime._afterheat_inputs()
        self.assertEqual(runtime.supply_air_display(), (22.0, "hac1_t2ah"))
        self.assertEqual(runtime.snapshot()["actual_supply_air_temperature_source"], "hac1_t2ah")

    def test_nothing_fresh_shows_nothing(self):
        runtime = self.make_runtime("onewire")
        runtime.onewire.readings = {}
        runtime.gateway_state["heating_coil_after_temperature_sample_monotonic"] = time.monotonic() - 3600
        runtime._afterheat_inputs()
        self.assertEqual(runtime.supply_air_display(), (None, None))

    def test_history_has_the_shown_column(self):
        self.assertIn("supply_air_temperature", HISTORY_FIELDS)


if __name__ == "__main__":
    unittest.main()
