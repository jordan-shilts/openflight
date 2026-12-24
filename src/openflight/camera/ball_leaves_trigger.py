"""Camera trigger that fires when the resting ball suddenly leaves its spot.

The motion trigger fires on any burst of change in the hitting zone, so a
waggle over the ball sets it off too. Each trigger costs the TI radar a ~2.5 s
readout, and a swing a second after a waggle lands in that dead time (seen on
2026-11-13: the ball on the tee at the end of a waggle clip, gone 3 s later,
nothing measured). A struck ball is gone from its spot between two frames; a
waggle, a rake or a hand moves it, or covers it, a pixel or two per frame. So
this trigger finds the resting ball while the zone is quiet and fires only on
that sudden drop, with club motion in the zone at the same time.

Every bright, still spot in the zone is tracked, not just the brightest: on
the first live test a fixed glint beside the ball outshone it, the trigger
watched the glint, and no swing fired. A ball on a bright mat is no blob on its
own but stands clear above it (``_stands_clear``); it is watched too. With no
spot found (too dark, ball out of the zone), or on very strong motion that no
tracked spot explains, it falls back to the motion trigger, so a swing is never
ignored just because the ball can't be seen. Temporary, until the OPS243 speed radar gives a strike signal of
its own.

Only round, ball-sized spots count. In the garage (2026-11-15) the camera sits
behind the ball and a lamp beside it lights the club: at address the clubhead
hides the ball, the shaft's glints became tracked spots, and when the club moved
they vanished and fired "ball left" on the takeaway. Shaft glints are thin
streaks or specks; a ball is a compact blob. For the same reason a ball covered
slowly is kept for several seconds, the length of an address, not one.

A struck ball also comes out of a still zone. The clubhead reaches the strip
at the ball's height only in the last few milliseconds of the downswing, so
the zone is quiet for the backswing and most of the downswing before impact.
At address it is the other way round: in the garage on 2026-11-29 (camera a few
cm above the mat, a lamp beside it) the lamp-lit clubhead hovering behind the
ball moved 0.5-4.5% of the zone frame after frame, and set off "strong motion"
and even "ball left" there. So nothing fires unless the zone was still for
the ~90 ms before. Every one of that day's real strikes passed that check
(mean motion under 0.15% of the zone) and every address trigger failed it.
A light switched on or off, or a door opened, moves the whole picture one
way at once; that never fires either.

"Still" is measured over the picture's own grain. With the camera's gain up and
a lamp on the mat, grain alone changed 0.12-0.24% of the zone with nobody moving
on 2026-12-24, against a limit of 0.24%: any swing whose moment before was a
little grainier was ignored, with nothing saved. So the trigger keeps the zone's
own quiet level (``_note_grain``) and asks for stillness above that.

Whatever is held back is kept as a ``NearMiss``, so a swing that started nothing
still leaves a trace of when, how much moved and why.
"""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

import numpy as np
from scipy import ndimage

from openflight.camera.motion_trigger import MotionSample, MotionTrigger, MotionTriggerSettings


@dataclass(frozen=True)
class BallLeavesSettings:
    """How the resting ball is found and what counts as it leaving."""

    # A spot counts as the ball when its 5x5 core is this much brighter than
    # the ring around it (counts).
    min_ball_contrast: float = 20.0
    # Look for the ball every n frames while the zone is quiet ...
    search_every: int = 12
    # ... and believe it once it has been in the same place this many looks.
    stable_looks: int = 3
    max_shift_px: int = 2
    # Gone: core contrast at or under this share of its resting contrast ...
    gone_share: float = 0.3
    # ... when it was at least this share within two frames: a struck ball is gone
    # in a frame or two, a raked or rolled one fades over several.
    present_share: float = 0.75
    sudden_frames: int = 2
    solid_frames: int = 3
    # Club motion needed in the zone at the same time, as a share of the motion
    # trigger's own threshold (light flicker moves no club).
    motion_share: float = 0.5
    # A ball covered slowly (a waggle, or the clubhead soled in front of it at
    # address when the camera is behind the ball) is kept this long before it is
    # presumed moved and searched for again.
    keep_covered_s: float = 8.0
    # Without a resting ball for this long, use the motion trigger instead.
    fallback_after_s: float = 3.0
    # After a struck ball, the motion fallback does not fire for this long. There is no
    # ball on the mat until the next one is teed, so the motion fallback used
    # to fire on the golfer stepping in to re-tee ~5 s after every shot
    # (2026-11-19: 40 such captures in 173 triggers, none a real shot). Each
    # cost a radar readout that collided with the last one or with the next
    # swing (short dumps, ~13 s deaf). The quickest real shot came 12.1 s
    # after the one before; a newly teed ball still fires "ball left".
    fallback_hold_after_shot_s: float = 10.0
    # Strong motion is held only while nobody can have teed up yet: two players
    # taking turns hit 7-12 s apart (2026-12-24), and a teed ball is not always
    # found by then.
    strong_hold_after_shot_s: float = 5.0
    # Spots tracked at once (the ball plus glints, tees, a second ball).
    max_spots: int = 6
    min_spot_gap_px: int = 10
    # A spot's shape, taken where it is a fifth of the way from the ring around
    # it to its peak (low enough to take in the shaded side of a ball lit from
    # one side): a ball is a compact blob of at least this many pixels ...
    spot_shape_level: float = 0.2
    min_spot_area_px: int = 15
    # ... no longer than this many times its width (balls 1.5-2.5 in three
    # rooms, shaft glints 3.15 and up, a lamp-stand leg 3.5) ...
    max_spot_elongation: float = 2.8
    # ... and fits inside a square this many pixels either side of its centre.
    spot_reach_px: int = 16
    # A ball lying on a lamp-lit mat is no blob on its own: both are at the camera's
    # white and run into each other (2026-12-24: watched on only 10 of 89 triggers). It
    # still stands clear of everything beside and above it: this many pixels out to
    # the left, the right, up and both ways between, the picture is at most this share
    # of the way from their median to the spot's own brightness. A shaft's glint
    # runs on in one of those directions; the mat does to the side.
    clear_reach_px: int = 12
    clear_share: float = 0.5
    # ... and as wide as a ball in its own row (11-13 px here): glints are 2-5 px.
    clear_width_px: tuple[int, int] = (7, 20)
    # Motion this many times the motion trigger's threshold fires even when no
    # tracked spot vanished: a swing whose ball the tracker never picked up.
    strong_motion_factor: float = 3.0
    # Still zone before a strike: between quiet_skip_s and quiet_window_s
    # before this frame (the last frames may hold the club arriving), the
    # zone's mean motion must stay at or under quiet_mean_share of
    # min_fraction, and no more than quiet_active_share of those frames may
    # reach motion_share of it. Garage 2026-11-29 at min_fraction 0.8%: strikes
    # 0.05-0.14% mean, address triggers 0.33-3.1%.
    quiet_window_s: float = 0.095
    quiet_skip_s: float = 0.016
    quiet_mean_share: float = 0.3
    quiet_active_share: float = 0.2
    # Both are counted above the picture's own grain: the share of the zone that
    # changes with nobody moving, taken as this quantile of the last few seconds
    # (low, so a swing or a waggle in them hardly moves it) and never more than
    # grain_max_share of min_fraction, so a zone that never rests is not "still".
    grain_window_s: float = 4.0
    grain_quantile: float = 0.2
    grain_every: int = 24
    grain_min_frames: int = 100
    grain_max_share: float = 0.5
    # Every quarter of the picture brightening or darkening together, by this
    # much on average from one frame to the next, is the light, not a club
    # (the light switched off: 4.2 counts; LED flicker and swings at most
    # 1.5); nothing fires for lighting_settle_s.
    lighting_mean_counts: float = 2.0
    lighting_settle_s: float = 0.25
    # Frames that would have fired but were held back are one near miss until
    # this long passes without another.
    near_miss_gap_s: float = 0.5
    # A trigger's own swing goes on moving this long: no near miss of the next one.
    near_miss_after_trigger_s: float = 1.0


# Why a near miss started nothing (``NearMiss.held_by``).
HELD_MOVING = "the zone was already moving"
HELD_LIGHT = "the light changed"
HELD_AFTER_SHOT = "just after a hit, with no ball seen"
HELD_COOLDOWN = "still saving the last one"
HELD_SMALL = "too little moved for a zone with a ball at rest"


@dataclass(frozen=True)
class NearMiss:
    """A movement big enough to matter that started no recording, at its largest."""

    at_s: float
    fraction: float
    held_by: str
    # the zone's mean change in the moment before, and the most it could have been
    before: float
    before_limit: float
    grain: float
    frames: int
    image: np.ndarray | None = None
    ball_left: bool = False  # a resting ball was seen gone from its spot

    def to_record(self) -> dict:
        """The numbers, in percent of the zone, for the log."""
        return {
            "changed_pct": round(100 * self.fraction, 2),
            "held_by": self.held_by,
            "before_pct": round(100 * self.before, 3),
            "before_limit_pct": round(100 * self.before_limit, 3),
            "grain_pct": round(100 * self.grain, 3),
            "frames": self.frames,
            "ball_left": self.ball_left,
        }


def _box_mean(image: np.ndarray, radius: int) -> np.ndarray:
    """Mean over a (2r+1)^2 box at every pixel, edges padded."""
    size = 2 * radius + 1
    padded = np.pad(image, radius + 1, mode="edge").astype(np.float64)
    total = padded.cumsum(0).cumsum(1)
    sums = total[size:, size:] - total[:-size, size:] - total[size:, :-size] + total[:-size, :-size]
    return sums[: image.shape[0], : image.shape[1]] / (size * size)


class _Spot:
    """One bright, still spot and what the trigger knows about it."""

    def __init__(self, where: tuple[int, int], contrast: float, *, alone: bool = True):
        self.where = where
        # A blob on its own, not one that runs into a bright mat: the only kind that
        # keeps the motion fallback off (``BallLeavesTrigger._ball_watched``).
        self.alone = alone
        self.rest = contrast
        self.looks = 1
        self.present_run = 0
        self.last_solid = -(10**9)
        self.vanished_at: int | None = None
        self.covered_since: float | None = None
        self.seen_in_search = True


class BallLeavesTrigger:
    """Drop-in for MotionTrigger: same feed() and settings, different verdict."""

    def __init__(
        self,
        motion_settings: MotionTriggerSettings | None = None,
        settings: BallLeavesSettings | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.motion = MotionTrigger(motion_settings, clock=clock)
        self.settings = self.motion.settings  # the stats line reads min_fraction
        self.ball_settings = settings or BallLeavesSettings()
        self._clock = clock
        self.last_reason = ""
        self.reset()

    def reset(self) -> None:
        self.motion.reset()
        self._frames = 0
        self._spots: list[_Spot] = []
        self._fixtures: list[tuple[int, int]] = []  # bright spots that outlived a struck ball
        self._cooldown_until = float("-inf")
        self._last_ball_s = float("-inf")
        self._last_shot_s = float("-inf")
        self._started_s: float | None = None
        self._motion_history: deque[tuple[float, float]] = deque(maxlen=256)
        self._last_overview: np.ndarray | None = None
        self._lighting_until = float("-inf")
        self.held_busy = 0
        self.held_lighting = 0
        # Every frame's change over the last seconds, and the grain read from it.
        self._changes: deque[float] = deque()
        self._change_times: deque[float] = deque()
        self.grain = 0.0
        self._open_miss: dict | None = None
        self._near_misses: deque[NearMiss] = deque(maxlen=32)
        self._last_trigger_s = float("-inf")
        self._before = 0.0  # the zone's mean change just before this frame

    def take_near_miss(self) -> NearMiss | None:
        """The oldest near miss not taken yet, or None."""
        return self._near_misses.popleft() if self._near_misses else None

    @property
    def tracked(self) -> list[tuple[int, int]]:
        """(row, column) of every established spot."""
        return [spot.where for spot in self._spots if self._is_established(spot)]

    @property
    def ball(self) -> tuple[int, int] | None:
        """The first established spot, for replays and logs."""
        tracked = self.tracked
        return tracked[0] if tracked else None

    def status(self) -> str:
        """Short note for the once-a-second stats line."""
        note = f"spots {len(self.tracked)}"
        if self.held_busy or self.held_lighting:
            note += f", held {self.held_busy} busy/{self.held_lighting} light"
        return note

    def _zone_was_still(self, now: float) -> bool:
        """Whether the zone was quiet in the moments before this frame (see the module notes)."""
        bs = self.ball_settings
        recent = [
            fraction
            for at, fraction in self._motion_history
            if bs.quiet_skip_s < now - at <= bs.quiet_window_s
        ]
        if not recent:
            return True  # nothing seen lately (a gap in the frames): no evidence of a busy zone
        busy = self.grain + bs.motion_share * self.settings.min_fraction
        mean = sum(recent) / len(recent)
        active = sum(1 for f in recent if f >= busy) / len(recent)
        self._before = mean
        return mean <= self._still_limit() and active <= bs.quiet_active_share

    def _still_limit(self) -> float:
        """The most the zone may change on average, just before a swing, to be still."""
        return self.grain + self.ball_settings.quiet_mean_share * self.settings.min_fraction

    def _note_grain(self, now: float, fraction: float) -> None:
        """Keep the zone's quiet level: how much of it changes with nobody moving."""
        bs = self.ball_settings
        self._changes.append(fraction)
        self._change_times.append(now)
        while now - self._change_times[0] > bs.grain_window_s:
            self._changes.popleft()
            self._change_times.popleft()
        if self._frames % bs.grain_every or len(self._changes) < bs.grain_min_frames:
            return
        level = float(np.quantile(np.fromiter(self._changes, dtype=np.float64), bs.grain_quantile))
        self.grain = min(level, bs.grain_max_share * self.settings.min_fraction)

    def _note_near_miss(self, now: float, fraction: float, held_by: str, image, left: bool) -> None:
        """Add a held-back frame to the near miss it belongs to, kept at its largest,
        or at the frame in which a ball left (``left``)."""
        near = self._open_miss
        if near is None:
            near = self._open_miss = {"fraction": -math.inf, "frames": 0, "ball_left": False}
        near["last_s"] = now
        near["frames"] += 1
        if left > near["ball_left"] or (left == near["ball_left"] and fraction > near["fraction"]):
            near["ball_left"] = left
            near.update(
                at_s=now,
                fraction=fraction,
                held_by=held_by,
                before=self._before,
                before_limit=self._still_limit(),
                grain=self.grain,
                image=image,
            )

    def _close_near_miss(self, now: float, fired: bool) -> None:
        """End the near miss once nothing was held for a while; none if the swing
        started a recording after all."""
        near = self._open_miss
        if near is None:
            return
        if fired:
            self._open_miss = None
        elif now - near["last_s"] > self.ball_settings.near_miss_gap_s:
            self._open_miss = None
            near.pop("last_s")
            self._near_misses.append(NearMiss(**near))

    def _note_lighting(self, image: np.ndarray, now: float) -> None:
        """Start the settle time when the whole picture brightens or darkens at once."""
        overview = image[::8, ::8].astype(np.float32)
        last = self._last_overview
        self._last_overview = overview
        if last is None or last.shape != overview.shape:
            return
        change = overview - last
        half_h, half_w = change.shape[0] // 2, change.shape[1] // 2
        quarters = [
            float(change[:half_h, :half_w].mean()),
            float(change[:half_h, half_w:].mean()),
            float(change[half_h:, :half_w].mean()),
            float(change[half_h:, half_w:].mean()),
        ]
        # The light moves every quarter of the picture the same way; a club or
        # a golfer, however big, only the quarters it is in.
        one_way = all(q > 0 for q in quarters) or all(q < 0 for q in quarters)
        if one_way and abs(sum(quarters)) / 4 >= self.ball_settings.lighting_mean_counts:
            self._lighting_until = now + self.ball_settings.lighting_settle_s

    def _is_established(self, spot: _Spot) -> bool:
        return spot.looks >= self.ball_settings.stable_looks

    def _near(self, one: tuple[int, int], other: tuple[int, int]) -> bool:
        reach = self.ball_settings.max_shift_px
        return abs(one[0] - other[0]) <= reach and abs(one[1] - other[1]) <= reach

    def _ball_watched(self) -> bool:
        """Whether a spot that is surely a ball at rest is watched, so that motion alone
        need not start a reading. A fixture is no ball (2026-12-24: with the lamp's foot
        taken for the ball, only three times the usual motion fired, and a slow chip
        moves less). Nor is a spot on a bright mat sure enough: it adds its own trigger
        and takes none away."""
        return any(
            spot.alone and not any(self._near(spot.where, fixed) for fixed in self._fixtures)
            for spot in self._spots
            if self._is_established(spot)
        )

    def _zone_box(self, shape) -> tuple[int, int, int, int]:
        height, width = shape[:2]
        x, y, w, h = self.settings.roi
        return round(height * y), round(height * (y + h)), round(width * x), round(width * (x + w))

    def _ball_shaped(self, image: np.ndarray, row: int, column: int) -> bool:
        """Whether the spot at (row, column) is a round, ball-sized blob."""
        bs = self.ball_settings
        reach = bs.spot_reach_px
        top, left = max(0, row - reach), max(0, column - reach)
        patch = image[top : row + reach + 1, left : column + reach + 1].astype(np.float64)
        center = (row - top, column - left)
        ring_box = image[max(0, row - 7) : row + 8, max(0, column - 7) : column + 8]
        inner_box = image[max(0, row - 3) : row + 4, max(0, column - 3) : column + 4]
        ring_count = ring_box.size - inner_box.size
        if ring_count <= 0:
            return False
        ring = (
            float(ring_box.sum(dtype=np.float64)) - float(inner_box.sum(dtype=np.float64))
        ) / ring_count
        core = patch[max(0, center[0] - 1) : center[0] + 2, max(0, center[1] - 1) : center[1] + 2]
        peak = float(core.max())
        if peak <= ring:
            return False
        labels, _count = ndimage.label(patch >= ring + bs.spot_shape_level * (peak - ring))
        offset = np.unravel_index(int(np.argmax(core)), core.shape)
        label = labels[max(0, center[0] - 1) + offset[0], max(0, center[1] - 1) + offset[1]]
        if label == 0:
            return False
        rows, columns = np.nonzero(labels == label)
        if len(rows) < bs.min_spot_area_px:
            return False
        if rows.min() == 0 or columns.min() == 0:
            return False  # runs out of the patch: a line or a large patch of light
        if rows.max() == patch.shape[0] - 1 or columns.max() == patch.shape[1] - 1:
            return False
        spread = np.linalg.eigvalsh(np.cov(np.vstack((rows, columns)).astype(np.float64)))
        return float(np.sqrt(spread[1] / max(spread[0], 1e-6))) <= bs.max_spot_elongation

    def _stands_clear(self, image: np.ndarray, row: int, column: int) -> bool:
        """Whether the spot is a ball on a bright mat: clear to both sides and above."""
        reach = self.ball_settings.clear_reach_px

        def level(at_row: int, at_column: int) -> float:
            patch = image[max(0, at_row - 1) : at_row + 2, max(0, at_column - 1) : at_column + 2]
            return float(patch.mean()) if patch.size else 255.0

        slant = round(reach * 0.7)
        around = [
            level(row + down, column + across)
            for down, across in (
                (0, -reach),
                (-slant, -slant),
                (-reach, 0),
                (-slant, slant),
                (0, reach),
            )
        ]
        dark = float(np.median(around))
        here = level(row, column)
        limit = dark + self.ball_settings.clear_share * (here - dark)
        if here - dark < self.ball_settings.min_ball_contrast or max(around) > limit:
            return False
        dim = np.flatnonzero(image[row] <= limit)
        after = int(np.searchsorted(dim, column))
        if after in (0, len(dim)):
            return False  # bright to the picture's edge
        low, high = self.ball_settings.clear_width_px
        return low <= int(dim[after] - dim[after - 1]) - 1 <= high

    def _find_spots(self, image: np.ndarray) -> list[tuple[tuple[int, int], float, bool]]:
        """The brightest round, ball-sized spots in the zone, strongest first: where,
        how bright, and whether each is a blob on its own."""
        top, bottom, left, right = self._zone_box(image.shape)
        zone = image[top:bottom, left:right].astype(np.float64)
        if zone.shape[0] < 20 or zone.shape[1] < 20:
            return []
        core = _box_mean(zone, 2)
        ring = (_box_mean(zone, 7) * 225 - _box_mean(zone, 3) * 49) / 176
        contrast = core - ring
        contrast[:7], contrast[-7:], contrast[:, :7], contrast[:, -7:] = 0, 0, 0, 0
        bs = self.ball_settings
        found = []
        gap = bs.min_spot_gap_px
        # Glints that fail the shape test don't use up the spot slots, but the
        # search stops after a bounded number of looks.
        for _ in range(bs.max_spots * 4):
            if len(found) >= bs.max_spots:
                break
            row, column = np.unravel_index(int(np.argmax(contrast)), contrast.shape)
            best = float(contrast[row, column])
            if best < bs.min_ball_contrast:
                break
            contrast[max(0, row - gap) : row + gap + 1, max(0, column - gap) : column + gap + 1] = 0
            at = (int(row) + top, int(column) + left)
            alone = self._ball_shaped(image, *at)
            if alone or self._stands_clear(image, *at):
                found.append((at, best, alone))
        return found

    @staticmethod
    def _contrast_at(image: np.ndarray, spot: tuple[int, int]) -> float:
        row, column = spot
        patch = image[max(0, row - 7) : row + 8, max(0, column - 7) : column + 8].astype(np.float64)
        core = image[max(0, row - 2) : row + 3, max(0, column - 2) : column + 3].astype(np.float64)
        inner = image[max(0, row - 3) : row + 4, max(0, column - 3) : column + 4].astype(np.float64)
        ring_count = patch.size - inner.size
        if ring_count <= 0:
            return 0.0
        ring = (patch.sum() - inner.sum()) / ring_count
        return float(core.mean() - ring)

    def _search(self, image: np.ndarray, now: float) -> None:
        """Match this look's spots to the tracked ones; new ones start counting."""
        for spot in self._spots:
            spot.seen_in_search = False
        for where, contrast, alone in self._find_spots(image):
            match = next(
                (spot for spot in self._spots if self._near(spot.where, where)),
                None,
            )
            if match is None:
                self._spots.append(_Spot(where, contrast, alone=alone))
            else:
                match.seen_in_search = True
                if not self._is_established(match):
                    match.looks += 1
                    match.rest = contrast
                    match.alone = match.alone or alone
        # a spot not seen in a quiet look is gone (picked up, or a passing glint);
        # established ones are watched frame by frame and dropped there instead
        self._spots = [s for s in self._spots if s.seen_in_search or self._is_established(s)]
        if self._ball_watched():
            self._last_ball_s = now

    def _count_hold(self, lit_steady: bool) -> None:
        if lit_steady:
            self.held_busy += 1
        else:
            self.held_lighting += 1

    def _watch(self, spot: _Spot, image: np.ndarray, now: float, moving: bool, armed: bool):
        """Per-frame check of one established spot: 'fired', 'drop' or None."""
        bs = self.ball_settings
        contrast = self._contrast_at(image, spot.where)
        gone = contrast <= bs.gone_share * spot.rest
        # "There" means seen solidly a few frames in a row, so a club shaft
        # crossing an empty spot for a frame doesn't count as the ball.
        was_there = self._frames - spot.last_solid <= bs.sudden_frames
        if contrast >= bs.present_share * spot.rest:
            spot.present_run += 1
            if spot.present_run >= bs.solid_frames:
                spot.last_solid = self._frames
        else:
            spot.present_run = 0
        if gone and was_there:
            spot.vanished_at = self._frames
        # The ball can vanish a frame or two before the club's motion in the
        # zone reaches the share (2026-11-13 clip 25: gone at -3, motion at -1).
        vanished = (
            spot.vanished_at is not None and self._frames - spot.vanished_at <= bs.sudden_frames
        )
        if gone and vanished and moving and armed:
            return "fired"
        if gone:
            # covered or carried off slowly: keep it a moment, then let it go
            if spot.covered_since is None:
                spot.covered_since = now
            elif now - spot.covered_since >= bs.keep_covered_s:
                return "drop"
        else:
            spot.covered_since = None
        return None

    def _motion_verdict(self, fraction: float, now: float) -> tuple[str, str]:
        """What this frame's movement alone says: (why it fires, why it does not),
        both empty for no movement to speak of. ``feed`` still asks for a still zone."""
        bs = self.ball_settings
        if fraction < self.settings.min_fraction:
            return "", ""
        unseen = now - max(self._last_ball_s, self._started_s) >= bs.fallback_after_s
        after_shot = now - self._last_shot_s < bs.fallback_hold_after_shot_s
        if unseen and not after_shot:
            return "motion (no resting ball seen)", ""
        if fraction >= bs.strong_motion_factor * self.settings.min_fraction:
            if now - self._last_shot_s < bs.strong_hold_after_shot_s:
                return "", HELD_AFTER_SHOT
            return "strong motion", ""
        return "", HELD_AFTER_SHOT if unseen else HELD_SMALL

    def feed(self, image: np.ndarray, timestamp_s: float | None = None) -> MotionSample | None:
        image = np.asarray(image)
        sample = self.motion.feed(image, timestamp_s)
        if sample is None:
            return None
        now = self._clock() if timestamp_s is None else timestamp_s
        if self._started_s is None:
            self._started_s = now
        self._frames += 1
        bs = self.ball_settings
        self._note_lighting(image, now)
        lit_steady = now >= self._lighting_until
        zone_still = self._zone_was_still(now)
        self._motion_history.append((now, sample.fraction))
        self._note_grain(now, sample.fraction)
        # Not the motion trigger's own armed flag: its cooldown after a waggle is
        # exactly the dead time this trigger exists to avoid.
        armed = self._frames > self.settings.warmup_frames and now >= self._cooldown_until
        may_fire = armed and zone_still and lit_steady
        quiet = sample.fraction - self.grain < self.settings.min_fraction / 4
        moving = sample.fraction >= bs.motion_share * self.settings.min_fraction

        fired = left_held = False
        reason = ""
        keep = []
        for spot in self._spots:
            if not self._is_established(spot):
                keep.append(spot)
                continue
            verdict = self._watch(spot, image, now, moving, armed)
            if verdict == "fired" and not may_fire:
                self._count_hold(lit_steady)
                verdict, left_held = None, True
            if verdict == "fired":
                fired, reason = True, "ball left"
            elif verdict != "drop":
                keep.append(spot)
        self._spots = keep
        if fired:
            if reason == "ball left":
                # what is still there after a ball left is no ball: a lamp's foot, a tee
                self._fixtures = [spot.where for spot in keep if self._is_established(spot)]
            # the struck ball and anything near it: start over for the next ball
            self._spots = []
        elif self._frames % bs.search_every == 0 and quiet:
            self._search(image, now)
        if self._ball_watched():
            self._last_ball_s = now

        held_by = ""
        if not fired:
            reason, held_by = self._motion_verdict(sample.fraction, now)
            if not held_by and reason:
                if not armed:
                    held_by = HELD_COOLDOWN
                elif not may_fire:
                    self._count_hold(lit_steady)
                    held_by = HELD_MOVING if lit_steady else HELD_LIGHT
                else:
                    fired = True
            if left_held and not fired:  # a soft strike moves too little for the above
                held_by = HELD_MOVING if lit_steady else HELD_LIGHT
        if held_by and self._frames > self.settings.warmup_frames:
            if now - self._last_trigger_s > bs.near_miss_after_trigger_s:
                self._note_near_miss(now, sample.fraction, held_by, image, left_held)
        self._close_near_miss(now, fired)
        if fired:
            self._cooldown_until = now + self.settings.cooldown_s
            self._last_trigger_s = now
            self.last_reason = reason
            if reason == "ball left":
                self._last_shot_s = now
        return MotionSample(
            fraction=sample.fraction,
            threshold=sample.threshold,
            diff_noise=sample.diff_noise,
            armed=armed,
            triggered=fired,
        )
