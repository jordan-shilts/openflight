"""No shot reaches the screen when the camera and the speed radar both say there was none.

Garage 2026-11-29: three swings were posted from triggers at address, where the
ball never moved. The TI radar still found a fast line in each (84, 99 and 95
mph). The camera's fit said the ball stayed (once) or that it saw no ball leave
(twice), and the OPS243 either saw no ball or read a different speed (73 vs 99,
66 vs 95 mph). On every real shot that day the camera read the flight and the
OPS agreed with the TI within 1-3 mph.
"""

from openflight.ops243_club_speed import ClubSpeedVerdict
from tests.test_camera_motion_capture_ops243 import (
    FakeOps,
    logged,
    radar_worker,
    recorder,
    swing_capture,
)


class FakeCameraLaunch:
    """Stands in for CameraLaunchReader: logs a fit status and changes nothing else."""

    def __init__(self, status: str, accepted: bool = False):
        self.status = status
        self.accepted = accepted

    def apply(self, capture, measurement, launch, payload, rig, record, **_kw):
        record["camera_launch"] = {"accepted": self.accepted, "status": self.status}
        return payload

    def log_club(self, capture, record):
        pass


DISAGREE = ClubSpeedVerdict(
    None,
    "ball speeds disagree: OPS 73.2 vs TI 120.4 mph (more than 6.0)",
    ops_ball_mph=73.2,
    ti_ball_mph=120.4,
)
NO_BALL = ClubSpeedVerdict(None, "OPS saw no ball", ti_ball_mph=120.4)
AGREE = ClubSpeedVerdict(
    86.2, "ok", ops_ball_mph=118.9, ti_ball_mph=120.4, smash=120.4 / 86.2, capture={}
)


def run(tmp_path, monkeypatch, *, status, ops, accepted=False):
    tmp_path.mkdir(exist_ok=True)
    worker, posted = radar_worker(tmp_path, monkeypatch, ops)
    worker.camera_launch = FakeCameraLaunch(status, accepted)
    result = worker.measure(swing_capture())
    return result, posted, logged(tmp_path)


def test_no_ball_seen_and_a_disagreeing_speed_radar_is_held_back(tmp_path, monkeypatch, capsys):
    result, posted, record = run(
        tmp_path, monkeypatch, status="ball_not_seen", ops=FakeOps(DISAGREE)
    )

    assert result == "no_ball"
    assert posted == []
    assert "speed radar" in record["held_back"]
    assert "held back" in capsys.readouterr().out


def test_a_ball_that_stayed_with_no_speed_radar_ball_is_held_back(tmp_path, monkeypatch):
    result, posted, record = run(tmp_path, monkeypatch, status="ball_stayed", ops=FakeOps(NO_BALL))

    assert result == "no_ball" and posted == []
    assert "stay" in record["held_back"]


def test_an_agreeing_speed_radar_keeps_a_shot_the_camera_missed(tmp_path, monkeypatch):
    result, posted, record = run(tmp_path, monkeypatch, status="ball_not_seen", ops=FakeOps(AGREE))

    assert result == "shot"
    assert posted[0]["ball_speed_mph"] == 120.4
    assert "held_back" not in record


def test_a_camera_that_read_the_flight_posts_whatever_the_speed_radar_says(tmp_path, monkeypatch):
    result, posted, _record = run(
        tmp_path, monkeypatch, status="ok", accepted=True, ops=FakeOps(DISAGREE)
    )

    assert result == "shot" and len(posted) == 1


def test_without_a_speed_radar_only_a_ball_that_stayed_is_held_back(tmp_path, monkeypatch):
    result, posted, _ = run(tmp_path / "a", monkeypatch, status="ball_stayed", ops=None)
    assert result == "no_ball" and posted == []

    result, posted, _ = run(tmp_path / "b", monkeypatch, status="ball_not_seen", ops=None)
    assert result == "shot" and len(posted) == 1


def test_phantom_reason_reads_only_the_record():
    assert recorder.phantom_reason({}) is None
    assert recorder.phantom_reason({"camera_launch": "no clip"}) is None
    assert recorder.phantom_reason({"camera_launch": {"status": "ok"}}) is None


# --- the other way round: a weak radar track both other sensors confirm ---------
#
# 2026-11-29 13:41:32: a thin 5-wood strike. The TI's track was clean but short
# (62 points, rms 0.25, low confidence) at 63.0 mph, the OPS243 read the ball at
# 66.7 mph and the camera saw it leave. It never reached the screen. A real
# soft or thin strike must (spin-and-soft-shots).

from types import SimpleNamespace  # noqa: E402

from tests.test_camera_motion_capture_ops243 import measurement  # noqa: E402

THIN_AGREE = ClubSpeedVerdict(None, "smash out of range", ops_ball_mph=66.7, ti_ball_mph=63.0)


def weak_track(quality="low", rms=0.25, n=62):
    shot = measurement(corrected=63.0, low=True, quality=quality)
    shot.track.rms_bins = rms
    shot.track.n_inliers = n
    return shot


def run_weak(tmp_path, monkeypatch, *, ops, camera_left=True, shot=None):
    worker, posted = radar_worker(tmp_path, monkeypatch, ops, shot=shot or weak_track())
    worker.ball_sizes = SimpleNamespace(left_near=lambda _t: camera_left)
    result = worker.measure(swing_capture())
    return result, posted, logged(tmp_path)


def test_a_weak_track_the_speed_radar_and_camera_confirm_is_posted(tmp_path, monkeypatch):
    result, posted, record = run_weak(tmp_path, monkeypatch, ops=FakeOps(THIN_AGREE))

    assert result == "shot"
    assert posted[0]["ball_speed_mph"] == 63.0
    assert "speed radar" in record["camera"]


def test_a_weak_track_the_camera_saw_no_strike_in_stays_off_the_screen(tmp_path, monkeypatch):
    """13:26:22 the same day: a practice swing; both radars read ~60 mph, the ball stayed."""
    result, posted, _ = run_weak(tmp_path, monkeypatch, ops=FakeOps(THIN_AGREE), camera_left=False)

    assert result == "no_ball" and posted == []


def test_a_weak_track_the_speed_radar_reads_differently_stays_off(tmp_path, monkeypatch):
    other = ClubSpeedVerdict(None, "x", ops_ball_mph=102.3, ti_ball_mph=63.0)
    result, posted, _ = run_weak(tmp_path, monkeypatch, ops=FakeOps(other))

    assert result == "no_ball" and posted == []


def test_a_ragged_track_is_never_rescued(tmp_path, monkeypatch):
    result, posted, _ = run_weak(
        tmp_path, monkeypatch, ops=FakeOps(THIN_AGREE), shot=weak_track("reject", rms=0.47, n=24)
    )

    assert result == "no_ball" and posted == []


def test_a_folded_speed_radar_read_does_not_confirm_a_weak_track(tmp_path, monkeypatch):
    """Real 125, 163 and 116 mph shots thinned to 10 ksps read ~60 mph on the
    OPS and "agreed" with a false 60 mph TI line. A read at a low rate confirms
    nothing unless the camera timed the ball at its speed."""
    folded = ClubSpeedVerdict(
        None, "read at a low rate", ops_ball_mph=61.0, ti_ball_mph=63.0,
        capture={"folds_above_mph": 69.5},
    )
    result, posted, _ = run_weak(tmp_path, monkeypatch, ops=FakeOps(folded))

    assert result == "no_ball" and posted == []
