"""Regression tests for 1.14.0-beta.57 deep engine, afterheat, SQLite WAL and 2FA fixes."""
from __future__ import annotations

from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
GATEWAY = ROOT / "gateway"
if str(GATEWAY) not in sys.path:
    sys.path.insert(0, str(GATEWAY))

from afterheat_actuators import AlgorithmPilot  # noqa: E402
from afterheat_pilot import PilotInputs  # noqa: E402
from afterheat_valve import STATE_SHELLY, STOP_HOLD_S, ValveSettings, ValveSupervisor  # noqa: E402
from control_history import ControlHistory  # noqa: E402
from controller_core import ControllerEngine, ControllerState, HardwareAdapter  # noqa: E402
from controller_runtime import ControllerRuntime  # noqa: E402
from dashboard_server import HistoryStore  # noqa: E402
from shelly_valve import ShellyRefused, ShellyValveDriver, ValveLink, light_set_on  # noqa: E402
from webui_auth import AuthManager  # noqa: E402


def _dummy_hw() -> HardwareAdapter:
    return HardwareAdapter(
        write_fan_pair=lambda *_a: None,
        set_bypass=lambda *_a: None,
        set_fireplace=lambda *_a: None,
        set_standby=lambda *_a: None,
        set_afterheat_setpoint=lambda *_a: None,
    )


def test_br18_floor_cannot_be_lowered_by_local_max_level(tmp_path: Path) -> None:
    state = ControllerState(tmp_path / "controller.json")
    state.configure({
        "mode": "local_auto",
        "sizing_enabled": True,
        "house_area_m2": 220,
        "local_min_level": 1,
        "local_normal_level": 1,
        "local_max_level": 1,
    })
    plan = state.airflow_plan()
    assert plan["min_level"] >= 2
    engine = ControllerEngine(state, _dummy_hw())
    snap = engine.resolve(now=1_700_000_000.0)
    assert snap["sizing_floor_active"] is True
    assert snap["effective_level"] >= plan["min_level"]


def test_active_bathroom_not_masked_by_higher_co2_in_other_room(tmp_path: Path) -> None:
    rt = ControllerRuntime(
        gateway_state={},
        hardware=_dummy_hw(),
        state_path=tmp_path / "controller.json",
    )
    rt.config.configure({
        "fan_step_count": 6,
        "mode": "smart_auto",
        "local_min_level": 2,
        "local_normal_level": 2,
        "local_max_level": 6,
        "bathroom_rh_setpoint": 65,
        "bathroom_max_level": 4,
        "peak_price_limit_enabled": True,
        "peak_price_max_level": 2,
        "peak_price_threshold_dkk": 2.0,
    })
    rt.room_inputs({
        "valid_for_s": 180,
        "rooms": {
            "Bathroom": {"type": "bathroom", "humidity": 70.0, "enabled": True},
            "Living": {"type": "normal", "co2": 1080.0, "enabled": True},
        },
    })
    rt.external_signals({"electricity_price_dkk_kwh": 4.5, "valid_for_s": 300})
    rt.refresh_measurements()
    snap = rt.engine.resolve()
    assert rt.config.data["ha_bathroom_drying"] is True
    assert rt.config.data["ha_humidity_demand"] is True
    assert snap["peak_price_limit_active"] is False
    assert snap["effective_level"] >= 4


def test_shelly_average_does_not_trigger_hac1_pingpong_safety(tmp_path: Path) -> None:
    pilot = AlgorithmPilot(store_path=tmp_path / "algo.json")
    for idx, pct in enumerate((11.2, 11.8, 11.2, 11.8, 11.2, 11.8, 11.2, 11.8)):
        inp = PilotInputs(
            mode="pi",
            afterheat_on=True,
            target=21.0,
            t2ah=21.1,
            t2ah_raw=21.1,
            t2ah_age=1.0,
            level=2,
            level_age=1.0,
            frost_sensor=20.0,
            frost_lock=False,
            frost_floor=18.0,
            override=False,
            fans_stopped=False,
            now=1000.0 + idx * 2.0,
            valve_percent=pct,
            valve_driving=True,
        )
        pilot._feed_model(inp)
    assert len(pilot.control.safety.changes) == 0
    assert pilot.control.safety.hold_output is None


def test_pump_rest_preserves_opening_across_restart_and_pump_doubt(tmp_path: Path) -> None:
    sup = ValveSupervisor(state_path=tmp_path / "valve.json")
    sup.settings = ValveSettings.from_config({
        "afterheat_actuator": "shelly",
        "afterheat_shelly_host": "192.0.2.50",
        "afterheat_valve_pulse_enabled": False,
        "afterheat_valve_min_percent": 5.0,
        "afterheat_valve_max_percent": 100.0,
    })
    sup.state = STATE_SHELLY
    sup.pump_pause = True
    sup.pump_u = 34.0
    sup.pump_age = 10.0
    sup.command = 34.0
    assert sup.law.started is False
    held = sup.stop_hold(2000.0)
    assert held == (34.0, STOP_HOLD_S)

    # First tick after restart with command=None and non-pulsing pump_u keeps 34 % instead of dropping to min_percent.
    sup2 = ValveSupervisor(state_path=tmp_path / "valve.json")
    s2 = sup.settings
    sup2.pump_pause = True
    sup2.pump_u = 34.0
    sup2.pump_since = 2005.0
    sup2.command = None
    inp_stopped = PilotInputs(
        mode="pi", afterheat_on=True, target=21.0, t2ah=20.5, t2ah_raw=20.5, t2ah_age=1.0,
        level=2, level_age=1.0, frost_sensor=20.0, frost_lock=False, frost_floor=18.0,
        override=False, fans_stopped=False, now=2010.0, pump_running=False, pump_stopped=True,
    )
    rest = sup2._pump_rest(inp_stopped, s2, 20.5, 20.0, 2010.0)
    assert rest is not None and rest["output_percent"] == 34.0

    # pump_doubt stays True when pump signal expires (None), and clears only when pump_running is True.
    sup2.pump_doubt = True
    inp_none = PilotInputs(
        mode="pi", afterheat_on=True, target=21.0, t2ah=20.5, t2ah_raw=20.5, t2ah_age=1.0,
        level=2, level_age=1.0, frost_sensor=20.0, frost_lock=False, frost_floor=18.0,
        override=False, fans_stopped=False, now=2020.0, pump_running=None, pump_stopped=False,
    )
    sup2._pump_rest(inp_none, s2, 20.5, 20.0, 2020.0)
    assert sup2.pump_doubt is True
    inp_true = PilotInputs(
        mode="pi", afterheat_on=True, target=21.0, t2ah=20.5, t2ah_raw=20.5, t2ah_age=1.0,
        level=2, level_age=1.0, frost_sensor=20.0, frost_lock=False, frost_floor=18.0,
        override=False, fans_stopped=False, now=2025.0, pump_running=True, pump_stopped=False,
    )
    sup2._pump_rest(inp_true, s2, 20.5, 20.0, 2025.0)
    assert sup2.pump_doubt is False


def test_shelly_whole_percent_capability_persists_until_firmware_changes(tmp_path: Path) -> None:
    caps_file = tmp_path / "shelly_caps.json"
    calls: list[float] = []

    class FakeTransport:
        channel = "wifi"

        def __init__(self, ver_fn) -> None:
            self.ver_fn = ver_fn
            self.whole_percent = False

        def device_info(self) -> dict:
            v = self.ver_fn()
            return {"ver": v, "fw_id": f"id-{v}"}

        def set_on(self, brightness: float, toggle_after: int) -> dict:
            def send(val, _sec, _trans):
                calls.append(val)
                if isinstance(val, float):
                    raise ShellyRefused(-103, "Invalid argument 'brightness': should be a valid integer!")
                return {}

            return light_set_on(self, send, brightness, toggle_after)

        def set_off(self) -> dict:
            return {}

        def status(self) -> dict:
            return {"output": True, "brightness": calls[-1] if calls else 12, "timer_duration": 60, "uptime": 100}

    fw = ["2.2.0"]
    now = [100.0]
    link1 = ValveLink(clock=lambda: now[0])
    drv1 = ShellyValveDriver(link1, transport_factory=lambda _h, _m: [FakeTransport(lambda: fw[0])],
                             clock=lambda: now[0], state_path=caps_file)
    link1.want(12.3, watchdog_s=60, renew_s=20, host="192.0.2.99", reason="test", relay_min_w=0, ble_mac=None, session=1)
    drv1.run_pass()  # switch
    now[0] += 1.0
    drv1.run_pass()  # firmware check -> 2.2.0
    now[0] += 1.0
    drv1.run_pass()  # first set -> learns whole_percent on -103, persists
    assert drv1.whole is True
    assert caps_file.is_file()

    # Restarted driver with same firmware 2.2.0 sends integer 12 immediately without -103 decimal probe!
    calls.clear()
    link2 = ValveLink(clock=lambda: now[0])
    drv2 = ShellyValveDriver(link2, transport_factory=lambda _h, _m: [FakeTransport(lambda: fw[0])],
                             clock=lambda: now[0], state_path=caps_file)
    link2.want(12.3, watchdog_s=60, renew_s=20, host="192.0.2.99", reason="test", relay_min_w=0, ble_mac=None, session=2)
    drv2.run_pass()  # switch -> loads whole=True, ver=2.2.0
    now[0] += 1.0
    drv2.run_pass()  # firmware check -> still 2.2.0 -> keeps whole=True
    now[0] += 1.0
    drv2.run_pass()  # set_on -> directly sends 12.0!
    assert calls == [12]
    assert drv2.whole is True

    # Firmware downgrade/change to 1.4.0 resets whole=False so 0.1 % is used again.
    fw[0] = "1.4.0"
    drv2.fw_recheck = True
    now[0] += 1.0
    drv2.run_pass()
    assert drv2.whole is False


def test_sqlite_stores_use_wal_mode(tmp_path: Path) -> None:
    hs = HistoryStore(tmp_path / "history.sqlite3")
    ch = ControlHistory(tmp_path / "controller-inputs.sqlite3")
    assert hs.available and ch.available
    for db_path in (tmp_path / "history.sqlite3", tmp_path / "controller-inputs.sqlite3"):
        with sqlite3.connect(db_path) as con:
            mode = con.execute("PRAGMA journal_mode").fetchone()[0].lower()
            assert mode == "wal"


def test_2fa_challenge_attempt_limit_and_recovery_code(tmp_path: Path) -> None:
    auth = AuthManager(tmp_path / "auth.json")
    auth.save("owner", "StrongPassword123!")
    setup = auth.begin_two_factor_setup("owner")
    import webui_twofactor as twofa

    code = twofa.totp_code(setup["secret"])
    recovery_codes = auth.enable_two_factor("owner", code, "always")
    assert len(recovery_codes) == 8

    # 5 wrong attempts invalidate the challenge token.
    chal1 = auth.create_two_factor_challenge("owner", remember=False)
    for _ in range(5):
        assert auth.verify_two_factor_challenge(chal1, "000000") is None
    assert auth.verify_two_factor_challenge(chal1, recovery_codes[0]) is None

    # Fresh challenge accepts recovery code once and consumes it.
    chal2 = auth.create_two_factor_challenge("owner", remember=True)
    res = auth.verify_two_factor_challenge(chal2, recovery_codes[0])
    assert res == ("owner", True, True)
    chal3 = auth.create_two_factor_challenge("owner", remember=False)
    assert auth.verify_two_factor_challenge(chal3, recovery_codes[0]) is None
