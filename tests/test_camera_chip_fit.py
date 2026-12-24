"""Chips in the camera fit: slow balls, late impacts, and a speed of the camera's own.

Garage 2026-12-12, lob wedge chips: the camera's trigger fires as the club
reaches the ball, but a chip's ball comes out from behind the clubhead 15-40 ms
later and climbs slowly through the rest of the clip. The fit's 53 ms window
and its impact search (to 10 ms after the trigger) were cut for full shots:
every chip ended on "edge_of_search" (10:14:54 and 10:18:36) and a chip
neither radar read (10:18:02, under the OPS's 15 mph floor) was not posted
at all. A slow ball's track is long, and the way it shrinks and slows in the
picture (perspective) and drops (gravity) pins its speed too.

The synthetic chips here fly the same camera model the fit uses, with gravity.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from openflight.camera import flight_fit as ff
from openflight.camera.flight_fit import CameraGeometry, CameraModel, RestingBall
from tests.test_camera_flight_fit import (
    BALL_UV,
    HEIGHT,
    SPEED_MPS,
    TRIGGER,
    WIDTH,
    _disc,
    make_clip,
)

FPS = 230.0
MPH = 0.44704
CHIP_MPS = 16.8 * MPH  # garage 10:18:36: the OPS read 18.2 mph; the camera 16.9


def make_chip_clip(
    hla_deg: float = 2.0,
    vla_deg: float = 32.0,
    impact_s: float = 0.020,
    speed_mps: float = CHIP_MPS,
    *,
    geometry: CameraGeometry | None = None,
    hidden_until_s: float | None = None,
    seed: int = 5,
):
    """A dim garage chip: the ball rests, is struck ``impact_s`` after the trigger
    and flies under gravity, shrinking with distance. Until ``hidden_until_s``
    the clubhead hides it (nothing bright where it flies)."""
    geometry = geometry or CameraGeometry()
    rng = np.random.default_rng(seed)
    count = 60
    stamps = np.arange(count, dtype=np.int64) * int(1e9 / FPS)
    times = (stamps - stamps[TRIGGER]) / 1e9
    camera = CameraModel(geometry, WIDTH, HEIGHT, RestingBall(*BALL_UV, 15.0, 40.0))
    hla, vla = math.radians(hla_deg), math.radians(vla_deg)
    u, v, travel = camera.flight(hla, vla, impact_s, times, speed_mps, gravity=True)
    hidden_until = impact_s if hidden_until_s is None else hidden_until_s
    depth0 = geometry.ball_distance_m
    out = np.empty((count, HEIGHT, WIDTH), dtype=np.float32)
    for k in range(count):
        frame = np.full((HEIGHT, WIDTH), 20.0, dtype=np.float32)
        frame += rng.normal(0.0, 3.0, frame.shape)
        if times[k] <= impact_s:
            _disc(frame, *BALL_UV, 7.5, 35.0)
        elif times[k] > hidden_until:
            depth = depth0 + travel[k] * math.cos(vla) * math.cos(hla)
            _disc(frame, u[k], v[k], 7.5 * depth0 / depth, 35.0)
        out[k] = frame
    return np.clip(out, 0, 255).astype(np.uint8), stamps, TRIGGER


def make_lifted_ball_clip(px_per_frame: float = 2.0, start_s: float = 0.010, seed: int = 7):
    """Not a strike: the resting ball goes straight up the picture at a steady
    rate, as a hand picking it up or teeing it moves it (no perspective, no
    gravity)."""
    rng = np.random.default_rng(seed)
    count = 60
    stamps = np.arange(count, dtype=np.int64) * int(1e9 / FPS)
    times = (stamps - stamps[TRIGGER]) / 1e9
    frame_s = 1.0 / FPS
    out = np.empty((count, HEIGHT, WIDTH), dtype=np.float32)
    for k in range(count):
        frame = np.full((HEIGHT, WIDTH), 20.0, dtype=np.float32)
        frame += rng.normal(0.0, 3.0, frame.shape)
        rise = max(times[k] - start_s, 0.0) / frame_s * px_per_frame
        _disc(frame, BALL_UV[0], BALL_UV[1] - rise, 7.5, 35.0)
        out[k] = frame
    return np.clip(out, 0, 255).astype(np.uint8), stamps, TRIGGER


def prepared(frames, stamps, trig, geometry=None):
    geometry = geometry or CameraGeometry()
    return ff.prepare_launch(frames, stamps, trig, focal_px=geometry.focal_px)


# --- a chip with a radar speed: its launch, not edge_of_search ----------------------


@pytest.mark.parametrize(
    "vla, impact_s, hidden_until_s",
    [
        (32.0, 0.020, None),  # 10:18:36-like
        (36.0, 0.026, 0.045),  # 10:14:54-like: struck late, behind the clubhead a while
        (45.0, 0.012, None),
        (24.0, 0.035, 0.050),
    ],
)
def test_a_chip_with_a_radar_speed_gets_a_camera_launch(vla, impact_s, hidden_until_s):
    frames, stamps, trig = make_chip_clip(
        vla_deg=vla, impact_s=impact_s, hidden_until_s=hidden_until_s
    )

    result = ff.measure_launch(frames, stamps, trig, CHIP_MPS, CameraGeometry())

    assert result.accepted, result.status
    assert result.method == "slow"
    assert result.vla_deg == pytest.approx(vla, abs=1.0)
    assert result.hla_axis_deg == pytest.approx(2.0, abs=0.5)
    assert result.impact_ms == pytest.approx(impact_s * 1000.0, abs=3.0)
    assert result.hits >= ff.MIN_HITS


def test_the_chip_fit_reports_the_cameras_own_speed_alongside():
    """Logged for comparison with the OPS's: the posted speed stays the radar's."""
    frames, stamps, trig = make_chip_clip()

    result = ff.measure_launch(frames, stamps, trig, CHIP_MPS, CameraGeometry())

    assert result.camera_speed_mph == pytest.approx(16.8, rel=0.08)


def test_the_standard_fit_stays_the_first_word():
    """Full shots: the slow search runs only after the standard one fails, so every
    shot the standard fit reads is read exactly as before."""
    frames, stamps, trig = make_clip(3.0, 14.0)

    result = ff.measure_launch(frames, stamps, trig, SPEED_MPS, CameraGeometry())

    assert result.accepted and result.method == "standard"
    assert result.camera_speed_mph is None


def test_a_fast_ball_never_takes_the_slow_search():
    """A failed fit at full-shot speed keeps its own status (the phantom checks
    read ball_not_seen and ball_stayed)."""
    frames, stamps, trig = make_chip_clip()

    result = ff.measure_launch(frames, stamps, trig, 60.0, CameraGeometry())

    assert not result.accepted
    assert result.method == "standard"


def test_a_failed_slow_search_keeps_the_standard_verdict():
    frames, stamps, trig = make_clip(flies=False, still_club=True)
    standard = ff.measure_launch(frames, stamps, trig, CHIP_MPS, CameraGeometry())

    assert not standard.accepted
    assert standard.method == "standard"
    assert standard.status in ("ball_stayed", "ball_not_seen", "edge_of_search")


# --- no radar speed: the camera's own ------------------------------------------------


@pytest.mark.parametrize(
    "speed_mph, vla, hla, impact_s",
    [
        (16.8, 32.0, 2.0, 0.020),
        (13.0, 34.0, 0.0, 0.030),  # 10:18:02, the chip under the OPS's floor
        (25.0, 30.0, -4.0, 0.015),
        (10.0, 45.0, 3.0, 0.010),
    ],
)
def test_a_chip_with_no_radar_speed_gets_its_speed_from_the_camera(speed_mph, vla, hla, impact_s):
    frames, stamps, trig = make_chip_clip(
        hla_deg=hla, vla_deg=vla, impact_s=impact_s, speed_mps=speed_mph * MPH
    )

    result = ff.finish_launch_without_speed(prepared(frames, stamps, trig), CameraGeometry())

    assert result.accepted, result.status
    assert result.method == "camera_speed"
    assert result.camera_speed_mph == pytest.approx(speed_mph, rel=0.08)
    assert result.vla_deg == pytest.approx(vla, abs=2.0)
    assert result.hla_axis_deg == pytest.approx(hla, abs=1.0)
    assert result.camera_speed_sigma_mph < 0.15 * result.camera_speed_mph


def test_the_camera_speed_follows_the_geometry():
    geometry = CameraGeometry(height_above_ball_m=0.021, ball_distance_m=1.546, roll_deg=0.4)
    frames, stamps, trig = make_chip_clip(geometry=geometry)

    result = ff.finish_launch_without_speed(prepared(frames, stamps, trig, geometry), geometry)

    assert result.accepted, result.status
    assert result.camera_speed_mph == pytest.approx(16.8, rel=0.08)


def test_a_full_shot_gets_no_camera_speed():
    """A fast ball leaves the picture in a few frames: too short a track to time."""
    frames, stamps, trig = make_clip(3.0, 14.0)

    result = ff.finish_launch_without_speed(prepared(frames, stamps, trig), CameraGeometry())

    assert not result.accepted


# --- phantoms: nothing that is not a ball in flight gets a speed ----------------------


def test_a_ball_that_never_left_gets_no_speed():
    frames, stamps, trig = make_clip(flies=False, still_club=True)

    result = ff.finish_launch_without_speed(prepared(frames, stamps, trig), CameraGeometry())

    assert not result.accepted
    assert result.status == "ball_stayed"


def test_a_clip_with_no_ball_gets_no_speed():
    frames, stamps, trig = make_clip(ball=False)

    result = ff.finish_launch_without_speed(prepared(frames, stamps, trig), CameraGeometry())

    assert not result.accepted


def test_a_ball_that_vanished_without_a_flight_gets_no_speed():
    """Raked or picked away between frames: it left, but nothing flew."""
    frames, stamps, trig = make_chip_clip(hidden_until_s=1.0)

    result = ff.finish_launch_without_speed(prepared(frames, stamps, trig), CameraGeometry())

    assert not result.accepted
    assert result.status != "ok"


@pytest.mark.parametrize("px_per_frame", [1.5, 3.0, 6.0])
def test_a_ball_lifted_by_hand_gets_no_speed(px_per_frame):
    """Straight up at a steady rate: no ballistic flight bends that way."""
    frames, stamps, trig = make_lifted_ball_clip(px_per_frame)

    result = ff.finish_launch_without_speed(prepared(frames, stamps, trig), CameraGeometry())

    assert not result.accepted


def test_dropped_frames_get_no_speed():
    frames, stamps, trig = make_chip_clip()
    stamps = stamps.copy()
    stamps[TRIGGER + 3 :] += 3 * int(1e9 / FPS)

    result = ff.finish_launch_without_speed(prepared(frames, stamps, trig), CameraGeometry())

    assert not result.accepted
    assert result.status == "frames_dropped"


def test_an_unfittable_clip_says_why():
    frames, stamps, trig = make_chip_clip()

    bad = ff.prepare_launch(frames, stamps[:-1], trig, focal_px=535.0)

    assert ff.finish_launch_without_speed(bad, CameraGeometry()).status == "bad_clip"


def test_gravity_is_off_in_the_standard_flight():
    """The standard fit's model is unchanged; only the slow search adds gravity."""
    camera = CameraModel(CameraGeometry(), WIDTH, HEIGHT, RestingBall(*BALL_UV, 15.0, 40.0))
    times = np.array([0.0, 0.05, 0.1])
    plain = camera.flight(0.0, math.radians(20.0), 0.0, times, 8.0)
    default = camera.flight(0.0, math.radians(20.0), 0.0, times, 8.0, gravity=False)
    dropped = camera.flight(0.0, math.radians(20.0), 0.0, times, 8.0, gravity=True)
    assert np.array_equal(plain[1], default[1])
    assert dropped[1][-1] > plain[1][-1]  # lower in the picture (v grows downward)
    assert dropped[1][0] == plain[1][0]


def test_camera_speed_goes_into_the_record():
    frames, stamps, trig = make_chip_clip()

    record = ff.finish_launch_without_speed(prepared(frames, stamps, trig), CameraGeometry())

    out = record.to_dict()
    assert out["method"] == "camera_speed"
    assert isinstance(out["camera_speed_mph"], float)
    assert isinstance(out["camera_speed_sigma_mph"], float)


# --- checking a radar's speed (camera_speed_check) ------------------------------------


@pytest.mark.parametrize("speed_mph", [16.8, 33.0])
def test_the_speed_check_times_a_chip_as_the_posting_fit_does(speed_mph):
    frames, stamps, trig = make_chip_clip(speed_mps=speed_mph * MPH)
    clip = prepared(frames, stamps, trig)

    check = ff.camera_speed_check(clip, CameraGeometry())

    assert check.accepted, check.status
    assert check.camera_speed_mph == pytest.approx(speed_mph, rel=0.08)


def test_the_speed_check_times_no_phantom():
    for frames, stamps, trig in (
        make_clip(flies=False, still_club=True),
        make_clip(ball=False),
        make_chip_clip(hidden_until_s=1.0),
        make_lifted_ball_clip(3.0),
    ):
        assert not ff.camera_speed_check(prepared(frames, stamps, trig), CameraGeometry()).accepted


def test_the_speed_check_never_times_a_full_shot_slow():
    """A folded OPS read of a full shot is slow; the check must not agree with it."""
    frames, stamps, trig = make_clip(3.0, 14.0)

    check = ff.camera_speed_check(prepared(frames, stamps, trig), CameraGeometry())

    assert not check.accepted or check.camera_speed_mph > 70.0
