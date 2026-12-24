"""Fixes for the outside review of the TI restart commit (2026-12-23).

Each test failed on 2068017 + review-fixes + attack-fixes.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import serial
from test_iwr6843_supervisor import (  # noqa: F401
    CONFIG,
    PORT,
    FakeRun,
    NoButton,
    rig,
    runtime_dir,
    supervisor_for,
)

import openflight.iwr6843.driver as driver_module
from openflight.iwr6843.monitor import IWR6843CaptureMonitor
from openflight.iwr6843.supervisor import (
    TI_NEEDS_RESET,
    TI_OK,
    TI_STARTING,
    UsbPortPower,
)
from openflight.ops243_club_speed import ClubSpeedVerdict, SwingEvidence

REPO = Path(__file__).resolve().parents[1]

# --- 1. a USB dropout during detection ---------------------------------------


def test_a_usb_dropout_while_detecting_does_not_end_the_ladder(rig):
    calls = {"n": 0}

    def detect():
        calls["n"] += 1
        if calls["n"] == 1:
            raise serial.SerialException("device reports readiness to read but returned no data")
        return driver_module.IWR6843Radar.detect_port()

    run = supervisor_for(rig)
    run.supervisor.detect = detect
    run.supervisor.run()

    # before the fix: the exception ended run() and the kiosk said "restarting" for good
    assert run.supervisor.state == TI_OK
    assert "probing for the CLI failed" in run.lines[0]
    run.switch.stop()


def test_any_unexpected_error_in_a_step_is_logged_and_the_ladder_goes_on(rig):
    run = supervisor_for(rig)
    real = run.supervisor.try_start
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return real()

    run.supervisor.try_start = flaky
    run.supervisor.run()
    assert run.supervisor.state == TI_OK
    assert any("unexpected error" in line for line in run.lines)
    run.switch.stop()


def test_detect_skips_a_port_that_vanishes_mid_probe(monkeypatch):
    class Gone:
        def reset_input_buffer(self):
            raise serial.SerialException("[Errno 5] Input/output error")

        def close(self):
            raise OSError("gone")

    monkeypatch.setattr(driver_module, "open_port", lambda *_a, **_k: Gone())
    monkeypatch.setattr(
        driver_module, "glob", SimpleNamespace(glob=lambda p: [PORT] if "ttyUSB" in p else [])
    )
    assert driver_module.IWR6843Radar.detect_port() is None


# --- 2. RESET pressed: the ask ends at once -----------------------------------


def test_a_ti_answering_help_all_along_does_not_flap_to_starting(rig):
    """Guard (passes before the fix too): a TI that answers help but never
    acknowledges sensorStart gives no "answers again" edge, so the kiosk keeps
    asking for RESET instead of flapping to "starting" on every probe."""
    run = supervisor_for(rig, ask_reset_after=1)
    seen = []
    run.supervisor.on_state = seen.append

    original_answer = rig.board.answer

    def answer(line):
        if line.split()[:1] == ["sensorStart"]:
            rig.board.commands.append(line)
            return b""
        return original_answer(line)

    rig.board.answer = answer
    waits = iter(range(400))

    def sleep(seconds):
        rig.clock.sleep(seconds)
        if next(waits) > 300:
            run.supervisor.stop_event.set()

    run.supervisor._sleep = sleep
    run.supervisor.run()
    assert TI_NEEDS_RESET in seen and TI_STARTING not in seen


class LostRadar:
    """A started TI that went silent; ``reset()`` is someone pressing RESET."""

    def __init__(self):
        self.port = PORT
        self.health = None
        self.configs = 0
        self.config_started = threading.Event()
        self.release = threading.Event()

    def read_dump(self):
        raise RuntimeError("no dump")

    def stats(self):
        if self.health is None:
            raise RuntimeError("silent")
        return f"frames=0 {self.health}\r\nDone\r\n"

    def send_config(self, _path):
        self.config_started.set()
        self.release.wait(5)
        self.configs += 1
        self.health = "active=1"


def test_a_reset_mid_session_is_found_without_a_swing_and_says_starting(tmp_path, rig):
    s = supervisor_for(rig)
    s.supervisor.run()
    radar = LostRadar()
    m = IWR6843CaptureMonitor(
        config_path=CONFIG, output_dir=tmp_path, radar=radar, button_factory=NoButton
    )
    m.lost_probe_s = 0.02
    m.lost = True  # the kiosk asks for RESET
    s.supervisor.monitor = m
    m._running = True  # pylint: disable=protected-access
    worker = threading.Thread(target=m._capture_loop, daemon=True)  # pylint: disable=protected-access
    worker.start()
    try:
        assert s.supervisor.state == TI_NEEDS_RESET
        radar.health = "active=0"  # RESET pressed: no swing follows
        # before the fix: nothing looked until the next two failed swings
        assert radar.config_started.wait(2.0)
        assert s.supervisor.state == TI_STARTING
        radar.release.set()
        deadline = time.monotonic() + 2
        while s.supervisor.state != TI_OK and time.monotonic() < deadline:
            time.sleep(0.01)
        assert s.supervisor.state == TI_OK and radar.configs == 1
    finally:
        radar.release.set()
        m._running = False  # pylint: disable=protected-access
        m._events.put(None)  # pylint: disable=protected-access
        worker.join(2)
        s.switch.stop()


def test_the_kiosk_hears_a_ti_state_change_within_a_quarter_second():
    from tests.test_camera_motion_capture_ops243 import recorder

    posts = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def read(self):
            return b""

    def opener(request, timeout):
        posts.append(json.loads(request.data))
        return Response()

    status = recorder.KioskStatus("http://kiosk/x", heartbeat_s=60.0, opener=opener)
    state = {"ti": TI_NEEDS_RESET}
    status.ti_radar_state = lambda: state["ti"]
    status.start()
    try:
        status.ready()
        deadline = time.monotonic() + 1
        while not posts and time.monotonic() < deadline:
            time.sleep(0.01)
        state["ti"] = TI_STARTING  # no refresh() call
        deadline = time.monotonic() + 1.0
        while len(posts) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        # before the fix: only at the next 60 s heartbeat
        assert posts[-1]["ti_radar"] == TI_STARTING
    finally:
        status.stop_event.set()
        status.join(2)


def test_measuring_status_accepts_starting():
    from openflight.measuring_status import parse_report

    assert parse_report({"state": "ready", "ti_radar": "starting"})["ti_radar"] == (
        "starting"
    )


# --- 5. Pi 5: ganged VBUS ------------------------------------------------------


def test_auto_is_off_on_a_pi_5_whose_usb_power_is_ganged():
    pi5 = lambda: "Raspberry Pi 5 Model B Rev 1.1"  # noqa: E731
    assert UsbPortPower("auto", which=lambda _n: "/usr/bin/uhubctl", model=pi5).method == "off"
    assert UsbPortPower("auto", which=lambda _n: None, model=pi5).method == "off"
    assert UsbPortPower("auto", which=lambda _n: None, model=lambda: "").method == "sysfs"


def test_an_explicit_switch_on_a_pi_5_says_it_only_re_enumerated():
    power = UsbPortPower(
        "sysfs",
        run=FakeRun(),
        locate=lambda _t: ("3", "1"),
        sleep=lambda _s: None,
        model=lambda: "Raspberry Pi 5 Model B Rev 1.1",
    )
    done, detail = power.cycle(PORT)
    assert done and "re-enumerated" in detail and "VBUS stays on" in detail


# --- 6. a port left off by a killed recorder -----------------------------------


def _sysfs_power(run, runtime_dir):  # noqa: F811
    return UsbPortPower(
        "sysfs",
        run=run,
        locate=lambda _t: ("3", "1"),
        sleep=lambda _s: None,
        model=lambda: "",
        state_path=str(runtime_dir / "ti-usb-port-off"),
    )


def test_a_kill_mid_cycle_leaves_a_record_and_the_next_start_switches_the_port_on(
    runtime_dir,  # noqa: F811
):
    class Killed(Exception):
        pass

    def killed_after_disable(command, **_kw):
        if "echo 1 >" in command[-1]:
            return subprocess.CompletedProcess(command, 0, "", "")
        raise Killed()

    disable = "/sys/bus/usb/devices/3-0:1.0/usb3-port1/disable"
    with pytest.raises(Killed):
        _sysfs_power(killed_after_disable, runtime_dir).cycle(PORT)
    record = runtime_dir / "ti-usb-port-off"
    # before the fix: nothing recorded that the port was off
    assert record.read_text().split() == ["sysfs", disable]

    run = FakeRun()
    detail = _sysfs_power(run, runtime_dir).restore()
    assert "back on" in detail
    assert run.commands == [["sudo", "-n", "sh", "-c", f"echo 0 > {disable}"]]
    assert not record.exists()


def test_a_finished_cycle_leaves_no_record(runtime_dir):  # noqa: F811
    power = _sysfs_power(FakeRun(), runtime_dir)
    assert power.cycle(PORT)[0]
    assert not (runtime_dir / "ti-usb-port-off").exists()
    assert power.restore() is None


def test_no_place_to_record_means_no_port_is_switched_off():
    run = FakeRun()
    power = UsbPortPower(
        "sysfs", run=run, locate=lambda _t: ("3", "1"), model=lambda: "", state_path=None
    )
    done, _detail = power.cycle(PORT)
    assert not done and run.commands == []


def test_a_malformed_record_is_never_run(runtime_dir):  # noqa: F811
    record = runtime_dir / "ti-usb-port-off"
    record.write_text("sysfs /etc/passwd\n")
    run = FakeRun()
    assert "malformed" in _sysfs_power(run, runtime_dir).restore()
    assert run.commands == [] and not record.exists()


def test_supervise_radar_switches_a_left_off_port_back_on(tmp_path, runtime_dir):  # noqa: F811
    from tests.test_camera_motion_capture_ops243 import recorder

    record = runtime_dir / "ti-usb-port-off"
    record.write_text("sysfs /sys/bus/usb/devices/3-0:1.0/usb3-port1/disable\n")
    run = FakeRun()
    power = _sysfs_power(run, runtime_dir)
    args = recorder.parse_args([])
    if args is None:
        pytest.skip("no parse_args")
    recorder.supervise_radar(args, tmp_path, None, detect=lambda: None, make_monitor=None, power=power)
    assert not record.exists() and run.commands


RESTORE = REPO / "scripts" / "power" / "openflight-usb-restore"


@pytest.mark.parametrize(
    ("line", "written"),
    [
        ("sysfs /sys/bus/usb/devices/3-0:1.0/usb3-port1/disable", True),
        ("sysfs /sys/bus/usb/devices/3-1:1.0/3-1-port4/disable", True),
        ("sysfs /etc/shadow", False),
        ("sysfs /sys/bus/usb/devices/../../../etc/x/disable", False),
    ],
)
def test_the_units_restore_script_only_writes_a_port_disable_file(tmp_path, line, written):
    state = tmp_path / "ti-usb-port-off"
    state.write_text(line + "\n")
    path = line.split()[1]
    target = tmp_path / "sys" / path.lstrip("/")
    if written:
        target.parent.mkdir(parents=True)
        target.write_text("1\n")
    result = subprocess.run(
        ["sh", str(RESTORE), str(state), str(tmp_path / "sys")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    if written:
        assert target.read_text().strip() == "0"
        assert not state.exists()
    else:
        assert not target.exists()


def test_the_recorder_unit_restores_the_port_around_every_run():
    unit = (REPO / "scripts" / "power" / "openflight-swing-recorder.service.d" / "usb-restore.conf")
    text = unit.read_text()
    assert "RuntimeDirectory=openflight-recorder" in text
    assert "RuntimeDirectoryPreserve=yes" in text
    assert "ExecStartPre=+" in text and "ExecStopPost=+" in text
    assert os.access(RESTORE, os.R_OK)


# --- 3 and 4. a swing without the TI -------------------------------------------


class RigCamera:
    """Notes the rig and case tilt each camera fit was made with."""

    def __init__(self, *, followed=True):
        self.applied = []
        self.fit = SimpleNamespace(
            accepted=followed, vla_deg=14.0, hits=10, moving_frames=12, method="standard", status="ok"
        )

    def apply(self, capture, measurement, launch, payload, rig, record, **kw):
        self.applied.append({"rig": rig, **kw})
        return dict(payload)

    def follow_ball(self, capture, speed_mph, record, **rig):
        return self.fit

    def log_club(self, capture, record):
        pass


RIG = {"tee_range_m": 2.6, "radar_height_m": 0.31, "ball_height_m": 0.02, "tilt_offset_deg": 0.0}


def ti_offline_capture():
    return SimpleNamespace(
        sequence=4,
        trigger_timestamp=1795149156.926,
        dump_duration_s=0.0,
        path=None,
        valid=False,
        raw=None,
        error="TI radar not started",
    )


def _worker(tmp_path, monkeypatch, ops, camera, *, left):
    from tests.test_camera_motion_capture_strikes import worker_for

    worker, posted = worker_for(tmp_path, monkeypatch, ops, camera_left=left, camera=camera)
    worker.read_case_tilt = lambda: (3.25, -0.5)
    worker.swing_geometry = lambda capture, pitch=None: dict(RIG, pitch_seen=pitch)
    return worker, posted


def test_a_shot_without_the_ti_uses_setups_distances_and_the_case_tilt(tmp_path, monkeypatch):
    from tests.test_camera_motion_capture_strikes import FULL_SWING_WITH_BALL, FakeSwingOps

    camera = RigCamera()
    worker, posted = _worker(
        tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_WITH_BALL), camera, left=True
    )

    assert worker.measure(ti_offline_capture()) == "shot"
    # before the fix: rig None, no tilt: angles off with no mark on them
    assert camera.applied[0]["rig"]["tee_range_m"] == 2.6
    assert camera.applied[0]["rig"]["pitch_seen"] == 3.25
    assert camera.applied[0]["case_pitch_deg"] == 3.25
    assert camera.applied[0]["case_roll_deg"] == -0.5
    record = json.loads((tmp_path / "radar.jsonl").read_text())
    assert record["rig"]["tee_range_m"] == 2.6 and record["case_pitch_deg"] == 3.25


class NearOps:
    """An OPS that read a ball (``near``) but saw no full swing."""

    enabled = True

    def __init__(self, ball_mph):
        self.heard = SimpleNamespace(ball_speed_mph=ball_mph)
        self.evidence = SwingEvidence(fast_readings=0, fastest_clear_mph=None, ball_mph=None)

    def near(self, _timestamp):
        return self.heard

    def evidence_for(self, _timestamp, *, wait_s=1.0):
        return self.evidence

    def verdict_for(self, *_a, **_k):
        return ClubSpeedVerdict(None, "no TI ball")

    def trigger(self, _t):
        return True


def test_a_hit_without_the_ti_that_the_clip_check_missed_is_kept_as_unsure(
    tmp_path, monkeypatch
):
    camera = RigCamera()
    worker, posted = _worker(tmp_path, monkeypatch, NearOps(61.4), camera, left=False)

    assert worker.measure(ti_offline_capture()) == "shot"
    # before the fix: camera_strike alone said no, and the hit was dropped
    assert posted[0]["ball_speed_source"] == "unsure"
    assert posted[0]["ball_speed_mph"] == 61.4
    assert camera.applied[0]["rig"]["tee_range_m"] == 2.6


def test_a_trigger_without_the_ti_and_no_hit_still_posts_nothing(tmp_path, monkeypatch):
    """Guard: a waggle the camera did not follow is still no shot."""
    camera = RigCamera(followed=False)
    worker, posted = _worker(tmp_path, monkeypatch, NearOps(61.4), camera, left=False)

    assert worker.measure(ti_offline_capture()) == "failed"
    assert posted == []


def test_without_the_ti_a_watched_spot_no_ball_left_still_overrules_the_camera(
    tmp_path, monkeypatch
):
    """Guard. Branch HEAD's strike_check: the ball's own spot watched, no ball left it.
    The no-TI path takes the same decision as any other swing: nothing posted."""
    from tests.test_camera_motion_capture_ops243 import recorder

    if not hasattr(recorder.RadarWorker, "spot_watched"):
        pytest.skip("strike_check is not on this base (2068017)")
    camera = RigCamera()
    worker, posted = _worker(tmp_path, monkeypatch, NearOps(29.6), camera, left=False)
    worker.ball_sizes = SimpleNamespace(
        left_near=lambda _t: False,
        clip_near=lambda _t: SimpleNamespace(check={"watched": True}),
    )

    assert worker.measure(ti_offline_capture()) == "failed"
    assert posted == []
