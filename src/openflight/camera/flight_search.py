"""The flight fit's grid search, faster, with the same answer to the last bit.

``flight_fit.fit_flight`` scores every (hla, vla, impact) of a grid in float64
and takes the best. On the Pi that was most of the wait after a strike. Here
the whole grid is first scored roughly, in float32 with the arithmetic that
does not change along an axis done once (``Screen``). Only the cells that
could still be the best, given how far the rough score can be off, are then
scored by the caller's own float64 ``score``, and the best is picked from
those. The winner and its score are therefore the full search's own.

How far off (``Screen.margin``): a rough position is within ``POSITION_ERROR_PX``
of the exact one (float32 rounding at a 640 px frame is ~2e-4 px), so a
bilinear sample is off by at most that times the map's steepest step, plus
rounding. Two things jump instead of drifting: a sample leaves the map at its
border, and a frame counts only once the ball has moved ``min_travel_m``.
The second is decided in float64, exactly. Samples within
``POSITION_ERROR_PX`` outside the border are counted, so the rough score can
only be too high there, which never loses a cell.
"""

from __future__ import annotations

import math
from typing import Callable

import numpy as np

# Over ten times the largest difference seen between the rough and exact positions.
POSITION_ERROR_PX = 5e-3
# Rough scores this many cells from the best are first scored exactly, to have
# a true score to beat.
FIRST_LOOK = 16
# Exact scoring goes in pieces of this many cells (their temporaries stay in cache).
EXACT_CHUNK = 2048

Grids = tuple[np.ndarray, np.ndarray, np.ndarray]


class Screen:
    """Rough scores of whole grids over one set of blob maps."""

    def __init__(  # pylint: disable=too-many-arguments
        self,
        maps: np.ndarray,
        times_s: np.ndarray,
        camera,
        speed_mps: float,
        *,
        origin: tuple[int, int],
        gravity_mps2: float,
        min_travel_m: float,
        sample_clip: float,
    ):
        self.times_s = times_s
        self.camera = camera
        self.speed_mps = speed_mps
        self.origin = origin
        self.gravity_mps2 = gravity_mps2
        self.min_travel_m = min_travel_m
        self.sample_clip = sample_clip
        count, self.height, self.width = maps.shape
        # Each pixel's bilinear patch as (value, step right, step down, twist),
        # side by side in memory: one gather a sample instead of four.
        cells = np.zeros((count, self.height, self.width, 4), dtype=np.float32)
        cells[..., 0] = maps
        cells[:, :, :-1, 1] = maps[:, :, 1:] - maps[:, :, :-1]
        cells[:, :-1, :, 2] = maps[:, 1:, :] - maps[:, :-1, :]
        cells[:, :-1, :, 3] = cells[:, 1:, :, 1] - cells[:, :-1, :, 1]
        steepest = max(
            float(np.abs(cells[..., 1]).max(initial=0.0)),
            float(np.abs(cells[..., 2]).max(initial=0.0)),
        )
        largest = float(np.abs(cells[..., 0]).max(initial=0.0))
        self.cells = cells.reshape(-1, 4)
        # both axes can be off at once; rounding of the value itself on top
        self.margin = count * (2.0 * POSITION_ERROR_PX * steepest + 1e-5 * (largest + 1.0))

    def scores(self, grids: Grids) -> np.ndarray:
        """The rough score of every (hla, vla, impact), shaped like the grid."""
        hla, vla, impact = grids
        flown = np.clip(self.times_s - impact[:, None], 0.0, None)
        travel = flown * self.speed_mps
        # the (impact, frame) pairs in which the ball has moved, by impact
        impact_of, frame_of = np.nonzero(travel > self.min_travel_m)
        out = np.zeros((len(hla), len(vla), len(impact)), dtype=np.float32)
        if len(impact_of) == 0:
            return out
        used, starts = np.unique(impact_of, return_index=True)
        moved = travel[impact_of, frame_of]
        along = np.cos(vla)[:, None] * moved
        up = self.camera.ball_z + np.sin(vla)[:, None] * moved
        if self.gravity_mps2:
            up = up - 0.5 * self.gravity_mps2 * flown[impact_of, frame_of] ** 2
        cos_pitch, sin_pitch = math.cos(self.camera.pitch), math.sin(self.camera.pitch)
        depth_up = (up * sin_pitch + self.camera.ball_y * cos_pitch).astype(np.float32)
        rise_up = (self.camera.ball_y * sin_pitch - up * cos_pitch).astype(np.float32)
        along = along.astype(np.float32)
        frame_start = (frame_of * self.height * self.width).astype(np.int32)
        for n, angle in enumerate(hla):
            side, ahead = math.sin(angle), math.cos(angle)
            scale = self.camera.f / (depth_up + np.float32(ahead * cos_pitch) * along)
            du = (np.float32(self.camera.ball_x) + np.float32(side) * along) * scale
            dv = (rise_up + np.float32(ahead * sin_pitch) * along) * scale
            value = self._sample(*self._pixels(du, dv), frame_start)
            out[n][:, used] = np.add.reduceat(value, starts, axis=1)
        return out

    def _pixels(self, du: np.ndarray, dv: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Map pixels of ideal-camera offsets (``CameraModel.project``)."""
        camera = self.camera
        row0, col0 = self.origin
        if camera.sin_roll:
            cos_roll, sin_roll = np.float32(camera.cos_roll), np.float32(camera.sin_roll)
            du, dv = du * cos_roll - dv * sin_roll, du * sin_roll + dv * cos_roll
        if camera.lens is None:
            return du + np.float32(camera.cx - col0), dv + np.float32(camera.cy - row0)
        return camera.lens.offsets_to_real(
            du, dv, shift=(camera.cx, camera.cy), origin=(col0, row0)
        )

    def _sample(self, u: np.ndarray, v: np.ndarray, frame_start: np.ndarray) -> np.ndarray:
        """Bilinear samples, clipped as the score clips them; 0 off the map."""
        right, bottom = self.width - 1, self.height - 1
        slack = np.float32(POSITION_ERROR_PX)
        inside = (u >= -slack) & (u < right + slack) & (v >= -slack) & (v < bottom + slack)
        np.clip(u, 0, np.float32(right - 0.001), out=u)
        np.clip(v, 0, np.float32(bottom - 0.001), out=v)
        u0 = u.astype(np.int32)
        v0 = v.astype(np.int32)
        cells = self.cells.take(frame_start + v0 * self.width + u0, axis=0)
        fu = u - u0
        fv = v - v0
        value = cells[..., 0] + fu * cells[..., 1] + fv * (cells[..., 2] + fu * cells[..., 3])
        np.clip(value, 0.0, np.float32(self.sample_clip), out=value)
        value *= inside
        return value


def best_cell(
    screen: Screen, score: Callable[..., np.ndarray], grids: Grids
) -> tuple[tuple[int, int, int], float]:
    """The index and score of the first best cell of the grid, as
    ``np.argmax`` of ``score`` over all of it gives them.

    ``score(hla, vla, impact)`` is the exact score of arrays of cells."""
    rough = screen.scores(grids).ravel()
    shape = tuple(len(grid) for grid in grids)

    def exact(cells: np.ndarray) -> np.ndarray:
        parts = []
        for start in range(0, len(cells), EXACT_CHUNK):
            index = np.unravel_index(cells[start : start + EXACT_CHUNK], shape)
            parts.append(score(*(grid[i] for grid, i in zip(grids, index))))
        return np.concatenate(parts)

    look = min(FIRST_LOOK, len(rough))
    to_beat = float(exact(np.argpartition(rough, len(rough) - look)[-look:]).max())
    # every cell whose exact score can reach it, in grid order (the first wins a tie)
    cells = np.flatnonzero(rough >= to_beat - screen.margin)
    values = exact(cells)
    winner = int(np.argmax(values))
    index = np.unravel_index(int(cells[winner]), shape)
    return tuple(int(i) for i in index), float(values[winner])


__all__ = ["Screen", "best_cell"]
