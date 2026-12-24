import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "gateway"))

from diagnostics import Diagnostics

T0 = datetime(2026, 1, 15, 12, 0).timestamp()


def winter(**extra):
    s = {"outdoor_temperature": -5.0, "extract_temperature": 22.0, "exhaust_temperature": 2.0,
         "actual_supply_before_heater_temperature": 18.0, "supply_recovery_percent": 85.0,
         "actual_bypass": False, "rs485_healthy": True, "effective_level": 2,
         "supply_airflow_estimate_m3h": 120.0, "unit_power_w": 30.0,
         "recovered_heat_w": 900.0, "afterheat_power_w": 100.0, "filter_life_percent": 80}
    s.update(extra)
    return s


class DiagnosticsTest(unittest.TestCase):
    def test_frost_is_raised_only_after_its_delay_and_clears(self):
        d = Diagnostics()
        r = d.update(winter(exhaust_temperature=0.0), T0)
        self.assertEqual(r["frost_state"], "risk")
        self.assertEqual(r["diagnostics_alarm_count"], 0)
        r = d.update(winter(exhaust_temperature=0.0), T0 + 301)
        self.assertEqual([a["code"] for a in r["diagnostics_alarms"]], ["frost_risk"])
        # The unit handles exchanger frost itself: info only (no mail, status only info).
        self.assertEqual(r["diagnostics_alarms"][0]["severity"], "info")
        self.assertEqual(r["diagnostics_status"], "info")
        r = d.update(winter(), T0 + 310)
        self.assertEqual(r["frost_state"], "watch")
        # The alarm holds until the condition has been gone for a while (no flapping).
        self.assertEqual(r["diagnostics_alarm_count"], 1)
        r = d.update(winter(), T0 + 310 + 301)
        self.assertEqual(r["diagnostics_alarm_count"], 0)

    def test_low_recovery_and_bus_alarm(self):
        d = Diagnostics()
        d.update(winter(supply_recovery_percent=50.0, rs485_healthy=False), T0)
        r = d.update(winter(supply_recovery_percent=50.0, rs485_healthy=False), T0 + 1801)
        codes = {a["code"] for a in r["diagnostics_alarms"]}
        self.assertIn("recovery_low", codes)
        self.assertIn("bus_unhealthy", codes)
        self.assertEqual(r["diagnostics_status"], "critical")

    def test_no_recovery_alarms_in_mild_weather(self):
        d = Diagnostics()
        d.update(winter(outdoor_temperature=18.0, supply_recovery_percent=10.0), T0)
        r = d.update(winter(outdoor_temperature=18.0, supply_recovery_percent=10.0), T0 + 7200)
        self.assertEqual(r["diagnostics_alarm_count"], 0)

    def test_afterheat_no_lift_ignores_air_already_at_setpoint(self):
        d = Diagnostics()
        s = winter(actual_afterheat=True, afterheat_lift=-0.02, corrected_t2_temperature=25.8,
                   actual_afterheat_setpoint=20)
        d.update(s, T0)
        r = d.update(s, T0 + 1900)
        self.assertNotIn("afterheat_no_lift", {a["code"] for a in r["diagnostics_alarms"]})

    def test_afterheat_no_lift_raised_when_air_stays_cold(self):
        d = Diagnostics()
        s = winter(actual_afterheat=True, afterheat_lift=0.1, corrected_t2_temperature=14.0,
                   actual_afterheat_setpoint=20)
        d.update(s, T0)
        r = d.update(s, T0 + 1900)
        self.assertIn("afterheat_no_lift", {a["code"] for a in r["diagnostics_alarms"]})

    def test_bypass_not_closing(self):
        d = Diagnostics()
        s = winter(actual_supply_before_heater_temperature=-3.0, actual_bypass_request="off")
        d.update(s, T0)
        r = d.update(s, T0 + 1201)
        self.assertIn("bypass_not_closing", {a["code"] for a in r["diagnostics_alarms"]})

    def test_sfp_reference_and_filter_clogging(self):
        d = Diagnostics()
        t = T0
        gears = {"actual_fan_extract_percent": 45, "actual_fan_supply_percent": 34}
        # Fresh filters (unit counter at hour 2): the clean power is learned per gear pair.
        for _ in range(90):
            t += 10
            r = d.update(winter(filter_hours_since_change=2, **gears), t)
        self.assertEqual(r["specific_fan_power"], 900)
        self.assertEqual(r["filter_power_ratio"], 1.0)
        self.assertTrue(r["filter_reference_learning"])
        self.assertEqual(r["filter_reference_gears"], "45/34")
        # Weeks later the same gears draw 20 % less: the filter is clogging.
        for _ in range(460):
            t += 10
            r = d.update(winter(filter_hours_since_change=900, unit_power_w=24.0, **gears), t)
        self.assertAlmostEqual(r["filter_power_change_percent"], -20.0, places=1)
        self.assertFalse(r["filter_reference_learning"])
        self.assertIn("filter_clogging", {a["code"] for a in r["diagnostics_alarms"]})
        # Other gears have no reference yet and say nothing.
        r = d.update(winter(filter_hours_since_change=900, actual_fan_extract_percent=70, actual_fan_supply_percent=55), t + 10)
        self.assertIsNone(r["filter_power_ratio"])
        # Filter change on the unit: the counter starts again and so does the reference.
        r = d.update(winter(filter_hours_since_change=0, **gears), t + 20)
        self.assertEqual(d.filter_reference, {})
        self.assertIsNone(r["filter_power_ratio"])

    def test_unit_frost_protection_is_not_a_clogged_filter(self):
        d = Diagnostics()
        t = T0
        gears = {"actual_fan_extract_percent": 40, "actual_fan_supply_percent": 39}
        for _ in range(40):
            t += 10
            d.update(winter(filter_hours_since_change=2, **gears), t)
        # The unit's frost protection slows the supply fan: much less power at the same gears.
        for _ in range(460):
            t += 10
            r = d.update(winter(filter_hours_since_change=900, unit_power_w=20.0,
                                actual_unit_frost_protection=True, **gears), t)
        self.assertIsNone(r["filter_power_change_percent"])
        self.assertNotIn("filter_clogging", {a["code"] for a in r["diagnostics_alarms"]})

    def test_filter_reference_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "diagnostics.json"
            d = Diagnostics(path)
            gears = {"actual_fan_extract_percent": 20, "actual_fan_supply_percent": 13}
            for step in range(85):
                d.update(winter(filter_hours_since_change=1, unit_power_w=12.9, **gears), T0 + step * 10)
            d.save()
            again = Diagnostics(path)
            self.assertAlmostEqual(again.filter_reference["20/13"]["w"], 12.9, places=3)
            self.assertEqual(again.filter_hours, 1)

    def test_energy_is_integrated_persisted_and_resets_daily(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "diagnostics.json"
            d = Diagnostics(path)
            d.update(winter(), T0)
            r = d.update(winter(), T0 + 36)  # 36 s at 900 W = 9 Wh
            self.assertAlmostEqual(r["recovered_energy_kwh"], 0.009, places=4)
            self.assertAlmostEqual(d.today["unit_kwh"], 0.0003, places=6)
            self.assertEqual(r["recovery_factor"], None)
            d.save()
            again = Diagnostics(path)
            r = again.update(winter(), T0 + 86400)
            self.assertAlmostEqual(r["recovered_energy_kwh"], 0.009, places=4)
            self.assertEqual(r["recovered_energy_today_kwh"], 0.0)

    def test_nothing_breaks_without_data(self):
        r = Diagnostics().update({}, T0)
        self.assertEqual(r["frost_state"], "unknown")
        self.assertIsNone(r["specific_fan_power"])
        self.assertEqual(r["diagnostics_status"], "ok")

    def test_balance_shift_40_28_to_40_25_does_not_cause_false_filter_saturation(self):
        d = Diagnostics()
        t = T0
        # Clean filters learned at 40/28 (28.0 W)
        for _ in range(85):
            t += 10
            r = d.update(winter(filter_hours_since_change=10, unit_power_w=28.0,
                                actual_fan_extract_percent=40, actual_fan_supply_percent=28), t)
        self.assertEqual(r["filter_trend_status"], "learning")
        # 500 hours later air balance shifts to 40/25 with 27.6 W (would look like false saturation with cubic scaling).
        # First 15 samples (150 s < settle) are ignored after the gear change.
        for _ in range(15):
            t += 10
            r = d.update(winter(filter_hours_since_change=500, unit_power_w=35.0,
                                actual_fan_extract_percent=40, actual_fan_supply_percent=25), t)
        self.assertEqual(d.filter_window, [])
        self.assertIsNone(r["filter_power_change_percent"])
        # After settling + robust median window (with a spike included), 40/25 learns its own ref without false saturation.
        for i in range(65):
            t += 10
            watts = 55.0 if i == 10 else 27.6
            r = d.update(winter(filter_hours_since_change=500, unit_power_w=watts,
                                actual_fan_extract_percent=40, actual_fan_supply_percent=25), t)
        self.assertEqual(r["filter_reference_gears"], "40/25")
        self.assertAlmostEqual(r["filter_power_change_percent"], 0.0, places=1)
        self.assertIsNone(r["filter_saturation_percent"])
        self.assertEqual(r["filter_trend_status"], "relative")
        self.assertEqual(r["filter_saturation_source"], "power_later_ref")
        self.assertNotIn("filter_clogging", {a["code"] for a in r["diagnostics_alarms"]})

    def test_rpm_filter_saturation_without_power_meter(self):
        d = Diagnostics()
        t = T0
        for _ in range(40):
            t += 10
            d.update(winter(filter_hours_since_change=5, unit_power_w=None,
                            actual_fan_extract_percent=55, actual_fan_extract_rpm=1880,
                            actual_fan_supply_percent=26, actual_fan_supply_rpm=1180), t)
        # Later without power meter, RPM shifts by ~4 % at the same PWM % (below 8 % fan fault alarm)
        for _ in range(40):
            t += 10
            r = d.update(winter(filter_hours_since_change=600, unit_power_w=None,
                                actual_fan_extract_percent=55, actual_fan_extract_rpm=1955,
                                actual_fan_supply_percent=26, actual_fan_supply_rpm=1227), t)
        self.assertEqual(r["filter_saturation_source"], "rpm")
        self.assertGreater(r["filter_saturation_percent"], 50.0)
        self.assertIsNotNone(r["filter_rpm_change_percent"])

    def test_recovery_trend_status_and_drop_exposed(self):
        d = Diagnostics()
        # Populate 15 days: older days at 92 %, last 7 days at 89.5 % (2.5 %-pt drop -> "watch")
        for day_offset in range(15):
            ts = T0 + day_offset * 86400
            target_eff = 92.0 if day_offset < 8 else 89.5
            # T3=21, T1=1 -> span=20. T4 = 21 - 20*(eff/100)
            t4 = 21.0 - 20.0 * (target_eff / 100.0)
            for sample in range(10):
                r = d.update(winter(outdoor_temperature=1.0, extract_temperature=21.0,
                                    exhaust_temperature=t4, supply_recovery_percent=target_eff),
                             ts + sample * 60)
        self.assertEqual(r["recovery_trend_status"], "watch")
        self.assertAlmostEqual(r["recovery_trend_drop_pct"], 2.5, places=1)

    def test_recovery_trend_skips_unit_frost_protection(self):
        d = Diagnostics()
        for sample in range(200):
            r = d.update(winter(supply_recovery_percent=95.0, actual_unit_frost_protection=True), T0 + sample * 60)
        self.assertEqual(d.recovery_days, {})

    def test_count_only_days_in_comparable_window(self):
        d = Diagnostics()
        for day in range(14):
            d._recovery_trend(T0 + day*86400, 84, True, False)
        for day in range(14, 18):
            for i in range(70):
                r = d.update(winter(actual_fan_extract_percent=40, actual_fan_supply_percent=25),
                             T0 + day*86400 + i*10)
            self.assertEqual(r["recovery_days_recorded"], day - 13)
            self.assertEqual(r["recovery_trend_status"], "collecting" if day < 17 else "normal")
        r = d.update(winter(actual_fan_extract_percent=40, actual_fan_supply_percent=25), T0+60*86400)
        self.assertEqual(r["recovery_days_recorded"], 1)

    def test_legacy_recovery_not_mixed_with_known_balance(self):
        d = Diagnostics()
        d._recovery_trend(T0, 94, True, False)
        d._recovery_trend(T0 + 1, 84, True, False, 0.625)
        self.assertFalse(d._day_balance_compatible("2026-01-14", 0.625))
        self.assertEqual(d.recovery_days["2026-01-15"], {"168": 1})

    def test_recovery_trend_ignores_balance_shift(self):
        d = Diagnostics()
        # 10 days at 40/28 with 92 % supply recovery, then 7 days at 40/25 with 86 % supply recovery.
        for day_offset in range(17):
            ts = T0 + day_offset * 86400
            if day_offset < 10:
                supply, eff = 28, 92.0
            else:
                supply, eff = 25, 86.0
            t4 = 21.0 - 20.0 * (eff / 100.0)
            for sample in range(10):
                r = d.update(winter(outdoor_temperature=1.0, extract_temperature=21.0,
                                    exhaust_temperature=t4, supply_recovery_percent=eff,
                                    actual_fan_extract_percent=40, actual_fan_supply_percent=supply),
                             ts + sample * 60)
        self.assertNotIn("recovery_trend", {a["code"] for a in r["diagnostics_alarms"]})
        self.assertEqual(r["recovery_trend_drop_pct"], 0.0)


if __name__ == "__main__":
    unittest.main()
