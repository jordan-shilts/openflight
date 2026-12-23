"""Spin from the ball's own Doppler harmonics, or an honest "not measured".

A turning ball modulates its radar echo once (a logo, a foil strip) or twice
(the seam) a turn. ``measure_spin`` takes the raw OPS243 I/Q of one shot,
removes the ball's own motion, and looks for that rhythm in the echo's strength
and its phase together:

1. Follow the ball's Doppler carrier and mix it down to 0 Hz.
2. Take out what is left of the smooth motion (a low-order polynomial in phase
   and in strength), so only the fast ripple remains.
3. Score every spin rate by the power at its first four harmonics, each against
   its own neighbourhood, summed over strength and phase.
4. Accept only a peak that stands clear of every unrelated rate and that the
   first 70% and the last 70% of the flight each find on their own.
5. The rhythm fixes spin up to a factor of two. The club's typical spin picks
   between half, one and two times. It never moves the measured value itself,
   and a pick that is a close call or far from the club is refused.

Offline for now: nothing here feeds a live shot or a simulator. See
docs/development/spin-replay.md for the evidence and its limits.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy.ndimage import median_filter
from scipy.signal import firwin

from .types import IQCapture

SAMPLE_RATE_HZ = 30000
WAVELENGTH_M = 0.01243
MPS_TO_MPH = 2.23694

# Carrier tracking
STFT_WINDOW = 256  # ~8.5 ms: 117 Hz resolution, enough to follow the carrier
STFT_STEP = 64  # ~2.1 ms
TRACK_TOLERANCE_HZ = 900  # around the expected ball Doppler
TRACK_MIN_SNR = 3.0  # STFT peak over the frame's median: "carrier present"
TRACK_MIN_POINTS = 5

# Ripple
MIN_USABLE_MS = 25.0
LOWPASS_HZ = 850.0
LOWPASS_TAPS = 129
DECIMATION = 16
PHASE_ORDER = 4
STRENGTH_ORDER = 3
MIN_RELATIVE_STRENGTH = 0.15  # a deep fade must not blow the ripple up

# Harmonic search
SPIN_GRID_RPM = np.arange(2500.0, 13001.0, 15.0)
HARMONIC_WEIGHTS = (1.0, 1.0, 0.7, 0.5)
SPECTRUM_SIZE = 8192
FLOOR_WIDTH_HZ = 400.0
REFINE_WITHIN = 0.04  # the log score finds the peak, plain power places it

# Acceptance
# Set on echoes with no ball in them, not on the TrackMan answers: at 1.25 about
# 3 in 100 of those still pass every check (1.15 let 8 in 100 by).
MIN_PEAK_RATIO = 1.25
MAX_SPLIT_DISAGREEMENT = 0.03
SPLIT_FRACTION = 0.7
RELATED_RATIOS = (0.5, 2.0 / 3.0, 1.0, 1.5, 2.0)
RELATED_TOLERANCE = 0.10
FACTORS = (0.5, 1.0, 2.0)
MIN_FACTOR_MARGIN = 0.10  # |log| distance between the best and next factor
PLAUSIBLE_RATIO = (0.55, 1.6)  # measured over the club's typical spin


@dataclass(frozen=True)
class CarrierTrack:
    """Quadratic fit of the ball's Doppler carrier over its usable window."""

    poly: np.ndarray  # np.polyfit coefficients of f_d(t), Hz against seconds
    start_sample: int
    end_sample: int

    @property
    def usable_ms(self) -> float:
        """Length of the window the carrier was followed over."""
        return (self.end_sample - self.start_sample) / SAMPLE_RATE_HZ * 1000


@dataclass(frozen=True)
class SpinReading:
    """One shot's spin, or why there is none.

    ``rpm`` is set only when ``status`` is "measured". ``candidate_rpm`` is the
    raw peak before the factor of two is settled, kept for study.
    """

    status: str
    rpm: Optional[float] = None
    candidate_rpm: Optional[float] = None
    peak_ratio: Optional[float] = None
    split_disagreement: Optional[float] = None
    usable_ms: Optional[float] = None


def centered_iq(capture: IQCapture) -> np.ndarray:
    """The capture as complex samples with each channel's offset removed."""
    i_data = np.asarray(capture.i_samples, dtype=np.float64)
    q_data = np.asarray(capture.q_samples, dtype=np.float64)
    return (i_data - i_data.mean()) + 1j * (q_data - q_data.mean())


def track_carrier(
    iq: np.ndarray, ball_speed_mph: float, onset_sample: int
) -> Optional[CarrierTrack]:
    """Fit f_d(t) from STFT peaks near the expected ball Doppler.

    The usable window runs from ball onset to the first loss of the carrier
    (the net, or out of range).
    """
    expected_hz = 2 * (ball_speed_mph / MPS_TO_MPH) / WAVELENGTH_M
    window = np.hanning(STFT_WINDOW)
    freqs = np.fft.fftfreq(STFT_WINDOW, d=1 / SAMPLE_RATE_HZ)
    band = (np.abs(freqs - expected_hz) <= TRACK_TOLERANCE_HZ) & (freqs > 0)
    if not band.any():
        return None

    times, peaks, mags = [], [], []
    end_of_track = onset_sample
    for start in range(onset_sample, len(iq) - STFT_WINDOW, STFT_STEP):
        spec = np.abs(np.fft.fft(iq[start : start + STFT_WINDOW] * window))
        floor = float(np.median(spec[spec > 0])) if np.any(spec > 0) else 1.0
        in_band = spec[band]
        peak_idx = int(np.argmax(in_band))
        if float(in_band[peak_idx]) / floor < TRACK_MIN_SNR:
            if len(times) >= TRACK_MIN_POINTS:
                break
            continue
        times.append((start + STFT_WINDOW / 2) / SAMPLE_RATE_HZ)
        peaks.append(float(freqs[band][peak_idx]))
        mags.append(float(in_band[peak_idx]))
        end_of_track = start + STFT_WINDOW

    if len(times) < TRACK_MIN_POINTS:
        return None
    order = 2 if len(times) >= 8 else 1
    poly = np.polyfit(np.array(times), np.array(peaks), order, w=np.sqrt(np.array(mags)))
    return CarrierTrack(poly=poly, start_sample=onset_sample, end_sample=end_of_track)


def dechirp(iq: np.ndarray, track: CarrierTrack) -> np.ndarray:
    """Mix the usable window by the conjugate carrier chirp (carrier to 0 Hz)."""
    segment = iq[track.start_sample : track.end_sample]
    t = (track.start_sample + np.arange(len(segment))) / SAMPLE_RATE_HZ
    return segment * np.exp(-2j * np.pi * np.polyval(np.polyint(track.poly), t))


def _ripple(baseband: np.ndarray) -> np.ndarray:
    """The echo with its smooth phase and strength divided out, decimated."""
    legendre = np.polynomial.legendre
    taps = firwin(LOWPASS_TAPS, LOWPASS_HZ, fs=SAMPLE_RATE_HZ)
    smooth = np.convolve(baseband, taps, "same")
    x = np.linspace(-1.0, 1.0, len(smooth))
    for _ in range(3):  # each pass unwraps more cleanly than the last
        phase = np.unwrap(np.angle(smooth))
        fit = legendre.legfit(x, phase, PHASE_ORDER, w=np.abs(smooth))
        smooth = smooth * np.exp(-1j * legendre.legval(x, fit))
    strength = legendre.legval(x, legendre.legfit(x, np.abs(smooth), STRENGTH_ORDER))
    strength = np.maximum(strength, MIN_RELATIVE_STRENGTH * strength.max())
    return (smooth / strength)[::DECIMATION]


def _harmonic_scores(ripple: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Log support and plain power for each rate in SPIN_GRID_RPM.

    Logs let several modest harmonics outvote one stray line, so they choose the
    peak. They also let a noisy weak harmonic drag it a few percent sideways, so
    plain power, which the strong harmonics rule, says where the peak is.
    """
    rate_hz = SAMPLE_RATE_HZ / DECIMATION
    freqs = np.fft.rfftfreq(SPECTRUM_SIZE, 1 / rate_hz)
    floor_bins = int(FLOOR_WIDTH_HZ / (rate_hz / SPECTRUM_SIZE)) | 1
    design = np.vander(np.linspace(-1.0, 1.0, len(ripple)), 5)
    window = np.hanning(len(ripple))
    scores = np.zeros(len(SPIN_GRID_RPM))
    powers = np.zeros(len(SPIN_GRID_RPM))
    for channel in (np.abs(ripple), np.angle(ripple)):
        residual = channel - design @ np.linalg.lstsq(design, channel, rcond=None)[0]
        power = np.abs(np.fft.rfft(residual * window, SPECTRUM_SIZE)) ** 2
        floor = median_filter(power, floor_bins, mode="reflect") + 1e-3 * power.max()
        support = np.log1p(np.divide(power, floor, out=np.zeros_like(power), where=floor > 0))
        for harmonic, weight in enumerate(HARMONIC_WEIGHTS, start=1):
            at_harmonic = harmonic * SPIN_GRID_RPM / 60.0
            scores += weight * np.interp(at_harmonic, freqs, support)
            powers += np.interp(at_harmonic, freqs, power)
    return scores, powers


def _place_peak(scores: np.ndarray, powers: np.ndarray) -> float:
    rough = SPIN_GRID_RPM[int(np.argmax(scores))]
    near = np.abs(SPIN_GRID_RPM / rough - 1) <= REFINE_WITHIN
    return float(SPIN_GRID_RPM[near][int(np.argmax(powers[near]))])


def _pick_factor(candidate_rpm: float, expected_rpm: float) -> Optional[float]:
    """Half, one or two times the candidate, whichever the club makes clear."""
    ranked = sorted(
        (abs(math.log(candidate_rpm * factor / expected_rpm)), candidate_rpm * factor)
        for factor in FACTORS
    )
    if ranked[1][0] - ranked[0][0] < MIN_FACTOR_MARGIN:
        return None
    low, high = PLAUSIBLE_RATIO
    rpm = ranked[0][1]
    return rpm if low <= rpm / expected_rpm <= high else None


def measure_spin(
    iq: np.ndarray,
    ball_speed_mph: float,
    onset_sample: int,
    expected_rpm: float,
    *,
    flight_m: Optional[float] = None,
) -> SpinReading:
    """Spin of one shot, or the reason it was not measured.

    ``iq`` is ``centered_iq(capture)`` and ``onset_sample`` where the ball
    starts. ``expected_rpm`` is the club's typical spin, used only to settle
    the factor of two. ``flight_m`` is ball to screen: past it the echo is the
    screen's, so it is not read.
    """
    if ball_speed_mph <= 0 or expected_rpm <= 0:
        return SpinReading("bad_input")
    onset_sample = max(0, onset_sample)
    if flight_m is not None:
        flight_s = flight_m / (ball_speed_mph / MPS_TO_MPH)
        iq = iq[: onset_sample + int(flight_s * SAMPLE_RATE_HZ)]
    track = track_carrier(iq, ball_speed_mph, onset_sample)
    if track is None:
        return SpinReading("no_carrier")
    if track.usable_ms < MIN_USABLE_MS:
        return SpinReading("too_short", usable_ms=track.usable_ms)

    ripple = _ripple(dechirp(iq, track))
    scores, powers = _harmonic_scores(ripple)
    candidate = _place_peak(scores, powers)
    unrelated = np.ones(len(SPIN_GRID_RPM), dtype=bool)
    for ratio in RELATED_RATIOS:
        unrelated &= np.abs(SPIN_GRID_RPM / candidate / ratio - 1) > RELATED_TOLERANCE
    runner_up = float(scores[unrelated].max())
    peak_ratio = float(scores.max()) / runner_up if runner_up > 0 else 0.0

    count = len(ripple)
    parts = (ripple[: int(SPLIT_FRACTION * count)], ripple[int((1 - SPLIT_FRACTION) * count) :])
    disagreement = max(
        min(abs(rate * factor / candidate - 1) for factor in FACTORS)
        for rate in (_place_peak(*_harmonic_scores(part)) for part in parts)
    )

    status, rpm = "measured", None
    if peak_ratio < MIN_PEAK_RATIO:
        status = "weak_peak"
    elif disagreement > MAX_SPLIT_DISAGREEMENT:
        status = "unsteady"
    else:
        rpm = _pick_factor(candidate, expected_rpm)
        if rpm is None:
            status = "ambiguous_or_implausible"
    return SpinReading(
        status,
        rpm=rpm,
        candidate_rpm=candidate,
        peak_ratio=peak_ratio,
        split_disagreement=disagreement,
        usable_ms=track.usable_ms,
    )
