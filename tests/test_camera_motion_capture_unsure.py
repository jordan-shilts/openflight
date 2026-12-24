"""A doubted reading never turns into a sure shot, and a seen strike never vanishes."""

from types import SimpleNamespace

import pytest

from openflight.ops243_club_speed import BallPick, ClubSpeedVerdict, SwingEvidence
from tests.test_camera_motion_capture_ball_pick import PickingOps
from tests.test_camera_motion_capture_ops243 import logged, measurement, recorder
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

    result = measure(worker, monkeypatch, shot=shot)

    record = logged(tmp_path)
    if verdict == "unknown":  # no ball seen leaving and no two radars on one ball
        assert (result, posted) == ("no_ball", [])
        assert record["unconfirmed_reading"] == {"ops_ball_mph": 95.0, "ti_ball_mph": 140.0}
    else:
        assert result == "shot"
        assert [p["ball_speed_source"] for p in posted] == ["unsure"]
        assert record["unsure_hit"]["ball_speed_mph"] == posted[0]["ball_speed_mph"]
        assert record["status_reason_code"] == "unsure_radars_disagree"
        assert record["camera_strike"]["ball_speed_source"] == "unsure"


# --- 2. an OPS speed read at a low rate counts only when the camera timed the ball ---


class FoldedPickingOps(PickingOps):
    """An OPS dump read at 10 ksps: speeds over 69.5 mph fold."""

    def near(self, timestamp, tolerance_s=0.5):
        return SimpleNamespace(ball_speed_mph=self.heard_ball, folds_above_mph=69.5)


FOLDED_SWING = SwingEvidence(24, 48.0, 48.0, folds_above_mph=69.5)
LOW_RATE = "read at a low rate: speeds over 70 mph fold"


@pytest.mark.parametrize(
    ("timed", "speed", "source"), [(None, 40.0, None), (90.0, 40.0, None), (47.0, 48.0, "ops243")]
)
def test_a_folded_ball_replaces_the_ti_ball_only_when_the_camera_timed_it(
    tmp_path, monkeypatch, timed, speed, source
):
    pick = BallPick(48.0, "smash", 48.0, 40.0, 42.0, 1.14, 0.95)
    refused = ClubSpeedVerdict(None, LOW_RATE, ops_ball_mph=48.0, ti_ball_mph=40.0)
    ops = FoldedPickingOps(FOLDED_SWING, pick=pick, heard_ball=48.0, verdict=refused)
    shot = measurement(corrected=40.0)
    camera = BallNotSeen(timed, status="ok")
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=shot, camera=camera)
    worker.ball_sizes = sizes_with("left", left=True)

    assert measure(worker, monkeypatch, shot=shot) == "shot"

    assert posted[0]["ball_speed_mph"] == speed
    assert posted[0].get("ball_speed_source") == source
    # timed once per swing, with Setup's geometry, as every later use of it needs
    assert set(camera.rigs[0]) == {"geometry", "case_pitch_deg", "case_roll_deg"}


def test_an_unsettled_pick_against_a_folded_ball_keeps_the_ti_ball_as_unsure(tmp_path, monkeypatch):
    pick = BallPick(48.0, "unsure", 48.0, 60.0, 20.0, 2.4, 3.0)
    ops = FoldedPickingOps(FOLDED_SWING, pick=pick, heard_ball=48.0)
    shot = measurement(corrected=60.0)
    camera = BallNotSeen(status="ok")
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=shot, camera=camera)
    worker.ball_sizes = sizes_with("left", left=True)

    measure(worker, monkeypatch, shot=shot)

    assert posted == [{"ball_speed_mph": 60.0, "ball_speed_source": "unsure"}]
    assert logged(tmp_path)["status_reason_code"] == "unsure_low_rate"


@pytest.mark.parametrize(("timed", "source"), [(None, "unsure"), (48.5, None)])
def test_a_folded_ball_near_the_tis_does_not_overrule_the_camera(
    tmp_path, monkeypatch, timed, source
):
    """The fit saw no ball leave; the OPS's 48 mph "agreed" with the TI's 50, but any
    fast ball folds onto some slow speed. Kept as unsure, not posted as sure."""
    agree = ClubSpeedVerdict(None, LOW_RATE, ops_ball_mph=48.0, ti_ball_mph=50.0)
    ops = FoldedPickingOps(FOLDED_SWING, heard_ball=48.0, verdict=agree)
    shot = measurement(corrected=50.0)
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=shot, camera=BallNotSeen(timed))
    worker.ball_sizes = sizes_with(
        "unknown", unclear=[[300, 234, "emptied slowly"]], found=[301.0, 236.0, 12.0]
    )

    assert measure(worker, monkeypatch, shot=shot) == "shot"

    assert posted[0].get("ball_speed_source") == source
    assert posted[0]["ball_speed_mph"] == 50.0  # the TI's: the folded read comes last


@pytest.mark.parametrize(("watched", "result"), [(False, "shot"), (True, "no_ball")])
def test_a_fast_ti_line_beside_a_folded_read_when_the_check_could_not_tell(
    tmp_path, monkeypatch, watched, result
):
    """This swing raised a NameError in the radar worker and was never logged. A
    folded read backs no ball, so the TI's stands alone: it shows only when the
    camera could not watch the clip."""
    ops = FoldedPickingOps(FOLDED_SWING, heard_ball=48.0)
    shot = measurement(corrected=92.9, low=True, quality="reject")
    shot.track.rms_bins = 0.31
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=shot, camera=BallNotSeen())
    worker.ball_sizes = sizes_with("unknown")
    worker.ball_sizes.clip_near(0.0).check["watched"] = watched

    assert measure(worker, monkeypatch, shot=shot) == result

    kept = [{"ball_speed_mph": 92.9, "ball_speed_source": "unsure"}]
    assert posted == (kept if result == "shot" else [])
    assert logged(tmp_path)["sequence"] == 3


# --- 3. a ball that stayed in place against two radars ---------------------------


def verdict_of(club_mph, ops_ball, ti_ball):
    return ClubSpeedVerdict(
        club_mph, "ok", ops_ball_mph=ops_ball, ti_ball_mph=ti_ball, smash=1.3, capture={}
    )


NO_BALL_SWING = SwingEvidence(0, None, None)


def test_both_radars_against_a_ball_that_stayed_is_unsure(tmp_path, monkeypatch):
    ops = PickingOps(NO_BALL_SWING, verdict=verdict_of(90.0, 121.0, 120.0))
    shot = measurement(corrected=120.0)
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=shot)
    worker.ball_sizes = sizes_with("stayed")

    assert measure(worker, monkeypatch, shot=shot) == "shot"

    assert posted == [
        {
            "ball_speed_mph": 120.0,
            "ball_speed_source": "unsure",
            "club_speed_mph": 90.0,
            "club_speed_source": "ops243",
        }
    ]
    assert logged(tmp_path)["status_reason_code"] == "unsure_ball_in_place"


@pytest.mark.parametrize(
    "verdict",
    [
        verdict_of(90.0, 90.0, 120.0),  # not the same ball
        verdict_of(75.5, 121.0, 120.0),  # smash 1.59: no 7-iron gives it
        ClubSpeedVerdict(None, LOW_RATE, ops_ball_mph=48.0, ti_ball_mph=48.0),
        ClubSpeedVerdict(None, "OPS saw no ball", ti_ball_mph=104.0),
    ],
)
def test_a_practice_swing_past_a_ball_that_stayed_is_still_no_shot(tmp_path, monkeypatch, verdict):
    ops = PickingOps(SwingEvidence(23, 88.6, 95.0), verdict=verdict)
    shot = measurement(corrected=verdict.ti_ball_mph)
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=shot)
    worker.ball_sizes = sizes_with("stayed")

    assert measure(worker, monkeypatch, shot=shot) == "no_ball"
    assert posted == []
    assert logged(tmp_path)["status_reason_code"] == "no_ball_stayed"


# --- 4. a ball seen leaving never vanishes --------------------------------------


def test_a_weak_ti_ball_the_clip_saw_leave_is_kept_as_unsure(tmp_path, monkeypatch):
    """The TI read 120 mph at low confidence and the OPS dump was refused: a clip that
    could not tell kept it as unsure, one that saw the ball leave dropped it."""
    refused = ClubSpeedVerdict(None, "OPS capture refused")
    shot = measurement(corrected=120.0, low=True, quality="reject")
    shot.track.rms_bins = 0.31
    ops = PickingOps(None, verdict=refused)
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=shot, camera=BallNotSeen())
    worker.ball_sizes = sizes_with("left", left=True)

    assert measure(worker, monkeypatch, shot=shot) == "shot"

    assert posted == [{"ball_speed_mph": 120.0, "ball_speed_source": "unsure"}]
    record = logged(tmp_path)
    assert "saw the ball leave" in record["unsure_hit"]["basis"]
    assert record["status_reason_code"] == "unsure_speed_unconfirmed"


def test_a_ball_seen_leaving_with_no_speed_at_all_is_failed_not_no_ball(tmp_path, monkeypatch):
    """No speed is made up; the kiosk is told a strike was seen but not timed."""
    ops = PickingOps(None, verdict=ClubSpeedVerdict(None, "OPS capture no_dump"))
    shot = measurement(found=False)
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=shot, camera=BallNotSeen())
    worker.ball_sizes = sizes_with("left", left=True)

    assert measure(worker, monkeypatch, shot=shot) == "failed"

    assert posted == []
    assert worker.last_reason == "no_ball_not_timed"
    assert logged(tmp_path)["status_reason_code"] == "no_ball_not_timed"


# --- 5. a clip check that is in and could not tell is not waited for -------------


def test_a_finished_check_that_could_not_tell_is_not_waited_for():
    worker = recorder.RadarWorker.__new__(recorder.RadarWorker)
    worker.args = SimpleNamespace()
    worker.ball_sizes = recorder.BallSizes()
    capture = SimpleNamespace(trigger_timestamp=10.0)
    naps = []

    def nap(seconds):
        naps.append(seconds)
        worker.ball_sizes.add(10.0, None, check={"verdict": "unknown", "left": False})

    ticks = iter(range(100))
    clock = lambda: next(ticks) / 100  # noqa: E731

    # not in yet: waited for; the answer lands and ends the wait
    assert worker.camera_verdict(capture, sleep=nap, clock=clock) is None
    assert naps == [0.05]
    assert worker.camera_verdict(capture, sleep=nap, clock=clock) is None
    assert naps == [0.05]
