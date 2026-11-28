"""Synthetic stills of resting golf balls, ray-cast through a pinhole camera.

The test scene for the camera's self-measuring geometry: exact sphere
silhouettes (an off-axis ball is an ellipse), Lambertian shading with a lamp
to one side, textured turf, blades of grass over the bottom of each ball,
lens blur and sensor noise.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import ndimage

BALL_RADIUS_M = 0.04267 / 2
FOCAL_PX = 535.0
WIDTH, HEIGHT = 640, 400


@dataclass(frozen=True)
class SceneBall:
    """A ball's centre: ``lateral_m`` right of the lens, ``distance_m`` ahead
    along the surface, its surface ``drop_m`` below the reference surface."""

    lateral_m: float
    distance_m: float
    drop_m: float = 0.0


def project(
    lateral_m: float, distance_m: float, below_m: float, *, pitch_down_deg: float
) -> tuple[float, float]:
    """Pixel of a point ``below_m`` under the lens (surface frame)."""
    p = math.radians(pitch_down_deg)
    fwd = np.array([0.0, math.cos(p), -math.sin(p)])
    up = np.array([0.0, math.sin(p), math.cos(p)])
    point = np.array([lateral_m, distance_m, -below_m])
    depth = point @ fwd
    return WIDTH / 2 + FOCAL_PX * lateral_m / depth, HEIGHT / 2 - FOCAL_PX * (point @ up) / depth


def render(
    balls: list[SceneBall],
    *,
    height_m: float,
    pitch_down_deg: float,
    seed: int = 0,
    grass: bool = True,
    noise: float = 1.5,
    blur_px: float = 0.8,
    light: tuple[float, float, float] = (0.3, 0.4, -0.85),
    supersample: int = 3,
    background: float = 55.0,
    ambient: float = 100.0,
    lamp_level: float = 110.0,
) -> tuple[np.ndarray, list[tuple[float, float]]]:
    """A still (float, 0..255) and each ball centre's true pixel.

    ``height_m`` is the lens above the reference ball's centre, perpendicular
    to its surface; the camera looks down by ``pitch_down_deg`` relative to it.
    """
    rng = np.random.default_rng(seed)
    ss = supersample
    p = math.radians(pitch_down_deg)
    fwd = np.array([0.0, math.cos(p), -math.sin(p)])
    up = np.array([0.0, math.sin(p), math.cos(p)])
    right = np.array([1.0, 0.0, 0.0])
    offsets = (np.arange(ss) + 0.5) / ss - 0.5
    us = (np.arange(WIDTH)[:, None] + offsets[None, :]).ravel()
    vs = (np.arange(HEIGHT)[:, None] + offsets[None, :]).ravel()
    uu, vv = np.meshgrid(us, vs)
    rays = (
        fwd[None, None, :]
        + ((uu - WIDTH / 2) / FOCAL_PX)[..., None] * right[None, None, :]
        - ((vv - HEIGHT / 2) / FOCAL_PX)[..., None] * up[None, None, :]
    )
    rays /= np.linalg.norm(rays, axis=-1, keepdims=True)
    image = np.full(uu.shape, background)
    nearest = np.full(uu.shape, np.inf)
    lamp = np.asarray(light, dtype=float)
    lamp /= np.linalg.norm(lamp)
    truths = []
    for ball in balls:
        centre = np.array([ball.lateral_m, ball.distance_m, -(height_m + ball.drop_m)])
        truths.append(
            project(
                ball.lateral_m,
                ball.distance_m,
                height_m + ball.drop_m,
                pitch_down_deg=pitch_down_deg,
            )
        )
        b = rays @ centre
        disc = b * b - (centre @ centre - BALL_RADIUS_M**2)
        hit = disc > 0
        t = np.where(hit, b - np.sqrt(np.where(hit, disc, 0.0)), np.inf)
        closer = hit & (t < nearest)
        points = rays * np.where(hit, t, 0.0)[..., None]
        normals = (points - centre) / BALL_RADIUS_M
        lambert = np.clip(-(normals @ lamp), 0.0, None)
        shade = ambient + lamp_level * lambert
        image = np.where(closer, shade, image)
        nearest = np.where(closer, t, nearest)
    image = image.reshape(HEIGHT, ss, WIDTH, ss).mean(axis=(1, 3))
    turf = ndimage.gaussian_filter(rng.normal(0.0, 14.0, (HEIGHT, WIDTH)), 1.0)
    turf_mask = image < background + 1
    image = image + turf * turf_mask
    image = ndimage.gaussian_filter(image, blur_px)
    if grass:
        for (u, v), ball in zip(truths, balls):
            r = FOCAL_PX * BALL_RADIUS_M / math.hypot(ball.distance_m, height_m)
            for _ in range(10):
                col = int(round(u + rng.uniform(-r, r)))
                top = int(round(v + r * rng.uniform(0.6, 0.95)))
                image[top : int(v + r + 3), col : col + 1] = background + rng.normal(0.0, 6.0)
    image = image + rng.normal(0.0, noise, image.shape)
    return np.clip(np.round(image), 0, 255), truths
