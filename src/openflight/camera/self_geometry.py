"""The camera measures its own height above the ball: no tape, any slope.

Vertical launch from the camera errs 1:1 with the camera's pitch, and the pitch
used to come from an assumed lens height (1 cm ~ 0.4 deg at 1.55 m). Here the
pitch comes from the case's tilt sensor instead, and the height follows from
where the resting ball sits in the picture, so a sloped garage floor, a mat, a
tee or a hillside on the course needs no measuring.

Calibration, once per case (the camera and the tilt sensor never move inside
it), stored in ``~/.config/openflight/camera-geometry.json``:

1. **Tilt sensor zero.** Read the sensor with the case facing the target, then
   turned around on the same spot (a reversal): half the sum is the sensor's
   own offset, half the difference the floor's slope along the target line.
   A reading on a known-level surface works too.
2. **Camera pitch in the case.** Two or more balls resting on one flat surface
   at different distances (the hitting spot and a few feet further). Their rows
   differ by atan(h/d1) - atan(h/d2) whatever the camera's pitch, which fixes
   the lens height above that surface h, and then the camera's pitch relative
   to it. With the floor slope from step 1, that becomes the camera's pitch
   relative to gravity at the tilt reading of the moment: one number,
   ``pitch_offset_deg``, with ``camera pitch down = pitch_offset_deg - reading``.

Across (roll), the same way: two balls side by side near the monitor fix the
camera's lean in the case, the reversal fixes the sensor's own, and every
swing the case's lean across (uneven ground) turns the camera model with it,
which keeps the ball's climb out of its start line (~roll x tan(VLA)).

Every swing (``auto_height``): the camera's pitch from the tilt reading, the
resting ball's row from ``fit_ball`` and its range from the kiosk's setup give
the lens height above the ball centre in the gravity frame and the horizontal
distance, which ``flight_fit.CameraGeometry`` takes as they are.
``CameraModel`` then reproduces the sensor's pitch exactly, so the camera's
vertical launch is measured against gravity.

Accuracy. Ray-cast scenes (tests/test_camera_self_geometry.py): ball centre
within ~0.1 px and size within ~0.15 px, with a lamp to one side, turf, and
grass over the bottom of the ball; calibration height within ~2 mm and pitch
within ~0.06 deg from one pair of balls, better from several sets. Real
garage clips (2026-11-19): every resting ball found, centres pinned to
~0.03 px, sizes scattering ~0.3 px with the lamp behind the ball, which is
why the solve leans on a much nearer second ball. After calibration the
tilt sensor (~0.02 deg over a 15-sample median) sets the per-swing pitch.

Image convention: rows grow downward, the frame as the recorder stores it
(already rotated upright), pinhole with principal point at the frame centre;
an offset principal point is absorbed by ``pitch_offset_deg`` (rows) and by
the aim (columns).
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Sequence

import numpy as np
from scipy import ndimage, optimize

BALL_DIAMETER_M = 0.04267
DEFAULT_PATH = Path.home() / ".config" / "openflight" / "camera-geometry.json"
FORMAT_VERSION = 1

# fit_ball
FIT_HALF_PX = 18
MIN_RADIUS_PX = 2.0
MAX_RADIUS_PX = 30.0
# Turf can hide the bottom of a ball on a mat: rows below centre + this many
# radii are left out of the fit; the sides and the top fix the centre and size.
OCCLUSION_FROM = 0.45
SATURATED_LEVEL = 245.0  # a patch this bright has clipped pixels
# find_balls
SEARCH_TOP = 0.30  # fraction of the frame height above which no resting ball is sought
PEAK_MIN_SEPARATION_PX = 10
PEAK_NOISE_K = 6.0
MAX_FIT_RMS_RATIO = 0.15  # residual rms against the ball's contrast (a real ball: ~0.04)
MAX_FIT_SIGMA_PX = 0.5  # a centre the fit cannot pin down is not a ball
MIN_BALL_RADIUS_PX = 3.0  # a ball further than ~3.8 m is too small to measure
MAX_ELONGATION = 4.0
WEAK_SPOT_RATIO = 0.2

# auto_height sanity limits: anything outside means a wrong ball or a bad tilt reading
AUTO_HEIGHT_LIMITS_M = (-0.30, 0.80)
AUTO_PITCH_LIMIT_DEG = 25.0
AUTO_ROLL_LIMIT_DEG = 20.0


# --- finding the ball to a fraction of a pixel --------------------------------------


@dataclass(frozen=True)
class BallFit:
    """A resting ball in the picture: centre and size in pixels."""

    u: float
    v: float
    radius_px: float
    contrast: float
    rms: float
    sigma_u: float = float("nan")
    sigma_v: float = float("nan")
    sigma_r: float = float("nan")

    @property
    def diameter_px(self) -> float:
        return 2.0 * self.radius_px


@dataclass(frozen=True)
class Pinhole:
    """The camera's intrinsics: focal length and principal point, in pixels."""

    focal_px: float = 535.0
    cx: float = 320.0
    cy: float = 200.0

    @classmethod
    def for_frame(cls, shape: tuple[int, int], focal_px: float = 535.0) -> "Pinhole":
        """The frame centre as the principal point, as flight_fit.CameraModel has it."""
        height, width = shape[:2]
        return cls(focal_px=float(focal_px), cx=width / 2.0, cy=height / 2.0)

    def rays(self, xx: np.ndarray, yy: np.ndarray) -> np.ndarray:
        """Unit rays (right, down, forward) through pixels."""
        d = np.stack(
            [(xx - self.cx) / self.focal_px, (yy - self.cy) / self.focal_px, np.ones_like(xx)],
            axis=-1,
        )
        return d / np.linalg.norm(d, axis=-1, keepdims=True)


def _model(params, rays: np.ndarray, pinhole: Pinhole):
    """The image of a lit sphere on a planar background, at each ray.

    params: u, v (where the sphere's centre projects), r (F * tan of its
    angular radius: its radius were it on the axis), blur (px), a0 (ambient),
    ax, ay, dome (the lamp), b0, bx, by (background plane, per px).

    The silhouette is the exact cone around the centre's ray, so a ball off
    the axis is the ellipse it really is. A circle fitted there would pull the
    centre by ~0.4 px at 15 deg off the axis with the bottom of the ball hidden.
    Returns the model and each ray's (xi, eta, rho): its place on the disk,
    right and down, in ball radii.
    """
    u, v, r, blur, a0, ax, ay, dome, b0, bx, by = params
    f = pinhole.focal_px
    c = np.array([(u - pinhole.cx) / f, (v - pinhole.cy) / f, 1.0])
    c /= np.linalg.norm(c)
    e1 = np.cross(np.array([0.0, 1.0, 0.0]), c)
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(c, e1)
    alpha = math.atan(r / f)
    along = rays @ c
    xi_s, eta_s = rays @ e1, rays @ e2
    angle = np.arctan2(np.hypot(xi_s, eta_s), along)
    rho = angle / alpha
    scale = angle / np.maximum(np.hypot(xi_s, eta_s), 1e-12) / alpha
    xi, eta = xi_s * scale, eta_s * scale
    # The edge, in pixels: (angle - alpha) * f, softened by the lens blur.
    disk = 0.5 * (1.0 - np.tanh((angle - alpha) * f / max(blur, 0.15)))
    # A Lambertian sphere: ambient light plus a lamp. The visible normal is
    # (xi, eta, toward the camera sqrt(1 - rho^2)), so the lamp's light is
    # linear in those three and never negative: past the terminator there is
    # ambient only. Without the dome the fit reads the darker limb as a
    # smaller ball; without the clip a ball lit from the side pulls the centre
    # toward its lit half.
    lamp = ax * xi + ay * eta + dome * np.sqrt(np.clip(1.0 - rho * rho, 0.0, 1.0))
    px = (rays[..., 0] / rays[..., 2]) * f + pinhole.cx - u
    py = (rays[..., 1] / rays[..., 2]) * f + pinhole.cy - v
    background = b0 + bx * px + by * py
    return background + disk * (a0 + np.maximum(lamp, 0.0)), (xi, eta, rho)


def _first_look(image: np.ndarray, u0: float, v0: float, half: int):
    """Rough centre and radius of the bright spot near (u0, v0), or None."""
    height, width = image.shape
    cu, cv = int(round(u0)), int(round(v0))
    r0, r1 = max(cv - half, 0), min(cv + half + 1, height)
    c0, c1 = max(cu - half, 0), min(cu + half + 1, width)
    patch = image[r0:r1, c0:c1]
    if patch.shape[0] < 9 or patch.shape[1] < 9:
        return None
    border = np.concatenate(
        [patch[:2].ravel(), patch[-2:].ravel(), patch[:, :2].ravel(), patch[:, -2:].ravel()]
    )
    signal = patch - float(np.median(border))
    peak = float(np.percentile(signal, 99.5))
    if peak <= 0:
        return None
    lit = signal > 0.3 * peak
    labels, _ = ndimage.label(lit)
    row = min(max(cv - r0, 0), labels.shape[0] - 1)
    col = min(max(cu - c0, 0), labels.shape[1] - 1)
    here = labels[row, col]
    if not here:
        # The seed sits just off the spot: take the brightest blob instead.
        here = labels.flat[int(np.argmax(np.where(lit, signal, -np.inf)))]
    blob = labels == here
    area = float(blob.sum())
    if area < 4:
        return None
    rows, cols = np.nonzero(blob)
    weights = signal[rows, cols]
    radius = max(math.sqrt(area / math.pi), MIN_RADIUS_PX)
    return (
        float(c0 + (weights * cols).sum() / weights.sum()),
        float(r0 + (weights * rows).sum() / weights.sum()),
        min(radius, MAX_RADIUS_PX),
    )


def _elongation(image: np.ndarray, u: float, v: float, radius: float) -> float:
    """Long over short axis of the bright spot at (u, v): ~1 for a ball (2-3 for
    the lit cap of a backlit one), far more for a club shaft or a mat edge."""
    half = int(math.ceil(2.0 * radius)) + 2
    height, width = image.shape
    r0, r1 = max(int(v) - half, 0), min(int(v) + half + 1, height)
    c0, c1 = max(int(u) - half, 0), min(int(u) + half + 1, width)
    patch = image[r0:r1, c0:c1]
    if patch.size < 9:
        return float("inf")
    border = np.concatenate([patch[0], patch[-1], patch[:, 0], patch[:, -1]])
    signal = np.clip(patch - np.median(border), 0.0, None)
    signal = np.where(signal > 0.3 * signal.max(), signal, 0.0)
    total = signal.sum()
    if total <= 0:
        return float("inf")
    yy, xx = np.mgrid[r0:r1, c0:c1]
    mu = (signal * xx).sum() / total, (signal * yy).sum() / total
    cxx = (signal * (xx - mu[0]) ** 2).sum() / total
    cyy = (signal * (yy - mu[1]) ** 2).sum() / total
    cxy = (signal * (xx - mu[0]) * (yy - mu[1])).sum() / total
    spread = math.sqrt(max((cxx - cyy) ** 2 / 4 + cxy * cxy, 0.0))
    major, minor = (cxx + cyy) / 2 + spread, (cxx + cyy) / 2 - spread
    return math.sqrt(major / max(minor, 1e-6))


def fit_ball(
    image: np.ndarray,
    u0: float,
    v0: float,
    *,
    half: int = FIT_HALF_PX,
    radius_guess: float | None = None,
    pinhole: Pinhole | None = None,
    starts: tuple[float, ...] = (0.95, 1.2, 1.45),
    max_nfev: int = 300,
) -> BallFit | None:
    """Sub-pixel centre and radius of the ball near (u0, v0), or None.

    ``u, v`` is where the sphere's centre projects; ``radius_px`` is
    F * tan(angular radius), the ball's radius were it on the axis, so its
    range is BALL_RADIUS / sin(atan(radius_px / F)) anywhere in the frame.

    The ball is a blurred disk shaded as a Lambertian sphere (ambient light
    plus one lamp, wherever it is) on a planar background. Rows low on the
    ball are left out because turf can hide them; the top and the sides fix
    the centre and size. A ball lit from above can look like a smaller ball
    sitting higher, so the fit starts from several sizes and keeps the best.
    Robust least squares, so a glint or a blade of grass does not pull it.
    """
    image = np.asarray(image, dtype=np.float64)
    height, width = image.shape
    pinhole = pinhole if pinhole is not None else Pinhole.for_frame(image.shape)
    if radius_guess is None:
        look = _first_look(image, u0, v0, half)
        if look is None:
            return None
        u0, v0, radius_guess = look
    half = max(half, int(math.ceil(2.4 * radius_guess)) + 3)
    cu, cv = int(round(u0)), int(round(v0))
    r0, r1 = max(cv - half, 0), min(cv + half + 1, height)
    c0, c1 = max(cu - half, 0), min(cu + half + 1, width)
    patch = image[r0:r1, c0:c1]
    if patch.shape[0] < 9 or patch.shape[1] < 9:
        return None
    yy, xx = np.meshgrid(
        np.arange(r0, r1, dtype=np.float64), np.arange(c0, c1, dtype=np.float64), indexing="ij"
    )
    rays = pinhole.rays(xx, yy)
    border = np.concatenate(
        [patch[:2].ravel(), patch[-2:].ravel(), patch[:, :2].ravel(), patch[:, -2:].ravel()]
    )
    b0 = float(np.median(border))
    peak = float(np.percentile(patch - b0, 99.5))
    if peak <= 0:
        return None
    noise = float(1.4826 * np.median(np.abs(border - b0))) + 0.5
    # A lit ball often clips: the model may not ask a clipped pixel to be brighter.
    ceiling = float(patch.max()) if patch.max() >= SATURATED_LEVEL else np.inf

    def evaluate(params):
        model, _disk = _model(params, rays, pinhole)
        # Rows low on the ball are left out, beside it too: turf hides the
        # ball's bottom, and the mat's edge often runs right under it.
        keep = yy <= params[1] + OCCLUSION_FROM * params[2]
        return np.minimum(model, ceiling), keep

    def residual(params):
        model, keep = evaluate(params)
        return np.where(keep, model - patch, 0.0).ravel()

    lower = np.array(
        [c0, r0, MIN_RADIUS_PX, 0.15, 0.0, -np.inf, -np.inf, -np.inf, -np.inf, -np.inf, -np.inf]
    )
    upper = np.array(
        [c1 - 1, r1 - 1, MAX_RADIUS_PX, 3.0, np.inf, np.inf, np.inf, np.inf, np.inf, np.inf, np.inf]
    )
    best = None
    for scale in starts:
        radius = radius_guess * scale
        # A bigger ball than the lit spot sits lower: its top edge stays put.
        start = np.array(
            [
                u0,
                v0 + (radius - radius_guess),
                radius,
                0.7,
                0.2 * peak,
                0.0,
                0.0,
                0.8 * peak,
                b0,
                0.0,
                0.0,
            ]
        )
        start = np.clip(start, lower + 1e-6, upper - 1e-6)
        try:
            result = optimize.least_squares(
                residual,
                start,
                bounds=(lower, upper),
                loss="soft_l1",
                f_scale=3.0 * noise,
                max_nfev=max_nfev,
            )
        except (ValueError, np.linalg.LinAlgError):
            continue
        if result.status > 0 and (best is None or result.cost < best.cost):
            best = result
    if best is None:
        return None
    u, v, r = best.x[:3]
    lit, (_xi, _eta, rho) = _model(np.concatenate([best.x[:8], [0.0, 0.0, 0.0]]), rays, pinhole)
    inside = rho < 0.9
    contrast = float(np.percentile(lit[inside], 90)) if inside.any() else 0.0
    mask = evaluate(best.x)[1].ravel()
    used = residual(best.x)[mask]
    rms = float(np.sqrt(np.mean(used**2))) if used.size else float("inf")
    sigma = (float("nan"),) * 3
    try:
        jac = best.jac[mask]
        dof = max(len(used) - len(best.x), 1)
        cov = np.linalg.pinv(jac.T @ jac) * (rms**2 * len(used) / dof)
        sigma = tuple(float(math.sqrt(max(cov[i, i], 0.0))) for i in range(3))
    except np.linalg.LinAlgError:
        pass
    return BallFit(
        u=float(u),
        v=float(v),
        radius_px=float(r),
        contrast=contrast,
        rms=rms,
        sigma_u=sigma[0],
        sigma_v=sigma[1],
        sigma_r=sigma[2],
    )


def _box_mean(image: np.ndarray, radius: int) -> np.ndarray:
    return ndimage.uniform_filter(image, size=2 * radius + 1, mode="nearest")


def find_balls(
    image: np.ndarray, *, max_balls: int = 4, pinhole: Pinhole | None = None
) -> list[BallFit]:
    """Resting balls in a still picture, nearest (largest) first.

    Bright round spots below the top ``SEARCH_TOP`` of the frame, found at two
    scales (far and near balls), each refined by ``fit_ball`` and kept only
    when it fits a ball well.
    """
    image = np.asarray(image, dtype=np.float64)
    height, _width = image.shape
    candidates: list[tuple[float, int, int]] = []
    for inner, outer in ((2, 8), (5, 18)):
        dog = _box_mean(image, inner) - _box_mean(image, outer)
        noise = float(1.4826 * np.median(np.abs(dog - np.median(dog)))) + 1e-6
        peaks = (dog == ndimage.maximum_filter(dog, size=2 * PEAK_MIN_SEPARATION_PX + 1)) & (
            dog > PEAK_NOISE_K * noise
        )
        peaks[: int(SEARCH_TOP * height)] = False
        rows, cols = np.nonzero(peaks)
        candidates += [(float(dog[r, c] / noise), int(r), int(c)) for r, c in zip(rows, cols)]
    candidates.sort(reverse=True)
    found: list[BallFit] = []
    tried: list[tuple[float, float, float]] = []
    strongest = 0.0
    for strength, row, col in candidates[: max_balls * 6]:
        # A white ball is among the strongest spots in view: once one is
        # found, spots far weaker are texture (~5 s saved on the Pi).
        if strength < WEAK_SPOT_RATIO * strongest:
            break
        if any(math.hypot(col - f.u, row - f.v) < f.radius_px * 1.5 for f in found):
            continue
        look = _first_look(image, float(col), float(row), FIT_HALF_PX)
        if look is None or any(math.hypot(look[0] - u, look[1] - v) < r for u, v, r in tried):
            continue
        tried.append(look)
        if _elongation(image, *look) > MAX_ELONGATION:
            continue
        # A quick single-start fit says whether it is worth the full one.
        quick = fit_ball(
            image,
            look[0],
            look[1],
            radius_guess=look[2],
            pinhole=pinhole,
            starts=(1.2,),
            max_nfev=60,
        )
        if (
            quick is None
            or quick.contrast <= 0
            or quick.rms > 2 * MAX_FIT_RMS_RATIO * quick.contrast
        ):
            continue
        fit = fit_ball(image, look[0], look[1], radius_guess=look[2], pinhole=pinhole)
        if fit is None or fit.contrast <= 0:
            continue
        if fit.rms > MAX_FIT_RMS_RATIO * fit.contrast or fit.radius_px < MIN_BALL_RADIUS_PX:
            continue
        if not max(fit.sigma_u, fit.sigma_v) <= MAX_FIT_SIGMA_PX:  # NaN fails too
            continue
        if any(
            math.hypot(fit.u - f.u, fit.v - f.v) < max(fit.radius_px, f.radius_px) * 1.5
            for f in found
        ):
            continue
        found.append(fit)
        strongest = max(strongest, strength)
        if len(found) >= max_balls:
            break
    return sorted(found, key=lambda f: -f.radius_px)


# --- the camera model used for calibration and per swing ----------------------------


def _ray_angles(u: float, v: float, *, cx: float, cy: float, roll_deg: float):
    """Unrolled pixel offsets of a point: (right, down) in pixels from the centre."""
    du, dv = u - cx, v - cy
    roll = math.radians(roll_deg)
    c, s = math.cos(roll), math.sin(roll)
    return du * c + dv * s, -du * s + dv * c


def depression_deg(v_down_px: float, focal_px: float, pitch_down_deg: float) -> float:
    """Angle of a pixel row below the horizon for a camera pitched down by ``pitch_down_deg``."""
    return math.degrees(math.atan2(v_down_px, focal_px)) + pitch_down_deg


@dataclass(frozen=True)
class PlaneSolve:
    """What two or more resting balls say about the camera.

    Heights and pitch are relative to the surface the reference ball rests on.
    """

    height_m: float  # lens above the reference ball's centre, perpendicular to its surface
    pitch_down_deg: float  # camera pitch relative to that surface, + looking down
    distances_m: tuple[float, ...]  # each ball's distance straight ahead of the lens
    residual_px: float
    sigma_height_m: float
    sigma_pitch_deg: float
    # The camera's roll relative to that surface (CameraGeometry's sense: +
    # left side down), when the balls were spread sideways enough to say.
    roll_deg: float | None = None
    sigma_roll_deg: float | None = None


# Radius noise floor for the uncertainty estimate: what the model itself can be
# off by on a real ball, beyond the fit's own statistical error. Garage clips
# (2026-11-19, lamp behind the ball, its near side in shadow) scatter ~0.3 px
# in diameter; lit from the camera's side it is far less.
RADIUS_FLOOR_PX = 0.15
MIN_DISTANCE_SPREAD = 1.25
# Balls this far apart across the picture (px) also fix the camera's roll.
MIN_ROLL_SPREAD_PX = 150.0
MAX_ROLL_SIGMA_DEG = 0.3  # a roll known worse than this is left as given


def forward_distance(ground_m, height_m, right_px, focal_px: float, pitch_down_rad):
    """A ball's distance straight ahead of the lens from its distance along the
    ground (what a tape measures, side offset included).

    The image row depends on the forward distance only; a ball 0.25 m to the
    side at 0.95 m is 3.4% nearer ahead than along the ground. Solves
    d^2 + x^2 = ground^2 with x = right_px / f * (d cos p + h sin p), the
    ball's offset to the side seen at ``right_px`` from the image centre.
    Works on arrays.
    """
    k2 = (np.asarray(right_px, dtype=float) / focal_px) ** 2
    c, s = np.cos(pitch_down_rad), np.sin(pitch_down_rad)
    h = np.asarray(height_m, dtype=float)
    a = 1.0 + k2 * c * c
    b = 2.0 * k2 * h * s * c
    q = k2 * h * h * s * s - np.asarray(ground_m, dtype=float) ** 2
    return (-b + np.sqrt(np.clip(b * b - 4.0 * a * q, 0.0, None))) / (2.0 * a)


def solve_plane(
    balls: Sequence[BallFit],
    *,
    reference_index: int,
    reference_distance_m: float,
    focal_px: float,
    cx: float,
    cy: float,
    roll_deg: float = 0.0,
    drops_m: Sequence[float] | None = None,
    solve_roll: bool | None = None,
    row_sigma_px: float = 0.1,
    samples: int = 300,
) -> PlaneSolve:
    """Lens height above the reference ball and the camera's pitch, from where
    two or more resting balls sit in the picture.

    The reference ball's distance from the lens along the ground is known (the
    hitting spot's setup distance); every other ball's distance follows from
    its size against the reference's, so nothing else is measured.
    ``drops_m[i]`` is how far ball i's surface sits below the reference's
    (0 for the same surface, the mat's thickness for a ball on the floor
    beside a mat). Exact for two balls, least squares for more.

    The pitch depends on angles and size ratios only: a reference distance
    off by 5% scales the height by 5% and leaves the pitch, the one number the
    calibration keeps, unchanged. What limits it is each ball's size, so the
    nearer ball should be much nearer (2 ft from the monitor against the
    5 ft hitting spot) and the balls lit from the camera's side.

    With three or more balls spread across the picture (``solve_roll`` None:
    decided by the spread) the camera's roll is solved too: balls level with
    each other on the surface sit on one row only if the camera is level
    across. Otherwise ``roll_deg`` is taken as given.

    Raises ValueError when the balls cannot fix the geometry: fewer than two,
    or all at about the same distance.
    """
    n = len(balls)
    if n < 2:
        raise ValueError("need two or more balls")
    if not 0 <= reference_index < n:
        raise ValueError("reference_index is not one of the balls")
    drops = np.zeros(n) if drops_m is None else np.asarray(drops_m, dtype=float)
    if drops.shape != (n,):
        raise ValueError("drops_m needs one value per ball")
    offsets = np.array([(b.u - cx, b.v - cy) for b in balls])
    radii = np.array([b.radius_px for b in balls])
    if np.any(radii <= 0):
        raise ValueError("every ball needs a positive size")
    spread = radii.max() / radii.min()
    if spread < MIN_DISTANCE_SPREAD:
        raise ValueError(
            "the balls are all about the same distance away: put one clearly nearer the monitor"
        )
    if solve_roll is None:
        across = offsets[:, 0].max() - offsets[:, 0].min()
        if n >= 3 and across >= MIN_ROLL_SPREAD_PX:
            rolled = solve_plane(
                balls,
                reference_index=reference_index,
                reference_distance_m=reference_distance_m,
                focal_px=focal_px,
                cx=cx,
                cy=cy,
                roll_deg=roll_deg,
                drops_m=drops_m,
                solve_roll=True,
                row_sigma_px=row_sigma_px,
                samples=samples,
            )
            # Balls at different distances but not side by side hardly say
            # anything about roll, and solving it then blurs the pitch.
            if rolled.sigma_roll_deg is not None and rolled.sigma_roll_deg <= MAX_ROLL_SIGMA_DEG:
                return rolled
        solve_roll = False
    elif solve_roll and n < 3:
        raise ValueError("the roll needs three or more balls, spread sideways")

    def model(params, offsets_obs, radii_obs):
        h, pitch = params[0], params[1]
        roll = params[2] if solve_roll else math.radians(roll_deg)
        c, s = math.cos(roll), math.sin(roll)
        rights = offsets_obs[:, 0] * c + offsets_obs[:, 1] * s
        downs = -offsets_obs[:, 0] * s + offsets_obs[:, 1] * c
        heights = h + drops
        ref_range = math.hypot(reference_distance_m, heights[reference_index])
        sines = np.sin(np.arctan(radii_obs / focal_px))
        ranges = ref_range * sines[reference_index] / sines
        grounds = np.sqrt(np.clip(ranges**2 - heights**2, 1e-6, None))
        dists = forward_distance(grounds, heights, rights, focal_px, pitch)
        # A ray depressed atan(height/distance) below the surface sits that much
        # less the camera's own downward pitch below the image centre.
        theta = np.arctan2(downs, focal_px)
        return (np.arctan2(heights, dists) - pitch - theta) * focal_px, dists

    def residual(params, offsets_obs=offsets, radii_obs=radii):
        return model(params, offsets_obs, radii_obs)[0]

    ref_theta = math.atan2(offsets[reference_index, 1], focal_px)
    start = [0.08, math.atan2(0.08, reference_distance_m) - ref_theta]
    scale = [0.05, 0.02]
    if solve_roll:
        start.append(math.radians(roll_deg))
        scale.append(0.02)
    first = optimize.least_squares(residual, np.array(start), x_scale=scale)
    res, dists = model(first.x, offsets, radii)
    unknowns = len(start)
    rms = float(np.sqrt(np.mean(res**2))) if n > unknowns else 0.0
    # Uncertainty: rows, columns and sizes jittered by what each fit can resolve.
    radius_sigma = np.array(
        [math.hypot(b.sigma_r if math.isfinite(b.sigma_r) else 0.0, RADIUS_FLOOR_PX) for b in balls]
    )
    rng = np.random.default_rng(0)
    draws = []
    for _ in range(samples):
        o = offsets + rng.normal(0.0, row_sigma_px, size=offsets.shape)
        r = radii + rng.normal(0.0, 1.0, size=n) * radius_sigma
        fit = optimize.least_squares(lambda p, o=o, r=r: residual(p, o, r), first.x, x_scale=scale)
        draws.append(fit.x)
    draws = np.array(draws)
    return PlaneSolve(
        height_m=float(first.x[0]),
        pitch_down_deg=float(math.degrees(first.x[1])),
        distances_m=tuple(float(d) for d in dists),
        residual_px=rms,
        sigma_height_m=float(draws[:, 0].std()),
        sigma_pitch_deg=float(math.degrees(draws[:, 1].std())),
        roll_deg=float(math.degrees(first.x[2])) if solve_roll else None,
        sigma_roll_deg=float(math.degrees(draws[:, 2].std())) if solve_roll else None,
    )


def combine_planes(planes: Sequence[PlaneSolve]) -> PlaneSolve:
    """One answer from several ball sets (the balls moved between stills).

    Each set's error comes mostly from the turf and grass around its balls,
    so sets taken with the balls in new places are independent and their
    inverse-variance mean is sqrt(n) better. ``residual_px`` becomes the
    spread between the sets' pitches, in pixels, as a check that they agree.
    """
    if not planes:
        raise ValueError("no ball sets to combine")
    if len(planes) == 1:
        return planes[0]
    floor_h, floor_p = 1e-4, 0.005  # no set is trusted beyond what any can resolve
    wh = np.array([1.0 / max(p.sigma_height_m, floor_h) ** 2 for p in planes])
    wp = np.array([1.0 / max(p.sigma_pitch_deg, floor_p) ** 2 for p in planes])
    heights = np.array([p.height_m for p in planes])
    pitches = np.array([p.pitch_down_deg for p in planes])
    spread = float(np.std(pitches)) * math.pi / 180.0
    rolled = [p for p in planes if p.roll_deg is not None and p.sigma_roll_deg is not None]
    roll = sigma_roll = None
    if rolled:
        wr = np.array([1.0 / max(p.sigma_roll_deg, floor_p) ** 2 for p in rolled])
        roll = float((wr * np.array([p.roll_deg for p in rolled])).sum() / wr.sum())
        sigma_roll = float(1.0 / math.sqrt(wr.sum()))
    return PlaneSolve(
        height_m=float((wh * heights).sum() / wh.sum()),
        pitch_down_deg=float((wp * pitches).sum() / wp.sum()),
        distances_m=tuple(d for p in planes for d in p.distances_m),
        residual_px=spread * 535.0,
        sigma_height_m=float(1.0 / math.sqrt(wh.sum())),
        sigma_pitch_deg=float(1.0 / math.sqrt(wp.sum())),
        roll_deg=roll,
        sigma_roll_deg=sigma_roll,
    )


# --- the tilt sensor's zero ----------------------------------------------------------


@dataclass(frozen=True)
class TiltZero:
    """The tilt sensor's own zero and the surface's slope where it was read.

    Pitch: + tilted back (the front up). Roll: + left side down, as seen from
    behind the case facing the target.
    """

    offset_deg: float  # pitch the sensor reads when the case stands level
    slope_up_deg: float  # how much the surface rises toward the target
    method: str
    roll_offset_deg: float | None = None  # roll the sensor reads when level across
    side_slope_deg: float | None = None  # the surface's own lean across, left side down


def tilt_zero_by_reversal(
    facing_target_deg: float,
    turned_around_deg: float,
    *,
    facing_roll_deg: float | None = None,
    turned_roll_deg: float | None = None,
) -> TiltZero:
    """From readings facing the target and turned around on the same spot.

    Turning the case round swaps front for back and left for right, so the
    surface's slopes change sign in the readings and the sensor's own offsets
    do not: half the sum is the offset, half the difference the slope.
    """
    rolls = facing_roll_deg is not None and turned_roll_deg is not None
    return TiltZero(
        offset_deg=(facing_target_deg + turned_around_deg) / 2.0,
        slope_up_deg=(facing_target_deg - turned_around_deg) / 2.0,
        method="reversal",
        roll_offset_deg=(facing_roll_deg + turned_roll_deg) / 2.0 if rolls else None,
        side_slope_deg=(facing_roll_deg - turned_roll_deg) / 2.0 if rolls else None,
    )


def tilt_zero_from_level(
    level_deg: float,
    facing_target_deg: float,
    *,
    level_roll_deg: float | None = None,
    facing_roll_deg: float | None = None,
) -> TiltZero:
    """From a reading on a known-level surface and one facing the target."""
    rolls = level_roll_deg is not None and facing_roll_deg is not None
    return TiltZero(
        offset_deg=level_deg,
        slope_up_deg=facing_target_deg - level_deg,
        method="level surface",
        roll_offset_deg=level_roll_deg if rolls else None,
        side_slope_deg=facing_roll_deg - level_roll_deg if rolls else None,
    )


# --- the stored calibration -----------------------------------------------------------


@dataclass(frozen=True)
class CameraCalibration:
    """Ties the camera to the tilt sensor.

    Pitch down = ``pitch_offset_deg`` - pitch reading. Roll (left side down,
    ``CameraGeometry.roll_deg``) = ``roll_offset_deg`` + roll reading when the
    sensor's roll was calibrated, else the fixed ``roll_deg``.
    """

    pitch_offset_deg: float
    focal_px: float
    cx: float
    cy: float
    roll_deg: float = 0.0
    tilt_offset_deg: float | None = None  # the sensor's own reading when level, if known
    created: str = ""
    method: str = ""
    details: dict = field(default_factory=dict)
    roll_offset_deg: float | None = None

    def camera_pitch_down_deg(self, tilt_reading_deg: float) -> float:
        """The camera's pitch below the horizon at this tilt reading."""
        return self.pitch_offset_deg - tilt_reading_deg

    def camera_roll_deg(self, roll_reading_deg: float | None) -> float:
        """The camera's roll against gravity at this roll reading (+ left side down)."""
        if self.roll_offset_deg is None or roll_reading_deg is None:
            return self.roll_deg
        return self.roll_offset_deg + roll_reading_deg

    def save(self, path: Path | str | None = None) -> Path:
        """Write it atomically (a reader never sees half a file); return the path."""
        target = Path(path) if path is not None else DEFAULT_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {"format": FORMAT_VERSION, **asdict(self)}
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, target)
        return target

    @classmethod
    def load(cls, path: Path | str | None = None) -> "CameraCalibration | None":
        """The saved calibration, or None when missing, unreadable or not this format."""
        target = Path(path) if path is not None else DEFAULT_PATH
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(raw, dict) or raw.get("format") != FORMAT_VERSION:
            return None
        known = {item.name for item in fields(cls)}
        try:
            calibration = cls(**{k: v for k, v in raw.items() if k in known})
        except TypeError:  # a required number missing
            return None
        numbers = (
            calibration.pitch_offset_deg,
            calibration.focal_px,
            calibration.cx,
            calibration.cy,
        )
        if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in numbers):
            return None
        return calibration


class CalibrationFile:
    """The stored calibration, re-read whenever the file changes, so a new
    calibration applies from the next swing without a restart."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else DEFAULT_PATH
        self._stamp: tuple[int, int] | None = None
        self._calibration: CameraCalibration | None = None

    def get(self) -> CameraCalibration | None:
        """The calibration as the file holds it now, or None."""
        try:
            stat = self.path.stat()
        except OSError:
            self._stamp, self._calibration = None, None
            return None
        stamp = (stat.st_mtime_ns, stat.st_size)
        if stamp != self._stamp:
            self._stamp = stamp
            self._calibration = CameraCalibration.load(self.path)
        return self._calibration


def calibrate(
    plane: PlaneSolve,
    tilt_reading_deg: float,
    zero: TiltZero,
    *,
    focal_px: float,
    cx: float,
    cy: float,
    roll_deg: float = 0.0,
    roll_reading_deg: float | None = None,
    details: dict | None = None,
) -> CameraCalibration:
    """The calibration from a plane solve, the tilt reading taken with it, and the zero.

    The balls' surface rises toward the target by ``zero.slope_up_deg``, so a
    camera pitched down by p relative to it is pitched down by p - slope
    relative to gravity. Across, likewise: the camera's roll against the
    surface (the balls' answer, else ``roll_deg``) plus the surface's lean is
    its roll against gravity, tied to the roll reading taken with the balls.
    """
    pitch_down_gravity = plane.pitch_down_deg - zero.slope_up_deg
    surface_roll = plane.roll_deg if plane.roll_deg is not None else roll_deg
    roll_offset = None
    if zero.side_slope_deg is not None and roll_reading_deg is not None:
        roll_offset = surface_roll + zero.side_slope_deg - roll_reading_deg
    return CameraCalibration(
        pitch_offset_deg=pitch_down_gravity + tilt_reading_deg,
        focal_px=focal_px,
        cx=cx,
        cy=cy,
        roll_deg=surface_roll,
        tilt_offset_deg=zero.offset_deg,
        roll_offset_deg=roll_offset,
        created=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        method=f"{len(plane.distances_m)} balls + tilt zero by {zero.method}",
        details={
            "plane_height_m": round(plane.height_m, 4),
            "plane_pitch_down_deg": round(plane.pitch_down_deg, 3),
            "plane_roll_deg": None if plane.roll_deg is None else round(plane.roll_deg, 3),
            "roll_measured": plane.roll_deg is not None,
            "slope_up_deg": round(zero.slope_up_deg, 3),
            "side_slope_deg": (
                None if zero.side_slope_deg is None else round(zero.side_slope_deg, 3)
            ),
            "tilt_reading_deg": round(tilt_reading_deg, 3),
            "roll_reading_deg": None if roll_reading_deg is None else round(roll_reading_deg, 3),
            "distances_m": [round(d, 3) for d in plane.distances_m],
            "residual_px": round(plane.residual_px, 3),
            "sigma_height_m": round(plane.sigma_height_m, 4),
            "sigma_pitch_deg": round(plane.sigma_pitch_deg, 3),
            "sigma_roll_deg": (
                None if plane.sigma_roll_deg is None else round(plane.sigma_roll_deg, 3)
            ),
            **(details or {}),
        },
    )


# --- every swing -------------------------------------------------------------------


@dataclass(frozen=True)
class AutoHeight:
    """This swing's camera geometry, measured: lens above the ball centre (gravity
    frame) and the horizontal distance to it."""

    height_m: float
    distance_m: float
    camera_pitch_down_deg: float
    depression_deg: float
    roll_deg: float = 0.0  # the camera's roll against gravity, + left side down


def auto_height(
    ball_u: float,
    ball_v: float,
    distance_m: float,
    tilt_reading_deg: float,
    calibration: CameraCalibration,
    roll_reading_deg: float | None = None,
    lens=None,
) -> AutoHeight:
    """The lens height above the ball centre for a ball seen at (u, v).

    ``distance_m`` is the lens-to-ball distance along the ground (the kiosk's
    setup, or the ball's size). The result's ``distance_m`` is the distance
    straight ahead, what ``flight_fit.CameraGeometry`` takes. Raises
    ValueError when the result is outside what a real setup can be: a wrong
    ball, a bad tilt reading or a stale calibration.
    """
    if not (math.isfinite(distance_m) and distance_m > 0):
        raise ValueError("the ball distance must be a positive number")
    if not math.isfinite(tilt_reading_deg):
        raise ValueError("the tilt reading must be a number")
    if roll_reading_deg is not None and not math.isfinite(roll_reading_deg):
        roll_reading_deg = None
    if lens is not None:  # the calibration is in the ideal camera (lens.py)
        ball_u, ball_v = lens.point_to_ideal(ball_u, ball_v)
    roll = calibration.camera_roll_deg(roll_reading_deg)
    if abs(roll) > AUTO_ROLL_LIMIT_DEG:
        raise ValueError(f"camera roll {roll:.1f} deg is outside +-{AUTO_ROLL_LIMIT_DEG:g}")
    right, dv = _ray_angles(ball_u, ball_v, cx=calibration.cx, cy=calibration.cy, roll_deg=roll)
    pitch = calibration.camera_pitch_down_deg(tilt_reading_deg)
    if abs(pitch) > AUTO_PITCH_LIMIT_DEG:
        raise ValueError(f"camera pitch {pitch:.1f} deg is outside +-{AUTO_PITCH_LIMIT_DEG:g}")
    dep = depression_deg(dv, calibration.focal_px, pitch)
    if abs(dep) >= 60.0:
        raise ValueError(f"the ball is {dep:.0f} deg below the horizon")
    forward, height = distance_m, 0.0
    for _ in range(3):  # the forward distance hardly depends on the height
        height = forward * math.tan(math.radians(dep))
        forward = float(
            forward_distance(distance_m, height, right, calibration.focal_px, math.radians(pitch))
        )
    lo, hi = AUTO_HEIGHT_LIMITS_M
    if not lo <= height <= hi:
        raise ValueError(
            f"lens {height * 100:.1f} cm above the ball is outside {lo * 100:g}..{hi * 100:g} cm"
        )
    return AutoHeight(
        height_m=height,
        distance_m=forward,
        camera_pitch_down_deg=pitch,
        depression_deg=dep,
        roll_deg=roll,
    )
