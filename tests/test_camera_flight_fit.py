"""Camera ball-flight fit (openflight.camera.flight_fit) on synthetic clips."""

from __future__ import annotations

import json
import math
from dataclasses import replace

import numpy as np
import pytest

from openflight.camera import flight_fit as ff
from openflight.camera.flight_fit import CameraGeometry, CameraModel, RestingBall
from openflight.camera.flight_search import best_cell
from openflight.camera.lens import Lens

WIDTH, HEIGHT = 640, 400
FPS = 230.0
TRIGGER = 35  # pre_trigger_count 36
BALL_UV = (380.0, 232.0)
SPEED_MPS = 50.0


def _disc(frame: np.ndarray, u: float, v: float, radius: float, level: float) -> None:
    """Add a soft-edged bright disc."""
    r = int(math.ceil(radius + 2))
    u0, v0 = int(round(u)), int(round(v))
    ys, xs = np.mgrid[v0 - r : v0 + r + 1, u0 - r : u0 + r + 1]
    inside = (ys >= 0) & (ys < frame.shape[0]) & (xs >= 0) & (xs < frame.shape[1])
    dist = np.hypot(xs - u, ys - v)
    weight = np.clip(radius + 0.5 - dist, 0.0, 1.0)
    frame[ys[inside], xs[inside]] += level * weight[inside]


def make_clip(
    hla_deg: float = 3.0,
    vla_deg: float = 14.0,
    impact_s: float = 0.002,
    *,
    geometry: CameraGeometry | None = None,
    frames: int = 60,
    seed: int = 1,
    ball: bool = True,
    flies: bool = True,
    still_club: bool = False,
    drop_after: int | None = None,
    fps: float = FPS,
    speed_mps: float = SPEED_MPS,
    visible_frames: int | None = None,
):
    """Frames, timestamps and trigger index of a dim garage-like swing."""
    geometry = geometry or CameraGeometry()
    rng = np.random.default_rng(seed)
    step_ns = int(1e9 / fps)
    stamps = np.arange(frames, dtype=np.int64) * step_ns
    if drop_after is not None:
        stamps[drop_after:] += 3 * step_ns
    times = (stamps - stamps[TRIGGER]) / 1e9
    camera = CameraModel(geometry, WIDTH, HEIGHT, RestingBall(*BALL_UV, 15.0, 40.0))
    u, v, travel = camera.flight(
        math.radians(hla_deg), math.radians(vla_deg), impact_s, times, speed_mps
    )
    depth0 = geometry.ball_distance_m
    out = np.empty((frames, HEIGHT, WIDTH), dtype=np.float32)
    for k in range(frames):
        frame = np.full((HEIGHT, WIDTH), 20.0, dtype=np.float32)
        frame += rng.normal(0.0, 3.0, frame.shape)
        if ball:
            if flies and travel[k] > 0:
                if visible_frames is not None and k > TRIGGER + visible_frames:
                    out[k] = frame  # the fast ball has left the light
                    continue
                depth = depth0 + travel[k] * math.cos(math.radians(vla_deg))
                _disc(frame, u[k], v[k], 7.5 * depth0 / depth, 35.0)
            else:
                _disc(frame, *BALL_UV, 7.5, 35.0)
        if still_club and k >= TRIGGER - 6:
            _disc(frame, BALL_UV[0] - 14, BALL_UV[1] - 2, 6.0, 60.0)
        out[k] = frame
    return np.clip(out, 0, 255).astype(np.uint8), stamps, TRIGGER


@pytest.mark.parametrize(
    "hla, vla",
    [(0.0, 14.0), (6.0, 10.0), (-8.0, 22.0), (2.0, 35.0), (-15.0, 6.0)],
)
def test_recovers_launch(hla, vla):
    frames, stamps, trig = make_clip(hla, vla)
    result = ff.measure_launch(frames, stamps, trig, SPEED_MPS, CameraGeometry())
    assert result.accepted, result.status
    assert result.hla_axis_deg == pytest.approx(hla, abs=0.3)
    assert result.vla_deg == pytest.approx(vla, abs=0.4)
    # Impact time is coarse: the first few millimetres of flight overlap the
    # tee spot, which the background removes. It only anchors the track.
    assert result.impact_ms == pytest.approx(2.0, abs=1.5)
    assert result.hits >= ff.MIN_HITS


def test_recovers_launch_with_roll_and_other_geometry():
    geometry = CameraGeometry(
        focal_px=520.0, height_above_ball_m=0.11, ball_distance_m=1.8, roll_deg=2.0
    )
    frames, stamps, trig = make_clip(4.0, 16.0, geometry=geometry)
    result = ff.measure_launch(frames, stamps, trig, SPEED_MPS, geometry)
    assert result.accepted, result.status
    assert result.hla_axis_deg == pytest.approx(4.0, abs=0.3)
    assert result.vla_deg == pytest.approx(16.0, abs=0.4)


def test_ignoring_roll_shifts_hla_by_roll_times_tan_vla():
    """Why roll is in the model: 2 deg of roll at 20 deg launch moves HLA ~0.7 deg."""
    rolled = CameraGeometry(roll_deg=2.0)
    frames, stamps, trig = make_clip(0.0, 20.0, geometry=rolled)
    level = ff.measure_launch(frames, stamps, trig, SPEED_MPS, CameraGeometry())
    assert level.accepted
    assert abs(level.hla_axis_deg) > 0.4


def test_wrong_camera_height_biases_vla_not_hla():
    frames, stamps, trig = make_clip(3.0, 14.0, geometry=CameraGeometry(height_above_ball_m=0.08))
    high = ff.measure_launch(
        frames, stamps, trig, SPEED_MPS, CameraGeometry(height_above_ball_m=0.10)
    )
    assert high.accepted
    assert high.hla_axis_deg == pytest.approx(3.0, abs=0.3)
    assert high.vla_deg < 14.0 - 0.4


def test_no_ball_in_clip():
    frames, stamps, trig = make_clip(ball=False)
    result = ff.measure_launch(frames, stamps, trig, SPEED_MPS, CameraGeometry())
    assert not result.accepted
    assert result.status in ("no_resting_ball", "ball_stayed", "ball_not_seen", "edge_of_search")


def test_ball_that_never_left_is_refused_even_with_a_bright_club_behind_it():
    frames, stamps, trig = make_clip(flies=False, still_club=True)
    result = ff.measure_launch(frames, stamps, trig, SPEED_MPS, CameraGeometry())
    assert not result.accepted
    assert result.status in ("ball_stayed", "ball_not_seen", "edge_of_search")


def test_one_dropped_frame_is_read_through():
    frames, stamps, trig = make_clip(4.0, 14.0)
    keep = [i for i in range(len(frames)) if i != trig + 2]
    frames, stamps = frames[keep], stamps[keep]
    result = ff.measure_launch(frames, stamps, trig, SPEED_MPS, CameraGeometry())
    assert result.accepted, result.status
    assert result.hla_axis_deg == pytest.approx(4.0, abs=0.3)


def test_dropped_frames_are_refused():
    frames, stamps, trig = make_clip(drop_after=TRIGGER + 3)
    result = ff.measure_launch(frames, stamps, trig, SPEED_MPS, CameraGeometry())
    assert not result.accepted
    assert result.status == "frames_dropped"


def test_short_clip_is_refused():
    frames, stamps, trig = make_clip()
    # The flight starts before the quiet frames end: nothing to subtract.
    result = ff.measure_launch(
        frames[:30], stamps[:30], ff.QUIET_FRAMES, SPEED_MPS, CameraGeometry()
    )
    assert result.status == "clip_too_short"


@pytest.mark.parametrize("speed", [0.0, -3.0, float("nan")])
def test_needs_a_ball_speed(speed):
    frames, stamps, trig = make_clip()
    assert ff.measure_launch(frames, stamps, trig, speed, CameraGeometry()).status == "no_speed"


def test_mismatched_timestamps_are_a_bad_clip():
    frames, stamps, trig = make_clip()
    assert (
        ff.measure_launch(frames, stamps[:-1], trig, SPEED_MPS, CameraGeometry()).status
        == "bad_clip"
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"focal_px": 0.0},
        {"ball_distance_m": -1.0},
        {"height_above_ball_m": float("nan")},
        {"roll_deg": float("inf")},
    ],
)
def test_geometry_is_validated(kwargs):
    with pytest.raises(ValueError):
        CameraGeometry(**kwargs)


def test_resting_ball_hint_narrows_the_search():
    frames, _stamps, _trig = make_clip()
    quiet = frames[:12].astype(np.float32).mean(axis=0)
    _disc(quiet, 260.0, 228.0, 7.5, 60.0)  # a brighter decoy elsewhere in the zone
    assert ff.find_resting_ball(quiet).u == pytest.approx(260.0, abs=1.0)
    hinted = ff.find_resting_ball(quiet, hint=BALL_UV)
    assert hinted.u == pytest.approx(BALL_UV[0], abs=1.0)
    assert hinted.v == pytest.approx(BALL_UV[1], abs=1.0)


def test_measure_clip_reads_a_saved_clip(tmp_path):
    frames, stamps, trig = make_clip(5.0, 12.0)
    np.savez(
        tmp_path / "frames.npz",
        frames=frames,
        sensor_timestamp_ns=stamps,
        pre_trigger_count=trig + 1,
    )
    (tmp_path / "metadata.json").write_text(json.dumps({"trigger_timestamp": 1795207154.5}))
    result = ff.measure_clip(tmp_path, SPEED_MPS, CameraGeometry())
    assert result.accepted
    assert result.hla_axis_deg == pytest.approx(5.0, abs=0.3)
    assert ff.clip_trigger_timestamp(tmp_path) == pytest.approx(1795207154.5)
    as_dict = result.to_dict()
    assert as_dict["status"] == "ok" and isinstance(as_dict["vla_deg"], float)


def test_missing_clip_is_a_status_not_an_exception(tmp_path):
    result = ff.measure_clip(tmp_path / "nope", SPEED_MPS, CameraGeometry())
    assert not result.accepted
    assert result.status.startswith("clip_unreadable")
    assert ff.clip_trigger_timestamp(tmp_path / "nope") is None


def test_a_faster_camera_fits_more_frames_in_the_same_window():
    frames, stamps, trig = make_clip(3.0, 14.0, frames=75, fps=300.0)
    result = ff.measure_launch(frames, stamps, trig, SPEED_MPS, CameraGeometry())
    assert result.accepted, result.status
    assert result.hla_axis_deg == pytest.approx(3.0, abs=0.3)
    assert result.vla_deg == pytest.approx(14.0, abs=0.4)
    assert result.moving_frames > 12  # 230 fps gives ~12 in the same 53 ms


# --- prepared ahead of the radar (the Pi's latency split) ---------------------


@pytest.mark.parametrize(
    "clip_kwargs",
    [
        {"hla_deg": 4.0, "vla_deg": 15.0},
        {"hla_deg": -9.0, "vla_deg": 28.0},
        {"flies": False, "still_club": True},
        {"drop_after": TRIGGER + 3},
        {"ball": False},
    ],
)
def test_prepared_clip_takes_any_speed_and_matches_measure_launch(clip_kwargs):
    """Nothing speed-dependent is cached: one preparation serves any radar speed."""
    frames, stamps, trig = make_clip(**clip_kwargs)
    geometry = CameraGeometry()
    prepared = ff.prepare_launch(frames, stamps, trig, focal_px=geometry.focal_px)
    for speed in (SPEED_MPS, 41.0):
        assert ff.finish_launch(prepared, speed, geometry) == ff.measure_launch(
            frames, stamps, trig, speed, geometry
        )


def test_preparation_reports_clips_that_cannot_be_fitted():
    frames, stamps, trig = make_clip()
    assert ff.prepare_launch(frames, stamps[:-1], trig, focal_px=535.0).status == "bad_clip"
    short = ff.prepare_launch(frames[:30], stamps[:30], ff.QUIET_FRAMES, focal_px=535.0)
    assert short.status == "clip_too_short" and short.quiet_mean is not None
    frames, stamps, trig = make_clip(ball=False)
    blank = ff.prepare_launch(frames, stamps, trig, focal_px=535.0)
    assert blank.status in (None, "no_resting_ball")  # noise may still look like a ball


def test_finish_checks_the_speed_before_the_clip_like_measure_launch():
    frames, stamps, trig = make_clip()
    bad = ff.prepare_launch(frames, stamps[:-1], trig, focal_px=535.0)
    assert ff.finish_launch(bad, 0.0, CameraGeometry()).status == "no_speed"
    assert ff.finish_launch(bad, SPEED_MPS, CameraGeometry()).status == "bad_clip"


def test_a_clip_prepared_for_another_focal_length_is_refused():
    frames, stamps, trig = make_clip()
    prepared = ff.prepare_launch(frames, stamps, trig, focal_px=520.0)
    with pytest.raises(ValueError):
        ff.finish_launch(prepared, SPEED_MPS, CameraGeometry(focal_px=535.0))


def _three_index_sample(maps, frame_idx, u, v):
    """The bilinear sampler as first written (maps[k, v, u] gathers)."""
    _count, height, width = maps.shape
    inside = (u >= 0) & (u < width - 1) & (v >= 0) & (v < height - 1)
    u = np.clip(u, 0, width - 1.001)
    v = np.clip(v, 0, height - 1.001)
    u0 = np.floor(u).astype(np.intp)
    v0 = np.floor(v).astype(np.intp)
    fu, fv = u - u0, v - v0
    k = np.broadcast_to(frame_idx, u.shape)
    value = (
        maps[k, v0, u0] * (1 - fu) * (1 - fv)
        + maps[k, v0, u0 + 1] * fu * (1 - fv)
        + maps[k, v0 + 1, u0] * (1 - fu) * fv
        + maps[k, v0 + 1, u0 + 1] * fu * fv
    )
    return np.where(inside, value, 0.0)


def test_flat_gather_sampler_gives_the_same_values():
    rng = np.random.default_rng(3)
    maps = rng.random((5, 40, 60), dtype=np.float32) * 30
    frame_idx = np.arange(5)
    u = rng.uniform(-5, 65, (7, 9, 5))  # some samples outside on every side
    v = rng.uniform(-5, 45, (7, 9, 5))
    assert np.array_equal(
        ff._sample(maps, frame_idx, u, v), _three_index_sample(maps, frame_idx, u, v)
    )


def _whole_grid_best(screen, score, grids):
    """The search as first written: every cell scored exactly, the first best taken."""
    del screen
    values = score(*np.meshgrid(*grids, indexing="ij"))
    index = np.unravel_index(int(np.argmax(values)), values.shape)
    return tuple(int(i) for i in index), float(values[index])


LENS = Lens(640, 400, 541.0, 540.0, 317.0, 206.0, -0.31, 0.12, 0.0008, -0.0006, -0.02)


@pytest.mark.parametrize(
    "clip_kwargs, speed, geometry",
    [
        ({"hla_deg": 3.0, "vla_deg": 14.0}, 50.0, CameraGeometry()),
        ({"hla_deg": 3.0, "vla_deg": 14.0}, 50.0, CameraGeometry(roll_deg=-2.5, lens=LENS)),
        ({"hla_deg": -35.0, "vla_deg": 8.0}, 50.0, CameraGeometry(lens=LENS)),  # leaves the frame
        ({"speed_mps": 12.0, "frames": 66, "vla_deg": 30.0}, 12.0, CameraGeometry(lens=LENS)),
        ({"visible_frames": 3}, 60.0, CameraGeometry()),  # little to find: many near-ties
        ({"flies": False, "still_club": True}, 40.0, CameraGeometry(lens=LENS)),
    ],
    ids=["plain", "roll and lens", "sideways", "chip", "faded", "no flight"],
)
def test_the_fast_search_picks_what_the_whole_grid_does(monkeypatch, clip_kwargs, speed, geometry):
    """To the last bit: cell, score and so every angle of the fit."""
    frames, stamps, trig = make_clip(**clip_kwargs)
    prepared = ff.prepare_launch(frames, stamps, trig, focal_px=geometry.focal_px)
    fast = ff.finish_launch(prepared, speed, geometry)
    monkeypatch.setattr(ff, "best_cell", _whole_grid_best)
    assert ff.finish_launch(prepared, speed, geometry) == fast


@pytest.mark.parametrize("lens", [None, LENS])
def test_rough_scores_stay_well_inside_the_margin(lens):
    """The skipped cells rest on this: no rough score is under by the margin."""
    frames, stamps, trig = make_clip(4.0, 20.0)
    prepared = ff.prepare_launch(frames, stamps, trig, focal_px=535.0)
    geometry = CameraGeometry(roll_deg=1.5, lens=lens)
    camera = CameraModel(geometry, WIDTH, HEIGHT, prepared.ball)
    seen = []

    def watch(screen, score, grids):
        whole = score(*np.meshgrid(*grids, indexing="ij"))
        seen.append(float((whole - screen.scores(grids)).max()) / screen.margin)
        return best_cell(screen, score, grids)

    r0, _r1, c0, _c1 = prepared.window
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ff, "best_cell", watch)
        ff.fit_flight(prepared.maps, prepared.times_s, camera, SPEED_MPS, origin=(r0, c0))
    assert len(seen) == 3
    assert max(seen) < 0.2


def test_a_search_with_nothing_in_it_still_answers():
    maps = np.zeros((4, 30, 40), dtype=np.float32)
    camera = CameraModel(CameraGeometry(), 40, 30, RestingBall(20.0, 15.0, 8.0, 40.0))
    _best, score, on_edge = ff.fit_flight(maps, np.arange(4) * 0.004, camera, SPEED_MPS)
    assert score == 0.0 and on_edge


def test_blob_maps_are_made_once_and_are_the_same_made_ahead(monkeypatch):
    frames, stamps, trig = make_clip(33.0, 14.0, 0.004)  # needs the recovery search
    cold = ff.prepare_launch(frames, stamps, trig, focal_px=535.0)
    warm = ff.prepare_launch(frames, stamps, trig, focal_px=535.0)
    ff.warm_launch(warm)
    expected = ff.finish_launch(cold, SPEED_MPS, CameraGeometry())
    assert expected.method == "recovery"

    def no_more(*_args, **_kwargs):
        raise AssertionError("a map was made again")

    monkeypatch.setattr(ff, "blob_map", no_more)
    assert ff.finish_launch(warm, SPEED_MPS, CameraGeometry()) == expected
    ff.finish_launch_without_speed(warm, CameraGeometry())


def test_warming_a_clip_that_cannot_be_fitted_does_nothing():
    frames, stamps, trig = make_clip()
    ff.warm_launch(ff.prepare_launch(frames, stamps[:-1], trig, focal_px=535.0))


def test_lens_offsets_match_to_real_and_stay_float32():
    du = np.linspace(-300, 300, 50, dtype=np.float32)
    dv = np.linspace(180, -180, 50, dtype=np.float32)
    u, v = LENS.offsets_to_real(du, dv, shift=(320.0, 200.0), origin=(7, 3))
    assert u.dtype == v.dtype == np.float32
    exact_u, exact_v = LENS.to_real(du.astype(float) + 320.0, dv.astype(float) + 200.0)
    assert np.allclose(u, exact_u - 7, atol=5e-4) and np.allclose(v, exact_v - 3, atol=5e-4)


# -- the recovery search (garage round 2026-12-19) --------------------------------


@pytest.mark.parametrize(
    "hla, vla, impact_s",
    [(-36.0, 6.0, 0.003), (33.0, 14.0, 0.004), (3.0, 12.0, -0.010)],
    ids=["shank left", "shank right", "gone 10 ms before the trigger"],
)
def test_the_recovery_search_reads_what_the_standard_one_cannot(hla, vla, impact_s):
    frames, stamps, trig = make_clip(hla, vla, impact_s)
    prepared = ff.prepare_launch(frames, stamps, trig, focal_px=CameraGeometry().focal_px)
    standard, _ = ff._search_launch(
        prepared,
        ff._camera_for(prepared, CameraGeometry()),
        ff._standard_frames(prepared),
        SPEED_MPS,
        ff.STANDARD_SEARCH,
    )
    assert not standard.accepted

    result = ff.measure_launch(frames, stamps, trig, SPEED_MPS, CameraGeometry())

    assert result.accepted, result.status
    assert result.method == "recovery"
    assert result.hla_axis_deg == pytest.approx(hla, abs=1.0)
    assert result.vla_deg == pytest.approx(vla, abs=1.0)


def test_a_shot_the_standard_search_reads_never_reaches_the_recovery(monkeypatch):
    def fail(*_args):
        raise AssertionError("recovery ran")

    monkeypatch.setattr(ff, "_recover_launch", fail)
    frames, stamps, trig = make_clip()
    result = ff.measure_launch(frames, stamps, trig, SPEED_MPS, CameraGeometry())
    assert result.accepted
    assert result.method == "standard"


def test_a_lit_stick_beside_the_ball_is_not_taken_for_it():
    """The brightest spot was an alignment stick; the ball is the spot that left."""
    frames, stamps, trig = make_clip(4.0, 14.0)
    lit = frames.astype(np.float32)
    for frame in lit:
        _disc(frame, 450.0, 230.0, 7.0, 90.0)
    frames = np.clip(lit, 0, 255).astype(np.uint8)
    # the brightest spot alone is the stick ...
    quiet = frames[: ff.QUIET_FRAMES].astype(np.float32).mean(axis=0)
    assert ff.find_resting_ball(quiet).u == pytest.approx(450.0, abs=2.0)
    # ... but the clip's resting ball is the spot that left
    prepared = ff.prepare_launch(frames, stamps, trig, focal_px=CameraGeometry().focal_px)
    assert prepared.ball.u == pytest.approx(BALL_UV[0], abs=2.0)
    assert prepared.ball_left

    result = ff.measure_launch(frames, stamps, trig, SPEED_MPS, CameraGeometry())

    assert result.accepted, result.status
    assert result.ball_u == pytest.approx(BALL_UV[0], abs=2.0)
    assert result.hla_axis_deg == pytest.approx(4.0, abs=0.7)


def _add(frames, u, v, radius, level, *, until=None):
    """A bright disc in every frame (or up to ``until``)."""
    lit = frames.astype(np.float32)
    for k, frame in enumerate(lit):
        if until is None or k < until:
            _disc(frame, u, v, radius, level)
    return np.clip(lit, 0, 255).astype(np.uint8)


def test_the_balls_reflection_below_it_is_not_taken_for_it():
    """2026-12-23: the recorder's hint sat on the ball's reflection in the floor,
    30 px below it, a fainter spot that also goes at impact."""
    frames, stamps, trig = make_clip(4.0, 14.0)
    frames = _add(frames, BALL_UV[0], BALL_UV[1] + 30, 5.0, 15.0, until=trig + 1)
    hint = (BALL_UV[0], BALL_UV[1] + 30)
    prepared = ff.prepare_launch(frames, stamps, trig, focal_px=535.0, ball_hint=hint)
    assert prepared.ball.u == pytest.approx(BALL_UV[0], abs=1.0)
    assert prepared.ball.v == pytest.approx(BALL_UV[1], abs=1.0)
    assert prepared.ball_left


def test_a_hint_far_off_the_ball_does_not_hold_the_search_there():
    """A hint 45 px off (nothing but noise near it) still finds the ball."""
    frames, stamps, trig = make_clip(4.0, 14.0)
    prepared = ff.prepare_launch(
        frames, stamps, trig, focal_px=535.0, ball_hint=(BALL_UV[0] - 45, BALL_UV[1] + 10)
    )
    assert prepared.ball.u == pytest.approx(BALL_UV[0], abs=1.0)
    assert prepared.ball_left


def test_a_bright_still_spot_loses_to_the_struck_ball():
    """2026-12-23: the lit end of a lamp stand's leg (small, brighter than the
    ball, never moves) was the brightest spot in 34 of 78 clips."""
    frames, stamps, trig = make_clip(-3.0, 12.0)
    frames = _add(frames, 500.0, 218.0, 4.0, 120.0)
    prepared = ff.prepare_launch(frames, stamps, trig, focal_px=535.0)
    assert prepared.ball.u == pytest.approx(BALL_UV[0], abs=1.0)


def test_a_teed_ball_leaves_its_tee_behind():
    """The empty tee stays under a teed ball's spot; the ball's own spot goes."""
    frames, stamps, trig = make_clip(2.0, 12.0)
    lit = frames.astype(np.float32)
    for frame in lit:  # a thin peg from under the ball down to the mat
        frame[
            int(BALL_UV[1]) + 8 : int(BALL_UV[1]) + 20, int(BALL_UV[0]) - 1 : int(BALL_UV[0]) + 2
        ] += 40
    frames = np.clip(lit, 0, 255).astype(np.uint8)
    prepared = ff.prepare_launch(frames, stamps, trig, focal_px=535.0)
    assert prepared.ball.u == pytest.approx(BALL_UV[0], abs=1.0)
    assert prepared.ball.v == pytest.approx(BALL_UV[1], abs=1.5)
    assert prepared.ball_left


def test_a_brighter_spot_gone_long_before_the_strike_loses_to_the_ball():
    """A brighter spot that also vanishes is not the ball when its spot emptied
    well before the strike: a glint on the clubhead at address, gone at the
    takeaway (Dec 19 16:54 clip 39, dark from 11 frames before the trigger)."""
    frames, stamps, trig = make_clip(-3.0, 12.0)
    frames = _add(frames, 500.0, 218.0, 6.0, 120.0, until=trig - 12)
    quiet = frames[: ff.QUIET_FRAMES].astype(np.float32).mean(axis=0)
    glint = [c for c in ff.rest_candidates(frames, quiet, trig) if abs(c.ball.u - 500.0) < 2]

    assert glint and glint[0].departed and not glint[0].ball_like  # it would have won
    assert ff.choose_resting_ball(frames, quiet, trig).u == pytest.approx(BALL_UV[0], abs=1.0)


def test_a_brighter_streak_gone_at_the_strike_loses_to_the_ball():
    """The same with a glint shaped like a streak, not a ball, that goes as the
    club comes through."""
    frames, stamps, trig = make_clip(-3.0, 12.0)
    lit = frames.astype(np.float32)
    for frame in lit[: trig + 1]:
        frame[216:221, 488:513] += 120.0  # 25 x 5 px
    frames = np.clip(lit, 0, 255).astype(np.uint8)
    quiet = frames[: ff.QUIET_FRAMES].astype(np.float32).mean(axis=0)
    streak = [c for c in ff.rest_candidates(frames, quiet, trig) if abs(c.ball.u - 500.0) < 6]

    assert streak and streak[0].departed and not streak[0].ball_like
    assert ff.choose_resting_ball(frames, quiet, trig).u == pytest.approx(BALL_UV[0], abs=1.0)


def test_a_brighter_round_spot_gone_at_the_strike_loses_to_the_last_balls_place():
    """A lamp's spot, round and brighter than the ball, covered at impact: with
    the last swing's ball known, the ball that left there is this swing's."""
    frames, stamps, trig = make_clip(-3.0, 12.0)
    frames = _add(frames, 420.0, 226.0, 6.0, 150.0, until=trig)
    quiet = frames[: ff.QUIET_FRAMES].astype(np.float32).mean(axis=0)

    assert ff.choose_resting_ball(frames, quiet, trig).u == pytest.approx(420.0, abs=2.0)
    near = ff.choose_resting_ball(frames, quiet, trig, previous=(BALL_UV[0] + 6, BALL_UV[1]))
    assert near.u == pytest.approx(BALL_UV[0], abs=1.0)
    # the monitor moved: nothing left near the old spot, so the old rule stands
    far = ff.choose_resting_ball(frames, quiet, trig, previous=(250.0, 226.0))
    assert far.u == pytest.approx(420.0, abs=2.0)


def test_with_no_ball_gone_the_previous_balls_spot_wins():
    """A waggle (the ball stays): not the brightest spot, the one where the
    last swing's ball rested."""
    frames, stamps, trig = make_clip(ball=True, flies=False)
    frames = _add(frames, 500.0, 218.0, 4.0, 120.0)
    quiet = frames[: ff.QUIET_FRAMES].astype(np.float32).mean(axis=0)
    assert ff.choose_resting_ball(frames, quiet, trig).u == pytest.approx(500.0, abs=1.5)
    near = ff.choose_resting_ball(frames, quiet, trig, previous=(BALL_UV[0] + 12, BALL_UV[1]))
    assert near.u == pytest.approx(BALL_UV[0], abs=1.0)


def _with_a_glint_on_a_downward_path(frames, stamps, trig):
    """A very bright spot in four frames, where a ball launched 3 deg down would be."""
    prepared = ff.prepare_launch(frames, stamps, trig, focal_px=CameraGeometry().focal_px)
    camera = ff._camera_for(prepared, CameraGeometry())
    times = (stamps.astype(np.int64) - int(stamps[trig])) / 1e9
    u, v, _travel = camera.flight(
        np.radians(-5.0), np.radians(-3.0), np.array(-0.005), times, SPEED_MPS
    )
    lit = frames.astype(np.float32)
    for i in range(trig + 3, trig + 7):
        _disc(lit[i], float(u[i]), float(v[i]), 5.0, 220.0)
    return np.clip(lit, 0, 255).astype(np.uint8)


def test_a_glint_on_a_downward_path_does_not_hide_the_ball(monkeypatch):
    """2026-12-19: with the ball moved on the mat, fast shots fitted a glint at -3 deg."""
    monkeypatch.setattr(ff, "_recover_launch", lambda *_args: None)
    frames, stamps, trig = make_clip(2.0, 12.0)
    dim = np.clip(frames.astype(np.float32) * 0.5, 0, 255).astype(np.uint8)
    frames = _with_a_glint_on_a_downward_path(dim, stamps, trig)
    prepared = ff.prepare_launch(frames, stamps, trig, focal_px=CameraGeometry().focal_px)
    standard, _ = ff._search_launch(
        prepared,
        ff._camera_for(prepared, CameraGeometry()),
        ff._standard_frames(prepared),
        SPEED_MPS,
        ff.STANDARD_SEARCH,
    )
    assert not standard.accepted
    assert standard.vla_deg < -1.0

    result = ff.measure_launch(frames, stamps, trig, SPEED_MPS, CameraGeometry())

    assert result.accepted, result.status
    assert result.method == "rising"
    assert result.hla_axis_deg == pytest.approx(2.0, abs=0.7)
    assert result.vla_deg == pytest.approx(12.0, abs=1.0)


# -- a fast ball that fades (garage round 2026-12-23) ------------------------------

FAST_MPS = 67.0  # 150 mph
# struck before the standard search's earliest impact, as on 2026-12-23, so
# only the recovery search can read it
EARLY_IMPACT_S = -0.008


@pytest.mark.parametrize("hla, vla", [(4.0, 9.0), (-3.5, 6.0), (-1.0, 14.0)])
def test_a_fast_ball_that_fades_after_six_frames_is_read(hla, vla):
    frames, stamps, trig = make_clip(hla, vla, EARLY_IMPACT_S, speed_mps=FAST_MPS, visible_frames=6)

    result = ff.measure_launch(frames, stamps, trig, FAST_MPS, CameraGeometry())

    assert result.accepted, result.status
    assert result.method == "recovery_faded"
    assert result.hla_axis_deg == pytest.approx(hla, abs=0.2)
    # the centre fit allows for gravity, which the synthetic flight leaves out
    assert result.vla_deg == pytest.approx(vla, abs=0.5)
    assert result.track_rms_px is not None and result.track_rms_px < 0.6


def test_a_fast_ball_seen_in_too_few_frames_stays_unread():
    frames, stamps, trig = make_clip(4.0, 9.0, EARLY_IMPACT_S, speed_mps=FAST_MPS, visible_frames=4)

    result = ff.measure_launch(frames, stamps, trig, FAST_MPS, CameraGeometry())

    assert not result.accepted


def test_a_fast_ball_seen_throughout_keeps_the_plain_reading():
    frames, stamps, trig = make_clip(4.0, 9.0, 0.002, speed_mps=FAST_MPS)

    result = ff.measure_launch(frames, stamps, trig, FAST_MPS, CameraGeometry())

    assert result.accepted
    assert result.method == "standard"


# -- an early trigger (stress test, 2026-12-23) ------------------------------


def test_a_ball_struck_well_after_an_early_trigger_is_searched_where_it_left():
    """A slow swing fires the motion trigger early: struck 17 ms after it, the
    flight is outside the impact search (-6..+10 ms) and the fit fails. Given
    the frame the clip check saw the spot empty in, the search is made there."""
    frames, stamps, trig = make_clip(4.0, 14.0, impact_s=0.017)
    plain = ff.measure_launch(frames, stamps, trig, SPEED_MPS, CameraGeometry())
    departure = trig + 4  # 17 ms at 230 fps: the spot is empty from t+4

    prepared = ff.prepare_launch(
        frames, stamps, trig, focal_px=CameraGeometry().focal_px, departure_index=departure
    )
    result = ff.finish_launch(prepared, SPEED_MPS, CameraGeometry())

    assert not (plain.accepted and plain.hla_axis_deg == pytest.approx(4.0, abs=0.3))
    assert prepared.trigger_index == trig and prepared.shifted.trigger_shift_frames == 3
    assert result.accepted, result.status
    assert result.hla_axis_deg == pytest.approx(4.0, abs=0.3)
    assert result.vla_deg == pytest.approx(14.0, abs=0.4)
    assert result.impact_ms == pytest.approx(17.0, abs=2.0)  # from the clip's own trigger


def test_a_ball_that_left_at_the_trigger_is_searched_as_before():
    frames, stamps, trig = make_clip(4.0, 14.0)

    prepared = ff.prepare_launch(
        frames, stamps, trig, focal_px=CameraGeometry().focal_px, departure_index=trig + 1
    )

    assert prepared.shifted is None and prepared.trigger_index == trig


def test_an_accepted_reading_around_the_trigger_is_kept(monkeypatch):
    """The search around the departure runs only when the trigger's is not accepted."""
    frames, stamps, trig = make_clip(4.0, 14.0)
    prepared = ff.prepare_launch(
        frames, stamps, trig, focal_px=CameraGeometry().focal_px, departure_index=trig + 5
    )
    plain = ff.finish_launch(replace(prepared, shifted=None), SPEED_MPS, CameraGeometry())

    result = ff.finish_launch(prepared, SPEED_MPS, CameraGeometry())

    assert plain.accepted and result == plain
