"""The camera measures its own height above the ball (openflight.camera.self_geometry).

Scenes are ray-cast in tests/camera_scene.py: exact sphere silhouettes,
Lambertian shading, turf, grass over the bottom of each ball, blur and noise.
"""

from __future__ import annotations

import json
import math
import os

import numpy as np
import pytest

from openflight.camera import self_geometry as sg
from openflight.camera.flight_fit import CameraGeometry, CameraModel, RestingBall
from tests.camera_scene import (
    BALL_RADIUS_M,
    FOCAL_PX,
    HEIGHT,
    WIDTH,
    SceneBall,
    render,
)

PIN = sg.Pinhole(FOCAL_PX, WIDTH / 2, HEIGHT / 2)
# The calibration's still is the mean of 240 frames: the sensor noise is small
# and what is left is the turf and grass, which do not average out.
STILL = 0.3
HIT = SceneBall(0.0, 1.549)
NEAR = SceneBall(-0.25, 0.95)
CLOSE = SceneBall(-0.12, 0.6)  # the recommended second ball: 2 ft from the monitor
FAR = SceneBall(0.35, 2.4)


def true_radius(ball: SceneBall, height_m: float) -> float:
    rng = math.sqrt(ball.lateral_m**2 + ball.distance_m**2 + (height_m + ball.drop_m) ** 2)
    return FOCAL_PX * math.tan(math.asin(BALL_RADIUS_M / rng))


def ground(ball: SceneBall) -> float:
    return math.hypot(ball.distance_m, ball.lateral_m)


# --- finding the ball ------------------------------------------------------------------


@pytest.mark.parametrize(
    "ball, height_m, pitch",
    [
        (HIT, 0.06, 0.5),
        (HIT, 0.03, -1.0),
        (NEAR, 0.09, 2.5),  # 16 deg off the axis: an ellipse, not a circle
        (FAR, 0.06, 0.5),  # under 10 px across
        (SceneBall(0.05, 0.6), 0.06, 0.5),  # 35 px across: needs the wider window
    ],
)
def test_fit_ball_places_the_ball_to_a_tenth_of_a_pixel(ball, height_m, pitch):
    image, truths = render([ball], height_m=height_m, pitch_down_deg=pitch, seed=5)
    (u, v) = truths[0]
    fit = sg.fit_ball(image, u + 1.2, v - 0.8, pinhole=PIN)
    assert fit is not None
    assert fit.u == pytest.approx(u, abs=0.1)
    assert fit.v == pytest.approx(v, abs=0.15)
    assert fit.radius_px == pytest.approx(true_radius(ball, height_m), abs=0.15)
    assert 0 < fit.sigma_v < 0.2


def test_fit_ball_keeps_its_place_under_harsh_overhead_light():
    # Lit from above with little fill: the ball's lower half is near the turf's
    # brightness, which can pass for a smaller ball sitting higher.
    image, truths = render(
        [HIT, NEAR], height_m=0.06, pitch_down_deg=0.5, seed=8, ambient=70.0, lamp_level=140.0
    )
    for (u, v), ball in zip(truths, (HIT, NEAR)):
        fit = sg.fit_ball(image, u, v - 1.0, pinhole=PIN)
        assert fit.v == pytest.approx(v, abs=0.3)
        assert fit.radius_px == pytest.approx(true_radius(ball, 0.06), abs=0.3)


def test_fit_ball_finds_nothing_in_plain_turf():
    rng = np.random.default_rng(0)
    turf = 55.0 + rng.normal(0.0, 3.0, (HEIGHT, WIDTH))
    assert sg.fit_ball(turf, 300.0, 250.0, pinhole=PIN) is None or (
        sg.find_balls(turf, pinhole=PIN) == []
    )
    assert sg.find_balls(turf, pinhole=PIN) == []


def test_fit_ball_at_the_frame_corner_gives_up_quietly():
    image = np.full((HEIGHT, WIDTH), 55.0)
    assert sg.fit_ball(image, 1.0, 1.0, pinhole=PIN) is None


def test_find_balls_returns_each_ball_once_nearest_first():
    image, truths = render([HIT, NEAR, FAR], height_m=0.06, pitch_down_deg=0.5, seed=3)
    found = sg.find_balls(image, pinhole=PIN)
    assert len(found) == 3
    assert [round(f.radius_px) for f in found] == sorted(
        (round(f.radius_px) for f in found), reverse=True
    )
    for fit, (u, v) in zip(found, [truths[1], truths[0], truths[2]]):
        assert math.hypot(fit.u - u, fit.v - v) < 0.3


def test_find_balls_ignores_a_club_shaft_and_the_top_of_the_frame():
    image, truths = render([HIT], height_m=0.06, pitch_down_deg=0.5, seed=4)
    image[300:303, 60:260] = 200.0  # a shaft lying on the mat
    image[40:52, 500:512] = 220.0  # a bright square up in the net area
    found = sg.find_balls(image, pinhole=PIN)
    assert len(found) == 1
    assert math.hypot(found[0].u - truths[0][0], found[0].v - truths[0][1]) < 0.3


# --- the plane solve --------------------------------------------------------------------


@pytest.mark.parametrize("height_m", [0.03, 0.06, 0.09])
@pytest.mark.parametrize("pitch", [-1.0, 0.5, 2.5])
def test_two_balls_fix_the_lens_height_and_pitch(height_m, pitch):
    layout = [HIT, CLOSE]
    image, truths = render(layout, height_m=height_m, pitch_down_deg=pitch, seed=21, noise=STILL)
    fits = [sg.fit_ball(image, u, v, pinhole=PIN) for u, v in truths]
    plane = sg.solve_plane(
        fits,
        reference_index=0,
        reference_distance_m=ground(HIT),
        focal_px=FOCAL_PX,
        cx=PIN.cx,
        cy=PIN.cy,
    )
    assert plane.height_m == pytest.approx(height_m, abs=0.002)
    assert plane.pitch_down_deg == pytest.approx(pitch, abs=0.06)
    assert plane.distances_m[1] == pytest.approx(CLOSE.distance_m, rel=0.02)
    # The reported uncertainty allows for real-world size errors (a ball lit
    # from behind), so it is wider than these clean scenes need.
    assert abs(plane.pitch_down_deg - pitch) < 2 * plane.sigma_pitch_deg
    assert plane.sigma_pitch_deg < 0.13


def test_the_nearer_the_second_ball_the_tighter_the_pitch():
    sigmas = []
    for second in (NEAR, CLOSE):
        image, truths = render(
            [HIT, second], height_m=0.06, pitch_down_deg=0.5, seed=7, noise=STILL
        )
        fits = [sg.fit_ball(image, u, v, pinhole=PIN) for u, v in truths]
        sigmas.append(
            sg.solve_plane(
                fits,
                reference_index=0,
                reference_distance_m=ground(HIT),
                focal_px=FOCAL_PX,
                cx=PIN.cx,
                cy=PIN.cy,
            ).sigma_pitch_deg
        )
    assert sigmas[1] < 0.7 * sigmas[0]


def test_a_wrong_reference_distance_scales_the_height_not_the_pitch():
    image, truths = render([HIT, CLOSE], height_m=0.05, pitch_down_deg=0.7, seed=13, noise=STILL)
    fits = [sg.fit_ball(image, u, v, pinhole=PIN) for u, v in truths]
    solve = dict(reference_index=0, focal_px=FOCAL_PX, cx=PIN.cx, cy=PIN.cy)
    right = sg.solve_plane(fits, reference_distance_m=ground(HIT), **solve)
    off = sg.solve_plane(fits, reference_distance_m=ground(HIT) * 1.05, **solve)
    assert off.height_m == pytest.approx(right.height_m * 1.05, rel=0.01)
    assert off.pitch_down_deg == pytest.approx(right.pitch_down_deg, abs=0.01)


def test_three_balls_also_check_each_other():
    image, truths = render(
        [HIT, CLOSE, FAR], height_m=0.045, pitch_down_deg=1.2, seed=9, noise=STILL
    )
    fits = [sg.fit_ball(image, u, v, pinhole=PIN) for u, v in truths]
    plane = sg.solve_plane(
        fits,
        reference_index=0,
        reference_distance_m=ground(HIT),
        focal_px=FOCAL_PX,
        cx=PIN.cx,
        cy=PIN.cy,
    )
    assert plane.height_m == pytest.approx(0.045, abs=0.002)
    assert plane.pitch_down_deg == pytest.approx(1.2, abs=0.06)
    assert plane.residual_px < 0.3
    assert plane.sigma_pitch_deg < 0.08


def test_a_ball_on_the_floor_beside_the_mat():
    floor_ball = SceneBall(-0.2, 0.9, drop_m=0.030)
    image, truths = render(
        [HIT, floor_ball], height_m=0.05, pitch_down_deg=0.8, seed=2, noise=STILL
    )
    fits = [sg.fit_ball(image, u, v, pinhole=PIN) for u, v in truths]
    solve = dict(
        reference_index=0,
        reference_distance_m=ground(HIT),
        focal_px=FOCAL_PX,
        cx=PIN.cx,
        cy=PIN.cy,
    )
    plane = sg.solve_plane(fits, drops_m=[0.0, 0.030], **solve)
    assert plane.height_m == pytest.approx(0.05, abs=0.002)
    assert plane.pitch_down_deg == pytest.approx(0.8, abs=0.06)
    # Left out, the 30 mm step reads as a much lower lens.
    wrong = sg.solve_plane(fits, **solve)
    assert abs(wrong.height_m - 0.05) > 0.01


def test_plane_solve_refuses_what_cannot_fix_the_geometry():
    one = sg.BallFit(320.0, 230.0, 7.4, 100.0, 2.0, 0.02, 0.02, 0.02)
    twin = sg.BallFit(200.0, 232.0, 7.5, 100.0, 2.0, 0.02, 0.02, 0.02)
    kwargs = dict(reference_distance_m=1.549, focal_px=FOCAL_PX, cx=PIN.cx, cy=PIN.cy)
    with pytest.raises(ValueError, match="two or more"):
        sg.solve_plane([one], reference_index=0, **kwargs)
    with pytest.raises(ValueError, match="same distance"):
        sg.solve_plane([one, twin], reference_index=0, **kwargs)
    near = sg.BallFit(200.0, 260.0, 12.0, 100.0, 2.0, 0.02, 0.02, 0.02)
    with pytest.raises(ValueError, match="reference_index"):
        sg.solve_plane([one, near], reference_index=2, **kwargs)
    with pytest.raises(ValueError, match="one value per ball"):
        sg.solve_plane([one, near], reference_index=0, drops_m=[0.0], **kwargs)


def test_ball_sets_taken_after_moving_the_balls_combine():
    planes = []
    for seed, near in enumerate([NEAR, SceneBall(0.2, 1.0), SceneBall(-0.1, 0.85)]):
        image, truths = render(
            [HIT, near], height_m=0.05, pitch_down_deg=0.6, seed=40 + seed, noise=STILL
        )
        fits = [sg.fit_ball(image, u, v, pinhole=PIN) for u, v in truths]
        planes.append(
            sg.solve_plane(
                fits,
                reference_index=0,
                reference_distance_m=ground(HIT),
                focal_px=FOCAL_PX,
                cx=PIN.cx,
                cy=PIN.cy,
            )
        )
    combined = sg.combine_planes(planes)
    assert combined.height_m == pytest.approx(0.05, abs=0.0015)
    assert combined.pitch_down_deg == pytest.approx(0.6, abs=0.045)
    assert combined.sigma_pitch_deg < min(p.sigma_pitch_deg for p in planes)
    assert sg.combine_planes(planes[:1]) is planes[0]
    with pytest.raises(ValueError):
        sg.combine_planes([])


def test_forward_distance_takes_the_side_offset_out():
    assert sg.forward_distance(1.5, 0.05, 0.0, FOCAL_PX, 0.01) == pytest.approx(1.5)
    pitch = math.radians(1.0)
    d = float(sg.forward_distance(1.0, 0.06, -140.0, FOCAL_PX, pitch))
    depth = d * math.cos(pitch) + 0.06 * math.sin(pitch)
    x = -140.0 / FOCAL_PX * depth
    assert math.hypot(d, x) == pytest.approx(1.0, abs=1e-9)


# --- the tilt zero and the calibration -------------------------------------------------


def test_tilt_reversal_splits_the_sensor_offset_from_the_floor_slope():
    zero = sg.tilt_zero_by_reversal(facing_target_deg=-1.6, turned_around_deg=-3.0)
    assert zero.offset_deg == pytest.approx(-2.3)
    assert zero.slope_up_deg == pytest.approx(0.7)
    level = sg.tilt_zero_from_level(level_deg=-2.3, facing_target_deg=-1.6)
    assert level.offset_deg == pytest.approx(-2.3)
    assert level.slope_up_deg == pytest.approx(0.7)


def _scene_calibration(height_m=0.04, pitch_floor=0.9, slope_up=0.7, sensor_offset=-2.3, seed=6):
    """Calibrate on a scene whose truth is known; return (calibration, truth)."""
    image, truths = render(
        [HIT, NEAR], height_m=height_m, pitch_down_deg=pitch_floor, seed=seed, noise=STILL
    )
    fits = [sg.fit_ball(image, u, v, pinhole=PIN) for u, v in truths]
    plane = sg.solve_plane(
        fits,
        reference_index=0,
        reference_distance_m=ground(HIT),
        focal_px=FOCAL_PX,
        cx=PIN.cx,
        cy=PIN.cy,
    )
    facing = sensor_offset + slope_up  # the case sits on the same sloped floor
    zero = sg.tilt_zero_by_reversal(facing, sensor_offset - slope_up)
    calibration = sg.calibrate(plane, facing, zero, focal_px=FOCAL_PX, cx=PIN.cx, cy=PIN.cy)
    truth = {"pitch_down_gravity": pitch_floor - slope_up, "facing": facing}
    return calibration, truth


def test_calibration_gives_the_camera_pitch_against_gravity():
    calibration, truth = _scene_calibration()
    assert calibration.camera_pitch_down_deg(truth["facing"]) == pytest.approx(
        truth["pitch_down_gravity"], abs=0.06
    )
    # Tipped back 1.5 deg (a stone under the front feet): the camera looks 1.5 deg higher.
    assert calibration.camera_pitch_down_deg(truth["facing"] + 1.5) == pytest.approx(
        truth["pitch_down_gravity"] - 1.5, abs=0.06
    )
    assert calibration.tilt_offset_deg == pytest.approx(-2.3)


@pytest.mark.parametrize("ball_height_change_m", [0.0, 0.02, -0.015])
def test_each_swing_measures_the_height_and_model_reproduces_the_pitch(ball_height_change_m):
    """On a tee (ball higher) or a dip (lower), the height follows the ball;
    CameraModel then has exactly the camera pitch the tilt sensor says."""
    calibration, truth = _scene_calibration()
    tilt = truth["facing"] + 0.8  # the case sits a little differently today
    pitch_down = truth["pitch_down_gravity"] - 0.8
    lens_above_ball = 0.06 - ball_height_change_m
    ball = SceneBall(0.08, 1.7)
    image, truths = render(
        [ball], height_m=lens_above_ball, pitch_down_deg=pitch_down, seed=12
    )  # gravity frame here: level ground under the ball
    fit = sg.fit_ball(image, *truths[0], pinhole=PIN)
    auto = sg.auto_height(fit.u, fit.v, ground(ball), tilt, calibration)
    assert auto.height_m == pytest.approx(lens_above_ball, abs=0.003)
    assert auto.distance_m == pytest.approx(ball.distance_m, abs=0.002)
    geometry = CameraGeometry(
        focal_px=FOCAL_PX, height_above_ball_m=auto.height_m, ball_distance_m=auto.distance_m
    )
    model = CameraModel(geometry, WIDTH, HEIGHT, RestingBall(fit.u, fit.v, 2 * fit.radius_px, 50))
    assert -math.degrees(model.pitch) == pytest.approx(auto.camera_pitch_down_deg, abs=1e-6)
    assert -math.degrees(model.pitch) == pytest.approx(pitch_down, abs=0.07)


def test_auto_height_refuses_impossible_setups():
    calibration = sg.CameraCalibration(pitch_offset_deg=-1.0, focal_px=FOCAL_PX, cx=320, cy=200)
    with pytest.raises(ValueError, match="outside"):
        sg.auto_height(320.0, 395.0, 3.0, -20.0, calibration)  # lens far above
    with pytest.raises(ValueError, match="pitch"):
        sg.auto_height(320.0, 230.0, 1.5, 40.0, calibration)
    with pytest.raises(ValueError, match="distance"):
        sg.auto_height(320.0, 230.0, 0.0, -2.0, calibration)
    with pytest.raises(ValueError, match="tilt"):
        sg.auto_height(320.0, 230.0, 1.5, float("nan"), calibration)


def test_calibration_saves_loads_and_reloads_when_the_file_changes(tmp_path):
    path = tmp_path / "geometry.json"
    file = sg.CalibrationFile(path)
    assert file.get() is None
    first = sg.CameraCalibration(pitch_offset_deg=-1.4, focal_px=535.0, cx=320.0, cy=200.0)
    first.save(path)
    assert file.get() == first
    second = sg.CameraCalibration(pitch_offset_deg=-0.9, focal_px=535.0, cx=320.0, cy=200.0)
    second.save(path)
    os.utime(path, ns=(1, 2))  # a new stamp even within the clock's resolution
    assert file.get() == second
    path.write_text("not json")
    assert file.get() is None
    path.write_text(json.dumps({"format": 99, "pitch_offset_deg": 1.0}))
    assert sg.CameraCalibration.load(path) is None
    path.write_text(json.dumps([1, 2]))
    assert sg.CameraCalibration.load(path) is None
    path.write_text(json.dumps({"format": sg.FORMAT_VERSION, "focal_px": 535.0}))
    assert sg.CameraCalibration.load(path) is None
    path.write_text(
        json.dumps(
            {
                "format": sg.FORMAT_VERSION,
                "pitch_offset_deg": "x",
                "focal_px": 535,
                "cx": 1,
                "cy": 1,
            }
        )
    )
    assert sg.CameraCalibration.load(path) is None
    path.unlink()
    assert file.get() is None


# --- the lean across (roll) ---------------------------------------------------------------


def _sample(x, y, z):
    from openflight.inclinometer.models import AccelerationSample  # noqa: PLC0415

    norm = math.sqrt(x * x + y * y + z * z)
    return AccelerationSample(0.0, x / norm, y / norm, z / norm)


def test_roll_reads_positive_with_the_left_side_down_however_the_board_sits():
    from openflight.inclinometer.service import pitch_degrees, roll_degrees  # noqa: PLC0415

    lean = math.radians(2.0)
    # Board z up, x forward (the case's --pitch-axis x): y points left. Left side
    # down: the left axis dips, so it reads below zero.
    up = _sample(0.0, -math.sin(lean), math.cos(lean))
    assert roll_degrees(up, "x") == pytest.approx(2.0)
    assert pitch_degrees(up, "x") == pytest.approx(0.0, abs=1e-9)
    # The same lean with the board upside down: y now points right.
    upside_down = _sample(0.0, math.sin(lean), -math.cos(lean))
    assert roll_degrees(upside_down, "x") == pytest.approx(2.0)
    # Forward along y (z up): x points right.
    y_forward = _sample(math.sin(lean), 0.0, math.cos(lean))
    assert roll_degrees(y_forward, "y") == pytest.approx(2.0)
    # Board mounted backwards: left and right swap with forward.
    assert roll_degrees(up, "x", reverse=True) == pytest.approx(-2.0)
    # Pitch alone is not roll.
    back = _sample(math.sin(math.radians(3.0)), 0.0, math.cos(math.radians(3.0)))
    assert roll_degrees(back, "x") == pytest.approx(0.0, abs=1e-9)
    with pytest.raises(ValueError):
        roll_degrees(up, "z")


SIDE_BY_SIDE = [HIT, SceneBall(-0.18, 0.6), SceneBall(0.18, 0.6)]


@pytest.mark.parametrize("roll", [0.0, 1.5, -2.0])
def test_two_balls_side_by_side_fix_the_camera_roll(roll):
    image, truths = render(
        SIDE_BY_SIDE, height_m=0.05, pitch_down_deg=0.6, roll_deg=roll, seed=5, noise=STILL
    )
    fits = [sg.fit_ball(image, u, v, pinhole=PIN) for u, v in truths]
    plane = sg.solve_plane(
        fits,
        reference_index=0,
        reference_distance_m=ground(HIT),
        focal_px=FOCAL_PX,
        cx=PIN.cx,
        cy=PIN.cy,
    )
    assert plane.roll_deg == pytest.approx(roll, abs=0.1)
    assert plane.sigma_roll_deg < 0.2
    assert plane.pitch_down_deg == pytest.approx(0.6, abs=0.06)
    assert plane.height_m == pytest.approx(0.05, abs=0.002)


def test_balls_in_a_line_leave_the_roll_as_given():
    # Different distances, not side by side: the roll would blur the pitch.
    image, truths = render(
        [HIT, CLOSE, FAR], height_m=0.05, pitch_down_deg=0.6, seed=5, noise=STILL
    )
    fits = [sg.fit_ball(image, u, v, pinhole=PIN) for u, v in truths]
    plane = sg.solve_plane(
        fits,
        reference_index=0,
        reference_distance_m=ground(HIT),
        focal_px=FOCAL_PX,
        cx=PIN.cx,
        cy=PIN.cy,
    )
    assert plane.roll_deg is None
    with pytest.raises(ValueError, match="three or more"):
        sg.solve_plane(
            fits[:2],
            reference_index=0,
            reference_distance_m=ground(HIT),
            focal_px=FOCAL_PX,
            cx=PIN.cx,
            cy=PIN.cy,
            solve_roll=True,
        )


def test_reversal_also_splits_the_roll_offset_from_the_floor_lean():
    zero = sg.tilt_zero_by_reversal(-1.6, -3.0, facing_roll_deg=0.9, turned_roll_deg=-0.5)
    assert zero.roll_offset_deg == pytest.approx(0.2)
    assert zero.side_slope_deg == pytest.approx(0.7)
    assert sg.tilt_zero_by_reversal(-1.6, -3.0).side_slope_deg is None
    level = sg.tilt_zero_from_level(-2.3, -1.6, level_roll_deg=0.2, facing_roll_deg=0.9)
    assert level.side_slope_deg == pytest.approx(0.7)


def test_each_swing_follows_the_case_lean_across():
    """Calibrated on a floor leaning 0.7 deg with the camera 0.4 deg off in the
    case; on the course the case leans 2 deg: the camera leans 2.4 deg."""
    in_case, side_slope, sensor_roll_zero = 0.4, 0.7, 0.2
    image, truths = render(
        SIDE_BY_SIDE, height_m=0.05, pitch_down_deg=0.6, roll_deg=in_case, seed=9, noise=STILL
    )
    fits = [sg.fit_ball(image, u, v, pinhole=PIN) for u, v in truths]
    plane = sg.solve_plane(
        fits,
        reference_index=0,
        reference_distance_m=ground(HIT),
        focal_px=FOCAL_PX,
        cx=PIN.cx,
        cy=PIN.cy,
    )
    facing_roll = sensor_roll_zero + side_slope
    zero = sg.tilt_zero_by_reversal(
        -1.6,
        -3.0,
        facing_roll_deg=facing_roll,
        turned_roll_deg=sensor_roll_zero - side_slope,
    )
    calibration = sg.calibrate(
        plane, -1.6, zero, focal_px=FOCAL_PX, cx=PIN.cx, cy=PIN.cy, roll_reading_deg=facing_roll
    )
    assert calibration.camera_roll_deg(facing_roll) == pytest.approx(in_case + side_slope, abs=0.1)
    course_reading = sensor_roll_zero + 2.0
    assert calibration.camera_roll_deg(course_reading) == pytest.approx(in_case + 2.0, abs=0.1)
    # And the height on that leaning ground still comes out right.
    pitch_down = calibration.camera_pitch_down_deg(-1.0)
    ball = SceneBall(0.15, 1.6)
    image, truths = render(
        [ball], height_m=0.045, pitch_down_deg=pitch_down, roll_deg=in_case + 2.0, seed=3
    )
    fit = sg.fit_ball(image, *truths[0], pinhole=PIN)
    auto = sg.auto_height(
        fit.u, fit.v, ground(ball), -1.0, calibration, roll_reading_deg=course_reading
    )
    assert auto.roll_deg == pytest.approx(in_case + 2.0, abs=0.1)
    assert auto.height_m == pytest.approx(0.045, abs=0.003)


def test_ball_sets_combine_their_rolls():
    def plane(roll, sigma):
        return sg.PlaneSolve(0.05, 0.6, (1.5,), 0.0, 0.001, 0.05, roll, sigma)

    combined = sg.combine_planes([plane(1.0, 0.1), plane(1.2, 0.1), plane(None, None)])
    assert combined.roll_deg == pytest.approx(1.1)
    assert combined.sigma_roll_deg == pytest.approx(0.1 / math.sqrt(2))
    assert sg.combine_planes([plane(None, None), plane(None, None)]).roll_deg is None
