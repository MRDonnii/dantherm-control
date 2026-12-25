"""The Shelly valve's control law, supervisor and HAC1 shadow setpoint (gateway/afterheat_valve.py, beta.8..11)."""
import math
import sys
import unittest
from collections import deque
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

from afterheat_actuators import AlgorithmPilot  # noqa: E402
from afterheat_control import CoilModel, interp, inverse  # noqa: E402
from afterheat_pilot import AfterheatPilot, PilotInputs, hac1_action  # noqa: E402
from afterheat_sim import (RLV2_VALVES, DirectValvePlant, SeatValvePlant, quality, run_direct,  # noqa: E402
                           run_seat, seat_model)
from afterheat_valve import (COLD_HOLD_DEBOUNCE_S, FAULT_COOLDOWN_S, FROST_HOLD_S, FROST_WATCHDOG_MAX_S, GLITCH_HOLD_S,  # noqa: E402
                             FROST_MIN_PERCENT, HOT_HOLD_S, HOT_K, PULSE_LOW_CHECK_S, PULSE_LOW_MAX_DROP,
                             SLEW_HOT_K_PER_MIN, START_UNTRUSTED_STEP_PERCENT, SLEW_PERCENT_PER_MIN, UPDATE_S, ValveLaw,
                             ValveSupervisor, _pct, next_output, shadow_setpoint, shelly_percent)
from shelly_valve import round_whole  # noqa: E402

HOST = "192.168.1.50"
CFG = {"afterheat_actuator": "shelly", "afterheat_shelly_host": HOST, "frost_lock_coil_c": 8.0}


def law_run(law, steps, *, air, output=None, start=1000.0, **kw):
    """Feed the law ``steps`` updates every UPDATE_S; ``air`` is a number or a function of the step."""
    results, t = [], start
    out = output
    kw.setdefault("target", 22.0)
    for i in range(steps):
        value = air(i) if callable(air) else air
        result = law.update(now=t, air=value, output=out, **kw)
        out = result["output_percent"]
        results.append(result)
        t += UPDATE_S
    return results


class LawTests(unittest.TestCase):
    def test_bumpless_start_from_hac1s_level(self):
        for output, kwargs, expected in ((20.0, {}, 20.0), (0.0, {}, 1.0), (0.0, {"frost_lock": True}, 10.0),
                                         (0.0, {"frost_guard": True}, 20.0), (5.0, {"min_percent": 8.0}, 8.0)):
            with self.subTest(output=output, **kwargs):
                law = ValveLaw()
                first = law.update(now=0.0, air=21.8, output=output, target=22.0, **kwargs)
                self.assertEqual(first["output_percent"], expected)
                # The integral matches the start: the next update stays put (no bump).
                second = law.update(now=UPDATE_S, air=21.8, output=expected, target=22.0, **kwargs)
                self.assertAlmostEqual(second["output_percent"], expected, delta=0.31)

    def test_never_zero_and_never_below_the_minimum(self):
        for minimum in (1.0, 5.0):
            with self.subTest(minimum=minimum):
                law = ValveLaw()
                results = law_run(law, 400, air=27.0, output=40.0, min_percent=minimum)  # closes at 1 K/min
                outputs = [r["output_percent"] for r in results]
                self.assertGreaterEqual(min(outputs), minimum)
                self.assertEqual(outputs[-1], minimum)  # closed as far as allowed

    def test_leaves_100_and_1_percent_within_two_updates(self):
        law = ValveLaw()
        law_run(law, 300, air=15.0, output=100.0)  # cold for 20 min: the integral would wind up
        self.assertEqual(law.b, 100.0)
        later = law_run(law, 2, air=24.5, output=100.0, start=1000.0 + 300 * UPDATE_S)
        self.assertLess(later[-1]["output_percent"], 100.0)
        law = ValveLaw()
        law_run(law, 300, air=27.0, output=1.0)  # warm for 20 min at the minimum
        self.assertEqual(law.b, 1.0)
        later = law_run(law, 2, air=19.0, output=1.0, start=1000.0 + 300 * UPDATE_S)
        self.assertGreater(later[-1]["output_percent"], 1.0)

    def test_slew_limits(self):
        model = CoilModel()
        law = ValveLaw(model=model)
        law_run(law, 30, air=22.3, output=15.0)
        # Much too cold: the valve opens at most 15 %/min and 4 K/min of air.
        results = law_run(law, 40, air=18.0, output=law.b, start=2000.0)
        commands = [r["continuous_percent"] for r in results]
        per_update = SLEW_PERCENT_PER_MIN * UPDATE_S / 60
        for a, b in zip(commands, commands[1:]):
            self.assertLessEqual(b - a, per_update + 1e-6)
            self.assertLessEqual(model.scale(None, None, None) * (interp(model.lift, b / 10) - interp(model.lift, a / 10)),
                                 4.0 * UPDATE_S / 60 + 0.01)  # (the command is shown to 0.01 %)
        self.assertGreater(commands[-1], commands[0])
        # A little too warm (under the aim + HOT_K): closes at most 1 K/min of air; clearly too warm
        # (1.14.0-beta.17): at most 4 K/min, and faster than that 1 K/min.
        for air, rate in ((23.2, 1.0), (26.0, SLEW_HOT_K_PER_MIN)):
            with self.subTest(air=air):
                law = ValveLaw(model=model)
                law_run(law, 30, air=22.3, output=40.0)
                results = law_run(law, 30, air=air, output=law.b, start=2000.0)
                commands = [r["continuous_percent"] for r in results]
                drops = []
                for a, b in zip(commands, commands[1:]):
                    self.assertGreaterEqual(b - a, -per_update - 1e-6)
                    drops.append(interp(model.lift, a / 10) - interp(model.lift, b / 10))
                    self.assertLessEqual(drops[-1], rate * UPDATE_S / 60 + 0.01)
                self.assertLess(commands[-1], commands[0])
                if rate > 1.0:
                    self.assertGreater(max(drops), 1.5 * UPDATE_S / 60)

    def test_noise_of_a_twentieth_kelvin_moves_nothing(self):
        for output in (15.0, 30.0):
            with self.subTest(output=output):
                law = ValveLaw()
                law_run(law, 10, air=22.3, output=output)
                start = law.b
                results = law_run(law, 60, air=lambda i: 22.3 + (0.05 if i % 2 else -0.05), output=start,
                                  start=1000.0 + 10 * UPDATE_S)
                self.assertEqual({r["output_percent"] for r in results}, {start})

    def test_one_decimal_with_hysteresis(self):
        law = ValveLaw()
        results = law_run(law, 150, air=lambda i: 21.0 + 0.01 * i, output=12.0)
        outputs = [r["output_percent"] for r in results]
        self.assertTrue(all(abs(o * 10 - round(o * 10)) < 1e-9 for o in outputs))
        moves = [abs(b - a) for a, b in zip(outputs, outputs[1:]) if b != a]
        self.assertTrue(moves)
        self.assertGreaterEqual(min(moves), 0.3 - 1e-9)

    def test_whole_percent_output(self):
        # Firmware 2.x (the driver's resolution 1): whole percent, so the output in force is the Shelly's.
        law = ValveLaw()
        results = law_run(law, 150, air=lambda i: 21.0 + 0.01 * i, output=12.0, step=1.0)
        outputs = [r["output_percent"] for r in results]
        self.assertTrue(all(float(o).is_integer() for o in outputs), outputs)
        moves = [abs(b - a) for a, b in zip(outputs, outputs[1:]) if b != a]
        self.assertTrue(moves)
        self.assertGreaterEqual(min(moves), 1.0)
        # The continuous command is kept as it is (only the output is rounded).
        self.assertFalse(all(float(r["continuous_percent"]).is_integer() for r in results))
        # Noise moves nothing; the frost minimum and 1 % hold (never 0).
        for kwargs, low in (({}, 1.0), ({"frost_lock": True}, 10.0), ({"min_percent": 2.5}, 3.0)):
            with self.subTest(**kwargs):
                law = ValveLaw()
                outputs = [r["output_percent"] for r in law_run(law, 300, air=27.0, output=40.0, step=1.0, **kwargs)]
                self.assertEqual((min(outputs), outputs[-1]), (low, low))

    def test_whole_percent_hysteresis_never_flaps_at_x5(self):
        hover = [14.5, 14.36, 14.64, 14.4, 14.6, 14.45, 14.55] * 3
        for held in (14.0, 15.0):
            with self.subTest(held=held):
                b = held
                for command in hover:
                    b = next_output(command, b, 1.0, 100.0, whole=True)
                    self.assertEqual(b, held)
        self.assertEqual(next_output(14.35, 15.0, 1.0, 100.0, whole=True), 14.0)  # 0.65 away: moves
        self.assertEqual(next_output(14.65, 14.0, 1.0, 100.0, whole=True), 15.0)
        self.assertEqual(next_output(16.2, 15.0, 1.0, 100.0, whole=True), 16.0)  # rounding, not truncation
        self.assertEqual(next_output(0.4, 2.0, 1.0, 100.0, whole=True), 1.0)     # at the limit, never 0
        # Tenths are unchanged: 0.3 % hysteresis.
        self.assertEqual(next_output(14.75, 14.5, 1.0, 100.0), 14.5)
        self.assertEqual(next_output(14.84, 14.5, 1.0, 100.0), 14.8)

    def test_switch_to_whole_percent_mid_run(self):
        law = ValveLaw()
        law_run(law, 20, air=lambda i: 21.0 + 0.02 * i, output=12.0)
        before = law.b
        results = law_run(law, 30, air=lambda i: 21.4 + 0.02 * i, output=before, start=1000.0 + 20 * UPDATE_S,
                          step=1.0)
        outputs = [r["output_percent"] for r in results]
        self.assertTrue(all(float(o).is_integer() for o in outputs), outputs)
        self.assertLessEqual(abs(outputs[0] - before), 1.0)

    def test_cold_air_never_closes(self):
        law = ValveLaw()
        law_run(law, 20, air=22.3, output=15.0)
        results = law_run(law, 40, air=21.2, output=law.b, start=2000.0)  # under target - soft floor
        outputs = [r["output_percent"] for r in results]
        self.assertTrue(all(b >= a for a, b in zip(outputs, outputs[1:])))
        self.assertIn("cold", {r["override"] for r in results})

    def test_summer_lock_never_opens_further(self):
        law = ValveLaw()
        law_run(law, 5, air=22.3, output=15.0, no_raise=True)
        results = law_run(law, 40, air=20.0, output=15.0, no_raise=True, start=2000.0)
        self.assertLessEqual(max(r["output_percent"] for r in results), 15.0)

    def test_frost_minimum_guard_and_raise(self):
        law = ValveLaw()
        results = law_run(law, 30, air=25.0, output=0.0, frost_lock=True, frost_floor=18.0)
        self.assertGreaterEqual(min(r["output_percent"] for r in results), 10.0)
        law = ValveLaw()
        results = law_run(law, 30, air=25.0, output=0.0, frost_lock=True, frost_floor=18.0, frost_guard=True)
        self.assertGreaterEqual(min(r["output_percent"] for r in results), 20.0)
        # Warm coil on both sides: the frost minimum does not apply.
        law = ValveLaw()
        results = law_run(law, 60, air=25.0, output=0.0, frost_lock=True, coil_warm=True)
        self.assertEqual(results[-1]["output_percent"], 1.0)
        # At the frost floor the valve opens 2 % more at once, without the slew limit ...
        law = ValveLaw()
        dead_updates = int(law.model.dead // UPDATE_S)
        results = law_run(law, 3 * dead_updates, air=17.9, output=12.0, frost_lock=True, frost_floor=18.0)
        outputs = [r["output_percent"] for r in results]
        self.assertGreaterEqual(outputs[1] - outputs[0], 2.0 - 1e-9)
        self.assertEqual(results[1]["override"], "frost")
        # ... but not on every update through the dead time: the predictor knows more heat is on its way
        # (2 % an update for a whole minute overshot to 26 C and then dipped far under the target).
        frost_raises = sum(r["override"] == "frost" for r in results[:dead_updates])
        self.assertLessEqual(frost_raises, 4)
        self.assertLessEqual(max(outputs[:dead_updates]), 12.0 + 4 * 2.0)
        # The PI carries on from the raised opening: never steered back below it while the air is cold.
        self.assertGreaterEqual(min(outputs[1:]), outputs[1])
        self.assertGreaterEqual(law.result["wanted_percent"], outputs[1])

    def test_air_ceiling(self):
        law = ValveLaw()
        law_run(law, 5, air=27.5, output=60.0, target=32.0)
        before = law.b
        results = law_run(law, 20, air=29.4, output=before, target=32.0, start=2000.0)
        outputs = [r["output_percent"] for r in results]
        self.assertLessEqual(max(outputs), before)  # never opens further from 29 C
        results = law_run(law, 10, air=30.5, output=law.b, target=32.0, start=3000.0)
        outputs = [r["output_percent"] for r in results]
        self.assertTrue(all(b < a for a, b in zip(outputs, outputs[1:])))

    def test_gain_change_is_bumpless(self):
        law = ValveLaw()
        law_run(law, 30, air=21.9, output=15.0)
        before = law.b
        after = law_run(law, 1, air=21.9, output=before, gain=2.0, start=2000.0)[0]
        self.assertAlmostEqual(after["output_percent"], before, delta=0.31)

    def test_a_bad_reading_raises(self):
        law = ValveLaw()
        law.update(now=0.0, air=22.0, output=15.0, target=22.0)
        with self.assertRaises(ValueError):
            law.update(now=10.0, air=float("nan"), output=15.0, target=22.0)

    def test_simulated_coil_with_a_fan_step(self):
        def fan_up(plant, _):
            plant.fan = 50.0
        rows = run_direct(ValveLaw(learn=True), DirectValvePlant(**RLV2_VALVES, level=1, seed=3, valve_rate=0.05),
                          target=22.0, minutes=180, update_every=4, sensors=True, events={90 * 60: fan_up})
        result = quality(rows, 22.0)
        self.assertGreaterEqual(result["lowest"], 21.5)
        self.assertEqual(result["under"], 0)
        self.assertTrue(0 <= result["mean"] <= 0.6, result)
        # 0.3 % steps (amendment F) instead of whole %: about 43 small, same-way steps an hour that follow
        # the water's swing (design: <= 40 with 1 % steps). Calm means no back-and-forth.
        self.assertLessEqual(result["changes_h"], 60)
        kept = [r for r in rows if r["t"] >= 15 * 60]
        steps = [(b["t"], b["level"] - a["level"]) for a, b in zip(kept, kept[1:]) if b["level"] != a["level"]]
        quick_turns = sum(1 for (t1, d1), (t2, d2) in zip(steps, steps[1:]) if (d1 > 0) != (d2 > 0) and t2 - t1 < 120)
        self.assertLessEqual(quick_turns, 3)


class ShadowSetpointTests(unittest.TestCase):
    def test_table(self):
        cases = [
            # level, b, raw, target, frost, floor, min_level, prev -> setpoint
            ((2, 20.0, 21.5, 22.0, False, 18.0, 0, None), 21),   # at the wanted level: hold
            ((1, 20.0, 21.5, 22.0, False, 18.0, 0, None), 22),   # below: up
            ((4, 20.0, 21.5, 22.0, False, 18.0, 0, None), 20),   # more than one above: down
            ((3, 20.0, 21.5, 22.0, False, 18.0, 0, None), 21),   # one above: still hold (warm side)
            ((2, 14.6, 21.5, 22.0, False, 18.0, 0, None), 21),   # 14.6 % -> level 2 (rounded warm)
            ((2, 20.0, 21.95, 22.0, False, 18.0, 0, None), 23),  # no whole degree holds: up
            ((2, 20.0, 21.3, 22.0, False, 18.0, 0, 21), 21),     # the previous one still holds: kept
            ((0, 50.0, 26.0, 22.0, False, 18.0, 0, None), 24),   # never more than target + 2
            ((9, 10.0, 17.0, 22.0, False, 18.0, 0, None), 20),   # never less than target - 2
            ((2, 20.0, 15.5, 16.0, True, 18.0, 1, None), 18),    # frost lock: at least ceil(floor)
            ((None, 20.0, 21.6, 22.0, False, 18.0, 0, None), 21),  # HAC1's level unknown: floor(raw)
            ((0, 1.0, 21.5, 22.0, True, 18.0, 1, None), 22),     # 1 % under frost: level 1 at least -> up
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                self.assertEqual(shadow_setpoint(*args), expected)

    def test_it_makes_hac1_follow(self):
        # The setpoint chosen for "up"/"down" makes HAC1 take that step at its next tick.
        self.assertEqual(hac1_action(shadow_setpoint(1, 30.0, 21.5, 22.0, False, 18.0, 0, None), 21.5), "up")
        self.assertEqual(hac1_action(shadow_setpoint(5, 20.0, 21.5, 22.0, False, 18.0, 0, None), 21.5), "down")


def inputs(now, **kw):
    base = dict(now=now, mode="pi", afterheat_on=True, target=22.0, level=2, level_age=1.0, t2ah=21.8,
                t2ah_age=1.0, t2ah_raw=21.8, fan_supply=36.0, before_heater=17.9, frost_sensor=25.0, master=True)
    base.update(kw)
    return PilotInputs(**base)


def online(sup=None, **kw):
    """The driver's report: reachable, and (with ``sup``) obeying in the supervisor's session."""
    link = {"host": HOST, "online": True, "failures": 0, "errors": []}
    if sup is not None:
        link.update(session=sup.session, ok_readbacks=1, mismatches=0, relay_low=0, is_on=True, relay_ok=True,
                    output=True, brightness=sup.command, sent=sup.command, readback_after_set=True)
    link.update(kw)
    return link


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.sup = ValveSupervisor()
        self.model = CoilModel()
        self.t = 10_000.0

    def step(self, seconds=UPDATE_S, cfg=None, link=None, saves=0, **kw):
        self.t += seconds
        link = online(self.sup) if link is None else link
        return self.sup.update(inputs(self.t, **kw), cfg or CFG, link, self.model, saves=saves)

    def take_over(self, **kw):
        self.step(link=online(), **kw)
        self.assertEqual(self.sup.state, "starting")
        status = self.step(**kw)
        self.assertEqual(self.sup.state, "shelly")
        self.assertTrue(status["afterheat_valve_active"])
        return status

    def test_takes_over_bumplessly_and_shadows_hac1(self):
        self.model = trusted()
        needed = round(model_opening(self.model, air_in=17.9), 1)
        self.step(link=online())
        self.assertAlmostEqual(self.sup.command, needed, delta=0.051)  # the trusted model, not HAC1's level 2
        status = self.step()
        self.assertEqual(status["afterheat_valve_state"], "shelly")
        self.assertAlmostEqual(status["afterheat_valve_percent"], needed, delta=0.31)
        self.assertAlmostEqual(status["afterheat_valve_command"], needed, delta=0.31)
        self.assertTrue(20 <= status["afterheat_valve_shadow_setpoint"] <= 24)
        self.assertEqual(self.sup.watchdog_s, 90)
        self.assertEqual(self.sup.renew_s, 20)

    def test_waits_for_the_shelly_to_answer(self):
        status = self.step(link={"host": HOST, "online": None})
        self.assertEqual(status["afterheat_valve_state"], "hac1")
        self.assertEqual(status["afterheat_valve_reason"], "Venter på svar fra Shellyen")
        status = self.step(link={"host": HOST, "online": False, "failures": 2})
        self.assertEqual(status["afterheat_valve_reason"], "Shellyen svarer ikke")
        status = self.step(link=online(errors=["overtemp"]))
        self.assertEqual(status["afterheat_valve_reason"], "Shellyen melder fejl: for varm")
        self.assertEqual(status["afterheat_valve_state"], "hac1")

    def assert_handback(self, reason, state="hac1", link=None, **kw):
        self.take_over()
        status = self.step(link=link, **kw)
        self.assertEqual(status["afterheat_valve_state"], state, status["afterheat_valve_reason"])
        self.assertFalse(status["afterheat_valve_active"])
        self.assertIsNone(status["afterheat_valve_command"])
        self.assertEqual(status["afterheat_valve_handback_reason"], reason)
        self.assertIsNone(self.sup.shadow)
        return status

    def test_row1_chosen(self):
        for cfg, kw in (({**CFG, "afterheat_actuator": "hac1"}, {}), ({**CFG, "afterheat_shelly_host": ""}, {}),
                        (CFG, {"mode": "native"})):
            with self.subTest(cfg=cfg, **kw):
                self.setUp()
                self.take_over()
                status = self.step(cfg=cfg, **kw)
                self.assertEqual(status["afterheat_valve_reason"], "HAC1 styrer ventilen (valgt)")
                self.assertEqual(status["afterheat_valve_state"], "hac1")

    def test_row2_off_override_fans(self):
        for kw, reason in (({"afterheat_on": False}, "HAC1 styrer ventilen (eftervarmen er slukket)"),
                           ({"target": None}, "HAC1 styrer ventilen (eftervarmen er slukket)"),
                           ({"override": True}, "HAC1 styrer ventilen (forsøg i gang)"),
                           ({"fans_stopped": True}, "HAC1 styrer ventilen (anlægget er slukket)")):
            with self.subTest(**kw):
                self.setUp()
                self.assert_handback(reason, **kw)
                self.assertEqual(self.step(link=online(), **kw)["afterheat_valve_state"], "hac1")
                self.assertEqual(self.step(link=online())["afterheat_valve_state"], "starting")  # gone: drives again

    def test_row3_cooling(self):
        self.assert_handback("Køl: HAC1 lukker ventilen", cool_boost=True)
        self.setUp()
        self.assert_handback("Frikøling: HAC1 styrer ventilen", free_cooling=True)

    def test_row4_not_master_and_back(self):
        self.assert_handback("Pi er ikke master", master=False)
        self.step(link=online())
        self.assertEqual(self.sup.state, "starting")  # master again: takes over at once

    def test_row5_stale(self):
        self.assert_handback("Forældet måling", level_age=31.0)
        self.setUp()
        self.assert_handback("Forældet måling", t2ah_age=40.0)

    def test_row6_cold_frost_sensor_holds_30_min_and_until_warm(self):
        self.assert_handback("Frostføleren er kold – HAC1 tager over", frost_sensor=7.5)
        status = self.step(seconds=FROST_HOLD_S + 10, link=online(), frost_sensor=11.0)  # time passed, not warm
        self.assertEqual(status["afterheat_valve_state"], "hac1")
        self.assertEqual(status["afterheat_valve_reason"], "Frostføleren er kold – HAC1 tager over")
        self.step(seconds=10, link=online(), frost_sensor=12.5)
        self.assertEqual(self.sup.state, "starting")

    def test_row7_frost_sensor_unknown_under_frost_lock(self):
        self.assert_handback("Frostføleren svarer ikke", frost_lock=True, frost_sensor=None)
        self.step(link=online(), frost_sensor=None)  # without the frost lock it may drive
        self.assertEqual(self.sup.state, "starting")

    def test_row8_too_cold_air_under_frost_lock(self):
        self.take_over()
        # A brief 1-tick dip does not hand back to HAC1 for 30 min; sustained cold air (>= 60 s) does.
        brief = self.step(frost_lock=True, t2ah=17.3, t2ah_raw=17.3, before_heater=5.0, frost_sensor=20.0)
        self.assertEqual(brief["afterheat_valve_state"], "shelly")
        for _ in range(int(COLD_HOLD_DEBOUNCE_S // UPDATE_S)):
            status = self.step(frost_lock=True, t2ah=17.3, t2ah_raw=17.3, before_heater=5.0, frost_sensor=20.0)
        self.assertEqual(status["afterheat_valve_state"], "hac1", status["afterheat_valve_reason"])
        self.assertEqual(status["afterheat_valve_handback_reason"], "For kold luft efter varmefladen")
        status = self.step(seconds=FROST_HOLD_S - 60, link=online(), frost_lock=True, frost_sensor=20.0)
        self.assertEqual(status["afterheat_valve_reason"], "For kold luft efter varmefladen")
        self.assertGreater(status["afterheat_valve_retry_seconds"], 0)
        self.step(seconds=120, link=online(), frost_lock=True, frost_sensor=20.0)
        self.assertEqual(self.sup.state, "starting")

    def test_row9_no_answer_cools_down_10_min(self):
        status = self.assert_handback("Shellyen svarer ikke", state="cooldown",
                                      link={"host": HOST, "online": False, "failures": 3})
        self.assertEqual(status["afterheat_valve_retry_seconds"], int(FAULT_COOLDOWN_S))
        self.assertIn("HAC1 styrer 10 min endnu", status["afterheat_valve_reason"])
        self.step(seconds=FAULT_COOLDOWN_S - 10, link=online())
        self.assertEqual(self.sup.state, "cooldown")
        self.step(seconds=20, link=online())
        self.assertEqual(self.sup.state, "starting")

    def test_row10_mismatch_twice(self):
        self.take_over()
        link = online(self.sup, mismatches=1)
        self.step(link=link)
        self.assertEqual(self.sup.state, "shelly")
        self.step(link=online(self.sup, mismatches=2))
        self.assertEqual(self.sup.state, "cooldown")
        self.assertEqual(self.sup.handback_reason, "Shellyen gør ikke, som den får besked på")

    def test_row10_no_good_readback_within_15_s(self):
        self.step(link=online())
        self.assertEqual(self.sup.state, "starting")
        for _ in range(3):
            self.step(link=online(session=self.sup.session, ok_readbacks=0))
        self.assertEqual(self.sup.state, "starting")
        self.step(seconds=5, link=online(session=self.sup.session, ok_readbacks=0))
        self.assertEqual(self.sup.state, "cooldown")

    def test_counters_of_an_older_session_are_ignored(self):
        self.step(link=online())
        stale = online(session=self.sup.session - 1, mismatches=5, relay_low=5, ok_readbacks=3)
        self.step(link=stale)
        self.assertEqual(self.sup.state, "starting")  # neither handed back nor promoted

    def test_row11_shelly_errors(self):
        self.take_over()
        self.step(link=online(self.sup, errors=["overtemp"]))
        self.assertEqual(self.sup.state, "cooldown")
        self.assertEqual(self.sup.handback_reason, "Shellyen melder fejl: for varm")

    def test_relay_that_does_not_pull(self):
        self.take_over()
        self.step(link=online(self.sup, relay_low=2, relay_ok=False))
        self.assertEqual(self.sup.state, "cooldown")
        self.assertEqual(self.sup.handback_reason, "Relæet trækker ikke – HAC1 styrer")
        # The check switched off (0 W): no hand back.
        self.setUp()
        cfg = {**CFG, "afterheat_shelly_relay_min_w": 0.0}
        self.step(link=online(), cfg=cfg)
        self.step(cfg=cfg)
        self.step(link=online(self.sup, relay_low=5), cfg=cfg)
        self.assertEqual(self.sup.state, "shelly")

    def test_relay_that_never_pulls_at_takeover_gets_the_relay_reason(self):
        # One low readback is all a start sees before its 15 s are up (the next comes with the renewal).
        self.step(link=online())
        self.assertEqual(self.sup.state, "starting")
        self.step(seconds=8, link=online(self.sup, ok_readbacks=0, relay_low=1, relay_ok=False))
        self.step(seconds=8, link=online(self.sup, ok_readbacks=0, relay_low=1, relay_ok=False))
        self.assertEqual(self.sup.state, "cooldown")
        self.assertEqual(self.sup.handback_reason, "Relæet trækker ikke – HAC1 styrer")

    def test_relay_check_shows_and_the_valve_is_hac1s_without_it(self):
        self.take_over()
        status = self.step(link=online(self.sup, relay_low=1, relay_ok=False))
        self.assertFalse(status["afterheat_valve_relay_ok"])
        self.assertEqual(status["afterheat_valve_percent"], 20)  # the relay has not pulled: HAC1 level 2

    def test_row12_fault_in_the_law(self):
        self.take_over()
        with mock.patch.object(self.sup.law, "update", side_effect=ZeroDivisionError("x")):
            status = self.step()
        self.assertEqual(status["afterheat_valve_state"], "cooldown")
        self.assertEqual(status["afterheat_valve_handback_reason"], "Fejl i ventilstyringen")
        self.take_over_after_cooldown()
        with mock.patch.object(self.sup.law, "update", return_value={"output_percent": float("nan")}):
            self.step()
        self.assertEqual(self.sup.handback_reason, "Fejl i ventilstyringen")

    def take_over_after_cooldown(self):
        self.step(seconds=FAULT_COOLDOWN_S + 1, link=online())
        self.step(link=online())
        self.step()
        self.assertEqual(self.sup.state, "shelly")

    def test_row13_three_faults_in_2_h_latch_until_saved(self):
        broken = {"host": HOST, "online": False, "failures": 3}
        self.take_over()
        for _ in range(2):
            self.step(link=broken)
            self.assertEqual(self.sup.state, "cooldown")
            self.step(seconds=FAULT_COOLDOWN_S + 1, link=online())
            self.assertEqual(self.sup.state, "starting")
            self.step()
            self.assertEqual(self.sup.state, "shelly")
        self.step(link=broken)
        self.assertEqual(self.sup.state, "latched")
        status = self.step(seconds=3 * 3600, link=online())
        self.assertEqual(status["afterheat_valve_state"], "latched")
        self.assertTrue(status["afterheat_valve_reason"].startswith("Slået fra til næste gem"))
        self.step(link=online(), saves=1)  # a save of the valve settings lifts it
        self.assertEqual(self.sup.state, "starting")

    def test_faults_more_than_2_h_apart_do_not_latch(self):
        broken = {"host": HOST, "online": False, "failures": 3}
        for _ in range(3):
            self.take_over()
            self.step(link=broken)
            self.assertEqual(self.sup.state, "cooldown")
            self.step(seconds=3700, link=online())
        self.assertNotEqual(self.sup.state, "latched")

    def test_frost_lock_shortens_the_shelly_timer(self):
        self.take_over(frost_lock=True, before_heater=-5.0)
        self.assertEqual(self.sup.watchdog_s, FROST_WATCHDOG_MAX_S)
        self.assertLessEqual(self.sup.renew_s, FROST_WATCHDOG_MAX_S // 3)
        self.assertGreaterEqual(self.sup.command, 10.0)  # cold coil under the frost lock

    def test_frost_guard_and_frost_minimum_while_driving(self):
        status = self.take_over(frost_lock=True, frost_sensor=11.0)
        self.assertGreaterEqual(status["afterheat_valve_command"], 20.0)

    def test_address_change_hands_back_without_a_fault(self):
        self.take_over()
        status = self.step(cfg={**CFG, "afterheat_shelly_host": "192.168.1.51"},
                           link=online(self.sup))
        self.assertEqual(status["afterheat_valve_state"], "hac1")
        self.assertEqual(status["afterheat_valve_handback_reason"], "Shellyens adresse er ændret")
        self.assertEqual(len(self.sup.faults), 0)

    def test_the_pilot_stands_aside_while_the_shelly_drives(self):
        pilot = AfterheatPilot()
        result = pilot.update(inputs(1000.0, valve_driving=True, valve_percent=14.6))
        self.assertEqual(result["afterheat_control_reason"], "Pi'en styrer ventilen direkte (Shelly)")
        self.assertIsNone(result["afterheat_hac1_setpoint"])

    def test_the_model_learns_the_shellys_opening(self):
        pilot = AlgorithmPilot()
        pilot.update(inputs(1000.0, valve_driving=True, valve_percent=14.6))
        self.assertAlmostEqual(pilot.control.model.outputs[-1][1], 1.46)
        pilot.update(inputs(1010.0))
        self.assertEqual(pilot.control.model.outputs[-1][1], 2.0)

    def test_whole_percent_shelly(self):
        # The driver reports resolution 1 (firmware 2.x): every opening sent is whole, and it is shown.
        self.step(link=online(resolution=1), t2ah=21.3, t2ah_raw=21.3)
        commands = []
        for i in range(40):
            status = self.step(link=online(self.sup, resolution=1), t2ah=21.3 + 0.03 * i, t2ah_raw=21.3 + 0.03 * i)
            commands.append(status["afterheat_valve_command"])
        self.assertEqual(self.sup.state, "shelly")
        self.assertTrue(all(float(c).is_integer() for c in commands), commands)
        self.assertGreater(len(set(commands)), 1)
        self.assertEqual(status["afterheat_shelly_resolution"], 1)
        self.assertEqual(status["afterheat_valve_percent"], status["afterheat_valve_command"])
        self.assertEqual(self.sup.update(inputs(self.t), CFG, online(resolution=0.1), self.model)
                         ["afterheat_shelly_resolution"], 0.1)
        self.assertIsNone(self.sup._status({}, None, None)["afterheat_shelly_resolution"])

    def test_events_for_the_change_log(self):
        self.take_over()
        self.step(master=False)
        events = self.sup.drain_events()
        self.assertEqual([(old, new) for _t, old, new, _r in events],
                         [("hac1", "starting"), ("starting", "shelly"), ("shelly", "hac1")])
        self.assertEqual(events[-1][3], "Pi er ikke master")
        self.assertEqual(self.sup.drain_events(), [])


def trusted(model=None, error=0.9, minutes=600):
    """A coil model that has learned ``minutes`` with minute-ahead errors of ``error`` K."""
    model = model if model is not None else CoilModel()
    model.learned_s = minutes * 60.0
    model.check_errors = deque((0.0, error) for _ in range(10))
    return model


def untrusted_start(model, low=1.0):
    """A supervisor takeover with a learned but untrusted model: its opening, at most a step over `low`."""
    return round(max(low, min(model_opening(model), low + START_UNTRUSTED_STEP_PERCENT)), 1)


def model_opening(model, *, target=22.0, fan=36.0, air_in=20.5, frost_floor=18.0, cold_coil=False):
    """The model's steady opening (%) the law aims for (feed-forward only, no offset)."""
    goal = max(target, math.ceil(frost_floor) + 1.0) if cold_coil else target
    r = goal + 0.3  # WARM_BIAS_K
    return 10.0 * inverse(model.lift, max(0.0, r - model.base(air_in)) / model.scale(fan, None, air_in))


class TakeoverStartTests(unittest.TestCase):
    """Where a takeover starts: the model, else HAC1's mean while it drove, else HAC1's level (1.14.0-beta.9)."""
    HAC1 = {**CFG, "afterheat_actuator": "hac1"}

    def setUp(self):
        self.sup = ValveSupervisor()
        self.model = CoilModel()
        self.t = 10_000.0

    def step(self, cfg=CFG, link=None, **kw):
        self.t += UPDATE_S
        kw.setdefault("before_heater", 20.5)
        link = online(self.sup) if link is None else link
        return self.sup.update(inputs(self.t, **kw), cfg, link, self.model)

    def hac1_drives(self, seconds, level, link=None, **kw):
        """HAC1 drives the valve (the Shelly not chosen); ``level`` is a number or a function of time."""
        for _ in range(int(seconds // UPDATE_S)):
            value = level(self.t) if callable(level) else level
            self.step(cfg=self.HAC1, link=online() if link is None else link, level=value, **kw)

    def take_over(self, **kw):
        status = self.step(link=online(), **kw)
        self.assertEqual(self.sup.state, "starting")
        return status

    @staticmethod
    def saw_tooth(t):
        # Once a minute: 12 s at level 0, 24 s at 1, 24 s at 2 (a mean of 12 %).
        phase = t % 60.0
        return 0 if phase < 12.0 else 1 if phase < 36.0 else 2

    def test_a_saw_tooth_starts_from_hac1s_mean_not_its_level_now(self):
        for level_now in (0, 2):
            with self.subTest(level_now=level_now):
                self.setUp()
                self.hac1_drives(660, self.saw_tooth)
                self.assertAlmostEqual(self.sup.hac1_mean(self.t), 12.0, delta=0.5)
                status = self.take_over(level=level_now)
                self.assertAlmostEqual(self.sup.command, 12.0, delta=0.6)
                self.assertEqual(status["afterheat_valve_start_source"], "hac1_avg")
                self.assertRegex(status["afterheat_valve_reason"],
                                 r"^Overtager fra HAC1 ved 1[12],\d % \(HAC1's gennemsnit\)$")
                # Bumpless from there: the next updates stay put.
                for _ in range(3):
                    self.step(level=level_now)
                self.assertAlmostEqual(self.sup.command, status["afterheat_valve_command"], delta=0.31)

    def test_a_saw_tooth_with_a_trusted_model_starts_from_the_model(self):
        self.model = trusted()
        needed = model_opening(self.model)
        self.assertTrue(10.0 <= needed <= 14.0)
        self.hac1_drives(660, self.saw_tooth)
        status = self.take_over(level=2)
        self.assertAlmostEqual(self.sup.command, round(needed, 1), delta=0.051)
        self.assertEqual(status["afterheat_valve_start_source"], "model")
        self.assertTrue(status["afterheat_valve_reason"].endswith("(beregnet)"))

    def test_b_drifted_hac1_starts_from_the_model_not_40(self):
        # HAC1 could not see its own effect and ratcheted to level 4; the supervisor saw it "drive".
        self.model = trusted(error=1.4)  # live 2026-12-09: "uncertain", 0.8-1.4 K
        needed = model_opening(self.model)
        self.hac1_drives(660, 4)
        self.assertAlmostEqual(self.sup.hac1_mean(self.t), 40.0)
        status = self.take_over(level=4)
        self.assertAlmostEqual(self.sup.command, round(needed, 1), delta=0.051)
        self.assertLess(self.sup.command, 20.0)
        self.assertEqual(status["afterheat_valve_start_source"], "model")
        self.assertEqual(status["afterheat_valve_reason"],
                         f"Overtager fra HAC1 ved {_pct(round(needed, 1))} (beregnet)")
        # The first minutes go on from there (no bump back up to HAC1's level).
        for _ in range(15):
            status = self.step(level=4)
        self.assertLess(self.sup.command, 20.0)
        self.assertEqual(status["afterheat_valve_start_source"], "model")

    def test_b_a_shelly_on_is_not_hac1_driving(self):
        # The Shelly was on (driven from outside): those minutes are not HAC1's. A learned model with
        # a poor score is then used anyway, not HAC1's drifted level - but only a small step over closed
        # (1.14.0-beta.21: an untrusted model's opening is a guess).
        self.model = trusted(error=3.0)
        self.hac1_drives(660, 4, link=online(is_on=True, relay_ok=True))
        self.assertIsNone(self.sup.hac1_mean(self.t))
        status = self.take_over(level=4)
        self.assertEqual(status["afterheat_valve_start_source"], "model")
        self.assertAlmostEqual(self.sup.command, untrusted_start(self.model), delta=0.051)
        # The same minutes with the relay down were HAC1's: its mean (the poor model is not trusted).
        self.setUp()
        self.model = trusted(error=3.0)
        self.hac1_drives(660, 1, link=online(is_on=True, relay_ok=False))
        status = self.take_over(level=4)
        self.assertEqual(status["afterheat_valve_start_source"], "hac1_avg")
        self.assertEqual(self.sup.command, 10.0)

    def test_c_no_model_and_no_history_starts_closed_not_from_hac1s_level(self):
        # 1.14.0-beta.21: HAC1's level now is never a start (live 2026-12-10: 30-40 % after a restart).
        status = self.take_over(level=3)
        self.assertEqual(self.sup.command, 1.0)
        self.assertEqual(status["afterheat_valve_start_source"], "safe")
        self.assertEqual(status["afterheat_valve_reason"],
                         "Overtager fra HAC1 ved 1,0 % (starter lukket og åbner roligt)")
        # Under 3 minutes of HAC1 is too little; a model still learning is not used either.
        self.setUp()
        self.model = trusted(minutes=20)
        self.hac1_drives(170, 1)
        self.take_over(level=3)
        self.assertEqual(self.sup.command, 1.0)
        self.assertEqual(self.sup.status["afterheat_valve_start_source"], "safe")
        # A learned model is used then, even with a poor score (at most a small step over closed).
        self.setUp()
        self.model = trusted(error=3.0)
        self.hac1_drives(170, 1)
        self.take_over(level=3)
        self.assertEqual(self.sup.status["afterheat_valve_start_source"], "model")
        self.assertAlmostEqual(self.sup.command, untrusted_start(self.model), delta=0.051)

    def test_forced_minutes_are_not_hac1s_regulation(self):
        # Køl, free cooling, the afterheat off, stopped fans or a test force HAC1's level: a takeover
        # right after must not start from that (Køl: 0 % -> a cold dip; a test at level 5: 50 %).
        self.model = trusted(error=3.0)  # learned, not trusted: HAC1's mean would win if it had one
        for forced, level in (({"cool_boost": True}, 0), ({"free_cooling": True}, 0), ({"afterheat_on": False}, 0),
                              ({"fans_stopped": True}, 0), ({"override": True}, 5)):
            with self.subTest(**forced):
                self.setUp()
                self.model = trusted(error=3.0)
                self.hac1_drives(660, level, **forced)
                self.assertIsNone(self.sup.hac1_mean(self.t))
                status = self.take_over(level=1)
                self.assertEqual(status["afterheat_valve_start_source"], "model")
                self.assertAlmostEqual(self.sup.command, untrusted_start(self.model), delta=0.051)
        # Regulating minutes before the forced ones still count.
        self.setUp()
        self.hac1_drives(300, 1)
        self.hac1_drives(120, 0, cool_boost=True)
        self.assertAlmostEqual(self.sup.hac1_mean(self.t), 10.0)

    def test_the_minutes_the_pi_drove_are_not_hac1s(self):
        self.hac1_drives(300, 1)
        self.take_over(level=1)
        for _ in range(60):  # the Pi drives 4 min; HAC1's own level drifts meanwhile
            self.step(level=9)
        self.step(level=9, master=False)
        self.assertEqual(self.sup.state, "hac1")
        self.hac1_drives(120, 3, master=False)
        mean = self.sup.hac1_mean(self.t)
        # About 4 min of level 1 left in the window and 2 min of level 3; never the 90 %.
        self.assertAlmostEqual(mean, (240 * 10 + 120 * 30) / 360, delta=1.5)
        status = self.take_over(level=3)
        self.assertEqual(status["afterheat_valve_start_source"], "hac1_avg")
        self.assertAlmostEqual(self.sup.start_mean, mean, delta=0.5)  # one look later
        self.assertEqual(self.sup.command, round(self.sup.start_mean, 1))
        self.assertIsNone(self.sup.update(inputs(self.t + 1, master=False), CFG, online(),
                                          self.model)["afterheat_valve_start_source"])

    def test_d_frost_minimum_still_applies(self):
        # A trusted model that wants little: under the frost lock with a cold coil at least 10 %,
        # with a cool frost sensor at least 20 %.
        model = trusted()
        law = ValveLaw()
        first = law.update(now=0.0, air=22.2, output=0.0, target=22.0, air_in=22.25, model=model)
        self.assertLess(first["output_percent"], 10.0)
        self.assertEqual(first["start_source"], "model")
        for kwargs, expected in (({}, 10.0), ({"frost_guard": True}, 20.0)):
            with self.subTest(**kwargs):
                law = ValveLaw()
                first = law.update(now=0.0, air=22.2, output=0.0, target=22.0, air_in=22.25, frost_lock=True,
                                   frost_floor=18.0, model=model, **kwargs)
                self.assertEqual(first["output_percent"], expected)
                second = law.update(now=UPDATE_S, air=22.2, output=expected, target=22.0, air_in=22.25,
                                    frost_lock=True, frost_floor=18.0, model=model, **kwargs)
                self.assertGreaterEqual(second["output_percent"], expected)
        # The raised target under the frost lock with a cold coil (target 16 -> 19 °C).
        law = ValveLaw()
        first = law.update(now=0.0, air=19.0, output=0.0, target=16.0, air_in=17.5, frost_lock=True,
                           frost_floor=18.0, model=model)
        raised = model_opening(model, target=16.0, air_in=17.5, cold_coil=True)
        self.assertGreater(raised, 10.0)
        self.assertAlmostEqual(first["output_percent"], round(raised, 1), delta=0.051)
        # The supervisor: frost lock, a cool frost sensor (frost guard, cold coil) and a model at ~15 %.
        self.model = trusted()
        status = self.take_over(frost_lock=True, frost_sensor=11.0, before_heater=17.9)
        self.assertEqual(status["afterheat_valve_start_source"], "model")
        self.assertEqual(self.sup.command, 20.0)

    def test_the_summer_lock_never_starts_more_open_than_hac1(self):
        self.model = trusted()
        self.take_over(level=0, outdoor=18.0)
        self.assertEqual(self.sup.command, 1.0)
        self.assertEqual(self.sup.status["afterheat_valve_start_source"], "hac1_level")


class ValveOpeningTests(unittest.TestCase):
    def test_the_real_opening(self):
        # Shelly on and its relay pulled: its read-back opening, else the one it last accepted.
        self.assertEqual(shelly_percent({"is_on": True, "relay_ok": True, "brightness": 14.6,
                                         "readback_after_set": True, "sent": 14.6}, True, 14.6), 14.6)
        self.assertEqual(shelly_percent({"is_on": True, "relay_ok": None, "brightness": 14.0,
                                         "readback_after_set": False, "sent": 14.3}, True, 14.3), 14.3)
        # Not yet confirmed while driving: the opening sent.
        self.assertEqual(shelly_percent({}, True, 12.3), 12.3)
        # Off, or the relay has not pulled: HAC1 drives the valve.
        self.assertIsNone(shelly_percent({"is_on": False, "brightness": 14.6}, True, 14.6))
        self.assertIsNone(shelly_percent({"is_on": True, "relay_ok": False, "sent": 14.6}, True, 14.6))
        self.assertIsNone(shelly_percent({"is_on": None}, False, None))


# ------------------------------------------------------------------ pulses at the seat (1.14.0-beta.11)
LIVE_SETTINGS = dict(gain=1.0, integral_minutes=2.0, soft_floor_k=0.4, hard_floor_k=0.6)
PULSE = dict(pulse=True, pulse_low=11, pulse_high=16, pulse_period_s=120)


def fixed_pi(law, holder, override="none"):
    """Replace the PI by a stub: the continuous opening is ``holder["u"]`` (never under the floor the
    pulses give it), its own output that on the grid; ``holder["air"]`` collects the air it was given."""
    holder.setdefault("air", [])

    def _law(**kw):
        holder["air"].append(kw["air"])
        law.started = True
        law.u = max(float(holder["u"]), float(kw["min_percent"]))
        law.b = float(round_whole(law.u))
        law.goal, law.r, law.y_f = 22.0, 22.0 + float(kw["warm_bias_k"]), float(kw["air"])
        return {"output_percent": law.b, "wanted_percent": law.u, "override": holder.get("override", override),
                "why": "PI", "continuous_percent": law.u, "limits": (1.0, 100.0)}
    law._law = _law
    return law


def looks(law, seconds, *, start=0.0, air=22.0, every=1.0, **kw):
    """One look every ``every`` s for ``seconds``; returns the results."""
    out, t = [], start
    kw = {"target": 22.0, "air_in": 19.7, "warm_bias_k": 0.15, **PULSE, **kw}
    while t < start + seconds - 1e-9:
        out.append(law.update(now=t, air=air(t) if callable(air) else air, output=law.b, **kw))
        t += every
    return out


class PulseTests(unittest.TestCase):
    def mixed_run(self, law, step, **extra):
        """A scripted run: warm, cold, a glitch, a fan step and a slow drift, a look every second."""
        out, b = [], 20.0
        for i in range(1800):
            air = 22.0 + 1.5 * math.sin(i / 200.0) - (0.7 if i % 400 < 8 else 0.0) - (2.5 if 900 <= i < 960 else 0.0)
            result = law.update(now=1000.0 + i, air=air, output=b, target=22.0, fan=26.0 if i < 700 else 50.0,
                                water=46.0, air_in=19.7, step=step, warm_bias_k=0.1, **extra)
            b = result["output_percent"]
            out.append(dict(result))
        return out

    def test_off_is_the_law_exactly_as_before(self):
        for step in (0.1, 1.0):
            with self.subTest(step=step):
                plain = self.mixed_run(ValveLaw(model=seat_model()), step)
                law = ValveLaw(model=seat_model())
                off = self.mixed_run(law, step, pulse=False, pulse_low=11, pulse_high=16, pulse_period_s=120)
                self.assertEqual(plain, off)
                # No floor, no dip filter, no pulses.
                self.assertLess(min(r["output_percent"] for r in off), 11.0)
                self.assertEqual((law.glitches, law.y_good, law.pulsing), (0, None, False))
                self.assertNotIn("pulse", {r["override"] for r in off})

    def test_duty_gives_high_for_its_share_of_each_period(self):
        law = fixed_pi(ValveLaw(), {"u": 13.5})  # (13.5 - 11) / (16 - 11) = 50 %
        results = looks(law, 1200)
        outputs = [r["output_percent"] for r in results]
        self.assertEqual(set(outputs), {11.0, 16.0})
        self.assertEqual(sum(1 for o in outputs if o == 16.0), 600)  # 60 s of every 120 s
        self.assertEqual(results[-1]["pulse_duty"], 50.0)
        self.assertEqual(results[-1]["override"], "pulse")
        self.assertTrue(results[-1]["pulse_active"])

    def test_short_pulses_are_carried_and_short_pauses_are_filled(self):
        law = fixed_pi(ValveLaw(), {"u": 11.2})  # 4 % of 120 s = 4.8 s: under 5 s, carried
        outputs = [r["output_percent"] for r in looks(law, 2400)][1:]
        runs, n = [], 0
        for o in outputs + [11.0]:
            if o == 16.0:
                n += 1
            elif n:
                runs.append(n)
                n = 0
        self.assertTrue(runs and min(runs) >= 5, runs)  # no pulse shorter than 5 s
        self.assertAlmostEqual(sum(runs), 0.04 * len(outputs), delta=12)  # the duty is kept on average
        law = fixed_pi(ValveLaw(), {"u": 15.7})  # 94 %: 7 s off is too short -> a whole period at 16 ...
        outputs = [r["output_percent"] for r in looks(law, 2400)]
        self.assertEqual(outputs[:120], [16.0] * 120)
        pauses, n = [], 0
        for o in outputs:
            if o == 11.0:
                n += 1
            elif n:
                pauses.append(n)
                n = 0
        self.assertTrue(pauses and min(pauses) >= 10, pauses)  # ... and never a pause under 10 s
        self.assertAlmostEqual(outputs.count(16.0) / len(outputs), 0.94, delta=0.01)  # the duty on average

    def test_pulses_are_whole_percent_in_the_closed_loop(self):
        for step in (1.0, 0.1):
            with self.subTest(step=step):
                law = ValveLaw(model=seat_model())
                rows = run_seat(law, SeatValvePlant(), minutes=40, step=step, warm_bias_k=0.15, **PULSE,
                                **LIVE_SETTINGS)
                sent = [o for t, _air, o in rows if t >= 600]
                self.assertIn(16.0, sent)
                self.assertIn(11.0, sent)
                self.assertTrue(all(float(o).is_integer() and round_whole(o) == o for o in sent))

    def test_pulsing_stops_where_the_normal_law_rules(self):
        cases = (({"u": 16.5}, {}), ({"u": 13.5, "override": "frost"}, {}),
                 ({"u": 20.0}, {"frost_guard": True}), ({"u": 13.5}, {"min_percent": 12.0}),
                 ({"u": 13.5}, {"no_raise": True}), ({"u": 13.5}, {"air": 29.2}))
        for holder, kw in cases:
            with self.subTest(holder=holder, kw=kw):
                law = fixed_pi(ValveLaw(), {"u": 13.5})
                looks(law, 30)
                self.assertTrue(law.pulsing)
                law = fixed_pi(law, dict(holder))
                result = looks(law, 5, start=30.0, **kw)[-1]
                self.assertFalse(law.pulsing)
                self.assertFalse(result["pulse_active"])
                self.assertEqual(result["output_percent"], law.b_law)
                self.assertNotEqual(result["override"], "pulse")
        # The real law: the frost guard (20 %) and the ceiling.
        law = ValveLaw(model=seat_model())
        results = looks(law, 120, air=21.0, frost_guard=True, step=1.0, **LIVE_SETTINGS)
        self.assertFalse(any(r["override"] == "pulse" for r in results))
        self.assertGreaterEqual(min(r["output_percent"] for r in results), 20.0)
        law = ValveLaw(model=seat_model())
        results = looks(law, 120, air=29.5, step=1.0, **LIVE_SETTINGS)
        self.assertFalse(any(r["override"] == "pulse" for r in results))

    def test_floor_never_holds_the_valve_open_under_the_ceiling_or_the_summer_lock(self):
        # Above 30 °C the ceiling closes 1 % per update: the pulse floor must not stop it at `low`.
        law = ValveLaw(model=seat_model())
        looks(law, 300, air=30.5, step=1.0, **LIVE_SETTINGS)
        self.assertLess(law.b, 11.0)
        # A takeover under the summer lock from a nearly closed HAC1 never opens to `low`.
        law = ValveLaw(model=seat_model())
        first = law.update(now=0.0, air=24.0, output=3.0, target=22.0, air_in=23.0, no_raise=True, step=1.0,
                           **LIVE_SETTINGS, **PULSE)
        self.assertLessEqual(first["output_percent"], 3.0)
        results = looks(law, 120, start=1.0, air=24.0, air_in=23.0, no_raise=True, step=1.0, **LIVE_SETTINGS)
        self.assertLessEqual(max(r["output_percent"] for r in results), 3.0)

    def test_floor_keeps_the_pi_out_of_the_dead_band(self):
        for kw in ({}, {"frost_lock": True, "frost_floor": 18.0}):
            with self.subTest(**kw):
                law = ValveLaw(model=seat_model())
                # Warm (the air before the coil as warm, so `low` does not lower itself): closes as far as it may.
                looks(law, 1200, air=25.0, air_in=23.0, step=1.0, **LIVE_SETTINGS, **kw)
                self.assertGreaterEqual(law.u, 11.0)
                self.assertEqual(law.b, 11.0)
        law = ValveLaw(model=seat_model())  # the frost minimum still holds with a lower `low`
        looks(law, 1200, air=25.0, air_in=23.0, step=1.0, frost_lock=True, **LIVE_SETTINGS,
              **{**PULSE, "pulse_low": 5})
        self.assertGreaterEqual(law.u, 10.0)

    def test_the_predictor_sees_the_continuous_opening(self):
        law = ValveLaw(model=seat_model())
        plant = SeatValvePlant()
        checked, b, measured = 0, None, plant.air
        for i in range(2400):
            before_u, before_pulsing, before_update = law.u, law.pulsing, law.last_update
            result = law.update(now=1000.0 + i, air=measured, output=20.0 if b is None else law.b, target=22.0,
                                fan=26.0, water=46.0, air_in=19.7, coil_warm=True, step=1.0, warm_bias_k=0.15,
                                **PULSE, **LIVE_SETTINGS)
            b = result["output_percent"]
            measured = plant.step(b)
            if before_pulsing and law.last_update != before_update:
                self.assertEqual(law.history[-1][1], before_u)
                checked += 1
        self.assertGreater(checked, 100)
        self.assertTrue(any(v not in (11.0, 16.0) for _, v in law.history))

    def test_dip_filter(self):
        holder = {"u": 13.5}
        law = fixed_pi(ValveLaw(), holder)
        looks(law, 10, air=22.0)
        holder["air"].clear()
        looks(law, 1, start=10.0, air=21.3)  # one look 0.7 K down: held
        looks(law, 5, start=11.0, air=22.0)
        self.assertEqual(holder["air"][0], 22.0)
        self.assertEqual(law.glitches, 1)
        holder["air"].clear()
        looks(law, 20, start=20.0, air=21.3)  # a real fall: accepted after 15 s
        self.assertEqual(holder["air"][:int(GLITCH_HOLD_S)], [22.0] * int(GLITCH_HOLD_S))
        self.assertEqual(holder["air"][int(GLITCH_HOLD_S):], [21.3] * (20 - int(GLITCH_HOLD_S)))
        holder["air"].clear()
        looks(law, 1, start=40.0, air=23.0)  # rises pass at once
        self.assertEqual(holder["air"], [23.0])
        holder["air"].clear()
        looks(law, 1, start=41.0, air=22.2, frost_lock=True)  # off under the frost lock
        self.assertEqual(holder["air"], [22.2])
        # It looks at every look, also between the PI's updates (every 4 s).
        law = ValveLaw(model=seat_model())
        looks(law, 1, air=22.0, step=1.0, **LIVE_SETTINGS)
        looks(law, 1, start=1.0, air=21.3, step=1.0, **LIVE_SETTINGS)
        self.assertEqual((law.dip_since, law.glitches), (1.0, 1))

    def test_low_lowers_itself_when_the_valve_does_not_close(self):
        holder = {"u": 5.0}  # wants closed: the floor holds it at `low`
        law = fixed_pi(ValveLaw(), holder)
        results = looks(law, PULSE_LOW_CHECK_S + 8, every=4.0, air=23.0)
        self.assertEqual(law.pulse_low_drop, 1)
        self.assertEqual(results[-1]["pulse_low_percent"], 10.0)
        self.assertEqual(results[-1]["why"], "Ventilen lukkede ikke helt ved 11 %: lukker nu ved 10 %")
        looks(law, 4 * PULSE_LOW_CHECK_S, start=PULSE_LOW_CHECK_S + 8, every=4.0, air=23.0)
        self.assertEqual(law.pulse_low_drop, PULSE_LOW_MAX_DROP)
        self.assertEqual(law.b, 8.0)
        law.reset()
        self.assertEqual(law.pulse_low_drop, PULSE_LOW_MAX_DROP)  # kept over a takeover
        law.forget_pulse_low()
        self.assertEqual(law.pulse_low_drop, 0)
        # A break resets the timer; not warm enough over the target or over the air before the coil.
        for air, air_in, broken in ((23.0, 19.7, True), (22.6, 19.7, False), (23.0, 20.6, False)):
            with self.subTest(air=air, air_in=air_in, broken=broken):
                law = fixed_pi(ValveLaw(), {"u": 5.0})
                if broken:
                    looks(law, 500, every=4.0, air=air, air_in=air_in)
                    looks(law, 4, start=500.0, every=4.0, air=air, air_in=21.0)  # not more than the leak
                    looks(law, 400, start=504.0, every=4.0, air=air, air_in=air_in)
                else:
                    looks(law, 2 * PULSE_LOW_CHECK_S, every=4.0, air=air, air_in=air_in)
                self.assertEqual(law.pulse_low_drop, 0)

    def incident(self, *, pulse=True, seconds=1100, **kw):
        """Live 2026-12-10 (4 °C outside, after an hour off): the coil is cold, the air 18.6 °C for
        5 min while the valve opens, then it rises 1.4 K/min past the goal (22.5) up to the 29 °C
        ceiling. Rows (t, air, result, continuous opening)."""
        law = ValveLaw(model=seat_model())
        rows, b = [], 11.0
        for t in range(seconds):
            air = 18.6 if t < 300 else min(29.0, 18.6 + 1.4 * (t - 300) / 60)
            result = law.update(now=1000.0 + t, air=air, output=b, target=22.5, fan=26.0, water=46.0, air_in=19.7,
                                step=1.0, warm_bias_k=0.15, **LIVE_SETTINGS,
                                **{**PULSE, "pulse": pulse, "coil_warm": True, **kw})
            b = result["output_percent"]
            rows.append((t, air, dict(result), law.u))
        return law, rows

    def test_clearly_too_warm_closes_within_two_minutes(self):
        law, rows = self.incident()
        hot_at = next(t for t, air, _r, _u in rows if air > 22.5 + 0.15 + HOT_K)
        self.assertTrue(any(r["output_percent"] == 16.0 or r["output_percent"] > 16.0 for t, _a, r, _u in rows
                            if t < hot_at))  # it did open hard while cold
        # Within a minute of passing goal + 1 K for HOT_HOLD_S: no more heat pulses ...
        hot_at += HOT_HOLD_S
        after = [(t, r, u) for t, air, r, u in rows if hot_at + 60 <= t and air < 29.0]
        self.assertTrue(after)
        self.assertTrue(all(r["output_percent"] <= 11.0 for _t, r, _u in after), after[:3])
        self.assertTrue(all(r["pulse_duty"] in (None, 0.0) for _t, r, _u in after))
        # ... and within two minutes the continuous opening (which sets the duty) is down at `low`.
        self.assertTrue(all(u <= 11.5 for t, _r, u in after if t >= hot_at + 120))
        self.assertIn("for varm", after[0][1]["why"])
        self.assertLessEqual(law.integral, 0.0)  # the cold-start windup has faded

    def closed_loop(self, *, cold_k, fade_s, minutes=90, spike_at=None, spike_s=0, pulse=True):
        """The seat plant settled at 11 %, its air read `cold_k` too cold, fading over `fade_s`
        (a cold start as seen by the law); optionally one false +1.5 K reading. Rows (t, air, hot)."""
        law, plant, b = ValveLaw(model=seat_model()), SeatValvePlant(start=11.0), 11.0
        for _ in range(1500):
            plant.step(11.0)
        rows, cold = [], cold_k
        for t in range(int(minutes * 60)):
            spike = 1.5 if spike_at is not None and spike_at <= t < spike_at + spike_s else 0.0
            air = plant.air - cold
            result = law.update(now=1000.0 + t, air=air + spike, output=b, target=22.5, fan=plant.fan,
                                water=plant.water, air_in=plant.before, step=1.0, warm_bias_k=0.15,
                                gain=1.0, integral_minutes=2.0, soft_floor_k=0.4, hard_floor_k=0.6, coil_warm=True,
                                **({**PULSE, "pulse": True} if pulse else {}))
            b = float(result["output_percent"])
            plant.step(b)
            cold *= math.exp(-1.0 / fade_s) if fade_s else 1.0
            rows.append((t, air, law.hot))
        return rows

    def test_clearly_too_warm_no_deep_dip_after_a_cold_start(self):
        # Review of beta.17: cutting the integral to 0 at once let the air fall 1-1.6 K under the goal
        # after the peak. The windup now fades: the peak stays down and the dip stays shallow.
        for cold_k, fade_s in ((4.0, 600.0), (8.0, 900.0), (10.0, 1200.0)):
            with self.subTest(cold_k=cold_k):
                rows = self.closed_loop(cold_k=cold_k, fade_s=fade_s)
                peak_t, peak = max(((t, air) for t, air, _h in rows[60:]), key=lambda x: x[1])
                self.assertLess(peak, 25.0)
                self.assertGreater(min(air for t, air, _h in rows if t > peak_t), 21.8)

    def test_one_false_high_reading_is_not_too_warm(self):
        # Review of beta.17: one high reading (held 15 s by the dip filter) must not close the valve.
        for spike_s in (1, 10):
            with self.subTest(spike_s=spike_s):
                rows = self.closed_loop(cold_k=0.0, fade_s=0.0, minutes=80, spike_at=3600, spike_s=spike_s)
                self.assertFalse(any(hot for t, _a, hot in rows if t >= 3600))
                after = [air for t, air, _h in rows if 3600 <= t < 4800]
                self.assertGreater(min(after), 22.2)
                self.assertLess(max(after), 23.0)

    def test_clearly_too_warm_closes_fast_without_pulses_too(self):
        _law, rows = self.incident(pulse=False)
        hot_at = next(t for t, air, _r, _u in rows if air > 22.5 + 0.15 + HOT_K)
        u_hot = next(u for t, _a, _r, u in rows if t == hot_at)
        u_later = next(u for t, _a, _r, u in rows if t == hot_at + 120)
        self.assertLess(u_later, u_hot - 5.0)  # the old pace was about 1 %/min here

    def test_clearly_too_warm_keeps_the_frost_minimum(self):
        # A cold coil under the frost lock: the 10 % minimum holds however warm the air is.
        _law, rows = self.incident(frost_lock=True, frost_floor=8.0, coil_warm=False)
        self.assertTrue(all(r["output_percent"] >= FROST_MIN_PERCENT for _t, _a, r, _u in rows))

    def test_seat_plant_limit_cycle_is_gone(self):
        # The live trouble (2026-12-09, fan 26 %): play 0.73 %, seat 12.73 %, a steep lift, a glitch now
        # and then. Today's law cycles 10-14 min through about 2.3 K; the pulses hold +-0.3 K, a little warm.
        for step in (1.0, 0.1):
            with self.subTest(step=step):
                stats = {}
                for pulse in (False, True):
                    rows = run_seat(ValveLaw(model=seat_model()), SeatValvePlant(glitch_every_s=600), minutes=60,
                                    step=step, warm_bias_k=0.15 if pulse else 0.0, **LIVE_SETTINGS,
                                    **{**PULSE, "pulse": pulse})
                    air = [a for t, a, _ in rows if t >= 900]
                    mean = sum(air) / len(air)
                    stats[pulse] = dict(
                        mean=mean, sd=math.sqrt(sum((a - mean) ** 2 for a in air) / len(air)),
                        span=max(air) - min(air), within=sum(abs(a - 22.0) <= 0.3 for a in air) / len(air),
                        below=sum(a < 22.0 for a in air) / len(air))
                old, new = stats[False], stats[True]
                self.assertGreater(old["sd"], 0.5, old)  # the cycle is there without pulses
                self.assertLess(new["sd"], 0.35, new)
                self.assertGreater(new["within"], 0.6, new)
                self.assertLess(new["span"], old["span"] / 2, (old, new))
                self.assertTrue(22.0 <= new["mean"] <= 22.35, new)  # aimed a little warm
                self.assertLess(new["below"], 0.25, new)


class PulseSupervisorTests(unittest.TestCase):
    # An instant valve (0 s/%): the pulses exactly as before the motor model (1.14.0-beta.19).
    CFG = {**CFG, "afterheat_valve_pulse_enabled": True, "afterheat_valve_motor_s_per_percent": 0}

    def setUp(self):
        self.sup = ValveSupervisor()
        self.model = CoilModel()
        self.t = 10_000.0
        self.holder = {"u": 13.5}
        fixed_pi(self.sup.law, self.holder)

    def step(self, cfg=None, link=None, **kw):
        self.t += 1.0
        link = online(self.sup) if link is None else link
        return self.sup.update(inputs(self.t, **kw), cfg or self.CFG, link, self.model)

    def test_status_and_the_model_see_the_equivalent_opening(self):
        self.assertIsNone(self.sup.status["afterheat_valve_pulse_active"])  # not driving: None
        self.assertIsNone(self.sup.status["afterheat_valve_equivalent_percent"])
        status = self.step(link=online())
        for _ in range(20):
            status = self.step()
        self.assertEqual(self.sup.state, "shelly")
        self.assertTrue(status["afterheat_valve_pulse_active"])
        self.assertEqual(status["afterheat_valve_pulse_duty"], 50.0)
        self.assertEqual((status["afterheat_valve_pulse_low_percent"], status["afterheat_valve_pulse_high_percent"]),
                         (11.0, 16.0))
        self.assertEqual(status["afterheat_valve_pulse_low_lowered"], 0)
        self.assertEqual(status["afterheat_valve_equivalent_percent"], 13.5)
        self.assertEqual(status["afterheat_valve_air_glitches"], 0)
        self.assertIn(status["afterheat_valve_command"], (11.0, 16.0))
        self.assertEqual(self.sup.model_percent(online(self.sup)), 13.5)  # not 11 or 16
        self.assertTrue(status["afterheat_valve_reason"].startswith("Korte varmestød: 16 % i 60 sek. hvert 2. minut"))
        # Off: the same keys, nothing about pulses.
        status = self.step(cfg=CFG)
        self.assertFalse(status["afterheat_valve_pulse_active"])
        self.assertIsNone(status["afterheat_valve_pulse_duty"])
        self.assertIsNone(status["afterheat_valve_pulse_low_lowered"])

    def test_new_pulse_settings_forget_a_lowered_low(self):
        self.step(link=online())
        self.step()
        self.sup.law.pulse_low_drop = 2
        self.step()
        self.assertEqual(self.sup.law.pulse_low_drop, 2)
        self.step(cfg={**self.CFG, "afterheat_valve_pulse_period_s": 90})
        self.assertEqual(self.sup.law.pulse_low_drop, 0)

    def test_settings(self):
        from afterheat_valve import ValveSettings
        s = ValveSettings.from_config(self.CFG)
        self.assertEqual(s.pulse_key, (True, 11, 16, 120))
        self.assertFalse(ValveSettings.from_config({**self.CFG, "afterheat_valve_pulse_high_percent": 12}).pulse)
        self.assertFalse(ValveSettings.from_config({**self.CFG, "afterheat_valve_pulse_enabled": "ja"}).pulse)
        self.assertFalse(ValveSettings.from_config(CFG).pulse)


if __name__ == "__main__":
    unittest.main()
