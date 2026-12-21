"""Indoor-outdoor pressure from a Sensirion SDP3x / SDP8xx on the Pi's I2C bus (1.14.0-beta.42).

The sensor measures the pressure on its "+" port minus its "-" port. Mounted as the guide
(docs/trykmaaler.da.md) says, "+" is open to the room and "-" goes through a hose to the
outdoor air, so the value is indoor minus outdoor: positive = overpressure in the house.
``house_pressure_invert`` turns the sign round when the hoses sit the other way.

Both families speak the same commands (Sensirion datasheets SDP3x and SDP8xx, digital):

- addresses: SDP31/32/33 on 0x21 (address variants 0x22, 0x23), SDP800/810 on 0x25
- 0x3615: continuous differential pressure, temperature compensated, averaged until read
- 0x3FF9: stop continuous measurement (in continuous mode the sensor takes no other command)
- read 9 bytes: pressure, temperature, scale factor, each a big-endian int16 followed by
  CRC-8 (polynomial 0x31, init 0xFF, no reflection, no final XOR; CRC(0xBEEF) = 0x92)
- pressure [Pa] = raw / scale factor (sent with every value), temperature [°C] = raw / 200

The sensor is read about once a second in its own thread, so the RS485 control never waits
for I2C. The thread keeps the last minute of values; the controller only reads the means.
Without a bus (I2C off), without the Python driver (smbus2) or without a sensor the reader
stays quiet: one log line, a status for the diagnostics, no values (so Home Assistant creates
no entities), and a new look every few minutes.
"""
from __future__ import annotations

import logging
import os
import struct
import threading
import time
from collections import deque
from typing import Callable, Protocol

LOG = logging.getLogger("passivelink-house-pressure")

I2C_DEVICE = os.getenv("DANTHERM_I2C_DEVICE", "/dev/i2c-1")
# SDP3x (0x21, or 0x22/0x23 for the address variants) and SDP8xx (0x25), in this order.
ADDRESSES = (0x21, 0x22, 0x23, 0x25)
CMD_START_DP_AVERAGE = 0x3615
CMD_STOP = 0x3FF9
# The first value is ready 8 ms after the start command; the next command may follow 0.5 ms
# after a stop (datasheet). A little extra on both.
START_DELAY_S = 0.02
STOP_DELAY_S = 0.002
READ_LENGTH = 9
TEMPERATURE_SCALE = 200.0
CRC_POLYNOMIAL = 0x31
CRC_INIT = 0xFF
# Measuring range by scale factor (Pa per count), for the status line only.
RANGE_BY_SCALE = {20: 1500, 60: 500, 240: 125}
# Dry-air density*g factor: (101325 Pa / 287.05 J/(kg*K)) * 9.80665 m/s^2 = 3461.8 Pa*K/m.
# Stack effect: dP_stack = (rho_out - rho_in) * g * h_eff = STACK_RHO_G_FACTOR * h_eff * (1/T_out - 1/T_in).
STACK_RHO_G_FACTOR = (101325.0 / 287.05) * 9.80665

READ_INTERVAL_S = 1.0
# A value older than this is not a measurement any more.
FRESH_S = 5.0
SHORT_WINDOW_S = 10.0
LONG_WINDOW_S = 60.0
# A mean needs at least this many values in its window (half of it at one value a second,
# a few less for the short one), so a start or a gap never gives a mean of one or two values.
SHORT_MIN_SAMPLES = 5
LONG_MIN_SAMPLES = 20
# Failed reads in a row before the sensor counts as lost (then it is looked for again).
LOST_AFTER_FAILURES = 5
# How soon a lost sensor is looked for again, and how often a missing bus/driver/sensor.
RETRY_LOST_S = 10.0
RESCAN_S = 300.0

STATUS_TEXT = {
    "starting": "Trykmåleren startes.",
    "ok": "Trykmåleren virker.",
    "no_driver": "Ingen trykmåler: Python-modulet smbus2 mangler på Pi'en.",
    "no_bus": "Ingen trykmåler: I2C er ikke slået til på Pi'en.",
    "no_access": "Ingen trykmåler: programmet må ikke bruge I2C (brugeren skal være i gruppen i2c).",
    "not_found": "Ingen trykmåler fundet på I2C (adresse 0x21, 0x22, 0x23 eller 0x25).",
    "lost": "Trykmåleren svarer ikke. Den søges igen.",
}


class MeasurementError(ValueError):
    """Bytes from the sensor that are not a valid measurement (length, CRC or scale factor)."""


class I2CBus(Protocol):
    def write(self, address: int, data: bytes) -> None: ...

    def read(self, address: int, length: int) -> bytes: ...

    def close(self) -> None: ...


def crc8(data: bytes) -> int:
    """Sensirion CRC-8: polynomial 0x31, init 0xFF, no reflection, no final XOR."""
    crc = CRC_INIT
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ CRC_POLYNOMIAL) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def command_bytes(command: int) -> bytes:
    return command.to_bytes(2, "big")


def parse_measurement(data: bytes) -> tuple[float, float, int]:
    """(pressure in Pa, temperature in °C, scale factor) from the 9 bytes the sensor sends."""
    if len(data) != READ_LENGTH:
        raise MeasurementError(f"expected {READ_LENGTH} bytes, got {len(data)}")
    words = []
    for offset in range(0, READ_LENGTH, 3):
        word = bytes(data[offset:offset + 2])
        if crc8(word) != data[offset + 2]:
            raise MeasurementError(f"CRC error in word {offset // 3}")
        words.append(struct.unpack(">h", word)[0])
    pressure_raw, temperature_raw, scale = words
    if scale <= 0:
        raise MeasurementError(f"invalid scale factor {scale}")
    return pressure_raw / scale, temperature_raw / TEMPERATURE_SCALE, scale


class Smbus2Bus:
    """The real bus: plain I2C read/write transfers (no register byte) through smbus2."""

    def __init__(self, device: str) -> None:
        from smbus2 import SMBus, i2c_msg  # ImportError: no driver

        self._msg = i2c_msg
        self._bus = SMBus(device)

    def write(self, address: int, data: bytes) -> None:
        self._bus.i2c_rdwr(self._msg.write(address, list(data)))

    def read(self, address: int, length: int) -> bytes:
        message = self._msg.read(address, length)
        self._bus.i2c_rdwr(message)
        return bytes(list(message))

    def close(self) -> None:
        self._bus.close()


def find_sensor(bus: I2CBus, addresses: tuple[int, ...] = ADDRESSES,
                sleep: Callable[[float], None] = time.sleep) -> tuple[int, int] | None:
    """Look for a sensor and leave it measuring: (address, scale factor), or None.

    An address that does not answer the stop command is empty. One that answers must also
    give a measurement with valid CRCs after the start command, else it is something else
    and is stopped and left alone.
    """
    for address in addresses:
        try:
            # A sensor still measuring from before a restart only takes the stop command.
            bus.write(address, command_bytes(CMD_STOP))
        except OSError:
            continue
        sleep(STOP_DELAY_S)
        try:
            bus.write(address, command_bytes(CMD_START_DP_AVERAGE))
            sleep(START_DELAY_S)
            _pressure, _temperature, scale = parse_measurement(bus.read(address, READ_LENGTH))
        except (OSError, MeasurementError):
            try:
                bus.write(address, command_bytes(CMD_STOP))
            except OSError:
                pass
            continue
        return address, scale
    return None


def model_for(address: int | None) -> str | None:
    if address is None:
        return None
    return "SDP8xx" if address == 0x25 else "SDP3x"


class HousePressureSensor:
    """Background reader for the differential pressure sensor (one thread, about 1 Hz)."""

    def __init__(self, *, invert: Callable[[], bool] = lambda: False, device: str = I2C_DEVICE,
                 bus_factory: Callable[[str], I2CBus] = Smbus2Bus,
                 exists: Callable[[str], bool] = os.path.exists,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._invert = invert
        self.device = device
        self._bus_factory = bus_factory
        self._exists = exists
        self._clock = clock
        self._sleep = sleep
        self.lock = threading.Lock()
        # (monotonic time, raw Pa with the sensor's own sign, °C) of the last LONG_WINDOW_S.
        self.samples: deque[tuple[float, float, float]] = deque()
        self.status = "starting"
        self.bus: I2CBus | None = None
        self.address: int | None = None
        self.scale: int | None = None
        self.failures = 0
        self.crc_errors = 0
        self.read_errors = 0
        self.found_once = False
        self.next_attempt = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- reading ---------------------------------------------------------------------------

    def _set_status(self, status: str) -> None:
        previous, self.status = self.status, status
        if status == previous:
            return
        if status == "ok":
            scale = self.scale
            span = RANGE_BY_SCALE.get(scale or 0)
            LOG.info("Trykmåler fundet: %s på 0x%02x (skala %s%s)", model_for(self.address), self.address or 0,
                     scale, f", ±{span} Pa" if span else "")
        elif status == "lost":
            LOG.warning("Trykmåleren svarer ikke (0x%02x); den søges igen", self.address or 0)
        else:
            # One line when the sensor is not there; nothing more while that stays so.
            LOG.info("%s", STATUS_TEXT.get(status, status))

    def _close_bus(self) -> None:
        bus, self.bus = self.bus, None
        if bus is not None:
            try:
                bus.close()
            except OSError:
                pass

    def _connect(self, now: float) -> None:
        if self.bus is None:
            if not self._exists(self.device):
                self._set_status("no_bus")
                self.next_attempt = now + RESCAN_S
                return
            try:
                self.bus = self._bus_factory(self.device)
            except ImportError:
                self._set_status("no_driver")
                self.next_attempt = now + RESCAN_S
                return
            except PermissionError:
                self._set_status("no_access")
                self.next_attempt = now + RESCAN_S
                return
            except OSError:
                self._set_status("no_bus")
                self.next_attempt = now + RESCAN_S
                return
        try:
            found = find_sensor(self.bus, sleep=self._sleep)
        except OSError:
            found = None
        if found is None:
            self._close_bus()
            self._set_status("lost" if self.found_once else "not_found")
            self.next_attempt = now + (RETRY_LOST_S if self.found_once else RESCAN_S)
            return
        self.address, self.scale = found
        self.failures = 0
        self.found_once = True
        self._set_status("ok")

    def _fail(self, now: float) -> None:
        self.failures += 1
        if self.failures < LOST_AFTER_FAILURES:
            return
        self._set_status("lost")
        self.address = None
        self.failures = 0
        self._close_bus()
        self.next_attempt = now + RETRY_LOST_S

    def step(self, now: float | None = None) -> None:
        """One cycle: find the sensor when needed, else read one value. Never raises."""
        now = self._clock() if now is None else now
        if self.address is None or self.bus is None:
            if now >= self.next_attempt:
                self._connect(now)
            return
        try:
            pressure, temperature, scale = parse_measurement(self.bus.read(self.address, READ_LENGTH))
        except MeasurementError:
            # A disturbed transfer: the value is skipped (the sensor keeps averaging until the next read).
            self.crc_errors += 1
            self._fail(now)
            return
        except OSError:
            self.read_errors += 1
            self._fail(now)
            return
        with self.lock:
            self.samples.append((now, pressure, temperature))
            while self.samples and now - self.samples[0][0] > LONG_WINDOW_S:
                self.samples.popleft()
        self.scale = scale
        self.failures = 0
        self._set_status("ok")

    def _run(self) -> None:
        while not self._stop.is_set():
            started = self._clock()
            try:
                self.step(started)
            except Exception as error:  # noqa: BLE001 - the reader must never stop
                LOG.debug("Pressure read failed: %s", error)
            self._stop.wait(max(0.2, READ_INTERVAL_S - (self._clock() - started)))
        self._close_bus()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="house-pressure", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=2.0)

    # -- values ----------------------------------------------------------------------------

    def snapshot(self, now: float | None = None) -> dict[str, object]:
        """The means for the controller state (house_pressure_* keys); None without fresh values."""
        now = self._clock() if now is None else now
        with self.lock:
            samples = list(self.samples)
        sign = -1.0 if self._invert() else 1.0
        age = now - samples[-1][0] if samples else None
        fresh = age is not None and age <= FRESH_S
        short = [sample for sample in samples if now - sample[0] < SHORT_WINDOW_S] if fresh else []
        long = [sample for sample in samples if now - sample[0] < LONG_WINDOW_S] if fresh else []

        def mean(values: list[float]) -> float:
            return sum(values) / len(values)

        short_mean = sign * mean([s[1] for s in short]) if len(short) >= SHORT_MIN_SAMPLES else None
        long_mean = sign * mean([s[1] for s in long]) if len(long) >= LONG_MIN_SAMPLES else None
        temperature = mean([s[2] for s in short]) if short else None
        span = RANGE_BY_SCALE.get(self.scale or 0)
        status = self.status
        return {
            # Indoor minus outdoor, positive = overpressure: the 60 s mean, and the 10 s mean for control.
            "house_pressure_pa": None if long_mean is None else round(long_mean, 2),
            "house_pressure_10s_pa": None if short_mean is None else round(short_mean, 2),
            "house_pressure_temperature": None if temperature is None else round(temperature, 2),
            "house_pressure_age_seconds": None if age is None else round(age, 1),
            "house_pressure_status": status,
            "house_pressure_sensor": (None if self.address is None else
                                      f"{model_for(self.address)} på 0x{self.address:02x}"
                                      + (f" (±{span} Pa)" if span else "")),
            "house_pressure_inverted": sign < 0,
            "house_pressure_read_errors": self.read_errors + self.crc_errors,
            # The single information line for the diagnostics while there is no sensor.
            "house_pressure_note": None if status in ("ok", "starting") else STATUS_TEXT.get(status, status),
        }


def stack_effect_pa(
    indoor_temp_c: float | None,
    outdoor_temp_c: float | None,
    height_m: float,
) -> float:
    """Thermal buoyancy pressure at ``height_m`` above the house's neutral plane (Pa).

    Positive when indoor air is warmer than outdoor air (warm air pushing up at the ceiling).
    Returns 0.0 when disabled (height_m == 0) or if either temperature is missing/unreasonable.
    """
    try:
        h = float(height_m)
    except (TypeError, ValueError):
        return 0.0
    if abs(h) < 1e-9 or indoor_temp_c is None or outdoor_temp_c is None:
        return 0.0
    t_in_k = float(indoor_temp_c) + 273.15
    t_out_k = float(outdoor_temp_c) + 273.15
    if t_in_k <= 200.0 or t_out_k <= 200.0:
        return 0.0
    return STACK_RHO_G_FACTOR * h * (1.0 / t_out_k - 1.0 / t_in_k)


def apply_pressure_compensation(
    snapshot: dict[str, object],
    *,
    indoor_temp_c: float | None = None,
    outdoor_temp_c: float | None = None,
    stack_height_m: float = 0.0,
    zero_offset_pa: float = 0.0,
) -> dict[str, object]:
    """Return a copy of a pressure snapshot adjusted for stack effect and static zero offset.

    Raw (sign-corrected) readings are preserved in ``house_pressure_raw_pa`` and
    ``house_pressure_raw_10s_pa`` while ``house_pressure_pa`` and ``house_pressure_10s_pa``
    hold the calculated real indoor-minus-outdoor house pressure.
    """
    out = dict(snapshot)
    try:
        h = float(stack_height_m or 0.0)
    except (TypeError, ValueError):
        h = 0.0
    try:
        zero = float(zero_offset_pa or 0.0)
    except (TypeError, ValueError):
        zero = 0.0
    stack_pa = stack_effect_pa(indoor_temp_c, outdoor_temp_c, h)
    adjust = -stack_pa + zero
    compensated = abs(h) > 1e-9 or abs(zero) > 1e-9

    raw_60 = out.get("house_pressure_pa")
    raw_10 = out.get("house_pressure_10s_pa")
    out["house_pressure_raw_pa"] = raw_60
    out["house_pressure_raw_10s_pa"] = raw_10
    if isinstance(raw_60, (int, float)) and not isinstance(raw_60, bool):
        out["house_pressure_pa"] = round(float(raw_60) + adjust, 2)
    if isinstance(raw_10, (int, float)) and not isinstance(raw_10, bool):
        out["house_pressure_10s_pa"] = round(float(raw_10) + adjust, 2)
    out["house_pressure_stack_offset_pa"] = round(stack_pa, 2)
    out["house_pressure_stack_height_m"] = round(h, 2)
    out["house_pressure_zero_offset_pa"] = round(zero, 2)
    out["house_pressure_compensated"] = compensated
    return out


__all__ = [
    "ADDRESSES", "CMD_START_DP_AVERAGE", "CMD_STOP", "HousePressureSensor", "MeasurementError",
    "STACK_RHO_G_FACTOR", "apply_pressure_compensation", "crc8", "find_sensor",
    "parse_measurement", "stack_effect_pa",
]
