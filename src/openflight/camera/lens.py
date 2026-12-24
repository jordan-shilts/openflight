"""The camera lens as measured, mapped onto the ideal pinhole the fits assume.

Every camera fit (flight_fit.CameraModel, self_geometry, aim) works in an
ideal pinhole camera: focal VIRTUAL_FOCAL_PX, principal point at the frame
centre, no distortion. The real lens differs (measured with a checkerboard,
camera-lens.json): a slightly longer focal length, a centre ~36 px below the
frame's, and strong barrel distortion toward the edges.

Lens.to_ideal takes a pixel of the real picture to where that same ray lands
in the ideal camera; Lens.to_real goes back. So a fit keeps its pinhole
formulas, maps what it measures in the picture with to_ideal, and maps what it
predicts with to_real before comparing with the picture. Without a lens file
nothing changes.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

VIRTUAL_FOCAL_PX = 535.0
DEFAULT_PATH = Path.home() / ".config" / "openflight" / "camera-lens.json"
UNDISTORT_ITERATIONS = 12


@dataclass(frozen=True)
class Lens:
    """OpenCV-style intrinsics of the real camera, for one frame size."""

    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float
    k1: float = 0.0
    k2: float = 0.0
    p1: float = 0.0
    p2: float = 0.0
    k3: float = 0.0

    @property
    def virtual_cx(self) -> float:
        return self.width / 2.0

    @property
    def virtual_cy(self) -> float:
        return self.height / 2.0

    def _distort(self, x, y):
        r2 = x * x + y * y
        radial = 1.0 + r2 * (self.k1 + r2 * (self.k2 + r2 * self.k3))
        xd = x * radial + 2.0 * self.p1 * x * y + self.p2 * (r2 + 2.0 * x * x)
        yd = y * radial + self.p1 * (r2 + 2.0 * y * y) + 2.0 * self.p2 * x * y
        return xd, yd

    def to_real(self, u, v):
        """Ideal-camera pixels -> real-picture pixels (arrays broadcast)."""
        x = (np.asarray(u, dtype=float) - self.virtual_cx) / VIRTUAL_FOCAL_PX
        y = (np.asarray(v, dtype=float) - self.virtual_cy) / VIRTUAL_FOCAL_PX
        xd, yd = self._distort(x, y)
        return self.fx * xd + self.cx, self.fy * yd + self.cy

    def offsets_to_real(self, du, dv, *, shift, origin):
        """``to_real`` of ideal pixels (shift + offset), counted from ``origin``.

        In the offsets' own precision: float32 stays float32 (the flight
        search's rough pass), since only small numbers are added to them."""
        kind = du.dtype.type
        scale = kind(1.0 / VIRTUAL_FOCAL_PX)
        x = du * scale + kind((shift[0] - self.virtual_cx) / VIRTUAL_FOCAL_PX)
        y = dv * scale + kind((shift[1] - self.virtual_cy) / VIRTUAL_FOCAL_PX)
        k1, k2, k3, p1, p2 = (kind(k) for k in (self.k1, self.k2, self.k3, self.p1, self.p2))
        two = kind(2.0)
        xx, yy, xy = x * x, y * y, x * y
        r2 = xx + yy
        radial = kind(1.0) + r2 * (k1 + r2 * (k2 + r2 * k3))
        xd = x * radial + two * p1 * xy + p2 * (r2 + two * xx)
        yd = y * radial + p1 * (r2 + two * yy) + two * p2 * xy
        return (
            kind(self.fx) * xd + kind(self.cx - origin[0]),
            kind(self.fy) * yd + kind(self.cy - origin[1]),
        )

    def to_ideal(self, u, v):
        """Real-picture pixels -> ideal-camera pixels (arrays broadcast)."""
        xd = (np.asarray(u, dtype=float) - self.cx) / self.fx
        yd = (np.asarray(v, dtype=float) - self.cy) / self.fy
        x, y = xd, yd
        for _ in range(UNDISTORT_ITERATIONS):  # fixed point; converges well inside the frame
            ex, ey = self._distort(x, y)
            x, y = x + (xd - ex), y + (yd - ey)
        return x * VIRTUAL_FOCAL_PX + self.virtual_cx, y * VIRTUAL_FOCAL_PX + self.virtual_cy

    def point_to_ideal(self, u: float, v: float) -> tuple[float, float]:
        iu, iv = self.to_ideal(u, v)
        return float(iu), float(iv)

    def point_to_real(self, u: float, v: float) -> tuple[float, float]:
        ru, rv = self.to_real(u, v)
        return float(ru), float(rv)

    def scale_at(self, u: float, v: float) -> float:
        """Ideal pixels per real pixel near (u, v): for sizes, such as a ball's."""
        h = 3.0
        iu, iv = self.to_ideal([u - h, u + h, u, u], [v, v, v - h, v + h])
        across = math.hypot(iu[1] - iu[0], iv[1] - iv[0])
        down = math.hypot(iu[3] - iu[2], iv[3] - iv[2])
        return float((across + down) / (4 * h))

    @classmethod
    def from_dict(cls, raw: dict) -> "Lens":
        width, height = raw["image_size"]
        keys = ("fx", "fy", "cx", "cy", "k1", "k2", "p1", "p2", "k3")
        return cls(
            width=int(width), height=int(height), **{k: float(raw.get(k, 0.0)) for k in keys}
        )


def load(path: Path | str | None = None) -> Lens | None:
    """The measured lens, or None when there is no lens file or OPENFLIGHT_LENS=off."""
    if os.environ.get("OPENFLIGHT_LENS", "").lower() in ("off", "0", "no"):
        return None
    path = Path(path) if path is not None else DEFAULT_PATH
    try:
        return Lens.from_dict(json.loads(path.read_text()))
    except (OSError, ValueError, KeyError, TypeError):
        return None
