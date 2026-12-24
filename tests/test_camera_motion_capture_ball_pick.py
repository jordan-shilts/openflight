"""The recorder picks between measured balls, and never posts a doubted estimate as one.

Round of 2026-12-23 #42: a capped TI clutter line (79.4 mph) beat the OPS243's
114.2 mph ball. Round of 2026-12-19 17:24:42: 123.3 mph went up "estimated"
(club x smash) where the OPS read a 73.9 mph ball and the TI 65.
"""

from types import SimpleNamespace

from openflight.ops243_club_speed import BallPick
from tests.test_camera_motion_capture_ops243 import logged, measurement, recorder
from tests.test_camera_motion_capture_strikes import (
    FULL_SWING_NO_BALL,
    SMASH_7_IRON,
    FakeSwingOps,
    RecordingCameraLaunch,
    measure,
    unread_strike,
    worker_for,
)


class PickingOps(FakeSwingOps):
    def __init__(self, evidence, *, pick=None, heard_ball=None, verdict=None):
        super().__init__(evidence, **({} if verdict is None else {"verdict": verdict}))
        self.pick = pick
        self.heard_ball = heard_ball
        self.pick_asked = []

    def ball_pick_for(self, timestamp, ti_ball_mph, **kw):
        self.pick_asked.append({"ti_ball": ti_ball_mph, **kw})
        return self.pick

    def near(self, timestamp, tolerance_s=0.5):
        if self.heard_ball is None:
            return None
        return SimpleNamespace(ball_speed_mph=self.heard_ball)


def test_a_ti_ball_slower_than_the_club_gives_way_to_the_ops_ball(tmp_path, monkeypatch):
    pick = BallPick(114.2, "smash", 114.2, 79.4, 82.7, 1.38, 0.96)
    ops = PickingOps(FULL_SWING_NO_BALL, pick=pick)
    camera = RecordingCameraLaunch()
    worker, posted = worker_for(
        tmp_path, monkeypatch, ops, shot=measurement(corrected=79.4), camera=camera
    )

    assert measure(worker, monkeypatch) == "shot"
    assert posted[0]["ball_speed_mph"] == 114.2
    assert posted[0]["ball_speed_source"] == "ops243"
    assert camera.speeds == [114.2]  # the camera fits at the posted ball
    record = logged(tmp_path)
    assert record["ti_ball_overruled"]["reason"] == "smash"
    assert record["ball_pick"]["ti_smash"] == 0.96
    assert ops.asked[-1]["ti_ball"] is None  # the club is judged on the OPS's ball alone


def test_a_low_ti_line_under_the_ops_ball_keeps_its_angles(tmp_path, monkeypatch):
    pick = BallPick(134.9, "low_quality", 134.9, 130.7, 93.5, 1.44, 1.40)
    ops = PickingOps(FULL_SWING_NO_BALL, pick=pick)
    worker, posted = worker_for(
        tmp_path, monkeypatch, ops, shot=measurement(corrected=130.7, quality="low")
    )

    measure(worker, monkeypatch)

    assert posted[0]["ball_speed_mph"] == 134.9
    assert posted[0]["ball_speed_source"] == "ops243"
    assert ops.pick_asked[0]["ti_quality"] == "low"
    assert "ti_ball_overruled" not in logged(tmp_path)


def test_no_pick_keeps_the_ti_ball(tmp_path, monkeypatch):
    ops = PickingOps(FULL_SWING_NO_BALL)
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=measurement(corrected=121.0))

    measure(worker, monkeypatch)

    assert posted == [{"ball_speed_mph": 121.0}]


def test_an_estimate_far_over_the_ops_ball_goes_up_unsure(tmp_path, monkeypatch):
    ops = PickingOps(FULL_SWING_NO_BALL, heard_ball=73.9)
    worker, posted = worker_for(tmp_path, monkeypatch, ops)

    measure(worker, monkeypatch)

    # unsure at the ball the OPS measured; the invented estimate is in the log only
    assert posted == [{"ball_speed_mph": 73.9, "ball_speed_source": "unsure"}]
    strike = logged(tmp_path)["camera_strike"]
    assert "unconfirmed" in strike["basis"]
    assert strike["estimate_mph"] == round(88.6 * SMASH_7_IRON, 1)


def test_an_estimate_just_past_the_ball_tolerance_goes_up_unsure(tmp_path, monkeypatch):
    # 118.7 estimated over an OPS ball 15% under it: 17.8 mph, past the 5 mph tolerance
    ops = PickingOps(FULL_SWING_NO_BALL, heard_ball=100.9)
    worker, posted = worker_for(tmp_path, monkeypatch, ops)
    monkeypatch.setattr(worker, "clip_check_verdict", lambda _capture: "left")

    measure(worker, monkeypatch)

    assert posted == [{"ball_speed_mph": 100.9, "ball_speed_source": "unsure"}]


def test_a_doubted_estimate_takes_a_physical_ti_line(tmp_path, monkeypatch):
    ops = PickingOps(FULL_SWING_NO_BALL, heard_ball=73.9)
    shot = unread_strike()
    shot.ball_speed_corrected_mph = 110.0  # low confidence, smash 1.24 off the 88.6 club
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=shot)

    measure(worker, monkeypatch, shot=shot)

    assert posted == [{"ball_speed_mph": 110.0, "ball_speed_source": "radar"}]


def test_an_estimate_near_the_ops_ball_stays_an_estimate(tmp_path, monkeypatch):
    # 118.7 estimated, the OPS ball within ball_tolerance_mph (5.7 mph) of it
    ops = PickingOps(FULL_SWING_NO_BALL, heard_ball=114.0)
    worker, posted = worker_for(tmp_path, monkeypatch, ops)
    # the camera saw the ball leave (an estimate it did not see is unsure on its own)
    monkeypatch.setattr(worker, "clip_check_verdict", lambda _capture: "left")

    measure(worker, monkeypatch)

    assert posted[0]["ball_speed_source"] == "estimated"


def test_a_strike_at_the_ops_ball_keeps_the_held_ti_vertical():
    carry = recorder.RadarWorker.carry_ti_launch
    held = {"ball_speed_mph": 156.3, "launch_angle_vertical": 9.1, "vertical_single_channel": False}
    record = {}

    out = carry({"ball_speed_mph": 158.0, "ball_speed_source": "ops243"}, held, None, record)

    assert out["launch_angle_vertical"] == 9.1
    assert record["camera_strike"]["ti_launch_kept"] is True
    # another ball, or a camera vertical, is not carried
    far = carry({"ball_speed_mph": 140.0, "ball_speed_source": "ops243"}, held, None, {})
    assert "launch_angle_vertical" not in far
    cam = dict(held, launch_angle_vertical_source="camera")
    assert "launch_angle_vertical" not in carry(
        {"ball_speed_mph": 158.0, "ball_speed_source": "ops243"}, cam, None, {}
    )


def test_a_failing_pick_keeps_the_shot(tmp_path, monkeypatch, capsys):
    class Broken(PickingOps):
        def ball_pick_for(self, *a, **kw):
            raise RuntimeError("serial gone")

    worker, posted = worker_for(
        tmp_path, monkeypatch, Broken(FULL_SWING_NO_BALL), shot=measurement(corrected=121.0)
    )

    measure(worker, monkeypatch)

    assert posted[0]["ball_speed_mph"] == 121.0
    assert "ball pick failed" in capsys.readouterr().out




def test_an_unsettled_pick_goes_up_unsure_at_the_reading_the_camera_followed():
    pick = BallPick(200.0, "unsure", 200.0, 230.0, 90.0, 200.0 / 90.0, 230.0 / 90.0)
    worker = SimpleNamespace(
        camera_followed=lambda _c, speed, _r, **_k: object() if speed == 200.0 else None
    )
    record = {}
    capture = SimpleNamespace(sequence=1, trigger_timestamp=0.0)

    payload = {"ball_speed_mph": 230.0, "launch_angle_vertical": 9.0}

    out = recorder.RadarWorker.unsettled_ball(worker, capture, payload, 200.0, pick, record)

    assert out == {"ball_speed_mph": 200.0, "ball_speed_source": "unsure"}
    assert record["unsure_hit"]["ball_speed_mph"] == 200.0
    assert record["ti_ball_overruled"]["reason"] == "unsure"


def test_an_unsettled_pick_the_camera_did_not_follow_keeps_the_ti_reading_unsure():
    pick = BallPick(200.0, "unsure", 200.0, 230.0, 90.0, 200.0 / 90.0, 230.0 / 90.0)
    worker = SimpleNamespace(camera_followed=lambda *_a, **_k: None)
    record = {}

    out = recorder.RadarWorker.unsettled_ball(
        worker,
        SimpleNamespace(sequence=1, trigger_timestamp=0.0),
        {"ball_speed_mph": 230.0, "launch_angle_vertical": 9.0},
        200.0,
        pick,
        record,
    )

    assert out == {
        "ball_speed_mph": 230.0,
        "launch_angle_vertical": 9.0,
        "ball_speed_source": "unsure",
    }
    assert "ti_ball_overruled" not in record
