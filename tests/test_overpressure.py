"""1.14.0-beta.42: controlled overpressure while the fireplace mode runs (overpressure.py)."""
import importlib.machinery
import sys
import time
import types
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gateway"))

if "paho.mqtt.client" not in sys.modules:
    paho = types.ModuleType("paho")
    mqtt_package = types.ModuleType("paho.mqtt")
    mqtt_client = types.ModuleType("paho.mqtt.client")
    mqtt_client.__spec__ = importlib.machinery.ModuleSpec("paho.mqtt.client", loader=None)
    paho.mqtt = mqtt_package
    mqtt_package.client = mqtt_client
    sys.modules.update({"paho": paho, "paho.mqtt": mqtt_package, "paho.mqtt.client": mqtt_client})

import overpressure as op  # noqa: E402
from controller_core import ControllerEngine, ControllerError, ControllerState, HardwareAdapter  # noqa: E402
from controller_runtime import ControllerRuntime  # noqa: E402
from overpressure import OverpressureControl, OverpressureInputs  # noqa: E402

INPUTS = OverpressureInputs(enabled=True, target_pa=3.0, max_minutes=30, fireplace=True, pressure_pa=4.5,
                            base_supply=60, min_supply=30, max_supply=80)


def house(supply: int) -> float:
    """A simple house: extract stopped, the pressure follows the supply (60 % -> 4.5 Pa)."""
    return (supply - 30) * 0.15


def simulate(control, inputs, seconds, start=0.0, tick=2.0, model=house):
    """Run the regulator against the house model; returns [(time, pressure, supply wish)]."""
    trace = []
    t = start
    supply = control.supply if control.supply is not None else inputs.base_supply
    while t < start + seconds:
        pressure = model(supply)
        result = control.update(t, replace(inputs, pressure_pa=pressure))
        wish = result["overpressure_supply_wish"]
        supply = wish if wish is not None else inputs.base_supply
        trace.append((t, pressure, wish, result))
        t += tick
    return trace


# -- the regulator ----------------------------------------------------------------------------

def test_reaches_the_target_calmly():
    control = OverpressureControl()
    trace = simulate(control, INPUTS, 15 * 60)
    _t, pressure, wish, result = trace[-1]
    assert abs(pressure - 3.0) <= op.TOLERANCE_PA and result["overpressure_status"] == "holding"
    assert result["overpressure_active"] is True
    supplies = [w for _t, _p, w, _r in trace if w is not None]
    steps = [b - a for a, b in zip(supplies, supplies[1:]) if b != a]
    assert all(-op.MAX_STEP_PERCENT <= step < 0 for step in steps)  # only down, never back and forth
    changes = [t for (t, _p, w, _r), (_t2, _p2, w2, _r2) in zip(trace, trace[1:]) if w2 != w]
    assert all(b - a >= op.ADJUST_INTERVAL_S for a, b in zip(changes, changes[1:]))  # rate limited


def test_a_sensitive_house_does_not_swing():
    # One percentage point moves the pressure 1.5 Pa: no supply value lands within 0.5 Pa of 3 Pa.
    control = OverpressureControl()
    trace = simulate(control, INPUTS, 30 * 60, model=lambda s: 3.0 + (s - 50.5) * 1.5)
    supplies = [w for _t, _p, w, _r in trace if w is not None]
    steps = [b - a for a, b in zip(supplies, supplies[1:]) if b != a]
    reversals = sum(1 for a, b in zip(steps, steps[1:]) if (a > 0) != (b > 0))
    assert reversals <= 1 and len(steps) <= 8
    assert abs(trace[-1][1] - 3.0) <= op.REVERSAL_TOLERANCE_PA and trace[-1][3]["overpressure_status"] == "holding"


def test_raises_slowly_when_there_is_too_little_overpressure():
    control = OverpressureControl()
    inputs = replace(INPUTS, base_supply=40)  # 1.5 Pa by itself
    trace = simulate(control, inputs, 20 * 60)
    assert abs(trace[-1][1] - 3.0) <= op.TOLERANCE_PA
    assert max(w for _t, _p, w, _r in trace if w is not None) <= inputs.max_supply


def test_over_5_pa_always_goes_down():
    control = OverpressureControl()
    # A very tight house: 9 Pa at the fireplace's own supply, still 6 Pa at the lowest step.
    trace = simulate(control, replace(INPUTS, target_pa=5.0), 5 * 60, model=lambda s: 6.0 + (s - 30) * 0.1)
    assert trace[0][3]["overpressure_status"] == "too_high"
    supplies = [w for _t, _p, w, _r in trace if w is not None]
    assert supplies[0] == 60 - op.FAST_STEP_PERCENT
    assert supplies == sorted(supplies, reverse=True)
    # Below the lowest step if it must, but never off (0 would be the standby pattern).
    assert supplies[-1] == op.ABSOLUTE_MIN_SUPPLY_PERCENT


def test_stops_after_max_minutes_and_gives_the_supply_back():
    control = OverpressureControl()
    inputs = replace(INPUTS, max_minutes=10)
    trace = simulate(control, inputs, 9 * 60)
    assert trace[-1][2] is not None
    result = control.update(10 * 60 + 1, replace(inputs, pressure_pa=3.0))
    assert result["overpressure_status"] == "max_time" and result["overpressure_supply_wish"] is None
    assert "Stoppet efter 10 min" in result["overpressure_text"]
    # Stays stopped while the same fireplace runs, also with a fresh value far off the target.
    assert control.update(20 * 60, replace(inputs, pressure_pa=4.9))["overpressure_supply_wish"] is None
    # The next fireplace starts afresh.
    control.update(21 * 60, replace(inputs, fireplace=False))
    assert control.update(22 * 60, replace(inputs, pressure_pa=4.9))["overpressure_supply_wish"] == 58


def test_stops_when_the_fireplace_ends():
    control = OverpressureControl()
    simulate(control, INPUTS, 3 * 60)
    assert control.supply is not None
    result = control.update(200.0, replace(INPUTS, fireplace=False))
    assert result["overpressure_supply_wish"] is None and result["overpressure_status"] == "waiting_fireplace"
    assert control.started_at is None


def test_nothing_happens_without_a_measurement():
    control = OverpressureControl()
    for t in range(0, 600, 2):
        result = control.update(float(t), replace(INPUTS, pressure_pa=None))
        assert result["overpressure_supply_wish"] is None
    assert result["overpressure_status"] == "no_measurement" and control.started_at is None


def test_a_lost_measurement_holds_then_gives_the_supply_back():
    control = OverpressureControl()
    simulate(control, INPUTS, 120)
    held = control.supply
    assert held is not None and held < 60
    for t in range(120, 120 + int(op.NO_MEASUREMENT_RELEASE_S), 2):
        result = control.update(float(t), replace(INPUTS, pressure_pa=None))
        assert result["overpressure_supply_wish"] == held  # no change without a value
    result = control.update(120 + op.NO_MEASUREMENT_RELEASE_S + 1, replace(INPUTS, pressure_pa=None))
    assert result["overpressure_supply_wish"] is None


@pytest.mark.parametrize("change, status", [
    ({"enabled": False}, "off"),
    ({"standby": True}, "standby"),
    ({"bonfire": True}, "bonfire"),
    ({"writes_allowed": False}, "panel"),
    ({"supported": False}, "unsupported"),
    ({"base_supply": None}, "waiting_base"),
])
def test_never_acts_when_it_must_not(change, status):
    control = OverpressureControl()
    result = control.update(0.0, replace(INPUTS, **change))
    assert result["overpressure_supply_wish"] is None and result["overpressure_status"] == status
    assert result["overpressure_active"] is False


def test_frost_and_cold_supply_never_raise():
    for change in ({"frost": True}, {"cold_supply": True}):
        control = OverpressureControl()
        trace = simulate(control, replace(INPUTS, base_supply=40, **change), 5 * 60)
        assert all(w is None for _t, _p, w, _r in trace)
        assert "skrues ikke op" in trace[-1][3]["overpressure_text"]
    # Raised before the frost lock engaged: back to the fireplace's own supply.
    control = OverpressureControl()
    simulate(control, replace(INPUTS, base_supply=40), 10 * 60)
    assert control.supply > 40
    trace = simulate(control, replace(INPUTS, base_supply=40, frost=True), 10 * 60, start=10 * 60)
    assert trace[-1][2] == 40


# -- the engine sends the wish with the fireplace ----------------------------------------------

class Recorder:
    def __init__(self):
        self.calls = []

    def adapter(self):
        def record(name):
            return lambda *args: self.calls.append((name, *args))
        return HardwareAdapter(write_fan_pair=record("fan_pair"), set_bypass=record("bypass"),
                               set_fireplace=record("fireplace"), set_afterheat_setpoint=record("afterheat"),
                               set_standby=record("standby"), set_fireplace_supply=record("fireplace_supply"))


def test_engine_sends_the_supply_only_during_the_fireplace(tmp_path):
    recorder = Recorder()
    engine = ControllerEngine(ControllerState(tmp_path / "c.json"), recorder.adapter())
    engine.apply()
    assert not [c for c in recorder.calls if c[0] == "fireplace_supply"]  # never asked: never sent
    engine.config.configure({"fireplace": True})
    engine.fireplace_supply_wish = 45
    engine.apply()
    names = [c[0] for c in recorder.calls]
    assert names.index("fireplace") < names.index("fireplace_supply")
    assert ("fireplace_supply", 45) in recorder.calls
    engine.fireplace_supply_wish = 45
    recorder.calls.clear()
    engine.apply()
    assert not [c for c in recorder.calls if c[0] == "fireplace_supply"]  # unchanged: not resent at once
    engine.config.configure({"fireplace": False})
    engine.apply()
    assert ("fireplace", False) in recorder.calls and ("fireplace_supply", None) in recorder.calls


def test_engine_without_the_binding_is_unchanged(tmp_path):
    engine = ControllerEngine(ControllerState(tmp_path / "c.json"), HardwareAdapter(set_fireplace=lambda *_: None))
    engine.config.configure({"fireplace": True})
    engine.fireplace_supply_wish = 45
    engine._apply_fireplace_supply(True)  # no binding (MKII, old adapters): nothing, no error
    assert "fireplace_supply" not in engine.last_applied


# -- the MK1 gateway writes it inside the fireplace pattern -------------------------------------

def fireplace_gateway():
    from dantherm_gateway import Gateway
    g = Gateway.__new__(Gateway)
    g.fireplace_gateway_active = False
    g.fireplace_restore = None
    g.fireplace_supply_override = None
    g.startup_fireplace = None
    g.special_mode_flag = 0
    g.override_mode = None
    g.state = {}
    g.writes = []
    g.write_one = lambda _ser, register, value: g.writes.append((register, value))
    g.read_fan_pair = lambda _ser: (55, 43)
    g.read_register_block = lambda _ser, _slave, _register, _count: [0]
    g.publish = lambda *a, **k: None
    g.save_fireplace_state = lambda: None
    g.update_mode = lambda: None
    return g


def test_gateway_moves_only_the_supply_and_restores_after(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    g = fireplace_gateway()
    assert g.set_fireplace_supply(None, 35) is None and g.writes == []  # no fireplace: nothing
    g.start_fireplace(None)
    assert g.writes == [(68, 0), (76, 1), (67, 43), (66, 0)]
    assert g.state["fireplace_base_supply_percent"] == 43
    g.writes.clear()
    assert g.set_fireplace_supply(None, 35) == 35
    assert g.writes == [(68, 0), (76, 1), (67, 35), (66, 0)]  # extract stays stopped
    assert g.fireplace_supply() == 35
    with pytest.raises(RuntimeError):
        g.set_fireplace_supply(None, 0)  # 0 would be the standby pattern
    g.writes.clear()
    assert g.set_fireplace_supply(None, None) == 43
    assert (67, 43) in g.writes
    g.set_fireplace_supply(None, 38)
    g.writes.clear()
    g.stop_fireplace(None)
    assert (66, 55) in g.writes and (67, 43) in g.writes  # the pair from before the fireplace
    assert g.fireplace_supply_override is None and g.state["fireplace_base_supply_percent"] is None


def test_mk2_bridge_ignores_it():
    from mk2_bridge import Mk2Bridge  # noqa: F401 - imported for the attribute check below
    import mk2_bridge
    bridge = mk2_bridge.Mk2Bridge.__new__(mk2_bridge.Mk2Bridge)
    assert bridge.apply("fireplace_supply", 40) is None


# -- settings and the runtime --------------------------------------------------------------------

def test_settings_are_off_by_default_and_checked(tmp_path):
    state = ControllerState(tmp_path / "c.json")
    view = state.snapshot()
    assert view["overpressure_enabled"] is False and view["overpressure_target_pa"] == 3.0
    assert view["overpressure_max_minutes"] == 30 and view["house_pressure_invert"] is False
    state.configure({"overpressure_enabled": True, "overpressure_target_pa": 2.5, "overpressure_max_minutes": 45,
                     "house_pressure_invert": True})
    assert state.data["overpressure_target_pa"] == 2.5 and state.data["overpressure_max_minutes"] == 45
    for bad in ({"overpressure_target_pa": 6}, {"overpressure_target_pa": 0.5}, {"overpressure_max_minutes": 2},
                {"overpressure_enabled": "ja"}):
        with pytest.raises(ControllerError):
            state.configure(bad)


def make_runtime(tmp_path, **settings):
    r = ControllerRuntime(gateway_state={"bus_traffic": False}, hardware=HardwareAdapter(set_fireplace_supply=lambda *_: None),
                          state_path=tmp_path / "controller.json")
    if settings:
        r.config.configure(settings)
    return r


def feed(r, pascal, seconds=30):
    now = time.monotonic()
    r.house_pressure.status = "ok"
    r.house_pressure.address = 0x25
    r.house_pressure.samples.extend((now - seconds + i + 1, pascal, 21.0) for i in range(seconds))


def test_runtime_without_a_sensor_is_quiet(tmp_path):
    r = make_runtime(tmp_path)
    view = r.snapshot()
    assert view["house_pressure_pa"] is None and view["house_pressure_10s_pa"] is None
    assert view["overpressure_active"] is False and view["overpressure_status"] in ("off", "waiting_fireplace")
    r._update_overpressure()
    assert r.engine.fireplace_supply_wish is None


def test_runtime_regulates_in_the_fireplace(tmp_path, monkeypatch):
    r = make_runtime(tmp_path, overpressure_enabled=True, fireplace=True)
    monkeypatch.setattr(r.master, "writes_allowed", lambda: True)
    r.gateway_state.update({"fireplace_gateway": "ON", "fireplace_base_supply_percent": 60})
    feed(r, 6.0)
    r._update_overpressure()
    assert r.engine.fireplace_supply_wish == 60 - op.FAST_STEP_PERCENT
    view = r.snapshot()
    assert view["house_pressure_pa"] == 6.0 and view["house_pressure_10s_pa"] == 6.0
    assert view["overpressure_active"] is True and view["overpressure_status"] == "too_high"
    assert "overpressure_supply_wish" not in view
    # The calibration report uses the own meter.
    assert r._house_pressure() == 6.0
    # The panel takes over: nothing is changed by the Pi any more.
    monkeypatch.setattr(r.master, "writes_allowed", lambda: False)
    r._update_overpressure()
    assert r.engine.fireplace_supply_wish is None and r.overpressure_view["overpressure_status"] == "panel"


def test_runtime_with_hoses_the_other_way(tmp_path, monkeypatch):
    r = make_runtime(tmp_path, overpressure_enabled=True, fireplace=True, house_pressure_invert=True)
    monkeypatch.setattr(r.master, "writes_allowed", lambda: True)
    r.gateway_state.update({"fireplace_gateway": "ON", "fireplace_base_supply_percent": 60})
    feed(r, -6.0)  # the sensor itself reads -6 Pa: turned round, the house has 6 Pa overpressure
    r._update_overpressure()
    assert r.snapshot()["house_pressure_pa"] == 6.0
    assert r.engine.fireplace_supply_wish == 60 - op.FAST_STEP_PERCENT
