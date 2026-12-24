"""A doubted reading never turns into a sure shot, and a seen strike never vanishes."""

from types import SimpleNamespace

import pytest

from openflight.ops243_club_speed import BallPick, ClubSpeedVerdict, SwingEvidence
from tests.test_camera_motion_capture_ball_pick import PickingOps
from tests.test_camera_motion_capture_ops243 import logged, measurement
from tests.test_camera_motion_capture_strikes import (
    RecordingCameraLaunch,
    measure,
    sizes_with,
    worker_for,
)


class BallNotSeen(RecordingCameraLaunch):
    """The flight fit saw no ball leave; it times the ball at ``timed`` when set."""

    def __init__(self, timed=None, status="ball_not_seen"):
        super().__init__()
        self.timed = timed
        self.status = status
        self.rigs = []

    def apply(self, capture, measurement, launch, payload, rig, record, **kw):
        self.speeds.append(kw.get("speed_mph"))
        record["camera_launch"] = {"accepted": self.status == "ok", "status": self.status}
        return dict(payload)

    def follow_ball(self, *_args, **_kw):
        return None

    def time_ball(self, _capture, _record, **rig):
        self.rigs.append(rig)
        return SimpleNamespace(accepted=self.timed is not None, camera_speed_mph=self.timed)


# --- 1. an unsettled ball rebuilt by the strike rescue --------------------------


@pytest.mark.parametrize("verdict", ["left", "unknown"])
def test_a_ball_the_radars_could_not_settle_stays_unsure_when_rebuilt(
    tmp_path, monkeypatch, verdict
):
    """TI 140, OPS 95 off a 55 mph club: neither is a strike. The camera's fit held
    the unsure shot back and the strike rescue posted 95 as a measured ball."""
    pick = BallPick(95.0, "unsure", 95.0, 140.0, 55.0, 1.73, 2.55)
    disagree = ClubSpeedVerdict(None, "disagree", ops_ball_mph=95.0, ti_ball_mph=140.0)
    ops = PickingOps(SwingEvidence(20, 95.0, 95.0), pick=pick, heard_ball=95.0, verdict=disagree)
    shot = measurement(corrected=140.0)
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=shot, camera=BallNotSeen())
    worker.ball_sizes = sizes_with(
        verdict, left=verdict == "left", unclear=[[300, 234, "emptied slowly"]], found=[1, 2, 3]
    )

    assert measure(worker, monkeypatch, shot=shot) == "shot"

    assert [p["ball_speed_source"] for p in posted] == ["unsure"]
    record = logged(tmp_path)
    assert record["unsure_hit"]["ball_speed_mph"] == posted[0]["ball_speed_mph"]
    if verdict == "left":
        assert record["status_reason_code"] == "unsure_radars_disagree"
        assert record["camera_strike"]["ball_speed_source"] == "unsure"
