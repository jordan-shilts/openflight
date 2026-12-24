"""The lines drawn over Setup's live camera picture (``GET /aim``'s ``view``)."""

from __future__ import annotations

import pytest

from openflight.camera.aim import AimReading, CameraAim, SceneShift, ball_bearing_deg
from openflight.camera.aim_view import aim_view
from openflight.camera.flight_fit import CameraGeometry, CameraModel, RestingBall
from openflight.camera.lens import Lens

SHAPE = (400, 640)
GEOMETRY = CameraGeometry(height_above_ball_m=0.02)
SEEN = SceneShift(dx_px=0, dy_px=0, match=0.9)


def aim_at(tmp_path, *, ball_line=False, target=None) -> CameraAim:
    aim = CameraAim.load(tmp_path / "aim.json")
    if ball_line:
        aim.set_ball_line(True)
    aim.target_yaw_deg = target
    return aim


def ball_at(u, v=230.0) -> RestingBall:
    return RestingBall(u=u, v=v, diameter_px=14.0, contrast=80.0)


def column_at(line, row) -> float:
    """The line's column at ``row``."""
    below = next(i for i, (_u, v) in enumerate(line) if v >= row)
    (u0, v0), (u1, v1) = line[below - 1], line[below]
    return u0 + (u1 - u0) * (row - v0) / (v1 - v0)


@pytest.mark.parametrize("u", [250.0, 320.0, 401.0])
@pytest.mark.parametrize("roll_deg", [0.0, 3.0])
def test_ball_line_runs_through_the_ball_and_the_guide_straight_ahead(tmp_path, u, roll_deg):
    geometry = CameraGeometry(height_above_ball_m=0.02, roll_deg=roll_deg)
    view = aim_view(aim_at(tmp_path, ball_line=True), None, geometry, SHAPE, ball_at(u))

    assert (view["width"], view["height"]) == (640, 400)
    assert view["ball"] == {"x": u, "y": 230.0, "diameter": 14.0}
    assert column_at(view["line"], 230.0) == pytest.approx(u, abs=0.5)
    assert column_at(view["guide"], 200.0) == pytest.approx(320.0, abs=0.5)
    # most of the picture's height, so it can be lined up by eye
    assert view["guide"][-1][1] - view["guide"][0][1] > 330


def test_the_ball_reaches_the_guide_when_it_is_straight_ahead(tmp_path):
    ball = ball_at(320.0)
    view = aim_view(aim_at(tmp_path, ball_line=True), None, GEOMETRY, SHAPE, ball)
    assert ball_bearing_deg(CameraModel(GEOMETRY, 640, 400, ball)) == pytest.approx(0.0)
    assert view["line"] == view["guide"]


def test_a_measured_lens_still_puts_the_line_on_the_ball(tmp_path):
    lens = Lens(width=640, height=400, fx=538.0, fy=538.0, cx=330.0, cy=205.0, k1=-0.3, k2=0.08)
    geometry = CameraGeometry(height_above_ball_m=0.02, lens=lens)
    view = aim_view(aim_at(tmp_path, ball_line=True), None, geometry, SHAPE, ball_at(420.0))
    assert column_at(view["line"], 230.0) == pytest.approx(420.0, abs=1.0)


def test_ball_line_without_a_ball_keeps_the_guide_to_put_it_on(tmp_path):
    view = aim_view(aim_at(tmp_path, ball_line=True), None, GEOMETRY, SHAPE, None)
    assert view["guide"] and view["line"] is None and view["ball"] is None


def test_a_turned_monitor_slides_the_straight_line_off_the_guide(tmp_path):
    # turned left: the scene, and the straight line with it, slid right
    reading = AimReading(status="moved", bump_deg=5.0, shift=SEEN)
    view = aim_view(aim_at(tmp_path, target=1.5), reading, GEOMETRY, SHAPE, None)
    moved = column_at(view["line"], 200.0) - column_at(view["guide"], 200.0)
    assert moved == pytest.approx(47.0, abs=2.0)
    assert view["ball"] is None


def test_a_scene_not_recognised_draws_no_line_where_it_is_now(tmp_path):
    lost = AimReading(status="scene_lost", target_yaw_deg=1.5, bump_deg=0.0, shift=SEEN)
    aim = aim_at(tmp_path, target=1.5)
    for reading in (lost, None):
        view = aim_view(aim, reading, GEOMETRY, SHAPE, None)
        assert view["guide"] and view["line"] is None


def test_nothing_set_draws_only_the_picture(tmp_path):
    view = aim_view(aim_at(tmp_path), AimReading(status="unset"), GEOMETRY, SHAPE, None)
    assert view == {"width": 640, "height": 400, "guide": None, "line": None, "ball": None}


def test_no_geometry_no_view(tmp_path):
    assert aim_view(aim_at(tmp_path), None, None, SHAPE, None) is None


def test_a_ball_put_down_beside_the_saved_spot_does_not_move_the_line(tmp_path):
    """Shots are measured from the line a full swing took, so Setup draws that one."""
    aim = aim_at(tmp_path, ball_line=True, target=0.0)
    aim.method = "ball_line"
    aim.ball_line_anchor = [0.0]
    reading = AimReading(status="set", target_yaw_deg=0.0, source="ball_line")
    assert aim.ball_line_anchored and reading.usable

    view = aim_view(aim, reading, GEOMETRY, SHAPE, ball_at(360.0))

    assert view["ball"]["x"] == 360.0
    assert column_at(view["line"], 230.0) == pytest.approx(320.0, abs=0.5)
