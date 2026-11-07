"""
The ball being hit: how the radar finds it and how it flies.

A golf ball is the default and keeps every radar threshold and the fitted golf
air model exactly as they were. A foam, perforated ("wiffle") or hard toy
plastic ball, the kind a child hits, is far lighter, often slower and returns a
weaker radar echo. Its profile loosens the detection thresholds and flies the
ball on its own mass, size and a constant drag coefficient.

The toy-ball physics numbers are Open-Birdie's (lib/balls.js), so the carry
shown here is where the ball lands there.
"""

import math
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Mapping, Optional

DEFAULT_BALL_PROFILE = "golf"

# Plausible measured weight (g) and diameter (mm) of a practice or toy ball.
MEASURED_MASS_RANGE_G = (1.0, 100.0)
MEASURED_DIAMETER_RANGE_MM = (20.0, 120.0)


@dataclass(frozen=True)
class BallPhysics:
    """A non-golf ball's flight inputs for ``ballistics.simulate``.

    ``cd`` is held constant: without dimples there is no drag crisis in the
    speeds these balls fly at. ``cl_scale`` scales the golf ball's lift curve,
    since a smooth or perforated ball gets far less Magnus lift.
    """

    mass_kg: float
    radius_m: float
    cd: float
    cl_scale: float

    @property
    def area_m2(self) -> float:
        """Cross-sectional area, the drag and lift reference area."""
        return math.pi * self.radius_m * self.radius_m


@dataclass(frozen=True)
class BallDetection:
    """Radar thresholds on the path from a rolling-buffer capture to a shot.

    min_ball_speed_mph: sound-trigger outbound floor and shot validation.
    dc_mask_bins: FFT bins skipped next to DC (~0.1 mph per bin at 30 ksps).
    magnitude_threshold: weakest FFT peak kept as a speed reading.
    min_peak_separation_bins: closest two peaks kept in one direction.
    club_window_ratio: club speed range, as fractions of ball speed, for the
        fallback club pick and the impact transition.
    club_contamination_ratio: a club plateau faster than this fraction of ball
        speed holds ball energy and is not used.
    max_smash_factor: a larger ball / club ratio means club speed was misread.
    trigger_min_ball_speed_mph: ball floor of the speed and OPS hardware triggers.
    detect_spin: False when nothing on the ball modulates the radar return.
    """

    min_ball_speed_mph: float
    dc_mask_bins: int
    magnitude_threshold: float
    min_peak_separation_bins: int
    club_window_ratio: tuple[float, float]
    club_contamination_ratio: float
    max_smash_factor: float
    trigger_min_ball_speed_mph: float
    detect_spin: bool


@dataclass(frozen=True)
class BallProfile:
    """One kind of ball: its name, its flight (None for a golf ball) and its detection."""

    key: str
    name: str
    physics: Optional[BallPhysics]
    detection: BallDetection

    def with_measurements(
        self,
        mass_g: Optional[float] = None,
        diameter_mm: Optional[float] = None,
    ) -> "BallProfile":
        """This ball with the weight and size the golfer measured."""
        if mass_g is None and diameter_mm is None:
            return self
        if self.physics is None:
            raise ValueError(
                "A golf ball flies on the fitted golf model; its weight and size are fixed"
            )
        physics = self.physics
        if mass_g is not None:
            grams = _measurement(mass_g, "Ball weight", "g", MEASURED_MASS_RANGE_G)
            physics = replace(physics, mass_kg=grams / 1000)
        if diameter_mm is not None:
            millimetres = _measurement(
                diameter_mm, "Ball diameter", "mm", MEASURED_DIAMETER_RANGE_MM
            )
            physics = replace(physics, radius_m=millimetres / 2000)
        return replace(self, physics=physics)

    def to_dict(self) -> dict:
        """Name and, for a non-golf ball, the weight and size it flies with."""
        return {
            "key": self.key,
            "name": self.name,
            "mass_g": round(self.physics.mass_kg * 1000, 2) if self.physics else None,
            "diameter_mm": round(self.physics.radius_m * 2000, 2) if self.physics else None,
        }


def _measurement(value, label: str, unit: str, bounds: tuple[float, float]) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a number") from None
    low, high = bounds
    if not math.isfinite(number) or not low <= number <= high:
        raise ValueError(f"{label} must be between {low:g} and {high:g} {unit}")
    return number


GOLF_DETECTION = BallDetection(
    min_ball_speed_mph=15.0,
    dc_mask_bins=150,
    magnitude_threshold=3,
    min_peak_separation_bins=50,
    club_window_ratio=(0.67, 0.85),
    club_contamination_ratio=0.95,
    max_smash_factor=1.5,
    trigger_min_ball_speed_mph=35.0,
    detect_spin=True,
)

# Starting points to tune on hardware, not measured: a hollow or foam ball's
# echo is weak, a child's shot can be slow, and a light ball leaves the face
# up to ~2x club speed. 118 bins is ~12 mph at 30 ksps.
_TOY_DETECTION = BallDetection(
    min_ball_speed_mph=12.0,
    dc_mask_bins=118,
    magnitude_threshold=1.5,
    min_peak_separation_bins=25,
    club_window_ratio=(0.5, 1.0),
    club_contamination_ratio=0.95,
    max_smash_factor=2.2,
    trigger_min_ball_speed_mph=18.0,
    detect_spin=False,
)

# Physics are estimates (Open-Birdie lib/balls.js): typical weights and sizes,
# a smooth sphere's Cd ~0.47 (more for foam and holes) and a guessed lift scale.
BALL_PROFILES: Mapping[str, BallProfile] = MappingProxyType(
    {
        "golf": BallProfile("golf", "Golf ball", None, GOLF_DETECTION),
        "foam": BallProfile(
            "foam",
            "Foam ball",
            BallPhysics(mass_kg=0.007, radius_m=0.021, cd=0.5, cl_scale=0.25),
            _TOY_DETECTION,
        ),
        "wiffle": BallProfile(
            "wiffle",
            "Plastic ball with holes",
            BallPhysics(mass_kg=0.0073, radius_m=0.0215, cd=0.55, cl_scale=0.2),
            replace(_TOY_DETECTION, detect_spin=True),
        ),
        "plastic": BallProfile(
            "plastic",
            "Hard plastic ball",
            BallPhysics(mass_kg=0.012, radius_m=0.021, cd=0.47, cl_scale=0.2),
            _TOY_DETECTION,
        ),
    }
)

GOLF_BALL = BALL_PROFILES[DEFAULT_BALL_PROFILE]


def get_ball_profile(key: str) -> BallProfile:
    """The built-in profile for ``key``; ValueError for an unknown ball."""
    profile = BALL_PROFILES.get(key) if isinstance(key, str) else None
    if profile is None:
        raise ValueError(f"Unknown ball {key!r}; choose one of {', '.join(BALL_PROFILES)}")
    return profile


def max_smash_factor(key: str) -> float:
    """The ball / club ratio above which a ball's smash factor is not reported."""
    return get_ball_profile(key).detection.max_smash_factor
