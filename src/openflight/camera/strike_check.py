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

The check has three answers, not two (the accuracy review of 2026-12-23):
"left", "stayed" (a resting ball still bright on its spot at the clip's end,
and no spot emptied) and "unknown". "No spot emptied" used to overrule both
radars whenever the clip was long enough, though often no resting ball had
been seen at all: a dim ball under 0.4 of the mat's headroom, a ball outside
the window (a first shot, a moved monitor), a slow chip that took more than 4
frames to clear, or a chip's clubhead beside the ball before impact. Those
are "unknown" now, or "left" where the check can see it: the ball's floor is
0.2 of the headroom, and with nothing emptied in the window the whole width
is looked at. Only "stayed" is the camera's word that no ball left.

And a ball that stayed is that word only when it was the one ball in view: with
a second ball on the mat, a struck ball too dim or shaded for its own spot to be
watched came out "stayed" and overruled both radars. A ball-sized change on the
mat away from the ball that stayed (``_another_ball``), or a resting spot shaded
before the swing and dark after it, makes that "unknown" too.
"""

from __future__ import annotations

import math
import zipfile
import zlib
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
# When no spot in that window emptied, these rows of the whole width are looked at
# (``watch_spots(whole_frame=True)``): a monitor moved or turned, a ball teed far
# to one side, a first shot with no last ball. Not the frame's top (the lamp and
# the screen) nor its bottom edge (hands at the lens: 2026-12-19 15:28).
WIDE_ROWS = (0.3, 0.85)
SPOT_MAX_WHOLE = 12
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
REST_MIN_LEVEL = 35.0
REST_MIN_HEADROOM_SHARE = 0.2  # real balls 0.48-0.97 of (255 - background)
# Outside the usual window (``watch_spots(whole_frame=True)``) the frame holds
# more faint bright things that come and go (a lit board edge emptied on
# 2026-12-06 clip 31 at level 42); a ball there must be a plain one.
WIDE_MIN_LEVEL = 40.0
WIDE_MIN_HEADROOM_SHARE = 0.4
SENSOR_WHITE = 255.0
REST_MAX_JITTER = 0.15  # of the level, before the trigger
# ...but steady in this share of those frames: a ball something shaded for a while
# (a club or a hand passing over), not a club that kept moving there.
SHADED_STEADY_SHARE = 0.6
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
# A resting ball still there: its spot at this share of its level or more at the
# clip's end. Only that is the clip check's word that no ball left ("stayed");
# a spot that went dark some other way, or no resting ball at all, is "unknown".
STAYED_LEVEL = 0.8
STAYED_LAST_FRAMES = 3  # ...and in each of the last frames: not leaving as the clip ends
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
# Another ball on the mat is about as wide as the one that stayed. The change on the
# golfer's legs of 2026-12-23 seq 60 was 7 px wide, and above ``WIDE_ROWS``.
OTHER_BALL_WIDTH_RATIO = (0.7, 1.5)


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


LEFT, STAYED, UNKNOWN = "left", "stayed", "unknown"
SHADED = "shaded"  # ``_watch_spot``: a resting spot too unsteady to watch


@dataclass(frozen=True)
class StrikeCheck:
    """One clip's verdict. ``ball`` is where a ball left from, None when none did.

    ``verdict`` is "left" (a resting ball's spot emptied as a struck ball's
    does), "stayed" (a resting ball's spot was still bright at the clip's end,
    and nothing emptied) or "unknown" (no resting ball was seen, or its spot
    went dark some other way: the check cannot tell). Only "stayed" is the
    camera's word that no ball left.
    """

    ball: BallSize | None
    found: BallSize | None  # what the departure search found
    rest: SpotDeparture | None  # the resting ball's spot that emptied
    rest_left: bool
    note: str
    watched: bool = True  # the clip was long enough to watch the spots
    verdict: str = UNKNOWN
    stayed_at: tuple[int, int] | None = None  # the resting ball still there
    unclear: tuple[tuple[int, int, str], ...] = ()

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
            "verdict": self.verdict,
            "ball": xy(self.ball),
            "found": xy(self.found),
            "found_by": None if self.found is None else self.found.found_by,
            "rest": xy(self.rest),
            "rest_left": self.rest_left,
            "note": self.note,
            "watched": self.watched,
        }
        if self.stayed_at is not None:
            record["stayed_at"] = list(self.stayed_at)
        if self.unclear:
            record["unclear"] = [list(item) for item in self.unclear]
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


def _spots(
    before: np.ndarray, areas, offset: tuple[int, int], most: int = 6
) -> list[tuple[int, int]]:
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
    order = np.argsort(window[ys, xs])[::-1][:most]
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


@dataclass(frozen=True)
class SpotWatch:
    """What the clip check saw of the resting-ball spots it watched.

    ``departure`` is the spot that emptied as a struck ball's does. ``stayed``
    are resting-ball spots still bright at the clip's end; ``unclear`` the ones
    that went dark some other way (too slowly, too late, with something moving
    over their surroundings, or covered to the end): those say nothing either way.
    """

    departure: SpotDeparture | None
    stayed: tuple[tuple[int, int, float], ...] = ()  # (x, y, level) in the whole frame
    unclear: tuple[tuple[int, int, str], ...] = ()  # (x, y, why)
    spots: int = 0  # resting-ball spots watched
    # (x, y) of spots too unsteady before the swing to watch (something shaded them)
    # and dark at the clip's end: a ball may have left there
    shaded: tuple[tuple[int, int], ...] = ()


def spot_departure(
    frames: np.ndarray,
    trigger_index: int,
    *,
    previous: tuple[float, float] | None = None,
) -> SpotDeparture | None:
    """The resting ball's spot that emptied as a struck ball's does, else None."""
    return watch_spots(frames, trigger_index, previous=previous).departure


def watch_spots(
    frames: np.ndarray,
    trigger_index: int,
    *,
    previous: tuple[float, float] | None = None,
    whole_frame: bool = False,
) -> SpotWatch:
    """Watch the resting-ball spots in the usual window and around ``previous``
    (or, with ``whole_frame``, in the ``WIDE_ROWS`` of the whole width)."""
    if not checkable(frames, trigger_index):
        return SpotWatch(None)
    _, full_height, full_width = frames.shape
    if whole_frame:
        areas = [
            (
                max(RING_OUTER_PX, int(WIDE_ROWS[0] * full_height)),
                min(full_height - RING_OUTER_PX, int(WIDE_ROWS[1] * full_height)),
                RING_OUTER_PX,
                full_width - RING_OUTER_PX,
            )
        ]
    else:
        areas = _areas(full_height, full_width, previous)
    top = max(0, min(a[0] for a in areas) - CROP_MARGIN_PX)
    left = max(0, min(a[2] for a in areas) - CROP_MARGIN_PX)
    bottom = min(full_height, max(a[1] for a in areas) + CROP_MARGIN_PX)
    right = min(full_width, max(a[3] for a in areas) + CROP_MARGIN_PX)
    f = frames[:, top:bottom, left:right].astype(np.float32)
    before = np.median(f[:BEFORE_FRAMES], axis=0)
    light = _light(f, before)
    stayed: list[tuple[int, int, float]] = []
    unclear: list[tuple[int, int, str]] = []
    shaded: list[tuple[int, int]] = []
    watched = 0
    for y, x in _spots(before, areas, (top, left), SPOT_MAX_WHOLE if whole_frame else SPOT_MAX):
        fy, fx = y + top, x + left  # in the whole frame
        if not (
            RING_OUTER_PX <= fy < full_height - RING_OUTER_PX
            and RING_OUTER_PX <= fx < full_width - RING_OUTER_PX
        ):
            continue
        verdict = _watch_spot(f, before, light, x, y, trigger_index, wide=whole_frame)
        if verdict is None:
            continue  # no resting ball there
        if verdict == SHADED:
            shaded.append((fx, fy))
            continue
        watched += 1
        if isinstance(verdict, SpotDeparture):
            diameter = _diameter(before, x, y)
            departure = SpotDeparture(
                fx,
                fy,
                verdict.level,
                verdict.gone_at,
                verdict.sharp_frames,
                verdict.end_level,
                verdict.ring_changed,
                diameter,
            )
            return SpotWatch(departure, tuple(stayed), tuple(unclear), watched, tuple(shaded))
        kind, level = verdict
        if kind == "stayed":
            stayed.append((fx, fy, level))
        else:
            unclear.append((fx, fy, kind))
    return SpotWatch(None, tuple(stayed), tuple(unclear), watched, tuple(shaded))


def _watch_spot(  # pylint: disable=too-many-arguments,too-many-return-statements,too-many-locals
    f: np.ndarray, before: np.ndarray, light: np.ndarray, x: int, y: int, t: int, *, wide=False
):
    """One spot: None when no resting ball sat there, ``SHADED`` when one did but
    something shaded it before the swing and it was gone at the end, a ``SpotDeparture`` (in the
    crop's pixels, no diameter) when it left as a struck ball does, ("stayed",
    level) when it is still bright at the clip's end, else (why, level)."""
    background = float(np.median(before[y - 12 : y + 13, x - 12 : x + 13]))
    series = f[:, y - 4 : y + 5, x - 4 : x + 5].mean(axis=(1, 2)) - background
    level = float(np.median(series[:BEFORE_FRAMES]))
    floor, share = (
        (WIDE_MIN_LEVEL, WIDE_MIN_HEADROOM_SHARE)
        if wide
        else (
            REST_MIN_LEVEL,
            REST_MIN_HEADROOM_SHARE,
        )
    )
    if level < max(floor, share * (SENSOR_WHITE - background)):
        return None
    if float(series[:BEFORE_FRAMES].std()) >= REST_MAX_JITTER * level:
        steady = np.abs(series[:BEFORE_FRAMES] - level) <= REST_MAX_JITTER * level
        gone = float(np.median(series[-END_FRAMES:])) <= END_MAX_LEVEL * level
        return SHADED if gone and float(steady.mean()) >= SHADED_STEADY_SHARE else None
    patch = (
        slice(y - RING_OUTER_PX, y + RING_OUTER_PX + 1),
        slice(x - RING_OUTER_PX, x + RING_OUTER_PX + 1),
    )
    ring = _ring()
    ring_before = before[patch][ring]
    series = _light_corrected(series, light, background)
    end_level = float(np.median(series[-END_FRAMES:])) / level
    still_there = float(series[-STAYED_LAST_FRAMES:].min()) >= STAYED_LEVEL * level
    if end_level >= STAYED_LEVEL and still_there:
        return ("stayed", level)
    first, last = t - GONE_FROM, _gone_by(t, len(f))
    leaving = np.nonzero(series[first : last + 1] < LEFT_LEVEL * level)[0]
    if not len(leaving):
        return ("not gone by the window's end", level)
    left_at = int(leaving[0]) + first
    high = [i for i in range(first - 1, left_at) if series[i] >= HIGH_LEVEL * level]
    if not high:  # it had left before the first frame watched
        return ("gone before the window", level)
    below = np.nonzero(series[left_at : last + 1] < GONE_LEVEL * level)[0]
    if not len(below):
        return ("not emptied in the window", level)
    gone_at = int(below[0]) + left_at
    still = [i for i in range(high[-1], gone_at) if series[i] >= HIGH_LEVEL * level]
    sharp = gone_at - still[-1]
    if sharp > SHARP_MAX_FRAMES and left_at - high[-1] > SHARP_MAX_FRAMES_HALF:
        return ("emptied slowly", level)
    if not END_MIN_LEVEL <= end_level <= END_MAX_LEVEL:
        return ("not empty at the end", level)
    change = max(RING_CHANGE_LEVEL, RING_CHANGE_SHARE * float(np.median(ring_before)))
    anchor = min(t, left_at)
    changed = max(
        float((np.abs(f[i][patch][ring] - ring_before) > change).mean())
        for i in range(anchor - RING_FRAMES[0], anchor - RING_FRAMES[1])
    )
    if changed > RING_MAX_CHANGED:
        return ("something moved beside it before", level)
    end = np.median(f[-END_FRAMES:][(slice(None),) + patch], axis=0)[ring]
    if float((np.abs(end - ring_before) > change).mean()) > RING_END_MAX_CHANGED:
        return ("covered at the end", level)
    return SpotDeparture(x, y, level, gone_at, sharp, end_level, changed, 0.0)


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
    When no spot in the usual window emptied, the whole frame is looked at too
    (a moved monitor, a ball teed far to one side, before any ball was accepted).
    """
    watch = watch_spots(frames, trigger_index, previous=previous)
    if watch.departure is None and checkable(frames, trigger_index):
        wide = watch_spots(frames, trigger_index, whole_frame=True)
        if wide.departure is not None or not watch.spots:
            # a resting ball elsewhere that stayed says nothing of where the ball sat
            watch = SpotWatch(
                wide.departure,
                watch.stayed,
                watch.unclear or wide.unclear,
                watch.spots + wide.spots,
                watch.shaded or wide.shaded,
            )
    spot = watch.departure
    found = measure_ball_before_impact(
        frames, trigger_frame_index=trigger_index, rest_row=None if spot is None else spot.y
    )
    if spot is None:
        return _not_left(frames, trigger_index, watch, found)
    if found is not None:
        apart = math.hypot(found.x - spot.x, found.y - spot.y)
        if apart <= SAME_BALL_PX and found.found_by != "loose":
            return StrikeCheck(found, found, spot, True, "the resting ball left", verdict=LEFT)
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
    return StrikeCheck(ball, found, spot, True, note, verdict=LEFT)


def _another_ball(frames, watch: SpotWatch, found: BallSize | None) -> str | None:
    """Why a ball other than the one that stayed may have left; None when none did."""
    if watch.shaded:
        x, y = watch.shaded[0]
        return f"a ball at ({x}, {y}) was shaded before the swing and gone after it"
    if found is None or found.found_by == "loose":
        return None
    height = frames.shape[1]
    if not WIDE_ROWS[0] * height <= found.y < WIDE_ROWS[1] * height:
        return None  # no ball rests there
    if any(math.hypot(found.x - x, found.y - y) <= SAME_BALL_PX for x, y, _ in watch.stayed):
        return None
    before = np.median(frames[:BEFORE_FRAMES], axis=0).astype(np.float32)
    x, y, _ = watch.stayed[0]
    low, high = OTHER_BALL_WIDTH_RATIO
    width = _diameter(before, x, y)
    if not low * width <= found.diameter_px <= high * width:
        return None
    return f"a ball-sized change at ({found.x:.0f}, {found.y:.0f}) may be another ball leaving"


def _not_left(frames, trigger_index, watch: SpotWatch, found: BallSize | None) -> StrikeCheck:
    """The verdict when no spot emptied as a struck ball's does."""
    if not checkable(frames, trigger_index):
        if found is None:
            return StrikeCheck(None, None, None, False, "no ball seen leaving", False)
        # every clip the recorder saves is 60 frames with the trigger at 35;
        # another format keeps the departure search's word, as before
        return StrikeCheck(
            found, found, None, False, "clip too short to watch the ball's spot", False
        )
    change = (
        ""
        if found is None
        else f"; the change at ({found.x:.0f}, {found.y:.0f}) was not a ball leaving"
    )
    if watch.stayed and not watch.unclear:
        x, y, _ = watch.stayed[0]
        another = _another_ball(frames, watch, found)
        if another is not None:
            note = f"can't tell: the ball at ({x}, {y}) stayed, but {another}"
            return StrikeCheck(None, found, None, False, note, verdict=UNKNOWN, stayed_at=(x, y))
        return StrikeCheck(
            None,
            found,
            None,
            False,
            f"the resting ball at ({x}, {y}) stayed{change}",
            verdict=STAYED,
            stayed_at=(x, y),
        )
    if watch.unclear:
        x, y, why = watch.unclear[0]
        note = f"can't tell: the spot at ({x}, {y}) went dark but {why}{change}"
    else:
        note = f"can't tell: no resting ball seen{change}"
    return StrikeCheck(
        None,
        found,
        None,
        False,
        note,
        verdict=UNKNOWN,
        unclear=watch.unclear,
    )


def check_strike_in_clip(
    clip_dir: Path | str, *, previous: tuple[float, float] | None = None
) -> StrikeCheck:
    """``check_strike`` on a saved shot-format clip; an unreadable clip saw no ball."""
    try:
        with np.load(Path(clip_dir) / "frames.npz") as archive:
            frames = archive["frames"]
            trigger_index = int(archive["pre_trigger_count"]) - 1
    except (OSError, KeyError, ValueError, EOFError, zipfile.BadZipFile, zlib.error):
        # a clip cut short or damaged on the SD card: the camera can't tell
        return StrikeCheck(None, None, None, False, "clip unreadable", False)
    return check_strike(frames, trigger_index, previous=previous)
