"""See a struck ball go: a lone ball-sized bright spot moving off a resting ball's spot.

``strike_check`` doubts a spot that emptied while much around it changed: feet
walking over the ball do that. So does a club that digs in under a soft mat. On the
round of 2026-12-24 six strikes bunched the mat up or folded it over: three went up as
unsure and three never showed, although the ball is plain to see in the air in all but
one. A foot, a leg or a hand puts no lone ball in the air above the spot, so seeing one
settles the doubt.

Two answers, because they are worth different things:

* ``FLEW``: the ball left the spot as the spot emptied and kept going on a line. That is
  a strike like any other;
* ``POPPED``: a ball in the air above the spot, but not on such a line: the mat folded
  over it and threw it up. A swing hit something, yet the radars read the mat and
  the club as much as the ball, so its speed is nobody's word.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from openflight.camera.spot_track import isolation, spot_centre

FLEW, POPPED = "flew", "popped"

# Only bright balls count: a ball still in the lamp's light. Darker ones past it are
# as easily a clubhead. Counts above the brightest of eight patches around the spot.
MIN_ISOLATION = 25.0
# Width against the resting ball's: a ball blooms at first and shrinks as it goes.
WIDTH_RATIO = (0.5, 1.6)
# Where a ball just hit can be, in resting-ball widths from its spot: either side,
# and above. Not below it: that is the floor's reflection.
SIDE_DIAMETERS = 9.0
ABOVE_DIAMETERS = 12.0
BELOW_DIAMETERS = 0.3
# Frames in a row the ball must be seen, and how far (px) it may be off the line
# its last two places give.
MIN_FRAMES = 4
STEP_TOLERANCE_PX = 5.0
MAX_STEP_DIAMETERS = 2.5
# A ball that flew: it moved at least this many px a frame (a 20 mph chip moves ~4 px)
# and its line, run back, meets the spot within this many ball widths and frames of the
# moment the spot emptied.
FLEW_MIN_STEP_PX = 2.5
FLEW_MAX_MISS_DIAMETERS = 1.0
FLEW_WITHIN_FRAMES = 4
# A ball that popped up is clear of the mat by this many of its widths at some point, and
# it does move: a glint standing on a fold of the mat does not.
POPPED_MIN_RISE_DIAMETERS = 0.8
POPPED_MIN_TRAVEL_PX = 5.0


@dataclass(frozen=True)
class BallAway:
    """The ball seen after its spot emptied."""

    how: str  # FLEW or POPPED
    frames: tuple[int, ...]
    places: tuple[tuple[float, float], ...]  # (x, y), one per frame


def _lone_spots(change: np.ndarray, x: int, y: int, diameter: float) -> list[tuple[float, float]]:
    """(x, y) of every lone ball-sized bright spot around the resting place."""
    height, width = change.shape
    top = max(0, int(y - ABOVE_DIAMETERS * diameter))
    bottom = min(height, int(y + 3 * diameter))
    left = max(0, int(x - SIDE_DIAMETERS * diameter))
    right = min(width, int(x + SIDE_DIAMETERS * diameter))
    part = change[top:bottom, left:right]
    found = []
    # near the lamp the ball is its full width, further on it is smaller
    for radius in (0.5 * diameter, 0.35 * diameter):
        alone = isolation(part, radius)
        reach = max(2, int(diameter / 2))
        padded = np.pad(alone, reach, constant_values=-np.inf)
        for row, column in np.argwhere(alone >= MIN_ISOLATION):
            around = padded[row : row + 2 * reach + 1, column : column + 2 * reach + 1]
            if alone[row, column] < around.max():
                continue
            centre = spot_centre(part, int(column), int(row), radius)
            if centre is None:
                continue
            if not WIDTH_RATIO[0] <= centre[2] / diameter <= WIDTH_RATIO[1]:
                continue
            place = (centre[0] + left, centre[1] + top)
            if place[1] > y + BELOW_DIAMETERS * diameter:
                continue
            if all(math.dist(place, other) > reach for other in found):
                found.append(place)
    return found


def _tracks(spots: list[list[tuple[float, float]]], max_step: float):
    """Every run of spots, one a frame, each on the line of the two before it."""
    runs = []
    for first, here in enumerate(spots[:-1]):
        for start in here:
            for second in spots[first + 1]:
                if math.dist(start, second) > max_step:
                    continue
                run = [start, second]
                for following in spots[first + 2 :]:
                    expected = (2 * run[-1][0] - run[-2][0], 2 * run[-1][1] - run[-2][1])
                    near = min(following, key=lambda s, e=expected: math.dist(s, e), default=None)
                    if near is None or math.dist(near, expected) > STEP_TOLERANCE_PX:
                        break
                    run.append(near)
                if len(run) >= MIN_FRAMES:
                    runs.append((first, run))
    return runs


def _flew(first: int, run, spot: tuple[float, float], diameter: float) -> bool:
    """Whether a run left the spot as it emptied (frame 0) and kept going."""
    if first > FLEW_WITHIN_FRAMES:
        return False
    (x0, y0), (x1, y1) = run[0], run[MIN_FRAMES - 1]
    step = ((x1 - x0) / (MIN_FRAMES - 1), (y1 - y0) / (MIN_FRAMES - 1))
    speed = math.hypot(*step)
    if speed < FLEW_MIN_STEP_PX:
        return False
    away = (x0 - spot[0], y0 - spot[1])
    frames_back = (away[0] * step[0] + away[1] * step[1]) / speed**2
    miss = math.hypot(away[0] - frames_back * step[0], away[1] - frames_back * step[1])
    return (
        miss <= FLEW_MAX_MISS_DIAMETERS * diameter
        and abs(first - frames_back) <= FLEW_WITHIN_FRAMES
        and math.dist(run[-1], spot) > math.dist(run[0], spot)
    )


def _popped(run, spot: tuple[float, float], diameter: float) -> bool:
    """Whether a run is a ball thrown up above its spot."""
    travel = max(math.dist(place, run[0]) for place in run)
    rise = max(spot[1] - place[1] for place in run)
    return travel >= POPPED_MIN_TRAVEL_PX and rise >= POPPED_MIN_RISE_DIAMETERS * diameter


def ball_away(
    frames: np.ndarray, before: np.ndarray, spot: tuple[int, int], gone_at: int, diameter: float
) -> BallAway | None:
    """The ball seen in the air after its spot at (x, y) emptied in frame ``gone_at``.

    ``frames`` are the clip's, each under the light before the swing; ``before`` is the
    scene then, the ball in its place."""
    x, y = spot
    spots = [_lone_spots(frame - before, x, y, diameter) for frame in frames[gone_at:]]
    best = None
    for first, run in _tracks(spots, MAX_STEP_DIAMETERS * diameter):
        if _flew(first, run, spot, diameter):
            how = FLEW
        elif _popped(run, spot, diameter):
            how = POPPED
        else:
            continue
        rank = (how == FLEW, len(run))
        if best is None or rank > best[0]:
            seen = tuple(range(gone_at + first, gone_at + first + len(run)))
            best = (rank, BallAway(how, seen, tuple(run)))
    return None if best is None else best[1]
