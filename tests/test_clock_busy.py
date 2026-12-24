"""No clock step while a swing is being measured, whoever asks for it.

The set-clock wrapper refuses with exit 75 while the kiosk says a swing is in
flight or was within 15 s (its busy file), so the Mac's ssh fallback cannot
step the clock mid-swing either; the kiosk treats 75 as "wait", not as a
failure, and GET /api/clock says busy.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_clock_sync import REAL, FakeClock

from openflight import clock_sync
from openflight.clock_sync import ClockBusy, ClockService

WRAPPER = Path(__file__).resolve().parents[1] / "scripts" / "clock" / "openflight-set-clock"
BOOT = "0f0e0d0c-0000-4000-8000-000000000001"

# --- the wrapper -----------------------------------------------------------------------------


def _stub(folder: Path, name: str, body: str) -> None:
    path = folder / name
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def wrapper(tmp_path):
    """The wrapper with its system paths and commands pointed at a test folder."""
    if shutil.which("sh") is None:
        pytest.skip("no sh")
    bin_dir, home = tmp_path / "bin", tmp_path / "home"
    bin_dir.mkdir()
    (home / ".local" / "state" / "openflight").mkdir(parents=True)
    boot, uptime, log = tmp_path / "boot_id", tmp_path / "uptime", tmp_path / "set.log"
    boot.write_text(BOOT + "\n")
    uptime.write_text("100.00 380.00\n")
    _stub(bin_dir, "timedatectl", "echo no")
    _stub(bin_dir, "stat", "echo 0")
    _stub(bin_dir, "date", f'echo "$@" >> "{log}"')
    _stub(bin_dir, "logger", "true")
    _stub(bin_dir, "getent", f'echo "kiosk:x:1000:1000::{home}:/bin/sh"')
    script = (
        WRAPPER.read_text()
        .replace("PATH=/usr/sbin:/usr/bin:/sbin:/bin", f"PATH={bin_dir}:/usr/bin:/bin")
        .replace("/proc/sys/kernel/random/boot_id", str(boot))
        .replace("/proc/uptime", str(uptime))
    )
    copy = tmp_path / "openflight-set-clock"
    copy.write_text(script)

    def run(busy: str | None):
        busy_file = home / ".local" / "state" / "openflight" / "clock-busy"
        if busy is None:
            busy_file.unlink(missing_ok=True)
        else:
            busy_file.write_text(busy)
        out = subprocess.run(
            ["sh", str(copy), f"{REAL:.3f}"],
            env={"SUDO_USER": "kiosk", "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        stepped = log.exists() and log.read_text().strip() != ""
        log.unlink(missing_ok=True)
        return SimpleNamespace(code=out.returncode, stepped=stepped, err=out.stderr)

    return run


def test_the_wrapper_refuses_mid_swing_with_exit_75(wrapper):
    result = wrapper(f"{BOOT} 110.0\n")  # uptime 100: busy for 10 s more
    assert result.code == clock_sync.EXIT_BUSY == 75
    assert not result.stepped
    assert "swing" in result.err


def test_the_wrapper_sets_the_clock_once_idle(wrapper):
    assert wrapper(f"{BOOT} 99.0\n").stepped  # the swing's 15 s are over
    assert wrapper(None).stepped  # no kiosk running: nothing in flight it knows of


@pytest.mark.parametrize(
    "busy",
    [
        "another-boot 110.0\n",  # written before this boot: uptimes restart
        f"{BOOT} 100000.0\n",  # further ahead than any swing: not a real busy mark
        f"{BOOT} soon\n",
        "",
    ],
    ids=["other boot", "far ahead", "garbage", "empty"],
)
def test_the_wrapper_ignores_a_busy_file_that_cannot_be_right(wrapper, busy):
    result = wrapper(busy)
    assert result.code == 0 and result.stepped, result.err


# --- the kiosk side --------------------------------------------------------------------------


def test_the_busy_file_names_the_boot_and_the_uptime(tmp_path):
    path = tmp_path / "state" / "clock-busy"
    clock_sync.write_busy_until(123.45, path, boot=BOOT)
    assert path.read_text() == f"{BOOT} 123.5\n"


def test_exit_75_is_clock_busy(monkeypatch):
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_k: SimpleNamespace(returncode=75, stdout="", stderr="a swing is being measured"),
    )
    with pytest.raises(ClockBusy):
        clock_sync.set_system_time(REAL)
    monkeypatch.setattr(
        subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=4, stdout="", stderr="refusing")
    )
    with pytest.raises(RuntimeError) as error:
        clock_sync.set_system_time(REAL)
    assert not isinstance(error.value, ClockBusy)


def test_a_wrapper_busy_refusal_waits_for_idle_and_is_not_a_failure():
    c = FakeClock()
    applied = []
    refuse = {"busy": True}

    def set_time(epoch):
        if refuse["busy"]:
            raise ClockBusy("a swing is being measured")
        applied.append(epoch)
        c.w = epoch

    service = ClockService(
        is_busy=lambda: False,  # the kiosk saw no swing; the recorder's reached the wrapper first
        on_jump=lambda j, s: None,
        set_time=set_time,
        synced=lambda: False,
        wall=c.wall,
        mono=c.mono,
        clock_file=Path("/nonexistent/clock"),
        source_hint=Path("/nonexistent/hint"),
    )
    decision = service.offer(REAL, "iPhone")
    assert decision.action == "defer" and applied == []
    assert service.status()["pending"] is True
    refuse["busy"] = False
    c.m += 20.0
    c.w += 20.0
    service.tick()
    assert applied == [pytest.approx(REAL + 20.0)]
    # it counted once: the refusal used none of the boot's two corrections
    assert service._corrections == 1  # pylint: disable=protected-access


def test_get_clock_says_busy_during_a_swing(monkeypatch, tmp_path):
    from openflight import server

    c = FakeClock()
    busy = {"now": True}
    service = ClockService(
        is_busy=lambda: busy["now"],
        on_jump=lambda j, s: None,
        set_time=lambda epoch: None,
        synced=lambda: False,
        wall=c.wall,
        mono=c.mono,
        clock_file=Path("/nonexistent/clock"),
        source_hint=Path("/nonexistent/hint"),
    )
    monkeypatch.setattr(server, "clock_service", service)
    client = server.app.test_client()
    assert client.get("/api/clock").get_json()["busy"] is True
    busy["now"] = False
    assert client.get("/api/clock").get_json()["busy"] is False
    # the text form keeps its three fields: the Mac's watcher reads them by position
    assert len(client.get("/api/clock?text=1").get_data(as_text=True).split()) == 3


def test_swing_activity_tells_the_wrapper(monkeypatch, tmp_path):
    from openflight import server

    path = tmp_path / "clock-busy"
    monkeypatch.setattr(clock_sync, "BUSY_FILE", path)
    monkeypatch.setattr(server, "clock_service", SimpleNamespace())
    monkeypatch.setattr(clock_sync, "boot_id", lambda: BOOT)
    server._mark_swing_activity()  # pylint: disable=protected-access
    boot, until = path.read_text().split()
    assert boot == BOOT
    assert float(until) == pytest.approx(
        server._swing_activity_mono + clock_sync.IDLE_AFTER_S, abs=0.1  # pylint: disable=protected-access
    )
    assert os.path.exists(path)
