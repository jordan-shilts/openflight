"""Software brightening for camera clips captured in dim light.

The camera detectors were tuned on bright frames: a teed ball near 240 counts
and departures of 45+ counts at impact. In a dim room the exposure ladder tops
out (16x analogue gain, 1.25 ms shutter) with the hitting area only a few counts
above black, so nothing reaches those levels even when the ball is plainly
there. A clip whose still pre-impact frames show enough contrast over the
sensor noise is stretched (black subtracted, gain applied) before analysis. A
clip without that contrast is left alone and reported as too dark, because gain
cannot add detail the sensor never caught.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Literal

import numpy as np

LowLightStatus = Literal["normal", "boosted", "too_dark", "unavailable"]

# The impact-area p90 below which a clip counts as dim; matches measure_exposure.
NORMAL_P90 = 75.0
# Brightest-object percentile of the impact area. A teed ball covers about 1% of
# it, so the 99.5th percentile tracks the ball (or the brightest thing near it).
HIGHLIGHT_PERCENTILE = 99.5
# Where a boosted clip's highlight should land: near white, past the detectors'
# 210-count ball threshold, without clipping it.
TARGET_HIGHLIGHT = 230.0
MAX_DIGITAL_GAIN = 8.0
# Amplified noise (counts SD) beyond which a boost would mostly brighten noise.
MAX_BOOSTED_NOISE = 6.0
# How far the brightest compact object stands above its own surroundings, in
# noise SDs, for a usable boost. Measured locally so a smooth gradient or lens
# vignetting across a featureless dark view doesn't pass for a ball.
MIN_CONTRAST_TO_NOISE = 6.0
# Smallest gain worth applying. A dim scene whose highlight already needs less
# (a bright ball on a dark mat, the IR-lit case the detectors were built for)
# is used as captured.
MIN_USEFUL_GAIN = 1.25
MIN_STILL_FRAMES = 4
MAX_STILL_FRAMES = 20
# One 8-bit count of quantisation is about 0.29 SD; never trust less than this.
NOISE_FLOOR = 0.5


@dataclass(frozen=True)
class LowLightAssessment:
    """How dim one clip is and the brightening applied to it."""

    status: LowLightStatus
    message: str
    digital_gain: float = 1.0
    black_level: float | None = None
    noise_sd: float | None = None
    impact_median: float | None = None
    impact_p90: float | None = None
    impact_highlight: float | None = None
    contrast_to_noise: float | None = None

    @property
    def boosted(self) -> bool:
        """Whether analysis should use brightened frames."""
        return self.status == "boosted"

    def to_dict(self) -> dict:
        """Serialize for the shot record and session log."""
        return asdict(self)


def _impact_region(image: np.ndarray) -> np.ndarray:
    """The centre-lower hitting zone, the same area auto exposure rates."""
    height, width = image.shape[-2:]
    return image[
        ...,
        round(height * 0.45) : round(height * 0.9),
        round(width * 0.2) : round(width * 0.8),
    ]


def _box_mean(image: np.ndarray, size: int) -> np.ndarray:
    """Mean over a size x size window (edge-padded), via an integral image."""
    pad = size // 2
    padded = np.pad(image, pad, mode="edge")
    integral = np.pad(padded.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)))
    height, width = image.shape
    window = (
        integral[size : size + height, size : size + width]
        - integral[:height, size : size + width]
        - integral[size : size + height, :width]
        + integral[:height, :width]
    )
    return window / float(size * size)


def _local_contrast(background: np.ndarray) -> np.ndarray:
    """Brightness over each pixel's surroundings: a ball stands out, a gradient doesn't."""
    size = max(9, round(min(background.shape) * 0.12)) | 1
    return background - _box_mean(background, size)


def _noise_sd(still: np.ndarray) -> float:
    """Temporal noise from consecutive still frames, robust to a moving golfer."""
    differences = np.diff(still, axis=0)
    mad = float(np.median(np.abs(differences - np.median(differences))))
    return max(NOISE_FLOOR, 1.4826 * mad / math.sqrt(2.0))


def assess_low_light(frames: np.ndarray, *, still_frames: int | None = None) -> LowLightAssessment:
    """Decide whether a clip needs, and can take, a software brightness boost.

    ``still_frames`` caps how many leading frames count as the still pre-impact
    scene (default: up to 20, the same background window the detectors use).
    """
    clip = np.asarray(frames)
    if clip.ndim != 3 or len(clip) < MIN_STILL_FRAMES or clip.shape[1] < 4 or clip.shape[2] < 4:
        return LowLightAssessment(
            status="unavailable", message="Not enough camera frames to judge lighting"
        )
    count = MAX_STILL_FRAMES if still_frames is None else still_frames
    count = max(MIN_STILL_FRAMES, min(count, MAX_STILL_FRAMES, len(clip)))
    still = clip[:count].astype(np.float32)
    background = np.median(still, axis=0)
    black = float(np.percentile(background, 0.5))
    region = _impact_region(background)
    median, p90, highlight = (
        float(value) for value in np.percentile(region, (50, 90, HIGHLIGHT_PERCENTILE))
    )
    noise = _noise_sd(_impact_region(still))
    local = _impact_region(_local_contrast(background))
    contrast_to_noise = float(np.percentile(local, HIGHLIGHT_PERCENTILE)) / noise
    measured = {
        "black_level": round(black, 2),
        "noise_sd": round(noise, 3),
        "impact_median": round(median, 1),
        "impact_p90": round(p90, 1),
        "impact_highlight": round(highlight, 1),
        "contrast_to_noise": round(contrast_to_noise, 2),
    }

    highlight_gain = TARGET_HIGHLIGHT / max(highlight - black, 1.0)
    if p90 >= NORMAL_P90 or highlight_gain < MIN_USEFUL_GAIN:
        return LowLightAssessment(
            status="normal", message="Camera clip is bright enough as captured", **measured
        )
    gain = min(MAX_DIGITAL_GAIN, highlight_gain, MAX_BOOSTED_NOISE / noise)
    if contrast_to_noise < MIN_CONTRAST_TO_NOISE or gain < MIN_USEFUL_GAIN:
        return LowLightAssessment(
            status="too_dark",
            message="Camera clip is too dark and noisy to analyze; add light toward the ball",
            **measured,
        )
    return LowLightAssessment(
        status="boosted",
        message=f"Dim camera clip brightened {gain:.1f}x in software for analysis",
        digital_gain=round(gain, 2),
        **measured,
    )


def apply_digital_gain(frames: np.ndarray, *, black_level: float, gain: float) -> np.ndarray:
    """Subtract black and scale 8-bit frames, clipping at white."""
    if gain <= 0:
        raise ValueError("digital gain must be positive")
    levels = np.arange(256, dtype=np.float32)
    lut = np.clip(np.rint((levels - black_level) * gain), 0, 255).astype(np.uint8)
    clip = np.asarray(frames)
    if clip.dtype != np.uint8:
        clip = np.clip(clip, 0, 255).astype(np.uint8)
    return lut[clip]


def brighten_dim_archive(archive: dict) -> LowLightAssessment:
    """Assess a loaded capture archive and brighten its frames in place if dim.

    The archive's original frames are replaced only for a ``boosted`` result.
    """
    frames = archive.get("frames")
    if frames is None:
        return LowLightAssessment(status="unavailable", message="Camera clip has no frames")
    pre_trigger = archive.get("pre_trigger_count")
    still = None if pre_trigger is None else int(pre_trigger)
    assessment = assess_low_light(frames, still_frames=still)
    if assessment.boosted:
        archive["frames"] = apply_digital_gain(
            frames,
            black_level=float(assessment.black_level or 0.0),
            gain=assessment.digital_gain,
        )
    return assessment
