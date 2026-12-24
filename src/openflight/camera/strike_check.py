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

A ball covered or pushed is not a ball struck (2026-12-19 16:52, folder
20261219_164356 #4): people walked at the mat, a shoe slid over the resting
ball, its spot went dark in two frames and the TI read 101.7 mph. The spot
emptied as a struck ball's does, so the check said "left" and the swing would
have gone to the simulator as a lob wedge. So a spot that emptied counts as a
ball leaving only when nothing says it was covered (``covered_by``): a large
region of change over the spot, far bigger than a clubhead, or much of its
surroundings changed as it emptied; no ball-shaped change seen leaving at all;
or a ball nearly as bright as the resting one beside the spot at the clip's end (the
ball pushed or rolled a little). Any of those makes the verdict "unknown" with
``covered`` set, and a radar reading then goes up unsure, never sent. On the
nine sessions that holds for none of the 192 real strikes and for all 18
non-strikes the check had as "left".
"""

from __future__ import annotations

import math
import zipfile
import zlib
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from scipy import ndimage

from openflight.camera.ball_away import FLEW, BallAway, ball_away
from openflight.camera.ball_size import (
    EDGE_MARGIN_BOTTOM,
    EDGE_MARGIN_TOP,
    EDGE_MARGIN_X,
    BallSize,
    measure_ball_before_impact,
)
from openflight.camera.clip_rate import look_count, look_start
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
# With no ball seen leaving, the camera's word counts only when its picture could have
# shown one: the scene's brightest things (its 99.5th percentile) must stand this far
# over its middle. 28 real strikes of 2026-12-23: 150-215 counts as saved, and every
# ball still found at 0.6 of the light (90-129); at 0.25 (37-53) or with the lamp off
# no ball is seen at all. The false shots of 2026-12-24 had 68 and 92.
SCENE_MIN_CONTRAST = 60.0
# ...unless the view itself was moving: somebody carrying or turning the monitor. A
# blank wall sweeping by has as little contrast as a dark room (57 counts on
# 2026-12-24 09:26, an 84.5 mph "shot"), but it is no word lost: nothing was teed up.
# The share of the picture's VIEW_BLOCK_PX blocks that changed by VIEW_CHANGE_LEVEL
# or more over the frames before the swing: 0.56 there; at most 0.05 on the 27 real
# strikes of 2026-12-23 kept at hand, whose golfer moves in one part of a still view.
VIEW_BLOCK_PX = 8
VIEW_CHANGE_LEVEL = 6.0
VIEW_MOVING_SHARE = 0.3
# Another ball on the mat is about as wide as the one that stayed. The change on the
# golfer's legs of 2026-12-23 seq 60 was 7 px wide, and above ``WIDE_ROWS``.
OTHER_BALL_WIDTH_RATIO = (0.7, 1.5)

# A ball covered or pushed, not struck (``covered_by``). A pixel has changed when
# it moved COVER_CHANGE_LEVEL counts from the frames before, or COVER_CHANGE_SHARE
# of its own brightness where the scene is brighter.
COVER_CHANGE_LEVEL = 12.0
COVER_CHANGE_SHARE = 0.25
# The region of change over the spot, in each of the COVER_FRAMES frames after it
# emptied: a clubhead and shaft covered at most 1409 px (0.55 % of the 640 x 400
# frame) in the third-largest of those frames across the 192 real strikes; a shoe,
# a leg or a body over the ball 3800-33000 px. It must be this share of the frame
# in COVER_MIN_FRAMES of them.
COVER_FRAMES = 10
COVER_MIN_FRAMES = 3
COVER_MIN_SHARE = 0.012
# The spot's surroundings (rows above, rows below, columns either side) just after
# it emptied (frames gone_at + 2 .. + 6, their median): real strikes changed at
# most 0.084 of them (the club gone on), feet walking over 0.12-0.57.
COVER_BOX = (50, 20, 70)
COVER_BOX_FRAMES = (2, 7)
COVER_BOX_MAX_CHANGED = 0.12
# A ball beside the spot at the clip's end, nearly as bright as the resting one
# (its top-hat at NEARBY_MIN_LEVEL of the resting ball's or more, where there was
# none before), NEARBY_PX from it and not below it: the ball pushed or rolling
# slowly. Below the spot sit the tee and the floor reflection a struck ball
# uncovers (real strikes up to 0.97 of the ball, 7-12 px below); level with it or
# above, real strikes reached 0.71.
NEARBY_PX = (15, 60)
NEARBY_MAX_BELOW_PX = 4
NEARBY_MIN_LEVEL = 0.9
# ...and at rest: as bright in each of the clip's last frames, within this share
# (a club or a flash passing through at the clip's end rises and falls: Dec 19
# 20261219_165406 clip 84 under a brighter lamp, 47 to 181 counts in 8 frames).
NEARBY_STEADY = 0.7
# The departure search's edges, and a ball's half-width more: a spot this near
# them is never asked whether a ball-shaped change left it.
DEPARTURE_EDGE_PAD_PX = 10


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
    # the clip was long enough to watch the spots, and light enough to show a ball
    # (or the view was moving, which is no swing in any light)
    watched: bool = True
    verdict: str = UNKNOWN
    stayed_at: tuple[int, int] | None = None  # the resting ball still there
    unclear: tuple[tuple[int, int, str], ...] = ()
    covered: bool = False  # the spot emptied, but covered or pushed, not struck
    popped: bool = False  # ...and a ball was then seen in the air (``ball_away.POPPED``)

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
        if self.covered:
            record["covered"] = True
        if self.popped:
            record["popped"] = True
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


def _changed(frame: np.ndarray, before: np.ndarray) -> np.ndarray:
    """Where ``frame`` differs from the scene before the swing (``COVER_CHANGE_*``)."""
    return np.abs(frame - before) > np.maximum(COVER_CHANGE_LEVEL, COVER_CHANGE_SHARE * before)


def _top_hat(image: np.ndarray) -> np.ndarray:
    """Small bright things: ``_spots``' filter."""
    return ndimage.uniform_filter(image - ndimage.uniform_filter(image, 25), 5)


def covered_by(  # pylint: disable=too-many-locals
    frames: np.ndarray, trigger_index: int, spot: SpotDeparture, found: BallSize | None
) -> str | None:
    """Why a spot that emptied was a ball covered or pushed, not struck; None when
    nothing says so. ``found`` is the departure search's ball.

    Every frame is read under the light before the swing (``_light``), so a lamp
    that dims or brightens at the trigger changes nothing here."""
    count, height, width = frames.shape
    x, y, gone = spot.x, spot.y, spot.gone_at
    stack = frames.astype(np.float32)
    before = np.median(stack[:BEFORE_FRAMES], axis=0)
    light = _light(stack, before)

    def seen(index: int) -> np.ndarray:
        return stack[index] / light[index]

    big = 0
    for index in range(gone + 1, min(count, gone + 1 + COVER_FRAMES)):
        changed = ndimage.binary_opening(_changed(seen(index), before))
        labels, _ = ndimage.label(changed)
        near = labels[max(0, y - 6) : y + 7, max(0, x - 6) : x + 7]
        touching = np.unique(near[near > 0])
        area = int(np.isin(labels, touching).sum()) if len(touching) else 0
        big += area >= COVER_MIN_SHARE * height * width
    if big >= COVER_MIN_FRAMES:
        return "something far bigger than a club covered it"

    above, below, side = COVER_BOX
    box = (slice(max(0, y - above), y + below), slice(max(0, x - side), x + side))
    first, last = gone + COVER_BOX_FRAMES[0], min(count, gone + COVER_BOX_FRAMES[1])
    if first < last:
        after = np.median([seen(index)[box] for index in range(first, last)], axis=0)
        if float(_changed(after, before[box]).mean()) > COVER_BOX_MAX_CHANGED:
            return "much of its surroundings changed as it emptied"

    end = np.median([seen(index) for index in range(count - END_FRAMES, count)], axis=0)
    top_before = _top_hat(before)
    rest_level = max(float(top_before[y, x]), 1.0)
    inner, outer = NEARBY_PX
    rows = slice(max(0, y - outer), min(height, y + outer + 1))
    cols = slice(max(0, x - outer), min(width, x + outer + 1))
    new = _top_hat(end)[rows, cols] - np.maximum(top_before[rows, cols], 0.0)
    yy, xx = np.mgrid[rows, cols]
    distance = np.hypot(xx - x, yy - y)
    new[(distance < inner) | (distance > outer) | (yy - y > NEARBY_MAX_BELOW_PX)] = -np.inf
    if float(new.max()) >= NEARBY_MIN_LEVEL * rest_level:
        row, col = np.unravel_index(int(np.argmax(new)), new.shape)
        ny, nx = rows.start + int(row), cols.start + int(col)
        core = (slice(max(0, ny - 4), ny + 5), slice(max(0, nx - 4), nx + 5))
        lit = np.array(
            [float(seen(index)[core].mean()) for index in range(count - END_FRAMES, count)]
        ) - float(before[core].mean())
        if lit.min() >= NEARBY_STEADY * lit.max() > 0.0:
            return "a ball came to rest beside it"

    if (
        found is None
        and _departure_searched(x, y, height, width)
        and _steady_departure(stack, before, light, spot, trigger_index) is None
    ):
        # The spot went dark, yet no ball-shaped change left it, not even with the
        # light held steady and the ball at the sensor's white: nothing fast came
        # along and took a ball (a shoe sliding over it, 20261219_164356 #4).
        return "nothing ball-shaped left it"
    return None


def _ball_away(frames: np.ndarray, spot: SpotDeparture) -> BallAway | None:
    """The ball seen in the air after ``spot`` emptied (``ball_away``), every frame
    under the light before the swing."""
    stack = frames.astype(np.float32)
    before = np.median(stack[:BEFORE_FRAMES], axis=0)
    steady = stack / _light(stack, before)[:, None, None]
    diameter = spot.diameter_px or _diameter(before, spot.x, spot.y)
    return ball_away(steady, before, (spot.x, spot.y), spot.gone_at, diameter)


def _departure_searched(x: int, y: int, height: int, width: int) -> bool:
    """Whether the departure search looks at a ball on this spot at all: it
    leaves out the frame's edges (``ball_size.EDGE_MARGIN_*``), so near them its
    finding nothing says nothing of how the ball left."""
    pad = DEPARTURE_EDGE_PAD_PX
    return (
        int(width * EDGE_MARGIN_X) + pad <= x < width - int(width * EDGE_MARGIN_X) - pad
        and int(height * EDGE_MARGIN_TOP) + pad
        <= y
        < height - int(height * EDGE_MARGIN_BOTTOM) - pad
    )


def _steady_departure(
    stack: np.ndarray, before: np.ndarray, light: np.ndarray, spot, trigger_index: int
) -> BallSize | None:
    """The departure search (``measure_ball_before_impact``) once more, with each
    frame under the light before the swing and the resting ball brought up to the
    sensor's white: its levels are absolute, so a dimmer lamp or a lamp dimming at
    the trigger lost real strikes' departures (stress test: 10 of 192 at 0.6 times
    the light, 15 with the lamp a quarter dimmer from the trigger on). Every real
    ball on the Mac is clipped at white, so this changes nothing at the usual light."""
    y, x = spot.y, spot.x
    peak = float(before[max(0, y - 2) : y + 3, max(0, x - 2) : x + 3].max())
    gain = float(np.clip(SENSOR_WHITE / max(peak, 1.0), 1.0, 1.0 / LIGHT_GAIN_RANGE[0]))
    steady = np.clip(np.rint(stack / light[:, None, None] * gain), 0, 255).astype(np.uint8)
    return measure_ball_before_impact(steady, trigger_frame_index=trigger_index, rest_row=y)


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
    why = covered_by(frames, trigger_index, spot, found)
    away = None if why is None else _ball_away(frames, spot)
    if why is not None and (away is None or away.how != FLEW):
        change = (
            ""
            if found is None
            else f"; the change at ({found.x:.0f}, {found.y:.0f}) was not a ball leaving"
        )
        return StrikeCheck(
            None,
            found,
            spot,
            False,
            f"can't tell: the spot at ({spot.x}, {spot.y}) went dark but {why}{change}",
            _view_moving(frames) or _shows_a_ball(frames),
            verdict=UNKNOWN,
            unclear=((spot.x, spot.y, why),),
            covered=True,
            popped=away is not None,
        )
    if away is not None:
        note = f"the resting ball left, seen flying in {len(away.frames)} frames; {why}"
    elif found is not None:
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


def _shows_a_ball(frames: np.ndarray) -> bool:
    """Whether the picture has the light to show a ball at all (``SCENE_MIN_CONTRAST``)."""
    before = np.median(frames[:BEFORE_FRAMES, ::2, ::2], axis=0)
    middle, brightest = np.percentile(before, (50, 99.5))
    return float(brightest - middle) >= SCENE_MIN_CONTRAST


def _view_moving(frames: np.ndarray) -> bool:
    """Whether the whole view was moving before the swing (``VIEW_MOVING_SHARE``)."""
    size = VIEW_BLOCK_PX
    _, height, width = frames.shape
    rows, cols = height // size, width // size

    def blocks(index: int) -> np.ndarray:
        cut = frames[index, : rows * size, : cols * size].astype(np.float32)
        return cut.reshape(rows, size, cols, size).mean(axis=(1, 3))

    changed = np.abs(blocks(BEFORE_FRAMES) - blocks(0)) > VIEW_CHANGE_LEVEL
    return float(changed.mean()) >= VIEW_MOVING_SHARE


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
    moving = _view_moving(frames)
    watched = moving or _shows_a_ball(frames)
    if moving:
        note += "; the monitor was moving"
    elif not watched:
        note += "; the picture is too dark to show a ball"
    return StrikeCheck(
        None,
        found,
        None,
        False,
        note,
        watched,
        verdict=UNKNOWN,
        unclear=watch.unclear,
    )


def check_strike_in_clip(
    clip_dir: Path | str, *, previous: tuple[float, float] | None = None
) -> StrikeCheck:
    """``check_strike`` on a saved shot-format clip; an unreadable clip saw no ball.

    A clip from a faster camera is read at the rate the rules were tuned at
    (``clip_rate``); the frames reported are the saved clip's own."""
    try:
        with np.load(Path(clip_dir) / "frames.npz") as archive:
            frames = archive["frames"]
            trigger_index = int(archive["pre_trigger_count"]) - 1
            looks = look_count(archive.get("sensor_timestamp_ns"))
    except (OSError, KeyError, ValueError, EOFError, zipfile.BadZipFile, zlib.error):
        # a clip cut short or damaged on the SD card: the camera can't tell
        return StrikeCheck(None, None, None, False, "clip unreadable", False)
    if looks == 1:
        return check_strike(frames, trigger_index, previous=previous)
    start = look_start(trigger_index, looks)
    check = check_strike(frames[start::looks], trigger_index // looks, previous=previous)
    if check.rest is None:
        return check
    rest = replace(
        check.rest,
        gone_at=start + looks * check.rest.gone_at,
        sharp_frames=looks * check.rest.sharp_frames,
    )
    return replace(check, rest=rest)
