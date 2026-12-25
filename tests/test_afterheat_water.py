"""The coil's water side (1.14.0-beta.20): the supply as the law's disturbance feed-forward, its fallbacks,
the return water in the opening-point measurement and the seat-leak note, the own sensor without the
glitch filter, and the district-heating unit's values from Home Assistant."""
import math
import sys
import unittest
from collections import deque
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "tests")]

from afterheat_control import WATER_LIFT_REF, CoilModel, interp  # noqa: E402
from afterheat_valve import SEAT_LEAK_AFTER_S, UPDATE_S, ValveLaw, ValveSettings, ValveSupervisor  # noqa: E402
from afterheat_water import DISTRICT_FRESH_S, HOLD_S, LOSS_MIN_S, WaterSide  # noqa: E402
from test_afterheat_valve import CFG, PULSE, fixed_pi, inputs, looks, online  # noqa: E402
from valve_crack_test import DONE, CrackTest, fit_crack  # noqa: E402

LOW, HIGH = 11.0, 16.0


# ------------------------------------------------------------------ WaterSide
class WaterSideTests(unittest.TestCase):
    def test_coil_sensor_first(self):
        w = WaterSide()
        self.assertEqual(w.update(0.0, 46.0, 30.0), (46.0, "coil"))
        self.assertEqual(w.status["afterheat_water_delta_k"], 16.0)
        self.assertEqual(w.status["afterheat_water_source"], "coil")

    def test_a_missing_reading_holds_the_last_for_a_while_then_nothing(self):
        w = WaterSide()
        w.update(0.0, 46.0)
        self.assertEqual(w.update(HOLD_S - 1, None), (46.0, "held"))
        self.assertEqual(w.update(HOLD_S + 1, None), (None, None))
        self.assertIsNone(w.status["afterheat_water_used_c"])

    def test_implausible_readings_count_as_missing(self):
        w = WaterSide()
        for bad in (float("nan"), -127.0, 150.0, True, "46"):
            with self.subTest(bad=bad):
                self.assertEqual(w.update(0.0, bad), (None, None))

    def test_district_less_the_learnt_loss_when_the_coil_sensor_is_missing(self):
        w = WaterSide()
        t = 0.0
        while t <= LOSS_MIN_S + 30:
            w.update(t, 46.5, 21.0, district_supply=50.0, district_wanted=52.0)
            t += 10.0
        self.assertAlmostEqual(w.status["afterheat_heating_supply_loss_k"], 3.5, places=1)
        self.assertEqual(w.status["afterheat_heating_supply_wanted_c"], 52.0)
        value, source = w.update(t, None, district_supply=44.0)
        self.assertEqual(source, "district")
        self.assertAlmostEqual(value, 40.5, places=1)  # a supply step the coil sensor would have shown

    def test_district_is_not_used_before_the_loss_is_learnt_nor_when_absent(self):
        w = WaterSide()
        w.update(0.0, 46.0, district_supply=50.0)
        self.assertEqual(w.update(10.0, None, district_supply=50.0), (46.0, "held"))
        self.assertIsNone(w.status["afterheat_heating_supply_loss_k"])
        quiet = WaterSide()
        self.assertEqual(quiet.update(0.0, None), (None, None))
        self.assertEqual(quiet.status["afterheat_heating_supply_c"], None)

    def test_a_wrong_entity_is_never_learnt(self):
        w = WaterSide()
        for i in range(200):
            w.update(i * 10.0, 46.0, district_supply=70.0)  # the primary side, 24 K over: not the same water
        self.assertIsNone(w.loss)
        self.assertEqual(w.update(2000.0, None, district_supply=70.0), (46.0, "held"))


# ------------------------------------------------------------- feed-forward
class CoilPlant:
    """The air after the coil as the model says (perfect model): air in + (water - air in)/ref x lift(opening
    after the dead time), with the model's lags."""

    def __init__(self, model, water=48.0, air_in=18.0, start=14.0):
        self.model, self.water, self.air_in = model, water, air_in
        self.hist = deque([start] * int(model.dead + 1))
        self.air = self.steady(start)

    def steady(self, opening):
        return self.air_in + (self.water - self.air_in) / WATER_LIFT_REF * interp(self.model.lift, opening / 10.0)

    def step(self, opening, dt=1.0):
        self.hist.append(opening)
        delayed = self.hist.popleft()
        goal = self.steady(delayed)
        tau = self.model.tau_up if goal > self.air else self.model.tau_down
        self.air += (goal - self.air) * (1 - math.exp(-dt / tau))
        return self.air


def supply_step_run(feed_forward: bool):
    model = CoilModel()
    model.fan_exp = 0.0
    plant = CoilPlant(model)
    law = ValveLaw(model=model)
    rows, sent = [], 14.0
    for t in range(3600):
        if t == 2400:
            plant.water = 40.0  # the district heating lowers its supply 8 K
        water = plant.water if feed_forward else 48.0
        result = law.update(now=1000.0 + t, air=plant.air, output=sent, target=22.0, fan=36.0, water=water,
                            air_in=plant.air_in, coil_warm=True)
        sent = float(result["output_percent"])
        plant.step(sent)
        rows.append((t, plant.air, law.u))
    return rows


def pulse_run(dead_leg: bool) -> dict[str, float]:
    """20 s pulses on the plant for 2 h; ``dead_leg``: the coil supply sensor cools in the still pipe
    whenever the valve is below its opening point (12 %) and warms fast while water flows."""
    model = CoilModel()
    model.fan_exp = 0.0
    plant = CoilPlant(model, water=48.0, start=12.0)
    law = ValveLaw(model=model)
    sent, reading, us, duties = 12.0, 48.0, [], []
    for t in range(7200):
        if dead_leg:
            goal, tau = (48.0, 8.0) if sent > 12.0 else (24.0, 90.0)
            reading += (goal - reading) * (1 - math.exp(-1 / tau))
        result = law.update(now=1000.0 + t, air=plant.air, output=sent, target=22.0, fan=36.0, water=reading,
                            air_in=plant.air_in, coil_warm=True, pulse=True, pulse_low=11, pulse_high=16,
                            pulse_period_s=20, water_source="coil")
        sent = float(result["output_percent"])
        plant.step(sent)
        if t >= 3600:
            us.append(law.u)
            duties.append(result.get("pulse_duty") or 0.0)
    return {"mean_u": sum(us) / len(us), "max_duty": max(duties), "air": plant.air,
            "travel": sum(abs(b - a) for a, b in zip(us, us[1:]))}


class FeedForwardTests(unittest.TestCase):
    def test_a_supply_step_opens_before_the_air_falls(self):
        ff, plain = supply_step_run(True), supply_step_run(False)
        before = ff[2399]
        self.assertAlmostEqual(before[1], 22.25, delta=0.15)  # settled near the target (+ the warm bias)
        # 20 s after the step the air has hardly moved, but the law has opened on the new supply (the
        # same air at 40 °C needs ~1.5 % more here; the supply is smoothed over WATER_FF_TAU_S), the one
        # without the feed-forward not.
        self.assertLess(abs(ff[2420][1] - before[1]), 0.12)
        self.assertGreater(ff[2420][2] - before[2], 0.6)
        self.assertGreater(ff[2460][2] - before[2], 1.3)
        self.assertLess(abs(plain[2420][2] - plain[2399][2]), 0.05)
        # The dip is much smaller, and the air comes back.
        dip_ff = before[1] - min(r[1] for r in ff[2400:])
        dip_plain = plain[2399][1] - min(r[1] for r in plain[2400:])
        self.assertLess(dip_ff, 0.55 * dip_plain)
        self.assertLess(abs(ff[-1][1] - before[1]), 0.15)

    def test_a_cooling_pipe_while_closed_is_no_disturbance(self):
        # Review of beta.20: the coil's own supply sensor cools in the still pipe whenever the valve is
        # below the opening point (also the closed part of each 20 s pulse). Only readings from flowing
        # water count, so the opening does not chase its own pipe temperature.
        steady = pulse_run(dead_leg=False)
        cooling = pulse_run(dead_leg=True)
        self.assertAlmostEqual(cooling["mean_u"], steady["mean_u"], delta=0.1)
        self.assertLessEqual(cooling["max_duty"], steady["max_duty"] + 1.0)
        self.assertLess(cooling["travel"], 2.5 * steady["travel"])  # (taking every reading: ~18 x)
        self.assertAlmostEqual(cooling["air"], steady["air"], delta=0.1)

    def test_the_held_supply_while_closed_and_a_single_odd_reading(self):
        law = ValveLaw(model=CoilModel())
        law.flowing = True
        self.assertEqual(law._water(0.0, 48.0, "coil"), (48.0, False))  # a fresh start: no feed-forward
        law.flowing = False
        self.assertEqual(law._water(4.0, 30.0, "coil"), (48.0, False))  # still water: held
        law.flowing = True
        value, act = law._water(8.0, 85.0, "coil")  # one odd look moves it at most 0.8 K
        self.assertTrue(act)
        self.assertAlmostEqual(value, 48.8)
        # A new source starts afresh without the feed-forward; a missing supply is none at all.
        self.assertEqual(law._water(12.0, 44.0, "district"), (44.0, False))
        self.assertEqual(law._water(16.0, None, "district"), (None, False))

    def test_a_change_of_source_is_no_disturbance(self):
        model = CoilModel()
        law = ValveLaw(model=model)
        sent = 14.0
        for i in range(600):
            source = "coil" if i < 500 else "district"
            water = 48.0 if i < 500 else 44.0
            result = law.update(now=1000.0 + i, air=22.2, output=sent, target=22.0, fan=36.0, water=water,
                                air_in=18.0, coil_warm=True, water_source=source)
            sent = float(result["output_percent"])
            if i == 499:
                u_before = law.u
            if i == 504:
                self.assertLess(abs(law.u - u_before), 0.1)

    def test_no_feed_forward_where_the_model_scale_is_clamped(self):
        # The fan alone already at the scale's ceiling: a supply change moves nothing in the model, so
        # nothing in the feed-forward either.
        model = CoilModel()
        model.fan_exp = 3.0
        law = ValveLaw(model=model)
        self.assertEqual(model.scale(10.0, 48.0, 18.0), model.scale(10.0, 40.0, 18.0))
        sent = 14.0
        for i in range(520):
            result = law.update(now=1000.0 + i, air=22.2, output=sent, target=22.0, fan=10.0,
                                water=48.0 if i < 500 else 40.0, air_in=18.0, coil_warm=True)
            sent = float(result["output_percent"])
            if i == 499:
                u_before = law.u
        self.assertLess(abs(law.u - u_before), 0.1)

    def test_a_missing_supply_moves_nothing_at_once(self):
        # The supply going missing (the fan-only scale) is no disturbance: the slew's pace as before.
        model = CoilModel()
        law = ValveLaw(model=model)
        sent, t = 14.0, 1000.0
        for i in range(505):
            result = law.update(now=t + i, air=22.2, output=sent, target=22.0, fan=36.0,
                                water=48.0 if i < 500 else None, air_in=18.0, coil_warm=True)
            sent = float(result["output_percent"])
            if i == 499:
                u_before = law.u
        self.assertLess(abs(law.u - u_before), 0.1)

    def test_scale_follows_the_supply_at_once(self):
        model = CoilModel()
        self.assertAlmostEqual(model.scale(36.0, 48.0, 18.0) / model.scale(36.0, 40.0, 18.0), 30.0 / 22.0)
        # A missing or implausible supply: the fan alone (the WaterSide holds the last reading first).
        self.assertEqual(model.scale(36.0, None, 18.0), model.scale(36.0, 20.0, 18.0))


class SupervisorWiringTests(unittest.TestCase):
    def test_the_supervisor_gives_the_law_the_supply_and_the_air_source(self):
        sup, model, t = ValveSupervisor(), CoilModel(), 10_000.0
        seen = []
        real = sup.law.update

        def spy(**kw):
            seen.append(kw)
            return real(**kw)
        sup.law.update = spy
        for i in range(3):
            t += UPDATE_S
            sup.update(inputs(t, water_flow=44.0, air_source="onewire"), CFG,
                       online() if i == 0 else online(sup), model)
        self.assertTrue(seen)
        self.assertEqual(seen[-1]["water"], 44.0)
        self.assertEqual(seen[-1]["air_source"], "onewire")


# ---------------------------------------------------------- the glitch filter
class GlitchFilterSourceTests(unittest.TestCase):
    def test_off_on_the_own_sensor(self):
        holder = {"u": 13.5}
        law = fixed_pi(ValveLaw(), holder)
        looks(law, 10, air=22.0, air_source="onewire")
        holder["air"].clear()
        looks(law, 3, start=10.0, air=21.3, air_source="onewire")
        self.assertEqual(holder["air"], [21.3] * 3)
        self.assertEqual(law.glitches, 0)

    def test_still_on_for_hac1(self):
        holder = {"u": 13.5}
        law = fixed_pi(ValveLaw(), holder)
        looks(law, 10, air=22.0, air_source="hac1")
        holder["air"].clear()
        looks(law, 1, start=10.0, air=21.3, air_source="hac1")
        self.assertEqual(holder["air"], [22.0])
        self.assertEqual(law.glitches, 1)


# --------------------------------------------------------------- seat leak
class SeatLeakTests(unittest.TestCase):
    def run_closed(self, ret, minutes, supply=45.0):
        sup, model, t = ValveSupervisor(), CoilModel(), 10_000.0
        holder = {"u": 5.0}  # wants closed: the pulses' floor holds it at `low`
        fixed_pi(sup.law, holder)
        cfg = {**CFG, "afterheat_valve_pulse_enabled": True, "afterheat_valve_pulse_low_percent": 11,
               "afterheat_valve_pulse_high_percent": 16}
        status = None
        for i in range(int(minutes * 60 / UPDATE_S)):
            t += UPDATE_S
            status = sup.update(inputs(t, water_flow=supply, water_return=ret, before_heater=18.0, t2ah=21.0,
                                       t2ah_raw=21.0), cfg, online() if i == 0 else online(sup), model)
        return sup, status

    def test_warm_return_while_closed_is_noted(self):
        sup, status = self.run_closed(ret=27.0, minutes=SEAT_LEAK_AFTER_S / 60 + 2)
        self.assertTrue(status["afterheat_valve_active"])
        self.assertTrue(status["afterheat_valve_seat_leak"])
        self.assertIn("Ventilen lukker ikke helt: returvandet er 27,0 °C", status["afterheat_valve_seat_leak_text"])

    def test_not_before_the_time_nor_with_a_cool_return_nor_a_cold_supply(self):
        for ret, minutes, supply in ((27.0, SEAT_LEAK_AFTER_S / 60 - 2, 45.0), (21.5, 20, 45.0), (27.0, 20, 30.0)):
            with self.subTest(ret=ret, minutes=minutes, supply=supply):
                _sup, status = self.run_closed(ret=ret, minutes=minutes, supply=supply)
                self.assertIs(status["afterheat_valve_seat_leak"], False)
                self.assertIsNone(status["afterheat_valve_seat_leak_text"])

    def check_direct(self, result, *, frost_floor_up=False, cfg=None, minutes=20):
        sup = ValveSupervisor()
        sup.state = "shelly"
        settings = ValveSettings.from_config(cfg or CFG)
        inp = inputs(0.0, water_flow=45.0, water_return=27.0, before_heater=18.0)
        for i in range(int(minutes * 60 / 30) + 1):
            sup._check_seat(inp, settings, i * 30.0, result, frost_floor_up)
        return sup.seat_leak

    def test_only_at_the_real_closed_position(self):
        # Review of beta.20: without pulses the law's floor is no "closed": a 20 % minimum, the frost
        # minimum or the frost guard hold the valve open on purpose, and the return is warm then.
        held_open = {"output_percent": 20.0, "limits": (20.0, 100.0), "override": "low", "why": ""}
        self.assertFalse(self.check_direct(held_open))
        self.assertFalse(self.check_direct({**held_open, "output_percent": 10.0, "limits": (10.0, 100.0)},
                                           frost_floor_up=True))
        self.assertFalse(self.check_direct({"output_percent": 3.0, "limits": (1.0, 100.0), "override": "frost"}))
        # Closed for real: under the opening point (auto: `low` 11 + 1) ...
        self.assertTrue(self.check_direct({"output_percent": 8.0, "limits": (1.0, 100.0), "override": "low"}))
        # ... or under a measured one.
        cfg = {**CFG, "afterheat_valve_crack_percent": 6.0}
        self.assertFalse(self.check_direct({"output_percent": 8.0, "limits": (1.0, 100.0), "override": "low"},
                                           cfg=cfg))
        self.assertTrue(self.check_direct({"output_percent": 5.0, "limits": (1.0, 100.0), "override": "low"},
                                          cfg=cfg))

    def test_none_while_hac1_drives(self):
        sup = ValveSupervisor()
        status = sup.update(inputs(1.0, water_return=30.0), {"afterheat_actuator": "hac1"}, {}, CoilModel())
        self.assertIsNone(status["afterheat_valve_seat_leak"])


# ------------------------------------------------- crack test with the return
def coil_run_with_return(test, *, crack=12.5, return_from=12.0, gain=0.8, tau=40.0, dead=10, base=20.5,
                         ret_base=21.0, ret_rise=6.0, ret_tau=15.0, target=22.0, limit=4000, ret=True):
    """As test_afterheat_valve_motor.coil_run (instant valve), plus the return water: it warms by
    ``ret_rise`` (lag ``ret_tau``) once the opening passes ``return_from`` (water flows)."""
    x, hist, clock, r = 0.0, [], 0.0, ret_base
    cmd = LOW
    while test.running and clock < limit:
        hist.append(max(0.0, cmd - crack))
        u = hist[-1 - dead] if len(hist) > dead else 0.0
        x += (gain * u - x) * (1 - math.exp(-1.0 / tau))
        goal = ret_base + (ret_rise if cmd > return_from else 0.0)
        r += (goal - r) * (1 - math.exp(-1.0 / ret_tau))
        cmd = test.step(clock, clock, base + x, target, water_return=r if ret else None)
        clock += 1.0
    return clock


class CrackReturnTests(unittest.TestCase):
    def test_the_return_is_noted_per_step_and_confirms_the_point(self):
        test = CrackTest()
        test.start(0.0, 0.0, LOW, HIGH, dead_s=10.0, tau_s=40.0)
        coil_run_with_return(test, return_from=12.0)
        self.assertEqual(test.status, DONE)
        rets = [r["return_k"] for r in test.results]
        self.assertLess(rets[0], 1.0)            # 12 %: no flow yet
        self.assertTrue(all(k > 5.0 for k in rets[1:]))
        s = test.suggestion
        self.assertGreater(s["crack_percent"], 12.0)
        self.assertLessEqual(s["crack_percent"], 13.0)
        self.assertEqual(s["confidence"], "high")
        self.assertIn("Returvandet bekræfter punktet.", s["text"])

    def test_without_a_return_as_before(self):
        test = CrackTest()
        test.start(0.0, 0.0, LOW, HIGH, dead_s=10.0, tau_s=40.0)
        coil_run_with_return(test, ret=False)
        self.assertTrue(all(r["return_k"] is None for r in test.results))
        self.assertNotIn("Returvandet", test.suggestion["text"])

    def test_fit_keeps_the_point_inside_the_return_bounds(self):
        rows = [{"percent": 12.0, "rise_k": 0.1, "return_k": 0.2}, {"percent": 13.0, "rise_k": 0.5, "return_k": 4.0},
                {"percent": 14.0, "rise_k": 1.6, "return_k": 5.0}]
        s = fit_crack(rows, LOW, 16.0)
        self.assertTrue(12.0 <= s["crack_percent"] <= 13.0)
        self.assertIn("bekræfter", s["text"])

    def test_return_alone_gives_the_point_but_no_pulse_pair(self):
        rows = [{"percent": 12.0, "rise_k": 0.0, "return_k": 0.1}, {"percent": 13.0, "rise_k": 0.2, "return_k": 3.0}]
        s = fit_crack(rows, LOW, 13.0)
        self.assertEqual(s["crack_percent"], 12.5)
        self.assertIsNone(s["pulse_low_percent"])
        self.assertIn("Returvandet blev varmere fra 13 %", s["text"])

    def test_a_return_lagging_the_air_moves_nothing(self):
        # Review of beta.20: the air rose at 13 %, the return only at 14 %. The point stays where the air
        # put it (at most 13 %), the confidence is not raised, and the text does not claim agreement.
        rows = [{"percent": 12.0, "rise_k": 0.1, "return_k": 0.2}, {"percent": 13.0, "rise_k": 0.5, "return_k": 0.3},
                {"percent": 14.0, "rise_k": 1.6, "return_k": 5.0}]
        plain = fit_crack([{**r, "return_k": None} for r in rows], LOW, 16.0)
        s = fit_crack(rows, LOW, 16.0)
        self.assertEqual(s["crack_percent"], plain["crack_percent"])
        self.assertLessEqual(s["crack_percent"], 13.0)
        self.assertEqual(s["confidence"], plain["confidence"])
        self.assertIn("Returvandet viste ikke det samme punkt.", s["text"])

    def test_disagreeing_return_lowers_nothing_but_says_so(self):
        rows = [{"percent": 12.0, "rise_k": 0.0, "return_k": 0.1}, {"percent": 13.0, "rise_k": 0.0, "return_k": 0.2},
                {"percent": 14.0, "rise_k": 0.0, "return_k": 0.3}, {"percent": 15.0, "rise_k": 0.8, "return_k": 0.2},
                {"percent": 16.0, "rise_k": 1.6, "return_k": 0.4}]
        s = fit_crack(rows, LOW, 16.0)
        self.assertIn("Returvandet blev ikke varmere.", s["text"])


# ------------------------------------------- the unit's values from Home Assistant
class RuntimeSignalTests(unittest.TestCase):
    def runtime(self):
        from controller_runtime import ControllerRuntime
        rt = ControllerRuntime.__new__(ControllerRuntime)
        rt.water_signals = {}
        rt.climate_signals, rt.climate_signals_until = {}, {}
        rt.energy_signals = {}
        rt.snapshot = lambda: {}
        return rt

    def test_fresh_only_for_two_minutes(self):
        rt = self.runtime()
        with mock.patch("controller_runtime.time.time", return_value=1000.0):
            rt.external_signals({"heating_supply_c": 50.9, "heating_supply_wanted_c": 51.92, "valid_for_s": 300})
            self.assertEqual(rt._water_signal("heating_supply_c"), 50.9)
        with mock.patch("controller_runtime.time.time", return_value=1000.0 + DISTRICT_FRESH_S + 1):
            self.assertIsNone(rt._water_signal("heating_supply_c"))
            self.assertIsNone(rt._water_signal("heating_supply_wanted_c"))

    def test_none_clears_and_nonsense_is_refused(self):
        from controller_core import ControllerError
        rt = self.runtime()
        rt.external_signals({"heating_supply_c": 50.0})
        rt.external_signals({"heating_supply_c": None})
        self.assertIsNone(rt._water_signal("heating_supply_c"))
        with self.assertRaises(ControllerError):
            rt.external_signals({"heating_supply_c": 150})

    def test_a_bad_value_changes_nothing_and_a_long_lease_is_still_two_minutes(self):
        from controller_core import ControllerError
        rt = self.runtime()
        with mock.patch("controller_runtime.time.time", return_value=1000.0):
            rt.external_signals({"heating_supply_c": 50.9, "valid_for_s": 900})
            with self.assertRaises(ControllerError):
                rt.external_signals({"heating_supply_wanted_c": 51.0, "heating_supply_c": -25})
            with self.assertRaises(ControllerError):
                rt.external_signals({"heating_supply_c": -25, "forecast_high_c": 20.0})
            self.assertEqual(rt._water_signal("heating_supply_c"), 50.9)
            self.assertIsNone(rt._water_signal("heating_supply_wanted_c"))
            self.assertNotIn("forecast_high_c", rt.climate_signals)
        with mock.patch("controller_runtime.time.time", return_value=1000.0 + DISTRICT_FRESH_S + 1):
            self.assertIsNone(rt._water_signal("heating_supply_c"))


if __name__ == "__main__":
    unittest.main()
