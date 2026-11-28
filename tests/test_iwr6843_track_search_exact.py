"""The ball-track search gives the same tracks as the loops it replaced.

The search was sped up without changing any result: detections are found for
every loop sharing a range window at once, and RANSAC scores its draws on
arrays instead of one line at a time. The functions under ``reference_`` here
are those loops as they were (2026-11-28, before the change); every value the
search returns must equal theirs exactly, floats to the last bit, because the
ball speed and launch angles are read off these tracks.
"""

from __future__ import annotations

import numpy as np
import pytest

from openflight.iwr6843 import tracking
from openflight.iwr6843.tracking import (
    BALL_FULL_SWING_MS,
    BALL_GATES_M,
    BALL_MAX_LINES,
    BALL_MIN_MS,
    BALL_PEAK_MIN_SEP_BINS,
    BALL_PEAKS_PER_GATE,
    FAST_SUPPORT_FRAC,
    FAST_TRACK_MS,
    MAX_RADIAL_ACCEL,
    SPEED_BOUNDS_MS,
    BallTrack,
    Geometry,
)

N_FRAMES, N_LOOPS, N_BINS = 16, 12, 53
# The ball capture profile: three stored range windows across the 16 frames.
WINDOW_STARTS = (20,) + (32,) * 7 + (47,) * 8


def geometry(*, windowed: bool = True) -> Geometry:
    return Geometry(
        n_frames=N_FRAMES,
        chirps_per_frame=2 * N_LOOPS,
        n_tx=2,
        n_rx=4,
        n_samples=N_BINS if windowed else 128,
        frame_period_s=0.003,
        trigger_frame=0,
        loop_period_s=135e-6,
        range_fft_size=128 if windowed else None,
        range_bin_starts=WINDOW_STARTS if windowed else None,
        range_bin_counts=(N_BINS,) * N_FRAMES if windowed else None,
        frame_time_offsets_s=tuple(0.003 * frame for frame in range(N_FRAMES))
        if windowed
        else None,
    )


def scene(seed: int, *, windowed: bool = True, movers=((48.0, 1.7, 80.0), (31.0, 1.6, 200.0))):
    """An MTI cube with movers (speed m/s, first range m, power) over noise, and its geometry."""
    rng = np.random.default_rng(seed)
    geo = geometry(windowed=windowed)
    n_bins = geo.n_samples
    power = rng.exponential(1.0, size=(N_FRAMES * N_LOOPS, n_bins))
    for speed_ms, first_m, peak in movers:
        for row in range(N_FRAMES * N_LOOPS):
            frame, loop = divmod(row, N_LOOPS)
            position = (first_m + speed_ms * geo.loop_time(frame, loop)) / geo.range_res_m
            local = position - geo.frame_bin_start(frame if windowed else None)
            centre = int(round(local))
            for offset in (-1, 0, 1):
                if 0 <= centre + offset < n_bins:
                    falloff = 1.0 / (1.0 + 3.0 * abs(centre + offset - local))
                    power[row, centre + offset] += peak * falloff * rng.uniform(0.6, 1.4)
    mti = np.zeros((N_FRAMES, 2, N_LOOPS, 4, n_bins), dtype=complex)
    mti[:, 0, :, 0, :] = np.sqrt(power).reshape(N_FRAMES, N_LOOPS, n_bins)
    return mti, geo


# --- the loops as they were -------------------------------------------------


def reference_gate_peaks(gate, snr_min, count, min_sep):
    base = float(np.median(gate)) + 1e-12
    inner = gate[1:-1]
    local = (
        np.flatnonzero((inner >= gate[:-2]) & (inner >= gate[2:]) & (inner / base > snr_min)) + 1
    )
    picked = []
    for index in local[np.argsort(gate[local])[::-1]]:
        if all(abs(int(index) - other) >= min_sep for other in picked):
            picked.append(int(index))
            if len(picked) == count:
                break
    return picked


def reference_subbin(row, j, lo, hi):
    peak = float(j)
    if lo < j < hi - 1:
        y_0, y_1, y_2 = row[j - 1], row[j], row[j + 1]
        den = y_0 - 2 * y_1 + y_2
        if den < 0 and abs((y_0 - y_2) / (2 * den)) < 1:
            peak += (y_0 - y_2) / (2 * den)
    return peak


def reference_detections(
    power, geo, snr_min=4.0, max_range_m=None, gates_m=BALL_GATES_M, peaks_per_gate=1
):
    """Loop by loop, gate by gate; a fixed-window dump's strongest peaks gate by gate."""
    res = geo.range_res_m
    n_loops = geo.n_loops
    loops_idx, bins = [], []
    if peaks_per_gate == 1 and geo.range_bin_starts is None:
        for lo_m, hi_m in gates_m:
            if max_range_m is not None:
                hi_m = min(hi_m, max_range_m)
            if hi_m <= lo_m:
                continue
            g_lo = max(int(lo_m / res) - geo.range_bin_start, 0)
            g_hi = min(int(hi_m / res) - geo.range_bin_start, power.shape[1] - 2)
            if g_hi - g_lo < 3:
                continue
            gate = power[:, g_lo:g_hi]
            base = np.median(gate, axis=1) + 1e-12
            idx = np.argmax(gate, axis=1)
            snr = gate[np.arange(len(power)), idx] / base
            for i in np.nonzero(snr > snr_min)[0]:
                loops_idx.append(i)
                bins.append(
                    geo.range_bin_start + reference_subbin(power[i], g_lo + int(idx[i]), g_lo, g_hi)
                )
        return np.asarray(loops_idx), np.asarray(bins)
    for row_index, row in enumerate(power):
        if geo.range_bin_starts is not None:
            frame = row_index // n_loops
            start, count = geo.frame_bin_start(frame), geo.frame_bin_count(frame)
        else:
            start, count = geo.range_bin_start, power.shape[1]
        for lo_m, hi_m in gates_m:
            if max_range_m is not None:
                hi_m = min(hi_m, max_range_m)
            if hi_m <= lo_m:
                continue
            g_lo = max(int(lo_m / res) - start, 0)
            g_hi = min(int(hi_m / res) - start, count - 2)
            if g_hi - g_lo < 3:
                continue
            gate = row[g_lo:g_hi]
            if peaks_per_gate > 1:
                for local in reference_gate_peaks(
                    gate, snr_min, peaks_per_gate, BALL_PEAK_MIN_SEP_BINS
                ):
                    loops_idx.append(row_index)
                    bins.append(start + reference_subbin(row, g_lo + local, g_lo, g_hi))
                continue
            base = np.median(gate) + 1e-12
            idx = int(np.argmax(gate))
            if gate[idx] / base <= snr_min:
                continue
            loops_idx.append(row_index)
            bins.append(start + reference_subbin(row, g_lo + idx, g_lo, g_hi))
    return np.asarray(loops_idx), np.asarray(bins)


def reference_times(geo, loops_idx):
    n_loops = geo.n_loops
    return np.array([geo.loop_time(i // n_loops, i % n_loops) for i in loops_idx])


def reference_track(line, times, bins, res, tol):
    n_inl, slope, icpt, rms, t_first, t_last = line
    inl = np.abs(bins - (slope * times + icpt)) < tol
    quad = None
    if inl.sum() >= 10:
        q2, q1, q0 = np.polyfit(times[inl], bins[inl], 2)
        if abs(2.0 * q2 * res) < MAX_RADIAL_ACCEL:
            quad = (float(q2), float(q1), float(q0))
    return BallTrack(
        speed_ms=slope * res,
        slope_bins=slope,
        intercept_bins=icpt,
        rms_bins=rms,
        n_inliers=n_inl,
        t_first=t_first,
        t_last=t_last,
        low_confidence=bool(rms >= 0.45 or (t_last - t_first) < 0.012),
        quad_bins=quad,
    )


def reference_find_ball(
    mti,
    geo,
    *,
    iterations=2500,
    seed=1,
    max_range_m=None,
    min_ball_ms=FAST_TRACK_MS,
    gates_m=BALL_GATES_M,
    speed_bounds_ms=SPEED_BOUNDS_MS,
    time_window_s=None,
    leading_fast_wins=False,
):
    power = tracking.loop_power(mti)
    loops_idx, bins = reference_detections(power, geo, max_range_m=max_range_m, gates_m=gates_m)
    if loops_idx.size < 8:
        return None
    res = geo.range_res_m
    times = reference_times(geo, loops_idx)
    if time_window_s is not None:
        keep = (times >= time_window_s[0]) & (times <= time_window_s[1])
        if keep.sum() < 8:
            return None
        times, bins = times[keep], bins[keep]
    tol = 1.2 if geo.n_samples >= 128 else 0.8
    rng = np.random.default_rng(seed)
    best = None
    best_fast = None
    for _ in range(iterations):
        i, j = rng.choice(times.size, 2, replace=False)
        d_t = times[i] - times[j]
        if abs(d_t) < 3e-3:
            continue
        slope = (bins[i] - bins[j]) / d_t
        if not speed_bounds_ms[0] <= slope * res <= speed_bounds_ms[1]:
            continue
        icpt = bins[i] - slope * times[i]
        inliers = np.abs(bins - (slope * times + icpt)) < tol
        n_new = int(inliers.sum())
        if n_new < 8:
            continue
        beats_best = best is None or n_new > best[0]
        beats_fast = slope * res >= min_ball_ms and (best_fast is None or n_new > best_fast[0])
        if not (beats_best or beats_fast):
            continue
        design = np.vstack([times[inliers], np.ones(n_new)]).T
        (sl2, ic2), *_ = np.linalg.lstsq(design, bins[inliers], rcond=None)
        if not speed_bounds_ms[0] <= sl2 * res <= speed_bounds_ms[1]:
            continue
        resid = bins[inliers] - (sl2 * times[inliers] + ic2)
        rms = float(np.sqrt((resid**2).mean()))
        cand = (n_new, sl2, ic2, rms, float(times[inliers].min()), float(times[inliers].max()))
        if beats_best:
            best = cand
        if sl2 * res >= min_ball_ms and (best_fast is None or n_new > best_fast[0]):
            best_fast = cand
    if best is None:
        return None
    pick = best
    if best_fast is not None and best[1] * res < min_ball_ms:
        supported = best_fast[0] >= FAST_SUPPORT_FRAC * best[0]
        leaves_first = (
            best_fast[0] >= tracking.LEADING_FAST_MIN_INLIERS
            and best_fast[5] - best_fast[4] >= tracking.LEADING_FAST_MIN_SPAN_S
            and best_fast[4] < best[4]
        )
        if supported or (leading_fast_wins and leaves_first):
            pick = best_fast
    return reference_track(pick, times, bins, res, tol)


def reference_best_line(times, bins, res, rng, iterations, speed_bounds_ms, tol):
    best = None
    if times.size < 8:
        return None
    for _ in range(iterations):
        i, j = rng.choice(times.size, 2, replace=False)
        d_t = times[i] - times[j]
        if abs(d_t) < 3e-3:
            continue
        slope = (bins[i] - bins[j]) / d_t
        if not speed_bounds_ms[0] <= slope * res <= speed_bounds_ms[1]:
            continue
        icpt = bins[i] - slope * times[i]
        inliers = np.abs(bins - (slope * times + icpt)) < tol
        n_new = int(inliers.sum())
        if n_new < 8 or (best is not None and n_new <= best[0]):
            continue
        design = np.vstack([times[inliers], np.ones(n_new)]).T
        (sl2, ic2), *_ = np.linalg.lstsq(design, bins[inliers], rcond=None)
        if not speed_bounds_ms[0] <= sl2 * res <= speed_bounds_ms[1]:
            continue
        resid = bins[inliers] - (sl2 * times[inliers] + ic2)
        best = (
            n_new,
            float(sl2),
            float(ic2),
            float(np.sqrt((resid**2).mean())),
            float(times[inliers].min()),
            float(times[inliers].max()),
        )
    return best


def reference_find_lines(
    mti,
    geo,
    *,
    iterations=2500,
    seed=1,
    max_range_m=None,
    gates_m=BALL_GATES_M,
    speed_bounds_ms=SPEED_BOUNDS_MS,
    max_lines=BALL_MAX_LINES,
    peaks_per_gate=BALL_PEAKS_PER_GATE,
):
    power = tracking.loop_power(mti)
    loops_idx, bins = reference_detections(
        power, geo, max_range_m=max_range_m, gates_m=gates_m, peaks_per_gate=peaks_per_gate
    )
    if loops_idx.size < 8:
        return []
    res = geo.range_res_m
    times = reference_times(geo, loops_idx)
    tol = 1.2 if geo.n_samples >= 128 else 0.8
    rng = np.random.default_rng(seed)
    left = np.ones(times.size, dtype=bool)
    lines = []
    for _ in range(max_lines):
        line = reference_best_line(
            times[left], bins[left], res, rng, iterations, speed_bounds_ms, tol
        )
        if line is None:
            break
        track = reference_track(line, times[left], bins[left], res, tol)
        lines.append(track)
        left &= np.abs(bins - (track.slope_bins * times + track.intercept_bins)) >= tol
    return lines


def reference_find_ball_any_club(mti, geo, *, max_range_m=None):
    lines = reference_find_lines(mti, geo, max_range_m=max_range_m)
    for floor in (BALL_MIN_MS, BALL_FULL_SWING_MS):
        single = reference_find_ball(
            mti, geo, max_range_m=max_range_m, min_ball_ms=floor, leading_fast_wins=True
        )
        if single is not None:
            lines.append(single)
    return tracking.pick_ball(lines, geo.range_res_m, BALL_GATES_M[0][0])


# --- the RANSAC draws -------------------------------------------------------


@pytest.mark.parametrize("n", [*range(2, 40), 64, 257, 1000, 1152, 1500, 5000, 20_001])
def test_pairs_drawn_at_once_are_the_pairs_choice_draws_one_by_one(n):
    """Same pairs in the same order, and the generator left in the same state."""
    one_by_one, at_once = np.random.default_rng(n), np.random.default_rng(n)

    reference = tracking._draw_pairs_one_by_one(one_by_one, n, 300)
    batched = tracking._draw_pairs_at_once(at_once, n, 300)

    assert np.array_equal(batched[0], reference[0])
    assert np.array_equal(batched[1], reference[1])
    assert at_once.bit_generator.state == one_by_one.bit_generator.state
    assert np.all(batched[0] != batched[1])


def test_this_numpy_passes_the_check_that_guards_the_batched_draws():
    tracking._pairs_at_once_match.cache_clear()

    assert tracking._pairs_at_once_match() is True


def test_a_numpy_that_draws_differently_falls_back_to_choice_itself(monkeypatch):
    """If ``choice`` ever changes its sampling, the tracks must not change with it."""
    mti, geo = scene(7)
    expected = reference_find_ball_any_club(mti, geo)

    def drifted(rng, n, count):
        first, second = tracking._draw_pairs_one_by_one(np.random.default_rng(99), n, count)
        rng.integers(0, 2, size=3 * count)  # consumes the stream differently, too
        return second, first

    monkeypatch.setattr(tracking, "_draw_pairs_at_once", drifted)
    tracking._pairs_at_once_match.cache_clear()
    try:
        assert tracking._pairs_at_once_match() is False
        assert tracking.find_ball_any_club(mti, geo) == expected
    finally:
        tracking._pairs_at_once_match.cache_clear()


def reference_candidates(times, bins, res, rng, iterations, speed_bounds_ms, tol):
    """Every draw worth scoring, one at a time: (slope, intercept, inliers)."""
    candidates = []
    for _ in range(iterations):
        i, j = rng.choice(times.size, 2, replace=False)
        d_t = times[i] - times[j]
        if abs(d_t) < 3e-3:
            continue
        slope = (bins[i] - bins[j]) / d_t
        if not speed_bounds_ms[0] <= slope * res <= speed_bounds_ms[1]:
            continue
        icpt = bins[i] - slope * times[i]
        inliers = np.abs(bins - (slope * times + icpt)) < tol
        candidates.append((slope, icpt, int(inliers.sum())))
    return candidates


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("speed_bounds_ms", [SPEED_BOUNDS_MS, (15.0, 60.0)])
def test_every_scored_draw_is_the_draw_the_loop_scored(seed, speed_bounds_ms):
    """Which draws are scored (3 ms apart, inside the speed bounds), their
    lines and their inlier counts, in draw order."""
    mti, geo = scene(seed)
    power = tracking.loop_power(mti)
    loops_idx, bins = reference_detections(power, geo, peaks_per_gate=BALL_PEAKS_PER_GATE)
    times = reference_times(geo, loops_idx)
    res = geo.range_res_m

    slopes, icpts, counts = tracking._line_candidates(
        times, bins, res, np.random.default_rng(seed), 2500, speed_bounds_ms, 0.8
    )

    reference = reference_candidates(
        times, bins, res, np.random.default_rng(seed), 2500, speed_bounds_ms, 0.8
    )
    assert len(reference) > 200
    assert slopes.tolist() == [slope for slope, _icpt, _count in reference]
    assert icpts.tolist() == [icpt for _slope, icpt, _count in reference]
    assert counts.tolist() == [count for _slope, _icpt, count in reference]


# --- detections -------------------------------------------------------------


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("peaks_per_gate", [1, BALL_PEAKS_PER_GATE])
@pytest.mark.parametrize("max_range_m", [None, 4.35])
def test_windowed_detections_match_the_loop_by_loop_search(seed, peaks_per_gate, max_range_m):
    mti, geo = scene(seed)
    power = tracking.loop_power(mti)

    loops_idx, bins = tracking._detections(
        power, geo, max_range_m=max_range_m, peaks_per_gate=peaks_per_gate
    )
    reference_idx, reference_bins = reference_detections(
        power, geo, max_range_m=max_range_m, peaks_per_gate=peaks_per_gate
    )

    assert loops_idx.size > 100
    assert np.array_equal(loops_idx, reference_idx)
    assert np.array_equal(bins, reference_bins)


@pytest.mark.parametrize("seed", range(3))
@pytest.mark.parametrize("peaks_per_gate", [1, BALL_PEAKS_PER_GATE])
def test_detections_match_on_a_dump_with_one_fixed_window(seed, peaks_per_gate):
    mti, geo = scene(seed, windowed=False)
    power = tracking.loop_power(mti)

    loops_idx, bins = tracking._detections(power, geo, peaks_per_gate=peaks_per_gate)
    reference_idx, reference_bins = reference_detections(power, geo, peaks_per_gate=peaks_per_gate)

    assert loops_idx.size > 100
    assert np.array_equal(loops_idx, reference_idx)
    assert np.array_equal(bins, reference_bins)


def test_a_scene_with_nothing_above_the_noise_gives_no_detections():
    geo = geometry()
    power = np.ones((N_FRAMES * N_LOOPS, N_BINS))

    loops_idx, bins = tracking._detections(power, geo, peaks_per_gate=BALL_PEAKS_PER_GATE)

    assert loops_idx.size == 0 and bins.size == 0
    assert tracking.find_lines(None, geo, power=power) == []


# --- the tracks -------------------------------------------------------------

SCENES = [
    {},  # the ball and a stronger, slower clubhead
    {"movers": ((62.0, 1.7, 60.0),)},  # a fast ball alone
    {"movers": ((27.5, 1.7, 90.0), (24.0, 1.5, 150.0))},  # a soft shot over the flying tee
    {"movers": ()},  # noise only
    {"windowed": False},
]


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("kwargs", SCENES)
def test_every_line_in_the_gates_matches_the_one_at_a_time_search(seed, kwargs):
    mti, geo = scene(seed, **kwargs)

    assert tracking.find_lines(mti, geo) == reference_find_lines(mti, geo)


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("kwargs", SCENES)
@pytest.mark.parametrize("floor", [FAST_TRACK_MS, BALL_FULL_SWING_MS])
@pytest.mark.parametrize("leading", [False, True])
def test_the_single_peak_search_matches_for_each_speed_floor(seed, kwargs, floor, leading):
    mti, geo = scene(seed, **kwargs)

    track = tracking.find_ball(mti, geo, min_ball_ms=floor, leading_fast_wins=leading)

    assert track == reference_find_ball(mti, geo, min_ball_ms=floor, leading_fast_wins=leading)


@pytest.mark.parametrize("seed", range(3))
def test_the_club_search_arguments_match_too(seed):
    """Other gates, speed bounds, a time window and a range limit: the club estimator's use."""
    mti, geo = scene(seed, movers=((30.0, 1.0, 150.0), (48.0, 1.7, 80.0)))
    kwargs = {
        "gates_m": ((0.9, 2.2),),
        "speed_bounds_ms": (15.0, 60.0),
        "time_window_s": (0.0, 0.03),
        "max_range_m": 2.0,
        "min_ball_ms": 20.0,
        "iterations": 600,
        "seed": 5,
    }

    assert tracking.find_ball(mti, geo, **kwargs) == reference_find_ball(mti, geo, **kwargs)


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("kwargs", SCENES)
@pytest.mark.parametrize("max_range_m", [None, 4.35])
def test_the_ball_search_matches_the_search_it_replaced(seed, kwargs, max_range_m):
    mti, geo = scene(seed, **kwargs)

    track = tracking.find_ball_any_club(mti, geo, max_range_m=max_range_m)

    assert track == reference_find_ball_any_club(mti, geo, max_range_m=max_range_m)


def test_the_scenes_do_hold_a_ball():
    """Guards the comparisons above against agreeing on nothing."""
    mti, geo = scene(0)

    track = tracking.find_ball_any_club(mti, geo)

    assert track is not None
    assert track.speed_ms == pytest.approx(48.0, abs=1.5)
    assert track.n_inliers >= 28


@pytest.mark.parametrize("block", [1, 64, 10_000_000])
def test_the_scoring_block_size_changes_nothing(monkeypatch, block):
    mti, geo = scene(2)
    expected = reference_find_ball_any_club(mti, geo)

    monkeypatch.setattr(tracking, "RANSAC_BLOCK_VALUES", block)

    assert tracking.find_ball_any_club(mti, geo) == expected
