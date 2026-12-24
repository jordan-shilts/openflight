"""Where the target line lies in the camera's view, kept right when the monitor moves.

The camera fit (``flight_fit``) reads the ball's direction relative to the
camera's own axis. Turning that into a direction relative to the target line
needs the target line's direction in the same frame, ``target_yaw_deg`` (+ =
the target lies right of the camera axis). It is set once, then followed:

* Set: from two clubs or alignment sticks laid on the mat parallel to the
  target line. In the image their lines meet at a vanishing point, and the
  ray to that point is the target direction (``target_yaw_from_lines``).
  Without them, the direction can be set to the median start line of a run
  of shots (``target_yaw_from_shots``), which assumes the player's average
  start line is straight; that is a fallback, never the default.
* Followed: the garage behind and right of the ball (mat end, stairs, door,
  lamp stand) does not move, so when the monitor is bumped the whole scene
  slides sideways in the image. Each clip's quiet frames are matched against
  the scene saved when the line was set (normalised cross-correlation of
  smoothed gradients, after removing the sensor's column pattern, which
  otherwise pins any phase-correlation peak at zero shift). A slide of
  ``dx`` pixels turns the target direction by the same angle.

* Followed from clip to clip: lights or clutter can change the scene so the
  reference is no longer recognised although the camera did not move
  (garage 2026-12-11: the Dec 6 reference matched 0.21-0.30 all session,
  while each clip matched the one before at 0.94-1.00, and the 15:53 turn
  of the monitor read cleanly as -46 px at 0.85). When the reference is
  not recognised but the last good clip is, the bump carries on from that
  clip and its scene becomes the reference (``followed``).
* Unverified: when nothing earlier is recognised, but several clips in a
  row agree with each other, the scene changed while the monitor was off
  or out of view. The last bump is kept, the newest scene becomes the
  reference, and the aim is ``unverified`` until the line is set again;
  the direction still goes out, at the last known line.

Garage, 2026-11-19: the monitor was turned twice during the session (27 px
at 21:52, 40-42 px by 22:06, i.e. 2.9 and 4.3 deg); the match read 0.98 in
place and ~0.70 after the turns, as low as ~0.27 with the golfer in the way.

Setup reads the line live (``peek``): the idle scene against the reference,
without saving, re-anchoring or counting anything, so it can be polled every
second. A negative bump means the scene slid left in the image: the monitor
was turned right (garage 2026-12-12: turned ~5 deg right, read -10.17 with
a reference already at -4.71). Setup's "Set straight" sets the line again in
one tap (``set_from_swings``): the median start line of the recent full
swings hit from where the monitor stands now, with the scene now as the
reference.

* From the resting ball: the ball is teed at the same spot on the mat, so
  where it rests in the frame turns with the monitor too (1 deg = ~9 px).
  Garage 2026-12-11/12: the monitor was turned ~6 deg left while the lights
  had changed the scene (nothing recognised, so the last bump was carried
  on), then ~5 deg right, which the scene did read. The line ended ~10 deg
  off: a PW and an LW that started a little left were sent ~10 deg right.
  The resting ball had moved 55 px right, then 46 px back. So while the
  scene is recognised it decides and teaches the ball's spot at zero turn
  (``ball_zeros``); when it is not (scene_lost, unverified, moved), the
  ball's offset from that spot is the turn, and the scene now becomes the
  reference at it. A ball teed at another spot reads as a turn: ~1 deg per
  9 cm sideways, well under the errors it removes.

* The ball line (``ball_line``): the monitor stands directly behind the
  ball, on the target line, facing the target. The line from the camera
  through the resting ball is then the target line, however the monitor is
  turned, so nothing has to be set or followed; it holds wherever the monitor
  is put down (travel). Only standing off that line costs anything: ~0.9 deg
  per inch sideways at 5 ft. Balls whose median is more than
  ``BALL_LINE_MAX_DEG`` off the camera's axis mean the monitor is not behind
  them; the line set as above is used then, and Setup says which way to slide
  the monitor. Garage 2026-12-12: the teed ball sat 2.2-4.6 deg right of the
  axis (median 2.9: the monitor ~3 in left of its line), the tee spot moving
  ~1 in from shot to shot. The decision is the run's, not each ball's, so a
  placement is either on the ball line or off it for every shot.

  The ball line is taken once per placement of the monitor, then followed by
  the scene like any other line (``ball_line_aim``): the first full swings'
  balls (``BALL_LINE_ANCHOR_BALLS``, each carried into the anchor's frame by
  the scene's bump) give its direction, and after that where a ball sits on
  the mat changes nothing. Only a scene that says the monitor moved (or a
  changed scene that cannot say) takes it again. A ball put down sideways moves
  where the ball starts, not where the target is: the target line is parallel
  to the one through the first balls. Course round 2026-12-23: the line was
  re-read from every teed ball; the balls crept ~20 px (2.1 deg, ~6 cm) left
  over the round while the scene moved 4 px (0.4 deg), so "straight" turned
  ~1.8 deg left and the late shots were sent ~1.4 deg right of their line
  (hole 15's 5-iron: +6.4 sent, ~+5.0 against the line followed by the scene).

* A hand-set line in doubt (``line_in_doubt``): the recorder started, and the scene
  the line was saved with is not there (or was already lost before). The monitor may
  stand anywhere, so the saved line with its last turn is a guess that nothing here
  backs. Round 2026-12-24: a line set from shots was carried on at a 4.7 deg turn from
  before a restart, with the ball 0.5-2 deg off the axis, and all 47 shots went out
  about 3 deg too far left. Until the line is set again or its own scene is recognised
  again, the first full swings' balls give it, as on the ball line (the monitor usually
  stands behind the ball), flagged "held" as before. A ball too far off the axis leaves
  the saved line standing.

The radar's sideways reading turns with the monitor too. Its offset from the
camera, both in the monitor's own frame, is learned from shots both measured,
so a shot the camera missed can still be given a target-relative direction.
"""

from __future__ import annotations

import json
import math
import statistics
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy import ndimage

# The fixed scene right of the ball, as fractions of the frame (rows, cols).
SCENE_ROWS = (0.375, 0.6875)
SCENE_COLS = (0.59375, 1.0)
MAX_SHIFT_X_PX = 70  # ~ 7.5 deg either way
MAX_SHIFT_Y_PX = 8
COARSE_FACTOR = 2
REFINE_PX = 2
# The scene region is split into these blocks (rows, columns) that vote on
# the shift; each is searched this far either side of the whole region's
# shift (and BLOCK_SEARCH_Y_PX up and down). At least BLOCKS_NEEDED must be
# recognised, and more than half of them within BLOCK_AGREE_PX of the median.
SCENE_BLOCKS = (2, 4)
BLOCK_SEARCH_PX = 12
BLOCK_SEARCH_Y_PX = 2
# 5 of the 8, not 3: a bright lamp stand moved 30-45 px drags the whole
# region's best with it, and the 3-4 blocks it covers then out-voted the rest,
# which are searched only near that shift (review, synthetic garage: a false
# 3.2 deg turn, "high"). Same readings as 3 on 12-11 x2, 12-19 and 12-23.
BLOCKS_NEEDED = 5
BLOCK_AGREE_PX = 1.5
# Below this the scene is not recognised (golfer in the way, lights changed,
# monitor moved too far): the last good bump stands in, flagged.
MIN_SCENE_MATCH = 0.45
# The most a scene the blocks do not confirm may match: just under
# MIN_SCENE_MATCH, so it is never taken as recognised.
UNCONFIRMED_MATCH = MIN_SCENE_MATCH - 0.01
# Two clips of the same scene, with no golfer in the way, match at 0.94-1.00;
# the 4.9 deg turn on 2026-12-11 still matched 0.85 clip to clip, while a
# scene that changed reads 0.16-0.30. Following needs a clear match, well
# above MIN_SCENE_MATCH, since an error here is carried into every later clip.
FOLLOW_MATCH = 0.6
# A bump this large means the monitor was moved, not nudged: the straight
# line should be set again even though the scene still matches.
MOVED_DEG = 6.0
# The golfer can hide the scene for a clip or two; this many unrecognised
# clips in a row means the monitor itself was moved.
LOST_CLIPS_MEAN_MOVED = 3

# statuses whose target direction can be used
AIMED_STATUSES = ("set", "followed", "unverified", "scene_lost")

RADAR_PAIRS_KEPT = 40
RADAR_PAIRS_NEEDED = 8

# Full swings (not chips or putts, whose start line says little about the
# aim) whose camera start line is kept for "Set straight" from Setup.
FULL_SWING_MIN_MPH = 50.0
RECENT_SWINGS_KEPT = 10
# The fewest swings Setup's one-tap "Set straight" takes the median of.
SWINGS_TO_SET = 3
# The resting ball: its spot at zero turn is the median of this many clips
# whose turn the scene measured. A spot more than BALL_ROW_PX rows off is not
# the ball (a tee, a club head); one more than BALL_MAX_DEG of turn off is a
# ball somewhere else on the mat. Garage 2026-12-06/12: the teed ball's
# column scattered ~6 px (0.7 deg) from shot to shot, its row ~1 px.
BALL_ZEROS_KEPT = 10
BALL_ROW_PX = 10.0
BALL_MAX_DEG = 12.0
# Ball readings within this of the newest are the same placement; their
# median is the turn.
BALL_RUN_DEG = 1.5
BALL_RUN_KEPT = 5

# The ball line: a resting ball further than this off the camera's axis means
# the monitor is not behind it (3 deg = ~3 in sideways at 5 ft). Decided on the
# run's median, so one placement does not flip between two lines.
BALL_LINE_MAX_DEG = 3.0
# Its direction is the median of the full swings' balls within BALL_RUN_DEG of
# it (the teed ball's spot scatters ~0.7 deg). A ball further off starts a new
# run only when the next one agrees with it: a turn of the monitor moves every
# ball, a tee put down 2 in off moves one.

# The ball line is taken from this many full swings' balls after the monitor
# is put down (their median, each in the anchor's scene frame), then frozen
# and followed by the scene until the monitor is moved again.
BALL_LINE_ANCHOR_BALLS = 5
# Statuses of the scene reading under which an anchored ball line is followed;
# any other ("moved", "unverified", "unset") takes the line from the ball again.
BALL_LINE_FOLLOWED = ("set", "followed", "scene_lost")

# Lines set by hand (clubs or sticks on the mat, or the recent swings' median
# by Setup's Set or camera_aim.py): set after the ball line was switched on,
# such a line is the line, and the ball line never overwrites it.
HAND_SET_METHODS = ("clubs", "shots")

# Swings whose scene bumps differ by more than this were hit with the
# monitor standing differently; only the newest run of alike ones counts.
SAME_PLACE_DEG = 1.0


@dataclass(frozen=True)
class SceneShift:
    """How far the fixed scene slid since the reference, and how well it matched."""

    dx_px: float
    dy_px: float
    match: float


def scene_signature(quiet_mean: np.ndarray) -> np.ndarray:
    """The fixed scene's texture: log brightness, column pattern removed,
    smoothed gradient magnitude, zero mean."""
    height, width = quiet_mean.shape
    rows = slice(int(SCENE_ROWS[0] * height), int(SCENE_ROWS[1] * height))
    cols = slice(int(SCENE_COLS[0] * width), int(SCENE_COLS[1] * width))
    region = np.log1p(np.clip(quiet_mean.astype(np.float64), 0, None))[rows, cols].copy()
    region -= np.median(region, axis=0, keepdims=True)
    gx = np.zeros_like(region)
    gy = np.zeros_like(region)
    gx[:, 1:-1] = region[:, 2:] - region[:, :-2]
    gy[1:-1] = region[2:] - region[:-2]
    texture = ndimage.uniform_filter(np.hypot(gx, gy), size=3, mode="constant")
    return texture - texture.mean()


def _ncc(current: np.ndarray, reference: np.ndarray, dx: int, dy: int) -> float:
    """Normalised correlation with ``current`` = ``reference`` slid by (dx, dy)."""
    h, w = current.shape
    a = current[max(0, dy) : h + min(0, dy), max(0, dx) : w + min(0, dx)]
    b = reference[max(0, -dy) : h + min(0, -dy), max(0, -dx) : w + min(0, -dx)]
    denom = math.sqrt(float((a * a).sum()) * float((b * b).sum())) + 1e-12
    return float((a * b).sum()) / denom


def _best_shift(current, reference, xs, ys) -> tuple[float, int, int]:
    best = (-2.0, 0, 0)
    for dy in ys:
        for dx in xs:
            score = _ncc(current, reference, dx, dy)
            if score > best[0]:
                best = (score, dx, dy)
    return best


def _downsample(image: np.ndarray, factor: int) -> np.ndarray:
    h, w = (image.shape[0] // factor) * factor, (image.shape[1] // factor) * factor
    return image[:h, :w].reshape(h // factor, factor, w // factor, factor).mean(axis=(1, 3))


def scene_shift(reference: np.ndarray, current: np.ndarray) -> SceneShift:
    """How far ``current``'s scene slid from ``reference`` (+dx = to the right).

    The whole region finds the shift to within a few pixels; the blocks of it
    then vote (``_block_vote``), so a thing that moved on its own (the lamp
    stand, the mat) does not pass for a turn of the monitor."""
    if reference.shape != current.shape:
        raise ValueError("scene signatures differ in size; set the straight line again")
    f = COARSE_FACTOR
    coarse = _best_shift(
        _downsample(current, f),
        _downsample(reference, f),
        range(-MAX_SHIFT_X_PX // f, MAX_SHIFT_X_PX // f + 1),
        range(-MAX_SHIFT_Y_PX // f, MAX_SHIFT_Y_PX // f + 1),
    )
    cx, cy = coarse[1] * f, coarse[2] * f
    score, dx, dy = _best_shift(
        current,
        reference,
        range(cx - REFINE_PX, cx + REFINE_PX + 1),
        range(cy - REFINE_PX, cy + REFINE_PX + 1),
    )
    voted = _block_vote(reference, current, dx, dy)
    if voted is None:
        # no part of the scene confirms the whole region's best: a lamp stand
        # moved across a dark garage can match 0.48 at a false 25 px (garage
        # 2026-12-19), so the scene is not recognised
        return SceneShift(dx_px=float(dx), dy_px=float(dy), match=min(score, UNCONFIRMED_MATCH))
    vdx = int(round(voted))
    match = score if vdx == dx else _ncc(current, reference, vdx, dy)
    return SceneShift(dx_px=round(float(voted), 2), dy_px=float(dy), match=match)


def _block_vote(reference: np.ndarray, current: np.ndarray, dx: int, dy: int) -> float | None:
    """The shift most of the scene agrees on, to a tenth of a pixel, or None.

    Each block of the reference (``SCENE_BLOCKS``) is found in the current
    scene within ``BLOCK_SEARCH_PX`` of the whole region's shift; the median of
    the blocks that are recognised is the scene's shift. A turn of the monitor
    slides every block alike (the lens maps angle to pixels evenly); a lamp
    stand or the mat pushed aside slides only its own, and a monitor that
    slid as well as turned moves near things more than far ones. Course round
    2026-12-23: at hole 18 the lamp stand and the mat moved 6-7 px right, the
    shelves not at all, and the whole region read +7 px (blocks: 0). At 11:21
    the monitor turned and slid: the whole region read -19 px, the blocks
    -15.5, the shelves alone -15.6 (the visual agent's registration)."""
    rows, cols = SCENE_BLOCKS
    height, width = reference.shape
    shifts = []
    for i in range(rows):
        for j in range(cols):
            r0, r1 = i * height // rows, (i + 1) * height // rows
            c0, c1 = j * width // cols, (j + 1) * width // cols
            block = reference[r0:r1, c0:c1]
            block = block - block.mean()
            norm = math.sqrt(float((block * block).sum()))
            if norm < 1e-9:
                continue
            scores: dict[tuple[int, int], float] = {}
            for sy in range(dy - BLOCK_SEARCH_Y_PX, dy + BLOCK_SEARCH_Y_PX + 1):
                for sx in range(dx - BLOCK_SEARCH_PX, dx + BLOCK_SEARCH_PX + 1):
                    if r0 + sy < 0 or r1 + sy > height or c0 + sx < 0 or c1 + sx > width:
                        continue
                    window = current[r0 + sy : r1 + sy, c0 + sx : c1 + sx]
                    window = window - window.mean()
                    denom = norm * math.sqrt(float((window * window).sum())) + 1e-12
                    scores[(sx, sy)] = float((block * window).sum()) / denom
            if not scores:
                continue
            (bx, by), best = max(scores.items(), key=lambda item: item[1])
            if best < MIN_SCENE_MATCH:
                continue
            left, right = scores.get((bx - 1, by)), scores.get((bx + 1, by))
            sub = 0.0
            if left is not None and right is not None:
                curve = left - 2.0 * best + right
                if curve < 0:
                    sub = max(-0.5, min(0.5, 0.5 * (left - right) / curve))
            shifts.append(bx + sub)
    if len(shifts) < BLOCKS_NEEDED:
        return None
    voted = float(statistics.median(shifts))
    agreeing = [x for x in shifts if abs(x - voted) <= BLOCK_AGREE_PX]
    if 2 * len(agreeing) <= len(shifts):
        return None
    return float(statistics.median(agreeing))


def shift_to_yaw_deg(dx_px: float, focal_px: float, width: int) -> float:  # noqa: ARG001
    """The turn that slides the scene by ``dx_px``: dx / focal, in degrees.

    + = the scene slid right = the camera turned left = the target now lies
    further right of the camera axis.

    The lens maps angle to pixels evenly across the frame (f-theta like),
    not as a pinhole would: on 2026-11-19 the 4.3 deg turn slid the scene
    40-42 px at the centre and at the right edge alike, where a pinhole
    would have slid the edge 20% further. ``width`` is kept for callers.
    """
    return math.degrees(dx_px / focal_px)


def _line(p1: tuple[float, float], p2: tuple[float, float]) -> np.ndarray:
    return np.cross([p1[0], p1[1], 1.0], [p2[0], p2[1], 1.0])


def vanishing_point(line1, line2) -> tuple[float, float]:
    """Where two image lines, each given as two (x, y) points, meet."""
    point = np.cross(_line(*line1), _line(*line2))
    if abs(point[2]) < 1e-9:
        raise ValueError("the two lines are parallel in the image; lay the clubs further apart")
    return float(point[0] / point[2]), float(point[1] / point[2])


def target_yaw_from_lines(
    line1,
    line2,
    *,
    focal_px: float,
    pitch_deg: float,
    width: int,
    height: int,
    roll_deg: float = 0.0,
) -> float:
    """Target direction (deg, + right of the camera axis) from two lines on the
    mat parallel to the target line. ``pitch_deg`` is the camera pitch (from
    ``flight_fit``'s camera model: the resting ball's row and camera height)."""
    u, v = vanishing_point(line1, line2)
    du, dv = u - width / 2.0, v - height / 2.0
    roll = math.radians(roll_deg)
    du, dv = du * math.cos(roll) + dv * math.sin(roll), -du * math.sin(roll) + dv * math.cos(roll)
    pitch = math.radians(pitch_deg)
    # Ray in camera axes (x right, y forward, z up), then level it.
    x, y, z = du / focal_px, 1.0, -dv / focal_px
    forward = y * math.cos(pitch) - z * math.sin(pitch)
    return math.degrees(math.atan2(x, forward))


def target_yaw_from_shots(hla_axis_deg: list[float], *, minimum: int = RADAR_PAIRS_NEEDED) -> float:
    """Fallback: the median start line of these shots is called straight."""
    values = [value for value in hla_axis_deg if value is not None and math.isfinite(value)]
    if len(values) < minimum:
        raise ValueError(f"need at least {minimum} shots, have {len(values)}")
    return float(statistics.median(values))


class AimSetError(ValueError):
    """Why the line cannot be set from the recent swings, for the screen.

    ``reason`` is "too_few_swings" (``needed`` more are wanted) or
    "moved_since_swings" (the monitor turned after them)."""

    def __init__(self, reason: str, message: str, *, needed: int = 0):
        super().__init__(message)
        self.reason = reason
        self.needed = needed


@dataclass(frozen=True)
class AimReading:
    """The target direction for one clip and how it was reached."""

    # "set", "followed" (from the last good clip), "unverified" (followed, but
    # the line itself was not seen since the scene changed), "scene_lost" (last
    # good bump used), "moved" (set it again), "unset"
    status: str
    target_yaw_deg: float | None = None
    bump_deg: float | None = None
    shift: SceneShift | None = None
    # what measured the bump: "scene" (or none), "ball" (the resting ball's
    # spot, when the scene was not recognised), "ball_line" (the line taken
    # from the ball at this placement, followed by the scene), or "own_ball"
    # (this shot's own ball stands in for a ball line not taken yet)
    source: str = "scene"

    @property
    def usable(self) -> bool:
        """Whether this target direction may be used for the shot's sideways."""
        return self.target_yaw_deg is not None and self.status in AIMED_STATUSES

    @property
    def confidence(self) -> str:
        """How far this line can be trusted, for the kiosk and the session log.

        "high": this clip's scene was recognised (the blocks agreed), or the
        line was taken at this clip; "held": the last good line carried on
        (scene hidden, unverified after the scene changed, a turn read from
        the ball's spot, or a chip's own ball before any line was taken),
        sent but flagged; "none": no line (moved or unset), so no sideways.
        """
        if not self.usable:
            return "none"
        if self.status in ("set", "followed") and self.source in ("scene", "ball_line"):
            return "high"
        return "held"

    @property
    def measured(self) -> bool:
        """Whether this scene itself was recognised, so its bump is a reading
        and not the last good one carried on (or none)."""
        if self.source == "ball":
            return self.bump_deg is not None
        return self.shift is not None and self.bump_deg is not None and self.status != "scene_lost"

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "target_yaw_deg": None
            if self.target_yaw_deg is None
            else round(self.target_yaw_deg, 2),
            "bump_deg": None if self.bump_deg is None else round(self.bump_deg, 2),
            "bump_source": self.source,
            "scene_dx_px": None if self.shift is None else self.shift.dx_px,
            "scene_dy_px": None if self.shift is None else self.shift.dy_px,
            "scene_match": None if self.shift is None else round(self.shift.match, 3),
        }


@dataclass
class CameraAim:  # pylint: disable=too-many-instance-attributes
    """The saved straight line and what follows it; persisted as JSON + .npy.

    The target direction can be set before its reference scene exists
    (``reference_pending``): clubs laid on the mat to set the line would sit in
    the scene region, so the first clip after they are picked up becomes the
    reference, at zero bump.
    """

    path: Path
    focal_px: float = 535.0
    target_yaw_deg: float | None = None
    method: str | None = None
    set_at: float | None = None
    reference: np.ndarray | None = None
    reference_pending: bool = False
    # the bump at which the reference scene was taken (0 when the line was set)
    reference_bump_deg: float = 0.0
    unverified: bool = False
    last_bump_deg: float = 0.0
    radar_zero: float | None = None
    radar_pairs: list[float] = field(default_factory=list)
    lost_streak: int = 0
    last_good: np.ndarray | None = field(default=None, repr=False)
    last_lost: np.ndarray | None = field(default=None, repr=False)
    # {"hla_axis_deg", "bump_deg" (None when the scene was not measured), "at"}
    recent_swings: list[dict] = field(default_factory=list)
    # the resting ball's (column, row) at zero turn, from clips the scene measured
    ball_zeros: list[tuple[float, float]] = field(default_factory=list)
    # the newest turns read from the ball
    ball_run: list[float] = field(default_factory=list)
    # the ball line: on/off, and the newest full swings' ball directions
    ball_line: bool = False
    ball_line_run: list[float] = field(default_factory=list)
    # the newest full swing's resting ball (column, row), where Setup's live
    # view looks for the ball (the lit mat corner outshines it elsewhere)
    ball_px: tuple[float, float] | None = None
    # a full swing's ball that disagreed with the run, waiting for the next
    # (ball_line_reading); while the anchor is learned, the newest balls that
    # disagree with it but agree with each other (ball_line_aim)
    ball_line_pending: float | None = field(default=None, repr=False)
    ball_line_pending_run: list[float] = field(default_factory=list)
    # when the ball line was switched on (time.time()), to tell which came
    # last: it, or a line set by hand
    ball_line_since: float | None = None
    # why the anchored ball line was dropped to be taken again from the next
    # accepted full swing's ball ("restart_scene", "setup_slide"), else None
    ball_line_retake: str | None = None
    # False from loading a saved line until the first clip's scene is checked
    # against the saved reference (``_register``)
    registered: bool = field(default=True, repr=False)
    # the swing the last read was for, so one swing read several times
    # (followed, then measured) counts once: (key, scene reading, ball-checked)
    _swing_read: tuple | None = field(default=None, repr=False)
    # the swing whose ball last taught the ball line
    _ball_line_swing: object = field(default=None, repr=False)
    # the last full swing's ball when it lay off the line under a hidden scene
    _ball_lost_at: float | None = field(default=None, repr=False)
    # the anchored ball line: its full swings' ball directions, each at zero
    # bump of the scene taken with it (empty: not anchored since it was turned on)
    ball_line_anchor: list[float] = field(default_factory=list)
    # a hand-set line whose scene was not there when the recorder started, and the
    # first full swings' ball directions since, at zero bump, that stand in for it
    line_in_doubt: bool = False
    doubt_anchor: list[float] = field(default_factory=list)
    # The swing recorder reads and learns on its radar thread while Setup
    # peeks and sets from the preview server's.
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False, compare=False)

    @property
    def reference_path(self) -> Path:
        """Where the reference scene signature is kept, next to the JSON."""
        return self.path.with_suffix(".scene.npy")

    @classmethod
    def load(cls, path: Path | str, *, focal_px: float = 535.0) -> "CameraAim":
        """The saved aim, or an unset one when there is none.

        A damaged file (not JSON, fields of the wrong kind, a reference scene
        that is not a picture's signature) is moved aside as
        ``<name>.damaged-<time>`` with its scene, and the aim starts fresh: a
        damaged file must never stop the recorder (it used to raise on a list
        that was a number)."""
        aim = cls(path=Path(path), focal_px=focal_px)
        try:
            text = aim.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return aim
        except (OSError, ValueError):  # unreadable, or not text
            return aim._damaged()
        try:
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("not a JSON object")
            aim._restore(data)
        except Exception:  # pylint: disable=broad-exception-caught
            return aim._damaged()
        return aim

    def _damaged(self) -> "CameraAim":
        """Move the damaged file (and its scene) aside; a fresh aim in its place."""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for source in (self.path, self.reference_path):
            try:
                if source.exists():
                    source.replace(source.with_name(f"{source.name}.damaged-{stamp}"))
            except OSError:
                pass
        print(
            f"AIM: {self.path} was damaged; kept as {self.path.name}.damaged-{stamp}, starting fresh"
        )
        return type(self)(path=self.path, focal_px=self.focal_px)

    def _restore(self, data: dict) -> None:
        """Fill this aim from the saved ``data``; raises on a field of the wrong kind."""
        aim = self
        # Swings hit before the line was ever set still count for setting it.
        aim.recent_swings = _swings_from(data.get("recent_swings"))
        aim.ball_zeros = _ball_points(data.get("ball_zeros"))
        aim.ball_run = _numbers(data.get("ball_run"))[-BALL_RUN_KEPT:]
        aim.ball_line = data.get("ball_line") is True
        aim.ball_line_since = _finite_or(data.get("ball_line_since"), None)
        retake = data.get("ball_line_retake")
        aim.ball_line_retake = retake if isinstance(retake, str) else None
        points = _ball_points([data.get("ball_px")])
        aim.ball_px = points[0] if points else None
        aim.ball_line_run = _numbers(data.get("ball_line_run"))[-BALL_RUN_KEPT:]
        aim.ball_line_anchor = _numbers(data.get("ball_line_anchor"))[:BALL_LINE_ANCHOR_BALLS]
        aim.ball_line_pending_run = _numbers(data.get("ball_line_pending_run"))[
            -BALL_LINE_ANCHOR_BALLS:
        ]
        yaw = data.get("target_yaw_deg")
        if isinstance(yaw, bool) or not isinstance(yaw, (int, float)) or not math.isfinite(yaw):
            return
        pending = data.get("reference_pending") is True
        reference = None
        if not pending:
            try:
                reference = np.load(aim.reference_path, allow_pickle=False)
            except FileNotFoundError:
                return  # the line without its scene cannot be followed: unset
            if (
                not isinstance(reference, np.ndarray)
                or reference.ndim != 2
                or reference.dtype.kind != "f"
                or not np.isfinite(reference).all()
            ):
                raise ValueError("the reference scene is not a scene signature")
        method = data.get("method")
        set_at = data.get("set_at")
        aim.target_yaw_deg = float(yaw)
        aim.method = method if isinstance(method, str) else None
        aim.set_at = _finite_or(set_at, None)
        aim.reference = reference
        aim.reference_pending = pending
        aim.last_bump_deg = _finite_or(data.get("last_bump_deg"), 0.0)
        aim.reference_bump_deg = _finite_or(data.get("reference_bump_deg"), 0.0)
        aim.unverified = data.get("unverified") is True
        aim.line_in_doubt = data.get("line_in_doubt") is True or aim.unverified
        aim.doubt_anchor = _numbers(data.get("doubt_anchor"))[:BALL_LINE_ANCHOR_BALLS]
        aim.last_good = reference
        # a saved scene: the first clip says whether the monitor still stands
        # where it was (a restart, or a move while it was off)
        aim.registered = reference is None
        zero = data.get("radar_zero")
        aim.radar_zero = None if zero is None else _finite_or(zero, None)
        aim.radar_pairs = _numbers(data.get("radar_pairs"))

    def save(self) -> None:
        """Write atomically, so a power cut never leaves half a file."""
        with self.lock:
            self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.reference is not None:
            tmp_npy = self.reference_path.with_suffix(".tmp.npy")
            np.save(tmp_npy, self.reference)
            tmp_npy.replace(self.reference_path)
        data = {
            "target_yaw_deg": self.target_yaw_deg,
            "method": self.method,
            "set_at": self.set_at,
            "reference_pending": self.reference_pending,
            "last_bump_deg": self.last_bump_deg,
            "reference_bump_deg": self.reference_bump_deg,
            "unverified": self.unverified,
            "radar_zero": self.radar_zero,
            "radar_pairs": self.radar_pairs[-RADAR_PAIRS_KEPT:],
            "recent_swings": self.recent_swings[-RECENT_SWINGS_KEPT:],
            "ball_zeros": [list(point) for point in self.ball_zeros[-BALL_ZEROS_KEPT:]],
            "ball_run": self.ball_run[-BALL_RUN_KEPT:],
            "ball_line": self.ball_line,
            "ball_line_run": self.ball_line_run[-BALL_RUN_KEPT:],
            "ball_line_anchor": self.ball_line_anchor[:BALL_LINE_ANCHOR_BALLS],
            "ball_line_pending_run": self.ball_line_pending_run[-BALL_LINE_ANCHOR_BALLS:],
            "line_in_doubt": self.line_in_doubt,
            "doubt_anchor": self.doubt_anchor[:BALL_LINE_ANCHOR_BALLS],
            "ball_line_since": self.ball_line_since,
            "ball_line_retake": self.ball_line_retake,
            "ball_px": None if self.ball_px is None else list(self.ball_px),
            "focal_px": self.focal_px,
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def set_straight(
        self, quiet_mean: np.ndarray | None, target_yaw_deg: float, method: str
    ) -> None:
        """Save this target direction, with this scene as the reference, or with
        the next clip's scene when ``quiet_mean`` is None."""
        if isinstance(target_yaw_deg, bool) or not math.isfinite(target_yaw_deg):
            raise ValueError("target_yaw_deg must be a number")
        reference = None if quiet_mean is None else scene_signature(quiet_mean)
        with self.lock:
            self.target_yaw_deg = float(target_yaw_deg)
            self.method = method
            self.set_at = time.time()
            self.reference = reference
            self.reference_pending = quiet_mean is None
            self.reference_bump_deg = 0.0
            self.unverified = False
            self.line_in_doubt = False
            self.doubt_anchor = []
            self.last_good = self.reference
            self.last_lost = None
            self.last_bump_deg = 0.0
            self.lost_streak = 0
            self.radar_pairs = []
            # a new line: the ball's spot is learned again from the clips after it
            self.ball_zeros = []
            self.ball_run = []
            self.registered = True
            self._swing_read = None
            if method in HAND_SET_METHODS and self.ball_line:
                # a line set by hand is the line: the ball's is off (the
                # ball line used to take it over on the next swing)
                self.ball_line = False
                self._forget_ball_line()
            self._save()

    def read(
        self,
        quiet_mean: np.ndarray,
        ball: tuple[float, float] | None = None,
        *,
        swing: object = None,
    ) -> AimReading:
        """The target direction for a clip whose quiet frames average to
        ``quiet_mean``; ``ball`` is the resting ball's (column, row) in it.

        ``swing`` names the swing (its clip): the recorder reads one swing up
        to three times (following the ball at each radar's speed, then
        measuring it), and a hidden scene must count once per swing, not per
        read, or one swing's ball could take the line as "moved". The same
        swing read again gets the first reading back, with the ball checked
        once if it comes only now."""
        signature = scene_signature(quiet_mean)
        with self.lock:
            cached = self._swing_read
            if swing is not None and cached is not None and cached[0] == swing:
                _, scene, checked = cached
                if checked is not None:
                    return checked
                if ball is None:
                    return scene
                checked = self._ball_checked(scene, signature, ball)
                self._swing_read = (swing, scene, checked)
                return checked
            reading = self._read(quiet_mean, signature)
            checked = self._ball_checked(reading, signature, ball)
            self._swing_read = (
                None if swing is None else (swing, reading, None if ball is None else checked)
            )
            return checked

    def ball_zero(self) -> tuple[float, float] | None:
        """The resting ball's (column, row) at zero turn, once a clip taught it."""
        with self.lock:
            if not self.ball_zeros:
                return None
            return (
                float(statistics.median(p[0] for p in self.ball_zeros)),
                float(statistics.median(p[1] for p in self.ball_zeros)),
            )

    def _ball_turn(self, ball: tuple[float, float] | None) -> float | None:
        """The turn the resting ball's spot says, or None when it says nothing."""
        if ball is None or len(ball) != 2:
            return None
        u, v = (_finite_or(ball[0], None), _finite_or(ball[1], None))
        zero = self.ball_zero()
        if u is None or v is None or zero is None or abs(v - zero[1]) > BALL_ROW_PX:
            return None
        turn = math.degrees((u - zero[0]) / self.focal_px)
        return turn if abs(turn) <= BALL_MAX_DEG else None

    def _ball_checked(
        self, reading: AimReading, signature: np.ndarray, ball: tuple[float, float] | None
    ) -> AimReading:
        """A recognised scene teaches the ball's spot; otherwise the ball's spot
        gives the turn, and this scene becomes the reference at it."""
        if self.target_yaw_deg is None or reading.status == "unset":
            return reading
        if reading.status in ("set", "followed") and reading.bump_deg is not None:
            if ball is not None and len(ball) == 2:
                u, v = _finite_or(ball[0], None), _finite_or(ball[1], None)
                zero = self.ball_zero()
                if (
                    u is not None
                    and v is not None
                    and (zero is None or abs(v - zero[1]) <= BALL_ROW_PX)
                ):
                    u0 = u - self.focal_px * math.radians(reading.bump_deg)
                    self.ball_zeros = (self.ball_zeros + [(u0, v)])[-BALL_ZEROS_KEPT:]
                    self.ball_run = []
                    self.save()
            return reading
        turn = self._ball_turn(ball)
        if turn is None:
            return reading
        run = [b for b in self.ball_run if abs(b - turn) <= BALL_RUN_DEG] + [turn]
        self.ball_run = run[-BALL_RUN_KEPT:]
        bump = float(statistics.median(self.ball_run))
        self.reference = signature
        self.reference_pending = False
        self.reference_bump_deg = bump
        self.last_good = signature
        self.last_lost = None
        self.last_bump_deg = bump
        self.lost_streak = 0
        self.unverified = False
        self.save()
        return AimReading(
            status="set",
            target_yaw_deg=self.target_yaw_deg + bump,
            bump_deg=bump,
            shift=reading.shift,
            source="ball",
        )

    def peek(self, quiet_mean: np.ndarray, ball: tuple[float, float] | None = None) -> AimReading:
        """What ``read`` would say of this scene, changing nothing: no save, no
        re-anchoring, no lost-clip count. For Setup's live view of the aim.

        A scene that is not recognised reads "scene_lost" at the last bump
        (``measured`` is False) unless a resting ``ball`` (column, row) gives
        the turn: one look cannot tell a hidden scene from a moved monitor.
        """
        reading = self._peek(quiet_mean)
        if reading.status in ("set", "followed", "unset"):
            return reading
        with self.lock:
            turn = self._ball_turn(ball)
            if turn is None or self.target_yaw_deg is None:
                return reading
            return AimReading(
                status="set",
                target_yaw_deg=self.target_yaw_deg + turn,
                bump_deg=turn,
                shift=reading.shift,
                source="ball",
            )

    def _peek(self, quiet_mean: np.ndarray) -> AimReading:
        """``peek`` from the scene alone."""
        with self.lock:
            if self.target_yaw_deg is None:
                return AimReading(status="unset")
            if self.reference_pending or self.reference is None:
                return AimReading(status="set", target_yaw_deg=self.target_yaw_deg, bump_deg=0.0)
            reference, reference_bump = self.reference, self.reference_bump_deg
            last_good, last_bump = self.last_good, self.last_bump_deg
            unverified = self.unverified
        # The scene search runs outside the lock, so a swing is never kept waiting.
        signature = scene_signature(quiet_mean)
        try:
            shift = scene_shift(reference, signature)
        except ValueError:
            return AimReading(status="moved")
        if shift.match >= MIN_SCENE_MATCH:
            bump = reference_bump + self._yaw(shift, quiet_mean)
            return self._judged("unverified" if unverified else "set", bump, shift)
        followed = None if last_good is reference else _recognised(last_good, signature)
        if followed is not None:
            bump = last_bump + self._yaw(followed, quiet_mean)
            return self._judged("unverified" if unverified else "followed", bump, followed)
        return AimReading(
            status="scene_lost",
            target_yaw_deg=self.target_yaw_deg + last_bump,
            bump_deg=last_bump,
            shift=shift,
        )

    def set_ball_line(self, on: bool) -> None:
        """Use (or stop using) the line through the resting ball as straight."""
        with self.lock:
            self.ball_line = bool(on)
            self.ball_line_since = time.time() if on else None
            self._forget_ball_line()
            self._save()

    def _forget_ball_line(self) -> None:
        self.ball_line_run = []
        self.ball_line_pending = None
        self.ball_line_pending_run = []
        self.ball_line_anchor = []
        self.ball_line_retake = None
        self._ball_line_swing = None
        self._ball_lost_at = None

    def retake_ball_line(self, reason: str) -> bool:
        """Drop the anchored ball line so the next accepted full swing's ball
        takes it again: the monitor was put down anew (Setup saw it slid
        behind the ball, or a restart found another scene). Until then a
        shot's own ball stands in, flagged "held". False when there was no
        anchored line to drop."""
        with self.lock:
            if not self.ball_line_anchored:
                return False
            self.ball_line_anchor = []
            self.ball_line_pending = None
            self.ball_line_pending_run = []
            self.ball_line_retake = reason
            self._save()
            print(f"AIM: ball line to be taken again from the next full swing ({reason})")
            return True

    def _hand_set_wins(self) -> bool:
        """Whether the line now was set by hand after the ball line was switched
        on (or by a recorder that did not note when it was switched on)."""
        if self.method not in HAND_SET_METHODS or self.target_yaw_deg is None:
            return False
        if self.ball_line_since is None or self.set_at is None:
            return True
        return self.set_at > self.ball_line_since

    @property
    def ball_line_anchored(self) -> bool:
        """Whether the line now is the ball line taken at this placement."""
        return (
            self.ball_line
            and self.method == "ball_line"
            and self.target_yaw_deg is not None
            and bool(self.ball_line_anchor)
        )

    def ball_line_aim(  # pylint: disable=too-many-arguments
        self,
        reading: AimReading,
        bearing_deg: float | None,
        quiet_mean: np.ndarray | None,
        *,
        full_swing: bool,
        learn: bool = True,
        swing: object = None,
    ) -> AimReading:
        """The target direction with the ball line on: taken from the ball once
        per placement, then followed by the scene.

        ``reading`` is the scene's (``read``, or ``peek`` with ``learn`` False),
        ``bearing_deg`` the resting ball's direction from the camera axis.
        ``learn`` True only for a swing whose camera fit was accepted (the
        recorder calls once with False before the fit, and again with True
        once it is accepted): a ball the fit rejected is no evidence of where
        the target is. ``swing`` names it, so it teaches once however often
        it is read.

        * A line set by hand after the ball line was switched on: it stands,
          unless it is in doubt (``_doubted_line``).
        * Anchored and the scene recognised (or briefly hidden): the scene's
          reading of the anchored line. Until ``BALL_LINE_ANCHOR_BALLS`` full
          swings agree, each one's ball, less the scene's bump, joins the
          anchor's median when it is within ``BALL_RUN_DEG`` of it; balls
          that disagree with it but agree with each other replace it once
          they outnumber it (two wrong first balls no longer lock it); after
          that the ball's spot changes nothing.
        * Not anchored, or the scene says the monitor moved (or changed so it
          cannot say): a full swing's ball within ``BALL_LINE_MAX_DEG`` of the
          axis is the line, with this scene as its reference. A chip or putt
          before that uses its own ball and keeps nothing.
        * The ball off the axis: ``reading`` stands (the line set otherwise).
        """
        with self.lock:
            if not self.ball_line or self._hand_set_wins():
                return self._doubted_line(reading, bearing_deg, full_swing and learn)
            if learn and swing is not None:
                if swing == self._ball_line_swing:
                    learn = False  # this swing has taught the line already
                else:
                    self._ball_line_swing = swing
            bearing = _finite_or(bearing_deg, None)
            if bearing is not None and abs(bearing) > BALL_MAX_DEG:
                bearing = None
            moved = (
                learn
                and full_swing
                and self.ball_line_anchored
                and self._two_balls_elsewhere(reading, bearing)
            )
            if (
                self.ball_line_anchored
                and not moved
                and reading.status in BALL_LINE_FOLLOWED
                and reading.target_yaw_deg is not None
                and reading.bump_deg is not None
            ):
                if (
                    learn
                    and full_swing
                    and bearing is not None
                    and reading.measured
                    and len(self.ball_line_anchor) < BALL_LINE_ANCHOR_BALLS
                ):
                    self._learn_anchor(bearing - reading.bump_deg)
                return AimReading(
                    status=reading.status,
                    target_yaw_deg=self.target_yaw_deg + reading.bump_deg,
                    bump_deg=reading.bump_deg,
                    shift=reading.shift,
                    source="ball_line",
                )
            if bearing is None or abs(bearing) > BALL_LINE_MAX_DEG:
                return reading
            # Taken again because the scene could not be read (hidden for
            # LOST_CLIPS_MEAN_MOVED clips, or changed so it cannot say), not
            # because it measured a turn: the monitor may not have moved and
            # this is one ball's spot, so the line is "held", not "high".
            blind = self.ball_line_anchored and (
                moved
                or reading.status == "unverified"
                or (reading.status == "moved" and reading.bump_deg is None)
            )
            if full_swing and learn and quiet_mean is not None:
                self.set_straight(quiet_mean, bearing, "ball_line")
                self.ball_line_anchor = [bearing]
                self.ball_line_pending = None
                self.ball_line_pending_run = []
                self.ball_line_retake = None
                self._save()
            elif not full_swing and self.ball_line_anchored:
                return reading
            taken = full_swing and learn and quiet_mean is not None
            return AimReading(
                status="set",
                target_yaw_deg=bearing,
                bump_deg=0.0,
                # a chip's own ball (or Setup's look, or a swing not yet
                # accepted) stands in, nothing taken
                source=("ball_line_blind" if blind else "ball_line") if taken else "own_ball",
            )

    def _doubted_line(
        self, reading: AimReading, bearing_deg: float | None, learn: bool
    ) -> AimReading:
        """The line the balls give while a hand-set line is in doubt and this scene
        does not vouch for it; ``reading`` otherwise. The first
        ``BALL_LINE_ANCHOR_BALLS`` full swings' balls give it, the scene follows it."""
        if (
            not self.line_in_doubt
            or self.method not in HAND_SET_METHODS
            or reading.status not in ("scene_lost", "unverified")
            or reading.bump_deg is None
        ):
            return reading
        anchor = self.doubt_anchor
        bearing = _finite_or(bearing_deg, None)
        if bearing is not None and abs(bearing) <= BALL_LINE_MAX_DEG:
            zero = bearing - reading.bump_deg
            if learn and len(anchor) < BALL_LINE_ANCHOR_BALLS:
                self.doubt_anchor = anchor = [*anchor, zero]
                self._save()
            anchor = anchor or [zero]
        if not anchor:
            return reading
        return AimReading(
            status=reading.status,
            target_yaw_deg=float(statistics.median(anchor)) + reading.bump_deg,
            bump_deg=reading.bump_deg,
            shift=reading.shift,
            source="own_ball",
        )

    def _two_balls_elsewhere(self, reading: AimReading, bearing: float | None) -> bool:
        """Whether this swing and the one before both hid the scene and had
        their ball off the line at the same place: the monitor was put down
        anew. One such swing alone can be a golfer in the way; without this
        two swings, not one, were measured from the old place's line."""
        last, self._ball_lost_at = self._ball_lost_at, None
        if (
            reading.status != "scene_lost"
            or bearing is None
            or reading.target_yaw_deg is None
            or abs(bearing - reading.target_yaw_deg) <= BALL_RUN_DEG
        ):
            return False
        self._ball_lost_at = bearing
        return last is not None and abs(bearing - last) <= BALL_RUN_DEG

    def _learn_anchor(self, zero: float) -> None:
        """One accepted full swing's ball, in the anchor's frame, while the
        anchor is still learned."""
        anchor = list(self.ball_line_anchor)
        run = list(self.ball_line_pending_run)
        if abs(zero - statistics.median(anchor)) <= BALL_RUN_DEG:
            anchor.append(zero)
            run = []
        else:
            # a ball off the line says nothing, unless more balls agree with
            # it than with the line: then the line's first balls were the odd ones
            if run and abs(zero - statistics.median(run)) > BALL_RUN_DEG:
                run = []
            run.append(zero)
            if len(run) > len(anchor):
                anchor, run = run, []
        self.ball_line_pending_run = run[-BALL_LINE_ANCHOR_BALLS:]
        straight = float(statistics.median(anchor))
        if anchor != self.ball_line_anchor and abs(straight) <= BALL_LINE_MAX_DEG:
            self.ball_line_anchor = anchor[:BALL_LINE_ANCHOR_BALLS]
            self.target_yaw_deg = straight
        self._save()

    def ball_line_reading(
        self, bearing_deg: float | None, *, full_swing: bool, learn: bool = True
    ) -> AimReading | None:
        """The target direction from the ball line, or None when it is off or
        the monitor is not behind the ball (the other line stands then).

        ``bearing_deg`` is the resting ball's direction from the camera axis
        (``ball_bearing_deg``). A full swing's ball joins the run that agrees
        with it; a chip or putt, often hit from elsewhere on the mat, uses the
        run (its own ball only when there is none yet). The run's median is
        straight while it is within ``BALL_LINE_MAX_DEG`` of the axis. A ball
        more than ``BALL_MAX_DEG`` off is not the teed ball and says nothing.
        ``learn`` False (Setup's live view) changes nothing.
        """
        with self.lock:
            if not self.ball_line:
                return None
            bearing = _finite_or(bearing_deg, None)
            if bearing is not None and abs(bearing) > BALL_MAX_DEG:
                bearing = None
            run = list(self.ball_line_run)
            if bearing is not None and full_swing:
                pending = self.ball_line_pending
                if not run or abs(bearing - statistics.median(run)) <= BALL_RUN_DEG:
                    run, pending = (run + [bearing])[-BALL_RUN_KEPT:], None
                elif pending is not None and abs(bearing - pending) <= BALL_RUN_DEG:
                    run, pending = [pending, bearing], None  # the monitor was turned
                else:
                    pending = bearing  # one ball off: the line stands for now
                if learn:
                    self.ball_line_run, self.ball_line_pending = run, pending
                    self._save()
            elif not run:
                if bearing is None:
                    return None
                run = [bearing]
            straight = float(statistics.median(run))
            if abs(straight) > BALL_LINE_MAX_DEG:
                return None
            return AimReading(
                status="set", target_yaw_deg=straight, bump_deg=0.0, source="ball_line"
            )

    def remember_ball_px(self, ball: tuple[float, float] | None) -> None:
        """Where the newest full swing's ball rested, for Setup's live view."""
        points = _ball_points([ball])
        if not points:
            return
        with self.lock:
            self.ball_px = points[0]
            self._save()

    def remember_swing(
        self, hla_axis_deg: float | None, ball_mph: float | None, reading: AimReading
    ) -> bool:
        """Keep a full swing's camera start line (its own axis) for ``set_from_swings``,
        with the bump its clip read (None when its scene was not measured).
        False, and nothing kept, for a chip or a reading that is not a number."""
        if _finite_or(hla_axis_deg, None) is None or _finite_or(ball_mph, None) is None:
            return False
        if ball_mph < FULL_SWING_MIN_MPH:
            return False
        swing = {
            "hla_axis_deg": round(float(hla_axis_deg), 3),
            "bump_deg": None if not reading.measured else round(float(reading.bump_deg), 3),
            "at": round(time.time(), 1),
        }
        with self.lock:
            self.recent_swings = [*self.recent_swings, swing][-RECENT_SWINGS_KEPT:]
            self._save()
        return True

    def placement_swings(self) -> list[float]:
        """The start lines of the newest run of swings hit with the monitor
        where it stands for the newest one: a jump in the scene's bump (or a
        swing whose scene was not measured next to one that was) ends the run."""
        with self.lock:
            swings = list(self.recent_swings)
        if not swings:
            return []
        run = [swings[-1]]
        for swing in reversed(swings[:-1]):
            if not _same_place(swing["bump_deg"], run[-1]["bump_deg"]):
                break
            run.append(swing)
        return [swing["hla_axis_deg"] for swing in reversed(run)]

    def set_from_swings(
        self, quiet_mean: np.ndarray, *, minimum: int = SWINGS_TO_SET
    ) -> tuple[float, int]:
        """Setup's one tap: the median start line of the recent swings becomes
        straight, with ``quiet_mean`` (the idle scene now) as the reference.

        Returns (target yaw, swings used). Raises ``AimSetError`` with too few
        swings, or when the scene shows the monitor turned since them.
        """
        with self.lock:
            swings = self.placement_swings()
            if len(swings) < minimum:
                more = minimum - len(swings)
                raise AimSetError(
                    "too_few_swings",
                    f"hit {more} more full swing{'s' if more != 1 else ''} at your target, "
                    "then press Set",
                    needed=more,
                )
            newest_bump = self.recent_swings[-1]["bump_deg"]
            now = self.peek(quiet_mean)
            if (
                now.measured
                and newest_bump is not None
                and abs(now.bump_deg - newest_bump) > SAME_PLACE_DEG
            ):
                raise AimSetError(
                    "moved_since_swings",
                    f"the monitor turned {abs(now.bump_deg - newest_bump):.1f} deg since your "
                    f"last swings: hit {minimum} more at your target, then press Set",
                    needed=minimum,
                )
            yaw = target_yaw_from_shots(swings, minimum=minimum)
            self.set_straight(quiet_mean, yaw, "shots")
            return yaw, len(swings)

    def _judged(self, status: str, bump: float, shift: SceneShift) -> AimReading:
        """An aimed reading at this bump, or "moved" when the bump is too large."""
        if abs(bump) > MOVED_DEG:
            return AimReading(status="moved", bump_deg=bump, shift=shift)
        return AimReading(
            status=status, target_yaw_deg=self.target_yaw_deg + bump, bump_deg=bump, shift=shift
        )

    def _read(  # pylint: disable=too-many-return-statements
        self, quiet_mean: np.ndarray, signature: np.ndarray
    ) -> AimReading:
        if self.target_yaw_deg is None:
            return AimReading(status="unset")
        if self.reference_pending or self.reference is None:
            self.reference = signature
            self.reference_pending = False
            self.reference_bump_deg = 0.0
            self.last_good = signature
            self.last_bump_deg = 0.0
            self.save()
            return AimReading(status="set", target_yaw_deg=self.target_yaw_deg, bump_deg=0.0)
        try:
            shift = scene_shift(self.reference, signature)
        except ValueError:
            return AimReading(status="moved")
        if not self.registered:
            self._register(shift)
        if shift.match >= MIN_SCENE_MATCH:
            if self.line_in_doubt and not self.unverified:
                # the scene the line was set in is back: it vouches for the line
                self.line_in_doubt = False
                self.doubt_anchor = []
                self.save()
            bump = self.reference_bump_deg + self._yaw(shift, quiet_mean)
            return self._aimed("unverified" if self.unverified else "set", signature, bump, shift)
        followed = self._follow(signature)
        if followed is not None:
            bump = self.last_bump_deg + self._yaw(followed, quiet_mean)
            self._reanchor(signature, bump)
            return self._aimed(
                "unverified" if self.unverified else "followed", signature, bump, followed
            )
        self.lost_streak += 1
        if self.lost_streak >= LOST_CLIPS_MEAN_MOVED:
            settled = self._settled(signature)
            if settled is not None:
                # nothing earlier is recognised, but the scene is steady again
                self.unverified = True
                self._reanchor(signature, self.last_bump_deg)
                return self._aimed("unverified", signature, self.last_bump_deg, settled)
            self.last_lost = signature
            return AimReading(status="moved", shift=shift)
        self.last_lost = signature
        return AimReading(
            status="scene_lost",
            target_yaw_deg=self.target_yaw_deg + self.last_bump_deg,
            bump_deg=self.last_bump_deg,
            shift=shift,
        )

    def _register(self, shift: SceneShift) -> None:
        """The first clip after loading a saved line: is the scene still the
        one the line was saved with? Not recognised, the monitor was moved or
        the scene changed while the recorder was off, and the saved line is
        a guess: it is held (sent, flagged) until the scene is recognised
        again (or, as before, "moved" after LOST_CLIPS_MEAN_MOVED clips), and
        an anchored ball line is taken again from the next
        accepted full swing's ball. Course 2026-12-23 review: after a move
        the saved line was used, "high", until it was retaken (4.5 deg off
        for two swings, and chips never retook it)."""
        self.registered = True
        if shift.match >= MIN_SCENE_MATCH:
            return
        # this clip reads "scene_lost" (held) as any unrecognised one does
        self.line_in_doubt = True
        self.doubt_anchor = []
        if self.ball_line and self.method == "ball_line" and self.ball_line_anchor:
            self.ball_line_anchor = []
            self.ball_line_pending = None
            self.ball_line_pending_run = []
            self.ball_line_retake = "restart_scene"
        self.save()
        print(
            f"AIM: the saved line's scene is not recognised (match {shift.match:.2f}): "
            "the line is held until the scene or a full swing's ball confirms it"
        )

    def _yaw(self, shift: SceneShift, quiet_mean: np.ndarray) -> float:
        return shift_to_yaw_deg(shift.dx_px, self.focal_px, quiet_mean.shape[1])

    def _follow(self, signature: np.ndarray) -> SceneShift | None:
        """The shift from the last good clip, when that clip is recognised."""
        if self.last_good is None or self.last_good is self.reference:
            return None
        return _recognised(self.last_good, signature)

    def _settled(self, signature: np.ndarray) -> SceneShift | None:
        """The shift from the last unrecognised clip, when the two agree."""
        if self.last_lost is None:
            return None
        return _recognised(self.last_lost, signature)

    def _reanchor(self, signature: np.ndarray, bump: float) -> None:
        """This scene, at this bump, is the reference from now on."""
        self.reference = signature
        self.reference_bump_deg = bump
        self.save()

    def _aimed(
        self, status: str, signature: np.ndarray, bump: float, shift: SceneShift
    ) -> AimReading:
        self.lost_streak = 0
        self.last_lost = None
        reading = self._judged(status, bump, shift)
        if reading.status == "moved":
            return reading
        self.last_good = signature
        if bump != self.last_bump_deg:
            self.last_bump_deg = bump
            self.save()
        return reading

    def learn_radar(
        self, radar_hla_deg: float, camera_hla_axis_deg: float, radar_zero: float | None = None
    ) -> None:
        """Remember one shot's radar-minus-camera sideways reading (monitor frame).

        ``radar_zero`` is the radar's straight-line phase the reading was made
        with; a new zero starts the learning over.
        """
        with self.lock:
            if radar_zero != self.radar_zero:
                self.radar_zero = radar_zero
                self.radar_pairs = []
            diff = radar_hla_deg - camera_hla_axis_deg
            if math.isfinite(diff):
                self.radar_pairs = (self.radar_pairs + [float(diff)])[-RADAR_PAIRS_KEPT:]

    def radar_offset_deg(self, radar_zero: float | None = None) -> float | None:
        """Median radar-minus-camera offset, once enough shots under this zero had both."""
        if radar_zero != self.radar_zero or len(self.radar_pairs) < RADAR_PAIRS_NEEDED:
            return None
        return float(statistics.median(self.radar_pairs))


def ball_bearing_deg(camera_model) -> float:
    """The resting ball's direction from the camera axis (deg, + right), level,
    from ``flight_fit.CameraModel`` (which places the ball from its pixel, the
    lens, the roll and the ball's distance)."""
    return math.degrees(math.atan2(camera_model.ball_x, camera_model.ball_y))


def _recognised(before: np.ndarray, signature: np.ndarray) -> SceneShift | None:
    """The shift from ``before`` when it is clearly the same scene, else None."""
    try:
        shift = scene_shift(before, signature)
    except ValueError:
        return None
    return shift if shift.match >= FOLLOW_MATCH else None


def _same_place(bump_a: float | None, bump_b: float | None) -> bool:
    """Whether two swings' bumps say the monitor stood the same way for both."""
    if bump_a is None or bump_b is None:
        return bump_a is None and bump_b is None
    return abs(bump_a - bump_b) <= SAME_PLACE_DEG


def _swings_from(saved) -> list[dict]:
    """The saved recent swings, skipping any that are not well formed."""
    swings = []
    for swing in saved if isinstance(saved, list) else []:
        if not isinstance(swing, dict):
            continue
        hla = _finite_or(swing.get("hla_axis_deg"), None)
        if hla is None:
            continue
        swings.append(
            {
                "hla_axis_deg": hla,
                "bump_deg": _finite_or(swing.get("bump_deg"), None),
                "at": _finite_or(swing.get("at"), None),
            }
        )
    return swings[-RECENT_SWINGS_KEPT:]


def _ball_points(saved) -> list[tuple[float, float]]:
    """The saved ball spots, skipping any that are not well formed."""
    points = []
    for point in saved if isinstance(saved, list) else []:
        if isinstance(point, (list, tuple)) and len(point) == 2:
            u, v = _finite_or(point[0], None), _finite_or(point[1], None)
            if u is not None and v is not None:
                points.append((u, v))
    return points[-BALL_ZEROS_KEPT:]


def _numbers(saved) -> list[float]:
    """The finite numbers of a saved list; anything else in it is skipped.
    Raises on a value that is not a list (a damaged file)."""
    if saved is None:
        return []
    if not isinstance(saved, list):
        raise ValueError("expected a list")
    return [b for b in (_finite_or(v, None) for v in saved) if b is not None]


def _finite_or(value, default):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return float(value)
