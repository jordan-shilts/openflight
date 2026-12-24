"""Whether Setup may turn green: the monitor stands level and still, and a real
ball is in view.

A false green, 2026-12-23: the monitor held in the air indoors, 24.7 deg nose
up and 5.1 deg left side down, and Setup said "Behind the ball" because
something bright in the room was taken for the ball. Setup's verdict and the
ball line's anchor now each need three things:

* level: the case tilt sensor reads, and within ``LEVEL_MAX_DEG`` of the level
  saved at calibration (``camera-geometry.json``'s ``details``; level ground
  without one). Else "Level the monitor".
* still: the tilt does not change within a burst of readings or between two
  readings (``STEADY_TILT_DEG``), and the scene and the ball do not move while
  a still is taken or between two stills. Else "Hold still".
* light: the ball's part of the picture is not too dark to see a ball in
  (dim, ``DARK_MEDIAN``, and nothing in it as bright over it as a ball,
  ``REST_MIN_BALL_CONTRAST``). Else "Too dark".
* a ball: a spot the size of a ball at the ball's distance (``SIZE_RANGE`` of
  ``ball_px``), round (``MAX_ELONGATION``), bright against the mat
  (``flight_fit.REST_MIN_BALL_CONTRAST``) and, with the camera calibrated,
  lying on the mat plane: the lens height it gives (``auto_height``) within
  ``PLANE_TOLERANCE_M`` of the rig's. Else "No ball seen".

Second false green, 2026-12-23: level (0.9 deg nose down, 0.3 deg roll) on
a wood floor by a wall, the picture nearly black and no ball in it, and Setup
said "Behind the ball". Level and still are not enough: no verdict that says
how the monitor stands is shown without a ball that passes the checks.

Nothing here changes a measurement: it only says whether the screen may say
the monitor is set up, and whether a swing may teach the ball line.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

import numpy as np

from .flight_fit import (
    REST_DISC_RADIUS_PX,
    REST_MIN_BALL_CONTRAST,
    REST_SEARCH,
    CameraGeometry,
    RestingBall,
)
from .self_geometry import CameraCalibration, auto_height

GOLF_BALL_M = 0.04267
# More than this from the saved level is not how the rig stands on a mat.
LEVEL_MAX_DEG = 8.0
# The tilt moving by more than this, within a burst or between two readings.
STEADY_TILT_DEG = 1.0
# Two readings further apart than this are not compared.
STEADY_PAIR_S = 5.0
# The scene's fraction of changed pixels (by ``STILL_MOVING_LEVELS``) while
# a still is taken: every edge in the picture moves when the monitor does,
# where a golfer at address changes a little of it (a set asks for less:
# ``AIM_SET_MAX_MOVING``). Not measured on the rig yet: the tilt and the
# shift between two stills catch a monitor in the hand as well. And the ball
# or the scene shifting between two stills, in pixels.
STEADY_SCENE_MOVING = 0.02
STEADY_SHIFT_PX = 2.0
# A resting ball's half-brightness width, as a share of its size at its
# distance (focal * 42.67 mm / range). Real teed balls, Dec 11-23: 0.4-1.0
# (the half-brightness disc is smaller than the ball).
SIZE_RANGE = (0.35, 1.25)
# The lit spot's long axis over its short one. Balls 1.1-2.0; the lamp
# stand's leg 3-6.
MAX_ELONGATION = 2.5
# The lens height the spot gives, against the rig's, on the mat plane. A tee
# or a sloped mat moves it a few cm.
PLANE_TOLERANCE_M = 0.15

# Too dark: the ball search region's median under this many counts, and
# nothing in it standing REST_MIN_BALL_CONTRAST over that. Saved Setup stills
# (Dec 6-23): dim garages read medians 6-27 with the ball at 84-241; the
# stills with nothing over ~35 had no lit ball to find.
DARK_MEDIAN = 20.0

# Setup's verdicts when the gate refuses, in the order they are told
LEVEL = "level"  # "Level the monitor"
HOLD_STILL = "hold_still"  # "Hold still"
TOO_DARK = "too_dark"  # "Too dark"
NO_BALL = "no_ball"  # "No ball seen"


def too_dark(image: np.ndarray) -> bool:
    """Whether the part of the picture where the ball rests is too dark for the
    strike check to see one in."""
    image = np.asarray(image, dtype=np.float32)
    if image.ndim != 2 or not image.size:
        return True
    height, width = image.shape
    region = image[
        int(REST_SEARCH[0] * height) : int(REST_SEARCH[1] * height),
        int(REST_SEARCH[2] * width) : int(REST_SEARCH[3] * width),
    ]
    if not region.size:
        return True
    median = float(np.median(region))
    return median < DARK_MEDIAN and float(region.max()) - median < REST_MIN_BALL_CONTRAST


def _finite(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def level_problem(
    pitch_deg: float | None,
    roll_deg: float | None,
    calibration: CameraCalibration | None,
) -> str | None:
    """None when the case stands within ``LEVEL_MAX_DEG`` of its saved level;
    else "unreadable" (no sensor or no reading) or "tilted"."""
    pitch, roll = _finite(pitch_deg), _finite(roll_deg)
    if pitch is None or roll is None:
        return "unreadable"
    details = calibration.details if calibration is not None else {}
    level_pitch = _finite(details.get("tilt_reading_deg")) or 0.0
    level_roll = _finite(details.get("roll_reading_deg")) or 0.0
    if abs(pitch - level_pitch) > LEVEL_MAX_DEG or abs(roll - level_roll) > LEVEL_MAX_DEG:
        return "tilted"
    return None


def burst_spread(readings: list[tuple[float, float]]) -> float:
    """The largest swing of pitch or roll over one burst of readings (deg)."""
    if len(readings) < 2:
        return 0.0
    pitches = [pitch for pitch, _ in readings]
    rolls = [roll for _, roll in readings]
    return max(max(pitches) - min(pitches), max(rolls) - min(rolls))


@dataclass(frozen=True)
class TiltReading:
    """One reading of the case tilt for Setup: the burst's median and spread."""

    pitch_deg: float | None
    roll_deg: float | None
    spread_deg: float = 0.0


def read_tilt(case_pitch) -> TiltReading:
    """A burst of the case's tilt (``CasePitch``); (None, None) without one."""
    if case_pitch is None:
        return TiltReading(None, None)
    burst = getattr(case_pitch, "burst_tilt", None)
    if burst is not None:
        readings = burst(getattr(case_pitch, "samples", 15))
        if not readings:
            return TiltReading(None, None)
        return TiltReading(
            statistics.median(pitch for pitch, _ in readings),
            statistics.median(roll for _, roll in readings),
            burst_spread(readings),
        )
    pitch, roll = case_pitch.read_tilt()
    return TiltReading(pitch, roll)


def ball_px(geometry: CameraGeometry) -> float:
    """A golf ball's width in pixels at the geometry's ball distance."""
    slant = math.hypot(geometry.ball_distance_m, geometry.height_above_ball_m)
    return geometry.focal_px * GOLF_BALL_M / max(slant, 1e-6)


def elongation(image: np.ndarray, ball: RestingBall) -> float | None:
    """The lit spot's long axis over its short one (1 = round), or None near
    the edge. The lit spot: above half the spot's peak over its surroundings,
    within ``REST_DISC_RADIUS_PX`` of the centre (as ``RestingBall.diameter_px``)."""
    half = REST_DISC_RADIUS_PX + 4
    y, x = int(round(ball.v)), int(round(ball.u))
    if y - half < 0 or x - half < 0:
        return None
    patch = np.asarray(image, dtype=np.float32)[y - half : y + half + 1, x - half : x + half + 1]
    if patch.shape != (2 * half + 1, 2 * half + 1):
        return None
    ring = np.concatenate(
        [patch[:3].ravel(), patch[-3:].ravel(), patch[:, :3].ravel(), patch[:, -3:].ravel()]
    )
    signal = patch - float(np.median(ring))
    peak = float(signal.max())
    if peak <= 0:
        return None
    yy, xx = np.mgrid[-half : half + 1, -half : half + 1]
    lit = ((yy**2 + xx**2) <= REST_DISC_RADIUS_PX**2) & (signal > peak / 2)
    if int(lit.sum()) < 3:
        return None
    spread = np.cov(np.vstack([xx[lit].astype(float), yy[lit].astype(float)]))
    small, large = np.linalg.eigvalsh(spread)
    return math.sqrt(max(large, 0.0) / max(small, 1e-3))


def ball_problems(  # pylint: disable=too-many-arguments
    image: np.ndarray,
    ball: RestingBall | None,
    geometry: CameraGeometry | None,
    *,
    calibration: CameraCalibration | None = None,
    pitch_deg: float | None = None,
    roll_deg: float | None = None,
) -> list[str]:
    """The ball checks the spot fails ("none", "size", "shape", "contrast",
    "plane"); empty when it is a ball. Without a geometry the size is judged
    at the default distance; without a calibration and a tilt reading the
    plane is not judged (the search already keeps to the mat's rows)."""
    if ball is None:
        return ["none"]
    geometry = geometry or CameraGeometry()
    problems = []
    if ball.contrast < REST_MIN_BALL_CONTRAST:
        problems.append("contrast")
    expected = ball_px(geometry)
    low, high = SIZE_RANGE
    if not low * expected <= ball.diameter_px <= high * expected:
        problems.append("size")
    shape = elongation(image, ball)
    if shape is None or shape > MAX_ELONGATION:
        problems.append("shape")
    pitch = _finite(pitch_deg)
    if calibration is not None and pitch is not None:
        try:
            auto = auto_height(
                ball.u,
                ball.v,
                geometry.ball_distance_m,
                pitch,
                calibration,
                roll_reading_deg=_finite(roll_deg),
                lens=geometry.lens,
            )
        except ValueError:
            problems.append("plane")
        else:
            if abs(auto.height_m - geometry.height_above_ball_m) > PLANE_TOLERANCE_M:
                problems.append("plane")
    return problems


@dataclass
class Steadiness:
    """Whether the monitor held still between Setup's readings: the tilt, the
    scene's shift and the ball's spot against the previous reading."""

    _last: tuple[float, float | None, float | None, float | None, tuple | None] | None = None

    def moved(  # pylint: disable=too-many-arguments
        self,
        now: float,
        tilt: TiltReading,
        scene_dx_px: float | None,
        ball: RestingBall | None,
        still_moving: float | None,
    ) -> bool:
        """True when anything moved within this reading or since the last."""
        moving = tilt.spread_deg > STEADY_TILT_DEG or (
            still_moving is not None and still_moving > STEADY_SCENE_MOVING
        )
        spot = None if ball is None else (ball.u, ball.v)
        last, self._last = self._last, (now, tilt.pitch_deg, tilt.roll_deg, scene_dx_px, spot)
        if last is None or now - last[0] > STEADY_PAIR_S:
            return moving
        _, pitch, roll, dx, before = last
        for then, value in ((pitch, tilt.pitch_deg), (roll, tilt.roll_deg)):
            if then is not None and value is not None and abs(value - then) > STEADY_TILT_DEG:
                moving = True
        if dx is not None and scene_dx_px is not None and abs(scene_dx_px - dx) > STEADY_SHIFT_PX:
            moving = True
        if before is not None and spot is not None:
            if math.hypot(spot[0] - before[0], spot[1] - before[1]) > STEADY_SHIFT_PX:
                moving = True
        return moving


def gate(
    level: str | None, moving: bool, ball: list[str] | None, *, dark: bool = False
) -> tuple[str | None, dict]:
    """The verdict that replaces a green one (None: it stands) and why, in the
    order they are told: level, still, light, ball. ``ball`` is the failed ball
    checks (``ball_problems``)."""
    why = {"level": level, "moving": moving, "dark": dark, "ball": ball or []}
    if level is not None:
        return LEVEL, why
    if moving:
        return HOLD_STILL, why
    if dark:
        return TOO_DARK, why
    if ball:
        return NO_BALL, why
    return None, why
