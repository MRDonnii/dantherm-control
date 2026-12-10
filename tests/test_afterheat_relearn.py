"""Learn the afterheat coil model again from scratch (1.14.0-beta.19): the owner's "Lær forfra", a new
measurement basis, what is cleared and kept, and the cautious law while the model is still learning."""
import json
import math
import sys
import tempfile
import unittest
from collections import deque
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

import controller_core  # noqa: E402
from afterheat_actuators import (RELEARN_BASIS, RELEARN_OWNER, AlgorithmControl, AlgorithmPilot,  # noqa: E402
                                 measurement_basis)
from afterheat_control import HAC1_SPEC, PRIOR_LIFT, CoilModel  # noqa: E402
from afterheat_sim import SeatValvePlant, seat_model  # noqa: E402
from afterheat_valve import ValveLaw  # noqa: E402
from controller_core import ControllerEngine, ControllerError, ControllerState  # noqa: E402
from test_afterheat_valve_settings import SHELLY, hardware  # noqa: E402

SENSOR = "28-0000000000aa"  # an example id, not a real sensor
ONEWIRE = {"afterheat_air_source": "onewire", "onewire_roles": {SENSOR: {"role": "after_coil", "name": "efter"}}}


def learned_model() -> CoilModel:
    model = seat_model()
    model.offset = -3.0
    return model


class BasisTests(unittest.TestCase):
    def test_what_the_basis_holds(self):
        basis = measurement_basis({"t2_offset_k": 1.46, "afterheat_actuator": "shelly", **ONEWIRE})
        self.assertEqual(basis["t2_offset_k"], 1.5)
        self.assertEqual((basis["air_source"], basis["actuator"]), ("onewire", "shelly"))
        self.assertEqual(len(basis["after_coil"]), 12)
        self.assertNotIn(SENSOR, json.dumps(basis))  # never the 1-Wire id itself
        self.assertNotEqual(measurement_basis({**ONEWIRE, "onewire_roles": {"28-0000000000bb": {
            "role": "after_coil", "name": ""}}})["after_coil"], basis["after_coil"])  # another sensor: another basis
        plain = measurement_basis({})
        self.assertEqual(plain, {"t2_offset_k": 0.0, "air_source": "hac1", "after_coil": None, "actuator": "hac1"})
        # HAC1's sensor chosen: an own sensor fitted only as a check does not change the basis.
        self.assertEqual(measurement_basis({"onewire_roles": ONEWIRE["onewire_roles"]}), plain)
        self.assertEqual(measurement_basis({"t2_offset_k": -0.04})["t2_offset_k"], 0.0)  # no "-0.0"


class ControlTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "afterheat_algorithms.json"

    def control_with_history(self) -> AlgorithmControl:
        control = AlgorithmControl(HAC1_SPEC, self.path)
        control.model = learned_model()
        control.saved = {"simple_mpc": {"gain": 2.0, "tau": 90.0}, "pid": {"tune": {"x": [1, 2, 3]}}}
        control.telemetry.energy_date, control.telemetry.energy_kwh = "2026-12-10", 3.25
        control.save(0.0, force=True)
        return control

    def test_an_old_store_adopts_the_basis_without_a_reset(self):
        self.control_with_history()
        control = AlgorithmControl(HAC1_SPEC, self.path)  # beta.18's store: no basis
        self.assertIsNone(control.basis)
        basis = measurement_basis(ONEWIRE)
        self.assertFalse(control.check_basis(basis, 100.0))
        self.assertEqual(control.model.offset, -3.0)  # nothing wiped by installing beta.19
        self.assertIn("simple_mpc", control.saved)
        self.assertEqual(json.loads(self.path.read_text())["basis"], basis)  # saved at once
        self.assertFalse(control.check_basis(basis, 200.0))
        self.assertTrue(control.check_basis({**basis, "t2_offset_k": 1.5}, 300.0))

    def test_relearn_clears_what_rests_on_the_air_and_keeps_the_energy(self):
        control = self.control_with_history()
        control.algorithm("simple_mpc")
        control.relearn(500.0, RELEARN_OWNER)
        self.assertEqual(control.model.lift, list(PRIOR_LIFT))
        self.assertEqual((control.model.offset, control.model.learned_s), (0.0, 0.0))
        self.assertEqual((control.saved, control.algorithms), ({}, {}))
        self.assertEqual(control.status_summary()["state"], "learning")
        self.assertEqual(control.telemetry.energy_kwh, 3.25)
        status = control.status()
        self.assertEqual((status["relearn_at"], status["relearn_reason"]), (500.0, "owner"))
        stored = json.loads(self.path.read_text())  # saved at once, not after SAVE_EVERY_S
        self.assertEqual(stored["algorithms"], {})
        self.assertEqual(stored["energy"]["kwh"], 3.25)
        self.assertEqual(stored["relearn"], {"at": 500.0, "reason": "owner"})
        again = AlgorithmControl(HAC1_SPEC, self.path)
        self.assertEqual((again.relearn_at, again.relearn_reason), (500.0, "owner"))
        self.assertEqual(again.model.offset, 0.0)


class PilotTests(unittest.TestCase):
    def test_pilot_forgets_its_heat_but_keeps_hac1s_clock(self):
        pilot = AlgorithmPilot()
        pilot.heat.measured = 7
        pilot.heat.num[1], pilot.heat.den[1] = 5.0, 2.0
        pilot.fall_overrun = {4: 30.0}
        pilot.hold_bias["rise"] = 0.4
        pilot.level_seen = {2: (0.0, 20.0, 1.0)}
        pilot.clock.anchor, pilot.clock.observations = 1234.0, 9
        pilot.active = True
        pilot.relearn(900.0, RELEARN_BASIS)
        self.assertEqual((pilot.heat.measured, pilot.fall_overrun, pilot.level_seen), (0, {}, {}))
        self.assertEqual(pilot.hold_bias["rise"], 0.0)
        self.assertEqual((pilot.clock.anchor, pilot.clock.observations), (1234.0, 9))  # an actuator fact
        self.assertFalse(pilot.active)  # starts again bumplessly at the next update
        self.assertEqual(pilot.control.relearn_reason, "basis changed")


class EngineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        patcher = mock.patch.object(controller_core, "AFTERHEAT_OVERRIDE_PATH", Path(temp.name) / "override.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dir = Path(temp.name)
        self.state = ControllerState(self.dir / "controller.json")
        self.state.configure({**SHELLY, **ONEWIRE})
        self.engine = ControllerEngine(self.state, hardware())
        self.t = 2_000_000_000.0

    @property
    def control(self) -> AlgorithmControl:
        return self.engine.afterheat_pilot.control

    def resolve(self, air_source="onewire"):
        self.t += 4.0
        self.engine.set_afterheat_inputs({"level": 2, "level_at": self.t - 1, "level_changed_at": None,
                                          "t2ah": 21.7, "t2ah_at": self.t - 1, "t2ah_raw": 21.7, "fan_supply": 36,
                                          "master": True, "before_heater": 17.9, "frost_sensor": 25.0,
                                          "air_source": air_source})
        return self.engine.resolve(self.t)

    def test_owner_relearn_is_an_admin_action_never_saved(self):
        from controller_dashboard_server import API_ADMIN_ONLY_KEYS
        self.assertIn("afterheat_model_relearn", API_ADMIN_ONLY_KEYS)
        self.resolve()
        self.control.model = learned_model()
        self.engine.afterheat_valve.law.pulse_low_drop = 2
        with self.assertRaises(ControllerError):
            self.state.configure({"afterheat_model_relearn": "now"})
        self.state.configure({"afterheat_model_relearn": True})
        self.assertNotIn("afterheat_model_relearn", self.state.data)
        result = self.resolve()
        self.assertLess(self.control.model.learned_s, 60.0)  # the prior, learning from this look on
        self.assertEqual(self.control.relearn_reason, "owner")
        self.assertEqual(self.engine.afterheat_valve.law.pulse_low_drop, 0)
        self.assertEqual(result["afterheat_model"]["relearn_reason"], "owner")
        self.assertEqual(result["afterheat_model"]["state"], "learning")
        self.assertNotIn("afterheat_model_relearn", json.loads((self.dir / "controller.json").read_text()))
        # Once: the next looks learn on.
        at = self.control.relearn_at
        self.control.model.learned_s = 7200.0
        self.resolve()
        self.assertGreaterEqual(self.control.model.learned_s, 7200.0)
        self.assertEqual(self.control.relearn_at, at)

    def test_a_new_basis_relearns_a_temporary_fallback_does_not(self):
        self.resolve()  # the basis is adopted
        self.control.model = learned_model()
        for _ in range(5):
            self.resolve(air_source="hac1")  # the own sensor stale for a while: the runtime falls back
        self.assertGreaterEqual(self.control.model.learned_s, 411 * 60.0)
        self.assertIsNone(self.control.relearn_reason)
        self.state.configure({"t2_offset_k": 1.5})
        self.resolve()
        self.assertLess(self.control.model.learned_s, 60.0)
        self.assertEqual(self.control.relearn_reason, "basis changed")
        self.control.model = learned_model()
        self.state.configure({"afterheat_air_source": "hac1"})
        self.resolve()
        self.assertLess(self.control.model.learned_s, 60.0)


class SupervisorTests(unittest.TestCase):
    def test_a_driving_law_goes_on_bumplessly_on_the_new_model(self):
        from afterheat_valve import ValveSupervisor
        from test_afterheat_valve import CFG, inputs, online
        sup, model, t = ValveSupervisor(), learned_model(), 10_000.0
        cfg = {**CFG, "afterheat_valve_pulse_enabled": True}
        sup.update(inputs(t, air_source="onewire"), cfg, online(), model)
        for _ in range(30):
            t += 1.0
            sup.update(inputs(t, air_source="onewire"), cfg, online(sup), model)
        self.assertEqual(sup.state, "shelly")
        before = sup.law.u
        sup.law.pulse_low_drop = 1
        sup.relearn()
        t += 1.0
        status = sup.update(inputs(t, air_source="onewire"), cfg, online(sup), CoilModel())
        self.assertEqual(sup.law.start_source, "resume")
        self.assertAlmostEqual(sup.law.u, before, delta=0.05)
        self.assertEqual(sup.law.pulse_low_drop, 0)
        self.assertIn("fortsætter hvor den slap", status["afterheat_valve_reason"])

    def test_a_resume_never_outlives_its_session(self):
        # "Lær forfra" while driving, then HAC1 takes over in the same look (the actuator switched to hac1):
        # a later takeover by the Shelly starts afresh, never from the old opening.
        from afterheat_valve import ValveSupervisor
        from test_afterheat_valve import CFG, inputs, online
        sup, model, t = ValveSupervisor(), learned_model(), 10_000.0
        cfg = {**CFG, "afterheat_valve_pulse_enabled": True}
        sup.update(inputs(t, air_source="onewire"), cfg, online(), model)
        for _ in range(30):
            t += 1.0
            sup.update(inputs(t, air_source="onewire"), cfg, online(sup), model)
        self.assertEqual(sup.state, "shelly")
        sup.relearn()
        self.assertIsNotNone(sup.resume_percent)
        t += 1.0
        sup.update(inputs(t, air_source="onewire", mode="native"), cfg, online(sup), CoilModel())
        self.assertNotEqual(sup.state, "shelly")
        self.assertIsNone(sup.resume_percent)
        sup.update(inputs(t + 1.0, air_source="onewire"), cfg, online(), CoilModel())
        for i in range(5):
            sup.update(inputs(t + 2.0 + i, air_source="onewire"), cfg, online(sup), CoilModel())
        self.assertEqual(sup.state, "shelly")
        self.assertNotEqual(sup.law.start_source, "resume")


class LearningLawTests(unittest.TestCase):
    """While the model is learning (a fresh prior) the law opens at half its pace; never larger bursts."""

    def run_cold_start(self, model, period):
        law = ValveLaw(model=model)
        plant = SeatValvePlant(speed=1 / 0.3, before=17.0, start=10.0)
        for _ in range(600):
            plant.step(10.0)
        sent, measured, ons, peak = None, plant.air, [], plant.air
        for t in range(40 * 60):
            result = law.update(now=1000.0 + t, air=measured, output=12.0 if sent is None else law.b, target=22.0,
                                fan=plant.fan, water=plant.water, air_in=plant.before, coil_warm=True, step=1.0,
                                pulse=True, pulse_low=11, pulse_high=16, pulse_period_s=period,
                                motor_s_per_percent=0.3, hac1_mean=12.0, model=model)
            sent = float(result["output_percent"])
            measured = plant.step(sent)
            peak = max(peak, plant.air)
            if result.get("pulse_on_s") is not None:
                ons.append(result["pulse_on_s"])
        return law, max(ons), peak

    def test_a_fresh_prior_gives_no_larger_bursts(self):
        for period in (20, 120):
            with self.subTest(period=period):
                law, learned_on, learned_peak = self.run_cold_start(seat_model(), period)
                self.assertEqual(law.start_source, "model")
                law, prior_on, prior_peak = self.run_cold_start(CoilModel(), period)
                self.assertEqual(law.start_source, "hac1_avg")  # an untrusted model never starts a takeover
                self.assertLessEqual(prior_on, learned_on)
                self.assertLessEqual(prior_peak, learned_peak)
                self.assertLess(prior_peak, 22.0 + 1.5)

    def test_half_pace_upwards_only_while_learning(self):
        def first_moves(model, air):
            law = ValveLaw(model=model)
            out = []
            for i in range(30):
                out.append(law.update(now=1000.0 + 4 * i, air=air, output=20.0, target=22.0, fan=36.0,
                                      air_in=18.0, resume=20.0 if i == 0 else None, coil_warm=True,
                                      warm_bias_k=0.0, soft_floor_k=5.0, hard_floor_k=5.0,
                                      model=model)["output_percent"])
            return out
        fresh = CoilModel()
        trusted = CoilModel()
        trusted.learned_s = 3600.0
        trusted.check_errors = deque((0.0, 0.3) for _ in range(6))
        up_fresh = first_moves(fresh, 21.0)[-1] - 20.0
        up_trusted = first_moves(trusted, 21.0)[-1] - 20.0
        self.assertGreater(up_trusted, 0.0)
        self.assertAlmostEqual(up_fresh / up_trusted, 0.5, delta=0.1)
        down_fresh = 20.0 - first_moves(fresh, 23.0)[-1]
        down_trusted = 20.0 - first_moves(trusted, 23.0)[-1]
        self.assertAlmostEqual(down_fresh, down_trusted, delta=0.15)  # closing keeps its pace


if __name__ == "__main__":
    unittest.main()
