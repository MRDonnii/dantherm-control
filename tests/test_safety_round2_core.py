"""Regression tests for round-2 safety fixes B1-B10 and D1/D3/D5."""
from __future__ import annotations

import importlib.machinery
import io
import json
import os
import queue
import sys
import threading
import time
import types
from pathlib import Path
from unittest.mock import patch

import pytest
import serial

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

import dantherm_gateway  # noqa: E402
import mk2  # noqa: E402
import unit_frost  # noqa: E402
from controller_core import (  # noqa: E402
    ControllerEngine,
    ControllerError,
    ControllerState,
    HardwareAdapter,
)
from controller_dashboard_server import API_ADMIN_ONLY_KEYS, ControllerDashboardHttpServer  # noqa: E402
from controller_runtime import ControllerRuntime  # noqa: E402
from master_arbitration import MasterArbitrator  # noqa: E402
from overpressure import OverpressureControl, OverpressureInputs  # noqa: E402


def _make_engine(tmp_path: Path, *, standby_active=None):
    calls: list[tuple] = []
    state = ControllerState(tmp_path / "controller.json")
    hw = HardwareAdapter(
        write_fan_pair=lambda e, s: calls.append(("fan_pair", e, s)),
        set_bypass=lambda v: calls.append(("bypass", v)),
        set_fireplace=lambda v: calls.append(("fireplace", v)),
        set_afterheat_setpoint=lambda v: calls.append(("afterheat", v)),
        set_standby=lambda v: calls.append(("standby", v)),
        set_fireplace_supply=lambda v: calls.append(("fireplace_supply", v)),
        standby_active=standby_active,
    )
    engine = ControllerEngine(state, hw)
    return state, engine, calls


# --- B1 -----------------------------------------------------------------------

def test_b1_apply_skips_fan_pair_during_active_fireplace(tmp_path):
    state, engine, calls = _make_engine(tmp_path)
    state.configure({"mode": "manual", "manual_level": 2})
    engine.apply()
    calls.clear()

    state.configure({"fireplace_minutes": 15})
    engine.apply()
    assert ("fireplace", True) in calls
    assert not [c for c in calls if c[0] == "fan_pair"]

    # Changing manual level during fireplace must still NOT write fan_pair.
    calls.clear()
    state.configure({"manual_level": 4})
    engine.apply()
    assert not [c for c in calls if c[0] == "fan_pair"]

    # Ending fireplace restores fan_pair (level 4 default is 100/100).
    calls.clear()
    state.configure({"fireplace_minutes": 0})
    engine.apply()
    assert ("fireplace", False) in calls
    assert ("fan_pair", 100, 100) in calls


def test_b1_gateway_rejects_extract_gt_zero_during_fireplace():
    g = dantherm_gateway.Gateway.__new__(dantherm_gateway.Gateway)
    g.fireplace_gateway_active = True
    g.controller_hardware_queue = queue.SimpleQueue()
    g.state = {}
    g.write_pair = lambda ser, e, s: dantherm_gateway.Gateway.write_pair(g, ser, e, s)
    g.write_one = lambda *_args: None

    with pytest.raises(RuntimeError, match="fireplace"):
        dantherm_gateway.Gateway.write_pair(g, None, 40, 40)

    done = threading.Event()
    result: dict[str, object] = {"deadline": time.monotonic() + 5.0}
    g.controller_hardware_queue.put(("fan_pair", (40, 40), done, result))
    g.process_controller_hardware(None)
    assert done.is_set()
    assert "fireplace" in str(result.get("error"))


# --- B2 -----------------------------------------------------------------------

def test_b2_standby_preserved_across_master_transitions_and_cleared(tmp_path):
    calls: list[tuple] = []
    gw_state = {"bus_traffic": True, "standby": True}
    hw = HardwareAdapter(
        write_fan_pair=lambda e, s: calls.append(("fan_pair", e, s)),
        set_bypass=lambda v: calls.append(("bypass", v)),
        set_fireplace=lambda v: calls.append(("fireplace", v)),
        set_afterheat_setpoint=lambda v: None,
        set_standby=lambda v: (gw_state.__setitem__("standby", v), calls.append(("standby", v))),
    )
    rt = ControllerRuntime(gateway_state=gw_state, hardware=hw, state_path=tmp_path / "c.json")
    rt.engine.last_applied["standby"] = True

    rt._on_master_transition(MasterArbitrator.UNKNOWN, MasterArbitrator.PI)
    assert rt.engine.last_applied.get("standby") is True

    rt._on_master_transition(MasterArbitrator.HCP4, MasterArbitrator.PI)
    assert rt.engine.last_applied.get("standby") is True

    # Config does not want standby: apply() must turn standby off.
    rt.engine.apply()
    assert ("standby", False) in calls
    assert gw_state["standby"] is False


def test_b2_apply_clears_gateway_standby_even_without_last_applied(tmp_path):
    gw_standby = {"active": True}
    state, engine, calls = _make_engine(tmp_path, standby_active=lambda: gw_standby["active"])
    assert "standby" not in engine.last_applied
    engine.apply()
    assert ("standby", False) in calls


# --- B3 -----------------------------------------------------------------------

def test_b3_apply_closes_bypass_before_fireplace_and_skips_fireplace_in_standby(tmp_path):
    state, engine, calls = _make_engine(tmp_path)
    state.configure({"mode": "manual", "manual_level": 3, "bypass": "on"})
    engine.apply()
    assert ("bypass", "on") in calls
    calls.clear()

    # Transition bypass=on -> fireplace=True: bypass="off" MUST precede set_fireplace(True).
    state.configure({"bypass": "off", "fireplace_minutes": 15})
    # Simulate bypass still open in last_applied (e.g., from cooling/night cooling):
    engine.last_applied["bypass"] = "on"
    engine.apply()
    assert calls.index(("bypass", "off")) < calls.index(("fireplace", True))

    # If standby becomes active while snapshot still has fireplace, never call set_fireplace(True).
    calls.clear()
    engine.last_applied["fireplace"] = False
    state.data["standby"] = True
    state.data["standby_until"] = None
    engine.apply()
    assert ("standby", True) in calls
    assert ("fireplace", True) not in calls


def test_b3_runtime_auto_fireplace_pauses_in_standby_and_clears_bonfire(tmp_path):
    rt = ControllerRuntime(
        gateway_state={"bus_traffic": True},
        hardware=HardwareAdapter(),
        state_path=tmp_path / "c.json",
    )
    rt.configure({"fireplace_auto_enabled": True, "standby_minutes": -1})
    rt.fireplace_signal = True
    rt.fireplace_signal_until = time.time() + 300
    rt._update_fireplace_auto(now=time.time())
    assert rt.fireplace_auto_reason == "standby"
    assert rt.config.data["fireplace"] is False

    # End standby and set bonfire: activating auto-fireplace must clear bonfire_until/minutes.
    rt.configure({"standby_minutes": 0, "bonfire_minutes": 60})
    assert rt.config.data["bonfire_until"] is not None
    rt._update_fireplace_auto(now=time.time())
    assert rt.config.data["fireplace"] is True
    assert rt.config.data["bonfire_until"] is None
    assert rt.config.data["bonfire_minutes"] == 0


def test_b3_gateway_clears_leftover_reg76_in_adopt_and_start():
    def mk_gw(reg76, pair, standby_active=False):
        g = dantherm_gateway.Gateway.__new__(dantherm_gateway.Gateway)
        g.fireplace_gateway_active = False
        g.standby_gateway_active = standby_active
        g.fireplace_restore = None
        g.fireplace_supply_override = None
        g.startup_fireplace = None
        g.special_mode_flag = 0
        g.override_mode = None
        g.state = {}
        g.writes = []
        g.write_one = lambda _ser, reg, val: g.writes.append((reg, val))
        g.read_fan_pair = lambda _ser: pair
        g.read_register_block = lambda _ser, _s, reg, _c: [reg76 if reg == 76 else 0]
        g.publish = lambda k, v, **_kw: g.state.__setitem__(k, v)
        g.save_fireplace_state = lambda: None
        g.update_mode = lambda: None
        return g

    # Leftover standby (reg76=1, pair=(0, 0)) when standby is not active: cleared in adopt_or_clear.
    g1 = mk_gw(1, (0, 0), standby_active=False)
    g1.adopt_or_clear_saved_fireplace(None, keep=True)
    assert (76, 0) in g1.writes and g1.state.get("standby") is False and not g1.fireplace_gateway_active

    # Leftover reg76=1 when fans are running (55, 43) and standby is not active: cleared in adopt_or_clear.
    g2 = mk_gw(1, (55, 43), standby_active=False)
    g2.adopt_or_clear_saved_fireplace(None, keep=True)
    assert (76, 0) in g2.writes and not g2.fireplace_gateway_active

    # start_fireplace() also ignores leftover reg76=1 when fans run and not in standby.
    g3 = mk_gw(1, (55, 43), standby_active=False)
    g3.start_fireplace(None)
    assert g3.fireplace_gateway_active is True
    assert g3.fireplace_restore == (0, 0, 55, 43)


# --- B4 -----------------------------------------------------------------------

def test_b4_readback_frost_distinguishes_lost_write_from_frost():
    # Status 5 -> always frost when extract matches and 0 < supply < written.
    assert unit_frost.readback_frost((55, 43), (55, 25), {"status_code": 5, "exhaust_temp": 8.0}) is True
    # Status 2 in normal operation (no active frost) -> lost write, even if T4 is cold.
    assert unit_frost.readback_frost((55, 43), (55, 25), {"status_code": 2, "exhaust_temp": 2.0}) is False
    # Status 5 -> 2 transition while unit_frost_protection was active and T4 <= WARM_T4_C -> True.
    assert unit_frost.readback_frost(
        (55, 43), (55, 25), {"status_code": 2, "exhaust_temp": 3.0, "unit_frost_protection": True}
    ) is True
    # Status 5 -> 2 transition when warm but unit_frost_held still True -> True.
    assert unit_frost.readback_frost(
        (55, 43), (55, 25), {"status_code": 2, "exhaust_temp": 8.0, "unit_frost_protection": True, "unit_frost_held": True}
    ) is True
    # Status 2 when warm and unit_frost_held False -> False.
    assert unit_frost.readback_frost(
        (55, 43), (55, 25), {"status_code": 2, "exhaust_temp": 8.0, "unit_frost_protection": True, "unit_frost_held": False}
    ) is False
    # Unknown status_code -> falls back to T4 <= WARM_T4_C else T1 <= COLD_T1_C.
    assert unit_frost.readback_frost((55, 43), (55, 25), {"status_code": None, "exhaust_temp": 5.0}) is True
    assert unit_frost.readback_frost((55, 43), (55, 25), {"status_code": None, "exhaust_temp": 7.0}) is False
    assert unit_frost.readback_frost((55, 43), (55, 25), {"status_code": None, "outdoor_temp": 2.0}) is True
    assert unit_frost.readback_frost((55, 43), (55, 25), {"status_code": None, "outdoor_temp": 5.0}) is False


def test_b4_gateway_retries_reg67_once_before_raising_mismatch():
    g = dantherm_gateway.Gateway.__new__(dantherm_gateway.Gateway)
    g.fireplace_gateway_active = False
    g.state = {"status_code": 2, "exhaust_temp": 10.0}
    g.controller_hardware_queue = queue.SimpleQueue()
    g.publish = lambda k, v, **_kw: g.state.__setitem__(k, v)

    writes: list[tuple] = []
    g.write_pair = lambda _ser, e, s: writes.append(("pair", e, s))
    g.write_one = lambda _ser, reg, val: writes.append(("one", reg, val))

    # Case 1: first readback lost reg 67 (55, 30), retry reg 67 fixes it -> (55, 43).
    reads = iter([(55, 30), (55, 43)])
    g.read_fan_pair = lambda _ser: next(reads)
    done = threading.Event()
    res: dict[str, object] = {"deadline": time.monotonic() + 5.0}
    g.controller_hardware_queue.put(("fan_pair", (55, 43), done, res))
    g.process_controller_hardware(None)
    assert res.get("value") == (55, 43)
    assert ("one", 67, 43) in writes

    # Case 2: still (55, 30) after retry in status=2 (no frost) -> raises mismatch.
    writes.clear()
    g.read_fan_pair = lambda _ser: (55, 30)
    done2 = threading.Event()
    res2: dict[str, object] = {"deadline": time.monotonic() + 5.0}
    g.controller_hardware_queue.put(("fan_pair", (55, 43), done2, res2))
    g.process_controller_hardware(None)
    assert "fan readback mismatch" in str(res2.get("error"))


def test_b4_reassert_drifted_outputs_detects_lost_reg67_when_not_frost(tmp_path):
    gw = {"fan_extract_percent": 55, "fan_supply_percent": 39, "status_code": 2, "exhaust_temp": 10.0}
    rt = ControllerRuntime(gateway_state=gw, hardware=HardwareAdapter(), state_path=tmp_path / "c.json")
    rt.engine.last_applied["fan_pair"] = (55, 43)
    rt._reassert_drifted_outputs(now=100.0)
    assert "fan_pair" in rt.engine.last_applied
    rt._reassert_drifted_outputs(now=100.0 + rt.DRIFT_REASSERT_SECONDS + 1)
    assert "fan_pair" not in rt.engine.last_applied  # cleared so it will be rewritten

    # In real frost (status_code=5), it is NOT treated as drift.
    gw["status_code"] = 5
    rt.engine.last_applied["fan_pair"] = (55, 43)
    rt._drift_since.clear()
    rt._reassert_drifted_outputs(now=1000.0)
    rt._reassert_drifted_outputs(now=1000.0 + rt.DRIFT_REASSERT_SECONDS + 1)
    assert "fan_pair" in rt.engine.last_applied


# --- B5 -----------------------------------------------------------------------

def test_b5_call_uses_monotonic_clock_immune_to_wall_clock_jump(tmp_path):
    state, engine, _ = _make_engine(tmp_path)
    sent: list[int] = []
    mono = [1000.0]
    wall = [1_700_000_000.0]

    with patch("controller_core.time.monotonic", side_effect=lambda: mono[0]), \
         patch("controller_core.time.time", side_effect=lambda: wall[0]):
        engine._call("afterheat_setpoint", 20, sent.append, 20, refresh_seconds=4.0)
        assert sent == [20]
        # Wall clock jumps backwards 1 hour (NTP step), monotonic advances 5 s.
        wall[0] -= 3600.0
        mono[0] += 5.0
        engine._call("afterheat_setpoint", 20, sent.append, 20, refresh_seconds=4.0)
        assert sent == [20, 20]


# --- B6 -----------------------------------------------------------------------

def test_b6_electricity_price_survives_refresh_and_negative_heating_supply(tmp_path):
    rt = ControllerRuntime(
        gateway_state={"bus_traffic": True},
        hardware=HardwareAdapter(),
        state_path=tmp_path / "c.json",
    )
    rt.external_signals({"electricity_price_dkk_kwh": 3.5, "heating_supply_c": -15.0, "valid_for_s": 300})
    assert rt._water_signal("heating_supply_c") == -15.0
    rt.refresh_measurements()
    assert rt.engine.external["electricity_price_dkk_kwh"] == 3.5

    # Boundary -20.0 accepted, -20.1 rejected.
    rt.external_signals({"heating_supply_c": -20.0})
    assert rt._water_signal("heating_supply_c") == -20.0
    with pytest.raises(ControllerError):
        rt.external_signals({"heating_supply_c": -20.1})

    # Expired energy signal clears electricity_price_dkk_kwh on refresh.
    rt.energy_signals_until = time.time() - 1
    rt.refresh_measurements()
    assert rt.engine.external["electricity_price_dkk_kwh"] is None


# --- B7 -----------------------------------------------------------------------

def test_b7_serial_hardening_constants_read_fan_pair_and_on_connect_lock():
    assert dantherm_gateway.SERIAL_LOST_SECONDS == 2.0

    # read_fan_pair stops immediately when serial_write returns 0 (blocked by HCP4).
    g = dantherm_gateway.Gateway.__new__(dantherm_gateway.Gateway)
    g.wait_quiet = lambda _ser: True
    g.serial_write = lambda *_args: 0
    g.read_frame = lambda *_args: b"\x01\x03\x00\x42\x00\x02\x00\x00"
    reads = []
    g.serial_read = lambda *_args: reads.append(1) or b""
    assert g.read_fan_pair(None) is None
    assert reads == []

    # start_fireplace except block skips restore when HCP4 took over.
    g2 = dantherm_gateway.Gateway.__new__(dantherm_gateway.Gateway)
    g2.fireplace_gateway_active = False
    g2.standby_gateway_active = False
    g2.override_mode = None
    g2.state = {}
    g2.read_fan_pair = lambda _ser: (55, 43)
    g2.read_register_block = lambda _ser, _s, _r, _c: [0]
    g2.publish = lambda k, v, **_kw: g2.state.__setitem__(k, v)
    g2._note_fireplace_base = lambda _v: None
    writes = []
    def fail_first(*args):
        writes.append(args)
        raise RuntimeError("write failed")
    g2.write_fireplace_pattern = fail_first
    g2.controller = types.SimpleNamespace(hardware_writes_allowed=lambda: False)
    g2.start_fireplace(None)
    assert len(writes) == 1  # did NOT call restore write when HCP4 disallowed writes
    assert g2.state["control_status"] == "fireplace_write_failed"

    # on_connect reads state under state_lock safely.
    g3 = dantherm_gateway.Gateway.__new__(dantherm_gateway.Gateway)
    g3.state_lock = threading.RLock()
    g3.state = {"outdoor_temp": 5.0}
    g3.prefix = "dantherm"
    g3.retain = True
    g3.control_enabled = False
    g3.fireplace_enabled = False
    g3.publish_discovery = lambda: None
    g3.format_payload = lambda v: str(v)
    published = []
    fake_client = types.SimpleNamespace(
        publish=lambda t, p, retain=True: published.append((t, p)),
        subscribe=lambda _t: None,
    )
    g3.on_connect(fake_client, None, None, 0, None)
    assert ("dantherm/outdoor_temp", "5.0") in published


# --- B8 -----------------------------------------------------------------------

def test_b8_mk2_silent_watchdog_and_safe_finally_cleanup(monkeypatch):
    assert dantherm_gateway.MK2_SILENT_SECONDS == 120.0

    # run_mk2 turns off active fireplace/standby in finally without masking stop exception.
    g = dantherm_gateway.Gateway.__new__(dantherm_gateway.Gateway)
    g.cfg = {"unit": {"generation": "mk2", "transport": "tcp", "host": "127.0.0.1", "port": 502}}
    g.state = {"fireplace": True}
    g.state_lock = threading.RLock()
    g.running = True
    g.mqtt_enabled = False
    g.controller_reload_requested = False
    g.controller_hardware_queue = queue.SimpleQueue()
    g.fireplace_gateway_active = True
    g.standby_gateway_active = False
    g.connect = lambda: None
    g.publish = lambda k, v, **_kw: g.state.__setitem__(k, v)
    g.start_main_loop_watchdog = lambda: threading.Event()
    g.watchdog_exit = lambda msg: RuntimeError(msg)

    applied = []

    class FakeUnit:
        def __init__(self, _t):
            pass

    class FakeBridge:
        def __init__(self, _u, _pub, _prof):
            self.standby = True

        def poll(self):
            return True

        def apply(self, action, value):
            applied.append((action, value))

    class FakeTransport:
        def __init__(self, *_a):
            pass

        def close(self):
            raise OSError("close boom")

    monkeypatch.setattr(mk2, "ModbusTcp", FakeTransport)
    monkeypatch.setattr(mk2, "Mk2Unit", FakeUnit)
    import mk2_bridge
    monkeypatch.setattr(mk2_bridge, "Mk2Bridge", FakeBridge)

    class BoomController:
        class config:
            data = {"profiles": {}}
            lock = threading.Lock()

        engine = types.SimpleNamespace(last_applied={"fireplace": True, "standby": True})

        def start(self):
            pass

        def stop(self):
            pass

        def loop_health(self):
            raise RuntimeError("stop-reason-preserved")

    g.controller = BoomController()
    with pytest.raises(RuntimeError, match="stop-reason-preserved"):
        g.run_mk2()
    assert ("fireplace", False) in applied
    assert ("standby", False) in applied


# --- B9 -----------------------------------------------------------------------

def test_b9_evaluate_master_catches_concurrent_transition(tmp_path):
    rt = ControllerRuntime(
        gateway_state={"bus_traffic": True},
        hardware=HardwareAdapter(),
        state_path=tmp_path / "c.json",
    )
    transitions = []
    rt._on_master_transition = lambda old, new: transitions.append((old, new))
    # Simulate serial thread changing master between ticks without _evaluate_master seeing it yet.
    rt._last_master = MasterArbitrator.PI
    rt.master.master = MasterArbitrator.HCP4
    rt.master.last_bus_frame = time.monotonic()
    rt.master.last_foreign_activity = time.monotonic()
    rt._evaluate_master()
    assert transitions == [(MasterArbitrator.PI, MasterArbitrator.HCP4)]
    assert rt._last_master == MasterArbitrator.HCP4


# --- B10 ----------------------------------------------------------------------

def test_b10_frost_closes_manual_bypass_and_standby_expires_and_blocks_cooling(tmp_path):
    state, engine, _ = _make_engine(tmp_path)
    state.data.update(
        mode="local_auto",
        bypass="on",
        afterheat_coil="water",
        afterheat_coil_choice="water",
        frost_lock_enabled=True,
        frost_lock_latched=True,
        cooling_enabled=True,
        cooling_room_setpoint=22.0,
        cooling_hysteresis=0.5,
        cooling_outdoor_min=5.0,
        cooling_min_delta=2.0,
        cooling_start_delay_seconds=0,
    )
    engine.afterheat_hardware = True
    engine.update_measurements(room=25.0, outdoor=10.0)
    res = engine.resolve(now=time.time())
    assert state.data["bypass"] == "off"
    assert res["effective_bypass"] == "off"
    assert engine.bypass_closed_by_frost is True
    with pytest.raises(ControllerError):
        state.configure({"bypass": "on"})

    # Standby and bonfire expire inside resolve(), and do not let cooling_active flip True.
    state.data["frost_lock_latched"] = False
    now = time.time()
    state.data["standby"] = True
    state.data["standby_until"] = now + 100
    res_standby = engine.resolve(now=now)
    assert res_standby["standby_active"] is True
    assert res_standby["cooling_active"] is False

    res_expired = engine.resolve(now=now + 200)
    assert res_expired["standby_active"] is False
    assert state.data["standby"] is False

    state.data["bonfire_until"] = now + 300
    state.data["bonfire_minutes"] = 5
    res_bonfire = engine.resolve(now=now + 250)
    assert res_bonfire["bonfire_active"] is True
    assert res_bonfire["cooling_active"] is False
    res_bonfire_exp = engine.resolve(now=now + 400)
    assert res_bonfire_exp["bonfire_active"] is False


def test_b10_overpressure_uses_engine_frost_lock_active_and_low_below_20(tmp_path):
    rt = ControllerRuntime(
        gateway_state={"bus_traffic": True, "fireplace_gateway": "ON", "fireplace_base_supply_percent": 40},
        hardware=HardwareAdapter(set_fireplace_supply=lambda _v: None),
        state_path=tmp_path / "c.json",
    )
    rt.config.data.update(overpressure_enabled=True, fireplace=True, frost_lock_latched=True)
    rt.engine.frost_lock_active = False
    rt.master.master = MasterArbitrator.PI
    rt.house_pressure.update = lambda *a, **k: None
    rt.house_pressure.snapshot = lambda: {"house_pressure_status": "ok", "house_pressure_10s_pa": 1.0}
    res = rt._update_overpressure(now=100.0)
    assert res["overpressure_status"] == "raising"

    # Base supply < 20 % (step 1 = 13 %): overpressure can lower back down to 13 %.
    ctrl = OverpressureControl()
    inp = OverpressureInputs(
        enabled=True, target_pa=2.0, max_minutes=30, fireplace=True,
        pressure_pa=1.0, base_supply=13, min_supply=13, max_supply=80,
    )
    ctrl.update(0.0, inp)
    assert ctrl.supply == 14  # raised from 13 to 14
    res_low = ctrl.update(35.0, OverpressureInputs(
        enabled=True, target_pa=2.0, max_minutes=30, fireplace=True,
        pressure_pa=4.0, base_supply=13, min_supply=13, max_supply=80,
    ))
    assert res_low["overpressure_supply_wish"] == 13


# --- D1 / D3 / D5 -------------------------------------------------------------

def test_d1_controller_state_backup_and_corrupt_guard(tmp_path):
    path = tmp_path / "controller.json"
    st = ControllerState(path)
    st.configure({"manual_level": 4})
    st.configure({"manual_level": 2})  # save() writes .bak of manual_level=4 first, then 2
    assert path.with_name("controller.json.bak").exists()

    # Corrupt main file: falls back to .bak and keeps .corrupt.<ts>
    path.write_text("{broken json", encoding="utf-8")
    recovered = ControllerState(path)
    assert recovered.corrupt_on_load is False
    assert recovered.data["manual_level"] == 4
    assert list(tmp_path.glob("controller.json.corrupt.*"))

    # Corrupt BOTH main and .bak: sets corrupt_on_load=True and refuses save() overwrite.
    path.write_text("{broken main", encoding="utf-8")
    path.with_name("controller.json.bak").write_text("{broken bak", encoding="utf-8")
    broken = ControllerState(path)
    assert broken.corrupt_on_load is True
    broken.save()
    assert path.read_text(encoding="utf-8") == "{broken main"


def test_d3_admin_only_keys_and_forgot_rate_limit_and_urlparse():
    expected = {
        "afterheat_pi_gain", "afterheat_soft_floor_k", "afterheat_hard_floor_k",
        "pressure_baseline_pa", "fireplace_cold_guard_enabled", "overpressure_max_minutes",
        "fireplace_auto_enabled", "fireplace_auto_source", "six_step_profiles",
    }
    assert expected <= API_ADMIN_ONLY_KEYS

    src = Path(ROOT / "gateway" / "controller_dashboard_server.py").read_text(encoding="utf-8")
    assert "path = urlparse(self.path).path" in src
    assert "dashboard.auth.take_attempt(key)" in src


def test_d5_filter_state_corrupt_backup_and_admin_profile_io(tmp_path, monkeypatch):
    g = dantherm_gateway.Gateway.__new__(dantherm_gateway.Gateway)
    g.filter_state_path = tmp_path / "filter-state.json"
    g.filter_reset_epoch = 123456.0
    g.filter_interval_days = 180
    g.save_filter_state()
    g.filter_reset_epoch = 234567.0
    g.save_filter_state()  # creates .bak of 123456.0

    g.filter_state_path.write_text("{corrupt", encoding="utf-8")
    g.filter_reset_epoch = 0.0
    g.load_filter_state()
    assert g.filter_reset_epoch == 123456.0
    assert list(tmp_path.glob("filter-state.json.corrupt.*"))

    monkeypatch.setenv("DANTHERM_REBOOT_TOKEN", "test-token")
    import dantherm_pi_admin_api as admin_api
    prof_file = tmp_path / "power-profile"
    monkeypatch.setattr(admin_api, "PROFILE_FILE", prof_file)
    # Atomic write via temp + os.replace: check set_profile handles read/write safely.
    avail = tmp_path / "scaling_available_governors"
    gov = tmp_path / "scaling_governor"
    avail.write_text("powersave ondemand performance\n", encoding="utf-8")
    gov.write_text("ondemand", encoding="utf-8")

    class FakePath:
        def __init__(self, p):
            self.p = Path(p)

        @property
        def parent(self):
            return self.p.parent

        def read_text(self, *a, **k):
            return self.p.read_text(*a, **k)

        def write_text(self, text, *a, **k):
            return self.p.write_text(text, *a, **k)

    with patch.object(admin_api.Path, "glob", return_value=(FakePath(gov),)):
        admin_api.set_profile("powersave")
    assert prof_file.read_text(encoding="utf-8").strip() == "powersave"
