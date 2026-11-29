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
