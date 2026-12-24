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

The first thresholds came from those same sessions and broke as soon as the
clips were re-lit or re-timed (the stress test, 2026-12-23): 0.6 times
the light lost 148 of the 192 real strikes to an absolute level floor of 100
(a saturated ball over a brighter mat reads lower, not higher), and a trigger
read 3 frames late lost 148 more to a departure search that started at the
trigger. So the levels are now relative: the ball against the light's
headroom over its mat, the spot against its ring's light frame by frame, and
the departure watched from 6 frames before the trigger to 10 after.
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
# A ball: its 9 x 9 core this much brighter than the 25 x 25 around it. The
# ball's core is clipped at the sensor's white (255) in every clip on the Mac,
# so its level is 255 less the mat's: a brighter lamp or mat makes it smaller
# (2026-12-11, mat at 101: levels 116-120), a dimmer one larger. So the floor
# is a share of that headroom, over a small absolute floor for noise
# (stress test: an absolute 100 lost the Dec 11 strikes at 0.8x and 1.3x
# the light, and 148 of 192 at 0.6x).
REST_MIN_LEVEL = 40.0
REST_MIN_HEADROOM_SHARE = 0.4  # real balls 0.62-0.97 of (255 - background)
SENSOR_WHITE = 255.0
REST_MAX_JITTER = 0.15  # of the level, before the trigger
HIGH_LEVEL = 0.8  # of the level: the ball is still there
LEFT_LEVEL = 0.5  # of the level: the ball has mostly left its spot
GONE_LEVEL = 0.3  # of the level: the spot is empty
GONE_FROM = 6  # frames before the trigger, the first frame it may be leaving in
# The last frame it may be gone by, frames after the trigger (capped so the
# clip's END_FRAMES come after it). The motion trigger fires on the downswing,
# and a slow swing fires it early: the ball was gone at t+7 (Dec 19 clip 3, a
# 39 mph 7-iron) and t+9 (Dec 19 clip 81, a chip the labels had as no strike);
# 8 lost both, and every strike gone at t+5..+7, once the trigger came 2-3
# frames earlier. Later than 10 took feet walking past (2026-12-23 #86, t+13)
# and a ball sliding off its tee (Dec 19 clip 48, t+14), both with an OPS "ball".
GONE_BY = 10
# Sudden: from >= 0.8 of its level to < 0.3 in at most SHARP_MAX_FRAMES (a ball
# leaves in 1 (drives) to 4 (chips); a leg or an arm sliding over the spot takes
# longer), or to < 0.5 in at most SHARP_MAX_FRAMES_HALF: a clubhead passing over
# the spot just after impact can hold it at 0.3-0.5 for a few frames
# (2026-12-23 #25 and #72 under a 30 % brighter lamp: 5 frames to 0.3, 1 to 0.5).
SHARP_MAX_FRAMES = 4
SHARP_MAX_FRAMES_HALF = 2
END_FRAMES = 8  # the clip's last frames: the spot's median there
END_MAX_LEVEL = 0.3  # of the level; a club passing back over it is tolerated
# ...and not far darker than its old surroundings: an emptied spot shows the
# mat (real strikes down to -0.58, a shadow under the ball); a dark shoe or
# trouser leg over it reads -0.8 to -2.5 (Dec 19 clips 43 and 50, 2026-12-23 #102).
END_MIN_LEVEL = -1.0
# The light, frame by frame, from the whole searched crop (``_light``), held to
# these bounds.
LIGHT_GAIN_RANGE = (0.6, 1.6)

# Nothing walked over the spot's surroundings just before the strike: the ring
# 12-30 px around it changed in at most this fraction of its pixels in the 8..4
# frames before the trigger (or before the ball left, when that was earlier: a
# late trigger). Real strikes reached 0.047; the hand and phone of the 230200
# clip, and swings with a leg over the ball, are above. A change is
# RING_CHANGE_LEVEL counts, or RING_CHANGE_SHARE of the ring's own brightness
# when the scene is brighter (the mat and a club brighten with the lamp, the
# clipped ball does not).
RING_INNER_PX, RING_OUTER_PX = 12, 30
RING_CHANGE_LEVEL = 30.0
RING_CHANGE_SHARE = 0.6
RING_MAX_CHANGED = 0.06
RING_FRAMES = (8, 3)  # range(a - 8, a - 3), a = min(trigger, departure)
# After the ball left, its surroundings are the mat they were: a leg or a body
# standing over the spot to the clip's end changes most of the ring (stress test:
# a leg 6 px a frame over the ball made 25 of the 40 non-strikes with a radar
# ball "left"). Real strikes changed up to 0.355 of it (a club back over it).
RING_END_MAX_CHANGED = 0.45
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


def _light(f: np.ndarray, before: np.ndarray) -> np.ndarray:
    """Each frame's light against the frames before the swing: the median of the
    whole searched crop (every 4th pixel), within ``LIGHT_GAIN_RANGE``. A lamp
    that dims or brightens changes all of it; a club or a leg, a small part."""
    base = max(float(np.median(before[::4, ::4])), 1.0)
    return np.clip(np.median(f[:, ::4, ::4], axis=(1, 2)) / base, *LIGHT_GAIN_RANGE)


def _light_corrected(series: np.ndarray, gain: np.ndarray, background: float) -> np.ndarray:
    """The spot's level with the light's own changes taken out: the spot read
    against the background under each frame's light (``_light``), in the light
    before's units. The stress test dimmed the lamp by a quarter at the
    trigger: read against the old background, faint bright patches near the
    ball (levels 48-63) 'emptied' in 6 clips with a radar ball, and 37 in all."""
    return (series + background - background * gain) / gain


def checkable(frames: np.ndarray, trigger_index: int) -> bool:
    """Whether the clip is long enough on both sides of the trigger to watch a spot."""
    if frames.ndim != 3:
        return False
    count = len(frames)
    t = trigger_index
    return t >= max(BEFORE_FRAMES, RING_FRAMES[0] + GONE_FROM) and _gone_by(t, count) >= t + 8


def _gone_by(t: int, count: int) -> int:
    """The last frame a ball may leave in: GONE_BY, before the clip's end frames."""
    return min(t + GONE_BY, count - END_FRAMES - 1)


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
    light = _light(f, before)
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
        if level < max(REST_MIN_LEVEL, REST_MIN_HEADROOM_SHARE * (SENSOR_WHITE - background)):
            continue
        if float(series[:BEFORE_FRAMES].std()) >= REST_MAX_JITTER * level:
            continue
        patch = (
            slice(y - RING_OUTER_PX, y + RING_OUTER_PX + 1),
            slice(x - RING_OUTER_PX, x + RING_OUTER_PX + 1),
        )
        ring_before = before[patch][ring]
        series = _light_corrected(series, light, background)
        first, last = t - GONE_FROM, _gone_by(t, len(f))
        leaving = np.nonzero(series[first : last + 1] < LEFT_LEVEL * level)[0]
        if not len(leaving):
            continue
        left_at = int(leaving[0]) + first
        high = [i for i in range(first - 1, left_at) if series[i] >= HIGH_LEVEL * level]
        if not high:  # it had left before the first frame watched
            continue
        below = np.nonzero(series[left_at : last + 1] < GONE_LEVEL * level)[0]
        if not len(below):
            continue
        gone_at = int(below[0]) + left_at
        still = [i for i in range(high[-1], gone_at) if series[i] >= HIGH_LEVEL * level]
        sharp = gone_at - still[-1]
        if sharp > SHARP_MAX_FRAMES and left_at - high[-1] > SHARP_MAX_FRAMES_HALF:
            continue
        end_level = float(np.median(series[-END_FRAMES:])) / level
        if not END_MIN_LEVEL <= end_level <= END_MAX_LEVEL:
            continue
        change = max(RING_CHANGE_LEVEL, RING_CHANGE_SHARE * float(np.median(ring_before)))
        anchor = min(t, left_at)
        changed = max(
            float((np.abs(f[i][patch][ring] - ring_before) > change).mean())
            for i in range(anchor - RING_FRAMES[0], anchor - RING_FRAMES[1])
        )
        if changed > RING_MAX_CHANGED:
            continue
        end = np.median(f[-END_FRAMES:][(slice(None),) + patch], axis=0)[ring]
        if float((np.abs(end - ring_before) > change).mean()) > RING_END_MAX_CHANGED:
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
