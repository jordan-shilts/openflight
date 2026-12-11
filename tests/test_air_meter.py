"""Govee H5075 air meter: decoding, staleness, the scanner and the shot stamp."""

import asyncio
import sys
import threading
from datetime import datetime
from types import SimpleNamespace

import pytest

from openflight import air_meter, server
from openflight.air_meter import (
    GOVEE_COMPANY_ID,
    AirMeter,
    AirReading,
    GoveeScanner,
    decode_h5075,
)
from openflight.launch_monitor import Shot

ADDRESS = "A4:C1:38:60:E6:CD"
# Read off the meter on 2026-12-11: 20.0 C, 35.8 %, battery 100 %.
GARAGE = bytes.fromhex("00030ea66400")


def test_decode_reading_from_the_real_meter():
    reading = decode_h5075(GARAGE, 1000.0, ADDRESS)
    assert reading == AirReading(20.0, 35.8, 100, 1000.0, ADDRESS)
    assert reading.temp_f == pytest.approx(68.0)


def test_decode_below_freezing():
    # -5.3 C, 61.2 %: bit 23 marks the minus sign.
    raw = (53 * 1000 + 612) | 0x800000
    payload = bytes([0]) + raw.to_bytes(3, "big") + bytes([87, 0])
    reading = decode_h5075(payload, 0.0)
    assert reading.temp_c == pytest.approx(-5.3)
    assert reading.humidity_pct == pytest.approx(61.2)
    assert reading.battery_pct == 87
    assert reading.temp_f == pytest.approx(22.46)


def test_decode_zero_degrees():
    payload = bytes([0]) + (450).to_bytes(3, "big") + bytes([50, 0])
    reading = decode_h5075(payload, 0.0)
    assert reading.temp_c == 0.0
    assert reading.humidity_pct == pytest.approx(45.0)


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        bytes.fromhex("00030ea6"),  # too short: no battery byte
        bytes([0]) + (999 * 1000).to_bytes(3, "big") + bytes([100, 0]),  # 99.9 C
        bytes([0]) + (200358).to_bytes(3, "big") + bytes([101, 0]),  # battery 101 %
    ],
)
def test_decode_rejects_nonsense(payload):
    assert decode_h5075(payload, 0.0) is None


def test_decode_top_of_the_humidity_range():
    payload = bytes([0]) + (200999).to_bytes(3, "big") + bytes([100, 0])
    assert decode_h5075(payload, 0.0).humidity_pct == pytest.approx(99.9)


def test_snapshot_reports_reading_and_age():
    now = [1000.0]
    meter = AirMeter(clock=lambda: now[0])
    assert meter.snapshot() is None
    meter.update(decode_h5075(GARAGE, 990.0, ADDRESS))
    assert meter.snapshot() == {
        "temp_f": 68.0,
        "temp_c": 20.0,
        "humidity_pct": 35.8,
        "meter_battery_pct": 100,
        "age_s": 10,
        "meter": "govee-h5075",
    }


def test_snapshot_drops_a_stale_reading():
    now = [10_000.0]
    meter = AirMeter(max_age_s=900, clock=lambda: now[0])
    meter.update(decode_h5075(GARAGE, now[0] - 900, ADDRESS))
    assert meter.snapshot()["age_s"] == 900
    now[0] += 1
    assert meter.snapshot() is None


def test_snapshot_never_reports_negative_age():
    meter = AirMeter(clock=lambda: 100.0)
    meter.update(decode_h5075(GARAGE, 105.0))  # clock stepped back after the read
    assert meter.snapshot()["age_s"] == 0


def _advert(name="GVH5075_E6CD", data=GARAGE, company=GOVEE_COMPANY_ID):
    return SimpleNamespace(local_name=name, manufacturer_data={company: data} if data else {})


def _device(address=ADDRESS, name=None):
    return SimpleNamespace(address=address, name=name)


def test_scanner_takes_a_govee_broadcast():
    meter = AirMeter()
    GoveeScanner(meter).handle_advertisement(_device(), _advert())
    assert meter.latest().temp_c == 20.0
    assert meter.latest().address == ADDRESS


@pytest.mark.parametrize(
    "device,advert",
    [
        (_device(), _advert(name="SomethingElse")),  # 0xEC88 but not a GVH5075
        (_device(), _advert(data=None)),  # a Govee with no reading
        (_device(), _advert(company=0x004C)),  # another maker's data
        (_device(), _advert(data=b"\x00\x01")),  # undecodable
    ],
)
def test_scanner_ignores_other_broadcasts(device, advert):
    meter = AirMeter()
    GoveeScanner(meter).handle_advertisement(device, advert)
    assert meter.latest() is None


def test_scanner_uses_the_device_name_when_the_advert_has_none():
    meter = AirMeter()
    advert = SimpleNamespace(local_name=None, manufacturer_data={GOVEE_COMPANY_ID: GARAGE})
    GoveeScanner(meter).handle_advertisement(_device(name="GVH5075_E6CD"), advert)
    assert meter.latest() is not None


def test_scanner_with_an_address_only_takes_that_meter():
    meter = AirMeter()
    scanner = GoveeScanner(meter, address=ADDRESS.lower())
    scanner.handle_advertisement(_device(address="A4:C1:38:00:00:01"), _advert())
    assert meter.latest() is None
    # With an address the name does not matter (a renamed meter still counts).
    scanner.handle_advertisement(_device(), _advert(name=None))
    assert meter.latest().address == ADDRESS


class _FakeBleakScanner:
    """Stands in for bleak.BleakScanner: replays one broadcast while started."""

    def __init__(self, owner, detection_callback):
        self.owner = owner
        self.callback = detection_callback

    async def start(self):
        self.owner.starts += 1
        self.callback(_device(), _advert())

    async def stop(self):
        self.owner.stops += 1
        self.owner.scanner.stop()


def test_scan_loop_reads_in_bursts_and_stops():
    meter = AirMeter()
    owner = SimpleNamespace(starts=0, stops=0, scanner=None)
    scanner = GoveeScanner(
        meter,
        scan_s=0.01,
        interval_s=0.01,
        scanner_factory=lambda **kw: _FakeBleakScanner(owner, **kw),
    )
    owner.scanner = scanner
    scanner._run()  # pylint: disable=protected-access
    assert (owner.starts, owner.stops) == (1, 1)
    assert meter.latest().humidity_pct == 35.8


def test_scan_failures_do_not_end_the_loop(caplog):
    meter = AirMeter()
    calls = []
    scanner = GoveeScanner(meter, scan_s=0.0, interval_s=0.0)

    class _Broken:
        def __init__(self, **_kw):
            pass

        async def start(self):
            calls.append(1)
            if len(calls) >= 3:
                scanner.stop()
            raise RuntimeError("org.bluez.Error.NotReady")

        async def stop(self):
            pass

    scanner._scanner_factory = _Broken  # pylint: disable=protected-access
    scanner._run()  # pylint: disable=protected-access
    assert len(calls) == 3
    assert "Bluetooth scan failed (1 in a row)" in caplog.text


def test_missing_bleak_is_logged_not_raised(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "bleak", None)  # makes the import fail
    scanner = GoveeScanner(AirMeter())
    scanner._run()  # pylint: disable=protected-access
    assert "bleak is not installed" in caplog.text


def test_start_runs_on_a_daemon_thread_once():
    started = threading.Event()
    scanner = GoveeScanner(AirMeter(), scan_s=0.0, interval_s=0.0)

    def fake_run():
        started.set()

    scanner._run = fake_run  # pylint: disable=protected-access
    scanner.start()
    scanner.start()
    assert started.wait(1.0)
    assert scanner._thread.daemon  # pylint: disable=protected-access


def test_scan_once_stops_the_scanner_even_when_sleep_is_cancelled():
    events = []

    class _Scanner:
        def __init__(self, **_kw):
            pass

        async def start(self):
            events.append("start")

        async def stop(self):
            events.append("stop")

    scanner = GoveeScanner(AirMeter(), scan_s=10.0)

    async def run():
        task = asyncio.ensure_future(scanner._scan_once(_Scanner))  # pylint: disable=protected-access
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert events == ["start", "stop"]


# --- the shot stamp ---------------------------------------------------------


def _shot():
    return Shot(ball_speed_mph=100.0, timestamp=datetime.now())


def test_shot_gets_the_latest_air_reading(monkeypatch):
    meter = AirMeter(clock=lambda: 1010.0)
    meter.update(decode_h5075(GARAGE, 1000.0, ADDRESS))
    monkeypatch.setattr(server, "air_meter", meter)
    shot = _shot()
    server._stamp_air(shot)  # pylint: disable=protected-access
    assert shot.air["temp_f"] == 68.0
    assert shot.air["age_s"] == 10
    assert shot.to_dict()["air"] == shot.air
    assert server.shot_to_dict(shot)["air"] == shot.air


def test_shot_without_a_meter_or_reading_has_no_air(monkeypatch):
    monkeypatch.setattr(server, "air_meter", None)
    shot = _shot()
    server._stamp_air(shot)  # pylint: disable=protected-access
    assert shot.air is None and shot.to_dict()["air"] is None

    monkeypatch.setattr(server, "air_meter", AirMeter())
    server._stamp_air(shot)  # pylint: disable=protected-access
    assert shot.air is None


def test_an_existing_air_reading_is_kept(monkeypatch):
    meter = AirMeter()
    meter.update(decode_h5075(GARAGE, 0.0))
    monkeypatch.setattr(server, "air_meter", meter)
    shot = _shot()
    shot.air = {"temp_f": 50.0}
    server._stamp_air(shot)  # pylint: disable=protected-access
    assert shot.air == {"temp_f": 50.0}


def test_a_broken_meter_never_fails_the_shot(monkeypatch):
    class _Broken:
        def snapshot(self):
            raise OSError("bluetooth went away")

    monkeypatch.setattr(server, "air_meter", _Broken())
    shot = _shot()
    server._stamp_air(shot)  # pylint: disable=protected-access
    assert shot.air is None


def test_to_dict_copies_the_air_reading():
    shot = _shot()
    shot.air = {"temp_f": 68.0}
    data = shot.to_dict()
    data["air"]["temp_f"] = 0.0
    assert shot.air["temp_f"] == 68.0


def test_module_defaults():
    assert air_meter.MAX_AGE_S == 900
    assert air_meter.SCAN_S < air_meter.INTERVAL_S
