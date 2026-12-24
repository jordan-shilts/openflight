"""Attacks on the TI supervisor (2026-12-23): each failed before the fix."""

from __future__ import annotations

import subprocess
import termios
import threading
import time
from pathlib import Path

from test_iwr6843_supervisor import (  # noqa: F401
    CONFIG,
    FakeRun,
    NoButton,
    rig,
    runtime_dir,
    supervisor_for,
)

from openflight.iwr6843.monitor import IWR6843CaptureMonitor
from openflight.iwr6843.supervisor import TI_NEEDS_RESET, TI_OK, UsbPortPower


class EnableFails(FakeRun):
    """sysfs: the disable write works, the enable write is refused."""

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        code = 1 if "echo 0 >" in command[-1] else 0
        return subprocess.CompletedProcess(command, code, "", "Permission denied")


def test_a_failed_enable_is_retried_so_the_port_is_not_left_off():
    run = EnableFails()
    power = UsbPortPower("sysfs", run=run, locate=lambda _t: ("3", "1"), sleep=lambda _s: None)
    done, detail = power.cycle("/dev/ttyUSB0")
    assert not done
    enables = [c for c in run.commands if "echo 0 >" in c[-1]]
    # before the fix: one enable try, the TI left without power for good and
    # the kiosk asking for a RESET that cannot help
    assert len(enables) >= 2
    assert "replug" in detail


def test_a_hung_uhubctl_is_followed_by_power_on():
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        if "cycle" in command:
            raise subprocess.TimeoutExpired(command, 30)
        return subprocess.CompletedProcess(command, 0, "", "")

    power = UsbPortPower("uhubctl", run=run, locate=lambda _t: ("3", "1"), sleep=lambda _s: None)
    done, _ = power.cycle("/dev/ttyUSB0")
    assert not done
    assert commands[-1][-2:] == ["-a", "on"]


class StubRadar:
    """A started TI whose dumps fail; ``health`` is what ``stats`` answers."""

    def __init__(self, health):
        self.health = health
        self.port = "/dev/ttyUSB0"
        self.configs = 0
        self.resets = 0

    def read_dump(self):
        raise RuntimeError("no dump")

    def stats(self):
        if self.health is None:
            raise RuntimeError("silent")
        return f"frames=0 {self.health}\r\nDone\r\n"

    def send_config(self, _path):
        self.configs += 1
        self.health = "active=1"


def _monitor(tmp_path, radar):
    m = IWR6843CaptureMonitor(
        config_path=CONFIG, output_dir=tmp_path, radar=radar, button_factory=NoButton
    )
    m._running = True  # pylint: disable=protected-access
    worker = threading.Thread(target=m._capture_loop, daemon=True)  # pylint: disable=protected-access
    worker.start()
    return m, worker


def _swings(m, n):
    for i in range(n):
        m._events.put(1000.0 + i)  # pylint: disable=protected-access
        assert m.capture_for_shot(None, timeout_s=2.0) is not None


def _stop(m, worker):
    m._running = False  # pylint: disable=protected-access
    m._events.put(None)  # pylint: disable=protected-access
    worker.join(2)


def test_a_reset_while_recording_gets_the_full_config_again(tmp_path):
    radar = StubRadar("active=0")  # RESET pressed: setup wiped, CLI answers
    m, worker = _monitor(tmp_path, radar)
    _swings(m, 2)
    _stop(m, worker)
    # before the fix: every later swing had no TI and nothing said so
    assert radar.configs == 1 and m.reconfigured == 1 and not m.lost


def test_a_ti_that_dies_mid_session_shows_on_the_kiosk(tmp_path, rig):  # noqa: F811
    s = supervisor_for(rig)
    s.supervisor.run()
    assert s.supervisor.state == TI_OK
    radar = StubRadar(None)
    m, worker = _monitor(tmp_path, radar)
    s.supervisor.monitor = m
    _swings(m, 2)
    _stop(m, worker)
    # before the fix: "ok" for the rest of the session
    assert s.supervisor.state == TI_NEEDS_RESET
    assert radar.configs == 0  # nothing is reset or reconfigured while it is silent


def test_one_bad_dump_from_a_running_ti_changes_nothing(tmp_path):
    radar = StubRadar("active=1")
    m, worker = _monitor(tmp_path, radar)
    _swings(m, 3)
    _stop(m, worker)
    assert radar.configs == 0 and not m.lost


# --- the TI's USB drops and comes back ----------------------------------------


class UnpluggedRadar(StubRadar):
    """A TI whose old handle is dead; the port answers again after ``back_after``
    looks, under another name."""

    def __init__(self, back_after):
        super().__init__("active=1")
        self.dead = True
        self.back_after = back_after
        self.looks = []

    def _touch(self):
        if self.dead:
            raise termios.error(5, "Input/output error")

    def read_dump(self):
        self._touch()
        raise RuntimeError("no dump")

    def stats(self):
        self._touch()
        return super().stats()

    def reopen(self):
        self.looks.append(time.monotonic())
        if len(self.looks) == 1:
            raise OSError("no such device")  # never out of the capture thread
        if len(self.looks) <= self.back_after:
            return False
        self.dead, self.port = False, "/dev/ttyUSB2"
        return True


def test_a_ti_whose_usb_dropped_is_opened_and_configured_again(tmp_path):
    radar = UnpluggedRadar(back_after=2)
    m, worker = _monitor(tmp_path, radar)
    m.lost_probe_s, m.reopen_every_s = 0.01, 0.1
    try:
        _swings(m, 1)  # one swing on the dead handle: no swing is needed after it
        assert m.lost
        deadline = time.monotonic() + 3
        while m.lost and time.monotonic() < deadline:
            time.sleep(0.01)
        # before the fix: the dead handle was asked for ever
        assert not m.lost and m.reconfigured == 1 and radar.configs == 1
        assert m.port == "/dev/ttyUSB2"
        gaps = [b - a for a, b in zip(radar.looks, radar.looks[1:])]
        assert len(gaps) == 2 and min(gaps) >= 0.1  # attempts spaced out
        assert worker.is_alive()
    finally:
        _stop(m, worker)


def test_swings_are_handed_on_at_once_while_the_port_is_gone(tmp_path):
    radar = UnpluggedRadar(back_after=1000)
    m, worker = _monitor(tmp_path, radar)
    try:
        started = time.monotonic()
        _swings(m, 3)
        assert time.monotonic() - started < 1.0
        assert m.lost and radar.configs == 0
    finally:
        _stop(m, worker)
