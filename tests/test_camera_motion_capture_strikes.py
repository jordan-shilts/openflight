"""Every ball strike reaches the screen.

Garage 2026-11-29 16:51:42, 6-iron: the camera saw the ball leave (low and
left) and the OPS243 saw the club come through at ~87 mph, but neither radar
read the ball: the TI found a 60 mph line at low confidence, the OPS's pick
was the club's approach (69 mph). The swing was dropped. A strike the camera
saw leave and the speed radar saw swung at is now always posted: with the
OPS's ball when it read one, the TI's when it had a credible one, else an
estimate (this swing's club speed times the club's smash; without one, this
club's last few shots, or its typical speed), marked so the
screen can say it was estimated. Address waggles, raked balls and practice
swings still post nothing: the camera saw no ball leave, or the OPS saw no
swing.
"""

from types import SimpleNamespace

import pytest

from openflight.clubs import ClubType
from openflight.clubs.physics import get_club_physics
from openflight.ops243_club_speed import ClubSpeedVerdict, SwingEvidence
from tests.test_camera_motion_capture_ops243 import (
    FakeOps,
    logged,
    measurement,
    radar_worker,
    recorder,
    swing_capture,
)

TYPICAL_7_IRON = get_club_physics(ClubType("7-iron")).average_ball_speed_mph

FULL_SWING_NO_BALL = SwingEvidence(fast_readings=23, fastest_clear_mph=88.6, ball_mph=None)
FULL_SWING_WITH_BALL = SwingEvidence(fast_readings=13, fastest_clear_mph=84.5, ball_mph=102.3)
NO_SWING = SwingEvidence(fast_readings=0, fastest_clear_mph=None, ball_mph=None)
# a full swing the speed radar read no speed of at all (only its count of fast lines)
FULL_SWING_NO_SPEED = SwingEvidence(fast_readings=23, fastest_clear_mph=None, ball_mph=None)
# garage 2026-12-11 17:50:24, sand wedge, the recorder just restarted: the OPS saw the
# club come through at 56.6 mph and read no ball; the screen got the typical 73 mph
SW_PITCH_NO_BALL = SwingEvidence(fast_readings=19, fastest_clear_mph=56.6, ball_mph=None)
SMASH_7_IRON = get_club_physics(ClubType("7-iron")).optimal_smash
SMASH_SW = get_club_physics(ClubType("sw")).optimal_smash
# garage 2026-12-11 15:57:06: a lob wedge chip, club 20 mph, ball 29.8 mph
CHIP = SwingEvidence(fast_readings=0, fastest_clear_mph=None, ball_mph=None, chip_ball_mph=29.8)
CLUB_TAKEN_FOR_BALL = ClubSpeedVerdict(
    None, "no TI ball speed to check the OPS against", ops_ball_mph=69.45
)


class FakeSwingOps(FakeOps):
    """The OPS fake, also telling what it saw of the swing."""

    def __init__(self, evidence, verdict=CLUB_TAKEN_FOR_BALL):
        super().__init__(verdict)
        self.evidence = evidence
        self.evidence_asked = []

    def evidence_for(self, timestamp, *, wait_s=1.0):
        self.evidence_asked.append({"timestamp": timestamp, "wait_s": wait_s})
        return self.evidence


class RecordingCameraLaunch:
    """Stands in for CameraLaunchReader: notes the speed it was fitted at."""

    def __init__(self):
        self.speeds = []

    def apply(self, capture, measurement, launch, payload, rig, record, **kw):
        self.speeds.append(kw.get("speed_mph"))
        record["camera_launch"] = {"accepted": True, "status": "ok"}
        out = dict(payload)
        out["launch_angle_vertical"] = -1.8
        out["launch_angle_vertical_source"] = "camera"
        return out

    def log_club(self, capture, record):
        pass


def unread_strike():
    """16:51:42: a low-confidence 60 mph TI line, short of a credible ball."""
    shot = measurement(corrected=60.2, low=True, quality="low")
    shot.track.rms_bins = 0.31
    shot.track.n_inliers = 48
    return shot


def worker_for(tmp_path, monkeypatch, ops, *, shot=None, camera_left=True, camera=None):
    tmp_path.mkdir(exist_ok=True)
    worker, posted = radar_worker(tmp_path, monkeypatch, ops, shot=shot or unread_strike())
    worker.ball_sizes = SimpleNamespace(left_near=lambda _t: camera_left)
    worker.camera_launch = camera
    return worker, posted


def measure(worker, monkeypatch, shot=None, capture=None):
    import openflight.iwr6843.shot as shot_module

    if shot is not None:
        monkeypatch.setattr(shot_module, "process_dump", lambda raw, calibration, **kw: shot)
    return worker.measure(capture or swing_capture())


def camera_follows_the_estimate(worker):
    """The camera's flight fit followed a ball at the estimated speed."""
    asked = []

    def followed(capture, speed_mph, record, **_rig):
        asked.append(speed_mph)
        return SimpleNamespace(method="standard", accepted=True, vla_deg=12.0, hits=10)

    worker.camera_followed = followed
    return asked


def test_a_strike_neither_radar_read_is_posted_as_estimated(tmp_path, monkeypatch, capsys):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_NO_SPEED))
    camera_follows_the_estimate(worker)

    result = measure(worker, monkeypatch)

    assert result == "shot"
    assert posted == [
        {"ball_speed_mph": round(TYPICAL_7_IRON, 1), "ball_speed_source": "estimated"}
    ]
    record = logged(tmp_path)
    assert record["camera_strike"]["ball_speed_source"] == "estimated"
    assert record["camera_strike"]["swing"]["full_swing"] is True
    assert "strike kept" in capsys.readouterr().out


def test_an_estimate_the_camera_did_not_follow_is_unsure(tmp_path, monkeypatch):
    """A full practice swing whose dark clubhead stopped over the ball: the clip
    check saw the spot go dark and stay dark, the OPS saw a full swing and no
    ball, and it posted an estimated shot. With no ball followed in flight, the
    estimate is kept as unsure (never sent to a simulator)."""
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_NO_SPEED))
    asked = []
    worker.camera_followed = lambda capture, speed, record, **_rig: asked.append(speed)

    assert measure(worker, monkeypatch) == "shot"

    assert posted == [{"ball_speed_mph": round(TYPICAL_7_IRON, 1), "ball_speed_source": "unsure"}]
    assert round(TYPICAL_7_IRON, 1) in [round(speed, 1) for speed in asked]
    record = logged(tmp_path)
    assert record["camera_strike"]["ball_speed_source"] == "unsure"
    assert "did not follow" in record["unsure_hit"]["basis"]


def test_an_estimate_whose_ball_the_clip_check_saw_leave_is_kept(tmp_path, monkeypatch):
    """The unsure rule is for a spot gone dark some other way. When the clip check
    saw the resting ball's own spot empty the way a struck ball's does ("left"),
    the estimate stands even if the fit followed nothing: 2026-12-23 seq 29 and
    45, 2026-12-19 seq 34 and 2026-12-11 17:53 clip 40, all real strikes, were
    seen leaving but not followed in flight."""
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_NO_SPEED))
    worker.ball_sizes = sizes_with("left", left=True)
    asked = []
    worker.camera_followed = lambda capture, speed, record, **_rig: asked.append(speed)

    assert measure(worker, monkeypatch) == "shot"

    assert posted == [
        {"ball_speed_mph": round(TYPICAL_7_IRON, 1), "ball_speed_source": "estimated"}
    ]
    record = logged(tmp_path)
    assert record["camera_strike"]["ball_speed_source"] == "estimated"
    assert "unsure_hit" not in record


def test_an_estimate_without_a_left_verdict_still_needs_the_camera(tmp_path, monkeypatch):
    """The other side: the clip said a ball left (``left_near``) but its check
    has no "left" verdict to show the ball's own spot emptied like a strike's,
    and the fit followed nothing: unsure, never sent to a simulator."""
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_NO_SPEED))
    check = {"left": True, "verdict": "unknown", "watched": True, "note": "clip unknown"}
    clip = SimpleNamespace(check=check, clip_path=None)
    worker.ball_sizes = SimpleNamespace(left_near=lambda _t: True, clip_near=lambda _t: clip)
    asked = []
    worker.camera_followed = lambda capture, speed, record, **_rig: asked.append(speed)

    measure(worker, monkeypatch)

    assert posted == [{"ball_speed_mph": round(TYPICAL_7_IRON, 1), "ball_speed_source": "unsure"}]
    assert round(TYPICAL_7_IRON, 1) in [round(speed, 1) for speed in asked]
    assert "did not follow" in logged(tmp_path)["unsure_hit"]["basis"]


def test_the_estimate_rests_on_this_swings_own_club_speed(tmp_path, monkeypatch):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(SW_PITCH_NO_BALL))
    worker.args.club = "sw"
    camera_follows_the_estimate(worker)

    measure(worker, monkeypatch)

    assert posted == [
        {"ball_speed_mph": round(56.6 * SMASH_SW, 1), "ball_speed_source": "estimated"}
    ]
    assert logged(tmp_path)["camera_strike"]["basis"] == "the speed radar's club, 56.6 mph x 1.22"


def test_the_swings_own_club_speed_beats_the_clubs_last_shots(tmp_path, monkeypatch):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_NO_BALL))
    for speed in (106.4, 124.6, 121.0):
        measure(worker, monkeypatch, shot=measurement(corrected=speed))

    measure(worker, monkeypatch, shot=unread_strike())

    assert posted[-1]["ball_speed_mph"] == round(88.6 * SMASH_7_IRON, 1)


def test_the_estimate_is_this_clubs_last_few_measured_shots(tmp_path, monkeypatch):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_NO_SPEED))
    for speed in (106.4, 124.6, 121.0):
        measure(worker, monkeypatch, shot=measurement(corrected=speed))

    camera_follows_the_estimate(worker)
    measure(worker, monkeypatch, shot=unread_strike())

    assert [p["ball_speed_mph"] for p in posted] == [106.4, 124.6, 121.0, 121.0]
    assert posted[-1]["ball_speed_source"] == "estimated"


def test_estimated_shots_never_feed_the_next_estimate(tmp_path, monkeypatch):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_NO_SPEED))
    measure(worker, monkeypatch, shot=measurement(corrected=110.0))
    measure(worker, monkeypatch, shot=unread_strike())
    measure(worker, monkeypatch, shot=measurement(corrected=130.0))

    measure(worker, monkeypatch, shot=unread_strike())

    assert posted[-1]["ball_speed_mph"] == 120.0  # median of 110 and 130 only


def test_the_estimate_follows_the_club_in_play(tmp_path, monkeypatch):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_NO_SPEED))
    measure(worker, monkeypatch, shot=measurement(corrected=150.0))  # with the 7-iron
    worker.args.club = "5-wood"  # no 5-wood measured yet

    measure(worker, monkeypatch, shot=unread_strike())

    typical_5_wood = get_club_physics(ClubType("5-wood")).average_ball_speed_mph
    assert posted[-1]["ball_speed_mph"] == round(typical_5_wood, 1)


def test_a_ball_the_ops_read_faster_than_the_club_is_used(tmp_path, monkeypatch):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_WITH_BALL))

    measure(worker, monkeypatch)

    assert posted == [{"ball_speed_mph": 102.3, "ball_speed_source": "ops243"}]


def test_the_camera_fits_its_angles_at_the_posted_speed(tmp_path, monkeypatch):
    camera = RecordingCameraLaunch()
    worker, posted = worker_for(
        tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_WITH_BALL), camera=camera
    )

    measure(worker, monkeypatch)

    assert camera.speeds == [102.3]
    assert posted[0]["launch_angle_vertical"] == -1.8
    assert posted[0]["ball_speed_source"] == "ops243"


def test_an_address_waggle_the_camera_called_a_departure_posts_nothing(tmp_path, monkeypatch):
    """13:28:23 and 13:30:46: the camera's check said the ball left; the OPS saw no swing."""
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(NO_SWING))

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []
    assert logged(tmp_path)["camera_strike"]["swing"]["full_swing"] is False


def test_a_practice_swing_past_a_ball_that_stayed_posts_nothing(tmp_path, monkeypatch):
    worker, posted = worker_for(
        tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_NO_BALL), camera_left=False
    )

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []


def test_with_no_clip_nothing_is_guessed(tmp_path, monkeypatch):
    worker, posted = worker_for(
        tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_NO_BALL), camera_left=None
    )
    monkeypatch.setattr(recorder, "CAMERA_CONFIRM_WAIT_S", 0.0)

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []


def test_without_the_speed_radar_nothing_is_guessed(tmp_path, monkeypatch):
    worker, posted = worker_for(tmp_path, monkeypatch, None)

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []


def test_an_ops_without_swing_evidence_changes_nothing(tmp_path, monkeypatch):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeOps(CLUB_TAKEN_FOR_BALL))

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []


def test_a_failing_evidence_check_never_costs_more_than_the_shot(tmp_path, monkeypatch, capsys):
    ops = FakeSwingOps(FULL_SWING_NO_BALL)

    def broken(timestamp, *, wait_s=1.0):
        raise OSError("serial gone")

    ops.evidence_for = broken
    worker, posted = worker_for(tmp_path, monkeypatch, ops)

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []
    assert "serial gone" in capsys.readouterr().out


def test_a_chip_the_camera_saw_leave_is_posted(tmp_path, monkeypatch):
    """No full swing on the OPS, but its slow club and faster ball: a chip, kept."""
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(CHIP))

    assert measure(worker, monkeypatch) == "shot"
    assert posted == [{"ball_speed_mph": 29.8, "ball_speed_source": "ops243"}]


def test_a_kept_chip_carries_the_ops_club_speed(tmp_path, monkeypatch):
    """Dec 11: chips went out with no club speed; the OPS's own ball checks its club."""
    chip_club = ClubSpeedVerdict(20.3, "ok", ops_ball_mph=29.8, ti_ball_mph=None, smash=1.47)
    ops = FakeSwingOps(CHIP, verdict=chip_club)
    worker, posted = worker_for(tmp_path, monkeypatch, ops)

    assert measure(worker, monkeypatch) == "shot"
    assert posted == [
        {
            "ball_speed_mph": 29.8,
            "ball_speed_source": "ops243",
            "club_speed_mph": 20.3,
            "club_speed_source": "ops243",
        }
    ]
    assert ops.asked[-1]["ti_ball"] is None  # checked against the OPS's own ball
    assert logged(tmp_path)["ops243_strike"]["club_speed_mph"] == 20.3


def test_a_chip_the_camera_did_not_see_is_not_posted(tmp_path, monkeypatch):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(CHIP), camera_left=False)
    monkeypatch.setattr(recorder, "CAMERA_CONFIRM_WAIT_S", 0.0)

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []


def test_a_ti_readout_that_failed_still_posts_a_strike(tmp_path, monkeypatch):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_WITH_BALL))
    failed = swing_capture()
    failed.valid = False
    failed.error = "bad magic b'l3du'"

    assert worker.measure(failed) == "shot"
    assert posted == [{"ball_speed_mph": 102.3, "ball_speed_source": "ops243"}]
    assert logged(tmp_path)["error"] == "bad magic b'l3du'"


def test_a_clean_radar_shot_is_untouched(tmp_path, monkeypatch):
    ops = FakeSwingOps(FULL_SWING_WITH_BALL)
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=measurement(corrected=121.0))

    measure(worker, monkeypatch)

    assert posted == [{"ball_speed_mph": 121.0}]
    assert ops.evidence_asked == []  # no wait for evidence when the radar read the ball


def test_a_held_back_radar_ball_the_camera_and_swing_confirm_is_posted(tmp_path, monkeypatch):
    """A credible TI ball held back on the camera's fit alone: the departure and the swing win."""

    class FitSawNothing(RecordingCameraLaunch):
        def apply(self, capture, measurement, launch, payload, rig, record, **kw):
            self.speeds.append(kw.get("speed_mph"))
            record["camera_launch"] = {"accepted": False, "status": "ball_not_seen"}
            return payload

    ops = FakeSwingOps(
        FULL_SWING_NO_BALL,
        verdict=ClubSpeedVerdict(
            None, "ball speeds disagree", ops_ball_mph=73.2, ti_ball_mph=118.0
        ),
    )
    worker, posted = worker_for(
        tmp_path, monkeypatch, ops, shot=measurement(corrected=118.0), camera=FitSawNothing()
    )

    assert measure(worker, monkeypatch) == "shot"
    assert posted[0]["ball_speed_mph"] == 118.0
    assert posted[0].get("ball_speed_source", "radar") == "radar"
    record = logged(tmp_path)
    assert "held_back" in record
    assert record["camera_strike"]["ball_speed_source"] == "radar"


@pytest.mark.parametrize("club", [None, "no-such-club"])
def test_an_unknown_club_still_gets_an_estimate(tmp_path, monkeypatch, club):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_NO_SPEED))
    worker.args.club = club
    camera_follows_the_estimate(worker)

    measure(worker, monkeypatch)

    typical = get_club_physics(ClubType.UNKNOWN).average_ball_speed_mph
    assert posted == [{"ball_speed_mph": round(typical, 1), "ball_speed_source": "estimated"}]


def test_a_ti_ball_the_speed_radar_never_saw_is_replaced_by_its_ball(tmp_path, monkeypatch):
    """Dec 11 17:33:48, sand wedge chip: the TI posted 95.8 mph; the OPS read a 44.1 mph
    ball and nothing near 96. The OPS's ball goes up, the camera fits at it, and the club
    speed is checked against it (not the TI's)."""
    ops = FakeSwingOps(
        FULL_SWING_WITH_BALL,
        verdict=ClubSpeedVerdict(30.9, "ok", ops_ball_mph=44.1, ti_ball_mph=None, smash=1.43),
    )
    ops.unseen_ball = 44.09
    camera = RecordingCameraLaunch()
    worker, posted = worker_for(
        tmp_path, monkeypatch, ops, shot=measurement(corrected=95.8), camera=camera
    )

    assert measure(worker, monkeypatch) == "shot"
    assert posted[0]["ball_speed_mph"] == 44.1
    assert posted[0]["ball_speed_source"] == "ops243"
    assert posted[0]["club_speed_mph"] == 30.9
    assert camera.speeds == [44.1]
    assert ops.asked[-1]["ti_ball"] is None
    assert logged(tmp_path)["ti_ball_overruled"] == {"ti_ball_mph": 95.8, "ops_ball_mph": 44.09}


def test_a_ti_ball_the_speed_radar_saw_too_is_kept(tmp_path, monkeypatch):
    ops = FakeSwingOps(FULL_SWING_WITH_BALL)
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=measurement(corrected=121.0))

    measure(worker, monkeypatch)

    assert posted == [{"ball_speed_mph": 121.0}]
    assert "ti_ball_overruled" not in logged(tmp_path)


# -- hits whose speed nothing backs (round of 2026-12-19) ---------------------------


class FollowingCamera(RecordingCameraLaunch):
    """A camera that followed the ball (``camera_followed`` judges its fit)."""

    def __init__(self, *, accepted=True, vla=14.0, hits=10, frames=12, method="standard"):
        super().__init__()
        self.fit = SimpleNamespace(
            accepted=accepted,
            vla_deg=vla,
            hits=hits,
            moving_frames=frames,
            method=method,
            status="ok",
        )

    def follow_ball(self, capture, speed_mph, record, **_rig):
        return self.fit


class SilentOps(FakeSwingOps):
    """A speed radar that does not answer."""

    enabled = False

    def __init__(self):
        super().__init__(None, ClubSpeedVerdict(None, "OPS243 off: no reply"))

    def near(self, timestamp):
        return None


def test_a_hit_with_the_speed_radar_off_is_kept_as_unsure(tmp_path, monkeypatch, capsys):
    """18:07:15: the camera followed the ball, the TI's read was rejected, no OPS."""
    worker, posted = worker_for(
        tmp_path, monkeypatch, SilentOps(), camera_left=False, camera=FollowingCamera()
    )

    assert measure(worker, monkeypatch) == "shot"

    assert posted[0]["ball_speed_mph"] == 60.2
    assert posted[0]["ball_speed_source"] == "unsure"
    assert logged(tmp_path)["unsure_hit"]["basis"].startswith("the TI radar's")
    assert "speed unsure" in capsys.readouterr().out


def test_with_the_speed_radar_off_the_clip_check_is_enough(tmp_path, monkeypatch):
    """18:07:44: the camera saw the ball leave but could not follow it."""
    worker, posted = worker_for(
        tmp_path, monkeypatch, SilentOps(), camera=FollowingCamera(accepted=False)
    )

    assert measure(worker, monkeypatch) == "shot"
    assert posted[0]["ball_speed_source"] == "unsure"


@pytest.mark.parametrize(
    "fit",
    [
        {"vla": -2.7, "hits": 7, "frames": 11},
        {"hits": 11, "frames": 23},
        {"accepted": False},
        {"method": "rising"},
    ],
    ids=["into the ground", "seen in half its frames", "not followed", "last-try search"],
)
def test_a_trigger_with_no_strike_still_posts_nothing(tmp_path, monkeypatch, fit):
    worker, posted = worker_for(
        tmp_path, monkeypatch, SilentOps(), camera_left=False, camera=FollowingCamera(**fit)
    )

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []


def test_both_radars_and_a_followed_ball_make_an_ordinary_shot(tmp_path, monkeypatch):
    """17:31:15: TI 60.3, OPS 59.1, the ball followed; the clip check alone said no."""
    verdict = ClubSpeedVerdict(None, "smash", ops_ball_mph=59.1)
    worker, posted = worker_for(
        tmp_path,
        monkeypatch,
        FakeSwingOps(NO_SWING, verdict),
        camera_left=False,
        camera=FollowingCamera(),
    )

    assert measure(worker, monkeypatch) == "shot"
    assert posted[0]["ball_speed_mph"] == 60.2
    assert "ball_speed_source" not in posted[0]


def test_a_chip_the_camera_followed_is_posted_at_the_speed_radars_ball(tmp_path, monkeypatch):
    """17:48:44: the clip check missed it; the OPS read it and the camera followed it."""
    worker, posted = worker_for(
        tmp_path,
        monkeypatch,
        FakeSwingOps(CHIP),
        camera_left=False,
        camera=FollowingCamera(method="slow"),
    )

    assert measure(worker, monkeypatch) == "shot"

    assert posted[0]["ball_speed_mph"] == 29.8
    assert posted[0]["ball_speed_source"] == "ops243"


def test_a_chip_neither_camera_check_saw_is_still_not_posted(tmp_path, monkeypatch):
    worker, posted = worker_for(
        tmp_path,
        monkeypatch,
        FakeSwingOps(CHIP),
        camera_left=False,
        camera=FollowingCamera(method="slow", hits=5),
    )

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []


def test_a_chip_only_the_wide_search_followed_stays_unsure(tmp_path, monkeypatch):
    """Dec 6 22:11:43: it took a path 50 deg to the side; never sent to a simulator."""
    worker, posted = worker_for(
        tmp_path,
        monkeypatch,
        FakeSwingOps(CHIP),
        camera_left=False,
        camera=FollowingCamera(method="recovery"),
    )

    assert measure(worker, monkeypatch) == "shot"

    assert posted[0]["ball_speed_source"] == "unsure"


# the OPS's ball off a 5 yd chip: its club was under the radar's floor
SHORT = SwingEvidence(0, None, None, short_ball_mph=17.2)


@pytest.mark.parametrize("method", ["slow", "standard"])
@pytest.mark.parametrize("left", [True, False])
def test_a_short_shot_the_camera_followed_is_posted(tmp_path, monkeypatch, method, left):
    worker, posted = worker_for(
        tmp_path,
        monkeypatch,
        FakeSwingOps(SHORT),
        camera_left=left,
        camera=FollowingCamera(method=method),
    )

    assert measure(worker, monkeypatch) == "shot"

    assert posted[0]["ball_speed_mph"] == 17.2
    assert posted[0]["ball_speed_source"] == "ops243"


def test_a_short_ball_the_camera_did_not_follow_is_not_posted(tmp_path, monkeypatch):
    worker, posted = worker_for(
        tmp_path,
        monkeypatch,
        FakeSwingOps(SHORT),
        camera_left=False,
        camera=FollowingCamera(method="slow", hits=5),
    )

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []


# --- the ball's own spot watched (strike_check), and OPS dumps read at 10 ksps ---


def watched_sizes(left):
    """BallSizes whose clip check watched the resting ball's spot."""
    verdict = "left" if left else "stayed"
    check = {"left": left, "verdict": verdict, "watched": True, "note": "spot"}
    clip = SimpleNamespace(check=check)
    return SimpleNamespace(left_near=lambda _t: left, clip_near=lambda _t: clip)


def test_a_track_never_overrules_a_watched_spot_that_stayed(tmp_path, monkeypatch):
    """2026-12-19 15:28 (folder 20261212_230200) clip 11: no one hit a ball;
    the OPS read a 29.6 mph "chip" off hands near the lens, the camera's fit
    followed something for 13 frames, and it posted. The ball's own spot was
    watched and nothing left it."""
    worker, posted = worker_for(
        tmp_path,
        monkeypatch,
        FakeSwingOps(CHIP),
        camera_left=False,
        camera=FollowingCamera(method="slow"),
    )
    worker.ball_sizes = watched_sizes(False)

    assert measure(worker, monkeypatch) == "no_ball"
    assert posted == []


def test_a_watched_spot_that_emptied_posts_the_chip(tmp_path, monkeypatch):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(CHIP), camera_left=True)
    worker.ball_sizes = watched_sizes(True)

    assert measure(worker, monkeypatch) == "shot"
    assert posted[0]["ball_speed_mph"] == 29.8


FOLDED_CHIP = SwingEvidence(
    fast_readings=0,
    fastest_clear_mph=None,
    ball_mph=None,
    chip_ball_mph=33.2,
    folds_above_mph=69.5,
)


class TimingCamera(FollowingCamera):
    """A camera that followed the ball at any speed and timed it itself at ``mph``
    (``camera_speed_check``); None: it timed nothing."""

    def __init__(self, mph, **kwargs):
        super().__init__(**kwargs)
        self.mph = mph

    def time_ball(self, capture, record, **_rig):
        if self.mph is None:
            return SimpleNamespace(accepted=False, camera_speed_mph=None)
        return SimpleNamespace(accepted=True, camera_speed_mph=self.mph)


class FoldedOps(FakeSwingOps):
    """The OPS's 10 ksps read of the swing, as ``near`` gives it too."""

    def near(self, timestamp):
        return SimpleNamespace(ball_speed_mph=33.2, folds_above_mph=69.5)


def test_a_chip_read_at_10_ksps_is_posted_when_the_camera_timed_it(tmp_path, monkeypatch):
    """2026-12-23 seq 85, a gap wedge chip: the OPS sampled at 10 ksps (205 ms
    split) and read 33.2 mph off a 23.7 mph club; the TI read no ball; the
    camera's own timing of the ball was 32.7 mph."""
    worker, posted = worker_for(
        tmp_path,
        monkeypatch,
        FoldedOps(FOLDED_CHIP),
        shot=measurement(found=False),
        camera=TimingCamera(32.7),
    )

    assert measure(worker, monkeypatch) == "shot"
    assert posted[0]["ball_speed_mph"] == 33.2
    assert posted[0]["ball_speed_source"] == "ops243"
    folded = logged(tmp_path)["ops243_folded"]
    assert folded["camera_agrees"] is True and folded["camera_mph"] == 32.7


@pytest.mark.parametrize("timed", [None, 111.0, 26.0])
def test_a_10_ksps_read_the_camera_did_not_time_is_only_unsure(tmp_path, monkeypatch, timed):
    """A 111 mph shot, thinned to 10 ksps with no TI ball, went up as 36.1 mph:
    nothing but the camera's own speed tells a chip from a folded full swing (the
    camera follows a ball at a wrong slow speed in 29 of 53 fast clips). Untimed,
    or timed at another speed (26 is 22 % off 33.2), it is kept only as unsure."""
    worker, posted = worker_for(
        tmp_path,
        monkeypatch,
        FoldedOps(FOLDED_CHIP),
        shot=measurement(found=False),
        camera=TimingCamera(timed),
    )

    measure(worker, monkeypatch)

    assert all(p.get("ball_speed_source") != "ops243" for p in posted)
    assert posted and posted[0]["ball_speed_source"] == "unsure"
    assert logged(tmp_path)["ops243_folded"]["camera_agrees"] is False


def fast_ti_reject():
    shot = measurement(corrected=92.9, low=True, quality="reject")
    shot.track.rms_bins = 0.31
    return shot


def test_a_10_ksps_read_under_a_fast_ti_ball_is_not_the_balls_speed(tmp_path, monkeypatch):
    """2026-12-12 14:11 seq 10, a 9-iron: the 10 ksps dump read 21.8 mph off a
    folded swing while the TI timed 92.9 mph (at low quality); 21.8 mph was
    posted as the 9-iron's ball. The camera followed a ball at the folded speed
    too; that is no proof."""
    shot = fast_ti_reject()
    worker, posted = worker_for(
        tmp_path,
        monkeypatch,
        FoldedOps(FOLDED_CHIP),
        shot=shot,
        camera=TimingCamera(None, method="slow"),
    )

    measure(worker, monkeypatch, shot=shot)

    assert all(p.get("ball_speed_source") != "ops243" for p in posted)
    assert logged(tmp_path)["ops243_folded"]["ti_mph"] == 92.9
    # the TI's speed comes before the folded one when the camera followed both
    assert posted and posted[0]["ball_speed_mph"] == 92.9
    assert posted[0]["ball_speed_source"] == "unsure"


def test_a_strike_seen_leaving_with_only_an_unconfirmed_10_ksps_read_is_kept_unsure(
    tmp_path, monkeypatch
):
    """2026-12-23 #88, a 44 mph lob wedge, its dump thinned to 10 ksps: the
    clip check saw the ball leave, the TI read no ball and the camera neither
    timed nor followed it. It stays a strike, at the OPS's read, as unsure."""
    folded_pitch = SwingEvidence(
        fast_readings=26, fastest_clear_mph=43.9, ball_mph=43.9, folds_above_mph=69.5
    )
    worker, posted = worker_for(
        tmp_path, monkeypatch, FoldedOps(folded_pitch), shot=measurement(found=False)
    )

    assert measure(worker, monkeypatch) == "shot"
    assert posted == [{"ball_speed_mph": 43.9, "ball_speed_source": "unsure"}]
    assert "unconfirmed" in logged(tmp_path)["unsure_hit"]["basis"]


# --- the clip check's three verdicts (accuracy review of 8d9c74e / 4a11977) ---


def sizes_with(verdict, *, unclear=None, left=False, found=None):
    """BallSizes whose clip check said ``verdict``; ``unclear`` lists spots that
    went dark some other way (an "unknown" with a resting ball in it), ``found``
    is the departure search's change."""
    check = {"left": left, "verdict": verdict, "watched": True, "note": f"clip {verdict}"}
    check["found"] = found
    if unclear:
        check["unclear"] = unclear
    clip = SimpleNamespace(check=check, clip_path=None)
    answer = {"left": True, "stayed": False}.get(verdict)
    return SimpleNamespace(left_near=lambda _t: answer, clip_near=lambda _t: clip)


SLOW_CHIP_UNCLEAR = [[300, 234, "something moved beside it before"]]
SOFT_CHIP = SwingEvidence(
    fast_readings=0, fastest_clear_mph=None, ball_mph=None, chip_ball_mph=21.0
)


def test_a_chip_whose_spot_the_check_could_not_read_posts_when_the_camera_followed_it(
    tmp_path, monkeypatch
):
    """Review: an 18-24 mph chip with its clubhead in view beside the ball. The
    ring rule can't tell a club from a hand, so the check says "unknown"; the
    older rescue (the camera following the ball at the OPS chip's speed) posts it."""
    worker, posted = worker_for(
        tmp_path,
        monkeypatch,
        FakeSwingOps(SOFT_CHIP),
        shot=measurement(found=False),
        camera=FollowingCamera(method="slow"),
    )
    worker.ball_sizes = sizes_with("unknown", unclear=SLOW_CHIP_UNCLEAR)

    assert measure(worker, monkeypatch, shot=measurement(found=False)) == "shot"
    assert posted[0]["ball_speed_mph"] == 21.0
    assert posted[0]["ball_speed_source"] == "ops243"


def test_a_chip_with_a_ball_shaped_change_on_its_doubted_spot_is_kept_as_unsure(
    tmp_path, monkeypatch
):
    """The check doubts how the spot went dark, but the departure search saw a ball
    go from that very spot: more than one radar's word, so it still shows."""
    worker, posted = worker_for(
        tmp_path, monkeypatch, FakeSwingOps(SOFT_CHIP), shot=measurement(found=False)
    )
    worker.ball_sizes = sizes_with("unknown", unclear=SLOW_CHIP_UNCLEAR, found=[301.0, 236.0, 12.0])

    assert measure(worker, monkeypatch, shot=measurement(found=False)) == "shot"
    assert posted == [{"ball_speed_mph": 21.0, "ball_speed_source": "unsure"}]
    assert "could not tell" in logged(tmp_path)["unsure_hit"]["basis"]


def test_the_same_chip_with_its_ball_seen_staying_posts_nothing(tmp_path, monkeypatch):
    worker, posted = worker_for(
        tmp_path,
        monkeypatch,
        FakeSwingOps(SOFT_CHIP),
        shot=measurement(found=False),
        camera=FollowingCamera(method="slow"),
    )
    worker.ball_sizes = sizes_with("stayed")

    assert measure(worker, monkeypatch, shot=measurement(found=False)) == "no_ball"
    assert posted == []


AGREEING = ClubSpeedVerdict(
    12.0, "ok", ops_ball_mph=15.3, ti_ball_mph=15.0, smash=1.25, capture={"status": "ok"}
)


def test_a_slow_low_chip_both_radars_read_posts_though_its_spot_cleared_slowly(
    tmp_path, monkeypatch
):
    """Review: a 15 mph chip at 5 degrees took more than 4 frames to clear its
    spot and was lost with both radars agreeing. Its check is "unknown" (a
    resting ball whose spot went dark slowly), which holds nothing back."""
    shot = measurement(corrected=15.0)
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(NO_SWING, AGREEING), shot=shot)
    worker.ball_sizes = sizes_with(
        "unknown", unclear=[[300, 234, "emptied slowly"]], found=[301.0, 236.0, 12.0]
    )

    assert measure(worker, monkeypatch, shot=shot) == "shot"
    assert posted[0]["ball_speed_mph"] == 15.0
    assert posted[0].get("ball_speed_source", "radar") == "radar"


def test_a_ti_ball_the_check_could_not_read_and_nothing_saw_leave_shows_nothing(
    tmp_path, monkeypatch
):
    """Dec 19 clip 48, a ball sliding off its tee (TI 66.8 mph low, OPS 90 mph): the
    spot went dark too late to read and the departure search saw nothing leave.
    The TI's ball is held back, nothing followed it and the speed radar read another
    ball: no shot, its reading kept in the record."""
    shot = measurement(corrected=66.8, quality="low")
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(NO_SWING), shot=shot)
    worker.ball_sizes = sizes_with("unknown", unclear=[[318, 237, "not gone by the window's end"]])

    assert measure(worker, monkeypatch, shot=shot) == "no_ball"
    assert posted == []
    assert logged(tmp_path)["camera"] == "no ball left"
    assert logged(tmp_path)["unconfirmed_reading"] == {"ti_ball_mph": 66.8}


def test_a_ti_ball_is_held_back_only_when_the_resting_ball_stayed(tmp_path, monkeypatch):
    shot = measurement(corrected=104.0)
    for verdict, kept in (("stayed", False), ("left", True)):
        worker, posted = worker_for(
            tmp_path / verdict, monkeypatch, FakeSwingOps(NO_SWING), shot=shot
        )
        worker.ball_sizes = sizes_with(verdict, left=verdict == "left")

        measure(worker, monkeypatch, shot=shot)

        assert bool(posted) is kept, verdict


def test_one_radars_ball_with_no_ball_seen_in_the_clip_shows_nothing(tmp_path, monkeypatch):
    """2026-12-06 #32: a confident 146.6 mph TI line with nobody hitting. No ball at
    rest, none seen leaving and no word from the speed radar: no shot."""
    shot = measurement(corrected=104.0)
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(NO_SWING), shot=shot)
    worker.ball_sizes = sizes_with("unknown")

    assert measure(worker, monkeypatch, shot=shot) == "no_ball"
    assert posted == []
    assert logged(tmp_path)["unconfirmed_reading"] == {"ti_ball_mph": 104.0}
    assert logged(tmp_path)["status_reason_code"] == "no_ball_not_seen_leaving"


@pytest.mark.parametrize("unclear", [None, [[320, 240, "not gone by the window's end"]]])
def test_somebody_moving_by_the_monitor_shows_no_shot(tmp_path, monkeypatch, unclear):
    """2026-12-24: movement past the monitor, no ball and no swing. The TI read no
    ball, the speed radar heard a slow "chip", the camera could not tell: it came up
    as an unsure 34 mph shot."""
    moving = SwingEvidence(
        fast_readings=0, fastest_clear_mph=None, ball_mph=None, chip_ball_mph=31.0
    )
    shot = measurement(found=False)
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(moving), shot=shot)
    worker.ball_sizes = sizes_with("unknown", unclear=unclear)

    assert measure(worker, monkeypatch, shot=shot) == "no_ball"
    assert posted == []
    record = logged(tmp_path)
    assert "unsure_hit" not in record
    assert record["unconfirmed_reading"] == {"ops_ball_mph": 31.0}
    assert record["status_reason_code"] == "no_ball_not_seen_leaving"


def test_a_followed_chip_with_no_ball_at_rest_shows_nothing(tmp_path, monkeypatch):
    """2026-12-19 15:28 #10: a hand and a phone at the lens; the camera "followed" it
    at the speed radar's 29.6 mph. With no ball at rest that proves nothing."""
    shot = measurement(found=False)
    camera = FollowingCamera(method="slow")
    worker, posted = worker_for(
        tmp_path, monkeypatch, FakeSwingOps(SOFT_CHIP), shot=shot, camera=camera
    )
    worker.ball_sizes = sizes_with("unknown")

    assert measure(worker, monkeypatch, shot=shot) == "no_ball"
    assert posted == []
    assert logged(tmp_path)["unconfirmed_reading"]["held_shot_mph"] == 21.0


@pytest.mark.parametrize(("ops_ball", "result"), [(103.0, "shot"), (60.0, "no_ball")])
def test_both_radars_on_one_ball_still_show_though_the_camera_saw_none(
    tmp_path, monkeypatch, ops_ball, result
):
    """A hidden or dim ball, or a moved monitor: two radars on one ball is a strike."""
    shot = measurement(corrected=104.0, low=True, quality="low")
    shot.track.rms_bins = 0.31
    both = SwingEvidence(fast_readings=0, fastest_clear_mph=None, ball_mph=ops_ball)
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(both), shot=shot)
    worker.ball_sizes = sizes_with("unknown")

    assert measure(worker, monkeypatch, shot=shot) == result
    assert [p["ball_speed_source"] for p in posted] == (["unsure"] if result == "shot" else [])


def test_a_clip_the_camera_could_not_watch_still_keeps_one_radars_ball(tmp_path, monkeypatch):
    """A damaged clip gives the camera no word, so nothing overrules the radar."""
    shot = measurement(corrected=104.0)
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(NO_SWING), shot=shot)
    worker.ball_sizes = sizes_with("unknown")
    worker.ball_sizes.clip_near(0.0).check["watched"] = False

    assert measure(worker, monkeypatch, shot=shot) == "shot"
    assert posted == [{"ball_speed_mph": 104.0, "ball_speed_source": "unsure"}]


@pytest.mark.parametrize(
    ("heard", "result"),
    [("no_ball", "no_ball"), ("ok", "shot"), ("wrong_rate", "shot"), (None, "shot")],
)
def test_a_ti_ball_the_speed_radar_listened_to_and_did_not_hear_shows_nothing(
    tmp_path, monkeypatch, heard, result
):
    """In a picture too dark for the camera to say. Of the 192 real strikes only the
    TI read 8, and in none of those did the speed radar answer at all."""
    shot = measurement(corrected=85.0)
    ops = FakeSwingOps(NO_SWING)
    ops.near = lambda _t: (
        None if heard is None else SimpleNamespace(status=heard, ball_speed_mph=None)
    )
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=shot)
    worker.ball_sizes = sizes_with("unknown")
    worker.ball_sizes.clip_near(0.0).check["watched"] = False

    assert measure(worker, monkeypatch, shot=shot) == result
    assert [p["ball_speed_source"] for p in posted] == (["unsure"] if result == "shot" else [])


def test_a_chip_only_the_speed_radar_read_in_the_dark_still_shows(tmp_path, monkeypatch):
    """26 of the 192 real strikes, chips most of all, were read by the speed radar alone."""
    shot = measurement(found=False)
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(SOFT_CHIP), shot=shot)
    worker.ball_sizes = sizes_with("unknown")
    worker.ball_sizes.clip_near(0.0).check["watched"] = False

    assert measure(worker, monkeypatch, shot=shot) == "shot"
    assert posted == [{"ball_speed_mph": 21.0, "ball_speed_source": "unsure"}]


def test_a_ball_seen_leaving_that_one_radar_read_still_shows_unsure(tmp_path, monkeypatch):
    """2026-12-19 18:06 #8, a real 5-wood: only a weak TI line, but the camera saw
    the ball leave."""
    shot = measurement(corrected=75.6, low=True, quality="low")
    shot.track.rms_bins = 0.31
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(NO_SWING), shot=shot)
    worker.ball_sizes = sizes_with("left", left=True)

    assert measure(worker, monkeypatch, shot=shot) == "shot"
    assert posted == [{"ball_speed_mph": 75.6, "ball_speed_source": "unsure"}]


@pytest.mark.parametrize(("ops_ball", "result"), [(None, "no_ball"), (103.0, "shot")])
def test_a_change_elsewhere_with_no_resting_ball_needs_both_radars(
    tmp_path, monkeypatch, ops_ball, result
):
    """The departure search's change alone is no proof with no resting ball (it
    took a hand at the lens on 2026-12-19 15:28): both radars show it, as unsure."""
    shot = measurement(corrected=104.0)
    heard = SwingEvidence(fast_readings=0, fastest_clear_mph=None, ball_mph=ops_ball)
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(heard), shot=shot)
    worker.ball_sizes = sizes_with("unknown", found=[281.5, 372.5, 12.6])

    assert measure(worker, monkeypatch, shot=shot) == result
    if result == "shot":
        assert posted == [{"ball_speed_mph": 104.0, "ball_speed_source": "unsure"}]
        assert logged(tmp_path)["unsure_hit"]["basis"] == "the clip check saw no resting ball"
    else:
        assert posted == []


def test_a_hand_over_the_mat_beside_a_ball_that_stayed_shows_nothing(tmp_path, monkeypatch):
    """2026-12-24: a hand moved over the mat. The TI read a confident ball line, the
    speed radar none; the ball stayed, but a ball-sized change elsewhere made the
    clip check "unknown", which overrode the hold-back and showed an unsure shot."""
    shot = measurement(corrected=97.0)
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(NO_SWING), shot=shot)
    worker.ball_sizes = sizes_with("unknown", found=[560.0, 160.0, 11.0])
    worker.ball_sizes.clip_near(0.0).check["stayed_at"] = [330, 240]

    assert measure(worker, monkeypatch, shot=shot) == "no_ball"
    assert posted == []


@pytest.mark.parametrize("followed", [False, True])
def test_a_ti_ball_off_a_doubted_spot_shows_only_when_the_camera_followed_it(
    tmp_path, monkeypatch, followed
):
    """A hand sweeping the resting ball away can fool the TI alone; a ball the
    camera followed off that spot is a strike."""
    shot = measurement(corrected=97.0)
    worker, _posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(NO_SWING), shot=shot)
    worker.ball_sizes = sizes_with(
        "unknown", unclear=[[300, 234, "not empty at the end"]], found=[560.0, 160.0, 11.0]
    )
    record = {"camera_launch": {"accepted": followed, "hits": 12}}
    check = worker.ball_sizes.clip_near(0.0).check
    payload = {"ball_speed_mph": 97.0}

    unwitnessed = worker.strike_unwitnessed(
        SimpleNamespace(trigger_timestamp=0.0, sequence=3), shot, payload, check, record
    )

    assert unwitnessed is not followed


def test_an_unreadable_clip_with_no_radar_ball_posts_nothing(tmp_path, monkeypatch):
    shot = measurement(found=False)
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(NO_SWING), shot=shot)
    worker.ball_sizes = sizes_with("unknown")

    assert measure(worker, monkeypatch, shot=shot) == "no_ball"
    assert posted == []


SHOE_UNCLEAR = [[266, 233, "nothing ball-shaped left it"]]


def covered_sizes(*, found=None):
    """A clip check that saw the resting ball's spot go dark under a foot."""
    sizes = sizes_with("unknown", unclear=SHOE_UNCLEAR, found=found)
    sizes.clip_near(0.0).check["covered"] = True
    return sizes


def test_a_ti_ball_under_a_shoe_over_the_resting_ball_shows_nothing(tmp_path, monkeypatch):
    """2026-12-19 16:52 (20261219_164356 #4): people walked at the mat and a shoe
    slid over the resting ball while the TI read 101.7 mph. The clip check now says
    the ball was covered, not hit, and only one radar read anything: no shot."""
    shot = measurement(corrected=101.7)
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(NO_SWING), shot=shot)
    worker.ball_sizes = covered_sizes()

    assert measure(worker, monkeypatch, shot=shot) == "no_ball"
    assert posted == []
    assert logged(tmp_path)["unconfirmed_reading"] == {"ti_ball_mph": 101.7}


@pytest.mark.parametrize(("ops_ball", "result"), [(None, "no_ball"), (95.5, "shot")])
def test_a_covered_ball_with_a_change_elsewhere_needs_both_radars(
    tmp_path, monkeypatch, ops_ball, result
):
    """Feet walking past (Dec 19 #7, #8, #12): the departure search took a change
    far from the ball, which alone kept the TI's ball and posted it. A covered spot
    shows only when both radars read one ball, and then as unsure."""
    shot = measurement(corrected=95.0)
    heard = SwingEvidence(fast_readings=0, fastest_clear_mph=None, ball_mph=ops_ball)
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(heard), shot=shot)
    worker.ball_sizes = covered_sizes(found=[113.0, 221.0, 9.0])

    assert measure(worker, monkeypatch, shot=shot) == result
    if result == "shot":
        assert [shot["ball_speed_source"] for shot in posted] == ["unsure"]
        assert logged(tmp_path)["unsure_hit"]["code"] == "unsure_ball_covered"
    else:
        assert posted == []


def test_a_covered_ball_with_no_radar_ball_posts_nothing(tmp_path, monkeypatch):
    shot = measurement(found=False)
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(NO_SWING), shot=shot)
    worker.ball_sizes = covered_sizes()

    assert measure(worker, monkeypatch, shot=shot) == "no_ball"
    assert posted == []


@pytest.mark.parametrize(
    ("popped", "club", "ops_ball", "ti_ball", "result"),
    [
        (True, 27.0, 29.7, 62.8, "shot"),
        (True, None, 29.7, 62.8, "shot"),
        (False, 49.0, 78.3, None, "shot"),
        (False, 31.0, 78.3, None, "no_ball"),
        (False, None, 78.3, None, "no_ball"),
        (False, None, 29.7, 62.8, "no_ball"),
        # a soft chip the club hid until it rose (2026-12-19 #80)
        (True, 20.0, 23.3, None, "shot"),
        # a hand by the camera, the lamp shining through the fingers (2026-12-19 #35)
        (True, None, None, 65.5, "no_ball"),
    ],
)
def test_a_ball_the_mat_folded_over_shows_as_unsure_and_a_foot_shows_nothing(
    tmp_path, monkeypatch, popped, club, ops_ball, ti_ball, result
):
    """2026-12-24 11:16 and 11:44: the club dug in and the mat folded over the ball. A
    club too fast to be a foot, or the ball seen coming up with a ball on the speed
    radar, keeps the hit; its speed stays unsure, so no simulator gets it."""
    shot = (
        measurement(found=False)
        if ti_ball is None
        else measurement(low=True, corrected=ti_ball, quality="reject")
    )
    if shot.track is not None:
        shot.track.rms_bins = 9.0  # too ragged to post by itself
    heard = SwingEvidence(fast_readings=0, fastest_clear_mph=None, ball_mph=ops_ball)
    ops = FakeSwingOps(heard)
    monkeypatch.setattr(
        ops,
        "near",
        lambda *_a, **_k: SimpleNamespace(
            status="no_ball" if ops_ball is None else "ok",
            club_speed_mph=club,
            ball_speed_mph=ops_ball,
            folds_above_mph=None,
        ),
        raising=False,
    )
    worker, posted = worker_for(tmp_path, monkeypatch, ops, shot=shot)
    worker.ball_sizes = covered_sizes()
    if popped:
        worker.ball_sizes.clip_near(0.0).check["popped"] = True

    assert measure(worker, monkeypatch, shot=shot) == result
    assert [one["ball_speed_source"] for one in posted] == ["unsure"] * (result == "shot")
    if result == "shot":
        assert logged(tmp_path)["unsure_hit"]["code"] == "unsure_ball_covered"
    else:
        assert "unconfirmed_reading" in logged(tmp_path)


def test_the_posted_shot_carries_what_the_spots_filled(tmp_path, monkeypatch):
    camera = RecordingCameraLaunch()
    asked = []

    def fill_unread(_capture, payload, _record):
        asked.append(payload.get("ball_speed_source"))
        return dict(payload, launch_angle_horizontal=2.5, launch_angle_horizontal_source="camera")

    camera.fill_unread = fill_unread
    worker, posted = worker_for(
        tmp_path,
        monkeypatch,
        FakeSwingOps(FULL_SWING_WITH_BALL),
        shot=measurement(corrected=121.0),
        camera=camera,
    )

    assert measure(worker, monkeypatch) == "shot"
    assert asked == [None]  # once, when it is settled as a radar's shot
    assert posted[0]["launch_angle_horizontal"] == 2.5
    assert posted[0]["ball_speed_mph"] == 121.0
