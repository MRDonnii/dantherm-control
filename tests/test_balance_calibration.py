"""Thermal balance calibration ("Kalibrér balance", 1.14.0-beta.34)."""
import collections
import copy
import json
import math
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "gateway"))

from advanced_control import AIR_HEAT_CAPACITY, rpm_at_percent  # noqa: E402
from air_balance import FAN_HEAT_SHARE, fan_powers  # noqa: E402
import balance_calibration as bc  # noqa: E402
from balance_calibration import (  # noqa: E402
    BalanceCalibration, StepMeter, build_report, condensation, correct_for_casing, efficiencies, fit_zero, loss_fit,
    next_setting, percent_for_x, supply_limits,
)
from controller_core import ControllerError, HardwareAdapter  # noqa: E402
from controller_runtime import ControllerRuntime  # noqa: E402

HOUSE = {"house_area_m2": 180, "ceiling_height_m": 2.3, "house_bathrooms": 1, "house_utility_rooms": 1}
CURVE = {"rpm_at_0": 557.0, "rpm_per_percent": 24.0}
REPLAY_LOG = ROOT / "tests" / "data" / "balance_calibration_replay.jsonl"


def counterflow(t1, t3, supply_m3h, extract_m3h, *, ntu=9.0, supply_fan_w=0.0, extract_fan_w=0.0,
                absolute_humidity=None):
    """Steady T2/T4 of a counter-flow core: fan heat (half on each side inside the sensors) and,
    with a humidity, the latent heat of the water condensing on the extract side handed to the supply air."""
    c_supply = supply_m3h * AIR_HEAT_CAPACITY / 3600.0
    c_extract = extract_m3h * AIR_HEAT_CAPACITY / 3600.0
    c_min, c_max = min(c_supply, c_extract), max(c_supply, c_extract)
    ratio = c_min / c_max
    e = math.exp(-ntu * (1.0 - ratio))
    effectiveness = (1.0 - e) / (1.0 - ratio * e) if ratio < 1.0 else ntu / (1.0 + ntu)
    heat = effectiveness * c_min * (t3 - t1)
    t2 = t1 + heat / c_supply + FAN_HEAT_SHARE * supply_fan_w / c_supply
    t4 = t3 - heat / c_extract + FAN_HEAT_SHARE * extract_fan_w / c_extract
    if absolute_humidity is not None:
        latent = condensation(t3, t4, absolute_humidity)["latent_k"] * c_extract
        t2 += latent / c_supply
    return t2, t4


class PhysicsTests(unittest.TestCase):
    def test_equal_flows_give_equal_efficiencies(self):
        t2, t4 = counterflow(5.0, 21.0, 200.0, 200.0)
        result = efficiencies(5.0, t2, 21.0, t4, supply_rpm=1500, extract_rpm=1500, supply_m3h=200, extract_m3h=200,
                              power_w=0.0, idle_w=0.0)
        self.assertAlmostEqual(result["d"], 0.0, delta=0.05)

    def test_more_supply_gives_lower_supply_efficiency(self):
        t2, t4 = counterflow(5.0, 21.0, 220.0, 200.0)
        result = efficiencies(5.0, t2, 21.0, t4, supply_rpm=1500, extract_rpm=1500, supply_m3h=220, extract_m3h=200,
                              power_w=0.0, idle_w=0.0)
        self.assertGreater(result["eps_out"], result["eps_in"])
        # eps_out - eps_in = eps_in x (R - 1)
        self.assertAlmostEqual(result["d"], result["eps_in"] * 0.1, delta=0.05)

    def test_condensation_is_counted_as_enthalpy(self):
        # Equal flows in a cold night: the extract air condenses, the latent heat warms the supply air.
        ah = 7.5  # g/m3: about 41 % at 21 °C, dew point about 7 °C
        t2, t4 = counterflow(-3.0, 21.0, 200.0, 200.0, absolute_humidity=ah)
        wet = condensation(21.0, t4, ah)
        self.assertTrue(wet["condensing"])
        self.assertGreater(wet["latent_k"], 0.3)
        corrected = efficiencies(-3.0, t2, 21.0, t4, supply_rpm=1500, extract_rpm=1500, supply_m3h=200,
                                 extract_m3h=200, absolute_humidity=ah, power_w=0.0, idle_w=0.0)
        sensible = efficiencies(-3.0, t2, 21.0, t4, supply_rpm=1500, extract_rpm=1500, supply_m3h=200,
                                extract_m3h=200, absolute_humidity=None, power_w=0.0, idle_w=0.0)
        self.assertAlmostEqual(corrected["d"], 0.0, delta=0.05)
        self.assertLess(sensible["d"], -1.0)

    def test_no_condensation_above_the_dew_point(self):
        wet = condensation(21.0, 8.0, 5.0)  # dew point about 1 °C
        self.assertFalse(wet["condensing"])
        self.assertEqual(wet["latent_k"], 0.0)

    def test_own_duct_sensors_take_the_whole_fan_heat(self):
        fans = fan_powers(1500, 1500, None)
        heat = float(fans["supply"]) / (200 * AIR_HEAT_CAPACITY / 3600.0)
        half = efficiencies(5.0, 19.0, 21.0, 6.0, supply_rpm=1500, extract_rpm=1500, supply_m3h=200, extract_m3h=200)
        whole = efficiencies(5.0, 19.0, 21.0, 6.0, supply_rpm=1500, extract_rpm=1500, supply_m3h=200, extract_m3h=200,
                             intake_sensor=True, exhaust_sensor=True)
        self.assertAlmostEqual(half["fan_heat_supply_k"] * 2, whole["fan_heat_supply_k"], places=6)
        self.assertAlmostEqual(whole["fan_heat_supply_k"], heat, places=6)


class FitTests(unittest.TestCase):
    @staticmethod
    def points(true_x, xs, slope=150.0, noise=()):
        noise = list(noise) + [0.0] * len(xs)
        return [{"x": x, "d": slope * (x - true_x) + noise[i], "sd": 0.15, "eps_in": 88.0, "steady": True}
                for i, x in enumerate(xs)]

    def test_zero_inside_the_range(self):
        fit = fit_zero(self.points(0.8, [0.72, 0.76, 0.8, 0.84, 0.88], slope=0.88 * 100 / 0.8,
                                   noise=[0.1, -0.1, 0.05, 0.0, -0.05]),
                       ratio_in_use=1.0, excess_percent=5.0)
        self.assertEqual(fit["status"], "ok")
        self.assertAlmostEqual(fit["ratio"], 1.25, delta=0.01)
        self.assertEqual(fit["confidence"], "high")
        # Ratio 1.0 in use where the ducts really are 1.25: far less extract than chosen.
        self.assertLess(fit["real_excess_percent_now"], -10)
        self.assertIn("sikkerhed: høj", fit["text"].lower())

    def test_a_little_outside_is_extrapolated_with_low_confidence(self):
        fit = fit_zero(self.points(0.70, [0.72, 0.76, 0.8, 0.84, 0.88], slope=0.88 * 100 / 0.7))
        self.assertEqual(fit["status"], "ok")
        self.assertTrue(fit["extrapolated"])
        self.assertEqual(fit["confidence"], "low")

    def test_far_outside_asks_for_a_new_run_where_the_zero_is(self):
        fit = fit_zero(self.points(0.55, [0.72, 0.76, 0.8, 0.84, 0.88], slope=0.88 * 100 / 0.55))
        self.assertEqual(fit["status"], "outside")
        self.assertIsNone(fit["ratio"])
        self.assertLess(fit["next_center_x"], 0.72)
        self.assertIn("Kør kalibreringen igen", fit["text"])

    def test_no_slope_gives_no_result(self):
        fit = fit_zero([{"x": x, "d": 3.0 + (0.3 if i % 2 else -0.3), "sd": 0.2, "eps_in": 88}
                        for i, x in enumerate([0.72, 0.76, 0.8, 0.84, 0.88])])
        self.assertEqual(fit["status"], "unclear")

    def test_a_weak_slope_is_flagged_even_inside(self):
        fit = fit_zero(self.points(0.8, [0.72, 0.76, 0.8, 0.84, 0.88], slope=20.0))
        self.assertEqual(fit["status"], "ok")
        self.assertEqual(fit["confidence"], "low")
        self.assertIn("mindre end forventet", fit["text"])

    def test_a_ratio_outside_the_usable_range_is_capped(self):
        fit = fit_zero(self.points(0.6, [0.56, 0.58, 0.6, 0.62, 0.64], slope=0.88 * 100 / 0.6))
        self.assertEqual(fit["ratio"], 1.5)
        self.assertAlmostEqual(fit["ratio_measured"], 1.667, delta=0.01)
        self.assertEqual(fit["confidence"], "low")

    def test_search_moves_towards_the_crossing_and_fills_in_around_it(self):
        extract = 55
        point = lambda x, d, percent: {"x": x, "d": d, "eps_in": 88.0, "supply_percent": percent}
        # Too much supply (d > 0): next is less supply, at most 15 % further.
        first = point(1.0, 6.0, 55)
        percent, why = next_setting([first], extract, CURVE, [55])
        self.assertEqual(why, "next")
        self.assertLess(percent, 55)
        self.assertGreaterEqual(percent, percent_for_x(0.85, extract, CURVE) - 1)
        # Bracketed: the next setting lies between the two sides.
        second = point(0.9, -2.0, percent_for_x(0.9, extract, CURVE))
        percent, why = next_setting([first, second], extract, CURVE, [55, second["supply_percent"]])
        self.assertEqual(why, "next")
        self.assertTrue(second["supply_percent"] < percent < 55)
        # Enough points: done.
        points = [first, second, point(0.95, 1.0, 50), point(0.92, -0.8, 49), point(0.97, 2.5, 52)]
        self.assertEqual(next_setting(points, extract, CURVE, [55, 47, 50, 49, 52])[1], "done")

    def test_search_stops_at_the_floor_and_only_passes_extract_when_needed(self):
        extract = 55
        low, high = supply_limits(extract, CURVE)
        self.assertEqual(high, extract)
        self.assertGreaterEqual(low, bc.SUPPLY_MIN_PERCENT)
        # Still too much supply at the floor: the search ends at the limit.
        floor = {"x": bc.x_for_percent(low, extract, CURVE), "d": 3.0, "eps_in": 88.0, "supply_percent": low}
        self.assertEqual(next_setting([floor], extract, CURVE, [low]), (None, "limit"))
        # Too little supply at supply = extract: one move above extract is allowed (and reported).
        top = {"x": 1.0, "d": -3.0, "eps_in": 88.0, "supply_percent": extract}
        percent, why = next_setting([top], extract, CURVE, [extract])
        self.assertEqual(why, "next")
        self.assertTrue(extract < percent <= extract + bc.ABOVE_EXTRACT_MAX)

    def test_step_meter_waits_for_steady_temperatures(self):
        meter = StepMeter(0.0)
        for t in range(0, 1200, 10):
            d = 3.0 * math.exp(-t / 400.0)  # settles slowly
            meter.add(float(t), {"x": 0.8, "d": d, "eps_in": 88.0, "eps_out": 88.0 + d})
            if meter.steady(float(t)):
                break
        self.assertGreater(t, 900)
        point = meter.result(float(t), True)
        self.assertLess(point["d"], 0.4)


class Plant:
    """The unit as the calibration sees it: fans follow the held percentages, T2/T4 lag behind."""

    def __init__(self, runtime, *, true_ratio, t1=5.0, t3=21.0, tau=150.0, absolute_humidity=None, ntu=9.0,
                 attic=None, casing_ua=0.0):
        self.runtime = runtime
        # A unit on a cold loft: UA W/K through the casing, half from the extract air before the core
        # (after T3), half from the supply air after the core (before T2).
        self.attic, self.casing_ua = attic, casing_ua
        self.ntu = ntu
        self.true_ratio = true_ratio
        self.t1, self.t3, self.tau = t1, t3, tau
        self.ah = absolute_humidity
        self.t2 = self.t4 = None
        self.gateway = runtime.gateway_state

    def pair(self):
        hold = self.runtime.engine.calibration_hold
        level = self.runtime.config.normal_level()
        profile = self.runtime.config.data["profiles"][level]
        return (int(hold["supply"]), int(hold["extract"])) if hold else (int(profile["supply"]), int(profile["extract"]))

    def step(self, dt):
        supply, extract = self.pair()
        srpm, erpm = rpm_at_percent(supply, CURVE), rpm_at_percent(extract, CURVE)
        k_extract = 0.1
        supply_m3h, extract_m3h = k_extract * self.true_ratio * srpm, k_extract * erpm
        fans = fan_powers(srpm, erpm, None)
        t3_core = self.t3
        if self.casing_ua:
            t3_core -= self.casing_ua / 2.0 * (self.t3 - self.attic) / (extract_m3h * AIR_HEAT_CAPACITY / 3600.0)
        t2, t4 = counterflow(self.t1, t3_core, supply_m3h, extract_m3h, ntu=self.ntu, supply_fan_w=float(fans["supply"]),
                             extract_fan_w=float(fans["extract"]), absolute_humidity=self.ah)
        if self.casing_ua:
            c_supply = supply_m3h * AIR_HEAT_CAPACITY / 3600.0
            # Solved for T2 itself: the supply loses UA/2 * (T2 - loft) on its way to T2.
            t2 = (t2 * c_supply + self.casing_ua / 2.0 * self.attic) / (c_supply + self.casing_ua / 2.0)
        a = 1.0 - math.exp(-dt / self.tau)
        self.t2 = t2 if self.t2 is None else self.t2 + a * (t2 - self.t2)
        self.t4 = t4 if self.t4 is None else self.t4 + a * (t4 - self.t4)
        self.gateway.update(outdoor_temp=self.t1, extract_temp=self.t3, exhaust_temp=self.t4,
                            fan_supply_percent=supply, fan_extract_percent=extract,
                            fan_supply_rpm=srpm, fan_extract_rpm=erpm, bypass_active=False)


class RuntimeCalibrationTests(unittest.TestCase):
    def make_runtime(self, path=None, **patch):
        if path is None:
            temp = tempfile.TemporaryDirectory()
            self.addCleanup(temp.cleanup)
            path = Path(temp.name)
        runtime = ControllerRuntime(gateway_state={"bus_traffic": False}, hardware=HardwareAdapter(),
                                    state_path=path / "controller.json")
        runtime.change_log_path = path / "change-log.jsonl"
        runtime.configure({**HOUSE, "balance_enabled": True, **patch}, apply=False)
        runtime.config.data["fan_curve"] = {**CURVE, "samples": 6}
        # The Pi is bus master (configure() would otherwise start the master detection over).
        runtime.master.writes_allowed = lambda: True
        runtime.engine.set_external({"indoor_rh_average": 30.0})
        self.path = path
        return runtime

    def attach(self, runtime, plant):
        runtime.onewire.by_role = lambda role: {"t2": plant.t2, "attic": plant.attic}.get(role)
        runtime.onewire.has_role = lambda role: False

    def warm_up(self, runtime, plant, now, seconds=700):
        for t in range(0, seconds, 10):
            plant.step(10)
            runtime._tick_calibration(now + t)
        return now + seconds

    def run_calibration(self, runtime, plant, now, limit=6 * 3600):
        for t in range(0, limit, 10):
            plant.step(10)
            runtime._tick_calibration(now + t)
            if not runtime.balance_calibration.running:
                return now + t
        self.fail(f"the calibration never finished: {runtime.balance_calibration.data['index']} {runtime.balance_calibration.data['plan']} {runtime.balance_calibration.live}")

    def test_finds_the_duct_ratio_inside_the_range_and_changes_nothing(self):
        runtime = self.make_runtime()
        plant = Plant(runtime, true_ratio=1.12)
        self.attach(runtime, plant)
        # Started through the API, which uses the wall clock.
        now = self.warm_up(runtime, plant, time.time() - 700)
        before = copy.deepcopy(runtime.config.data)
        runtime.configure({"balance_calibration_action": "start"}, apply=False)
        self.assertTrue(runtime.balance_calibration.running)
        hold = runtime.engine.calibration_hold
        # The engine runs the held supply on the normal step; the stored profiles stay as they were.
        snapshot = runtime.engine.resolve()
        self.assertEqual(snapshot["effective_level"], runtime.config.normal_level())
        self.assertEqual(snapshot["effective_profile"]["supply"], hold["supply"])
        self.assertTrue(snapshot["balance_calibration_active"])
        self.assertIn("Kalibrerer luftbalancen", snapshot["effective_reason"])
        end = self.run_calibration(runtime, plant, now)
        cal = runtime.balance_calibration.data
        self.assertEqual(cal["state"], "done", cal["reason"])
        result = cal["result"]
        self.assertEqual(result["status"], "ok", result)
        self.assertAlmostEqual(result["ratio"], 1.12, delta=0.03)
        self.assertIn(result["confidence"], ("high", "medium"))
        self.assertLess(end - now, 2 * 3600)
        self.assertIsNone(runtime.engine.calibration_hold)
        after = runtime.config.data
        for key in before:
            # Only the engine's own record of what runs (effective_*) moves; every choice stays.
            if key not in ("balance_calibration", "updated_at", "balance_learned") and not key.startswith("effective_"):
                self.assertEqual(after.get(key), before.get(key), key)
        # "Brug resultatet": the ratio becomes the fixed one and the supply follows.
        runtime.configure({"balance_calibration_action": "apply"}, apply=False)
        self.assertEqual(runtime.config.data["balance_ratio_mode"], "fixed")
        self.assertAlmostEqual(runtime.config.data["balance_duct_ratio"], result["ratio"], places=3)
        self.assertFalse(runtime.balance_calibration_status()["usable"])
        with self.assertRaises(ControllerError):
            runtime.configure({"balance_calibration_action": "apply"}, apply=False)

    def test_searches_past_the_35_point_limit_until_the_sides_meet(self):
        runtime = self.make_runtime()
        # Ducts that need far less supply than extract: more than the balance's 35 points.
        plant = Plant(runtime, true_ratio=1.9)
        self.attach(runtime, plant)
        now = self.warm_up(runtime, plant, 1_790_460_000.0)
        runtime.start_balance_calibration(now=now)
        self.run_calibration(runtime, plant, now)
        cal = runtime.balance_calibration.data
        extract = cal["extract_percent"]
        self.assertTrue(any(extract - p["supply_percent"] > 35 for p in cal["points"]))
        result = cal["result"]
        self.assertEqual(result["status"], "ok", result)
        self.assertAlmostEqual(result["ratio_measured"], 1.9, delta=0.08)
        self.assertEqual(result["ratio"], 1.5)  # capped to what the balance can use
        # "Ret det" would raise the balance's 35-point limit to what the ratio needs (at most 50).
        self.assertGreater(result["max_gap"], 35)
        self.assertLessEqual(result["max_gap"], 50)
        self.assertIn(f"fra 35 til {result['max_gap']} procentpoint", result["text"])
        report = cal["report"]
        # Far from the ratio in use, but nothing measured it before: a change of the house, not a fault.
        self.assertEqual(report["kind"], "adjustment")
        self.assertTrue(any("tætnet" in note for note in report["notes"]))
        self.assertIn("Sikkerheden er lav", report["fix_warning"])

    def test_far_from_what_was_measured_before_is_a_possible_fault(self):
        runtime = self.make_runtime()
        runtime.config.data["balance_learned"] = {"ratio_in_use": 1.05, "ratio": 1.05, "confidence": "ok", "windows": []}
        plant = Plant(runtime, true_ratio=1.45)
        self.attach(runtime, plant)
        now = self.warm_up(runtime, plant, 1_790_460_000.0)
        runtime.start_balance_calibration(now=now)
        self.run_calibration(runtime, plant, now)
        report = runtime.balance_calibration.data["report"]
        self.assertEqual(report["kind"], "possible_fault")
        finding = report["findings"][0]
        self.assertIn("varmebalancen", finding["seen"])
        self.assertIn("tætning", finding["causes"][0])

    def test_attic_air_in_the_extract_is_warned_about(self):
        fit = fit_zero(FitTests.points(0.8, [0.72, 0.76, 0.8, 0.84, 0.88], slope=0.88 * 100 / 0.8,
                                       noise=[0.1, -0.1, 0.05, 0.0, -0.05]), ratio_in_use=1.25)
        points = FitTests.points(0.8, [0.72, 0.76, 0.8, 0.84, 0.88], slope=0.88 * 100 / 0.8)
        for point in points:
            point["eps_out"] = point["eps_in"] + point["d"]
        clean = build_report(fit, points, now=1.0, ratio_old=1.25, end_reason="done",
                             duct_leak={"share_percent": 2.0, "loss_k": 0.5})
        self.assertEqual(clean["kind"], "adjustment")
        leaky = build_report(fit, points, now=1.0, ratio_old=1.25, end_reason="done",
                             duct_leak={"share_percent": 11.0, "loss_k": 2.4})
        self.assertEqual(leaky["kind"], "possible_fault")
        self.assertEqual(leaky["attic_air_percent"], 11.0)
        self.assertIn("papir", leaky["findings"][0]["check"])
        self.assertTrue(leaky["fix_allowed"])
        self.assertIn("Tætn kanalen først", leaky["fix_warning"])
        self.assertIn("gennem veksleren", leaky["method_note"])

    def test_report_after_a_good_run_and_fix_with_undo(self):
        runtime = self.make_runtime(balance_enabled=False)
        plant = Plant(runtime, true_ratio=1.12)
        self.attach(runtime, plant)
        now = self.warm_up(runtime, plant, 1_790_460_000.0)
        runtime.start_balance_calibration(now=now)
        self.run_calibration(runtime, plant, now)
        report = runtime.balance_calibration.data["report"]
        self.assertEqual(report["kind"], "adjustment")
        self.assertEqual(report["title"], "Kun justering")
        self.assertTrue(report["fix_allowed"])
        self.assertEqual(report["findings"], [])
        self.assertGreater(report["recovery_at_balance"], 85)
        self.assertIn("efter rettelsen", report["airflow_text"])
        self.assertIn("ikke selve luftmængden", report["method_note"])
        airflow = report["airflow"]
        self.assertLess(airflow["supply_percent_new"], airflow["supply_percent_now"])
        self.assertTrue(report["created_at"])
        before = {key: runtime.config.data[key] for key in ("balance_ratio_mode", "balance_duct_ratio", "balance_enabled")}
        profiles = copy.deepcopy(runtime.config.data["profiles"])
        runtime.configure({"balance_calibration_action": "apply"}, apply=False)
        self.assertTrue(runtime.config.data["balance_enabled"])
        self.assertNotEqual(runtime.config.data["profiles"], profiles)
        self.assertTrue(runtime.balance_calibration_status()["can_undo"])
        runtime.configure({"balance_calibration_action": "undo"}, apply=False)
        self.assertEqual({key: runtime.config.data[key] for key in before}, before)
        self.assertEqual(runtime.config.data["profiles"], profiles)
        self.assertFalse(runtime.balance_calibration_status()["can_undo"])
        self.assertTrue(runtime.balance_calibration_status()["usable"])

    def test_low_recovery_is_a_possible_fault_without_a_fix(self):
        runtime = self.make_runtime()
        plant = Plant(runtime, true_ratio=1.12, ntu=2.5)
        self.attach(runtime, plant)
        now = self.warm_up(runtime, plant, 1_790_460_000.0)
        runtime.start_balance_calibration(now=now)
        self.run_calibration(runtime, plant, now)
        report = runtime.balance_calibration.data["report"]
        self.assertEqual(report["kind"], "possible_fault")
        self.assertLess(report["recovery_at_balance"], 80)
        finding = next(f for f in report["findings"] if "Genvindingen" in f["seen"])
        self.assertIn("en snavset veksler", finding["causes"][0])
        self.assertTrue(finding["check"])
        # Confident enough to offer the fix, but only with a warning.
        self.assertTrue(report["fix_allowed"])
        self.assertIn("Ret kun", report["fix_warning"])

    def test_supply_above_extract_only_when_the_crossing_needs_it(self):
        runtime = self.make_runtime()
        plant = Plant(runtime, true_ratio=0.85)
        self.attach(runtime, plant)
        now = self.warm_up(runtime, plant, 1_790_460_000.0)
        runtime.start_balance_calibration(now=now)
        self.run_calibration(runtime, plant, now)
        cal = runtime.balance_calibration.data
        self.assertTrue(any(p["supply_percent"] > cal["extract_percent"] for p in cal["points"]))
        self.assertTrue(cal["result"]["supply_above_extract"])
        self.assertIn("Dantherm", cal["result"]["text"])
        self.assertAlmostEqual(cal["result"]["ratio_measured"], 0.85, delta=0.04)

    def test_no_start_after_a_fire_and_a_warming_stove_ends_the_run(self):
        runtime = self.make_runtime()
        plant = Plant(runtime, true_ratio=1.12)
        self.attach(runtime, plant)
        runtime.config.data["fireplace"] = True
        now = self.warm_up(runtime, plant, time.time() - 700)
        runtime.config.data["fireplace"] = False
        with self.assertRaisesRegex(ControllerError, "3 timer"):
            runtime.start_balance_calibration(now=now)
        runtime._fireplace_seen_at = None
        runtime.engine.set_external({"indoor_rh_average": 30.0, "stove_temperature": 22.0})
        runtime.start_balance_calibration(now=now)
        plant.step(10)
        runtime._tick_calibration(now + 10)
        self.assertTrue(runtime.balance_calibration.running)
        runtime.engine.set_external({"indoor_rh_average": 30.0, "stove_temperature": 25.0})
        runtime._tick_calibration(now + 20)
        self.assertEqual(runtime.balance_calibration.data["state"], "aborted")
        self.assertIn("brændeovn", runtime.balance_calibration.data["reason"])

    def test_exhaust_near_frost_and_a_held_back_supply_end_the_run(self):
        cal = BalanceCalibration()
        cal.start(0.0, level=3, extract_percent=64, curve=CURVE, center_x=0.9, trigger="manual",
                  ratio_before=1.0, excess_before=5.0)
        sample = {"t4": 0.5, "x": 0.9, "delta_t": 18.0}
        self.assertIn("frost", cal.check(10.0, sample))
        weak = {"t4": 5.0, "x": 0.3, "delta_t": 18.0}
        self.assertIsNone(cal.check(10.0, weak))
        self.assertIn("laveste", cal.check(10.0 + bc.LOW_SUPPLY_ABORT_S, weak))

    def test_a_t1_that_disagrees_with_the_house_sensor_blocks_the_fix(self):
        runtime = self.make_runtime()
        plant = Plant(runtime, true_ratio=1.12)
        self.attach(runtime, plant)
        # The house's own outdoor sensor reads 1.8 K colder than the unit's T1.
        runtime._outdoor_room_temperature = lambda: plant.t1 - 1.8
        runtime.engine.set_external({"indoor_rh_average": 30.0, "house_pressure_pa": -3.0})
        now = self.warm_up(runtime, plant, 1_790_460_000.0)
        runtime.start_balance_calibration(now=now)
        self.run_calibration(runtime, plant, now)
        report = runtime.balance_calibration.data["report"]
        self.assertEqual(report["kind"], "possible_fault")
        self.assertTrue(report["t1_doubtful"])
        self.assertAlmostEqual(report["t1_difference_k"], 1.8, delta=0.01)
        self.assertFalse(report["fix_allowed"])
        self.assertIn("T1 skal afklares", report["conclusion"])
        self.assertIn("1-Wire-føler i indsugningskanalen", report["findings"][0]["check"])
        self.assertTrue(any("undertryk" in note for note in report["notes"]))  # the measured pressure
        self.assertTrue(any("yderdør" in line for line in report["checklist"]))
        self.assertFalse(runtime.balance_calibration_status()["usable"])
        with self.assertRaises(ControllerError):
            runtime.configure({"balance_calibration_action": "apply"}, apply=False)

    def test_condensation_correction_keeps_the_result_right(self):
        runtime = self.make_runtime()
        runtime.engine.set_external({"indoor_rh_average": 45.0, "indoor_temperature_average": 21.0})
        ah = runtime.engine.indoor_absolute_humidity()
        plant = Plant(runtime, true_ratio=1.12, t1=1.0, absolute_humidity=ah)
        self.attach(runtime, plant)
        now = self.warm_up(runtime, plant, 1_790_460_000.0)
        self.assertTrue(condensation(21.0, plant.t4, ah)["condensing"])
        runtime.start_balance_calibration(now=now)
        self.run_calibration(runtime, plant, now)
        result = runtime.balance_calibration.data["result"]
        self.assertTrue(any(point["latent_k"] > 0.2 for point in runtime.balance_calibration.data["points"]))
        self.assertAlmostEqual(result["ratio_measured"], 1.12, delta=0.04)

    def test_a_change_by_the_owner_ends_the_run_and_nothing_is_left_behind(self):
        runtime = self.make_runtime()
        plant = Plant(runtime, true_ratio=1.12)
        self.attach(runtime, plant)
        now = self.warm_up(runtime, plant, 1_790_460_000.0)
        runtime.start_balance_calibration(now=now)
        for t in range(0, 1200, 10):
            plant.step(10)
            runtime._tick_calibration(now + t)
        self.assertTrue(runtime.balance_calibration.running)
        runtime.configure({"mode": "manual", "manual_level": 2}, apply=False)
        self.assertEqual(runtime.balance_calibration.data["state"], "aborted")
        self.assertIn("ændrede", runtime.balance_calibration.data["reason"])
        self.assertIsNone(runtime.engine.calibration_hold)
        snapshot = runtime.engine.resolve()
        self.assertEqual(snapshot["effective_level"], 2)
        self.assertFalse(snapshot["balance_calibration_active"])
        self.assertEqual(snapshot["effective_profile"], runtime.config.data["profiles"][2])

    def test_stop_and_guards_end_the_run(self):
        cases = {
            "bypass": lambda rt: rt.gateway_state.update(bypass_active=True),
            "fireplace": lambda rt: rt.config.data.update(fireplace=True),
            "hcp4": lambda rt: setattr(rt.master, "writes_allowed", lambda: False),
            "frost": lambda rt: rt.gateway_state.update(unit_frost_protection=True),
        }
        for name, spoil in cases.items():
            with self.subTest(name):
                runtime = self.make_runtime()
                plant = Plant(runtime, true_ratio=1.12)
                self.attach(runtime, plant)
                now = self.warm_up(runtime, plant, 1_790_460_000.0)
                runtime.start_balance_calibration(now=now)
                plant.step(10)
                runtime._tick_calibration(now + 10)
                spoil(runtime)
                if name == "bypass":
                    plant.gateway["bypass_active"] = True
                    runtime._tick_calibration(now + 20)
                else:
                    runtime._tick_calibration(now + 20)
                self.assertEqual(runtime.balance_calibration.data["state"], "aborted", name)
                self.assertIsNone(runtime.engine.calibration_hold)
        runtime = self.make_runtime()
        plant = Plant(runtime, true_ratio=1.12)
        self.attach(runtime, plant)
        now = self.warm_up(runtime, plant, 1_790_460_000.0)
        runtime.start_balance_calibration(now=now)
        runtime.configure({"balance_calibration_action": "stop"}, apply=False)
        self.assertEqual(runtime.balance_calibration.data["state"], "aborted")
        self.assertIn("Stoppet af dig", runtime.balance_calibration.data["reason"])

    def test_a_lost_sensor_ends_the_run(self):
        runtime = self.make_runtime()
        plant = Plant(runtime, true_ratio=1.12)
        self.attach(runtime, plant)
        now = self.warm_up(runtime, plant, 1_790_460_000.0)
        runtime.start_balance_calibration(now=now)
        runtime.onewire.by_role = lambda role: None
        for t in range(0, 200, 10):
            plant.step(10)
            runtime._tick_calibration(now + t)
        self.assertEqual(runtime.balance_calibration.data["state"], "aborted")
        self.assertIn("mangler", runtime.balance_calibration.data["reason"])

    def test_not_offered_or_started_when_it_is_not_cold_enough(self):
        runtime = self.make_runtime()
        plant = Plant(runtime, true_ratio=1.12, t1=14.0)  # only 7 K
        self.attach(runtime, plant)
        now = self.warm_up(runtime, plant, 1_790_460_000.0)
        status = runtime.balance_calibration_status(now)
        self.assertFalse(status["available"])
        with self.assertRaisesRegex(ControllerError, "ikke koldt nok"):
            runtime.configure({"balance_calibration_action": "start"}, apply=False)
        self.assertFalse(runtime.balance_calibration.running)

    def test_availability_has_hysteresis(self):
        cal = BalanceCalibration()
        now = 0.0
        for delta in [10.5] * 70:
            cal.track(delta, now)
            now += 10
        self.assertTrue(cal.available)
        for delta in [9.5] * 200:  # between the limits: stays offered
            cal.track(delta, now)
            now += 10
        self.assertTrue(cal.available)
        for delta in [8.0] * 70:
            cal.track(delta, now)
            now += 10
        self.assertFalse(cal.available)

    def test_a_restart_while_running_ends_the_run(self):
        runtime = self.make_runtime()
        plant = Plant(runtime, true_ratio=1.12)
        self.attach(runtime, plant)
        now = self.warm_up(runtime, plant, 1_790_460_000.0)
        before = copy.deepcopy(runtime.config.data)
        runtime.start_balance_calibration(now=now)
        again = ControllerRuntime(gateway_state={"bus_traffic": False}, hardware=HardwareAdapter(),
                                  state_path=self.path / "controller.json")
        cal = again.balance_calibration.data
        self.assertEqual(cal["state"], "aborted")
        self.assertIn("genstartede", cal["reason"])
        self.assertIsNone(again.engine.calibration_hold)
        stored = json.loads((self.path / "controller.json").read_text())
        self.assertEqual(stored["balance_calibration"]["state"], "aborted")
        for key in ("mode", "manual_level", "balance_extract_excess_percent", "balance_duct_ratio", "balance_ratio_mode"):
            self.assertEqual(again.config.data[key], before[key])

    def test_monthly_run_is_off_by_default_and_only_at_night(self):
        runtime = self.make_runtime()
        plant = Plant(runtime, true_ratio=1.12)
        self.attach(runtime, plant)
        night = 1_790_470_000.0 - (1_790_470_000.0 % 86400) + 86400  # a midnight (UTC)
        import time as _time
        while _time.localtime(night).tm_hour != 2:
            night += 3600
        now = self.warm_up(runtime, plant, night)
        self.assertFalse(runtime.balance_calibration.running)
        runtime.configure({"balance_calibration_monthly": True}, apply=False)
        plant.step(10)
        runtime._tick_calibration(now + 10)
        self.assertTrue(runtime.balance_calibration.running)
        self.assertEqual(runtime.balance_calibration.data["trigger"], "monthly")
        self.assertFalse(runtime.config.data["balance_calibration_auto_apply"])


class CasingLossTests(unittest.TestCase):
    """The unit on a cold loft (2 degrees), losing about 90 W through its casing."""

    make_runtime = RuntimeCalibrationTests.make_runtime
    attach = RuntimeCalibrationTests.attach
    warm_up = RuntimeCalibrationTests.warm_up
    run_calibration = RuntimeCalibrationTests.run_calibration

    def run_on_loft(self, *, attic):
        runtime = self.make_runtime()
        plant = Plant(runtime, true_ratio=1.2, t1=3.0, attic=2.0, casing_ua=5.0)
        self.attach(runtime, plant)
        if not attic:
            runtime.onewire.by_role = lambda role: plant.t2 if role == "t2" else None
        now = self.warm_up(runtime, plant, 1_000_000.0)
        runtime.start_balance_calibration(now=now)
        self.run_calibration(runtime, plant, now)
        cal = runtime.balance_calibration.data
        self.assertEqual(cal["state"], "done", cal["reason"])
        return cal

    def test_without_the_loft_temperature_the_loss_looks_like_more_supply(self):
        cal = self.run_on_loft(attic=False)
        result = cal["result"]
        # The plain crossing comes out clearly too high (less supply than really needed).
        self.assertGreater(result["ratio_measured"], 1.2 + 0.05, result)
        self.assertFalse(result["casing"]["attic_known"])
        self.assertTrue(any("Loft" in note for note in cal["report"]["notes"]))

    def test_the_loss_is_taken_out_with_the_loft_temperature(self):
        cal = self.run_on_loft(attic=True)
        result = cal["result"]
        casing = result["casing"]
        self.assertTrue(casing["cold_attic"])
        self.assertTrue(casing["separable"], casing)
        self.assertAlmostEqual(result["ratio_measured"], 1.2, delta=0.03)
        self.assertAlmostEqual(casing["loss_w"], 90, delta=30)
        report = cal["report"]
        self.assertTrue(report["fix_allowed"], report)
        self.assertTrue(any("kabinettet" in note for note in report["notes"]))

    def test_points_that_cannot_separate_loss_and_imbalance(self):
        point = {"t2": 18.0, "t3": 21.0, "t_attic": 2.0, "delta_t": 18.0, "eps_in": 88.0, "eps_out": 92.0, "x": 0.65}
        same = loss_fit([dict(point) for _ in range(4)])
        self.assertTrue(same["cold_attic"])
        self.assertFalse(same["separable"])
        fit = correct_for_casing({"status": "ok", "ratio": 1.4, "ratio_measured": 1.4, "zero_x": 0.71,
                                  "confidence": "high", "text": ""}, [dict(point) for _ in range(4)])
        self.assertTrue(fit["casing_unresolved"])
        report = build_report(fit, [dict(point) for _ in range(4)], now=1.0, ratio_old=1.5, end_reason="done")
        self.assertFalse(report["fix_allowed"])
        self.assertIn("kabinettet", report["findings"][0]["seen"])
        self.assertIn("kabinettet", report["conclusion"])

    def test_a_pressure_sensor_that_disagrees_blocks_the_fix(self):
        fit = {"status": "ok", "ratio": 1.4, "ratio_measured": 1.4, "zero_x": 0.71, "confidence": "high"}
        points = [{"x": 0.7, "d": 0.0, "eps_in": 88.0, "eps_out": 88.0, "steady": True}]
        report = build_report(fit, points, now=1.0, ratio_old=1.2, end_reason="done", house_pressure_pa=-3.0)
        self.assertFalse(report["fix_allowed"])
        self.assertIn("Trykket", report["conclusion"])
        agree = build_report(fit, points, now=1.0, ratio_old=1.2, end_reason="done", house_pressure_pa=3.0)
        self.assertTrue(agree["fix_allowed"], agree)


class ReplayTests(unittest.TestCase):
    """The owner's manual test (2026-12-11): step 4 held, extract 70 %, the balance's excess at 0, 5 and 12 %
    (supply 39, 36 and 35 %; at 12 % the balance's 35-point limit held supply at 35 %), 30 s log.

    The log has the efficiencies the gateway showed (eps ind/ud, no fan-heat correction; mild weather,
    T3 - T1 about 18 K, no condensation), so the step meter, the fit, the search and the report run on
    them as they are.
    """

    def points(self, attic=None):
        rows = [json.loads(line) for line in REPLAY_LOG.read_text().splitlines() if line.strip()]
        groups = collections.OrderedDict()
        for row in rows:
            groups.setdefault(row["excess"], []).append(row)
        points = []
        for group in groups.values():
            meter = StepMeter(float(group[0]["t"]), max_s=1500)
            steady = False
            for row in group:
                if None in (row["es"], row["ee"], row["srpm"], row["erpm"]):
                    continue
                sample = {"x": row["srpm"] / row["erpm"], "d": row["ee"] - row["es"],
                          "eps_in": row["es"], "eps_out": row["ee"]}
                if attic is not None:
                    # T1 back from eps_in = (T2 - T1) / (T3 - T1); the loft stood at about 2 degrees.
                    share = row["es"] / 100.0
                    t1 = (row["t2"] - share * row["t3"]) / (1.0 - share)
                    sample.update(t2=row["t2"], t3=row["t3"], t_attic=attic, delta_t=row["t3"] - t1)
                meter.add(float(row["t"]), sample)
                steady = steady or meter.steady(float(row["t"]))
            point = meter.result(float(group[-1]["t"]), steady)
            self.assertIsNotNone(point)
            point["supply_percent"] = group[-1]["sp"]
            points.append(point)
        return points

    def test_real_log(self):
        points = self.points()
        self.assertEqual([p["supply_percent"] for p in points], [39, 36, 35])
        self.assertEqual([p["steady"] for p in points], [True, True, False])  # the last step ran 5 min
        self.assertTrue(all(p["d"] > 2.0 for p in points))  # still more supply than extract at every step
        fit = fit_zero(points, ratio_in_use=1.5, excess_percent=5.0)
        # The line crosses zero far below the tested supply: at about x = 0.54 (supply about 27 % at
        # extract 70 %, a duct ratio about 1.8, beyond what the balance may use and its 35-point limit).
        self.assertEqual(fit["status"], "outside")
        self.assertAlmostEqual(fit["zero_x"], 0.54, delta=0.05)
        # The temperatures moved about 5 times less than the energy balance predicts.
        self.assertLess(fit["slope"] * fit["zero_x"] / 88.0, 0.35)
        # The adaptive search goes on down, past the balance's 35-point limit but above the floor.
        owner_curve = {"rpm_at_0": 556.2, "rpm_per_percent": 23.99}
        percent, why = next_setting(points, 70, owner_curve, [39, 36, 35])
        self.assertEqual(why, "next")
        self.assertTrue(supply_limits(70, owner_curve)[0] <= percent < 35)
        report = build_report(fit, points, now=0.0, ratio_old=1.5, end_reason="max_steps")
        self.assertEqual(report["kind"], "possible_fault")
        self.assertTrue(any("mindre end forventet" in finding["seen"] for finding in report["findings"]))
        self.assertIn("ikke selve luftmængden", report["method_note"])

    def test_real_log_on_the_cold_loft(self):
        # With the loft at 2 degrees the warm air in the unit is about 18 K above it: the casing loss
        # (T1 + T3 - T2 - T4 was about 0.5-0.7 K, some 50-90 W) is as big as the imbalance sought, and
        # three settings 4 % apart cannot tell the two apart. No fix is offered.
        points = self.points(attic=2.0)
        casing = loss_fit(points)
        self.assertTrue(casing["cold_attic"])
        self.assertFalse(casing["separable"], casing)
        fit = correct_for_casing(fit_zero(points, ratio_in_use=1.5, excess_percent=5.0), points)
        self.assertTrue(fit["casing_unresolved"])
        report = build_report(fit, points, now=0.0, ratio_old=1.5, end_reason="max_steps")
        self.assertFalse(report["fix_allowed"])
        self.assertTrue(any("kabinettet" in finding["seen"] for finding in report["findings"]))
        self.assertTrue(all(finding["causes"][0].startswith("varmetab gennem kabinettet") for finding in report["findings"]
                            if "kabinettet" in finding["seen"] or "mindre end forventet" in finding["seen"]))


if __name__ == "__main__":
    unittest.main()
