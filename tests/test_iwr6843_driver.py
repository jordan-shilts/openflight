"""Tests for the IWR6843 CLI and dump serial contract."""

from __future__ import annotations

import numpy as np
import pytest

from openflight.iwr6843.driver import IWR6843Radar
from openflight.iwr6843.dump import TEMP_REPORT_KEYS, pack_dump


def test_send_config_rejects_missing_cli_acknowledgement(tmp_path, monkeypatch):
    """A wedged board must not be reported as configured and armed."""
    config = tmp_path / "radar.cfg"
    config.write_text("sensorStart\n", encoding="utf-8")
    radar = IWR6843Radar.__new__(IWR6843Radar)
    monkeypatch.setattr(radar, "drain_stale_output", lambda: 0)
    monkeypatch.setattr(radar, "cmd", lambda *_args, **_kwargs: "")

    with pytest.raises(RuntimeError, match="did not acknowledge"):
        radar.send_config(str(config))


def test_stop_sensor_requires_acknowledgement_and_inactive_health(monkeypatch):
    """Shutdown must leave firmware idle rather than merely close the host UART."""
    radar = IWR6843Radar.__new__(IWR6843Radar)
    responses = iter(["sensorStop\nDone\nl3dump:/>", "stats\nactive=0\nDone\nl3dump:/>"])
    calls = []

    def fake_cmd(command, window):
        calls.append((command, window))
        return next(responses)

    monkeypatch.setattr(radar, "cmd", fake_cmd)

    radar.stop_sensor()

    assert calls == [("sensorStop", 3.0), ("stats", 2.0)]


def test_stop_sensor_rejects_firmware_that_remains_active(monkeypatch):
    radar = IWR6843Radar.__new__(IWR6843Radar)
    responses = iter(["sensorStop\nDone\n", "stats\nactive=1\nDone\n"])
    monkeypatch.setattr(radar, "cmd", lambda *_args: next(responses))

    with pytest.raises(RuntimeError, match="remained active"):
        radar.stop_sensor()


def test_send_config_flushes_previous_mmwave_profile_when_config_omits_flush(tmp_path, monkeypatch):
    """Repeated startup must not exhaust the firmware's mmWave profile slots."""
    config = tmp_path / "radar.cfg"
    config.write_text("dfeDataOutputMode 1\nsensorStart\n", encoding="utf-8")
    commands = []
    radar = IWR6843Radar.__new__(IWR6843Radar)
    monkeypatch.setattr(radar, "drain_stale_output", lambda: 0)

    def command(line, *_args, **_kwargs):
        commands.append(line)
        if line == "stats":
            return "active=1\nDone\n"
        return "Done\n"

    monkeypatch.setattr(radar, "cmd", command)

    radar.send_config(str(config))

    assert commands == [
        "sensorStop",
        "flushCfg",
        "dfeDataOutputMode 1",
        "sensorStart",
        "stats",
    ]


def test_send_config_waits_for_sensor_to_become_active(tmp_path, monkeypatch):
    """sensorStart may acknowledge before RF calibration and HWA startup finish."""
    config = tmp_path / "radar.cfg"
    config.write_text("sensorStart\n", encoding="utf-8")
    statuses = iter(
        (
            "active=0 calib=0x0 hwa_frames=0\nDone\n",
            "active=0 calib=0x1ffe hwa_frames=0\nDone\n",
            "active=1 calib=0x1ffe hwa_frames=2\nDone\n",
        )
    )
    commands = []
    radar = IWR6843Radar.__new__(IWR6843Radar)
    monkeypatch.setattr(radar, "drain_stale_output", lambda: 0)

    def command(line, *_args, **_kwargs):
        commands.append(line)
        return next(statuses) if line == "stats" else "Done\n"

    monkeypatch.setattr(radar, "cmd", command)

    radar.send_config(str(config))

    assert commands == ["sensorStop", "flushCfg", "sensorStart", "stats", "stats", "stats"]


class FakeSerial:
    """Serial double that exposes the in_waiting/read/write pieces read_dump uses."""

    def __init__(self, payload: bytes):
        self.payload = bytearray(payload)
        self.writes = []

    @property
    def in_waiting(self):
        return len(self.payload)

    def reset_input_buffer(self):
        pass

    def write(self, data: bytes):
        self.writes.append(data)

    def read(self, nbytes: int):
        nbytes = min(nbytes, len(self.payload))
        chunk = self.payload[:nbytes]
        del self.payload[:nbytes]
        return bytes(chunk)


def test_read_dump_waits_for_cli_ready_after_binary_payload():
    raw = pack_dump(np.ones((2, 6, 4, 7), dtype=complex), n_tx=3, version=3)

    class ChunkedSerial:
        def __init__(self):
            self.chunks = [bytearray(b"l3dump\r\n" + raw), bytearray(b"Done\r\nl3dump:/>")]
            self.writes = []
            self.delay_next_chunk = False

        @property
        def in_waiting(self):
            if self.delay_next_chunk:
                return 0
            return len(self.chunks[0]) if self.chunks else 0

        def reset_input_buffer(self):
            return None

        def write(self, value):
            self.writes.append(value)

        def read(self, count):
            if self.delay_next_chunk:
                self.delay_next_chunk = False
                return b""
            if not self.chunks:
                return b""
            chunk = self.chunks[0]
            data = bytes(chunk[:count])
            del chunk[:count]
            if not chunk:
                self.chunks.pop(0)
                if self.chunks:
                    self.delay_next_chunk = True
            return data

    radar = IWR6843Radar.__new__(IWR6843Radar)
    radar.ser = ChunkedSerial()

    assert radar.read_dump(timeout_s=0.1) == raw
    assert radar.ser.chunks == []
    assert radar.ser.writes == [b"l3dump\n"]


def test_read_dump_reports_firmware_restart_error_after_binary_payload():
    raw = pack_dump(np.ones((1, 3, 4, 4), dtype=complex), n_tx=3, version=3)
    radar = IWR6843Radar.__new__(IWR6843Radar)
    radar.ser = FakeSerial(b"l3dump\r\n" + raw + b"Error: RF restart failed\r\n")

    with pytest.raises(RuntimeError, match="RF restart failed"):
        radar.read_dump(timeout_s=0.1)


def test_read_dump_sizes_v5_header_extension():
    report = {key: index + 40 for index, key in enumerate(TEMP_REPORT_KEYS)}
    raw = pack_dump(
        np.zeros((2, 4, 4, 8), dtype=complex),
        n_tx=2,
        version=5,
        temperature_report=report,
    )
    serial = FakeSerial(b"cli echo\r\n" + raw + b"trailing cli noise")
    radar = IWR6843Radar.__new__(IWR6843Radar)
    radar.ser = serial

    dump = radar.read_dump(timeout_s=0.1)

    assert dump == raw
    assert serial.writes == [b"l3dump\n"]


class FakeClock:
    """Stands in for the driver's ``time`` module; only silent reads move it."""

    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def monotonic(self):
        return self.now


class ScriptedSerial:
    """A port that plays bytes and silences in order, on a fake clock.

    ``script`` holds byte chunks and pauses in seconds. A read during a pause
    waits like the real port: up to its 0.3 s timeout, returning nothing, or
    until the pause ends and the next bytes are there. After the script the
    line stays silent.
    """

    TIMEOUT_S = 0.3

    def __init__(self, script, clock: FakeClock):
        self.script = [bytearray(item) if isinstance(item, bytes) else item for item in script]
        self.clock = clock
        self.writes = []
        self.last_byte_at = None

    @property
    def in_waiting(self):
        return len(self.script[0]) if self.script and isinstance(self.script[0], bytearray) else 0

    def reset_input_buffer(self):
        return None

    def write(self, value):
        self.writes.append(value)

    def read(self, count):
        if not self.script:
            self.clock.now += self.TIMEOUT_S
            return b""
        if not isinstance(self.script[0], bytearray):
            if self.script[0] > self.TIMEOUT_S:
                self.script[0] -= self.TIMEOUT_S
                self.clock.now += self.TIMEOUT_S
                return b""
            self.clock.now += self.script.pop(0)
            if not self.script:
                return b""
        chunk = self.script[0]
        data = bytes(chunk[:count])
        del chunk[:count]
        if not chunk:
            self.script.pop(0)
        self.last_byte_at = self.clock.now
        return data


def scripted_radar(script, monkeypatch):
    import openflight.iwr6843.driver as driver_module

    clock = FakeClock()
    monkeypatch.setattr(driver_module, "time", clock)
    radar = IWR6843Radar.__new__(IWR6843Radar)
    radar.ser = ScriptedSerial(script, clock)
    return radar, clock


def test_a_dump_that_lost_bytes_frees_the_radar_in_about_a_second(monkeypatch):
    """A short dump is not a slow one: its bytes were lost, and no more come.

    Recorder sessions 2026-11-10..19: all 41 short dumps with a logged
    duration ended exactly when a full one would have (2.41 s; bytes went
    missing in between), and the reader then sat out the old 4 s tolerance,
    so the radar took no swing for 6.6 s (8.5 s on the larger club profile).
    """
    raw = pack_dump(np.ones((2, 6, 4, 64), dtype=complex), n_tx=3, version=3)
    lost = 300
    radar, clock = scripted_radar([b"l3dump\r\n" + raw[:-lost] + b"Done\r\n"], monkeypatch)

    dump = radar.read_dump()

    assert len(dump) < len(raw)
    assert clock.now - radar.ser.last_byte_at <= 1.5


@pytest.mark.parametrize("silence_s", [0.06, 0.5])
def test_the_silence_before_the_payload_is_waited_out(monkeypatch, silence_s):
    """The firmware goes quiet between the command echo and the header.

    It finishes the post-trigger frames (a 250 ms limit in l3_dump.c), stops
    the sensor and reads the temperature first: 0.06 s on every one of the
    1096 complete dumps on record, by the header's own clock. Twice the
    firmware's limit must still read as a normal dump.
    """
    raw = pack_dump(np.ones((2, 6, 4, 64), dtype=complex), n_tx=3, version=3)
    radar, _clock = scripted_radar([b"l3dump\r\n", silence_s, raw + b"Done\r\n"], monkeypatch)

    assert radar.read_dump() == raw


def test_a_ti_that_sends_nothing_at_all_is_given_up_on_in_seconds(monkeypatch):
    """No firmware running: the full 40 s kept the kiosk off Ready on each such swing."""
    radar, clock = scripted_radar([], monkeypatch)
    started = clock.now

    assert radar.read_dump() == b""
    assert 3.0 <= clock.now - started <= 4.0


def test_an_echo_late_by_the_longest_rf_restart_seen_is_still_waited_for(monkeypatch):
    raw = pack_dump(np.ones((2, 6, 4, 64), dtype=complex), n_tx=3, version=3)
    radar, _clock = scripted_radar([1.5, b"l3dump\r\n", raw + b"Done\r\n"], monkeypatch)

    assert radar.read_dump() == raw


def test_reopen_takes_the_port_the_ti_came_back_on(monkeypatch):
    from openflight.iwr6843 import driver

    class DeadHandle:
        def close(self):
            raise OSError("device disconnected")

    radar = driver.IWR6843Radar.__new__(driver.IWR6843Radar)
    radar.port, radar.ser = "/dev/ttyUSB0", DeadHandle()
    asked = []
    back = [None, "/dev/ttyUSB2"]

    def detect(_baud, *, window_s, prefer):
        asked.append(prefer)
        return back.pop(0)

    monkeypatch.setattr(radar, "detect_port", detect)
    monkeypatch.setattr(driver, "open_port", lambda port, _baud: f"handle on {port}")

    assert radar.reopen() is False and radar.port == "/dev/ttyUSB0"
    assert radar.reopen() is True
    assert (radar.port, radar.ser) == ("/dev/ttyUSB2", "handle on /dev/ttyUSB2")
    assert asked == ["/dev/ttyUSB0", "/dev/ttyUSB0"]  # the port it had is tried first


def test_a_dropped_ports_errors_are_known_as_a_gone_port():
    """A real tty whose other end went away: ``stats`` flushes the input first, and
    that raises termios.error, not pyserial's exception."""
    import os
    import pty

    from openflight.iwr6843 import driver

    controller, device = pty.openpty()
    radar = driver.IWR6843Radar.__new__(driver.IWR6843Radar)
    radar.ser = driver.open_port(os.ttyname(device), 115200)
    os.close(device)
    os.close(controller)

    try:
        with pytest.raises(driver.PORT_GONE_ERRORS):
            radar.stats()
    finally:
        radar.close()
