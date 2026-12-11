"""The valve motor's travel, short pulse periods and the owner's opening-point measurement (1.14.0-beta.19)."""
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

from afterheat_valve import (MOTOR_DEFAULT_S_PER_PERCENT, ValveLaw, ValveSettings, ValveSupervisor,  # noqa: E402
                             motor_step, pulse_area, pulse_delivered, pulse_minimums, pulse_on_time)
from afterheat_control import CoilModel  # noqa: E402
from controller_core import ControllerError, ControllerState  # noqa: E402
from test_afterheat_valve import CFG, PULSE, fixed_pi, inputs, looks, online  # noqa: E402
from valve_crack_test import (ABORTED, DONE, REFUSED, RUNNING, STEP_MAX_S, TOTAL_MAX_S, CrackTest,  # noqa: E402
                              fit_crack)

LOW, HIGH = 11.0, 16.0


def motor_area(results, spp, crack, start=LOW, dt=1.0):
    """The opening-seconds above ``crack`` the motor really gives for the openings sent, one per ``dt``."""
    m, prev, area = start, start, 0.0
    for r in results:
        m = motor_step(m, prev, dt, spp)
        area += max(0.0, m - crack) * dt
        prev = float(r["output_percent"])
    return area


class PeriodRangeTests(unittest.TestCase):
    def test_period_down_to_20_seconds(self):
        self.assertEqual(ValveSettings.from_config({"afterheat_valve_pulse_period_s": 20}).pulse_period_s, 20)
        self.assertEqual(ValveSettings.from_config({"afterheat_valve_pulse_period_s": 5}).pulse_period_s, 20)
        self.assertEqual(ValveSettings.from_config({"afterheat_valve_pulse_period_s": 900}).pulse_period_s, 300)
        with tempfile.TemporaryDirectory() as temp:
            state = ControllerState(Path(temp) / "controller.json")
            state.configure({"afterheat_valve_pulse_period_s": 20})
            self.assertEqual(state.data["afterheat_valve_pulse_period_s"], 20)
            with self.assertRaises(ControllerError) as caught:
                state.configure({"afterheat_valve_pulse_period_s": 19})
            self.assertIn("20..300", str(caught.exception))

    def test_twenty_second_pulses_keep_the_duty(self):
        law = fixed_pi(ValveLaw(), {"u": 13.5})
        results = looks(law, 1200, pulse_period_s=20)
        self.assertEqual([r["output_percent"] for r in results].count(16.0), 600)  # 10 s of every 20 s
        self.assertIn("i 10 sek. hvert 20. sekund", results[-1]["why"])


class MotorSettingsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.state = ControllerState(self.dir / "controller.json")

    def test_defaults_admin_only_and_labels(self):
        from controller_dashboard_server import API_ADMIN_ONLY_KEYS
        from webui_permissions import USER_CONFIG_KEYS
        keys = ("afterheat_valve_motor_s_per_percent", "afterheat_valve_crack_percent")
        self.assertEqual([self.state.data[k] for k in keys], [MOTOR_DEFAULT_S_PER_PERCENT, 0.0])
        for key in (*keys, "afterheat_valve_crack_test", "afterheat_model_relearn"):
            self.assertIn(key, ControllerState.ADVANCED_KEYS)
            self.assertIn(key, API_ADMIN_ONLY_KEYS)
            self.assertNotIn(key, USER_CONFIG_KEYS)
            self.assertIn(key, ControllerState.ADVANCED_LABELS)
        self.assertTrue(set(keys) <= ControllerState.VALVE_KEYS)
        s = ValveSettings.from_config(self.state.data)
        self.assertEqual((s.motor_s_per_percent, s.crack_percent), (0.3, 0.0))  # ~30 s for a full stroke

    def test_errors_in_plain_danish(self):
        cases = [
            ({"afterheat_valve_motor_s_per_percent": -0.1}, "Shelly: ventilens motor (sekunder pr. %) skal være 0..10"),
            ({"afterheat_valve_motor_s_per_percent": 11}, "Shelly: ventilens motor (sekunder pr. %) skal være 0..10"),
            ({"afterheat_valve_crack_percent": 10},
             "Shelly: punktet hvor vandet begynder at løbe skal være 0 (automatisk) eller mellem lukket og åben under "
             "varmestød"),
            ({"afterheat_valve_crack_percent": 16},
             "Shelly: punktet hvor vandet begynder at løbe skal være 0 (automatisk) eller mellem lukket og åben under "
             "varmestød"),
            ({"afterheat_valve_crack_test": "go"}, "Find ventilens åbningspunkt: skal være start eller stop"),
            ({"afterheat_model_relearn": "yes"}, "Lær forfra: skal være true"),
        ]
        for patch, text in cases:
            with self.subTest(patch=patch), self.assertRaises(ControllerError) as caught:
                self.state.configure(patch)
            self.assertEqual(str(caught.exception), text)
        self.assertIsNone(self.state.take_valve_crack_test())
        self.assertFalse(self.state.take_afterheat_relearn())

    def test_save_load_and_odd_values(self):
        self.state.configure({"afterheat_valve_motor_s_per_percent": 2.5, "afterheat_valve_crack_percent": 12.5})
        loaded = ControllerState(self.dir / "controller.json").data
        self.assertEqual((loaded["afterheat_valve_motor_s_per_percent"], loaded["afterheat_valve_crack_percent"]),
                         (2.5, 12.5))
        # New closed/open levels that leave the saved opening point outside: it goes back to automatic.
        self.state.configure({"afterheat_valve_pulse_low_percent": 13})
        self.assertEqual(self.state.data["afterheat_valve_crack_percent"], 0.0)
        path = self.dir / "edited.json"
        path.write_text(json.dumps({"afterheat_valve_motor_s_per_percent": 99, "afterheat_valve_crack_percent": 3}))
        data = ControllerState(path).data
        self.assertEqual((data["afterheat_valve_motor_s_per_percent"], data["afterheat_valve_crack_percent"]),
                         (10.0, 0.0))

    def test_crack_test_is_an_action_never_saved(self):
        self.state.configure({"afterheat_valve_crack_test": "start"})
        self.assertNotIn("afterheat_valve_crack_test", self.state.data)
        self.assertEqual(self.state.take_valve_crack_test(), "start")
        self.assertIsNone(self.state.take_valve_crack_test())  # once
        with self.assertRaises(ControllerError):  # a failing save hands nothing on
            self.state.configure({"afterheat_valve_crack_test": "stop", "afterheat_valve_pulse_period_s": 5})
        self.assertIsNone(self.state.take_valve_crack_test())
        saved = json.loads((self.dir / "controller.json").read_text())
        self.assertNotIn("afterheat_valve_crack_test", saved)


class MotorTrackTests(unittest.TestCase):
    def test_step_moves_at_its_speed(self):
        self.assertEqual(motor_step(11.0, 16.0, 3.0, 1.5), 13.0)
        self.assertEqual(motor_step(11.0, 16.0, 30.0, 1.5), 16.0)      # no overshoot
        self.assertEqual(motor_step(16.0, 11.0, 1.5, 1.5), 15.0)       # down the same way
        self.assertEqual(motor_step(11.0, 16.0, -5.0, 1.5), 11.0)      # a clock going back: no move
        self.assertEqual(motor_step(11.0, 16.0, 0.1, 0.0), 16.0)       # 0 s/%: instant
        self.assertEqual(motor_step(11.0, 90.0, 1e9, 1.5), 90.0)       # a long gap: got there

    def test_irregular_looks_give_the_same_position(self):
        a, b = ValveLaw(), ValveLaw()
        a.track_motor(0.0, 16.0, 2.0, position=11.0)
        b.track_motor(0.0, 16.0, 2.0, position=11.0)
        for t in (1.0, 2.0, 3.0, 4.0, 5.0, 6.0):
            a.track_motor(t, 16.0, 2.0)
        for t in (0.3, 2.9, 6.0):
            b.track_motor(t, 16.0, 2.0)
        self.assertAlmostEqual(a.motor_pos, 14.0)
        self.assertAlmostEqual(b.motor_pos, 14.0)

    def test_law_tracks_the_motor_and_reset_forgets_it(self):
        law = fixed_pi(ValveLaw(), {"u": 13.5})
        law.b = 11.0  # the opening in force when the Pi takes over: where the motor starts
        results = looks(law, 40, motor_s_per_percent=2.0, pulse_period_s=120)
        self.assertEqual(results[0]["motor_position_percent"], 11.0)
        highs = [i for i, r in enumerate(results) if r["output_percent"] == 16.0]
        self.assertTrue(highs)
        # 2 s/%: 1 % every 2 s towards 16.
        self.assertAlmostEqual(results[highs[0] + 4]["motor_position_percent"], 13.0, delta=0.51)
        law.reset(keep_motor=True)
        self.assertIsNotNone(law.motor_pos)
        law.reset()
        self.assertIsNone(law.motor_pos)


class CompensationTests(unittest.TestCase):
    def test_instant_valve_is_the_legacy_behaviour(self):
        for u in (11.2, 12.5, 13.5, 15.7):
            with self.subTest(u=u):
                plain = looks(fixed_pi(ValveLaw(), {"u": u}), 2400)
                instant = looks(fixed_pi(ValveLaw(), {"u": u}), 2400, motor_s_per_percent=0.0)
                self.assertEqual([r["output_percent"] for r in plain], [r["output_percent"] for r in instant])
                self.assertEqual([r["pulse_duty"] for r in plain], [r["pulse_duty"] for r in instant])
        self.assertEqual(pulse_on_time(37.0, 120.0, 11.0, 11.0, 16.0, 12.0, 0.0), 37.0)

    def test_on_time_matches_an_instant_valve(self):
        for spp in (0.5, 1.5, 3.0):
            for wanted in (3.0, 10.0, 40.0):
                with self.subTest(spp=spp, wanted=wanted):
                    on = pulse_on_time(wanted, 120.0, 11.0, 11.0, 16.0, 12.0, spp)
                    self.assertGreater(on, wanted)  # the motor needs longer for the same heat
                    self.assertAlmostEqual(pulse_delivered(on, 11.0, 11.0, 16.0, 12.0, spp), wanted, places=3)
        # The ramp down counts: a pulse that never reaches the opening point gives nothing.
        self.assertEqual(pulse_area(1.0, 11.0, 11.0, 16.0, 12.0, 1.5), 0.0)
        self.assertAlmostEqual(pulse_area(3.0, 11.0, 11.0, 16.0, 12.0, 1.5), 1.5 * 1.0 ** 2, places=6)
        # A valve still closing from before: that tail is not counted again.
        self.assertAlmostEqual(pulse_delivered(0.0, 15.0, 11.0, 16.0, 12.0, 1.5), 0.0)

    def test_closed_loop_heat_matches_the_duty(self):
        for period in (20, 60, 120):
            for u in (11.5, 12.5, 14.0):
                for spp in (1.5, 3.0):
                    with self.subTest(period=period, u=u, spp=spp):
                        law = fixed_pi(ValveLaw(), {"u": u})
                        results = looks(law, 3600, pulse_period_s=period, motor_s_per_percent=spp)
                        want = (u - LOW) / (HIGH - LOW) * (HIGH - 12.0) * len(results)
                        self.assertAlmostEqual(motor_area(results, spp, 12.0) / want, 1.0, delta=0.03)

    def test_short_periods_give_small_pulses(self):
        law = fixed_pi(ValveLaw(), {"u": 11.5})  # 10 %
        results = looks(law, 1200, pulse_period_s=20, motor_s_per_percent=1.5)
        ons = [r["pulse_on_s"] for r in results if r.get("pulse_on_s")]
        self.assertTrue(ons)
        self.assertLess(max(ons), 10.0)  # never a long burst
        self.assertEqual(results[-1]["pulse_crack_percent"], 12.0)  # automatic: closed + 1

    def test_the_hot_rule_still_cuts_the_pulse(self):
        holder = {"u": 15.0}
        law = ValveLaw()
        fixed_pi(law, holder)
        inner = law._law

        def hot_law(**kw):
            result = inner(**kw)
            law.hot = holder.get("hot", False)
            return result
        law._law = hot_law
        looks(law, 125, motor_s_per_percent=1.5)  # a new period with a long pulse has begun
        self.assertEqual(law.b, 16.0)
        holder["hot"] = True
        results = looks(law, 300, start=125, motor_s_per_percent=1.5)
        self.assertTrue(all(r["output_percent"] == 11.0 for r in results))
        self.assertLessEqual(law.p_acc, 0.0)  # nothing owed to the next period
        self.assertTrue(results[0]["why"].startswith("Luften er for varm"))


# ------------------------------------------------------- short periods (1.14.0-beta.19 review)
class PulseMinimumTests(unittest.TestCase):
    def test_minimums_scale_with_the_period(self):
        self.assertEqual(pulse_minimums(120), (5.0, 10.0))
        self.assertEqual(pulse_minimums(300), (5.0, 10.0))
        self.assertEqual(pulse_minimums(60), (2.5, 5.0))
        self.assertEqual(pulse_minimums(20), (2.0, 2.0))  # never under one look of the controller loop

    def test_twenty_seconds_over_half_duty_is_not_continuous(self):
        # Before: a 10 s minimum pause turned every duty over 50 % into continuous `high` at 20 s.
        for u, share in ((13.5, 0.5), (14.0, 0.6), (15.0, 0.8)):
            with self.subTest(u=u):
                results = looks(fixed_pi(ValveLaw(), {"u": u}), 1200, pulse_period_s=20)
                outs = [r["output_percent"] for r in results]
                self.assertAlmostEqual(outs.count(16.0) / len(outs), share, delta=0.02)
                self.assertIn(11.0, outs[-20:])  # it still closes in every period

    def test_coarse_looks_keep_the_duty(self):
        # The controller looks about every 2 s: a 5 s pulse is really 6 s; the carry takes the difference,
        # with an instant valve too.
        for u in (11.75, 12.25, 13.1):
            for spp in (0.0, 0.3):
                with self.subTest(u=u, spp=spp):
                    results = looks(fixed_pi(ValveLaw(), {"u": u}), 2400, pulse_period_s=20, every=2.0,
                                    motor_s_per_percent=spp)
                    share = [r["output_percent"] for r in results].count(16.0) / len(results)
                    self.assertAlmostEqual(share, (u - LOW) / (HIGH - LOW), delta=0.025)


# ---------------------------------------------------- the opening-point measurement
def coil_run(test, *, crack=12.5, gain=0.8, tau=40.0, dead=10, base=20.5, spp=0.3, noise=0.0, target=22.0,
             limit=4000, drift_k_per_min=0.0, inlet=None):
    """A synthetic coil with a known opening point and gain: the air follows gain * max(0, motor - crack)
    with a dead time and a first-order lag; the motor runs at ``spp`` s/%. ``drift_k_per_min``: the air
    before the coil drifts (the air after it follows); ``inlet``: the air before the coil is reported
    (at this level plus the drift, in 0.1 K steps), else None."""
    import random
    rnd = random.Random(1)
    m, x, hist, clock = LOW, 0.0, [], 0.0
    while test.running and clock < limit:
        hist.append(max(0.0, m - crack))
        u = hist[-1 - dead] if len(hist) > dead else 0.0
        x += (gain * u - x) * (1 - math.exp(-1.0 / tau))
        drift = drift_k_per_min * clock / 60.0
        air_in = None if inlet is None else round(inlet + drift, 1)
        cmd = test.step(clock, clock, base + drift + x + rnd.gauss(0.0, noise), target, air_in=air_in)
        clock += 1.0
        m = motor_step(m, cmd, 1.0, spp)
    return clock


class CrackTestSequenceTests(unittest.TestCase):
    def test_finds_the_opening_point_and_the_gain(self):
        test = CrackTest()
        test.start(0.0, 0.0, LOW, HIGH, dead_s=10.0, tau_s=40.0)
        self.assertEqual(test.view()["step"], "Forbereder: venter på rolig luft ved 11 %")
        clock = coil_run(test)
        self.assertEqual(test.status, DONE)
        self.assertLess(clock, TOTAL_MAX_S)
        self.assertEqual([r["percent"] for r in test.results], [12.0, 13.0, 14.0, 15.0, 16.0])
        self.assertTrue(all(70 <= r["held_s"] <= STEP_MAX_S for r in test.results))  # dead 10 + the 60 s window
        s = test.suggestion
        self.assertAlmostEqual(s["crack_percent"], 12.5, delta=0.3)
        self.assertAlmostEqual(s["gain_k_per_percent"], 0.8, delta=0.15)
        # 3.5 K would need ~17 %, but `high` never goes beyond the highest opening measured (16 %).
        self.assertEqual((s["pulse_low_percent"], s["pulse_high_percent"]), (11, 16))
        self.assertEqual(s["confidence"], "high")
        self.assertIn("Vandet begynder at løbe ved ca. 12,", s["text"])
        self.assertIn("lukket 11 %, åben 16 %", s["text"])

    def test_a_slow_coil_is_waited_for(self):
        # The coil model's prior dynamics (dead 60 s, lag 110 s): a step is judged only after its dead time,
        # and its end value is taken from the line, so no rise shows up a step late.
        for noise in (0.0, 0.03):
            with self.subTest(noise=noise):
                test = CrackTest()
                test.start(0.0, 0.0, LOW, HIGH)  # no model values: the prior
                self.assertEqual((test.dead_s, test.tau_s), (60.0, 110.0))
                clock = coil_run(test, tau=110.0, dead=60, noise=noise)
                self.assertEqual(test.status, DONE)
                self.assertLess(clock, TOTAL_MAX_S)
                self.assertEqual(len(test.results), 5)
                self.assertTrue(all(r["held_s"] >= 170 for r in test.results))
                self.assertAlmostEqual(test.results[1]["rise_k"], 0.4, delta=0.1)  # 13 %: half a % above the point
                s = test.suggestion
                self.assertAlmostEqual(s["crack_percent"], 12.5, delta=0.3)
                self.assertAlmostEqual(s["gain_k_per_percent"], 0.8, delta=0.15)
                self.assertLessEqual(s["pulse_high_percent"], 16)

    def test_a_hard_warm_stop_after_a_clear_rise_keeps_the_result(self):
        # 2026-12-11: 12 % silent, 13 % +1.8 K, then the supervisor's hard warm stop threw the result away.
        test = CrackTest()
        test.start(0.0, 0.0, 11.0, 16.0)
        test.results = [{"percent": 12.0, "rise_k": -0.1, "return_k": 0.4, "settled": True, "full": True},
                        {"percent": 13.0, "rise_k": 1.76, "return_k": 0.7, "settled": False, "full": True}]
        self.assertTrue(test.end_hot("Luften blev for varm", 100.0))
        self.assertEqual(test.status, DONE)
        self.assertTrue(test.suggestion["text"].startswith("Luften blev for varm til flere trin."))
        self.assertAlmostEqual(test.suggestion["crack_percent"], 12.0, delta=0.6)
        # Without a clear rise yet it is an abort, as before.
        test = CrackTest()
        test.start(0.0, 0.0, 11.0, 16.0)
        test.results = [{"percent": 12.0, "rise_k": 0.1, "settled": True, "full": True}]
        self.assertFalse(test.end_hot("Luften blev for varm", 100.0))
        self.assertEqual((test.status, test.reason), (ABORTED, "Luften blev for varm"))

    def test_model_dynamics_are_used_and_kept_in_range(self):
        test = CrackTest()
        test.start(0.0, 0.0, LOW, HIGH, dead_s=24.0, tau_s=39.0)
        self.assertEqual((test.dead_s, test.tau_s), (24.0, 39.0))
        self.assertEqual(test.step_min_s, 84.0)  # dead + the slope window (longer than the lag)
        test.start(0.0, 0.0, LOW, HIGH, dead_s=500.0, tau_s=float("nan"))
        self.assertEqual((test.dead_s, test.tau_s), (120.0, 110.0))
        self.assertLessEqual(test.step_max_s, STEP_MAX_S)

    def test_a_drifting_inlet_cancels(self):
        # The air before the coil drifts up 0.02 K/min (in 0.1 K steps): measured against it, silent steps
        # stay silent and the point holds; without the inlet the drift would show as rise.
        test = CrackTest()
        test.start(0.0, 0.0, LOW, HIGH)
        coil_run(test, tau=110.0, dead=60, drift_k_per_min=0.02, inlet=19.0)
        s = test.suggestion
        self.assertAlmostEqual(test.results[0]["rise_k"], 0.0, delta=0.1)
        self.assertAlmostEqual(s["crack_percent"], 12.5, delta=0.3)
        self.assertAlmostEqual(s["gain_k_per_percent"], 0.8, delta=0.15)
        self.assertAlmostEqual(test.results[0]["air_c"], 20.5 + 0.02 * 290 / 60, delta=0.3)  # the air, not the difference

    def test_steps_end_at_a_clear_rise_or_too_warm_air(self):
        test = CrackTest()
        test.start(0.0, 0.0, LOW, 30.0)
        coil_run(test, gain=2.0, target=30.0)  # 4 K above the baseline at 14.5 %: no need to go on to 30 %
        self.assertEqual(test.status, DONE)
        self.assertLessEqual(len(test.results), 5)
        self.assertAlmostEqual(test.suggestion["crack_percent"], 12.5, delta=0.3)
        self.assertLessEqual(test.suggestion["pulse_high_percent"], 15)
        test = CrackTest()
        test.start(0.0, 0.0, LOW, 30.0)
        coil_run(test, gain=2.0, target=21.5)  # 2 K above the target ends the steps, with a result
        self.assertEqual(test.status, DONE)
        self.assertTrue(test.suggestion["text"].startswith("Luften blev for varm til flere trin."))
        self.assertIsNotNone(test.suggestion["crack_percent"])

    def test_the_live_like_seat_valve(self):
        # The coil fitted to the live valve (play, a sticking seat at ~13.5 %, a steep first %): the air gets
        # too warm at 15 %; that short step shows water but never sets the gain, and `high` stays measured.
        from afterheat_sim import SeatValvePlant
        plant = SeatValvePlant(speed=1 / 0.3, start=LOW)
        for _ in range(900):
            plant.step(LOW)
        test, clock, cmd = CrackTest(), 0.0, LOW
        test.start(0.0, 0.0, LOW, HIGH)
        while test.running:
            cmd = test.step(clock, clock, plant.step(cmd), 22.0)
            clock += 1.0
        s = test.suggestion
        self.assertTrue(13.0 <= s["crack_percent"] <= 14.0, s)
        # `high`: never beyond the highest opening measured (14 %: there the air got too warm already)
        self.assertEqual((s["pulse_low_percent"], s["pulse_high_percent"]), (12, 14))
        self.assertEqual(s["confidence"], "medium")

    def test_noise_still_gives_the_point(self):
        test = CrackTest()
        test.start(0.0, 0.0, LOW, HIGH)
        coil_run(test, noise=0.03)
        self.assertEqual(test.status, DONE)
        self.assertAlmostEqual(test.suggestion["crack_percent"], 12.5, delta=0.4)

    def test_waits_for_steady_air_at_most_five_minutes(self):
        test = CrackTest()
        test.start(0.0, 0.0, LOW, HIGH)
        for t in range(299):
            self.assertEqual(test.step(float(t), float(t), 21.0 + 0.002 * t), LOW)  # 0.12 K/min: not steady
        self.assertEqual(test.step(300.0, 300.0, 21.6), LOW + 1)  # five minutes: on anyway, to the first step
        self.assertFalse(test.settled)
        self.assertEqual(test.view()["step"], "Trin 1 af 5: 12 % · venter på at luften falder til ro")

    def test_fit_cases(self):
        rows = lambda pairs: [{"percent": p, "rise_k": r, "settled": True} for p, r in pairs]  # noqa: E731
        s = fit_crack(rows([(12, 0.0), (13, 0.4), (14, 1.2), (15, 2.0), (16, 2.8)]), LOW, HIGH)
        self.assertEqual((s["crack_percent"], s["gain_k_per_percent"]), (12.5, 0.8))
        # Nothing rose: no opening point, a plain hint.
        s = fit_crack(rows([(12, 0.0), (13, 0.1), (14, 0.2), (15, 0.1), (16, 0.2)]), LOW, HIGH)
        self.assertIsNone(s["crack_percent"])
        self.assertIn("Vandet begyndte ikke at løbe op til 16 %", s["text"])
        # Water at the first step already: the point lies lower, low confidence and a hint.
        s = fit_crack(rows([(12, 1.0), (13, 2.0)]), LOW, HIGH)
        self.assertEqual(s["confidence"], "low")
        self.assertGreaterEqual(s["crack_percent"], LOW)
        self.assertIn("lavere", s["text"])
        # One rising step only (the next too warm): the line through the last silent one.
        s = fit_crack(rows([(12, 0.0), (13, 0.0), (14, 3.0)]), LOW, HIGH)
        self.assertEqual(s["confidence"], "medium")
        self.assertEqual(s["crack_percent"], 13.0)
        self.assertEqual(s["pulse_high_percent"], 14)  # the first step giving about 3-4 K
        # A steep first step after a flat one is kept between the two (never below the silent step).
        s = fit_crack(rows([(12, 0.0), (13, 0.5), (14, 4.5)]), LOW, HIGH)
        self.assertGreaterEqual(s["crack_percent"], 12.0)
        self.assertLessEqual(s["crack_percent"], 13.0)
        # The suggested pair always passes the settings' own rules.
        for pairs in ([(12, 0.0), (13, 0.4), (14, 1.2)], [(2, 0.0), (3, 5.0)], [(38, 0.0), (39, 0.5), (40, 0.9)]):
            s = fit_crack(rows(pairs), pairs[0][0] - 1, pairs[-1][0])
            with self.subTest(pairs=pairs):
                self.assertGreaterEqual(s["pulse_high_percent"], s["pulse_low_percent"] + 2)
                self.assertTrue(1 <= s["pulse_low_percent"] <= 30 and 2 <= s["pulse_high_percent"] <= 40)
                self.assertTrue(s["pulse_low_percent"] <= s["crack_percent"] < s["pulse_high_percent"])

    def test_time_limit_and_missing_sensor(self):
        test = CrackTest()
        test.start(0.0, 0.0, LOW, HIGH)
        self.assertIsNone(test.check(10.0, True))
        self.assertIsNone(test.check(25.0, False))
        self.assertEqual(test.check(31.0, False), "Egen føler efter fladen svarer ikke")
        self.assertEqual(test.check(TOTAL_MAX_S + 1, True), "Målingen tog for lang tid")

    def test_many_steps_end_before_the_half_hour(self):
        test = CrackTest()
        test.start(0.0, 0.0, 5.0, 40.0)
        clock = 0.0
        while test.running:  # air that never settles: every step is held as long as allowed
            test.step(clock, clock, 25.0 - 0.004 * clock)
            clock += 1.0
        self.assertEqual(test.status, DONE)
        self.assertLessEqual(clock, TOTAL_MAX_S)
        self.assertEqual(len(test.results), int((TOTAL_MAX_S - 300.0) // STEP_MAX_S))
        self.assertTrue(test.suggestion["text"].startswith("Tiden slap op før alle trin."))


CRACK_CFG = {**CFG, "afterheat_valve_motor_s_per_percent": 0.3}


class SupervisorCrackTestTests(unittest.TestCase):
    def setUp(self):
        self.sup = ValveSupervisor()
        self.model = CoilModel()
        self.t = 10_000.0

    def step(self, cfg=None, link=None, crack_test=None, **kw):
        self.t += 1.0
        link = online(self.sup) if link is None else link
        kw = {"air_source": "onewire", **kw}
        return self.sup.update(inputs(self.t, **kw), cfg or CRACK_CFG, link, self.model, crack_test=crack_test)

    def drive(self):
        self.step(link=online())
        for _ in range(10):
            self.step()
        self.assertEqual(self.sup.state, "shelly")

    def test_start_conditions(self):
        status = self.step(link=online(), crack_test="start")  # starting, not yet driving
        self.assertEqual(status["afterheat_valve_crack_test"]["status"], REFUSED)
        self.drive()
        cases = [
            (dict(air_source="hac1"), "egen føler"),
            (dict(t2ah=23.5, t2ah_raw=23.5), "for varm"),
            (dict(frost_sensor=11.0), "frostføleren"),
            (dict(frost_lock=True, frost_floor=18.0, before_heater=5.0), "varmefladen er kold"),
            (dict(unit_frost=True), "anlæggets frostsikring"),
            (dict(fan_supply=0.0), "kører ikke"),
            (dict(mode="native"), "Pi'en styrer"),
            (dict(outdoor=16.0), "sommerlås"),
            (dict(cfg={**CRACK_CFG, "afterheat_valve_pulse_high_percent": 22, "afterheat_valve_max_percent": 20}),
             "højeste tilladte"),
        ]
        for kw, words in cases:
            with self.subTest(kw=kw):
                sup = ValveSupervisor()
                self.sup = sup
                kw = dict(kw)
                cfg = kw.pop("cfg", None)
                self.drive()
                status = self.step(crack_test="start", cfg=cfg, **kw)
                view = status["afterheat_valve_crack_test"]
                self.assertEqual(view["status"], REFUSED, view)
                self.assertIn(words.lower(), view["reason"].lower())
                self.assertFalse(sup.crack_test.running)

    def test_runs_aside_from_the_law_and_resumes_bumplessly(self):
        self.drive()
        before = self.sup.law.u
        status = self.step(crack_test="start")
        self.assertEqual(status["afterheat_valve_crack_test"]["status"], RUNNING)
        self.assertEqual(status["afterheat_valve_command"], 11.0)  # holds `low` first
        self.assertFalse(self.sup.law.started)  # the law stands aside
        self.assertIn("Finder ventilens åbningspunkt", status["afterheat_valve_reason"])
        self.assertIsNotNone(status["afterheat_valve_motor_position_percent"])
        status = self.step(crack_test="stop")
        view = status["afterheat_valve_crack_test"]
        self.assertEqual((view["status"], view["reason"]), (ABORTED, "Stoppet"))
        self.assertEqual(self.sup.law.start_source, "resume")
        self.assertAlmostEqual(self.sup.law.u, before, delta=0.05)

    def test_abort_reasons(self):
        cases = [
            (dict(t2ah=24.6, t2ah_raw=24.6), "Luften blev for varm"),
            (dict(frost_sensor=11.0), "Frostføleren blev kølig"),
            (dict(cool_boost=True), "Køl: HAC1 lukker ventilen"),
            (dict(mode="native"), "HAC1 styrer ventilen (valgt)"),
            (dict(outdoor=16.0), "Sommerlås: ventilen må ikke åbne mere"),
        ]
        for kw, reason in cases:
            with self.subTest(kw=kw):
                self.sup = ValveSupervisor()
                self.drive()
                self.step(crack_test="start")
                status = self.step(**kw)
                view = status["afterheat_valve_crack_test"]
                self.assertEqual((view["status"], view["reason"]), (ABORTED, reason))
                self.assertFalse(self.sup.crack_test.running)
        # The own sensor away for more than 20 s.
        self.sup = ValveSupervisor()
        self.drive()
        self.step(crack_test="start")
        for _ in range(25):
            status = self.step(air_source="hac1")
        self.assertEqual(status["afterheat_valve_crack_test"]["reason"], "Egen føler efter fladen svarer ikke")
        # The fan changes speed (the gain holds for one fan speed); a small wobble does not stop it.
        self.sup = ValveSupervisor()
        self.drive()
        self.step(crack_test="start", fan_supply=36.0)
        status = self.step(fan_supply=39.0)
        self.assertEqual(status["afterheat_valve_crack_test"]["status"], RUNNING)
        status = self.step(fan_supply=45.0)
        self.assertEqual(status["afterheat_valve_crack_test"]["reason"], "Ventilatoren skiftede hastighed")
        # New pulse levels while it runs.
        self.sup = ValveSupervisor()
        self.drive()
        self.step(crack_test="start")
        status = self.step(cfg={**CRACK_CFG, "afterheat_valve_pulse_high_percent": 18})
        self.assertEqual(status["afterheat_valve_crack_test"]["reason"], "Indstillingerne blev ændret")
        # Half an hour at most.
        self.sup = ValveSupervisor()
        self.drive()
        self.step(crack_test="start")
        self.t += TOTAL_MAX_S
        status = self.step()
        self.assertEqual(status["afterheat_valve_crack_test"]["reason"], "Målingen tog for lang tid")

    def test_runs_under_the_frost_lock_while_the_coil_is_warm(self):
        # 1.14.0-beta.24: the frost lock is on all winter (outdoor/attic cold); before, the measurement was
        # refused all winter. A warm coil (air in and water side) and a warm frost sensor allow it.
        frost = dict(frost_lock=True, frost_floor=18.0)
        self.drive()
        status = self.step(crack_test="start", **frost)
        view = status["afterheat_valve_crack_test"]
        self.assertEqual(view["status"], RUNNING, view)
        self.assertGreaterEqual(status["afterheat_valve_command"], 11.0)  # never under `low`
        for _ in range(30):
            status = self.step(**frost)
            self.assertGreaterEqual(status["afterheat_valve_command"], 11.0)
        self.assertTrue(self.sup.crack_test.running)
        # It stops at once on a cold coil, a cool frost sensor, cold air near the frost floor or the unit's own
        # frost reduction.
        cases = [
            (dict(before_heater=5.0), "Frostsikring: varmefladen blev for kold"),
            (dict(frost_sensor=11.0), "Frostføleren blev kølig"),
            (dict(t2ah=13.5, t2ah_raw=13.5, before_heater=17.0), "Frostsikring: luften efter fladen blev for kold"),
            (dict(unit_frost=True), "Anlæggets frostsikring skruer ned for tilluften: så passer målingen ikke"),
        ]
        for kw, reason in cases:
            with self.subTest(kw=kw):
                self.sup = ValveSupervisor()
                self.drive()
                self.step(crack_test="start", **frost)
                self.assertTrue(self.sup.crack_test.running)
                status = self.step(**{**frost, **kw})
                view = status["afterheat_valve_crack_test"]
                self.assertEqual((view["status"], view["reason"]), (ABORTED, reason))
                self.assertFalse(self.sup.crack_test.running)
        # Without the frost lock the unit's frost reduction stops it too (the air is reduced).
        self.sup = ValveSupervisor()
        self.drive()
        self.step(crack_test="start")
        status = self.step(unit_frost=True)
        self.assertEqual(status["afterheat_valve_crack_test"]["status"], ABORTED)
        # Air already close to the frost floor: not started.
        self.sup = ValveSupervisor()
        self.drive()
        status = self.step(crack_test="start", t2ah=13.9, t2ah_raw=13.9, before_heater=17.0, **frost)
        self.assertEqual(status["afterheat_valve_crack_test"]["status"], REFUSED)
        self.assertIn("for kold", status["afterheat_valve_crack_test"]["reason"])
        # Winter air just behind the exchanger (about 18-19 °C with the valve closed) must not stop it
        # (1.14.0-beta.26: the old floor + 1 K rule stopped every winter measurement).
        self.sup = ValveSupervisor()
        self.drive()
        self.step(crack_test="start", **frost)
        for _ in range(10):
            status = self.step(t2ah=18.6, t2ah_raw=18.6, before_heater=17.0, **frost)
        self.assertTrue(self.sup.crack_test.running, status["afterheat_valve_crack_test"])

    def test_no_reopening_after_a_warm_abort(self):
        self.drive()
        self.sup.law.u = 15.0  # the law had the valve fairly open before
        self.step(crack_test="start")
        status = self.step(t2ah=24.6, t2ah_raw=24.6)  # the air got too warm: stopped
        self.assertEqual(status["afterheat_valve_crack_test"]["reason"], "Luften blev for varm")
        for _ in range(3):
            status = self.step(t2ah=24.6, t2ah_raw=24.6)
            self.assertLessEqual(status["afterheat_valve_command"], 11.0)
        # A warm day (summer lock) mid-measurement: no reopening to the old opening either.
        self.sup = ValveSupervisor()
        self.drive()
        self.sup.law.u = 15.0
        self.step(crack_test="start")
        status = self.step(outdoor=16.0)
        self.assertEqual(status["afterheat_valve_crack_test"]["status"], ABORTED)
        for _ in range(3):
            status = self.step(outdoor=16.0)
            self.assertLessEqual(status["afterheat_valve_command"], 11.0)

    def test_full_run_through_the_supervisor(self):
        self.drive()
        self.step(crack_test="start")
        m, x, hist, sent = LOW, 0.0, [], []
        for _ in range(int(TOTAL_MAX_S)):
            hist.append(max(0.0, m - 12.5))
            x += (0.8 * (hist[-11] if len(hist) > 10 else 0.0) - x) * (1 - math.exp(-1.0 / 40.0))
            air = 20.5 + x
            status = self.step(t2ah=air, t2ah_raw=air)
            if not self.sup.crack_test.running:
                break
            sent.append(float(status["afterheat_valve_command"]))
            m = motor_step(m, sent[-1], 1.0, 0.3)
        view = status["afterheat_valve_crack_test"]
        self.assertEqual(view["status"], DONE, view)
        self.assertEqual(sorted(set(sent)), [11.0, 12.0, 13.0, 14.0, 15.0, 16.0])  # continuous steps, no pulses
        self.assertAlmostEqual(view["suggestion"]["crack_percent"], 12.5, delta=0.3)
        self.assertIsNotNone(view["suggestion"]["gain_k_per_percent"])
        status = self.step()
        self.assertTrue(self.sup.law.started)  # the law drives again
        self.assertEqual(self.sup.law.start_source, "resume")


if __name__ == "__main__":
    unittest.main()
