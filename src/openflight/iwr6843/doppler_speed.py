"""Ball speed from the Doppler phase inside each frame's chirp burst.

OFFLINE PROTOTYPE. Nothing in the live path imports this module.

The shot pipeline reads ball speed from the range walk: a line through range
versus time across frames (``tracking.find_ball_any_club``). This module reads
it from phase instead. Inside one frame the same TX fires every loop (135 us
for the 3-TX profiles), and a ball receding at ``v`` advances the echo phase by
``4*pi*v*T/lambda`` per loop. That is unambiguous over only ``lambda/(2*T)``
(17.94 m/s here), so the range-walk speed picks the alias and the phase gives
the fine value.

What the estimator does, per capture:

1. Static clutter is removed per (loop, TX, RX, range bin) with the median
   over frames, which keeps balls at the "blind" speeds (multiples of the
   ambiguity) that a per-burst mean would cancel.
2. The ball crosses 1-2 range bins during one 1.6 ms burst, so each chirp is
   read at the range the track predicts for that chirp's own time (the TX
   stagger included). The firmware's range FFT has no window, so a target at
   fractional bin ``p`` appears in bin ``k`` as
   ``A * D(p - k) * exp(j*pi*(p - k)*(N-1)/N)`` with ``D`` the Dirichlet
   kernel. Multiplying bin ``k`` by ``exp(j*pi*k*(N-1)/N)`` and combining the
   two straddling bins with Dirichlet weights gives one sample per chirp whose
   phase is ``4*pi*f_phase*R/c`` whichever bins it came from, where
   ``f_phase`` is the frequency at the middle of the sampled ramp
   (``ChirpProfile.phase_frequency_hz``). A per-frame search of +/-2 bins
   re-centres the track first, so a range-walk line that is a few m/s off
   still lands on the ball.
3. Each (TX, RX) channel keeps its own unknown antenna phase: the 12 channel
   periodograms over the loops are summed without phase alignment, which is
   the maximum-likelihood combination for unknown per-channel amplitudes.
4. Every frame of the flight shares one fold speed (speed modulo the
   ambiguity) to within about 1 m/s. The frames' spectra are summed to find
   it, each frame is then refined near it, and the alias is the one that
   brings the flight closest to the range-walk speed.
5. Per frame, two quality numbers: ``coherence`` (share of the burst's energy
   in the tone) and ``contrast_db`` (tone power against the same range bins in
   frames where the ball is elsewhere). A ball is in a bin for one frame; a
   golfer, a swaying net or leftover clutter is there in all of them and
   scores about 0 dB.

6. ``matched_walk_ms`` re-measures the range walk from the used frames
   alone (their re-centred ranges against time). It is coarse (a few frames)
   and decides nothing here; it shows which side the ball's own range steps
   take when the Doppler speed and the tracker's line disagree.

The reported ``speed_ms`` is the RADIAL speed averaged over the range-walk
track's own time span (a robust line through the per-frame speeds, read at
the span's midpoint). That is the same quantity the range-walk slope
measures, so the pipeline's cosine factor applies to it unchanged.
"""

from __future__ import annotations

import warnings
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

from openflight.iwr6843.dump import is_range_snapshot, parse_dump
from openflight.iwr6843.shot import geometry_from_header
from openflight.iwr6843.tracking import BallTrack

C_M_S = 299_792_458.0
MS_TO_MPH = 2.237  # the range-walk pipeline's constant, so mph values compare

STATUS_OK = "ok"
STATUS_NO_TRACK = "no_track"
STATUS_UNSUPPORTED = "unsupported_dump"
STATUS_NO_FRAMES = "no_frames"
STATUS_WEAK_TONE = "weak_tone"
STATUS_INCONSISTENT = "inconsistent"
STATUS_MISMATCH = "range_walk_mismatch"

# A frame is read when its burst centre falls inside the track's span, with
# this much slack for the first and last partly-covered bursts.
SPAN_PAD_S = 1.0e-3
MIN_BACKGROUND_FRAMES = 4
MIN_LOOPS = 6
RECENTRE_BINS = 2.0
RECENTRE_STEP_BINS = 0.25
SPECTRUM_POINTS = 256
# Radial speed changes by under 1.5 m/s along a flight (geometry and drag).
REFINE_WINDOW_MS = 2.0
# Reference frames for contrast must be this far in time from the frame under
# test, so the ball has left its bins (26.5 m/s for 5 ms is 2.8 bins).
CONTRAST_MIN_SEPARATION_S = 5.0e-3
CONTRAST_REFERENCE_FRAMES = 6
# Thresholds set on the saved swings of 2026-11-08..20 (see
# scripts/analysis/evaluate_doppler_speed.py). Noise alone scores about 0.15
# coherence. Contrast splits cleanly there: frames on tracks with no ball
# (clutter present at all times) sit at 1 dB median, 5.6 dB at their 95th
# percentile; ball frames at 14 dB median, 11 dB at their 25th. Results do
# not move for any threshold from 5 to 10 dB.
COHERENCE_MIN = 0.25
CONTRAST_MIN_DB = 8.0
MIN_FRAMES = 3
OUTLIER_FLOOR_MS = 0.3
MAX_FRAME_SCATTER_MS = 0.6
# The alias is the nearest one to the range-walk speed, so the two can differ
# by at most half the ambiguity (8.97 m/s). Past this the choice is not safe.
MAX_RANGE_WALK_DELTA_MS = 4.5
# Fold speeds this close to zero are the blind speeds: a static or slow
# reflector reads the same frequency, and only contrast tells it from a ball.
NEAR_STATIC_FOLD_MS = 0.75
# The matched range walk needs this much to be worth reporting.
MATCHED_WALK_MIN_FRAMES = 4
MATCHED_WALK_MIN_SPAN_S = 9.0e-3


@dataclass(frozen=True)
class ChirpProfile:
    """The chirp timing every saved profile shares (profileCfg in config/*.cfg)."""

    start_freq_hz: float = 60.0e9
    idle_time_s: float = 7.0e-6
    adc_start_s: float = 3.0e-6
    ramp_time_s: float = 38.0e-6
    slope_hz_per_s: float = 100.0e12
    n_adc_samples: int = 128
    sample_rate_hz: float = 4.0e6

    @classmethod
    def from_cfg(cls, path: str | Path) -> "ChirpProfile":
        """Read the profileCfg line of a radar config file."""
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if parts and parts[0] == "profileCfg":
                return cls(
                    start_freq_hz=float(parts[2]) * 1e9,
                    idle_time_s=float(parts[3]) / 1e6,
                    adc_start_s=float(parts[4]) / 1e6,
                    ramp_time_s=float(parts[5]) / 1e6,
                    slope_hz_per_s=float(parts[8]) * 1e12,
                    n_adc_samples=int(parts[10]),
                    sample_rate_hz=float(parts[11]) * 1e3,
                )
        raise ValueError(f"no profileCfg line in {path}")

    @property
    def chirp_period_s(self) -> float:
        """Start of one chirp to the start of the next (any TX)."""
        return self.idle_time_s + self.ramp_time_s

    @property
    def sampled_bandwidth_hz(self) -> float:
        """Bandwidth swept while the ADC samples."""
        return self.slope_hz_per_s * self.n_adc_samples / self.sample_rate_hz

    @property
    def range_bin_m(self) -> float:
        """Range FFT bin size, c/(2B): 46.84 mm for the saved profiles."""
        return C_M_S / (2.0 * self.sampled_bandwidth_hz)

    @property
    def bin_phase_step_rad(self) -> float:
        """Phase between adjacent bins of an unwindowed N-point FFT's response."""
        return np.pi * (self.n_adc_samples - 1) / self.n_adc_samples

    @property
    def phase_frequency_hz(self) -> float:
        """Carrier frequency that sets the phase of a bin-followed range sample.

        The first ADC sample sees ``start + slope*adc_start``; following the
        target across bins adds the half-bandwidth term, (N-1)/N of it for an
        N-point FFT.
        """
        first_sample_hz = self.start_freq_hz + self.slope_hz_per_s * self.adc_start_s
        half_band_hz = 0.5 * self.sampled_bandwidth_hz
        return first_sample_hz + half_band_hz * (self.n_adc_samples - 1) / self.n_adc_samples

    @property
    def wavelength_m(self) -> float:
        """Wavelength for Doppler phase: 4.844 mm for the saved profiles."""
        return C_M_S / self.phase_frequency_hz

    def loop_period_s(self, n_tx: int) -> float:
        """Same-TX repeat period inside a burst."""
        return n_tx * self.chirp_period_s

    def ambiguity_ms(self, n_tx: int) -> float:
        """Unambiguous radial-speed span, lambda/(2*T_loop)."""
        return self.wavelength_m / (2.0 * self.loop_period_s(n_tx))


@dataclass(frozen=True)
class FrameSpeed:
    """What one frame's burst says about the ball."""

    frame: int
    t_s: float  # burst centre, on the track's clock
    range_m: float  # re-centred apparent range at the burst centre
    speed_ms: float | None  # radial speed with the alias applied
    coherence: float  # 0..1, share of burst energy in the tone
    contrast_db: float  # tone power against the same bins at other times
    used: bool
    reason: str = ""  # why not used


@dataclass
class DopplerSpeedResult:
    """Doppler ball speed for one capture, with the evidence behind it."""

    status: str
    speed_ms: float | None = None  # radial, averaged over the track's span
    alias_index: int | None = None  # speed = fold + alias_index * ambiguity
    fold_ms: float | None = None  # speed modulo the ambiguity
    ambiguity_ms: float = 0.0
    range_walk_speed_ms: float | None = None
    slope_ms2: float | None = None  # trend of radial speed along the flight
    frame_scatter_ms: float | None = None  # robust sd of frames about the trend
    n_frames_used: int = 0
    coherence: float | None = None  # median over the used frames
    contrast_db: float | None = None  # median over the used frames
    near_static_alias: bool = False
    matched_walk_ms: float | None = None  # range walk of the used frames alone
    t_ref_s: float | None = None  # where speed_ms is read: the span midpoint
    frames: list[FrameSpeed] = field(default_factory=list)

    @property
    def trusted(self) -> bool:
        """Whether speed_ms can stand in for the range-walk speed."""
        return self.status == STATUS_OK

    @property
    def speed_mph(self) -> float | None:
        """Radial speed in mph."""
        return None if self.speed_ms is None else self.speed_ms * MS_TO_MPH

    @property
    def range_walk_delta_ms(self) -> float | None:
        """Doppler minus range-walk radial speed."""
        if self.speed_ms is None or self.range_walk_speed_ms is None:
            return None
        return self.speed_ms - self.range_walk_speed_ms

    def speed_ms_at(self, t_s: float) -> float | None:
        """Radial speed on the fitted trend at time ``t_s``."""
        if self.speed_ms is None or self.slope_ms2 is None or self.t_ref_s is None:
            return self.speed_ms
        return self.speed_ms + self.slope_ms2 * (t_s - self.t_ref_s)

    def to_dict(self) -> dict:
        """JSON-serializable record."""
        record = asdict(self)
        record["speed_mph"] = self.speed_mph
        record["range_walk_delta_ms"] = self.range_walk_delta_ms
        record["trusted"] = self.trusted
        return record


@dataclass
class _Burst:
    """One frame's followed samples and their fold-speed spectrum."""

    frame: int
    t_s: float
    range_bin: float
    energy: float
    spectrum: np.ndarray  # tone power per fold-speed grid point
    reference: np.ndarray | None = None  # same bins, other times (median)


def _dirichlet(offset_bins: np.ndarray, n_fft: int) -> np.ndarray:
    """Unwindowed FFT amplitude response at ``offset_bins`` from the target."""
    return np.sinc(offset_bins) / np.sinc(offset_bins / n_fft)


def _range_cube(meta: dict, cube: np.ndarray, n_fft: int) -> np.ndarray:
    """[frames, loops, tx, rx, n_fft] on absolute bins, NaN where not stored."""
    n_frames, chirps, n_rx, n_stored = cube.shape
    n_tx = meta["n_tx"]
    tdm = cube.reshape(n_frames, chirps // n_tx, n_tx, n_rx, n_stored)
    starts = meta.get("range_bin_starts") or (meta.get("range_bin_start", 0),) * n_frames
    counts = meta.get("range_bin_counts") or (n_stored,) * n_frames
    full = np.full((n_frames, chirps // n_tx, n_tx, n_rx, n_fft), np.nan + 0j)
    for frame in range(n_frames):
        stop = min(starts[frame] + counts[frame], n_fft)
        width = stop - starts[frame]
        if width > 0:
            full[frame, ..., starts[frame] : stop] = tdm[frame, ..., :width]
    return full


def _static_background(full: np.ndarray) -> np.ndarray:
    """Median over frames per (loop, TX, RX, bin); NaN with too few frames.

    Per loop rather than per burst mean: a reflector that drifts the same way
    inside every burst is still static, and is removed whole.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        background = np.nanmedian(full.real, axis=0) + 1j * np.nanmedian(full.imag, axis=0)
    coverage = np.isfinite(full[:, 0, 0, 0, :].real).sum(axis=0)
    background[..., coverage < MIN_BACKGROUND_FRAMES] = np.nan
    return background


def _follow(moving: np.ndarray, bins: np.ndarray, phase_step: float) -> np.ndarray | None:
    """One sample per chirp at fractional ``bins`` [loops, tx] -> [loops, tx, rx].

    None when a needed bin was not stored in this frame.
    """
    n_loops, n_tx, _n_rx, n_fft = moving.shape
    low = np.floor(bins).astype(int)
    if low.min() < 0 or low.max() + 1 >= n_fft:
        return None
    pair = np.stack([low, low + 1], axis=-1)  # [loops, tx, 2]
    weight = _dirichlet(bins[..., None] - pair, n_fft)
    steer = weight * np.exp(1j * phase_step * pair)
    loops = np.arange(n_loops)[:, None, None]
    txs = np.arange(n_tx)[None, :, None]
    picked = moving[loops, txs, :, pair]  # [loops, tx, 2, rx]
    samples = (picked * steer[..., None]).sum(axis=2)
    samples /= np.sqrt((weight**2).sum(axis=2))[..., None]
    return samples if np.isfinite(samples).all() else None


def _recentre(moving: np.ndarray, bins: np.ndarray, phase_step: float) -> float | None:
    """Range offset (bins) that puts the most energy on the followed path."""
    offsets = np.arange(-RECENTRE_BINS, RECENTRE_BINS + 1e-9, RECENTRE_STEP_BINS)
    power = np.full(offsets.size, np.nan)
    for index, offset in enumerate(offsets):
        samples = _follow(moving, bins + offset, phase_step)
        if samples is not None:
            power[index] = float((np.abs(samples) ** 2).sum())
    if not np.isfinite(power).any():
        return None
    best = int(np.nanargmax(power))
    offset = float(offsets[best])
    if 0 < best < offsets.size - 1 and np.isfinite(power[best - 1 : best + 2]).all():
        curve = power[best - 1] - 2.0 * power[best] + power[best + 1]
        if curve < 0:
            offset += RECENTRE_STEP_BINS * 0.5 * (power[best - 1] - power[best + 1]) / curve
    return offset


def _spectrum(samples: np.ndarray) -> np.ndarray:
    """Tone power per fold-speed grid point, summed over the (TX, RX) channels."""
    transformed = np.fft.fft(samples, n=SPECTRUM_POINTS, axis=0)
    return (np.abs(transformed) ** 2).sum(axis=(1, 2))


def _wrap(delta_ms: np.ndarray | float, ambiguity_ms: float):
    """Fold a speed difference into +/- half the ambiguity."""
    return (delta_ms + 0.5 * ambiguity_ms) % ambiguity_ms - 0.5 * ambiguity_ms


def _peak_near(
    spectrum: np.ndarray, centre_ms: float, window_ms: float, ambiguity_ms: float
) -> tuple[float, float] | None:
    """(fold speed, power) of the strongest local peak within the window.

    None when the strongest point sits on the window's edge: that is the skirt
    of something outside it, not a peak.
    """
    n_points = spectrum.size
    step = ambiguity_ms / n_points
    grid = np.arange(n_points) * step
    inside = np.flatnonzero(np.abs(_wrap(grid - centre_ms, ambiguity_ms)) <= window_ms)
    best = int(inside[np.argmax(spectrum[inside])])
    before, at, after = (
        spectrum[(best - 1) % n_points],
        spectrum[best],
        spectrum[(best + 1) % n_points],
    )
    if before > at or after > at:
        return None
    curve = before - 2.0 * at + after
    shift = 0.5 * (before - after) / curve if curve < 0 else 0.0
    return float((best + shift) * step), float(at)


def _robust_line(times: np.ndarray, values: np.ndarray) -> tuple[float, float]:
    """Theil-Sen slope and intercept."""
    first, second = np.triu_indices(times.size, 1)
    slope = float(np.median((values[second] - values[first]) / (times[second] - times[first])))
    return slope, float(np.median(values - slope * times))


def _robust_sd(residuals: np.ndarray) -> float:
    return 1.4826 * float(np.median(np.abs(residuals)))


def _read_bursts(
    full: np.ndarray,
    background: np.ndarray,
    track: BallTrack,
    frame_starts: np.ndarray,
    chirp_offsets: np.ndarray,
    *,
    phase_step: float,
    range_res_m: float,
    max_range_m: float | None,
) -> tuple[list[_Burst], list[FrameSpeed]]:
    """Follow the track through every frame of its span.

    Returns the bursts that could be read and a record for each frame that
    could not (past the range limit, or outside the stored window).
    """
    burst_centre = 0.5 * float(chirp_offsets.max())
    bursts: list[_Burst] = []
    skipped: list[FrameSpeed] = []
    for frame, frame_start in enumerate(frame_starts):
        t_mid = float(frame_start) + burst_centre
        if not track.t_first - SPAN_PAD_S <= t_mid <= track.t_last + SPAN_PAD_S:
            continue
        bins = track.bin_at(frame_start + chirp_offsets)
        centre_bin = float(track.bin_at(t_mid))
        moving = full[frame] - background
        reason = ""
        offset = samples = None
        if max_range_m is not None and float(bins.max()) * range_res_m > max_range_m:
            reason = "beyond_max_range"
        else:
            offset = _recentre(moving, bins, phase_step)
            if offset is not None:
                samples = _follow(moving, bins + offset, phase_step)
            if samples is None:
                reason = "outside_window"
        energy = 0.0 if samples is None else float((np.abs(samples) ** 2).sum())
        if not reason and energy <= 0.0:
            reason = "no_signal"
        if reason:
            skipped.append(
                FrameSpeed(frame, t_mid, centre_bin * range_res_m, None, 0.0, 0.0, False, reason)
            )
            continue
        burst = _Burst(frame, t_mid, centre_bin + offset, energy, _spectrum(samples))
        # The same bins when the ball is somewhere else: what a tone has to beat.
        apart = np.abs(frame_starts - frame_start)
        references = []
        for other in np.argsort(apart):
            if apart[other] < CONTRAST_MIN_SEPARATION_S:
                continue
            other_samples = _follow(full[other] - background, bins + offset, phase_step)
            if other_samples is not None:
                references.append(_spectrum(other_samples))
            if len(references) == CONTRAST_REFERENCE_FRAMES:
                break
        if len(references) >= 2:
            burst.reference = np.median(np.asarray(references), axis=0)
        bursts.append(burst)
    return bursts, skipped


def _frame_speed(
    burst: _Burst, fold: float, alias: int, ambiguity: float, n_loops: int, range_res_m: float
) -> FrameSpeed:
    """One burst's speed near the flight's fold speed, with its quality."""
    range_m = burst.range_bin * range_res_m
    peak = _peak_near(burst.spectrum, fold, REFINE_WINDOW_MS, ambiguity)
    if peak is None:
        return FrameSpeed(burst.frame, burst.t_s, range_m, None, 0.0, 0.0, False, "no_peak")
    peak_fold, peak_power = peak
    speed = fold + float(_wrap(peak_fold - fold, ambiguity)) + alias * ambiguity
    coherence = peak_power / (n_loops * burst.energy)
    contrast_db = float("nan")
    if burst.reference is not None:
        index = int(round(peak_fold / ambiguity * SPECTRUM_POINTS)) % SPECTRUM_POINTS
        contrast_db = float(10.0 * np.log10(peak_power / max(burst.reference[index], 1e-12)))
    reason = ""
    if coherence < COHERENCE_MIN:
        reason = "low_coherence"
    elif np.isnan(contrast_db) or contrast_db < CONTRAST_MIN_DB:  # no reference fails too
        reason = "low_contrast"
    return FrameSpeed(
        burst.frame, burst.t_s, range_m, speed, coherence, contrast_db, not reason, reason
    )


def _fit_flight(frames: list[FrameSpeed]) -> tuple[list[FrameSpeed], float, float, float]:
    """Robust line through the usable frames' speeds; frames far off it are dropped.

    Returns (frames with outliers marked, slope, intercept, scatter about the line).
    """
    good = [item for item in frames if item.used]
    times = np.array([item.t_s for item in good])
    speeds = np.array([item.speed_ms for item in good])
    slope, intercept = _robust_line(times, speeds)
    residuals = speeds - (slope * times + intercept)
    keep = np.abs(residuals) <= max(3.0 * _robust_sd(residuals), OUTLIER_FLOOR_MS)
    if MIN_FRAMES <= int(keep.sum()) < times.size:
        slope, intercept = _robust_line(times[keep], speeds[keep])
        residuals = speeds - (slope * times + intercept)
    else:
        keep = np.ones(times.size, dtype=bool)
    outliers = {item.frame for item, kept in zip(good, keep) if not kept}
    marked = [
        replace(item, used=False, reason="outlier") if item.frame in outliers else item
        for item in frames
    ]
    return marked, slope, intercept, _robust_sd(residuals[keep])


def _matched_walk_ms(used: list[FrameSpeed]) -> float | None:
    """Range-walk speed of the used frames alone, when they span enough time."""
    times = np.array([item.t_s for item in used])
    if len(used) < MATCHED_WALK_MIN_FRAMES or float(np.ptp(times)) < MATCHED_WALK_MIN_SPAN_S:
        return None
    return _robust_line(times, np.array([item.range_m for item in used]))[0]


def doppler_ball_speed(
    dump: bytes | tuple[dict, np.ndarray],
    track: BallTrack | None,
    *,
    profile: ChirpProfile | None = None,
    max_range_m: float | None = None,
) -> DopplerSpeedResult:
    """Radial ball speed from intra-frame Doppler phase along a range-walk track.

    ``dump`` is the capture's bytes or an already parsed ``(meta, cube)``;
    all TX chirps are used, so pass the capture as recorded, not a TX
    projection. ``track`` is the pipeline's range-walk fit for the same
    capture: it says where the ball is in each chirp and which alias the speed
    is in. ``max_range_m`` drops frames past that apparent range (the caller's
    net limit, as ``process_dump`` uses).

    The result's ``status`` is "ok" only when at least three frames carry a
    coherent tone that stands out from the same bins at other times, agree
    with each other, and land within 4.5 m/s of the range-walk speed.
    """
    profile = profile or ChirpProfile()
    if track is None:
        return DopplerSpeedResult(status=STATUS_NO_TRACK)
    meta, cube = parse_dump(dump) if isinstance(dump, (bytes, bytearray, memoryview)) else dump
    n_tx = meta["n_tx"]
    n_loops = meta["chirps_per_frame"] // n_tx
    ambiguity = profile.ambiguity_ms(n_tx)
    result = DopplerSpeedResult(
        status=STATUS_UNSUPPORTED, ambiguity_ms=ambiguity, range_walk_speed_ms=track.speed_ms
    )
    # Raw-ADC dumps (pre range-snapshot firmware) used other chirp timings that
    # this profile does not describe; they are skipped, not guessed at.
    if not is_range_snapshot(meta) or meta["chirps_per_frame"] % n_tx or n_loops < MIN_LOOPS:
        return result
    if track.slope_bins <= 0:  # the radar is behind the ball: a real ball recedes
        result.status = STATUS_NO_TRACK
        return result

    geometry = geometry_from_header(meta, loop_period_s=profile.loop_period_s(n_tx))
    full = _range_cube(meta, cube, profile.n_adc_samples)
    chirp_offsets = (
        np.arange(n_loops)[:, None] * n_tx + np.arange(n_tx)[None, :]
    ) * profile.chirp_period_s
    bursts, skipped = _read_bursts(
        full,
        _static_background(full),
        track,
        np.array([geometry.loop_time(frame, 0) for frame in range(geometry.n_frames)]),
        chirp_offsets,
        phase_step=profile.bin_phase_step_rad,
        range_res_m=geometry.range_res_m,
        max_range_m=max_range_m,
    )
    result.frames = skipped
    if not bursts:
        result.status = STATUS_NO_FRAMES
        return result

    # One fold speed for the flight: the frames' spectra, each normalised to
    # its own energy, add up at the ball and nowhere else.
    summed = np.sum([burst.spectrum / (n_loops * burst.energy) for burst in bursts], axis=0)
    fold = float(np.argmax(summed)) * ambiguity / SPECTRUM_POINTS
    alias = int(round((track.speed_ms - fold) / ambiguity))
    result.fold_ms = fold
    result.alias_index = alias
    result.near_static_alias = bool(abs(_wrap(fold, ambiguity)) < NEAR_STATIC_FOLD_MS)
    frames = [
        _frame_speed(burst, fold, alias, ambiguity, n_loops, geometry.range_res_m)
        for burst in bursts
    ]

    def in_time_order(items: list[FrameSpeed]) -> list[FrameSpeed]:
        return sorted(items + skipped, key=lambda item: item.t_s)

    result.n_frames_used = sum(1 for item in frames if item.used)
    if result.n_frames_used < MIN_FRAMES:
        result.status = STATUS_WEAK_TONE
        result.frames = in_time_order(frames)
        return result

    frames, slope, intercept, scatter = _fit_flight(frames)
    used = [item for item in frames if item.used]
    result.t_ref_s = 0.5 * (track.t_first + track.t_last)
    result.speed_ms = slope * result.t_ref_s + intercept
    result.slope_ms2 = slope
    result.frame_scatter_ms = scatter
    result.n_frames_used = len(used)
    result.coherence = float(np.median([item.coherence for item in used]))
    result.contrast_db = float(np.median([item.contrast_db for item in used]))
    result.matched_walk_ms = _matched_walk_ms(used)
    result.frames = in_time_order(frames)
    if scatter > MAX_FRAME_SCATTER_MS:
        result.status = STATUS_INCONSISTENT
    elif abs(result.speed_ms - track.speed_ms) > MAX_RANGE_WALK_DELTA_MS:
        result.status = STATUS_MISMATCH
    else:
        result.status = STATUS_OK
    return result
