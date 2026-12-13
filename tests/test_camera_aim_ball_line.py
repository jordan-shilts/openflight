"""The ball line: with the monitor directly behind the ball, facing the target,
the line from the camera through the resting ball is straight, so a turn of the
monitor costs nothing and nothing has to be set where it is put down."""

from __future__ import annotations

import json
import math

import pytest

from openflight.camera import square_level
from openflight.camera.aim import BALL_LINE_MAX_DEG, CameraAim, ball_bearing_deg
from openflight.camera.flight_fit import CameraGeometry, CameraModel, RestingBall


def aim_at(tmp_path, on=True) -> CameraAim:
    aim = CameraAim.load(tmp_path / "aim.json")
    if on:
        aim.set_ball_line(True)
    return aim


def test_off_it_says_nothing(tmp_path):
    aim = aim_at(tmp_path, on=False)
    assert aim.ball_line_reading(0.5, full_swing=True) is None


def test_behind_the_ball_the_ball_is_the_straight_line(tmp_path):
    aim = aim_at(tmp_path)
    reading = aim.ball_line_reading(1.2, full_swing=True)
    assert reading.status == "set"
    assert reading.usable
    assert reading.source == "ball_line"
    assert reading.target_yaw_deg == pytest.approx(1.2)
    assert not reading.measured  # not a scene bump for "Set straight"'s placement runs


def test_the_teed_balls_scatter_is_smoothed_and_a_turn_starts_afresh(tmp_path):
    aim = aim_at(tmp_path)
    for bearing in (1.0, 1.4, 0.8):
        reading = aim.ball_line_reading(bearing, full_swing=True)
    assert reading.target_yaw_deg == pytest.approx(1.0)
    # the monitor turned ~2.5 deg: every ball moves with it
    reading = aim.ball_line_reading(-1.5, full_swing=True)
    assert reading.target_yaw_deg == pytest.approx(-1.5)


def test_a_ball_far_off_the_axis_means_the_monitor_is_not_behind_it(tmp_path):
    # garage 2026-12-12: the ball sat 20 deg right, the monitor ~21 in left of its line
    aim = aim_at(tmp_path)
    assert aim.ball_line_reading(19.9, full_swing=True) is None
    assert aim.ball_line_reading(BALL_LINE_MAX_DEG + 0.1, full_swing=True) is None
    assert aim.ball_line_run == []


def test_a_chip_uses_the_full_swings_line_not_its_own_ball(tmp_path):
    aim = aim_at(tmp_path)
    aim.ball_line_reading(0.6, full_swing=True)
    chip = aim.ball_line_reading(2.9, full_swing=False)  # chipped from elsewhere on the mat
    assert chip.target_yaw_deg == pytest.approx(0.6)
    assert aim.ball_line_run == [0.6]


def test_a_chip_before_any_full_swing_uses_its_own_ball(tmp_path):
    aim = aim_at(tmp_path)
    assert aim.ball_line_reading(0.4, full_swing=False).target_yaw_deg == pytest.approx(0.4)
    assert aim.ball_line_reading(8.0, full_swing=False) is None
    assert aim.ball_line_reading(None, full_swing=False) is None


def test_setups_live_look_changes_nothing(tmp_path):
    aim = aim_at(tmp_path)
    aim.ball_line_reading(0.6, full_swing=True)
    peek = aim.ball_line_reading(1.4, full_swing=True, learn=False)
    assert peek.target_yaw_deg == pytest.approx(1.0)
    assert aim.ball_line_run == [0.6]


def test_it_is_saved_and_turning_it_off_forgets_the_run(tmp_path):
    aim = aim_at(tmp_path)
    aim.ball_line_reading(0.6, full_swing=True)
    again = CameraAim.load(tmp_path / "aim.json")
    assert again.ball_line is True
    assert again.ball_line_run == [0.6]
    again.set_ball_line(False)
    saved = json.loads((tmp_path / "aim.json").read_text())
    assert saved["ball_line"] is False and saved["ball_line_run"] == []


def test_the_bearing_comes_from_the_balls_pixel():
    geometry = CameraGeometry(focal_px=544.0, height_above_ball_m=0.021, ball_distance_m=1.549)
    centred = CameraModel(geometry, 640, 400, RestingBall(320.0, 230.0, 8.0, 1.0))
    assert ball_bearing_deg(centred) == pytest.approx(0.0, abs=1e-9)
    right = CameraModel(geometry, 640, 400, RestingBall(374.4, 230.0, 8.0, 1.0))
    assert ball_bearing_deg(right) == pytest.approx(math.degrees(math.atan(54.4 / 544.0)), abs=0.1)


# --- Setup's report ---------------------------------------------------------------------------


def test_setup_says_behind_the_ball(tmp_path):
    aim = aim_at(tmp_path)
    reading = aim.ball_line_reading(0.2, full_swing=True, learn=False)
    body = square_level.aim_report(aim, reading, None, ball_bearing_deg=0.2, ball_distance_m=1.549)
    assert body["verdict"] == "behind_ball"
    assert body["usable"] is True
    assert body["ball_line"]["used"] is True
    assert body["ball_line"]["slide_in"] == pytest.approx(0.2, abs=0.05)


def test_setup_says_which_way_to_slide(tmp_path):
    aim = aim_at(tmp_path)
    near = square_level.aim_report(aim, None, None, ball_bearing_deg=-2.0, ball_distance_m=1.549)
    assert near["verdict"] == "slide"
    assert near["ball_line"]["used"] is True
    assert near["ball_line"]["slide_direction"] == "left"
    assert near["ball_line"]["slide_in"] == pytest.approx(2.1, abs=0.1)
    far = square_level.aim_report(aim, None, None, ball_bearing_deg=19.9, ball_distance_m=1.549)
    assert far["verdict"] == "slide"
    assert far["ball_line"]["used"] is False
    assert far["ball_line"]["slide_direction"] == "right"
    assert far["ball_line"]["slide_in"] == pytest.approx(22.0, abs=0.3)


def test_setup_without_the_ball_line_is_as_before(tmp_path):
    aim = aim_at(tmp_path, on=False)
    body = square_level.aim_report(aim, None, None, ball_bearing_deg=19.9, ball_distance_m=1.549)
    assert body["ball_line"] is None
    assert body["verdict"] == "no_camera"
    seen_no_ball = square_level.aim_report(aim_at(tmp_path / "b"), None, None)
    assert seen_no_ball["ball_line"] == {"ball_seen": False, "used": False}
    assert seen_no_ball["verdict"] == "no_camera"
