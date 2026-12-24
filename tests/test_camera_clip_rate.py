"""A clip from a camera at twice the rate is read as two clips at the usual one."""

import math

import numpy as np
import pytest

from openflight.camera import flight_fit as ff
from openflight.camera.ball_size import measure_ball_in_clip
from openflight.camera.clip_rate import look_count, one_look
from openflight.camera.flight_fit import CameraGeometry, CameraLaunch, finish_launch, prepare_launch
from openflight.camera.strike_check import check_strike_in_clip
from tests.test_camera_flight_fit import (
    BALL_UV,
    FPS,
    HEIGHT,
    SPEED_MPS,
    WIDTH,
    _disc,
    make_clip,
)

FAST_TRIGGER = 71  # odd: the look with the trigger frame does not begin at frame 0


def fast_clip(hla=3.0, vla=14.0, *, speed_mps=SPEED_MPS, visible_s=None, level=35.0):
    """120 frames at 460 a second: the swing of ``make_clip``, seen twice as often."""
    geometry = CameraGeometry()
    stamps = np.arange(120, dtype=np.int64) * int(1e9 / (2 * FPS))
    times = (stamps - stamps[FAST_TRIGGER]) / 1e9
    camera = ff.CameraModel(geometry, WIDTH, HEIGHT, ff.RestingBall(*BALL_UV, 15.0, 40.0))
    u, v, travel = camera.flight(math.radians(hla), math.radians(vla), 0.002, times, speed_mps)
    rng = np.random.default_rng(3)
    frames = np.full((120, HEIGHT, WIDTH), 20.0, dtype=np.float32)
    frames += rng.normal(0.0, 3.0, frames.shape).astype(np.float32)
    for k, frame in enumerate(frames):
        if travel[k] <= 0:
            _disc(frame, *BALL_UV, 7.5, level)
        elif visible_s is None or times[k] <= visible_s:
            depth = geometry.ball_distance_m + travel[k] * math.cos(math.radians(vla))
            _disc(frame, u[k], v[k], 7.5 * geometry.ball_distance_m / depth, level)
    return np.clip(frames, 0, 255).astype(np.uint8), stamps, FAST_TRIGGER


def saved(folder, frames, stamps, trigger):
    np.savez(
        folder / "frames.npz",
        frames=frames,
        sensor_timestamp_ns=stamps,
        pre_trigger_count=trigger + 1,
    )
    return folder


@pytest.mark.parametrize(
    ("fps", "looks"), [(230.0, 1), (288.0, 1), (300.0, 1), (459.3, 2), (690.0, 3)]
)
def test_looks_by_rate(fps, looks):
    stamps = np.arange(60) * int(1e9 / fps)
    stamps[40:] += int(1e9 / fps)  # one frame lost
    assert look_count(stamps) == looks


@pytest.mark.parametrize("stamps", [None, np.array([]), np.array([5]), np.zeros(60, dtype=int)])
def test_a_clip_without_usable_timestamps_is_read_as_it_is(stamps):
    assert look_count(stamps) == 1


@pytest.mark.parametrize("trigger", [70, 71])
def test_the_looks_share_out_every_frame(trigger):
    frames, stamps = np.arange(120), np.arange(120) * 10
    first, second = (one_look(frames, stamps, trigger, 2, look) for look in (0, 1))

    assert first[0][first[2]] == trigger and second[0][second[2]] == trigger + 1
    assert sorted([*first[0], *second[0]]) == list(range(120))
    assert (first[1] == first[0] * 10).all()


def test_the_clip_check_holds_at_twice_the_rate(tmp_path):
    check = check_strike_in_clip(saved(tmp_path, *fast_clip(level=200.0)))

    assert check.verdict == "left"
    assert math.hypot(check.ball.x - BALL_UV[0], check.ball.y - BALL_UV[1]) < 3.0
    # told in the saved clip's own frames, near the trigger
    assert FAST_TRIGGER <= check.rest.gone_at <= FAST_TRIGGER + 6
    assert (check.rest.gone_at - FAST_TRIGGER) % 2 == 0
    assert measure_ball_in_clip(tmp_path) is not None


def test_the_clip_check_is_unchanged_at_the_usual_rate(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "openflight.camera.strike_check.check_strike",
        lambda frames, trigger, previous=None: calls.append((len(frames), trigger)),
    )
    check_strike_in_clip(saved(tmp_path, np.zeros((60, 4, 4)), np.arange(60) * 4347826, 35))
    assert calls == [(60, 35)]


@pytest.mark.parametrize(("hla", "vla"), [(3.0, 14.0), (-8.0, 22.0)])
def test_both_looks_give_one_launch(hla, vla):
    prepared = prepare_launch(*fast_clip(hla, vla), focal_px=CameraGeometry().focal_px)
    launch = finish_launch(prepared, SPEED_MPS, CameraGeometry())

    assert prepared.other_look is not None and len(prepared.frames) == 60
    assert launch.accepted
    assert launch.hla_axis_deg == pytest.approx(hla, abs=0.3)
    assert launch.vla_deg == pytest.approx(vla, abs=0.4)
    assert launch.impact_ms == pytest.approx(2.0, abs=0.7)


def test_the_club_is_measured_on_frames_at_the_usual_rate():
    """The recorder hands ``PreparedClip``'s frames to ``club_track``, whose rules
    count frames too: it must get one look, never the faster clip."""
    frames, stamps, trigger = fast_clip()
    prepared = prepare_launch(frames, stamps, trigger, focal_px=600.0)

    assert look_count(stamps) == 2
    assert look_count(prepared.timestamps_ns) == 1
    assert len(prepared.frames) == len(prepared.timestamps_ns) == len(frames) // 2
    assert prepared.timestamps_ns[prepared.trigger_index] == stamps[trigger]


def test_a_clip_at_the_usual_rate_has_one_look():
    assert prepare_launch(*make_clip(), focal_px=600.0).other_look is None


@pytest.mark.parametrize("departure", [None, FAST_TRIGGER + 9, FAST_TRIGGER + 10])
def test_the_departure_frame_is_found_in_each_look(departure):
    frames, stamps, trigger = fast_clip()
    prepared = prepare_launch(
        frames, stamps, trigger, focal_px=CameraGeometry().focal_px, departure_index=departure
    )
    for look in (prepared, prepared.other_look):
        if departure is None:
            assert look.shifted is None
            continue
        before = look.timestamps_ns[look.shifted.trigger_index]
        assert stamps[departure - 2] <= before < stamps[departure]


READ = CameraLaunch(True, "ok", hla_axis_deg=2.0, vla_deg=10.0, impact_ms=1.0, hits=9)


def _of(**changes):
    return ff.replace(READ, **changes)


@pytest.mark.parametrize(
    ("one", "other", "status", "hla"),
    [
        (READ, _of(hla_axis_deg=3.0), "ok", 2.5),
        (READ, _of(hla_axis_deg=9.0), "looks_disagree", None),
        (READ, _of(vla_deg=14.0), "looks_disagree", None),
        (READ, _of(accepted=False, status="ball_not_seen"), "ok", 2.0),
        (_of(accepted=False, status="ball_not_seen"), _of(hla_axis_deg=3.0), "ok", 3.0),
        (READ, None, "ok", 2.0),
        (None, _of(hla_axis_deg=3.0), "ok", 3.0),
        # "the ball stayed" doubts the strike itself: both must say it
        (_of(accepted=False, status="ball_stayed"), _of(accepted=False, status="x"), "x", None),
        (_of(accepted=False, status="x"), _of(accepted=False, status="ball_stayed"), "x", None),
        (
            _of(method="camera_speed", camera_speed_mph=20.0),
            _of(method="camera_speed", camera_speed_mph=25.0),
            "looks_disagree",
            None,
        ),
    ],
)
def test_how_two_looks_are_joined(one, other, status, hla):
    prepared = prepare_launch(*fast_clip(), focal_px=CameraGeometry().focal_px)
    launch = ff._both_looks(  # pylint: disable=protected-access
        prepared, lambda look: one if look is prepared else other
    )

    assert launch.status == status
    assert launch.accepted is (hla is not None)
    if hla is not None:
        assert launch.hla_axis_deg == pytest.approx(hla)


def test_two_looks_that_both_saw_nothing_say_nothing():
    prepared = prepare_launch(*fast_clip(), focal_px=CameraGeometry().focal_px)
    assert ff._both_looks(prepared, lambda _look: None) is None  # pylint: disable=protected-access


def test_the_other_looks_impact_is_timed_from_the_clips_trigger():
    prepared = prepare_launch(*fast_clip(), focal_px=CameraGeometry().focal_px)
    launch = ff._both_looks(  # pylint: disable=protected-access
        prepared, lambda look: None if look is prepared else READ
    )
    assert launch.impact_ms == pytest.approx(1.0 + 1000.0 / (2 * FPS), abs=0.01)
