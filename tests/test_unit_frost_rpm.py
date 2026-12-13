"""The unit's own frost protection seen on the supply fan's rpm (1.14.0-beta.22).

Live 2026-12-10: T1 -0.5 °C, T4 1.4-2.4 °C. Register 67 read back the Pi's
17/18/19/29 %, but the supply fan sat at ~885 rpm (about 14 %) while the
extract fan followed its percent. Diagnostics raised fan_speed_mismatch.
"""
import sys
import tempfile
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gateway"))

import dantherm_gateway  # noqa: E402
from controller_core import HardwareAdapter  # noqa: E402
from controller_runtime import ControllerRuntime  # noqa: E402
from diagnostics import ALARM_DELAYS, RPM_STEADY_SECONDS, Diagnostics  # noqa: E402
from unit_frost import (ENTER_SECONDS, EXIT_SECONDS, SupplyFrostDetector, expected_supply_rpm,  # noqa: E402
                        polluted_supply_refs, reference_line)

# The learned references of the unit (diagnostics.json, 2026-12-10), both fans on one line.
REFS = {
    "extract:25": {"v": 1156.0, "n": 500.0}, "extract:40": {"v": 1516.0, "n": 500.0},
    "extract:55": {"v": 1875.0, "n": 500.0}, "extract:70": {"v": 2235.0, "n": 500.0},
    "extract:85": {"v": 2596.0, "n": 500.0},
    "supply:17": {"v": 958.0, "n": 500.0}, "supply:26": {"v": 1180.0, "n": 500.0},
    "supply:50": {"v": 1756.0, "n": 500.0},
    # Learned while the frost protection held the fan back.
    "supply:19": {"v": 772.0, "n": 229.0}, "supply:29": {"v": 891.0, "n": 46.0},
}


def frost_feed(**extra):
    feed = dict(supply_percent=19, supply_rpm=885, extract_percent=40, extract_rpm=1513,
                t1=-0.5, t4=1.6, quiet=False, rpm_ref=REFS)
    feed.update(extra)
    return feed


def run(detector, seconds, step=10.0, start=0.0, **extra):
    t, result = start, None
    while t <= start + seconds:
        result = detector.update(now=t, **frost_feed(**extra))
        t += step
    return result, t


def test_reference_line_comes_from_the_extract_fan():
    line = reference_line(REFS)
    assert line["learned"] is True
    assert abs(line["rpm_at_0"] - 556) < 3 and abs(line["rpm_per_percent"] - 24) < 0.1
    # The supply fan's own speed is used when it agrees with the line, else the line.
    assert expected_supply_rpm(17, line, REFS) == 958.0
    assert abs(expected_supply_rpm(19, line, REFS) - 1012) < 3
    assert sorted(polluted_supply_refs(REFS)) == ["supply:19", "supply:29"]


def test_held_back_supply_fan_in_the_cold_is_recognised_with_its_real_percent():
    detector = SupplyFrostDetector()
    result, _ = run(detector, ENTER_SECONDS - 20)
    assert result["active"] is False            # not before it has held for 3 minutes
    result, t = run(detector, 40, start=ENTER_SECONDS - 10)
    assert result["active"] is True and result["supply_percent"] == 14
    # 29 % (fan level 3) gives the same held speed: still frost, still about 14 %.
    result, t = run(detector, 60, start=t, supply_percent=29, supply_rpm=889, extract_percent=55, extract_rpm=1875)
    assert result["active"] is True and result["supply_percent"] == 14
    # T4 rises, the unit lets the fan go: over after the exit hold.
    result, t = run(detector, EXIT_SECONDS - 20, start=t, supply_rpm=1010)
    assert result["active"] is True
    result, t = run(detector, 40, start=t, supply_rpm=1010)
    assert result["active"] is False and result["supply_percent"] is None


def test_warm_exhaust_ends_it_at_once_and_never_starts_it():
    detector = SupplyFrostDetector()
    run(detector, ENTER_SECONDS + 20)
    assert detector.active is True
    result = detector.update(now=500.0, **frost_feed(t4=6.5))
    assert result["active"] is False
    result, _ = run(detector, 600, start=600.0, t4=8.0, t1=5.0)
    assert result["active"] is False


def test_no_frost_when_the_extract_fan_is_off_too_or_the_fan_is_quiet():
    detector = SupplyFrostDetector()
    # Both fans slow: not the frost protection (a supply-only hold), so not hidden as such.
    result, _ = run(detector, 600, extract_rpm=1200)
    assert result["active"] is False
    result, _ = run(detector, 600, start=1000.0, quiet=True)
    assert result["active"] is False
    # A small deficit (normal spread) is not a hold.
    result, _ = run(detector, 600, start=2000.0, supply_rpm=990)
    assert result["active"] is False


class _FakeGateway:
    def __init__(self, written):
        self.state = {}
        self.written_fan_pair = written

    def publish(self, key, value, **_kwargs):
        self.state[key] = value


def test_gateway_reports_the_rpm_hold_with_the_readback_one():
    update = dantherm_gateway.Gateway.update_unit_frost_protection
    gw = _FakeGateway((40, 19))
    gw.state.update(unit_frost_rpm=True, unit_frost_rpm_percent=14)
    # The readback matches the write: no readback hold, but the rpm hold is published.
    assert update(gw, (40, 19)) is False
    assert gw.state["unit_frost_protection"] is True and gw.state["unit_frost_supply_percent"] == 14
    gw.state["unit_frost_rpm"] = False
    update(gw, (40, 19))
    assert gw.state["unit_frost_protection"] is False and gw.state["unit_frost_supply_percent"] is None
    # The readback hold still wins with its own percent.
    gw.state["unit_frost_rpm"] = True
    assert update(gw, (40, 12)) is True
    assert gw.state["unit_frost_supply_percent"] == 12


def _runtime(tmp_path, gateway):
    runtime = ControllerRuntime(gateway_state=gateway, hardware=HardwareAdapter(), state_path=tmp_path / "c.json")
    runtime.diagnostics.rpm_ref = {k: dict(v) for k, v in REFS.items()}
    return runtime


def test_runtime_sets_the_shared_state_and_a_plain_text(tmp_path):
    gateway = {"fan_supply_percent": 19, "fan_supply_rpm": 885, "fan_extract_percent": 40,
               "fan_extract_rpm": 1513, "outdoor_temp": -0.5, "exhaust_temp": 1.6}
    runtime = _runtime(tmp_path, gateway)
    runtime.engine.last_applied["fan_pair"] = (40, 19)
    for t in range(0, int(ENTER_SECONDS) + 30, 10):
        runtime._update_unit_frost(1000.0 + t)
    assert gateway["unit_frost_protection"] is True
    assert gateway["unit_frost_supply_percent"] == 14 and gateway["unit_frost_source"] == "rpm"
    text = runtime._unit_frost_text()
    assert text.startswith("Anlæggets frostsikring skruer ned for tilluften")
    assert "ca. 14 % i stedet for 19 %" in text
    # No fan-curve point and no balance sample from the held supply fan.
    runtime._learn_fan_curve(2000.0)
    runtime._learn_fan_curve(2100.0)
    assert 19 not in runtime._fan_points


def test_runtime_frost_off_in_mild_weather(tmp_path):
    gateway = {"fan_supply_percent": 19, "fan_supply_rpm": 885, "fan_extract_percent": 40,
               "fan_extract_rpm": 1513, "outdoor_temp": 8.0, "exhaust_temp": 9.0}
    runtime = _runtime(tmp_path, gateway)
    for t in range(0, 600, 10):
        runtime._update_unit_frost(1000.0 + t)
    assert gateway["unit_frost_protection"] is False and gateway["unit_frost_supply_percent"] is None
    assert runtime._unit_frost_text() is None


def _diag_state(supply_pct, supply_rpm, unit_frost, extract_rpm=1516.0):
    return {"outdoor_temperature": -0.5, "extract_temperature": 21.0, "exhaust_temperature": 1.6,
            "actual_supply_before_heater_temperature": 18.0, "actual_bypass": False, "rs485_healthy": True,
            "actual_fan_supply_percent": supply_pct, "actual_fan_supply_rpm": supply_rpm,
            "actual_fan_extract_percent": 40, "actual_fan_extract_rpm": extract_rpm,
            "actual_unit_frost_protection": unit_frost}


def _diag_run(diag, state, seconds, start):
    result, t = None, start
    while t <= start + seconds:
        result = diag.update(state, t)
        t += 10.0
    return result


def _codes(result):
    return [a["code"] for a in result["diagnostics_alarms"]]


def test_diagnostics_no_mismatch_while_the_unit_holds_the_supply_back():
    diag = Diagnostics()
    diag.rpm_ref = {k: dict(v) for k, v in REFS.items() if k != "supply:19"}
    diag.rpm_ref["supply:17"] = {"v": 958.0, "n": 500.0}
    span = RPM_STEADY_SECONDS + ALARM_DELAYS["fan_speed_mismatch"] + 60
    result = _diag_run(diag, _diag_state(17, 885.0, True), span, 1_000_000.0)
    assert "fan_speed_mismatch" not in _codes(result)
    assert result["fan_check_note"].startswith("Anlæggets frostsikring skruer ned for tilluften")


def test_diagnostics_still_alarms_a_slow_supply_fan_without_frost_and_a_slow_extract_fan():
    diag = Diagnostics()
    diag.rpm_ref = {k: dict(v) for k, v in REFS.items()}
    span = RPM_STEADY_SECONDS + ALARM_DELAYS["fan_speed_mismatch"] + 60
    result = _diag_run(diag, _diag_state(17, 800.0, False), span, 1_000_000.0)
    assert "fan_speed_mismatch" in _codes(result) and result["fan_check_note"] is None
    # The frost hold only exempts the supply fan: a slow extract fan still alarms.
    diag = Diagnostics()
    diag.rpm_ref = {k: dict(v) for k, v in REFS.items()}
    result = _diag_run(diag, _diag_state(17, 885.0, True, extract_rpm=1250.0), span, 2_000_000.0)
    assert "fan_speed_mismatch" in _codes(result)


def test_diagnostics_drops_supply_speeds_learned_during_the_hold():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "diagnostics.json"
        clean = {"supply:18": {"v": 894.0, "n": 1.0}, "supply:17": {"v": 959.0, "n": 1.0}}
        path.write_text(json.dumps({"rpm_reference": REFS, "clean_rpm_reference": clean}), encoding="utf-8")
        diag = Diagnostics(path)
    assert "supply:19" not in diag.rpm_ref and "supply:29" not in diag.rpm_ref
    assert "supply:17" in diag.rpm_ref and "extract:40" in diag.rpm_ref
    assert "supply:18" not in diag.clean_rpm_ref and "supply:17" in diag.clean_rpm_ref


def test_a_nearly_stopped_supply_fan_is_a_fault_not_frost_protection():
    detector = SupplyFrostDetector()
    result, _ = run(detector, ENTER_SECONDS + 60, supply_percent=40, supply_rpm=250)
    assert result["active"] is False


# --- 1.14.0-beta.24: register 8 (status code) first, the speed as the reserve -----------------------------------
from unit_frost import MAX_DEFICIT, STATUS_FROST, STATUS_NORMAL, combine, status_frost, supply_hold  # noqa: E402


def test_status_code_values():
    assert status_frost(STATUS_FROST) is True and status_frost(5.0) is True
    assert status_frost(STATUS_NORMAL) is False
    assert status_frost(None) is None and status_frost(7) is None and status_frost(True) is None
    assert status_frost(5.5) is None


def test_combine_status_first_rpm_as_reserve_and_the_fault_guard():
    hold = supply_hold(34, 910, REFS)
    assert hold["percent"] == 15 and 0.3 < hold["deficit"] < MAX_DEFICIT
    rpm_on = {"active": True, "supply_percent": 14}
    rpm_off = {"active": False, "supply_percent": None}
    on = combine(5, rpm_off, hold)
    assert (on["active"], on["source"], on["supply_percent"], on["status"]) == (True, "status", 15, True)
    # Back to 2: over at once, while the speed detector still waits out its exit time.
    off = combine(2, rpm_on, hold)
    assert (off["active"], off["source"], off["supply_percent"], off["rpm"]) == (False, None, None, True)
    # No code, or one not seen before: the speed decides.
    for code in (None, 7):
        res = combine(code, rpm_on, hold)
        assert (res["active"], res["source"], res["supply_percent"]) == (True, "rpm", 14)
    # A supply fan far below even the frost speed is a fault, also with code 5.
    stalled = supply_hold(40, 250, REFS)
    res = combine(5, rpm_off, stalled)
    assert res["active"] is False and res["fan_fault"] is True


def _frost_gateway(**extra):
    gateway = {"fan_supply_percent": 34, "fan_supply_rpm": 910, "fan_extract_percent": 40,
               "fan_extract_rpm": 1513, "outdoor_temp": -0.5, "exhaust_temp": 1.6}
    gateway.update(extra)
    return gateway


def test_runtime_status_code_starts_and_ends_it_at_once(tmp_path):
    # Live 2026-12-11 04:08: code 5 -> 2 in the same minute the supply speed came back; the speed detector
    # needed ~2 min more. And after a restart the speed detector needs 3 min to start; code 5 is there at once.
    gateway = _frost_gateway(status_code=5)
    runtime = _runtime(tmp_path, gateway)
    runtime.engine.last_applied["fan_pair"] = (40, 34)
    runtime._update_unit_frost(1000.0)
    assert gateway["unit_frost_protection"] is True and gateway["unit_frost_source"] == "status"
    assert gateway["unit_frost_supply_percent"] == 15
    assert gateway["unit_frost_rpm"] is False  # the speed alone would still wait
    for t in range(10, int(ENTER_SECONDS) + 30, 10):
        runtime._update_unit_frost(1000.0 + t)
    assert gateway["unit_frost_rpm"] is True
    snap = runtime.snapshot()
    assert snap["actual_unit_frost_status_flag"] is True and snap["actual_unit_frost_by_rpm"] is True
    assert snap["actual_unit_frost_source"] == "status"
    # The unit lets go: code 2 and the speed back.
    gateway.update(status_code=2, fan_supply_rpm=1372)
    runtime._update_unit_frost(1300.0)
    assert gateway["unit_frost_protection"] is False and gateway["unit_frost_supply_percent"] is None
    assert gateway["unit_frost_source"] is None
    assert runtime._effective_supply_percent(gateway) == 34


def test_runtime_status_code_with_a_stalled_fan_is_a_fault(tmp_path):
    gateway = _frost_gateway(status_code=5, fan_supply_percent=40, fan_supply_rpm=250)
    runtime = _runtime(tmp_path, gateway)
    runtime._update_unit_frost(1000.0)
    assert gateway["unit_frost_protection"] is False and gateway["unit_frost_fan_fault"] is True


def test_runtime_without_status_code_keeps_the_speed_detector(tmp_path):
    gateway = _frost_gateway(fan_supply_percent=19, fan_supply_rpm=885)
    runtime = _runtime(tmp_path, gateway)
    runtime._update_unit_frost(1000.0)
    assert gateway["unit_frost_protection"] is False
    for t in range(10, int(ENTER_SECONDS) + 30, 10):
        runtime._update_unit_frost(1000.0 + t)
    assert gateway["unit_frost_protection"] is True and gateway["unit_frost_source"] == "rpm"


def test_the_afterheat_sees_the_real_supply_while_the_unit_holds_it_back(tmp_path):
    # Live 2026-12-11 00:10-01:10: 34 % written, ~910 rpm (about 15 %) real; the coil model took the written 34 %.
    gateway = _frost_gateway(status_code=5)
    runtime = _runtime(tmp_path, gateway)
    runtime._update_unit_frost(1000.0)
    assert runtime._effective_supply_percent(gateway) == 15.0
    values = runtime._afterheat_inputs()
    assert values["fan_supply"] == 15.0 and values["unit_frost"] is True


def test_gateway_publishes_the_combined_hold():
    update = dantherm_gateway.Gateway.update_unit_frost_protection
    gw = _FakeGateway((40, 34))
    gw.state.update(unit_frost_rpm=False, unit_frost_held=True, unit_frost_held_percent=15)
    assert update(gw, (40, 34)) is False
    assert gw.state["unit_frost_protection"] is True and gw.state["unit_frost_supply_percent"] == 15
    gw.state.update(unit_frost_rpm=True, unit_frost_held=False, unit_frost_held_percent=None)
    update(gw, (40, 34))
    assert gw.state["unit_frost_protection"] is False  # code 2 wins over a lagging speed detector


def test_status_5_high_boost_at_737_rpm_is_frost_not_fault_and_zero_rpm_is_fault():
    # Live 2026-12-12 23:13: 54 % written during frost hold at ~737-740 rpm must stay frost, not fan fault.
    rpm_off = {"active": False, "supply_percent": None}
    held_high_boost = supply_hold(54, 737, REFS)
    assert held_high_boost is not None and held_high_boost["deficit"] > MAX_DEFICIT
    res = combine(5, rpm_off, held_high_boost)
    assert res["active"] is True and res["fan_fault"] is False and res["supply_percent"] == 8
    # A completely stopped fan (0 rpm) during status 5 must be flagged as a fan fault, never hidden as frost.
    stopped = supply_hold(34, 0, REFS)
    assert stopped is not None
    res_zero = combine(5, rpm_off, stopped)
    assert res_zero["active"] is False and res_zero["fan_fault"] is True
