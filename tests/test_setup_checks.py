"""Setup's green needs a level, still monitor and a real ball (setup_checks).

Indoors, 2026-12-23: the monitor held in the air, 24.7 deg nose up and 5.1 deg
left side down, and Setup said "Behind the ball" because something bright in
the room was taken for the ball. Each check below refuses that green, and the
ball line never takes its anchor from such a swing.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from openflight.camera import setup_checks
from openflight.camera.aim import CameraAim
from openflight.camera.flight_fit import CameraGeometry, RestingBall
from openflight.camera.self_geometry import CalibrationFile, CameraCalibration
from tests.test_camera_aim import WIDTH, frame_from, garage

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "hardware-test" / "camera_motion_capture.py"
)
spec = importlib.util.spec_from_file_location("camera_motion_capture_setup_checks", SCRIPT)
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)

FOCAL = 544.0
DISTANCE_M = 1.549
# the saved level (calibration) and a lens 8 cm above the ball: a ball on the
# mat straight ahead sits at row ~231 with the camera ~3.9 deg nose down
SAVED_PITCH, SAVED_ROLL = -1.4, 3.2
BALL_UV = (320.0, 231.0)
HELD_IN_THE_AIR = (24.7, 5.1)


def blob(image, u, v, radius=6.5, peak=200.0, stretch=1.0):
    """A bright, ball-like spot; ``stretch`` > 1 draws a lamp leg instead, a
    thin upright streak as bright and as big."""
    yy, xx = np.mgrid[: image.shape[0], : image.shape[1]]
    if stretch != 1.0:
        radius /= np.sqrt(stretch)
    r = np.hypot(xx - u, (yy - v) / stretch)
    return image + peak * np.clip(radius + 0.5 - r, 0.0, 1.0)


class Camera:
    """The garage scene with a ball-like spot; ``drift`` px per frame when held by hand."""

    def __init__(self, scene, *, ball=BALL_UV, stretch=1.0, peak=200.0, drift=0):
        self.scene, self.ball, self.stretch, self.peak, self.drift = (
            scene, ball, stretch, peak, drift,
        )
        self.count = 0
        self.capture_busy = False

    def latest_frame(self):
        self.count += 1
        shift = (self.count % 2) * self.drift
        image = frame_from(self.scene, shift, seed=900 + self.count)
        if self.ball is not None:
            image = blob(image, self.ball[0] + shift, self.ball[1], peak=self.peak,
                         stretch=self.stretch)
        return SimpleNamespace(image=image.astype(np.float32), sensor_timestamp_ns=self.count)


class Tilt:
    """The case tilt sensor: a burst of (pitch, roll) readings."""

    samples = 15

    def __init__(self, pitch=SAVED_PITCH, roll=SAVED_ROLL, *, jitter=0.0, readings=None):
        self.pitch, self.roll, self.jitter, self.readings = pitch, roll, jitter, readings

    def burst_tilt(self, samples):
        if self.readings is not None:
            return list(self.readings)
        return [
            (self.pitch + self.jitter * (i % 2), self.roll - self.jitter * (i % 2))
            for i in range(samples)
        ]

    def read_tilt(self):
        return self.pitch, self.roll


@pytest.fixture
def scene():
    return garage()


@pytest.fixture
def calibration(tmp_path):
    path = tmp_path / "camera-geometry.json"
    CameraCalibration(
        pitch_offset_deg=2.5,  # camera ~3.9 deg nose down at the saved level
        focal_px=FOCAL,
        cx=320.0,
        cy=240.0,
        details={"tilt_reading_deg": SAVED_PITCH, "roll_reading_deg": SAVED_ROLL},
    ).save(path)
    return CalibrationFile(path)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def setup(tmp_path, camera, tilt, calibration, *, ball_line=True, clock=None):
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_ball_line(ball_line)
    check = recorder.AimCheck(
        aim,
        camera,
        case_pitch=tilt,
        calibration_file=calibration,
        geometry=lambda: CameraGeometry(focal_px=FOCAL, ball_distance_m=DISTANCE_M),
        clock=clock or Clock(),
        still_timeout_s=1.0,
    )
    return aim, check


def look(check, clock=None):
    check._cached = None  # pylint: disable=protected-access
    if clock is not None:
        clock.now += 1.0
    return check.report()


# --- the false green, and the same blob standing properly ---------------------------------------


def test_held_in_the_air_with_a_ball_like_blob_in_view_is_not_behind_the_ball(
    tmp_path, scene, calibration
):
    aim, check = setup(tmp_path, Camera(scene), Tilt(*HELD_IN_THE_AIR), calibration)
    body = check.report()
    assert body["verdict"] == "level"  # "Level the monitor", not "Behind the ball"
    assert body["setup_check"]["level"] == "tilted"
    assert body["level"]["pitch_deg"] == pytest.approx(24.7)
    assert not aim.ball_line_anchored and aim.ball_line_retake is None


def test_the_same_blob_with_the_monitor_level_and_still_is_behind_the_ball(
    tmp_path, scene, calibration
):
    _, check = setup(tmp_path, Camera(scene), Tilt(), calibration)
    body = check.report()
    assert body["verdict"] == "behind_ball"
    assert body["setup_check"] == {"level": None, "moving": False, "dark": False, "ball": []}


def test_only_the_tilt_held_off_level_turns_it_back(tmp_path, scene, calibration):
    clock = Clock()
    tilt = Tilt(SAVED_PITCH + 8.5, SAVED_ROLL)  # just past the rig's normal range
    _, check = setup(tmp_path, Camera(scene), tilt, calibration, clock=clock)
    assert check.report()["verdict"] == "level"
    tilt.pitch = SAVED_PITCH + 0.4
    assert look(check, clock)["verdict"] == "hold_still"  # it just moved 8 deg
    assert look(check, clock)["verdict"] == "behind_ball"


def test_rolled_past_the_range_is_not_level(tmp_path, scene, calibration):
    _, check = setup(tmp_path, Camera(scene), Tilt(SAVED_PITCH, SAVED_ROLL - 9.0), calibration)
    assert check.report()["verdict"] == "level"


@pytest.mark.parametrize("tilt", [None, Tilt(readings=[])], ids=["no sensor", "no reading"])
def test_an_unreadable_tilt_is_never_green(tmp_path, scene, calibration, tilt):
    _, check = setup(tmp_path, Camera(scene), tilt, calibration)
    body = check.report()
    assert body["verdict"] == "level"
    assert body["setup_check"]["level"] == "unreadable"


def test_without_a_saved_level_level_ground_is_the_reference(tmp_path, scene):
    _, check = setup(tmp_path, Camera(scene), Tilt(*HELD_IN_THE_AIR), None)
    assert check.report()["verdict"] == "level"
    _, check = setup(tmp_path, Camera(scene), Tilt(-1.0, 2.0), None)
    assert check.report()["verdict"] == "behind_ball"


def test_square_on_the_scenes_line_needs_the_monitor_level_too(tmp_path, scene, calibration):
    aim, check = setup(tmp_path, Camera(scene), Tilt(*HELD_IN_THE_AIR), calibration, ball_line=False)
    aim.set_straight(frame_from(scene, 0), 0.0, "clubs")
    assert check.report()["verdict"] == "level"
    _, check = setup(tmp_path, Camera(scene), Tilt(), calibration, ball_line=False)
    check.aim.set_straight(frame_from(scene, 0), 0.0, "clubs")
    assert check.report()["verdict"] == "square"


def test_square_on_the_scenes_line_needs_a_ball_too(tmp_path, scene, calibration):
    _, check = setup(tmp_path, Camera(scene, ball=None), Tilt(), calibration, ball_line=False)
    check.aim.set_straight(frame_from(scene, 0), 0.0, "clubs")
    assert check.report()["verdict"] == "no_ball"


# --- moving -------------------------------------------------------------------------------------


def test_a_shaking_tilt_says_hold_still(tmp_path, scene, calibration):
    _, check = setup(tmp_path, Camera(scene), Tilt(jitter=1.6), calibration)
    body = check.report()
    assert body["verdict"] == "hold_still"
    assert body["setup_check"]["moving"] is True


def test_the_tilt_changing_between_readings_says_hold_still(tmp_path, scene, calibration):
    clock = Clock()
    tilt = Tilt()
    _, check = setup(tmp_path, Camera(scene), tilt, calibration, clock=clock)
    assert check.report()["verdict"] == "behind_ball"
    tilt.roll += 1.5
    assert look(check, clock)["verdict"] == "hold_still"
    assert look(check, clock)["verdict"] == "behind_ball"  # still again


def test_the_scene_sliding_between_frames_says_hold_still(tmp_path, scene, calibration):
    edges = scene.copy()
    edges[:, ::12] += 120.0  # shelves and door frames: what a moving monitor sees slide
    _, check = setup(tmp_path, Camera(edges, drift=5), Tilt(), calibration)
    body = check.report()
    assert body["still"]["moving"] > setup_checks.STEADY_SCENE_MOVING
    assert body["verdict"] == "hold_still"


def test_the_ball_jumping_between_readings_says_hold_still(tmp_path, scene, calibration):
    clock = Clock()
    camera = Camera(scene)
    _, check = setup(tmp_path, camera, Tilt(), calibration, clock=clock)
    assert check.report()["verdict"] == "behind_ball"
    camera.ball = (BALL_UV[0] + 5.0, BALL_UV[1])
    assert look(check, clock)["verdict"] == "hold_still"


# --- no ball ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "camera_kwargs",
    [
        {"ball": None},  # nothing on the mat
        {"stretch": 4.0},  # a lamp leg's streak
        {"peak": 15.0},  # a faint spot: the mat's texture
    ],
    ids=["empty mat", "streak", "faint"],
)
def test_a_spot_that_is_not_a_ball_says_no_ball_seen(tmp_path, scene, calibration, camera_kwargs):
    aim, check = setup(tmp_path, Camera(scene, **camera_kwargs), Tilt(), calibration)
    body = check.report()
    assert body["verdict"] == "no_ball"
    assert body["setup_check"]["ball"]
    assert not aim.ball_line_anchored


def test_a_spot_off_the_mat_plane_is_not_the_ball(tmp_path, scene, calibration):
    # ball-sized and bright, but 60 rows up: the lens would be ~70 cm above it
    _, check = setup(tmp_path, Camera(scene, ball=(320.0, 171.0)), Tilt(), calibration)
    image = frame_from(scene, 0)
    image = blob(image, 320.0, 171.0)
    spot = RestingBall(320.0, 171.0, 12.0, 200.0)
    problems = setup_checks.ball_problems(
        image,
        spot,
        CameraGeometry(focal_px=FOCAL, ball_distance_m=DISTANCE_M),
        calibration=calibration.get(),
        pitch_deg=SAVED_PITCH,
        roll_deg=SAVED_ROLL,
    )
    assert problems == ["plane"]


def test_ball_checks_judge_size_for_the_distance(scene):
    image = blob(frame_from(scene, 0), *BALL_UV)
    near = CameraGeometry(focal_px=FOCAL, ball_distance_m=DISTANCE_M)
    far = CameraGeometry(focal_px=FOCAL, ball_distance_m=4.0 * DISTANCE_M)
    spot = RestingBall(*BALL_UV, 12.0, 200.0)
    assert setup_checks.ball_problems(image, spot, near) == []
    assert "size" in setup_checks.ball_problems(image, spot, far)  # four times too big there
    assert setup_checks.ball_problems(image, None, near) == ["none"]


# --- the ball line's anchor ---------------------------------------------------------------------


def test_a_swing_held_off_level_never_anchors_the_ball_line(tmp_path, monkeypatch):
    from tests.test_camera_aim_review9 import recorder_reader  # noqa: PLC0415

    aim, record = recorder_reader(
        tmp_path, monkeypatch, accepted=True, bearing=1.7, pitch=24.7, roll=5.1
    )
    assert not aim.ball_line_anchored
    assert record["ball_line_refused"] == {"level": "tilted", "ball": []}
    # the shot is still measured, with its own ball
    assert record["camera_launch"]["aim_source"] == "own_ball"


def test_a_swing_with_no_tilt_reading_never_anchors_the_ball_line(tmp_path, monkeypatch):
    from tests.test_camera_aim_review9 import recorder_reader  # noqa: PLC0415

    aim, record = recorder_reader(
        tmp_path, monkeypatch, accepted=True, bearing=1.7, pitch=None, roll=None
    )
    assert not aim.ball_line_anchored
    assert record["ball_line_refused"]["level"] == "unreadable"


def test_gate_order_and_reasons():
    assert setup_checks.gate("tilted", True, ["none"])[0] == "level"
    assert setup_checks.gate(None, True, ["none"])[0] == "hold_still"
    assert setup_checks.gate(None, False, ["size"])[0] == "no_ball"
    assert setup_checks.gate(None, False, ["none"], dark=True)[0] == "too_dark"
    assert setup_checks.gate(None, True, ["none"], dark=True)[0] == "hold_still"
    assert setup_checks.gate(None, False, None) == (
        None, {"level": None, "moving": False, "dark": False, "ball": []},
    )
    assert WIDTH == 640


# --- the second false green: level, still, and nothing to see ----------------------------------

# 0.9 deg nose down and 0.3 deg roll from level ground (no calibration on that rig)
NEARLY_LEVEL = (-0.9, 0.3)


class Picture:
    """A fixed picture with a little sensor noise per frame."""

    def __init__(self, image):
        self.image, self.count, self.capture_busy = image, 0, False

    def latest_frame(self):
        self.count += 1
        rng = np.random.default_rng(700 + self.count)
        frame = self.image + rng.normal(0, 1.0, self.image.shape)
        return SimpleNamespace(image=np.clip(frame, 0, 255).astype(np.float32),
                               sensor_timestamp_ns=self.count)


def floor_by_a_wall(seed: int = 5) -> np.ndarray:
    """Wood floor boards below a textured wall: bright enough, grain and seams, no ball."""
    from scipy import ndimage  # noqa: PLC0415

    rng = np.random.default_rng(seed)
    height, width = 400, WIDTH
    wall = ndimage.gaussian_filter(rng.normal(0, 1, (height, width)), 2) * 25 + 120
    yy, xx = np.mgrid[:height, :width]
    grain = 12 * np.sin(xx / 3.0 + 4 * np.sin(yy / 40.0)) + rng.normal(0, 3, (height, width))
    floor = 85 + grain
    floor[:, ::45] -= 30  # the seams between boards
    image = np.where(yy < 170, wall, floor)
    return np.clip(image, 0, 255)


@pytest.mark.parametrize("ball_line", [True, False], ids=["ball line", "scene line"])
def test_a_near_black_picture_with_no_ball_is_too_dark(tmp_path, ball_line):
    black = np.full((400, WIDTH), 3.0)
    black[60:90, 500:540] = 9.0  # a faint reflection off the wall: nothing a ball could be
    aim, check = setup(tmp_path, Picture(black), Tilt(*NEARLY_LEVEL), None, ball_line=ball_line)
    if not ball_line:
        aim.set_straight(frame_from(garage(), 0), 0.0, "clubs")  # set in the light earlier
    body = check.report()
    assert body["verdict"] == "too_dark"
    assert body["setup_check"]["dark"] is True
    assert body["setup_check"]["level"] is None and body["setup_check"]["moving"] is False
    assert setup_checks.too_dark(black)


@pytest.mark.parametrize("ball_line", [True, False], ids=["ball line", "scene line"])
def test_a_level_monitor_seeing_floor_and_wall_but_no_ball_says_no_ball_seen(tmp_path, ball_line):
    scene = floor_by_a_wall()
    aim, check = setup(tmp_path, Picture(scene), Tilt(*NEARLY_LEVEL), None, ball_line=ball_line)
    if not ball_line:
        aim.set_straight(scene, 0.0, "clubs")  # the scene's line: square, but no ball
    body = check.report()
    assert body["verdict"] == "no_ball"
    assert body["setup_check"]["dark"] is False
    assert body["setup_check"]["ball"]
    assert not setup_checks.too_dark(scene)
    assert not aim.ball_line_anchored


def test_a_dim_garage_with_a_lit_ball_is_not_too_dark(scene):
    # the saved garage stills: medians 6-27 counts, the ball 84-241
    dim = blob(frame_from(scene, 0) * 0.3, *BALL_UV, peak=150.0)
    assert not setup_checks.too_dark(dim)
