"""Air temperature and humidity from a Govee H5075 Bluetooth meter.

The H5075 needs no pairing: it broadcasts its reading every couple of seconds
as Bluetooth LE manufacturer data under company id 0xEC88. The six bytes are
``00 b1 b2 b3 battery 00``; ``b1 b2 b3`` is one big-endian number v (bit 23
set means below 0 degC) with v // 1000 = tenths of a degree C and
v % 1000 = tenths of a percent humidity.

AirMeter keeps the latest reading. GoveeScanner listens for about
``scan_s`` seconds every ``interval_s`` (short bursts, so the Pi's shared
Wi-Fi/Bluetooth radio is not scanning all the time) and feeds AirMeter. A shot
takes ``AirMeter.snapshot()``: the reading plus its age, or None when there is
no recent reading. Nothing here may slow or break a shot.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

GOVEE_COMPANY_ID = 0xEC88
GOVEE_NAME_PREFIX = "GVH5075"
# A reading older than this is not put on a shot (the meter or Bluetooth is gone).
MAX_AGE_S = 15 * 60
SCAN_S = 10.0
INTERVAL_S = 60.0


@dataclass(frozen=True)
class AirReading:
    """One broadcast from the meter."""

    temp_c: float
    humidity_pct: float
    battery_pct: int
    read_at: float  # epoch seconds when the Pi heard it
    address: str = ""

    @property
    def temp_f(self) -> float:
        """Temperature in degrees Fahrenheit."""
        return self.temp_c * 9.0 / 5.0 + 32.0


def decode_h5075(payload: bytes, read_at: float, address: str = "") -> Optional[AirReading]:
    """Decode the 0xEC88 manufacturer data (company id already removed)."""
    if len(payload) < 5:
        return None
    raw = int.from_bytes(payload[1:4], "big")
    negative = bool(raw & 0x800000)
    raw &= 0x7FFFFF
    temp_c = (raw // 1000) / 10.0
    humidity = (raw % 1000) / 10.0
    if negative:
        temp_c = -temp_c
    battery = payload[4]
    if not -40.0 <= temp_c <= 70.0 or not 0.0 <= humidity <= 100.0 or battery > 100:
        return None
    return AirReading(
        temp_c=temp_c,
        humidity_pct=humidity,
        battery_pct=battery,
        read_at=read_at,
        address=address,
    )


class AirMeter:
    """The latest reading, shared between the scanner thread and shot finalization."""

    def __init__(self, max_age_s: float = MAX_AGE_S, clock: Callable[[], float] = time.time):
        self._lock = threading.Lock()
        self._latest: Optional[AirReading] = None
        self._max_age_s = max_age_s
        self._clock = clock

    def update(self, reading: AirReading) -> None:
        """Keep this reading as the latest."""
        with self._lock:
            self._latest = reading

    def latest(self) -> Optional[AirReading]:
        """The latest reading, however old."""
        with self._lock:
            return self._latest

    def snapshot(self) -> Optional[dict]:
        """What a shot records, or None without a recent reading."""
        reading = self.latest()
        if reading is None:
            return None
        age = max(0.0, self._clock() - reading.read_at)
        if age > self._max_age_s:
            return None
        return {
            "temp_f": round(reading.temp_f, 1),
            "temp_c": round(reading.temp_c, 1),
            "humidity_pct": round(reading.humidity_pct, 1),
            "meter_battery_pct": reading.battery_pct,
            "age_s": round(age),
            "meter": "govee-h5075",
        }


class GoveeScanner:
    """Listens for the meter in short bursts on a daemon thread."""

    def __init__(
        self,
        meter: AirMeter,
        *,
        address: Optional[str] = None,
        scan_s: float = SCAN_S,
        interval_s: float = INTERVAL_S,
        scanner_factory: Optional[Callable[..., Any]] = None,
    ):
        self.meter = meter
        self.address = address.upper() if address else None
        self.scan_s = scan_s
        self.interval_s = interval_s
        self._scanner_factory = scanner_factory
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._announced = False

    def handle_advertisement(self, device: Any, advertisement: Any) -> None:
        """Bleak detection callback: decode a Govee broadcast if this is one."""
        address = str(getattr(device, "address", "") or "").upper()
        if self.address and address != self.address:
            return
        name = getattr(advertisement, "local_name", None) or getattr(device, "name", None) or ""
        data = (getattr(advertisement, "manufacturer_data", None) or {}).get(GOVEE_COMPANY_ID)
        if data is None or (not self.address and not name.startswith(GOVEE_NAME_PREFIX)):
            return
        reading = decode_h5075(bytes(data), time.time(), address)
        if reading is None:
            return
        self.meter.update(reading)
        if not self._announced:
            self._announced = True
            logger.info(
                "[AIR] %s %s: %.1f F, %.1f%% humidity, battery %d%%",
                name or "Govee",
                address,
                reading.temp_f,
                reading.humidity_pct,
                reading.battery_pct,
            )

    def start(self) -> None:
        """Start listening on a daemon thread (once)."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="air-meter", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop after the current burst."""
        self._stop.set()

    def _factory(self) -> Callable[..., Any]:
        if self._scanner_factory is not None:
            return self._scanner_factory
        from bleak import BleakScanner  # pylint: disable=import-outside-toplevel,import-error

        return BleakScanner

    def _run(self) -> None:
        try:
            factory = self._factory()
        except ImportError:
            logger.warning("[AIR] bleak is not installed; shots go without air readings")
            return
        failures = 0
        while not self._stop.is_set():
            try:
                asyncio.run(self._scan_once(factory))
                failures = 0
            except Exception as error:  # pylint: disable=broad-exception-caught
                failures += 1
                if failures in (1, 10) or failures % 60 == 0:
                    logger.warning("[AIR] Bluetooth scan failed (%d in a row): %s", failures, error)
            self._stop.wait(max(0.0, self.interval_s - self.scan_s))

    async def _scan_once(self, factory: Callable[..., Any]) -> None:
        scanner = factory(detection_callback=self.handle_advertisement)
        await scanner.start()
        try:
            await asyncio.sleep(self.scan_s)
        finally:
            await scanner.stop()
