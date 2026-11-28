"""Doppler ball speed (openflight.iwr6843.doppler_speed) on synthetic captures.

The simulator below is written from first principles and shares nothing with
the estimator: for every chirp it builds the FMCW beat signal of each
reflector in the time domain (the echo delay changes during the chirp, so
range-Doppler coupling and range migration come out by themselves), takes the
same unwindowed 128-point FFT the firmware does, staggers the three TX in
time, gives each (TX, RX) channel its own antenna phase, adds static clutter
and receiver noise, keeps the capture profile's moving 53-bin windows and
packs the result as 8-bit I/Q with the reference packer. The estimator's
wavelength and bin-following phase are derived separately in the module; the
speed tests fail if either is wrong.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from openflight.iwr6843.doppler_speed import (
    STATUS_MISMATCH,
    STATUS_NO_TRACK,
    STATUS_OK,
    STATUS_UNSUPPORTED,
    STATUS_WEAK_TONE,
    ChirpProfile,
    doppler_ball_speed,
)
from openflight.iwr6843.dump import (
    SAMPLE_RANGE_FFT_IQ8_VARIABLE_TIMED,
    TEMP_REPORT_KEYS,
    pack_dump,
    parse_dump,
)
from openflight.iwr6843.tracking import RANGE_SPAN_M, BallTrack

REPO_ROOT = Path(__file__).resolve().parents[1]
BALL_CONFIG = REPO_ROOT / "config" / "iwr6843_l3dump_ball_16f3ms_53bin_iq8.cfg"

C = 299_792_458.0
# profileCfg 0 60.0 7 3 38 0 0 100 1 128 4000 / frameCfg 0 2 12 0 3 1 0
F_START_HZ = 60.0e9
IDLE_S = 7e-6
ADC_START_S = 3e-6
RAMP_S = 38e-6
SLOPE_HZ_S = 100e12
N_ADC = 128
FS_HZ = 4.0e6
N_TX = 3
N_RX = 4
N_LOOPS = 12
FRAME_PERIOD_S = 3e-3
N_FRAMES = 16
N_BINS = 53
WINDOW_STARTS = (20,) + (32,) * 7 + (47,) * 8  # phaseCaptureCfg 20 53 1 32 53 7 47 53 ...
CHIRP_S = IDLE_S + RAMP_S
ADC_CENTRE_S = IDLE_S + ADC_START_S + 0.5 * N_ADC / FS_HZ  # after the chirp's start
F_CENTRE_HZ = F_START_HZ + SLOPE_HZ_S * (ADC_START_S + 0.5 * N_ADC / FS_HZ)
PIPELINE_BIN_M = RANGE_SPAN_M / N_ADC  # the bin size the range-walk track is fitted in
TRUE_BIN_M = C / (2.0 * SLOPE_HZ_S * N_ADC / FS_HZ)

BALL_AMPLITUDE = 450.0  # counts in the peak bin, as the saved swings show (300-600)
NOISE_RMS = 180.0  # counts per range sample; the profile's measured floor is ~150
START_BIN = 42.0  # where the saved dumps find the ball in their first frame


def _reflector(range_at, amplitude: float, phases: np.ndarray) -> np.ndarray:
    """Range FFT of one reflector for the whole capture: [frames, chirps, rx, 128].

    ``range_at(t)`` is its range in metres at absolute time ``t``. ``phases``
    [tx, rx] is its antenna phase per channel (its direction never changes).
    """
    chirp = np.arange(N_TX * N_LOOPS)
    ramp_start = (
        np.arange(N_FRAMES)[:, None] * FRAME_PERIOD_S + chirp[None, :] * CHIRP_S + IDLE_S
    )  # [frames, chirps]
    in_ramp = ADC_START_S + np.arange(N_ADC) / FS_HZ  # [samples]
    delay = 2.0 * range_at(ramp_start[..., None] + in_ramp) / C
    beat_phase = (
        2.0
        * np.pi
        * (F_START_HZ * delay + SLOPE_HZ_S * in_ramp * delay - 0.5 * SLOPE_HZ_S * delay**2)
    )
    spectrum = np.fft.fft(np.exp(1j * beat_phase), axis=-1) * (amplitude / N_ADC)
    channel = np.exp(1j * phases)[chirp % N_TX]  # [chirps, rx]
    return spectrum[:, :, None, :] * channel[None, :, :, None]


def synth_capture(
    speed_ms: float | None,
    *,
    accel_ms2: float = 0.0,
    amplitude: float = BALL_AMPLITUDE,
    noise_rms: float = NOISE_RMS,
    slow_mover_bins: tuple[float, ...] = (),
    seed: int = 0,
) -> bytes:
    """One capture in the saved ball profile's wire format (16 frames, IQ8).

    ``speed_ms`` None leaves the ball out. ``slow_mover_bins`` adds strong
    reflectors drifting at 0.3 m/s (a person, a swaying net) at those bins.
    """
    rng = np.random.default_rng(seed)
    cube = np.zeros((N_FRAMES, N_TX * N_LOOPS, N_RX, N_ADC), dtype=complex)

    def random_phases() -> np.ndarray:
        return rng.uniform(-np.pi, np.pi, (N_TX, N_RX))

    # Static clutter along the ball's path, at fractional bins so its
    # unwindowed sidelobes spread over the whole window, as real walls do.
    static = ((44.3, 2500.0), (57.6, 700.0), (71.2, 900.0), (93.4, 2800.0))
    for clutter_bin, clutter_amplitude in static:
        cube += _reflector(
            lambda t, r=clutter_bin * TRUE_BIN_M: np.full_like(t, r),
            clutter_amplitude,
            random_phases(),
        )
    # A strong static value in one bin that every frame's window holds: it
    # sets the packer's 8-bit scale to the firmware's 128 counts per step, so
    # the ball is three to four steps tall, as recorded.
    cube[..., 60] += 16200.0
    for mover_bin in slow_mover_bins:
        cube += _reflector(lambda t, r=mover_bin * TRUE_BIN_M: r + 0.3 * t, 1500.0, random_phases())
    if speed_ms is not None:
        r0 = START_BIN * TRUE_BIN_M
        cube += _reflector(
            lambda t: r0 + speed_ms * t + 0.5 * accel_ms2 * t**2, amplitude, random_phases()
        )
    cube += (rng.standard_normal(cube.shape) + 1j * rng.standard_normal(cube.shape)) * (
        noise_rms / np.sqrt(2.0)
    )
    stored = np.zeros((N_FRAMES, N_TX * N_LOOPS, N_RX, N_BINS), dtype=complex)
    for frame, start in enumerate(WINDOW_STARTS):
        stored[frame] = cube[frame, ..., start : start + N_BINS]
    return pack_dump(
        stored,
        n_tx=N_TX,
        version=7,
        frame_period_us=int(FRAME_PERIOD_S * 1e6),
        sample_fmt=SAMPLE_RANGE_FFT_IQ8_VARIABLE_TIMED,
        range_bin_starts=WINDOW_STARTS,
        range_bin_counts=(N_BINS,) * N_FRAMES,
        frame_time_offsets_us=tuple(int(i * FRAME_PERIOD_S * 1e6) for i in range(N_FRAMES)),
        temperature_report=dict.fromkeys(TEMP_REPORT_KEYS, 0),
    )


def range_walk_track(
    speed_ms: float, *, speed_error_ms: float = 0.0, t_first: float = 0.006, last_bin: float = 88.0
) -> BallTrack:
    """The range-walk fit a tracker would hand over for ``synth_capture``.

    The line is the ball's apparent bin on the pipeline's clock (chirp start
    times): its range when the ADC window is half done, plus the range-Doppler
    coupling that puts a receding target ``v*f/slope`` further out than it is.
    ``speed_error_ms`` tilts the line about the middle of its span, the way a
    noisy fit is wrong.
    """
    slope_true = speed_ms / TRUE_BIN_M
    coupling_bins = speed_ms * F_CENTRE_HZ / SLOPE_HZ_S / TRUE_BIN_M
    intercept_true = START_BIN + slope_true * ADC_CENTRE_S + coupling_bins
    t_last = min((last_bin - intercept_true) / slope_true, (N_FRAMES - 1) * FRAME_PERIOD_S + 1.5e-3)
    t_mid = 0.5 * (t_first + t_last)
    slope = (speed_ms + speed_error_ms) / TRUE_BIN_M
    intercept = intercept_true + (slope_true - slope) * t_mid
    return BallTrack(
        speed_ms=slope * PIPELINE_BIN_M,
        slope_bins=slope,
        intercept_bins=intercept,
        rms_bins=0.25,
        n_inliers=40,
        t_first=t_first,
        t_last=t_last,
        low_confidence=False,
    )


@pytest.fixture(scope="module")
def captures() -> dict[float, bytes]:
    """One synthetic swing per test speed (built once: the simulator is the slow part)."""
    return {speed: synth_capture(speed, seed=int(speed)) for speed in (40.0, 55.0, 75.0)}


def test_profile_matches_the_capture_config():
    profile = ChirpProfile.from_cfg(BALL_CONFIG)
    assert profile == ChirpProfile()
    assert profile.chirp_period_s == pytest.approx(45e-6)
    assert profile.loop_period_s(3) == pytest.approx(135e-6)
    assert profile.sampled_bandwidth_hz == pytest.approx(3.2e9)
    assert profile.range_bin_m == pytest.approx(0.046843, abs=1e-6)
    # the sampled ramp runs 60.3 to 63.5 GHz; phase follows its middle
    assert profile.phase_frequency_hz == pytest.approx(61.8875e9)
    assert profile.wavelength_m == pytest.approx(4.8442e-3, abs=1e-7)
    assert profile.ambiguity_ms(3) == pytest.approx(17.941, abs=1e-3)


def test_profile_without_a_profile_line_is_an_error(tmp_path):
    config = tmp_path / "empty.cfg"
    config.write_text("sensorStop\nframeCfg 0 2 12 0 3 1 0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="profileCfg"):
        ChirpProfile.from_cfg(config)


def test_simulator_packs_the_recorded_format(captures):
    meta, cube = parse_dump(captures[55.0])
    assert (meta["n_frames"], meta["chirps_per_frame"], meta["n_tx"], meta["n_rx"]) == (
        16,
        36,
        3,
        4,
    )
    assert meta["range_bin_starts"] == WINDOW_STARTS
    assert cube.shape == (16, 36, 4, 53)
    # 8-bit steps the size the firmware uses (iq8Scale 128): the ball is ~3.5 steps
    assert all(120 <= scale <= 140 for scale in meta["iq8_scales"])


@pytest.mark.parametrize("speed_ms", [40.0, 55.0, 75.0])
def test_recovers_speed_within_a_tenth_of_a_metre_per_second(captures, speed_ms):
    result = doppler_ball_speed(captures[speed_ms], range_walk_track(speed_ms))

    assert result.status == STATUS_OK
    assert result.trusted
    assert result.speed_ms == pytest.approx(speed_ms, abs=0.1)
    assert result.speed_mph == pytest.approx(speed_ms * 2.237, abs=0.25)
    assert result.n_frames_used >= 6
    assert result.frame_scatter_ms < 0.1
    assert result.coherence > 0.5
    assert result.contrast_db > 10.0
    # the result is self-describing: fold + alias * ambiguity is the speed
    assert result.fold_ms + result.alias_index * result.ambiguity_ms == pytest.approx(
        speed_ms, abs=1.0
    )
    assert result.alias_index == int(speed_ms // result.ambiguity_ms)
    used = [frame for frame in result.frames if frame.used]
    assert len(used) == result.n_frames_used
    assert all(abs(frame.speed_ms - speed_ms) < 0.3 for frame in used)
    # the range walk re-measured from the same frames is the same ball
    assert result.matched_walk_ms == pytest.approx(speed_ms, abs=1.5)
    # frames are in time order and carry the ball's range as it recedes
    assert [frame.t_s for frame in used] == sorted(frame.t_s for frame in used)
    assert all(later.range_m > earlier.range_m for earlier, later in zip(used, used[1:]))


@pytest.mark.parametrize("speed_ms", [40.0, 55.0, 75.0])
@pytest.mark.parametrize("speed_error_ms", [-4.0, -2.0, 2.0, 4.0])
def test_right_alias_when_the_range_walk_is_off(captures, speed_ms, speed_error_ms):
    track = range_walk_track(speed_ms, speed_error_ms=speed_error_ms)
    assert track.speed_ms == pytest.approx(speed_ms + speed_error_ms, abs=0.1)

    result = doppler_ball_speed(captures[speed_ms], track)

    assert result.status == STATUS_OK
    assert result.alias_index == int(speed_ms // result.ambiguity_ms)
    assert result.speed_ms == pytest.approx(speed_ms, abs=0.1)
    assert result.range_walk_delta_ms == pytest.approx(-speed_error_ms, abs=0.2)


def test_range_walk_too_far_off_is_not_trusted(captures):
    # 7 m/s is inside half the ambiguity, so the nearest alias is still the
    # true one, but nothing separates it from the next alias any more.
    result = doppler_ball_speed(captures[55.0], range_walk_track(55.0, speed_error_ms=7.0))

    assert result.status == STATUS_MISMATCH
    assert not result.trusted
    assert result.speed_ms == pytest.approx(55.0, abs=0.2)
    # the ball's own range steps side with the Doppler speed, not the line
    assert result.matched_walk_ms == pytest.approx(55.0, abs=2.0)


def test_noise_reports_low_quality():
    raw = synth_capture(None, seed=5)

    result = doppler_ball_speed(raw, range_walk_track(55.0))

    assert result.status == STATUS_WEAK_TONE
    assert not result.trusted
    assert result.speed_ms is None
    assert result.n_frames_used < 3
    considered = [frame for frame in result.frames if frame.reason != "outside_window"]
    assert len(considered) >= 8
    assert np.median([frame.coherence for frame in considered]) < 0.25


def test_ball_too_weak_to_see_is_not_trusted():
    raw = synth_capture(55.0, amplitude=40.0, seed=6)

    result = doppler_ball_speed(raw, range_walk_track(55.0))

    assert result.status == STATUS_WEAK_TONE
    assert result.speed_ms is None


def test_track_through_slow_reflectors_is_not_a_ball():
    """A line the tracker drew through clutter: coherent, but there at all times.

    The saved sessions hold such lines (the golfer's clutter joined to the
    swaying net reads 117-125 mph). Each reflector creeps at 0.3 m/s, so its
    tone sits at a blind speed and, by frequency alone, passes for a ball at
    53.8 m/s. Contrast against the same bins in other frames rejects it.
    """
    raw = synth_capture(None, slow_mover_bins=tuple(np.arange(47.5, 92.0, 3.0)), seed=7)

    result = doppler_ball_speed(raw, range_walk_track(52.4))

    assert not result.trusted
    assert result.status == STATUS_WEAK_TONE
    assert result.speed_ms is None
    assert result.near_static_alias
    rejected = [frame for frame in result.frames if frame.reason == "low_contrast"]
    assert len(rejected) >= 8
    assert np.median([frame.coherence for frame in rejected]) > 0.4
    assert np.median([frame.contrast_db for frame in rejected]) < 4.0


def test_ball_at_a_blind_speed_survives_static_removal():
    """53.8 m/s (120 mph) repeats its phase every loop: a per-burst mean would erase it."""
    blind = 3 * ChirpProfile().ambiguity_ms(3)
    raw = synth_capture(blind, seed=8)

    result = doppler_ball_speed(raw, range_walk_track(blind))

    assert result.status == STATUS_OK
    assert result.near_static_alias
    assert result.speed_ms == pytest.approx(blind, abs=0.1)


def test_slowing_ball_reports_the_span_average_and_its_trend():
    accel = -80.0  # several times drag, so the trend is unmistakable
    raw = synth_capture(60.0, accel_ms2=accel, seed=9)
    # the line a tracker fits is the average speed over the flight it saw
    track = range_walk_track(58.4, t_first=0.006, last_bin=80.0)
    t_mid = 0.5 * (track.t_first + track.t_last)

    result = doppler_ball_speed(raw, track)

    assert result.status == STATUS_OK
    assert result.t_ref_s == pytest.approx(t_mid)
    assert result.speed_ms == pytest.approx(60.0 + accel * t_mid, abs=0.15)
    assert result.slope_ms2 == pytest.approx(accel, abs=20.0)
    assert result.speed_ms_at(track.t_first) == pytest.approx(60.0 + accel * track.t_first, abs=0.4)


def test_max_range_drops_the_far_frames(captures):
    track = range_walk_track(55.0)
    full = doppler_ball_speed(captures[55.0], track)
    limited = doppler_ball_speed(captures[55.0], track, max_range_m=3.3)

    assert limited.status == STATUS_OK
    assert limited.n_frames_used < full.n_frames_used
    dropped = [frame for frame in limited.frames if frame.reason == "beyond_max_range"]
    assert dropped and all(frame.speed_ms is None for frame in dropped)
    assert all(frame.range_m <= 3.3 for frame in limited.frames if frame.used)
    assert limited.speed_ms == pytest.approx(55.0, abs=0.15)


def test_accepts_an_already_parsed_dump(captures):
    track = range_walk_track(40.0)
    from_bytes = doppler_ball_speed(captures[40.0], track)
    from_parsed = doppler_ball_speed(parse_dump(captures[40.0]), track)

    assert from_parsed.speed_ms == pytest.approx(from_bytes.speed_ms, abs=1e-9)
    assert from_parsed.status == from_bytes.status


def test_no_track_and_approaching_track_have_no_speed(captures):
    assert doppler_ball_speed(captures[55.0], None).status == STATUS_NO_TRACK
    approaching = BallTrack(
        speed_ms=-30.0,
        slope_bins=-640.0,
        intercept_bins=80.0,
        rms_bins=0.2,
        n_inliers=40,
        t_first=0.0,
        t_last=0.03,
        low_confidence=False,
    )
    result = doppler_ball_speed(captures[55.0], approaching)
    assert result.status == STATUS_NO_TRACK
    assert result.speed_ms is None


def test_raw_adc_dump_is_skipped_explicitly():
    rng = np.random.default_rng(1)
    cube = rng.standard_normal((4, 24, 4, 128)) * 50.0 + 0j
    raw = pack_dump(cube, n_tx=2, version=3, frame_period_us=6000)

    result = doppler_ball_speed(raw, range_walk_track(55.0))

    assert result.status == STATUS_UNSUPPORTED
    assert not result.trusted
    assert result.speed_ms is None


def test_result_serialises_for_logging(captures):
    import json

    result = doppler_ball_speed(captures[55.0], range_walk_track(55.0))
    record = json.loads(json.dumps(result.to_dict()))

    assert record["status"] == STATUS_OK
    assert record["trusted"] is True
    assert record["speed_mph"] == pytest.approx(result.speed_mph)
    assert record["range_walk_delta_ms"] == pytest.approx(result.range_walk_delta_ms)
    assert len(record["frames"]) == len(result.frames)
    assert {
        "frame",
        "t_s",
        "range_m",
        "speed_ms",
        "coherence",
        "contrast_db",
        "used",
        "reason",
    } <= set(record["frames"][0])
