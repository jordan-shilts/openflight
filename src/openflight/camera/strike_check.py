"""Did the resting ball leave in this clip? The recorder's clip check.

``measure_ball_before_impact`` finds the spot a ball left behind, anywhere in
the frame. Alone it also took things that were not the ball, and with an OPS
"ball" read off a body or a club those posted:

* 2026-12-23 seq 60 (hole 12): a practice swing beside the ball posted as the
  tee shot. The "ball" was a 7 px change on the golfer's legs at (70, 110),
  240 px from the ball, which sat still all clip long.
* 2026-12-19 15:28 (folder 20261212_230200) clip 10: no ball at all; a hand
  holding a phone in front of the lens gave a 12.6 px change at the bottom
  edge, and an OPS "chip" of 42 mph posted.
* seq 24, 70 and 97 (drives): the change it found was a reflection or the
  screen, 30-70 px from the ball; the ball itself had left.

So a ball left only when a resting ball's own spot emptied the way a struck
ball's does (``spot_departure``): a bright spot that sat still before the
swing, went dark within a few frames of the trigger and stayed dark to the
clip's end, with nothing moving over its surroundings just before. Across the
nine sessions on the Mac (the falsehits agent's labels, joined by time) that
holds for all 192 real strikes and for none of the 40 non-strikes the OPS or
TI read a ball on. The reported ball is the change found when it sits on that
spot, else the spot itself, so the ball's size and place stay the ball's.

The thresholds come from those same sessions, so the margins are thin: the
real strikes' worst were a level of 109 (limit 100), 4 frames to leave
(limit 4) and a ring change of 0.047 (limit 0.06).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import ndimage

from openflight.camera.ball_size import BallSize, measure_ball_before_impact
from openflight.camera.flight_fit import RestingBall, find_resting_ball

# Where a resting ball is looked for, as fractions of the frame (rows, then
# columns). Every session's ball sat in x 230-402, y 217-252 of 640 x 400; the
# window is wider, and the last accepted ball's surroundings are always looked at.
SPOT_ROWS = (0.4625, 0.75)
SPOT_COLS = (0.265, 0.78)
SPOT_LOOK_AROUND_PREVIOUS_PX = 40
SPOT_MAX = 6  # brightest spots looked at
SPOT_SPACING_PX = 15
SPOT_MIN_TOPHAT = 25.0
BEFORE_FRAMES = 30  # the median of these is the scene before the swing
# A ball: its 9 x 9 core this much brighter than the 25 x 25 around it (real
# strikes 109 and up).
REST_MIN_LEVEL = 100.0
REST_MAX_JITTER = 0.15  # of the level, before the trigger
STILL_THERE_AT = 3  # frames before the trigger: still >= 0.8 of its level
GONE_LEVEL = 0.3  # of the level: the spot is empty
GONE_FROM = 6  # frames before the trigger, the first frame it may be gone in
GONE_BY = 8  # frames after the trigger, the last
# From >= 0.8 of its level to < 0.3 in this many frames: a ball leaves in 1
# (drives) to 4 (chips); a leg or an arm sliding over the spot takes longer.
SHARP_MAX_FRAMES = 4
END_FRAMES = 8  # the clip's last frames: the spot's median there
END_MAX_LEVEL = 0.3  # of the level; a club passing back over it is tolerated
# Nothing walked over the spot's surroundings just before the strike: the ring
# 12-30 px around it changed (by > 30) in at most this fraction of its pixels in
# frames t-8..t-4. Real strikes reached 0.047; the hand and phone of the 230200
# clip, and swings with a leg over the ball, are above.
RING_INNER_PX, RING_OUTER_PX = 12, 30
RING_CHANGE_LEVEL = 30.0
RING_MAX_CHANGED = 0.06
RING_FRAMES = (8, 3)  # range(t - 8, t - 3)
# The change found stands for the ball when it is this close to the emptied
# spot and not from the loose search (often the floor reflection).
SAME_BALL_PX = 15.0


@dataclass(frozen=True)
class SpotDeparture:
    """A resting ball's spot and how it emptied."""

    x: int
    y: int
    level: float
    gone_at: int  # frame index
    sharp_frames: int
    end_level: float  # fraction of the level
    ring_changed: float  # before impact
    diameter_px: float


@dataclass(frozen=True)
class StrikeCheck:
    """One clip's verdict. ``ball`` is where a ball left from, None when none did."""

    ball: BallSize | None
    found: BallSize | None  # what the departure search found
    rest: SpotDeparture | None  # the resting ball's spot that emptied
    rest_left: bool
    note: str
    watched: bool = True  # the clip was long enough to watch the spots

    @property
    def left(self) -> bool:
        return self.ball is not None

    def to_record(self) -> dict:
        def xy(item):
            if item is None:
                return None
            return [round(float(item.x), 1), round(float(item.y), 1), round(item.diameter_px, 1)]

        record = {
            "left": self.left,
            "ball": xy(self.ball),
            "found": xy(self.found),
            "found_by": None if self.found is None else self.found.found_by,
            "rest": xy(self.rest),
            "rest_left": self.rest_left,
            "note": self.note,
            "watched": self.watched,
        }
        if self.rest is not None:
            record["spot"] = {
                "level": round(self.rest.level, 1),
                "gone_at": self.rest.gone_at,
                "sharp_frames": self.rest.sharp_frames,
                "end_level": round(self.rest.end_level, 2),
                "ring_changed": round(self.rest.ring_changed, 3),
            }
        return record


# Only the frames' part around the search areas is read (the whole frame took
# twice as long); this margin keeps every filter, ring and background median
# the same as on the whole frame.
CROP_MARGIN_PX = 45


def _areas(height: int, width: int, previous) -> list[tuple[int, int, int, int]]:
    """The search areas (r0, r1, c0, c1): the usual window, and around the last ball."""
    areas = [
        (
            int(SPOT_ROWS[0] * height),
            int(SPOT_ROWS[1] * height),
            int(SPOT_COLS[0] * width),
            int(SPOT_COLS[1] * width),
        )
    ]
    if previous is not None and all(math.isfinite(value) for value in previous):
        pad = SPOT_LOOK_AROUND_PREVIOUS_PX
        u, v = int(round(previous[0])), int(round(previous[1]))
        area = (max(0, v - pad), min(height, v + pad + 1), max(0, u - pad), min(width, u + pad + 1))
        if area[0] < area[1] and area[2] < area[3]:
            areas.append(area)
    return areas


def _spots(before: np.ndarray, areas, offset: tuple[int, int]) -> list[tuple[int, int]]:
    """The brightest compact spots in the areas, in the crop's own pixels."""
    tophat = ndimage.uniform_filter(before - ndimage.uniform_filter(before, 25), 5)
    window = np.full(tophat.shape, -1e9, np.float32)
    for r0, r1, c0, c1 in areas:
        rows = slice(r0 - offset[0], r1 - offset[0])
        cols = slice(c0 - offset[1], c1 - offset[1])
        window[rows, cols] = tophat[rows, cols]
    peaks = (window == ndimage.maximum_filter(window, 2 * SPOT_SPACING_PX + 1)) & (
        window > SPOT_MIN_TOPHAT
    )
    ys, xs = np.nonzero(peaks)
    order = np.argsort(window[ys, xs])[::-1][:SPOT_MAX]
    return [(int(ys[k]), int(xs[k])) for k in order]


def _ring() -> np.ndarray:
    yy, xx = np.mgrid[-RING_OUTER_PX : RING_OUTER_PX + 1, -RING_OUTER_PX : RING_OUTER_PX + 1]
    distance = xx * xx + yy * yy
    return (distance >= RING_INNER_PX**2) & (distance <= RING_OUTER_PX**2)


def checkable(frames: np.ndarray, trigger_index: int) -> bool:
    """Whether the clip is long enough on both sides of the trigger to watch a spot."""
    if frames.ndim != 3:
        return False
    count = len(frames)
    t = trigger_index
    return t >= max(BEFORE_FRAMES, RING_FRAMES[0]) and t + GONE_BY < count and t < count - END_FRAMES


def spot_departure(  # pylint: disable=too-many-locals
    frames: np.ndarray,
    trigger_index: int,
    *,
    previous: tuple[float, float] | None = None,
) -> SpotDeparture | None:
    """The resting ball's spot that emptied as a struck ball's does, else None."""
    if not checkable(frames, trigger_index):
        return None
    _, full_height, full_width = frames.shape
    t = trigger_index
    areas = _areas(full_height, full_width, previous)
    top = max(0, min(a[0] for a in areas) - CROP_MARGIN_PX)
    left = max(0, min(a[2] for a in areas) - CROP_MARGIN_PX)
    bottom = min(full_height, max(a[1] for a in areas) + CROP_MARGIN_PX)
    right = min(full_width, max(a[3] for a in areas) + CROP_MARGIN_PX)
    f = frames[:, top:bottom, left:right].astype(np.float32)
    before = np.median(f[:BEFORE_FRAMES], axis=0)
    ring = _ring()
    for y, x in _spots(before, areas, (top, left)):
        fy, fx = y + top, x + left  # in the whole frame
        if not (
            RING_OUTER_PX <= fy < full_height - RING_OUTER_PX
            and RING_OUTER_PX <= fx < full_width - RING_OUTER_PX
        ):
            continue
        background = float(np.median(before[y - 12 : y + 13, x - 12 : x + 13]))
        series = f[:, y - 4 : y + 5, x - 4 : x + 5].mean(axis=(1, 2)) - background
        level = float(np.median(series[:BEFORE_FRAMES]))
        if level < REST_MIN_LEVEL:
            continue
        if float(series[:BEFORE_FRAMES].std()) >= REST_MAX_JITTER * level:
            continue
        if series[t - STILL_THERE_AT] < 0.8 * level:
            continue
        below = np.nonzero(series[t - GONE_FROM :] < GONE_LEVEL * level)[0]
        if not len(below):
            continue
        gone_at = int(below[0]) + t - GONE_FROM
        if gone_at > t + GONE_BY:
            continue
        high = [i for i in range(t - GONE_FROM, gone_at) if series[i] >= 0.8 * level]
        sharp = gone_at - (high[-1] if high else t - GONE_FROM)
        if sharp > SHARP_MAX_FRAMES:
            continue
        end_level = float(np.median(series[-END_FRAMES:])) / level
        if end_level > END_MAX_LEVEL:
            continue
        patch = (
            slice(y - RING_OUTER_PX, y + RING_OUTER_PX + 1),
            slice(x - RING_OUTER_PX, x + RING_OUTER_PX + 1),
        )
        changed = max(
            float((np.abs(f[i][patch] - before[patch])[ring] > RING_CHANGE_LEVEL).mean())
            for i in range(t - RING_FRAMES[0], t - RING_FRAMES[1])
        )
        if changed > RING_MAX_CHANGED:
            continue
        diameter = _diameter(before, x, y)
        return SpotDeparture(fx, fy, level, gone_at, sharp, end_level, changed, diameter)
    return None


def _diameter(before: np.ndarray, x: int, y: int) -> float:
    """The resting ball's width at its spot (``find_resting_ball``), else from its area."""
    ball: RestingBall | None = find_resting_ball(before, hint=(float(x), float(y)))
    if ball is not None and math.hypot(ball.u - x, ball.v - y) <= 6.0:
        return float(ball.diameter_px)
    patch = before[y - 15 : y + 16, x - 15 : x + 16]
    patch = patch - float(np.median(before[max(0, y - 25) : y + 26, max(0, x - 25) : x + 26]))
    labels, _ = ndimage.label(patch > 0.5 * patch[15, 15])
    label = labels[15, 15]
    area = int((labels == label).sum()) if label else 0
    return 2.0 * math.sqrt(area / math.pi)


def check_strike(
    frames: np.ndarray,
    trigger_index: int,
    *,
    previous: tuple[float, float] | None = None,
) -> StrikeCheck:
    """Whether a ball left in this clip: a resting ball's spot emptied.

    ``previous`` is the last accepted swing's resting ball (the recorder's
    ``CameraLaunchReader.previous_ball``); its surroundings are always looked at.
    """
    spot = spot_departure(frames, trigger_index, previous=previous)
    found = measure_ball_before_impact(
        frames, trigger_frame_index=trigger_index, rest_row=None if spot is None else spot.y
    )
    if spot is None:
        watched = checkable(frames, trigger_index)
        if found is None:
            return StrikeCheck(None, None, None, False, "no ball seen leaving", watched)
        if not watched:
            # every clip the recorder saves is 60 frames with the trigger at 35;
            # another format keeps the departure search's word, as before
            return StrikeCheck(
                found, found, None, False, "clip too short to watch the ball's spot", False
            )
        return StrikeCheck(
            None,
            found,
            None,
            False,
            f"no resting ball's spot emptied; the change at ({found.x:.0f}, {found.y:.0f})"
            " was not a ball leaving",
        )
    if found is not None:
        apart = math.hypot(found.x - spot.x, found.y - spot.y)
        if apart <= SAME_BALL_PX and found.found_by != "loose":
            return StrikeCheck(found, found, spot, True, "the resting ball left")
        note = f"the resting ball left; the change found was {apart:.0f} px from it"
    else:
        note = "the resting ball left; the departure search found no ball-shaped change"
    ball = BallSize(
        x=float(spot.x),
        y=float(spot.y),
        diameter_px=spot.diameter_px,
        contrast=spot.level,
        found_by="resting_ball",
    )
    return StrikeCheck(ball, found, spot, True, note)


def check_strike_in_clip(
    clip_dir: Path | str, *, previous: tuple[float, float] | None = None
) -> StrikeCheck:
    """``check_strike`` on a saved shot-format clip; an unreadable clip saw no ball."""
    try:
        with np.load(Path(clip_dir) / "frames.npz") as archive:
            frames = archive["frames"]
            trigger_index = int(archive["pre_trigger_count"]) - 1
    except (OSError, KeyError, ValueError, EOFError):  # a clip cut short on the SD card
        return StrikeCheck(None, None, None, False, "clip unreadable", False)
    return check_strike(frames, trigger_index, previous=previous)
