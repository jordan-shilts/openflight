"""One capture analysed twice is decoded and searched once, with the same answers.

The swing recorder reads the ball speed (``process_dump``) and then the launch
(``estimate_lcmf_v1``) from each capture. Both used to decode the dump, filter
it and search it for the ball. They now share that work, and LCMF-v1 no longer
runs the line and two-ray fits it never read. Nothing measured may change.
"""

from __future__ import annotations

from dataclasses import asdict

import numpy as np
import pytest

from openflight.iwr6843 import Calibration, doa, estimate_lcmf_v1, lcmf, process_dump, tracking
from openflight.iwr6843.lcmf import prepare_lcmf_capture
from openflight.iwr6843.multipath import leave_one_channel_out_error
from openflight.iwr6843.shot import prepare_shot_dump
from tests.test_iwr6843_pipeline import RADAR_HEIGHT_M, range_snapshot_dump, synth_shot

SPEED_MPH = 45.0 * 2.23694


@pytest.fixture(name="cal")
def _cal():
    cal = Calibration.identity()
    cal.tilt_rad = np.radians(10.4)
    cal.tee_range_m = 1.5
    cal.tee_ball_height_m = RADAR_HEIGHT_M
    cal.meta["radar_height_m"] = RADAR_HEIGHT_M
    return cal


def three_tx_shot(**kwargs) -> bytes:
    """The recorder's kind of capture: three TX, the middle one for sideways."""
    settings = {
        "speed_ms": 45.0,
        "launch_deg": 18.0,
        "n_loops": 12,
        "n_tx": 3,
        "frame_period_us": 4000,
        "trigger_frame": 0,
    }
    return synth_shot(**{**settings, **kwargs})


def count_searches(monkeypatch) -> list:
    """Record every ball search, still running the real one."""
    searches = []
    search = tracking.find_ball_any_club

    def counted(mti, geo, **kwargs):
        searches.append(kwargs)
        return search(mti, geo, **kwargs)

    monkeypatch.setattr(tracking, "find_ball_any_club", counted)
    return searches


# --- the ball track is searched once per capture ----------------------------


def test_speed_then_launch_on_one_prepared_capture_search_for_the_ball_once(cal, monkeypatch):
    raw = three_tx_shot()
    searches = count_searches(monkeypatch)
    prepared = prepare_lcmf_capture(raw)

    shot = process_dump(
        raw,
        cal,
        club="9i",
        prepared=prepared.vertical,
        loop_period_s=prepared.loop_period_s,
        tdm_tau_s=prepared.tdm_tau_s,
    )
    launch = estimate_lcmf_v1(raw, cal, ball_speed_mph=SPEED_MPH, club="9i", prepared=prepared)

    assert shot.ball_found and launch.accepted
    assert len(searches) == 1


def test_sharing_a_prepared_capture_changes_no_number(cal):
    raw = three_tx_shot(image_gain=0.35, noise=4.0)
    alone_shot = process_dump(raw, cal, club="9i")
    alone_launch = estimate_lcmf_v1(raw, cal, ball_speed_mph=SPEED_MPH, club="9i")

    prepared = prepare_lcmf_capture(raw)
    shot = process_dump(
        raw,
        cal,
        club="9i",
        prepared=prepared.vertical,
        loop_period_s=prepared.loop_period_s,
        tdm_tau_s=prepared.tdm_tau_s,
    )
    launch = estimate_lcmf_v1(raw, cal, ball_speed_mph=SPEED_MPH, club="9i", prepared=prepared)

    assert alone_launch.accepted
    assert shot.to_dict() == alone_shot.to_dict()
    assert launch.to_dict() == alone_launch.to_dict()


def test_each_mti_view_and_range_limit_is_searched_on_its_own(cal, monkeypatch):
    searches = count_searches(monkeypatch)
    prepared = prepare_shot_dump(synth_shot())

    for _ in range(2):
        prepared.ball_track("burst", None)
        prepared.ball_track("burst", 4.35)
        prepared.ball_track("window", 4.35)

    assert searches == [{"max_range_m": None}, {"max_range_m": 4.35}, {"max_range_m": 4.35}]


def test_each_asker_gets_its_own_copy_of_the_track():
    prepared = prepare_shot_dump(synth_shot())

    first, second = prepared.ball_track(), prepared.ball_track()

    assert first == second and first is not second
    first.low_confidence = True
    assert prepared.ball_track().low_confidence is False


def test_a_capture_with_no_ball_is_not_searched_again(monkeypatch):
    searches = count_searches(monkeypatch)
    prepared = prepare_shot_dump(synth_shot(amp=0.0))

    assert prepared.ball_track() is None
    assert prepared.ball_track() is None
    assert len(searches) == 1


# --- LCMF-v1 skips the fits it never read -----------------------------------


@pytest.mark.parametrize("policy", ["auto", "positive", "negative"])
def test_stopping_before_the_angle_fits_keeps_all_that_lcmf_reads(cal, policy):
    raw = synth_shot(image_gain=0.35, noise=4.0)

    full = process_dump(raw, cal, club="9i", tdm_sign_policy=policy)
    lean = process_dump(raw, cal, club="9i", tdm_sign_policy=policy, angle_fits=False)

    assert full.fits and full.n_angle_points > 0
    assert lean.track == full.track
    assert lean.quality == full.quality
    assert lean.tdm_sign_used == full.tdm_sign_used
    assert lean.notch_recovered == full.notch_recovered
    assert asdict(lean.geometry) == asdict(full.geometry)
    assert lean.fits == {} and lean.n_angle_points == 0
    assert lean.ball_speed_mph == full.ball_speed_mph
    assert lean.ball_speed_corrected_mph is None


def test_lcmf_asks_for_the_track_without_the_angle_fits(cal, monkeypatch):
    seen = {}
    real = lcmf.process_dump

    def spy(raw, calibration, **kwargs):
        seen.update(kwargs)
        return real(raw, calibration, **kwargs)

    monkeypatch.setattr(lcmf, "process_dump", spy)

    result = estimate_lcmf_v1(synth_shot(), cal, ball_speed_mph=SPEED_MPH, club="9i")

    assert result.accepted
    assert seen["angle_fits"] is False


def test_the_line_fits_and_two_ray_read_one_snapshot_series(cal, monkeypatch):
    calls = []
    real = doa.snapshot_series

    def counted(*args, **kwargs):
        calls.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(doa, "snapshot_series", counted)

    shot = process_dump(synth_shot(image_gain=0.35, noise=4.0), cal, club="9i")

    assert {"free", "tee", "two_ray"} <= set(shot.fits)
    assert len(calls) == 1


def test_angle_points_from_a_given_series_are_the_points_it_builds_itself(cal):
    prepared = prepare_shot_dump(synth_shot(image_gain=0.35, noise=4.0))
    mti, geo, track = prepared.mti(), prepared.geometry, prepared.ball_track()
    series = doa.snapshot_series(mti, track, geo, cal, tdm_sign=1)

    given = doa.angle_points(mti, track, geo, cal, tdm_sign=1, series=series)

    assert len(given) > 8
    assert given == doa.angle_points(mti, track, geo, cal, tdm_sign=1)


# --- the channel search, restructured ---------------------------------------


def reference_channel_estimates(cache, indices, geometry, grid_deg):
    """The channel search as it was: every model flies every angle itself."""
    frames = cache["frame"][indices]
    vectors = cache["vec"][indices]
    range_m = cache["r"][indices]
    estimates, evidence = {}, {}
    for model in lcmf.CHANNEL_MODELS:
        objective = []
        for angle_deg in grid_deg:
            dictionary = lcmf._spatial_dictionary(
                model, np.radians(angle_deg), range_m, geometry, geometry["tdm_tau_s"]
            )
            errors = leave_one_channel_out_error(vectors, dictionary)
            objective.append(lcmf._frame_objective(errors, frames, 1e3))
        objective = np.asarray(objective)
        estimates[f"channel_{model}_deg"] = lcmf._refine_grid(grid_deg, objective)
        evidence[f"channel_{model}_deg"] = lcmf.grid_curvature(objective)
    return estimates, evidence


@pytest.mark.parametrize("seed", range(3))
def test_the_channel_search_gives_the_angles_of_the_search_it_replaced(cal, monkeypatch, seed):
    captured = {}
    real = lcmf._channel_estimates

    def capture(cache, indices, geometry, grid_deg):
        captured.update(cache=cache, indices=indices, geometry=geometry, grid_deg=grid_deg)
        return real(cache, indices, geometry, grid_deg)

    monkeypatch.setattr(lcmf, "_channel_estimates", capture)
    raw = range_snapshot_dump(three_tx_shot(image_gain=0.35, noise=4.0, seed=seed), n_bins=80)
    result = estimate_lcmf_v1(raw, cal, ball_speed_mph=SPEED_MPH, club="9i")
    assert result.accepted

    estimates, evidence = real(**captured)
    reference = reference_channel_estimates(**captured)

    assert (estimates, evidence) == reference
    assert all(value is not None for value in evidence.values())


def test_frame_objectives_are_the_single_objective_row_by_row():
    rng = np.random.default_rng(4)
    frames = np.repeat(np.arange(3, 14), [4, 4, 3, 4, 1, 4, 2, 4, 4, 4, 3])
    errors = rng.exponential(0.3, size=(101, frames.size))
    errors[5, 7] = 5e4  # above the ceiling
    errors[9, 0] = 0.0  # below the floor

    together = lcmf._frame_objectives(errors, frames, 1e3)

    one_by_one = [lcmf._frame_objective(row, frames, 1e3) for row in errors]
    assert together.tolist() == one_by_one


@pytest.mark.parametrize("model", ["two8", "four4", "four4_path_tdm"])
@pytest.mark.parametrize("tx_order", ["normal", "reversed"])
def test_a_dictionary_from_shared_signatures_is_the_one_built_alone(model, tx_order):
    geometry = {
        "speed_ms": 45.0,
        "tee_x_m": 1.5,
        "ball_height_m": 0.04,
        "radar_height_m": 0.152,
        "tilt_rad": 0.18,
        "tx_order": tx_order,
        "tdm_tau_s": 90e-6,
    }
    range_m = np.linspace(2.4, 4.4, 37)
    launch_rad = np.radians(11.5)
    signatures = lcmf._path_signatures(launch_rad, range_m, geometry)
    before = [
        array.copy() for array in (signatures.dd, signatures.dg, signatures.gd, signatures.gg)
    ]

    shared = lcmf._spatial_dictionary(
        model, launch_rad, range_m, geometry, geometry["tdm_tau_s"], signatures=signatures
    )

    alone = lcmf._spatial_dictionary(model, launch_rad, range_m, geometry, geometry["tdm_tau_s"])
    assert np.array_equal(shared, alone)
    after = (signatures.dd, signatures.dg, signatures.gd, signatures.gg)
    assert all(np.array_equal(a, b) for a, b in zip(before, after))
