"""A strike neither radar read, timed by the camera alone.

Garage 2026-12-12 10:18:02, lob wedge chip: the camera saw the ball pop up and
leave, but the OPS243 read nothing outbound (its floor is ~15 mph) and the TI
found no ball, so nothing was posted. Under the "every strike" rule such a
chip now goes up at the camera's own speed (``finish_launch_without_speed``),
marked as the camera's. Only when the camera's clip check saw the ball leave
and its flight fit timed a ballistic track tightly: address waggles, a ball
being teed or picked up, and motion with no ball leaving still post nothing.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest

from openflight.camera.flight_fit import CameraLaunch
from openflight.measured_shot import parse_measured_shot
from openflight.ops243_club_speed import ClubSpeedVerdict, SwingEvidence
from tests.test_camera_chip_fit import make_chip_clip, make_lifted_ball_clip
from tests.test_camera_flight_fit import make_clip
from tests.test_camera_motion_capture_ops243 import logged, recorder
from tests.test_camera_motion_capture_strikes import (
    CHIP,
    FULL_SWING_WITH_BALL,
    NO_SWING,
    FakeSwingOps,
    RecordingCameraLaunch,
    measure,
    worker_for,
)

# 10:18:02: the OPS dump had no outbound line at all
NO_OUTBOUND = SwingEvidence(fast_readings=0, fastest_clear_mph=None, ball_mph=None)
CAMERA_CHIP = {
    "ball_speed_mph": 13.5,
    "ball_speed_source": "camera",
    "launch_angle_vertical": 34.8,
    "launch_angle_vertical_source": "camera",
}


class CameraTimedLaunch(RecordingCameraLaunch):
    """The camera launch fake, also timing strikes on its own."""

    def __init__(self, timed=CAMERA_CHIP):
        super().__init__()
        self.timed = timed
        self.timed_asked = []

    def camera_ball(self, capture, rig, record, **kw):
        self.timed_asked.append(capture.trigger_timestamp)
        record["camera_launch"] = {"accepted": self.timed is not None, "status": "ok"}
        return None if self.timed is None else dict(self.timed)


# --- the recorder's strike rules ----------------------------------------------------


@pytest.mark.parametrize("evidence", [NO_OUTBOUND, NO_SWING, None])
def test_a_strike_neither_radar_read_goes_up_at_the_cameras_speed(
    tmp_path, monkeypatch, capsys, evidence
):
    camera = CameraTimedLaunch()
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(evidence), camera=camera)

    assert measure(worker, monkeypatch) == "shot"

    assert posted == [CAMERA_CHIP]
    parse_measured_shot(posted[0])  # the kiosk takes it
    strike = logged(tmp_path)["camera_strike"]
    assert strike["ball_speed_mph"] == 13.5
    assert strike["ball_speed_source"] == "camera"
    assert "camera" in capsys.readouterr().out


def test_without_the_speed_radar_the_camera_still_times_a_strike(tmp_path, monkeypatch):
    camera = CameraTimedLaunch()
    worker, posted = worker_for(tmp_path, monkeypatch, None, camera=camera)

    assert measure(worker, monkeypatch) == "shot"
    assert posted == [CAMERA_CHIP]


def test_a_strike_the_camera_could_not_time_posts_nothing(tmp_path, monkeypatch, capsys):
    camera = CameraTimedLaunch(timed=None)
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(NO_SWING), camera=camera)

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []
    assert camera.timed_asked
    assert "not timed" in capsys.readouterr().out


def test_no_departure_no_camera_timing(tmp_path, monkeypatch):
    """Clips 13, 16 and 18 of 2026-12-12: motion with no resting ball seen."""
    camera = CameraTimedLaunch()
    worker, posted = worker_for(
        tmp_path, monkeypatch, FakeSwingOps(NO_SWING), camera=camera, camera_left=False
    )
    monkeypatch.setattr(recorder, "CAMERA_CONFIRM_WAIT_S", 0.0)

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []
    assert camera.timed_asked == []


def test_a_radar_speed_comes_before_the_cameras(tmp_path, monkeypatch):
    for evidence, speed in ((FULL_SWING_WITH_BALL, 102.3), (CHIP, 29.8)):
        camera = CameraTimedLaunch()
        worker, posted = worker_for(
            tmp_path / str(speed), monkeypatch, FakeSwingOps(evidence), camera=camera
        )

        measure(worker, monkeypatch)

        assert posted[0]["ball_speed_mph"] == speed
        assert posted[0]["ball_speed_source"] == "ops243"
        assert camera.timed_asked == []


def test_a_camera_without_its_own_timing_changes_nothing(tmp_path, monkeypatch):
    worker, posted = worker_for(
        tmp_path, monkeypatch, FakeSwingOps(NO_SWING), camera=RecordingCameraLaunch()
    )

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []


def test_a_camera_timed_strike_still_gets_a_club_speed_that_passes(tmp_path, monkeypatch):
    chip_club = ClubSpeedVerdict(12.1, "ok", ops_ball_mph=13.9, ti_ball_mph=None, smash=1.15)
    ops = FakeSwingOps(NO_SWING, verdict=chip_club)
    worker, posted = worker_for(tmp_path, monkeypatch, ops, camera=CameraTimedLaunch())

    measure(worker, monkeypatch)

    assert posted[0]["club_speed_mph"] == 12.1
    assert posted[0]["ball_speed_source"] == "camera"


def test_camera_timed_strikes_never_feed_the_estimate(tmp_path, monkeypatch):
    worker, _posted = worker_for(
        tmp_path, monkeypatch, FakeSwingOps(NO_SWING), camera=CameraTimedLaunch()
    )

    measure(worker, monkeypatch)

    assert not (getattr(worker, "recent_ball_mph", None) or {}).get("7-iron")


# --- the camera side: CameraLaunchReader.camera_ball -------------------------------------


def _save(directory, frames, stamps, trig):
    directory.mkdir(parents=True)
    np.savez(
        directory / "frames.npz",
        frames=frames,
        sensor_timestamp_ns=stamps,
        pre_trigger_count=trig + 1,
    )
    (directory / "metadata.json").write_text(json.dumps({"trigger_timestamp": 100.0}))
    return directory


def reader_for(tmp_path, clip):
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=clip, ball_xy=(380.0, 232.0))
    args = recorder.parse_args(["--iwr6843", "--camera-aim", str(tmp_path / "aim.json")])
    args.no_lens = True  # the synthetic clips are drawn through an ideal pinhole
    args.camera_height_above_ball_m = 0.08  # and CameraGeometry()'s height
    args.no_auto_camera_height = True
    return recorder.CameraLaunchReader(args, sizes)


def camera_ball(reader, record, rig=None):
    return reader.camera_ball(
        SimpleNamespace(trigger_timestamp=100.1, sequence=17),
        {"ball_distance_m": 1.549} if rig is None else rig,
        record,
    )


def test_the_reader_times_a_chip_from_its_clip(tmp_path):
    clip = _save(tmp_path / "clip", *make_chip_clip())
    record: dict = {}

    out = camera_ball(reader_for(tmp_path, clip), record)

    assert out["ball_speed_source"] == "camera"
    assert out["ball_speed_mph"] == pytest.approx(16.8, rel=0.08)
    assert out["launch_angle_vertical"] == pytest.approx(32.0, abs=2.0)
    assert out["launch_angle_vertical_source"] == "camera"
    assert record["camera_launch"]["method"] == "camera_speed"
    assert record["camera_launch"]["camera_speed_mph"] == pytest.approx(16.8, rel=0.08)
    parse_measured_shot(out)


@pytest.mark.parametrize(
    "frames",
    [
        make_clip(flies=False, still_club=True),  # an address waggle
        make_clip(ball=False),  # motion, no ball
        make_lifted_ball_clip(3.0),  # a ball picked up
        make_clip(3.0, 14.0),  # a full shot: too fast to time
    ],
)
def test_the_reader_times_nothing_that_is_not_a_slow_ball_in_flight(tmp_path, frames):
    clip = _save(tmp_path / "clip", *frames)
    record: dict = {}

    assert camera_ball(reader_for(tmp_path, clip), record) is None
    assert record["camera_launch"]["accepted"] is False


def test_the_reader_without_a_clip_times_nothing(tmp_path):
    reader = recorder.CameraLaunchReader(
        recorder.parse_args(["--iwr6843", "--camera-aim", str(tmp_path / "aim.json")]),
        recorder.BallSizes(),
    )
    record: dict = {}

    assert camera_ball(reader, record) is None
    assert record["camera_launch"] == "no clip"


def test_a_reader_failure_times_nothing(tmp_path, capsys):
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=tmp_path / "missing", ball_xy=None)
    reader = recorder.CameraLaunchReader(
        recorder.parse_args(["--iwr6843", "--camera-aim", str(tmp_path / "aim.json")]), sizes
    )
    record: dict = {}

    assert camera_ball(reader, record) is None
    assert record["camera_launch"].startswith("failed")
    assert "timing failed" in capsys.readouterr().out


def test_the_diagnostics_say_how_the_camera_read_the_ball():
    launch = CameraLaunch(
        accepted=True,
        status="ok",
        hla_axis_deg=0.5,
        vla_deg=30.0,
        method="slow",
        camera_speed_mph=16.64,
        camera_speed_sigma_mph=0.61,
        track_rms_px=0.17,
    )

    out = recorder.camera_diagnostics(launch, recorder.AimReading(status="unset"), 0.5)

    assert out["method"] == "slow"
    assert out["camera_speed_mph"] == 16.6
    assert out["camera_speed_sigma_mph"] == 0.6
    assert out["track_rms_px"] == 0.17
    parse_measured_shot({"ball_speed_mph": 18.2, "camera_launch": out})


def test_the_kiosk_takes_a_camera_ball_speed():
    swing = parse_measured_shot({"ball_speed_mph": 13.5, "ball_speed_source": "camera"})

    assert swing.ball_speed_source == "camera"
