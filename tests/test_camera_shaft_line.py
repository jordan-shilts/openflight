"""A flight up the club's shaft is not the ball's (openflight.camera.shaft_line).

Round of 2026-12-24, #23, #29 and #55: the lamp's shine on the shaft was followed as
the ball, and the shots were sent 14 to 24 degrees off.
"""

import math
from types import SimpleNamespace

import numpy as np
import pytest

from openflight.camera import flight_fit as ff, shaft_line
from openflight.camera.flight_fit import CameraLaunch
from tests.test_camera_spot_track import (
    BALL,
    CAMERA,
    DRIVE_MPS,
    GEOMETRY,
    HEIGHT,
    STAMPS,
    TIMES,
    TRIGGER,
    WIDTH,
    drive,
    follow,
)

SHAFT = (-9.0, 16.0)  # the way the shine goes, in degrees, while the ball goes elsewhere


def flight_of(hla, vla, impact_s=0.004):
    return math.radians(hla), math.radians(vla), impact_s


def with_shaft(frames, *, shine=170.0, level=60.0):
    """A shaft leaning left through the shine on it, which moves up it like a ball."""
    u, v, travel = CAMERA.flight(*flight_of(*SHAFT), TIMES, DRIVE_MPS, gravity=True)
    yy, xx = np.mgrid[:HEIGHT, :WIDTH]
    lean = math.radians(65.0)
    out = frames.astype(float)
    for k in range(TRIGGER + 1, len(frames)):
        if travel[k] <= 0:
            continue
        across = (xx - u[k]) * math.sin(lean) + (yy - v[k]) * -math.cos(lean)
        out[k] += level * np.clip(1.8 - np.abs(across), 0.0, 1.0)
        radius = 6.5 * GEOMETRY.ball_distance_m / (GEOMETRY.ball_distance_m + travel[k])
        away = np.hypot(xx - u[k], yy - v[k])
        out[k] += shine * np.clip(radius + 0.5 - away, 0.0, 1.0)
    return np.clip(out, 0, 255).astype(np.uint8)


def frames_on_a_line(frames, flight):
    return shaft_line.line_frames(frames, STAMPS, TRIGGER, BALL, CAMERA, DRIVE_MPS, flight)


def test_the_shine_on_a_shaft_has_a_line_through_it():
    frames = with_shaft(drive(ball_from=99))
    assert frames_on_a_line(frames, flight_of(*SHAFT)) >= 5


@pytest.mark.parametrize("extra", [{}, {"club": True}, {"club": True, "tee": True}])
def test_a_ball_has_none(extra):
    frames = drive(**extra)
    assert frames_on_a_line(frames, flight_of(-1.5, 9.0)) <= 1


def test_a_ball_beside_the_shaft_is_still_the_ball():
    frames = with_shaft(drive(4.0, 9.0))
    assert not shaft_line.follows_the_shaft(
        frames, STAMPS, TRIGGER, BALL, CAMERA, DRIVE_MPS, flight_of(4.0, 9.0)
    )


def test_the_end_of_a_line_is_not_on_it():
    """A clubhead: the shaft leaves it one way only."""
    image = np.random.default_rng(1).normal(0.0, 1.0, (120, 160)).astype(np.float32)
    image[20:60, 79:82] += 60.0
    assert shaft_line.on_a_line(image, 80.0, 40.0, 3.0)
    assert not shaft_line.on_a_line(image, 80.0, 60.0, 3.0)
    assert not shaft_line.on_a_line(image, 30.0, 90.0, 3.0)


def test_the_spots_of_a_shaft_give_no_flight_and_the_ball_is_read_instead():
    alone = follow(with_shaft(drive(ball_from=99)))
    assert alone is None or not alone.accepted

    both = follow(with_shaft(drive(4.0, 9.0)))
    assert both.accepted
    assert (both.hla_deg, both.vla_deg) == pytest.approx((4.0, 9.0), abs=0.6)


@pytest.mark.parametrize(
    ("method", "kept"),
    [("recovery", False), ("recovery_faded", False), ("standard", True), ("slow", True)],
)
def test_only_the_second_search_is_refused_up_the_shaft(monkeypatch, method, kept):
    """The standard search needs stronger evidence: on 2026-12-11 #24 it was right, and the
    ball flew in front of the shaft for 4 frames."""
    found = CameraLaunch(True, "ok", *SHAFT, 4.0, hits=10, moving_frames=11, method=method)
    monkeypatch.setattr(ff, "_finish_launch", lambda *_a: found)
    prepared = SimpleNamespace(
        other_look=None,
        whole=None,
        frames=with_shaft(drive(ball_from=99)),
        timestamps_ns=STAMPS,
        trigger_index=TRIGGER,
        ball=BALL,
        shifted=None,
    )
    monkeypatch.setattr(ff, "_camera_for", lambda *_a: CAMERA)

    launch = ff.finish_launch(prepared, DRIVE_MPS, GEOMETRY)

    assert launch.accepted is kept
    if not kept:
        assert launch.status == "follows_the_shaft" and launch.hla_axis_deg is None
