"""Attacks on the TI supervisor (2026-12-23): each failed before the fix."""

from __future__ import annotations

import subprocess
import threading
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
