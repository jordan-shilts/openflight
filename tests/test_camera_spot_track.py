"""Following a struck ball spot by spot (openflight.camera.spot_track)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from openflight.camera import flight_fit as ff, spot_track
from openflight.camera.flight_fit import CameraGeometry, CameraModel, RestingBall
from openflight.camera.spot_track import (
    VLA_MAX_DEG,
    TrackLimits,
    find_spots,
    follow_spots,
    highest_launch_deg,
    isolation,
)

WIDTH, HEIGHT = 640, 400
TRIGGER, FRAMES, FPS = 35, 60, 230.0
DRIVE_MPS = 70.0
GEOMETRY = CameraGeometry()
BALL = RestingBall(300.0, 232.0, 13.0, 200.0)
CAMERA = CameraModel(GEOMETRY, WIDTH, HEIGHT, BALL)
STAMPS = np.arange(FRAMES, dtype=np.int64) * int(1e9 / FPS)
TIMES = (STAMPS - STAMPS[TRIGGER]) / 1e9


def _draw(frame, u, v, radius, level, *, stretch=1.0):
    """Add a soft-edged disc, or an ellipse ``stretch`` times as wide."""
    yy, xx = np.mgrid[:HEIGHT, :WIDTH]
    away = np.hypot((xx - u) / stretch, yy - v)
    frame += level * np.clip(radius + 0.5 - away, 0.0, 1.0)


def drive(
    hla=-1.5,
    vla=9.0,
    impact_s=0.004,
    *,
    speed=DRIVE_MPS,
    club=False,
    tee=False,
    dark_from=None,
    ball_from=0,
    ball_to=12,
    flies=True,
    seed=3,
):
    """A dim clip of a drive: the ball fades with distance, and may turn darker
    than the backdrop; the clubhead follows at 70% of its speed, far brighter."""
    rng = np.random.default_rng(seed)
    angles = math.radians(hla), math.radians(vla)
    u, v, travel = CAMERA.flight(*angles, impact_s, TIMES, speed, gravity=True)
    club_u, club_v, club_travel = CAMERA.flight(
        math.radians(hla - 3.0), math.radians(vla + 9.0), impact_s, TIMES, 0.7 * speed
    )
    out = np.empty((FRAMES, HEIGHT, WIDTH), dtype=np.uint8)
    for k in range(FRAMES):
        frame = 40.0 + rng.normal(0.0, 1.5, (HEIGHT, WIDTH))
        near = GEOMETRY.ball_distance_m / (GEOMETRY.ball_distance_m + travel[k])
        after = k - TRIGGER
        if travel[k] <= 0 or not flies:
            _draw(frame, BALL.u, BALL.v, 6.5, 190.0)
        elif ball_from <= after <= ball_to:
            dark = dark_from is not None and after >= dark_from
            _draw(frame, u[k], v[k], 6.5 * near, -22.0 if dark else 190.0 * near**2)
        if club and 0 < club_travel[k] < 2.0:
            shrink = GEOMETRY.ball_distance_m / (GEOMETRY.ball_distance_m + club_travel[k])
            _draw(frame, club_u[k], club_v[k], 11.0 * shrink, 210.0, stretch=1.7)
        if tee and travel[k] > 0:  # tumbles up at walking pace beside the ball's path
            _draw(frame, BALL.u + 9.0 + 0.8 * after, BALL.v - 1.5 * after, 3.0, 120.0)
        out[k] = np.clip(frame, 0, 255)
    return out


def follow(frames, speed=DRIVE_MPS, ball=BALL, camera=CAMERA):
    return follow_spots(frames, STAMPS, TRIGGER, ball, camera, speed)


@pytest.mark.parametrize(
    "hla, vla, extra",
    [
        (-1.5, 9.0, {}),
        (4.0, 14.0, {}),
        (-1.5, 9.0, {"club": True}),
        (3.0, 11.0, {"club": True, "tee": True}),
        (-1.5, 10.0, {"dark_from": 7}),
        (-0.6, 3.5, {}),  # low: stays beside its resting spot in the picture
        (-1.5, 9.0, {"ball_from": 4}),  # behind the clubhead at first
    ],
)
def test_the_direction_of_a_drive(hla, vla, extra):
    track = follow(drive(hla, vla, **extra))
    assert track is not None and track.accepted, track
    assert track.hla_deg == pytest.approx(hla, abs=0.4)
    assert track.vla_deg == pytest.approx(vla, abs=0.6)


def test_a_ball_that_stays_gives_no_flight():
    track = follow(drive(flies=False))
    assert track is None or not track.accepted


def test_a_clubhead_with_no_ball_gives_no_flight():
    track = follow(drive(club=True, ball_from=99))
    assert track is None or not track.accepted


@pytest.mark.parametrize("share", [0.5, 0.6])
def test_something_slower_than_the_radars_ball_is_refused(share):
    """A ball-sized thing on a clean flight, but well below the radar's speed."""
    track = follow(drive(4.0, 18.0, 0.0, speed=share * DRIVE_MPS))
    assert track is None or not track.accepted


def test_too_few_frames_are_refused():
    track = follow(drive(ball_from=4, ball_to=7))
    assert track is None or not track.accepted


@pytest.mark.parametrize(
    "limits, status",
    [
        (TrackLimits(max_speed_sigma=0.001), "speed_unknown"),
        (TrackLimits(max_width_ratio=0.5, max_bloom_ratio=0.5), "too_wide"),
    ],
)
def test_a_speed_not_known_or_spots_too_wide_are_refused(limits, status):
    track = follow_spots(drive(), STAMPS, TRIGGER, BALL, CAMERA, DRIVE_MPS, limits=limits)
    assert not track.accepted
    assert track.status == status


@pytest.mark.parametrize(
    ("ratio", "sigma", "read"),
    [(1.0, 0.05, True), (1.1, 0.05, True), (1.2, 0.05, False), (1.0, 0.2, False)],
)
def test_a_ball_that_blooms_is_read_only_at_the_radars_speed(monkeypatch, ratio, sigma, read):
    """Any width counts as blooming here; the drive is seen in more than 7 frames."""
    monkeypatch.setattr(spot_track, "_own_speed", lambda *_args: (ratio, sigma))
    limits = TrackLimits(max_width_ratio=0.5)
    track = follow_spots(drive(), STAMPS, TRIGGER, BALL, CAMERA, DRIVE_MPS, limits=limits)
    assert track.accepted is read
    if not read:
        assert track.status == "too_wide"


def test_a_ball_that_blooms_needs_more_frames():
    limits = TrackLimits(max_width_ratio=0.5, bloom_min_frames=99)
    track = follow_spots(drive(), STAMPS, TRIGGER, BALL, CAMERA, DRIVE_MPS, limits=limits)
    assert track.status == "too_wide"


@pytest.mark.parametrize("second_sigma", [0.1, 5.0], ids=["speed known", "speed unknown"])
def test_two_flights_as_good_are_refused_whatever_the_seconds_speed(monkeypatch, second_sigma):
    frames = np.maximum(drive(-4.0, 9.0, seed=3), drive(5.0, 9.0, seed=4))
    asked = []

    def own_speed(*_args):
        asked.append(True)
        return 1.0, 0.1 if len(asked) == 1 else second_sigma

    monkeypatch.setattr(spot_track, "_own_speed", own_speed)
    track = follow(frames)
    assert len(asked) == 2
    assert not track.accepted
    assert track.status == "two_flights"


def test_the_wrong_resting_ball_gives_no_flight():
    ball = RestingBall(BALL.u + 60.0, BALL.v, 13.0, 200.0)
    track = follow(drive(), ball=ball, camera=CameraModel(GEOMETRY, WIDTH, HEIGHT, ball))
    assert track is None or not track.accepted


def test_a_fast_ball_cannot_launch_high():
    assert highest_launch_deg(30 * ff.MPH) == VLA_MAX_DEG[1]
    assert highest_launch_deg(120 * ff.MPH) == pytest.approx(32.5)
    assert highest_launch_deg(190 * ff.MPH) == VLA_MAX_DEG[0]


def test_isolation_is_high_on_a_disc_and_not_on_a_bar():
    disc, bar = np.zeros((2, HEIGHT, WIDTH), dtype=np.float32)
    _draw(disc, 300.0, 200.0, 5.0, 100.0)
    bar[196:205, 200:400] = 100.0
    assert isolation(disc, 5.0)[200, 300] > 70.0
    assert isolation(bar, 5.0)[200, 300] < 5.0


def test_spots_say_bright_or_dark():
    spots = find_spots(
        drive(dark_from=7), STAMPS, TRIGGER, BALL, GEOMETRY.ball_distance_m, DRIVE_MPS
    )
    strong = spots.strength > 8
    assert not spots.dark[strong & (spots.frame == 5)].any()
    assert spots.dark[strong & (spots.frame == 8)].all()


def test_the_ray_through_a_projected_point_points_at_it():
    point = np.array([0.4, 3.0, 0.2])
    u, v = CAMERA.project(*point)
    assert np.array(CAMERA.ray(u, v)) == pytest.approx(point / np.linalg.norm(point), abs=1e-9)


# --- on a clip the flight fit could not read -------------------------------------


def _unread(frames, speed=DRIVE_MPS):
    prepared = ff.prepare_launch(frames, STAMPS, TRIGGER, focal_px=GEOMETRY.focal_px)
    return ff.follow_unread_launch(prepared, speed, GEOMETRY)


def test_an_unread_drive_is_read_from_its_spots():
    launch = _unread(drive(club=True))
    assert launch.accepted and launch.method == "spots"
    assert launch.hla_axis_deg == pytest.approx(-1.5, abs=0.5)
    assert launch.vla_deg == pytest.approx(9.0, abs=0.7)
    assert launch.hits >= 5


def test_a_ball_that_stayed_is_not_followed():
    assert _unread(drive(flies=False)) is None


def test_a_downward_launch_is_refused():
    track = follow(drive(vla=-1.5))
    assert track is None or not track.accepted


@pytest.mark.parametrize("speed", [40 * ff.MPH, 0.0, math.nan])
def test_a_chip_or_no_speed_is_not_followed(speed):
    assert _unread(drive(), speed=speed) is None


def test_a_clip_with_dropped_frames_is_not_followed():
    stamps = STAMPS.copy()
    stamps[TRIGGER + 3 :] += 3 * int(1e9 / FPS)
    prepared = ff.prepare_launch(drive(), stamps, TRIGGER, focal_px=GEOMETRY.focal_px)
    assert prepared.frames_dropped
    assert ff.follow_unread_launch(prepared, DRIVE_MPS, GEOMETRY) is None
