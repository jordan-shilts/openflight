"""The anchored ball line against the accuracy review (items aim 1-9, 2026-12-23).

Each test failed on 372113e + the review's aim fixes."""

from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from test_camera_aim_ball_line_anchor import FOCAL, WIDTH, anchored, frame_from, garage, swing

from openflight.camera import aim as aim_mod
from openflight.camera.aim import BALL_LINE_ANCHOR_BALLS, AimReading, CameraAim
from openflight.camera.flight_fit import CameraGeometry, CameraLaunch, RestingBall

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "hardware-test" / "camera_motion_capture.py"
)
spec = importlib.util.spec_from_file_location("camera_motion_capture_review9", SCRIPT)
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)

DISTANCE_M = 1.549


@pytest.fixture
def scene():
    return garage()


def hidden(seed: int = 0) -> np.ndarray:
    """The scene region covered (the golfer standing in view): flat, no texture."""
    rng = np.random.default_rng(seed)
    return np.full((400, WIDTH), 40.0) + rng.normal(0, 0.5, (400, WIDTH))


# --- 1. Setup's slide behind the ball takes the line again --------------------------------------


class Camera:
    def __init__(self, scene):
        self.scene, self.count, self.capture_busy = scene, 0, False

    def latest_frame(self):
        self.count += 1
        image = frame_from(self.scene, 0, seed=500 + self.count)
        return SimpleNamespace(image=image.astype(np.float32), sensor_timestamp_ns=self.count)


def setup_check(aim, scene, monkeypatch):
    """Setup's AimCheck with the teed ball's bearing set by the test."""
    where = {"bearing": 0.0}
    check = recorder.AimCheck(
        aim,
        Camera(scene),
        case_pitch=SimpleNamespace(read_tilt=lambda: (0.0, 0.0)),  # level and still
        clock=lambda: 0.0,
        still_timeout_s=1.0,
        geometry=lambda: CameraGeometry(focal_px=FOCAL, ball_distance_m=DISTANCE_M),
    )
    monkeypatch.setattr(
        recorder, "find_resting_ball", lambda image, hint=None: RestingBall(320.0, 230.0, 8.0, 1.0)
    )
    monkeypatch.setattr(recorder, "resting_ball_bearing", lambda *_a: where["bearing"])
    # the stubbed spot passes the ball checks (tested in test_setup_checks)
    monkeypatch.setattr(recorder.setup_checks, "ball_problems", lambda *_a, **_k: [])

    def look(bearing):
        where["bearing"] = bearing
        check._cached = None  # pylint: disable=protected-access
        return check.report()

    return check, look


def test_sliding_the_monitor_behind_the_ball_as_setup_asks_takes_the_line_again(
    tmp_path, scene, monkeypatch
):
    # taken with the monitor ~3 in beside the ball: the ball 2.9 deg left of the axis
    aim = anchored(tmp_path, scene, balls=(-2.9,) * BALL_LINE_ANCHOR_BALLS)
    _, look = setup_check(aim, scene, monkeypatch)
    beside = look(-2.9)
    assert beside["verdict"] == "slide"
    behind = look(0.0)  # slid behind it: the far scene does not move
    assert behind["verdict"] == "behind_ball"
    assert behind["ball_line_retake"] == "setup_slide"
    # the picture now shows the line the next shot uses: through the ball
    assert behind["lines"]["in_use_deg"] == pytest.approx(0.0)
    # and the next full swing's ball is the line (before: -2.9 for good, every shot 2.9 off)
    reading = swing(aim, scene, 0.1, seed=77)
    assert reading.target_yaw_deg == pytest.approx(0.1)
    assert reading.confidence == "high" and aim.ball_line_anchored


def test_setup_without_a_slide_never_drops_the_line(tmp_path, scene, monkeypatch):
    aim = anchored(tmp_path, scene)
    _, look = setup_check(aim, scene, monkeypatch)
    for bearing in (0.5, 0.2, 0.7):  # teed again near the spot: behind it all along
        assert look(bearing)["verdict"] == "behind_ball"
    assert aim.ball_line_anchored and aim.ball_line_retake is None
    # a slide that ends on the line in use changes nothing either
    look(3.0)
    look(0.5)
    assert aim.ball_line_anchored


# --- 2. a restart checks the saved line against the scene ---------------------------------------


def test_after_a_move_while_off_the_saved_ball_line_is_held_and_taken_again(tmp_path, scene):
    anchored(tmp_path, scene)
    again = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    assert again.ball_line_anchored
    elsewhere = garage(seed=11)  # another room
    first = swing(again, elsewhere, 4.0, full=False, seed=1)  # a chip first: its own ball
    assert first.confidence == "held"
    assert again.ball_line_retake == "restart_scene" and not again.ball_line_anchored
    taken = swing(again, elsewhere, 4.0 - 4.5, seed=2)  # before: the saved 0.5 for two swings
    assert taken.target_yaw_deg == pytest.approx(-0.5)
    assert taken.confidence == "high"


def test_after_a_restart_in_place_the_saved_line_stands(tmp_path, scene):
    anchored(tmp_path, scene)
    again = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    reading = swing(again, scene, -1.0, seed=9)  # a ball teed off the spot says nothing
    assert reading.target_yaw_deg == pytest.approx(0.5, abs=0.05)
    assert reading.confidence == "high" and again.ball_line_anchored


def test_a_hand_set_line_after_a_restart_elsewhere_is_held(tmp_path, scene):
    aim = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    aim.set_straight(frame_from(scene, 0), 1.0, "clubs")
    again = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    reading = again.read(frame_from(garage(seed=11), 0))
    assert reading.status == "scene_lost" and reading.confidence == "held"


# --- 3. swings are counted, not reads ----------------------------------------------------------


def test_one_swing_read_three_times_is_one_hidden_clip(tmp_path, scene):
    aim = anchored(tmp_path, scene)
    frame = hidden()
    readings = [aim.read(frame, swing="clip-1") for _ in range(3)]  # two follows, then measured
    assert [r.status for r in readings] == ["scene_lost"] * 3
    assert aim.lost_streak == 1
    kept = aim.ball_line_aim(readings[-1], -2.0, frame, full_swing=True, swing="clip-1")
    # before: the third read was "moved" and this one ball took the line
    assert kept.target_yaw_deg == pytest.approx(0.5, abs=0.05)
    assert aim.ball_line_anchored and len(aim.ball_line_anchor) == BALL_LINE_ANCHOR_BALLS


def test_a_swing_teaches_the_anchor_once(tmp_path, scene):
    aim = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    aim.set_ball_line(True)
    frame = frame_from(scene, 0, seed=1)
    aim.ball_line_aim(aim.read(frame, swing="a"), 0.5, frame, full_swing=True, swing="a")
    frame = frame_from(scene, 0, seed=2)
    for _ in range(3):
        aim.ball_line_aim(aim.read(frame, swing="b"), 0.9, frame, full_swing=True, swing="b")
    assert aim.ball_line_anchor == [0.5, 0.9]


def test_three_hidden_swings_still_mean_the_monitor_moved(tmp_path, scene):
    aim = anchored(tmp_path, scene)
    statuses = [aim.read(hidden(k), swing=f"clip-{k}").status for k in range(3)]
    assert statuses[-1] in ("moved", "unverified")


def test_two_hidden_swings_with_the_ball_elsewhere_take_the_line_again(tmp_path, scene):
    """Moved with the recorder running: two swings went out on the old place's
    line (main: one). One hidden swing alone still changes nothing."""
    aim = anchored(tmp_path, scene)

    def hit(k, bearing):
        frame = hidden(k)
        return aim.ball_line_aim(
            aim.read(frame, swing=f"clip-{k}"), bearing, frame, full_swing=True, swing=f"clip-{k}"
        )

    first = hit(1, -2.0)
    assert first.target_yaw_deg == pytest.approx(0.5) and first.confidence == "held"
    second = hit(2, -1.8)
    assert second.target_yaw_deg == pytest.approx(-1.8) and second.confidence == "held"


def test_two_hidden_swings_with_the_ball_on_the_line_keep_it(tmp_path, scene):
    aim = anchored(tmp_path, scene)
    for k in (1, 2):
        frame = hidden(k)
        reading = aim.ball_line_aim(
            aim.read(frame, swing=f"clip-{k}"), -0.6, frame, full_swing=True, swing=f"clip-{k}"
        )
        assert reading.target_yaw_deg == pytest.approx(0.5)


def recorder_reader(  # pylint: disable=too-many-arguments
    tmp_path, monkeypatch, accepted: bool, bearing: float, *, pitch=0.0, roll=0.0
):
    from tests.test_camera_motion_capture_camera_launch import (  # noqa: PLC0415
        _write_clip,
        reader_args,
    )

    clip, speed_mps = _write_clip(tmp_path / f"clip-{accepted}")
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=clip, ball_xy=(380.0, 232.0))
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_ball_line(True)
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), sizes, aim=aim)
    monkeypatch.setattr(recorder, "resting_ball_bearing", lambda *_a: bearing)
    fit = CameraLaunch(
        accepted=accepted, status="ok" if accepted else "edge_of_search", hla_axis_deg=0.4,
        vla_deg=12.0, impact_ms=1.0, hits=9, moving_frames=9,
    )
    monkeypatch.setattr(recorder, "finish_launch", lambda *_a, **_k: fit)
    measurement = SimpleNamespace(
        ball_speed_corrected_mph=speed_mps / 0.44704, ball_speed_mph=speed_mps / 0.44704
    )
    record: dict = {}
    reader.apply(
        SimpleNamespace(trigger_timestamp=100.2, sequence=7),
        measurement,
        None,
        {"ball_speed_mph": 100.0},
        {"tee_range_m": DISTANCE_M},
        record,
        case_pitch_deg=pitch,  # level unless the test says (setup_checks)
        case_roll_deg=roll,
    )
    return aim, record


def test_a_rejected_fit_never_takes_the_ball_line(tmp_path, monkeypatch):
    aim, record = recorder_reader(tmp_path, monkeypatch, accepted=False, bearing=1.7)
    assert not aim.ball_line_anchored and aim.method != "ball_line"
    assert record["camera_launch"]["aim_source"] == "own_ball"


def test_an_accepted_fit_takes_it(tmp_path, monkeypatch):
    aim, record = recorder_reader(tmp_path, monkeypatch, accepted=True, bearing=1.7)
    assert aim.ball_line_anchored and aim.target_yaw_deg == pytest.approx(1.7)
    assert record["camera_launch"]["aim_source"] == "ball_line"
    assert record["camera_launch"]["aim_confidence"] == "high"


# --- 5. two wrong first balls -----------------------------------------------------------------


def test_two_wrong_first_balls_are_outvoted(tmp_path, scene):
    aim = anchored(tmp_path, scene, balls=(2.5, 2.6, 0.4, 0.5, 0.6))
    assert aim.target_yaw_deg == pytest.approx(0.5, abs=0.05)


def test_two_wrong_first_balls_are_outvoted_after_a_restart(tmp_path, scene):
    anchored(tmp_path, scene, balls=(2.5, 2.6))
    again = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    for k, bearing in enumerate((0.4, 0.6, 0.5)):
        swing(again, scene, bearing, seed=30 + k)
    assert again.target_yaw_deg == pytest.approx(0.5, abs=0.05)


def test_a_full_anchor_is_not_outvoted(tmp_path, scene):
    aim = anchored(tmp_path, scene)
    for k in range(8):  # the tee spot moved 2 deg: where the target is did not
        swing(aim, scene, -1.5, seed=60 + k)
    assert aim.target_yaw_deg == pytest.approx(0.5, abs=0.05)


# --- 6. a line set by hand wins ---------------------------------------------------------------


def test_a_line_set_with_clubs_is_not_overwritten_by_the_ball(tmp_path, scene):
    aim = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    aim.set_ball_line(True)
    aim.set_straight(None, 1.2, "clubs")  # camera_aim.py, with the ball line still on
    assert aim.ball_line is False
    reading = swing(aim, scene, -0.8)
    assert aim.method == "clubs" and aim.target_yaw_deg == pytest.approx(1.2)
    assert reading.target_yaw_deg == pytest.approx(1.2)


def test_an_older_file_with_clubs_and_the_ball_line_on_keeps_the_clubs(tmp_path, scene):
    aim = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    aim.set_straight(None, 1.2, "clubs")
    data = json.loads((tmp_path / "aim.json").read_text())
    data["ball_line"] = True
    data.pop("ball_line_since")
    (tmp_path / "aim.json").write_text(json.dumps(data))
    again = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    assert swing(again, scene, -0.8).target_yaw_deg == pytest.approx(1.2)


def test_switching_the_ball_line_on_after_the_clubs_uses_it(tmp_path, scene):
    aim = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    aim.set_straight(None, 1.2, "clubs")
    aim.set_ball_line(True)
    assert swing(aim, scene, -0.8).target_yaw_deg == pytest.approx(-0.8)


# --- 8/9. damaged aim files --------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        b"\x00\xff not json",
        b"[1, 2, 3]",
        json.dumps({"target_yaw_deg": 1.0, "ball_run": 5, "reference_pending": True}).encode(),
        json.dumps({"target_yaw_deg": 1.0, "radar_pairs": 3, "reference_pending": True}).encode(),
        json.dumps({"target_yaw_deg": 1.0, "ball_line_anchor": {"a": 1}}).encode(),
    ],
)
def test_a_damaged_aim_file_is_kept_aside_and_the_aim_starts_fresh(tmp_path, text):
    path = tmp_path / "aim.json"
    path.write_bytes(text)
    aim = CameraAim.load(path)
    assert aim.target_yaw_deg is None and not aim.ball_line
    kept = list(tmp_path.glob("aim.json.damaged-*"))
    assert len(kept) == 1 and kept[0].read_bytes() == text
    aim.set_straight(None, 0.4, "clubs")  # and it works from there
    assert CameraAim.load(path).target_yaw_deg == pytest.approx(0.4)


def test_a_damaged_scene_is_kept_aside_too(tmp_path, scene):
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 0.4, "clubs")
    aim.reference_path.write_bytes(b"\x93NUMPY garbage")
    again = CameraAim.load(tmp_path / "aim.json")
    assert again.target_yaw_deg is None
    assert list(tmp_path.glob("aim.scene.npy.damaged-*"))


def test_a_missing_file_is_simply_unset(tmp_path):
    assert CameraAim.load(tmp_path / "none.json").target_yaw_deg is None
    assert not list(tmp_path.glob("*.damaged-*"))


# --- 7. Setup draws the line shots use ---------------------------------------------------------


def test_setup_reports_the_line_shots_use_not_the_line_through_the_ball(
    tmp_path, scene, monkeypatch
):
    aim = anchored(tmp_path, scene)
    check, look = setup_check(aim, scene, monkeypatch)
    body = look(-0.4)  # teed 0.9 deg left of the anchor's spot, still behind the ball
    assert body["lines"] == {"in_use_deg": pytest.approx(0.5, abs=0.05), "guide_deg": 0.0,
                             "ball_deg": -0.4}
    assert body["aimed_yaw_deg"] == body["lines"]["in_use_deg"]
    assert body["aim_source"] == "ball_line" and body["aim_confidence"] == "high"
    assert body["ball_line_anchored"] is True
    # the pieces PR 46's picture needs, from one call
    square = check.square_reading(frame_from(scene, 0, seed=3))
    assert square.reading.target_yaw_deg == pytest.approx(0.5, abs=0.05)
    assert square.bearing_deg == -0.4 and square.teed is not None
    assert square.geometry.ball_distance_m == DISTANCE_M


def test_without_the_ball_line_the_guide_is_where_the_line_was_set(tmp_path, scene):
    from openflight.camera.square_level import lines_report  # noqa: PLC0415

    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 1.0, "clubs")
    turned = AimReading(status="set", target_yaw_deg=1.8, bump_deg=0.8)
    assert lines_report(aim, turned, None) == {"in_use_deg": 1.8, "guide_deg": 1.0, "ball_deg": None}
    assert lines_report(aim, AimReading(status="moved"), None)["in_use_deg"] is None


def test_slide_deg_is_an_inch_at_the_balls_distance():
    from openflight.camera.square_level import slide_deg  # noqa: PLC0415

    assert slide_deg(DISTANCE_M) == pytest.approx(math.degrees(math.atan(0.0254 / DISTANCE_M)))
    assert aim_mod.BALL_RUN_DEG > slide_deg(DISTANCE_M)
