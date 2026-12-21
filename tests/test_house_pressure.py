"""1.14.0-beta.42: the Sensirion SDP3x/SDP8xx pressure meter on I2C (house_pressure.py)."""
import logging
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gateway"))

import house_pressure as hp  # noqa: E402
from house_pressure import (  # noqa: E402
    CMD_START_DP_AVERAGE, CMD_STOP, HousePressureSensor, MeasurementError, crc8, find_sensor, parse_measurement,
)

# SDP8xx 125 Pa (scale factor 240): +3.0 Pa (raw 720) and 21.5 °C (raw 4300).
FRAME_3PA = bytes.fromhex("02 d0 5c 10 cc d5 00 f0 03")
# -2.0 Pa (raw -480), same temperature and scale factor.
FRAME_MINUS_2PA = bytes.fromhex("fe 20 72 10 cc d5 00 f0 03")


def word(value: int) -> bytes:
    raw = struct.pack(">h", value)
    return raw + bytes([crc8(raw)])


def frame(pascal: float, celsius: float = 21.5, scale: int = 240) -> bytes:
    return word(round(pascal * scale)) + word(round(celsius * 200)) + word(scale)


# -- CRC and parsing ------------------------------------------------------------------------

def test_crc8_matches_the_datasheet_example():
    # Sensirion's CRC example: CRC(0xBEEF) = 0x92 (polynomial 0x31, init 0xFF).
    assert crc8(b"\xbe\xef") == 0x92
    assert crc8(b"\x00\x00") == 0x81


def test_parse_uses_the_scale_factor_from_the_sensor():
    assert parse_measurement(FRAME_3PA) == (3.0, 21.5, 240)
    assert parse_measurement(FRAME_MINUS_2PA) == (-2.0, 21.5, 240)
    # An SDP31 (500 Pa) sends scale factor 60: the same raw value is four times the pressure.
    pressure, temperature, scale = parse_measurement(word(720) + word(4300) + word(60))
    assert (pressure, temperature, scale) == (12.0, 21.5, 60)


def test_parse_refuses_bad_bytes():
    broken = bytearray(FRAME_3PA)
    broken[2] ^= 0x01  # CRC of the pressure word
    with pytest.raises(MeasurementError):
        parse_measurement(bytes(broken))
    broken = bytearray(FRAME_3PA)
    broken[4] ^= 0x10  # the temperature, so its CRC no longer fits
    with pytest.raises(MeasurementError):
        parse_measurement(bytes(broken))
    with pytest.raises(MeasurementError):
        parse_measurement(FRAME_3PA[:6])
    with pytest.raises(MeasurementError):
        parse_measurement(word(720) + word(4300) + word(0))


# -- a fake bus ------------------------------------------------------------------------------

class FakeSdp:
    def __init__(self, pascal=3.0, scale=240):
        self.pascal, self.scale = pascal, scale
        self.measuring = False
        self.commands = []
        self.fail_reads = 0
        self.garbage = False

    def write(self, data):
        command = int.from_bytes(bytes(data), "big")
        if self.measuring and command != CMD_STOP:
            raise OSError(121, "only stop in continuous mode")
        self.commands.append(command)
        self.measuring = command == CMD_START_DP_AVERAGE

    def read(self, length):
        if self.fail_reads:
            self.fail_reads -= 1
            raise OSError(121, "Remote I/O error")
        if self.garbage:
            return bytes(length)
        if not self.measuring:
            raise OSError(121, "no data")
        return frame(self.pascal, scale=self.scale)[:length]


class FakeBus:
    def __init__(self, devices):
        self.devices = devices
        self.probed = []
        self.closed = False

    def _device(self, address):
        self.probed.append(address)
        if address not in self.devices:
            raise OSError(121, "Remote I/O error")  # no ACK
        return self.devices[address]

    def write(self, address, data):
        self._device(address).write(data)

    def read(self, address, length):
        return self._device(address).read(length)

    def close(self):
        self.closed = True


class Garbage(FakeSdp):
    def read(self, length):
        return bytes(range(length))


def test_find_sensor_scans_the_four_addresses():
    sdp8 = FakeSdp(scale=240)
    bus = FakeBus({0x25: sdp8})
    assert find_sensor(bus, sleep=lambda _s: None) == (0x25, 240)
    assert [a for a in bus.probed if a != 0x25] == [0x21, 0x22, 0x23]
    # Stop first (it may still be measuring from before a restart), then start averaging.
    assert sdp8.commands == [CMD_STOP, CMD_START_DP_AVERAGE] and sdp8.measuring


def test_find_sensor_takes_an_sdp3x_and_skips_other_chips():
    other, sdp3 = Garbage(), FakeSdp(scale=60)
    bus = FakeBus({0x21: other, 0x22: sdp3, 0x25: FakeSdp()})
    assert find_sensor(bus, sleep=lambda _s: None) == (0x22, 60)
    assert other.commands[-1] == CMD_STOP  # the unknown chip is stopped again and left alone


def test_find_sensor_with_a_sensor_still_measuring_after_a_restart():
    sdp = FakeSdp()
    sdp.measuring = True
    assert find_sensor(FakeBus({0x21: sdp}), sleep=lambda _s: None) == (0x21, 240)


def test_find_sensor_without_a_sensor():
    assert find_sensor(FakeBus({}), sleep=lambda _s: None) is None


# -- the reader ------------------------------------------------------------------------------

def reader(bus=None, *, exists=True, invert=False, factory=None):
    return HousePressureSensor(invert=lambda: invert, device="/dev/i2c-test",
                               bus_factory=factory or (lambda _device: bus), exists=lambda _p: exists,
                               sleep=lambda _s: None, clock=lambda: 0.0)


def run(sensor, start, seconds):
    for t in range(seconds):
        sensor.step(start + t)
    return start + seconds - 1


def test_means_temperature_and_sign():
    sensor = reader(FakeBus({0x25: FakeSdp(pascal=3.0)}))
    sensor.step(0.0)  # finds the sensor
    last = run(sensor, 1.0, 12)
    view = sensor.snapshot(last)
    assert view["house_pressure_10s_pa"] == 3.0 and view["house_pressure_temperature"] == 21.5
    assert view["house_pressure_pa"] is None  # the 60 s mean needs 20 values
    assert view["house_pressure_status"] == "ok" and view["house_pressure_note"] is None
    assert view["house_pressure_sensor"] == "SDP8xx på 0x25 (±125 Pa)"
    last = run(sensor, last + 1, 20)
    assert sensor.snapshot(last)["house_pressure_pa"] == 3.0
    sensor._invert = lambda: True  # hoses the other way round
    view = sensor.snapshot(last)
    assert view["house_pressure_pa"] == -3.0 and view["house_pressure_10s_pa"] == -3.0
    assert view["house_pressure_inverted"] is True


def test_short_and_long_mean_differ():
    sdp = FakeSdp(pascal=1.0)
    sensor = reader(FakeBus({0x21: sdp}))
    sensor.step(0.0)
    last = run(sensor, 1.0, 50)
    sdp.pascal = 4.0
    last = run(sensor, last + 1, 10)
    view = sensor.snapshot(last)
    assert view["house_pressure_10s_pa"] == 4.0
    assert view["house_pressure_pa"] == pytest.approx((50 * 1.0 + 10 * 4.0) / 60, abs=0.2)


def test_old_values_are_no_measurement():
    sensor = reader(FakeBus({0x25: FakeSdp()}))
    sensor.step(0.0)
    last = run(sensor, 1.0, 30)
    view = sensor.snapshot(last + hp.FRESH_S + 1)
    assert view["house_pressure_pa"] is None and view["house_pressure_10s_pa"] is None


def test_without_bus_or_driver_it_stays_quiet(caplog):
    caplog.set_level(logging.INFO, logger="passivelink-house-pressure")
    sensor = reader(exists=False)
    for t in range(0, 3600, 1):
        sensor.step(float(t))
    view = sensor.snapshot(3600.0)
    assert view["house_pressure_pa"] is None and view["house_pressure_status"] == "no_bus"
    assert view["house_pressure_note"] == hp.STATUS_TEXT["no_bus"]
    assert len(caplog.records) == 1 and caplog.records[0].levelno == logging.INFO

    def no_smbus(_device):
        raise ImportError("No module named 'smbus2'")
    sensor = reader(factory=no_smbus)
    sensor.step(0.0)
    assert sensor.snapshot(0.0)["house_pressure_status"] == "no_driver"

    def no_access(_device):
        raise PermissionError(13, "Permission denied")
    sensor = reader(factory=no_access)
    sensor.step(0.0)
    assert sensor.snapshot(0.0)["house_pressure_status"] == "no_access"


def test_without_a_sensor_it_looks_again_rarely(caplog):
    caplog.set_level(logging.INFO, logger="passivelink-house-pressure")
    bus = FakeBus({})
    sensor = reader(bus)
    for t in range(0, 900):
        sensor.step(float(t))
    assert sensor.status == "not_found"
    assert len(bus.probed) == 3 * len(hp.ADDRESSES)  # at 0, 300 and 600 s
    assert len(caplog.records) == 1


def test_a_lost_sensor_is_found_again():
    sdp = FakeSdp()
    sensor = reader(FakeBus({0x25: sdp}))
    sensor.step(0.0)
    last = run(sensor, 1.0, 10)
    sdp.fail_reads = hp.LOST_AFTER_FAILURES
    last = run(sensor, last + 1, hp.LOST_AFTER_FAILURES)
    assert sensor.status == "lost" and sensor.address is None
    assert sensor.snapshot(last + hp.FRESH_S + 1)["house_pressure_10s_pa"] is None
    run(sensor, last + 1, int(hp.RETRY_LOST_S) + 12)
    assert sensor.status == "ok" and sensor.address == 0x25


def test_one_disturbed_value_is_skipped():
    sdp = FakeSdp()
    sensor = reader(FakeBus({0x25: sdp}))
    sensor.step(0.0)
    run(sensor, 1.0, 5)
    sdp.garbage = True
    sensor.step(6.0)
    sdp.garbage = False
    run(sensor, 7.0, 5)
    assert sensor.status == "ok" and len(sensor.samples) == 10 and sensor.crc_errors == 1


def test_stack_effect_pa_physics_and_guards():
    # 23.2 C indoor vs 4.2 C outdoor at h = 0.25 m -> ~0.20 Pa buoyancy
    pa = hp.stack_effect_pa(23.2, 4.2, 0.25)
    assert 0.19 <= pa <= 0.21
    # Equal temperatures (summer) -> 0.0 Pa
    assert hp.stack_effect_pa(22.0, 22.0, 0.5) == 0.0
    # Height disabled or missing temp -> 0.0 Pa
    assert hp.stack_effect_pa(23.0, 4.0, 0.0) == 0.0
    assert hp.stack_effect_pa(None, 4.0, 0.5) == 0.0
    assert hp.stack_effect_pa(23.0, None, 0.5) == 0.0


def test_apply_pressure_compensation_preserves_raw_and_adjusts_both_means():
    raw_snap = {
        "house_pressure_pa": 0.18,
        "house_pressure_10s_pa": 0.19,
        "house_pressure_status": "ok",
    }
    comp = hp.apply_pressure_compensation(
        raw_snap,
        indoor_temp_c=23.2,
        outdoor_temp_c=4.2,
        stack_height_m=0.25,
        zero_offset_pa=-0.05,
    )
    assert comp["house_pressure_compensated"] is True
    assert comp["house_pressure_raw_pa"] == 0.18
    assert comp["house_pressure_raw_10s_pa"] == 0.19
    assert comp["house_pressure_stack_offset_pa"] == 0.2
    assert comp["house_pressure_zero_offset_pa"] == -0.05
    # 0.18 - 0.20 - 0.05 = -0.07
    assert comp["house_pressure_pa"] == -0.07
    assert comp["house_pressure_10s_pa"] == -0.06

    # Disabled compensation leaves values untouched
    plain = hp.apply_pressure_compensation(raw_snap, indoor_temp_c=23.2, outdoor_temp_c=4.2)
    assert plain["house_pressure_compensated"] is False
    assert plain["house_pressure_pa"] == 0.18
    assert plain["house_pressure_stack_offset_pa"] == 0.0

    # Missing readings remain None
    empty = hp.apply_pressure_compensation({"house_pressure_pa": None, "house_pressure_10s_pa": None},
                                           indoor_temp_c=23.2, outdoor_temp_c=4.2, stack_height_m=0.25)
    assert empty["house_pressure_pa"] is None and empty["house_pressure_10s_pa"] is None
