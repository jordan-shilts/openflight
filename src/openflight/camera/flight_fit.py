"""Launch angles from one swing clip, by fitting the ball's whole flight at once.

The recorder's camera sits in the monitor behind the ball, a few centimetres
above it, looking down the target line. In the dim garage the struck ball is a
faint smudge a few pixels across, too weak to find frame by frame (the
centroid tracker in ``ball_flight.py`` loses it), but a straight-line flight
model can be scored against all the frames together:

* the resting ball is found in the quiet frames at the start of the clip;
* each frame from just before impact onwards becomes a "blob map" of
  (frame - quiet background): the Hessian-determinant strength of small bright
  spots, which is ~0 on lines such as the shaft and the mat edge;
* the radar's ball speed is held fixed and three numbers are searched:
  horizontal launch (HLA), vertical launch (VLA) and the impact time; each
  candidate flight is projected through the camera model and scored by the
  blob maps along it; a coarse grid is refined twice.

Garage, 2026-11-19: on 104 swings the fit followed the ball itself on every
full swing (checked frame by frame against overlays); on synthetic flights it
is within 0.1 deg (HLA) and 0.2 deg (VLA) even with a shaft crossing the path.

Geometry: the camera's pitch comes from the resting ball's row together with
the camera height above the ball and the ball distance, so a monitor that
tilts is followed automatically. VLA errs 1:1 with an error in that pitch,
i.e. with the assumed camera height (1 cm ~ 0.4 deg at 1.55 m). HLA is
relative to the camera's own axis; where the target line lies in that frame is
``camera_aim``'s business. Camera roll leaks vertical motion into HLA (about
roll x tan(VLA)), so a known roll is applied in the projection.

Timing on the Pi 5 (2026-11-24, 20 garage clips): everything but the grid
search needs no ball speed, so ``prepare_launch`` runs as soon as the clip is
saved, while the radar is still reading out (~0.26 s with the clip load);
``finish_launch`` runs once the radar has the speed (~0.18 s).
``measure_launch`` does both in one call.

Chips (garage 2026-12-12): the trigger fires as the club reaches the ball,
but a chip's ball comes out from behind the clubhead 15-40 ms later and climbs
slowly through the rest of the clip, so the standard window and impact search
(cut for full shots) end on their edge. When the standard fit fails on a slow
ball, a second search runs over the whole clip, with impacts up to 50 ms after
the trigger and gravity in the flight (a 0.1 s chip drops ~5 cm, ~15 px). It
replaces the standard verdict only when it is accepted on the same terms.

A slow ball's long track also gives its speed (``finish_launch_without_speed``,
for a strike neither radar read): the picture fixes the ball's climb but not,
on its own, how much of the motion is speed and how much is launch angle; the
way the ball shrinks toward the end of its track (perspective) and drops
(gravity) does. The ball's centre is measured in every frame along the blob
fit's track and a ballistic flight is least-squares fitted to the centres.
Garage clips, Dec 11-12, against the OPS243's clean lines: 16.9 vs 15.4-17.8,
18.5 vs ~16-18, 30.9 vs 29.8, 26.1 vs a strong 24 mph line (the OPS's own
pick, 35.1, was a faint one), 17.6 vs 16-22 (the OPS picked 23.1); the clip
neither radar read, 13.7 mph. A full shot's track is too short to time.
"""

# One fit in one place: the slow search and the track fit share its camera
# model, maps and checks.
# pylint: disable=too-many-lines

from __future__ import annotations

import functools
import json
import math
import threading
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.optimize import least_squares

from openflight.camera.clip_rate import look_count, look_start, one_look
from openflight.camera.flight_search import Screen, best_cell
from openflight.camera.lens import Lens
from openflight.camera.shaft_line import follows_the_shaft
from openflight.camera.spot_track import follow_spots

BALL_DIAMETER_M = 0.04267

# The first frames of a clip, before the swing reaches the ball: the background
# and the resting ball. A clip holds ~36 frames before the trigger.
QUIET_FRAMES = 12
# Flight frames: one before the trigger (it fires about a frame before impact)
# through FLIGHT_WINDOW_S after it, twelve frames at 230 fps; by then a full
# shot has left the top of the view. In time, not frames, so a faster camera
# setting simply fits more frames.
FRAMES_BEFORE_TRIGGER = 1
FLIGHT_WINDOW_S = 0.053
BLOB_SIGMA_PX = 2.5
# Within this distance of the tee the ball still overlaps its resting spot,
# which the background subtraction has removed: those samples don't score.
MIN_TRAVEL_M = 0.04
# One very bright sample (a club glint) must not outvote a whole track.
SAMPLE_CLIP = 40.0
# A sample counts as the ball seen when it stands this far above the noise.
HIT_NOISE_K = 4.0
HIT_NOISE_FLOOR = 0.3

HLA_RANGE_DEG = (-25.0, 25.0)
VLA_RANGE_DEG = (-4.0, 50.0)
IMPACT_RANGE_S = (-0.006, 0.010)  # impact time relative to the trigger frame
COARSE_STEP_DEG = 1.0
COARSE_STEP_S = 0.0005
REFINE_STEPS = ((0.2, 0.0001), (0.05, 0.00003))
REFINE_SPAN = 6

# Accepting a fit: the ball must be seen in enough frames, and the best flight
# must not sit on the edge of the search (the real one is then outside it).
# Garage, 2026-11-19: every fit that followed a real ball had 7+ hits; the two
# that followed something else (shaft glints, a leg) had 6.
MIN_HITS = 7
MIN_MOVING_FRAMES = 6
# A hit must be new (absent this many frames earlier), so a glint that sits
# still is not read as a flight.
FRESH_GAP_FRAMES = 2
# The tee spot must turn dark by this fraction of the ball's contrast once the
# ball has gone; a ball that never left means the clip missed the strike.
BALL_SPOT_RADIUS_PX = 4
BALL_GONE_FRACTION = 0.3
BALL_GONE_FRACTION_EMPTY = 0.5  # the spot's darkening, in ball contrasts, read as empty
# Dropped frames: a step this many times the clip's usual frame interval. One
# frame missing is let through (the fit's times are the sensor's own): the
# stress test dropped the trigger frame from every 2026-12-23 strike, and
# 60 of the 61 accepted fits read the same HLA (to 0.0 deg) with it allowed;
# refused, all 61 lost their direction. Two or more missing are still refused.
MAX_FRAME_STEP_RATIO = 2.5

# Where a resting ball can be, as fractions of the frame (rows, then columns).
REST_SEARCH = (0.50, 0.655, 0.3125, 0.8125)
REST_HINT_RADIUS_PX = 20
REST_PATCH_HALF_PX = 15
REST_DISC_RADIUS_PX = 11
REST_MIN_CONTRAST = 3.0
# Choosing the resting ball among the bright spots (``choose_resting_ball``).
# Round 2026-12-23: unhinted, the brightest spot was the lit end of the lamp
# stand's leg right of the mat (34 of 78 clips); the recorder's departure hint
# (``ball_size``) put 16 clips on the ball's reflection in the floor below it,
# on a clubhead in the quiet frames or on the screen. The struck ball is the
# bright still spot that is gone after impact; of those the brightest (a
# reflection is a fraction of the ball's contrast).
REST_CANDIDATES = 8
# A resting ball stands well above the picture's noise and texture: real balls
# read 136-230 counts (Dec 11-23), the spots a hint 30-90 px off landed on
# 20-60, plain noise 13-19. Below this a spot is not taken for the ball, and
# a hint whose spot is this weak gives way to the whole search.
REST_MIN_BALL_CONTRAST = 25.0
REST_PEAK_SPACING_PX = 8
REST_DIAMETER_RANGE_PX = (6.0, 30.0)
# The spot's frame-to-frame spread over the quiet frames, as a share of its
# contrast: a resting ball sits still, a club or a leg passing does not.
REST_MAX_QUIET_SPREAD = 0.35
# Frames after the trigger from which a struck ball's spot is read as gone
# (2026-12-23: every struck ball's spot went dark at trigger +0..+1).
# ``gone_before`` (the spot a few frames before the trigger) is kept for
# diagnosis only: a chip's clubhead covers the ball before impact (2026-12-19).
REST_GONE_AFTER_FRAMES = 4
REST_THERE_UNTIL_FRAMES = 3
# A shadow or a body darkens the spot's surroundings with it; a struck ball
# uncovers the mat only under itself. The ring (BALL_SPOT_RADIUS_PX * 2..4)
# may darken at most this share of the spot's darkening.
REST_MAX_RING_SHARE = 0.5
# With no spot gone (the ball stayed, or no ball), the brightest spot this
# close to the previous swing's ball wins; else the hint's, else the brightest.
REST_PREVIOUS_RADIUS_PX = 25.0
# Of the spots that left, the one that darkened most can still be no ball: a
# glint on the clubhead at address is brighter than the ball and gone when the
# club moves (Dec 19 16:54 clip 39: a streak 7.7 times as long as it is wide,
# dark from 11 frames before the trigger). So a spot shaped and sized like a
# ball, whose spot emptied when the strike was, is preferred. On the 192 real
# strikes of the 9 saved sessions the ball chosen measured 8.7-14.4 px across,
# at most 2.7 times as long as wide (a tee under it), and its spot went dark
# for good 2 frames before to 10 frames after the trigger.
REST_BALL_DIAMETER_PX = (7.5, 20.0)
REST_BALL_MAX_ELONGATION = 3.5
REST_EMPTIED_FRAMES = (-8, 12)  # from the trigger, as the strike check watches

GRAVITY_MPS2 = 9.81
MPH = 0.44704  # m/s per mph

# The slow-ball search (chips): see the module docstring. The window runs to
# the clip's end (24 frames after the trigger at 230 fps). A slow ball is
# visible for many frames and moves a few pixels each, so the coarse grid is
# twice as coarse as the standard one and refined once more.
SLOW_BALL_MAX_MPH = 50.0
SLOW_FLIGHT_WINDOW_S = 0.105

# The camera's own speed: the ball's centre in each frame along the fitted
# track, once it is clear of its resting spot, and only where it looks like
# the ball (bright enough, about its size, near the track).
SPEED_SEED_MPH = (10.0, 20.0, 35.0)
SPEED_RANGE_MPS = (1.0, 25.0)
SPEED_START_MPS = (4.0, 8.0, 13.0)
SPEED_CLEAR_OF_REST = 1.5  # ball diameters between the centre and its resting spot
CENTROID_MIN_PEAK = 0.4  # of the resting ball's contrast
CENTROID_DIAMETER_RANGE = (0.5, 1.4)  # of the resting ball's
CENTROID_MAX_OFFSET_PX = 4.0
SPEED_MIN_POINTS = 8
# Garage chips fitted to 0.16-0.33 px; a track that is not a ballistic flight
# (a ball lifted by hand, a glint) misses by pixels.
SPEED_MAX_RMS_PX = 0.6
SPEED_MAX_RELATIVE_SIGMA = 0.15
# Checking a radar's speed (``camera_speed_check``) rather than posting the
# camera's own: the track fit over speeds up to 70 m/s, from more seeds, and
# with one centre fewer. On the 9 saved sessions (369 clips) this times 34 balls
# against 27, all real strikes, none of them a non-strike: the 7 more are
# 2026-12-23 #41 (36.7 vs the OPS's 36.4) and #85 (32.7; OPS 33.2 at 10 ksps),
# Dec 11 15:47 #4, #5, #13 (79.8, 65.2, 92.3 vs 79.9, 59.7, 89.0) and Dec 19
# 16:54 #71, #74 (61.8, 71.1, no radar). It never read a slow speed off a fast
# ball: none of 2026-12-23's 53 strikes at 75 mph or more is timed.
CHECK_SPEED_SEED_MPH = (10.0, 20.0, 35.0, 60.0, 100.0)
CHECK_SPEED_RANGE_MPS = (1.0, 70.0)
CHECK_SPEED_START_MPS = (4.0, 8.0, 13.0, 25.0, 45.0)
CHECK_SPEED_MIN_POINTS = 7


# The recovery search, for a clip the standard one could not read (garage round
# 2026-12-19: 15 of 41 shots went out with no direction). Three causes, each
# seen in those clips: a shank leaves wider than the standard +-25 deg; a fast
# ball is gone up to 15 ms before the trigger; and one or two very bright club
# glints outscore the ball. So it looks wider and earlier, and scores each
# frame only for a spot that is new and only up to a cap: a flight seen in many
# frames beats a glint in two.
RECOVERY_FRAMES_BEFORE_TRIGGER = 3
RECOVERY_CAP_THRESHOLDS = 2.0
# Of the frames in which the fitted ball is in the picture, it must be seen in
# this share (on 2026-12-19 a shank read at 69% fitted three unlike directions).
RECOVERY_MIN_SEEN = 0.75
# A fast ball (garage round 2026-12-23: 150-166 mph) is lit only near the mat:
# it is plain for 4-8 frames after it clears the club and then fades as it
# climbs out of the light and shrinks, while the fitted track runs on to the
# top of the picture. Frames after the last one that saw it are not misses of
# a ball that should have been there, so for the share above they are left
# out, but only when the ball's own centres, measured blob by blob in the
# frames that saw it, lie on the fitted track: a glint or a leg that happens
# to cross a track is not a round spot on it frame after frame. (After the
# ball reaches the screen, ~1.5 m on, a dark dent can run on along the track,
# 2026-12-23 #7 +6..+9; it is not the ball and is not used.)
# the spot is centred within this many resting-ball diameters of the track
FADE_CENTRE_RADIUS = 0.8
# the centres are gathered within these distances of the track, refitted after each
FADE_SEARCH_OFFSETS_PX = (4.0, 2.5, 1.5)
FADE_MAX_OFFSET_PX = 1.5
FADE_MAX_RMS_PX = 1.0
FADE_MIN_CENTRES = 4
FADE_MAX_SHIFT_DEG = 1.5
FADE_GAP_FRAMES = 2
RECOVERABLE = ("edge_of_search", "ball_not_seen", "ball_stayed")
# Two looks that came to one of these are not overruled by every frame as one.
NOT_SETTLED_BY_WHOLE = ("looks_disagree", "one_look_only", "ball_stayed", "no_speed")
# The last try: the standard search without downward paths. On 2026-12-19, once
# the ball had moved on the mat, fast shots locked onto something bright at -3
# deg vertical, seen in 0-3 frames. A ball on the ground cannot launch down.
RISING_VLA_RANGE_DEG = (-1.0, 50.0)
# The flight is searched around the trigger (IMPACT_RANGE_S, FLIGHT_WINDOW_S).
# A slow swing fires the motion trigger early on the downswing: on 2026-12-19 a
# 39 mph 7-iron left its spot 7 frames after the trigger, and a stress test
# (every 2026-12-23 strike re-cut 3 frames, 13 ms, earlier) took 41 of
# the 61 accepted fits to the edge of the impact search. When the clip check
# saw the ball's spot start to empty this many frames or more after the
# trigger and the search around the trigger is not accepted, it is made again
# around the frame before the spot emptied. Only then: on a low-tee drive the
# tee and the club keep the spot lit for frames after impact (2026-12-23 #21:
# struck 7 ms after the trigger by an independent fit, spot empty at +6), and a
# search around the emptied spot alone read it 6.8 deg off.
DEPARTURE_SHIFT_FRAMES = 3
# A faster camera's clip is fitted twice, on every other frame (``_both_looks``).
# Two readings of one ball this far apart are not both of the ball.
LOOKS_AGREE_DEG = 3.0
LOOKS_AGREE_SPEED = 0.10
# Every frame of that clip is also fitted as one, when only one look or neither reads
# (``_whole_launch``). It holds twice the frames, so it asks for more of them. Round of
# 2026-12-24 redrawn at 460, swing 61: one look followed the lamp's glint up the shaft
# to 25 deg left and 36 deg too high, where neither the other look nor all the frames did.
WHOLE_CLIP_MIN_HITS = 12


@dataclass(frozen=True)
class CameraGeometry:
    """How the camera sits relative to the resting ball.

    ``height_above_ball_m`` is the lens height above the ball's centre;
    ``ball_distance_m`` the horizontal lens-to-ball distance; ``roll_deg`` the
    image rotation, positive when the scene appears turned clockwise.
    """

    focal_px: float = 535.0
    height_above_ball_m: float = 0.08
    ball_distance_m: float = 1.549
    roll_deg: float = 0.0
    # The measured lens (lens.py); None keeps the ideal pinhole.
    lens: Lens | None = None

    def __post_init__(self) -> None:
        if not (math.isfinite(self.focal_px) and self.focal_px > 0):
            raise ValueError("focal_px must be a positive number")
        if not (math.isfinite(self.ball_distance_m) and self.ball_distance_m > 0):
            raise ValueError("ball_distance_m must be a positive number")
        if not math.isfinite(self.height_above_ball_m):
            raise ValueError("height_above_ball_m must be a number")
        if not math.isfinite(self.roll_deg):
            raise ValueError("roll_deg must be a number")


@dataclass(frozen=True)
class RestingBall:
    """The ball before the swing, in pixels."""

    u: float
    v: float
    diameter_px: float
    contrast: float


@dataclass(frozen=True)
class CameraLaunch:
    """One clip's launch reading. Angles in degrees; ``accepted`` says usable.

    ``hla_axis_deg`` is relative to the camera axis, + to the right as the
    camera sees it. ``impact_ms`` is relative to the trigger frame.
    """

    accepted: bool
    status: str
    hla_axis_deg: float | None = None
    vla_deg: float | None = None
    impact_ms: float | None = None
    hits: int = 0
    moving_frames: int = 0
    score: float = 0.0
    ball_u: float | None = None
    ball_v: float | None = None
    pitch_deg: float | None = None
    ball_lateral_m: float | None = None
    # "standard"; "slow" (the chip search, at the given speed); "recovery" (the
    # wider search, when the standard one failed); "recovery_faded" (the same,
    # accepted on a fast ball that faded, see FADE_*); "rising" (no flight into
    # the ground); "spots" (``follow_unread_launch``); "camera_speed"
    # (``finish_launch_without_speed``, at the camera's own speed)
    method: str = "standard"
    # the camera's own reading of the ball speed, where the track was long
    # enough to time (the slow search and ``finish_launch_without_speed``)
    camera_speed_mph: float | None = None
    camera_speed_sigma_mph: float | None = None
    track_rms_px: float | None = None

    def to_dict(self) -> dict:
        """JSON-ready, angles rounded to what the fit resolves."""
        out = asdict(self)
        for key in ("hla_axis_deg", "vla_deg", "pitch_deg", "track_rms_px"):
            if out[key] is not None:
                out[key] = round(out[key], 2)
        for key in ("impact_ms", "score", "ball_u", "ball_v", "camera_speed_mph"):
            if out[key] is not None:
                out[key] = round(out[key], 1)
        if out["ball_lateral_m"] is not None:
            out["ball_lateral_m"] = round(out["ball_lateral_m"], 3)
        if out["camera_speed_sigma_mph"] is not None:
            out["camera_speed_sigma_mph"] = round(out["camera_speed_sigma_mph"], 2)
        return out


@dataclass(frozen=True, eq=False)
class PreparedClip:
    """A clip's fit inputs that need no ball speed (``prepare_launch``).

    ``status`` is set when the clip cannot be fitted whatever the speed
    ("bad_clip", "clip_too_short", "no_resting_ball"); the fields after it are
    then partly or wholly None. ``focal_px`` is the focal length the flight
    window was cut for.
    """

    frames: np.ndarray
    timestamps_ns: np.ndarray
    trigger_index: int
    focal_px: float
    status: str | None = None
    quiet_mean: np.ndarray | None = None
    ball: RestingBall | None = None
    window: tuple[int, int, int, int] | None = None
    times_s: np.ndarray | None = None
    maps: np.ndarray | None = None
    fresh_maps: np.ndarray | None = None
    hit_threshold: float = 0.0
    frames_dropped: bool = False
    ball_left: bool = False
    # the quiet frames' median, for the slow search's own blob maps
    background: np.ndarray | None = None
    # the same clip prepared around the frame before the ball's spot emptied
    # (``departure_index`` of ``prepare_launch``), searched when this one is not
    # accepted; ``trigger_shift_frames`` after this clip's trigger
    shifted: PreparedClip | None = None
    trigger_shift_frames: int = 0
    # the blob maps made for this clip so far; copies made with ``replace``
    # share them (same frames, same background)
    blob_maps: BlobMaps | None = field(default=None, repr=False)
    # the same swing in the frames between this clip's, from a faster camera
    # (``clip_rate``): fitted on its own, and the two compared (``_both_looks``)
    other_look: PreparedClip | None = None
    # every frame of that faster clip, prepared only when the looks need it
    whole: WholeClip | None = field(default=None, repr=False)
    # how many frames the ball must be seen in
    min_hits: int = MIN_HITS


class WholeClip:  # pylint: disable=too-few-public-methods
    """A faster camera's clip as one, prepared the first time it is asked for.

    ``launches`` keeps what ``_whole_launch`` found, by speed and geometry: a shot that
    ``finish_launch`` could not read is asked again by ``follow_unread_launch``."""

    def __init__(self, prepare):
        self._prepare = prepare
        self._prepared: PreparedClip | None = None
        self.launches: dict[tuple[float, CameraGeometry], CameraLaunch | None] = {}

    def prepared(self) -> PreparedClip:
        """The clip with all its frames, asking for WHOLE_CLIP_MIN_HITS of them."""
        if self._prepared is None:
            self._prepared = self._prepare()
        return self._prepared


class CameraModel:
    """Pinhole camera behind the ball; world X right, Y toward the target, Z up.

    The pitch is set so the resting ball projects where it was seen.
    """

    def __init__(self, geometry: CameraGeometry, width: int, height: int, ball: RestingBall):
        self.f = geometry.focal_px
        self.cx = width / 2.0
        self.cy = height / 2.0
        roll = math.radians(geometry.roll_deg)
        self.cos_roll = math.cos(roll)
        self.sin_roll = math.sin(roll)
        self.lens = geometry.lens
        ball_u, ball_v = ball.u, ball.v
        if self.lens is not None:  # where the ball sits in the ideal camera
            ball_u, ball_v = self.lens.point_to_ideal(ball_u, ball_v)
        # Undo the roll on the seen ball before reading pitch and lateral offset.
        du, dv = self._unroll(ball_u - self.cx, ball_v - self.cy)
        dh = geometry.height_above_ball_m
        dist = geometry.ball_distance_m
        depression = math.atan2(dh, dist)
        self.pitch = math.atan(dv / self.f) - depression
        depth = dist * math.cos(self.pitch) - dh * math.sin(self.pitch)
        self.ball_x = du * depth / self.f
        self.ball_y = dist
        self.ball_z = -dh

    def _unroll(self, du, dv):
        return (
            du * self.cos_roll + dv * self.sin_roll,
            -du * self.sin_roll + dv * self.cos_roll,
        )

    def project(self, x, y, z):
        """Pixel coordinates of world points (arrays broadcast)."""
        c, s = math.cos(self.pitch), math.sin(self.pitch)
        depth = y * c + z * s
        up = -y * s + z * c
        du = self.f * x / depth
        dv = -self.f * up / depth
        u = self.cx + du * self.cos_roll - dv * self.sin_roll
        v = self.cy + du * self.sin_roll + dv * self.cos_roll
        if self.lens is not None:  # the ideal camera's pixel -> the real picture's
            return self.lens.to_real(u, v)
        return u, v

    def ray(self, u, v):
        """The unit line of sight through a pixel, (x, y, z) in the world:
        ``project`` undone, up to the distance."""
        if self.lens is not None:
            u, v = self.lens.to_ideal(u, v)
        du, dv = self._unroll(np.asarray(u) - self.cx, np.asarray(v) - self.cy)
        x, up = du / self.f, -dv / self.f
        c, s = math.cos(self.pitch), math.sin(self.pitch)
        y, z = c - s * up, s + c * up
        length = np.sqrt(x * x + y * y + z * z)
        return x / length, y / length, z / length

    def flight(  # pylint: disable=too-many-arguments
        self, hla, vla, impact_s, times_s, speed_mps, *, gravity: bool = False
    ):
        """Projected ball positions and distance travelled (along the launch
        line) at ``times_s``. ``gravity`` adds the ball's fall; the standard
        fit leaves it out (a full shot falls ~1 cm in its 53 ms window)."""
        flown = np.clip(times_s - impact_s, 0.0, None)
        travel = flown * speed_mps
        x = self.ball_x + travel * np.sin(hla) * np.cos(vla)
        y = self.ball_y + travel * np.cos(hla) * np.cos(vla)
        z = self.ball_z + travel * np.sin(vla)
        if gravity:
            z = z - 0.5 * GRAVITY_MPS2 * flown**2
        u, v = self.project(x, y, z)
        return u, v, travel


def blob_map(image: np.ndarray, sigma: float = BLOB_SIGMA_PX) -> np.ndarray:
    """Bright-blob strength: sqrt of the Hessian determinant where both
    curvatures are negative, scaled by sigma^2. Lines give ~0."""
    smooth = ndimage.gaussian_filter(image.astype(np.float32), sigma, mode="nearest")
    lxx = np.zeros_like(smooth)
    lyy = np.zeros_like(smooth)
    lxy = np.zeros_like(smooth)
    lxx[:, 1:-1] = smooth[:, 2:] - 2 * smooth[:, 1:-1] + smooth[:, :-2]
    lyy[1:-1, :] = smooth[2:, :] - 2 * smooth[1:-1, :] + smooth[:-2, :]
    lxy[1:-1, 1:-1] = (smooth[2:, 2:] - smooth[2:, :-2] - smooth[:-2, 2:] + smooth[:-2, :-2]) / 4
    det = lxx * lyy - lxy**2
    ok = (lxx < 0) & (lyy < 0) & (det > 0)
    return np.where(ok, np.sqrt(np.where(ok, det, 0.0)) * sigma**2, 0.0).astype(np.float32)


def _box_mean(image: np.ndarray, radius: int) -> np.ndarray:
    return ndimage.uniform_filter(image, size=2 * radius + 1, mode="nearest")


def find_resting_ball(
    quiet_mean: np.ndarray, hint: tuple[float, float] | None = None
) -> RestingBall | None:
    """The brightest small spot where a resting ball can be, or None.

    ``hint`` (x, y) narrows the search to near a ball found another way (the
    recorder's departure detector). On a whole clip ``choose_resting_ball``
    is the better pick: the brightest spot need not be the ball.
    """
    height, width = quiet_mean.shape
    r0, r1 = int(REST_SEARCH[0] * height), int(REST_SEARCH[1] * height)
    c0, c1 = int(REST_SEARCH[2] * width), int(REST_SEARCH[3] * width)
    if hint is not None:
        hx, hy = hint
        if not (math.isfinite(hx) and math.isfinite(hy)):
            hint = None
        else:
            r0 = max(int(hy) - REST_HINT_RADIUS_PX, 0)
            r1 = min(int(hy) + REST_HINT_RADIUS_PX + 1, height)
            c0 = max(int(hx) - REST_HINT_RADIUS_PX, 0)
            c1 = min(int(hx) + REST_HINT_RADIUS_PX + 1, width)
    image = quiet_mean.astype(np.float32)
    dog = _box_mean(image, 2) - _box_mean(image, 7)
    window = dog[r0:r1, c0:c1]
    if window.size == 0:
        return None
    y, x = np.unravel_index(int(np.argmax(window)), window.shape)
    return _ball_at(image, int(y) + r0, int(x) + c0)


def _ball_at(image: np.ndarray, y: int, x: int) -> RestingBall | None:
    """The resting ball around the bright pixel (x, y): centroid, size, contrast."""
    half = REST_PATCH_HALF_PX
    if y - half < 0 or x - half < 0:
        return None
    patch = image[y - half : y + half + 1, x - half : x + half + 1]
    if patch.shape != (2 * half + 1, 2 * half + 1):
        return None
    ring = np.concatenate(
        [patch[:3].ravel(), patch[-3:].ravel(), patch[:, :3].ravel(), patch[:, -3:].ravel()]
    )
    signal = patch - float(np.median(ring))
    peak = float(signal.max())
    if peak < REST_MIN_CONTRAST:
        return None
    yy, xx = np.mgrid[-half : half + 1, -half : half + 1]
    near = (yy**2 + xx**2) <= REST_DISC_RADIUS_PX**2
    weights = np.where(near, np.clip(signal, 0, None), 0.0)
    total = float(weights.sum())
    if total <= 0:
        return None
    lit = near & (signal > peak / 2)
    return RestingBall(
        u=float((weights * xx).sum() / total) + x,
        v=float((weights * yy).sum() / total) + y,
        diameter_px=2 * math.sqrt(float(lit.sum()) / math.pi),
        contrast=peak,
    )


def _spot_means(frames: np.ndarray, ball: RestingBall) -> tuple[np.ndarray, np.ndarray] | None:
    """Each frame's mean over the ball's spot (BALL_SPOT_RADIUS_PX) and over a
    ring around it (2..4 times that), or None near the frame's edge."""
    u, v = int(round(ball.u)), int(round(ball.v))
    radius = BALL_SPOT_RADIUS_PX
    outer = 4 * radius
    if not (outer <= v < frames.shape[1] - outer and outer <= u < frames.shape[2] - outer):
        return None
    yy, xx = np.mgrid[-outer : outer + 1, -outer : outer + 1]
    dist2 = yy**2 + xx**2
    disc = dist2 <= radius**2
    ring = (dist2 >= (2 * radius) ** 2) & (dist2 <= outer**2)
    patch = frames[:, v - outer : v + outer + 1, u - outer : u + outer + 1].astype(np.float32)
    return patch[:, disc].mean(axis=1), patch[:, ring].mean(axis=1)


@dataclass(frozen=True)
class RestCandidate:
    """One bright spot considered for the resting ball, and how it behaved."""

    ball: RestingBall
    gone: float  # how far the spot darkened after impact, in ball contrasts
    quiet_spread: float  # its spread over the quiet frames, in ball contrasts
    source: str  # "peak" or "hint"
    gone_before: float = 0.0  # how far it had darkened just before the trigger
    ring_gone: float = 0.0  # how far its surroundings darkened after impact
    elongation: float = 1.0  # its lit core's length over its width
    emptied_at: int | None = None  # frames from the trigger it stayed dark from

    @property
    def departed(self) -> bool:
        """Still before the swing, gone after it, and alone: a struck ball."""
        return (
            self.ball.contrast >= REST_MIN_BALL_CONTRAST
            and self.gone >= BALL_GONE_FRACTION
            and self.quiet_spread <= REST_MAX_QUIET_SPREAD
            and self.ring_gone <= REST_MAX_RING_SHARE * self.gone
        )

    @property
    def ball_like(self) -> bool:
        """Sized and shaped like a ball, and gone when the strike was."""
        lo, hi = REST_BALL_DIAMETER_PX
        return (
            lo <= self.ball.diameter_px <= hi
            and self.elongation <= REST_BALL_MAX_ELONGATION
            and self.emptied_at is not None
            and REST_EMPTIED_FRAMES[0] <= self.emptied_at <= REST_EMPTIED_FRAMES[1]
        )

    @property
    def darkening(self) -> float:
        """How much darker the spot went, in counts: what a struck ball uncovers.
        A reflection or a shadowed lamp leg darkens less than the ball itself."""
        return self.gone * self.ball.contrast


def rest_candidates(
    frames: np.ndarray,
    quiet_mean: np.ndarray,
    trigger_index: int,
    hint: tuple[float, float] | None = None,
) -> list[RestCandidate]:
    """The brightest ball-sized spots where a resting ball can be (and the
    hint's), each with how it behaved through the clip."""
    image = quiet_mean.astype(np.float32)
    height, width = image.shape
    r0, r1 = int(REST_SEARCH[0] * height), int(REST_SEARCH[1] * height)
    c0, c1 = int(REST_SEARCH[2] * width), int(REST_SEARCH[3] * width)
    dog = _box_mean(image, 2) - _box_mean(image, 7)
    window = dog[r0:r1, c0:c1]
    peaks = (window == ndimage.maximum_filter(window, size=2 * REST_PEAK_SPACING_PX + 1)) & (
        window > REST_MIN_CONTRAST / 2
    )
    ys, xs = np.nonzero(peaks)
    order = np.argsort(window[ys, xs])[::-1][:REST_CANDIDATES]
    found: list[tuple[RestingBall, str]] = []
    for k in order:
        ball = _ball_at(image, int(ys[k]) + r0, int(xs[k]) + c0)
        if ball is not None:
            found.append((ball, "peak"))
    if hint is not None:
        hinted = find_resting_ball(quiet_mean, hint=hint)
        if hinted is not None:
            found.append((hinted, "hint"))
    after = min(trigger_index + REST_GONE_AFTER_FRAMES, len(frames) - 1)
    before_hi = trigger_index - REST_THERE_UNTIL_FRAMES + 1
    before_lo = before_hi - 3
    margin = REST_HINT_RADIUS_PX  # a hint may sit just outside the search, no further
    out = []
    for ball, source in found:
        lo, hi = REST_DIAMETER_RANGE_PX
        if not lo <= ball.diameter_px <= hi:
            continue
        if not (r0 - margin <= ball.v < r1 + margin and c0 - margin <= ball.u < c1 + margin):
            continue  # on the screen, a club in the air, the frame's corner
        means = _spot_means(frames, ball)
        if means is None:
            continue
        spot, ring = means
        base = float(np.median(spot[:QUIET_FRAMES]))
        before = spot[max(QUIET_FRAMES, before_lo) : max(QUIET_FRAMES + 1, before_hi)]
        ring_base = float(np.median(ring[:QUIET_FRAMES]))
        out.append(
            RestCandidate(
                ball=ball,
                gone=(base - float(np.median(spot[after:]))) / ball.contrast,
                quiet_spread=float(np.std(spot[:QUIET_FRAMES])) / ball.contrast,
                source=source,
                gone_before=(base - float(np.median(before))) / ball.contrast,
                ring_gone=(ring_base - float(np.median(ring[after:]))) / ball.contrast,
                elongation=_elongation(image, ball),
                emptied_at=_emptied_at(spot, base, ball.contrast, trigger_index),
            )
        )
    return out


def _elongation(image: np.ndarray, ball: RestingBall) -> float:
    """How much longer than wide the spot's lit core (over half its peak) is,
    from its second moments: a ball's is round, a glint or an edge a streak."""
    half = REST_PATCH_HALF_PX
    x, y = int(round(ball.u)), int(round(ball.v))
    patch = image[y - half : y + half + 1, x - half : x + half + 1].astype(np.float64)
    if patch.shape != (2 * half + 1, 2 * half + 1):
        return math.inf
    ring = np.concatenate(
        [patch[:3].ravel(), patch[-3:].ravel(), patch[:, :3].ravel(), patch[:, -3:].ravel()]
    )
    signal = patch - float(np.median(ring))
    ys, xs = np.nonzero(signal > signal.max() / 2)
    if len(xs) < 3:
        return 1.0
    low, high = np.linalg.eigvalsh(np.cov(np.vstack([xs, ys])))
    return math.sqrt(high / max(low, 1e-6))


def _emptied_at(spot: np.ndarray, base: float, contrast: float, trigger_index: int) -> int | None:
    """Frames from the trigger from which the spot stayed under half the ball's
    contrast to the clip's end; None when its last frame is not dark."""
    dark = spot < base - BALL_GONE_FRACTION_EMPTY * contrast
    if not dark[-1]:
        return None
    lit = np.nonzero(~dark)[0]
    return (int(lit[-1]) + 1 if len(lit) else 0) - trigger_index


def choose_resting_ball(
    frames: np.ndarray,
    quiet_mean: np.ndarray,
    trigger_index: int,
    *,
    hint: tuple[float, float] | None = None,
    previous: tuple[float, float] | None = None,
) -> RestingBall | None:
    """The resting ball of a clip: of the spots that sat still in the quiet
    frames and were gone after impact on their own (see REST_CANDIDATES), the
    one that darkened most, preferring one sized and shaped like a ball whose
    spot emptied when the strike was (``RestCandidate.ball_like``), and of
    those one within REST_PREVIOUS_RADIUS_PX of ``previous``. A spot that stays (a lamp stand, an empty tee, the
    mat's edge) loses to it however bright; a teed ball leaves its tee behind
    but its own spot goes dark.

    With no spot gone (a waggle, a missed strike, no ball), the brightest spot
    within REST_PREVIOUS_RADIUS_PX of ``previous`` (the last accepted swing's
    ball), else the hint's, else the brightest, as ``find_resting_ball`` would;
    a spot under REST_MIN_BALL_CONTRAST is passed over (a hint off the ball
    finds only noise within REST_HINT_RADIUS_PX).
    """
    if hint is not None and not (math.isfinite(hint[0]) and math.isfinite(hint[1])):
        hint = None
    candidates = rest_candidates(frames, quiet_mean, trigger_index, hint)
    departed = [c for c in candidates if c.departed]
    if departed:
        ball_like = [c for c in departed if c.ball_like]
        if previous is not None:
            # a lamp's spot covered at impact can darken more than the ball: where
            # the last swing's ball lay, a ball that left is this swing's
            ball_like = [
                c
                for c in ball_like
                if math.hypot(c.ball.u - previous[0], c.ball.v - previous[1])
                <= REST_PREVIOUS_RADIUS_PX
            ] or ball_like
        return max(ball_like or departed, key=lambda c: c.darkening).ball
    if previous is not None:
        near = [
            c
            for c in candidates
            if math.hypot(c.ball.u - previous[0], c.ball.v - previous[1]) <= REST_PREVIOUS_RADIUS_PX
        ]
        if near:  # the ball moves a little between swings: the brightest spot there
            best = max(near, key=lambda c: c.ball.contrast)
            if best.ball.contrast >= REST_MIN_BALL_CONTRAST:
                return best.ball
    if hint is not None:
        hinted = find_resting_ball(quiet_mean, hint=hint)
        if hinted is not None and hinted.contrast >= REST_MIN_BALL_CONTRAST:
            return hinted
    return find_resting_ball(quiet_mean)


def _sample(maps: np.ndarray, frame_idx: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Bilinear samples of maps[k] at (u, v); outside the maps -> 0.

    Gathers through one flat index per corner (cheaper than three-index
    fancy indexing; the same values)."""
    _count, height, width = maps.shape
    flat = maps.reshape(-1)
    inside = (u >= 0) & (u < width - 1) & (v >= 0) & (v < height - 1)
    u = np.clip(u, 0, width - 1.001)
    v = np.clip(v, 0, height - 1.001)
    u0 = np.floor(u).astype(np.intp)
    v0 = np.floor(v).astype(np.intp)
    fu = u - u0
    fv = v - v0
    index = (frame_idx * height + v0) * width + u0
    value = (
        flat[index] * (1 - fu) * (1 - fv)
        + flat[index + 1] * fu * (1 - fv)
        + flat[index + width] * (1 - fu) * fv
        + flat[index + width + 1] * fu * fv
    )
    return np.where(inside, value, 0.0)


def _grid(low: float, high: float, step: float) -> np.ndarray:
    return np.arange(low, high + step / 2, step)


@dataclass(frozen=True)
class FlightSearch:
    """Where ``fit_flight`` looks: angle and impact ranges, grid steps, and
    whether the flight falls under gravity."""

    hla_range_deg: tuple[float, float] = HLA_RANGE_DEG
    vla_range_deg: tuple[float, float] = VLA_RANGE_DEG
    impact_range_s: tuple[float, float] = IMPACT_RANGE_S
    coarse_step_deg: float = COARSE_STEP_DEG
    coarse_step_s: float = COARSE_STEP_S
    refine_steps: tuple[tuple[float, float], ...] = REFINE_STEPS
    gravity: bool = False


STANDARD_SEARCH = FlightSearch()
# Chips: struck up to 50 ms after the trigger (garage 2026-12-12: 14-40 ms),
# launched up to 75 deg (a flop).
SLOW_SEARCH = FlightSearch(
    vla_range_deg=(-4.0, 75.0),
    impact_range_s=(-0.006, 0.050),
    coarse_step_deg=2.0,
    coarse_step_s=0.001,
    refine_steps=((0.5, 0.00025), *REFINE_STEPS),
    gravity=True,
)


RECOVERY_SEARCH = FlightSearch(
    hla_range_deg=(-60.0, 60.0),
    vla_range_deg=(-4.0, 60.0),
    impact_range_s=(-0.015, 0.012),
    coarse_step_s=0.001,
    refine_steps=((0.3, 0.0002), *REFINE_STEPS),
)


RISING_SEARCH = FlightSearch(vla_range_deg=RISING_VLA_RANGE_DEG)


def fit_flight(  # pylint: disable=too-many-arguments
    maps: np.ndarray,
    times_s: np.ndarray,
    camera: CameraModel,
    speed_mps: float,
    *,
    origin: tuple[int, int] = (0, 0),
    search: FlightSearch = STANDARD_SEARCH,
) -> tuple[tuple[float, float, float], float, bool]:
    """Best (hla, vla, impact) in radians/seconds, its score, and whether it
    sits on the edge of the coarse search. ``origin`` is the (row, col) of the
    maps' top-left pixel in the full frame. Every grid cell is judged by
    ``score``; ``flight_search`` only skips cells that cannot be the best."""
    frame_idx = np.arange(len(times_s))
    row0, col0 = origin

    def score(hla, vla, impact):
        u, v, travel = camera.flight(
            hla[..., None],
            vla[..., None],
            impact[..., None],
            times_s,
            speed_mps,
            gravity=search.gravity,
        )
        value = _sample(maps, frame_idx, u - col0, v - row0)
        value = np.where(travel > MIN_TRAVEL_M, np.clip(value, 0.0, SAMPLE_CLIP), 0.0)
        return value.sum(-1)

    hla_grid = np.radians(_grid(*search.hla_range_deg, search.coarse_step_deg))
    vla_grid = np.radians(_grid(*search.vla_range_deg, search.coarse_step_deg))
    impact_grid = _grid(*search.impact_range_s, search.coarse_step_s)
    grids = (hla_grid, vla_grid, impact_grid)
    screen = Screen(
        maps,
        times_s,
        camera,
        speed_mps,
        origin=origin,
        gravity_mps2=GRAVITY_MPS2 if search.gravity else 0.0,
        min_travel_m=MIN_TRAVEL_M,
        sample_clip=SAMPLE_CLIP,
    )
    best_index, best_score = best_cell(screen, score, grids)
    on_edge = any(i in (0, len(g) - 1) for i, g in zip(best_index, grids))
    best = tuple(float(g[i]) for i, g in zip(best_index, grids))
    for step_deg, step_s in search.refine_steps:
        offsets = np.arange(-REFINE_SPAN, REFINE_SPAN + 1)
        grids = (
            best[0] + np.radians(offsets * step_deg),
            best[1] + np.radians(offsets * step_deg),
            best[2] + offsets * step_s,
        )
        index, value = best_cell(screen, score, grids)
        if value >= best_score:
            best = tuple(float(g[i]) for i, g in zip(index, grids))
            best_score = value
    return best, best_score, on_edge


def _flight_window(
    ball: RestingBall, width: int, height: int, focal_px: float
) -> tuple[int, int, int, int]:
    """Rows/cols the flight can reach in the fitted frames: above the ball and
    either side of it. Cropping the maps keeps the fit fast on a Pi."""
    side = int(0.30 * focal_px)  # ~ +-25 deg of HLA at the far end of the window
    return (
        0,
        min(int(ball.v + 3 * REST_PATCH_HALF_PX), height),
        max(int(ball.u) - side, 0),
        min(int(ball.u) + side, width),
    )


class BlobMaps:
    """One clip's blob maps, each made once.

    A swing can be searched several times (at each radar's speed, slow,
    standard and recovery searches), and each search used to make its maps
    again, half of a search's time. Kept by window and frame. The lock is held
    while a map is made, so a search that needs one being made ahead
    (``warm_launch``) waits for it instead of making it twice.
    """

    def __init__(self, frames: np.ndarray, background: np.ndarray):
        self._frames = frames
        self._background = background
        self._made: dict[tuple, np.ndarray] = {}
        self._lock = threading.Lock()

    def _get(self, kind: str, window: tuple[int, int, int, int], index: int) -> np.ndarray:
        key = (kind, window, index)
        with self._lock:
            made = self._made.get(key)
            if made is None:
                r0, r1, c0, c1 = window
                before = (
                    self._background[r0:r1, c0:c1]
                    if kind == "moved"
                    else self._frames[index - FRESH_GAP_FRAMES, r0:r1, c0:c1]
                )
                made = blob_map(self._frames[index, r0:r1, c0:c1].astype(np.float32) - before)
                self._made[key] = made
            return made

    def moved(self, window, indices) -> np.ndarray:
        """Each frame minus the background."""
        return np.stack([self._get("moved", window, int(i)) for i in indices])

    def fresh(self, window, indices) -> np.ndarray:
        """Each frame minus the one ``FRESH_GAP_FRAMES`` before it."""
        return np.stack([self._get("fresh", window, int(i)) for i in indices])

    def hit_threshold(self, window) -> float:
        """The noise threshold a hit must clear."""
        quiet = self._get("moved", window, 1)
        return HIT_NOISE_K * max(float(np.std(quiet)), HIT_NOISE_FLOOR)


@dataclass(frozen=True, eq=False)
class FlightFrames:
    """The frames one search scores: their blob maps (from the background, and
    "fresh" ones from a frame shortly before), times and clip indices."""

    indices: np.ndarray
    times_s: np.ndarray
    maps: np.ndarray
    fresh_maps: np.ndarray


def _flight_frames(
    prepared: PreparedClip, window_s: float, *, before_trigger: int = FRAMES_BEFORE_TRIGGER
) -> FlightFrames:
    """Blob maps from ``before_trigger`` frames before the trigger through
    ``window_s`` after it."""
    frames, stamps, trigger = prepared.frames, prepared.timestamps_ns, prepared.trigger_index
    first = trigger - before_trigger
    last = _window_end(stamps, trigger, window_s, len(frames))
    indices = np.arange(first, last + 1)
    blobs = prepared.blob_maps or BlobMaps(frames, prepared.background)
    times = (stamps[indices].astype(np.int64) - int(stamps[trigger])) / 1e9
    return FlightFrames(
        indices=indices,
        times_s=times,
        maps=blobs.moved(prepared.window, indices),
        fresh_maps=blobs.fresh(prepared.window, indices),
    )


def _standard_frames(prepared: PreparedClip) -> FlightFrames:
    first = prepared.trigger_index - FRAMES_BEFORE_TRIGGER
    return FlightFrames(
        indices=np.arange(first, first + len(prepared.times_s)),
        times_s=prepared.times_s,
        maps=prepared.maps,
        fresh_maps=prepared.fresh_maps,
    )


def _window_end(stamps: np.ndarray, trigger: int, window_s: float, count: int) -> int:
    """The last frame within ``window_s`` after the trigger (at least the trigger's)."""
    after = (stamps.astype(np.int64) - int(stamps[trigger])) / 1e9
    last = int(np.searchsorted(after, window_s, side="right")) - 1
    return min(max(last, trigger), count - 1)


def _count_hits(prepared: PreparedClip, flight: FlightFrames, track) -> tuple[int, int]:
    """Frames that saw the ball where the fitted flight puts it, and frames in
    which the fitted ball had left the tee.

    A hit is a bright spot on the fitted position that is also new, i.e. was
    not there ``FRESH_GAP_FRAMES`` earlier, so a glint that sits still (a
    clubhead resting behind the ball) does not count.
    """
    r0, _r1, c0, _c1 = prepared.window
    u, v, travel = track
    threshold = prepared.hit_threshold
    frame_idx = np.arange(len(flight.maps))
    seen = _sample(flight.maps, frame_idx, u - c0, v - r0) > threshold
    fresh = _sample(flight.fresh_maps, frame_idx, u - c0, v - r0) > threshold
    moving = travel > MIN_TRAVEL_M
    return int((seen & fresh & moving).sum()), int(moving.sum())


def _ball_left(
    frames: np.ndarray, quiet_mean: np.ndarray, ball: RestingBall, frame_index: int
) -> bool:
    """Whether the tee spot is dark (ball gone) in this frame and at the clip's end.

    A struck ball uncovers the mat within a frame or two and the spot stays
    dark. Garage, 2026-11-19: on every clip the fit followed a ball, the spot
    read -0.45..-0.9 of the ball's contrast; on the waggle and address clips
    that fitted a still clubhead instead it read +0.1..+0.2.
    """
    u, v = int(round(ball.u)), int(round(ball.v))
    radius = BALL_SPOT_RADIUS_PX
    yy, xx = np.mgrid[-radius : radius + 1, -radius : radius + 1]
    disc = yy**2 + xx**2 <= radius**2
    if not (radius <= v < frames.shape[1] - radius and radius <= u < frames.shape[2] - radius):
        return False
    base = quiet_mean[v - radius : v + radius + 1, u - radius : u + radius + 1]
    for k in (frame_index, len(frames) - 1):
        spot = (
            frames[k, v - radius : v + radius + 1, u - radius : u + radius + 1].astype(np.float32)
            - base
        )
        if float(spot[disc].mean()) > -BALL_GONE_FRACTION * ball.contrast:
            return False
    return True


def _frame_gap(timestamps_ns: np.ndarray, first: int, last: int) -> bool:
    """Whether frames were dropped between ``first`` and ``last``: the fit's
    times would be right but the ball can jump past the blob maps."""
    steps = np.diff(timestamps_ns.astype(np.int64))
    if len(steps) == 0:
        return True
    nominal = float(np.median(steps))
    return bool(np.any(steps[first:last] > MAX_FRAME_STEP_RATIO * nominal))


def measure_launch(
    frames: np.ndarray,
    timestamps_ns: np.ndarray,
    trigger_index: int,
    ball_speed_mps: float,
    geometry: CameraGeometry,
    *,
    ball_hint: tuple[float, float] | None = None,
) -> CameraLaunch:
    """Fit the ball's flight in one clip. Never raises on bad clips: the
    reason is in ``status``. The same as ``finish_launch(prepare_launch(...))``."""
    if not (math.isfinite(ball_speed_mps) and ball_speed_mps > 0):
        return CameraLaunch(accepted=False, status="no_speed")
    prepared = prepare_launch(
        frames, timestamps_ns, trigger_index, focal_px=geometry.focal_px, ball_hint=ball_hint
    )
    return finish_launch(prepared, ball_speed_mps, geometry)


def prepare_launch(
    frames: np.ndarray,
    timestamps_ns: np.ndarray,
    trigger_index: int,
    *,
    focal_px: float,
    ball_hint: tuple[float, float] | None = None,
    previous_ball: tuple[float, float] | None = None,
    departure_index: int | None = None,
) -> PreparedClip:
    """Everything of the fit that needs no ball speed: the background, the
    resting ball, the blob maps and the checks that don't depend on the
    flight. Never raises on bad clips: the reason is in ``status``.

    ``ball_hint`` (the recorder's departure detector) and ``previous_ball``
    (the last swing's resting ball) help ``choose_resting_ball``.
    ``departure_index``, the frame the clip check saw the ball's spot empty
    in: DEPARTURE_SHIFT_FRAMES or more after the trigger, the search is made
    around the frame before it too (``PreparedClip.shifted``).

    A clip from a faster camera is prepared as two at the rate the rules were tuned
    at (``PreparedClip.other_look``)."""
    looks = look_count(timestamps_ns) if len(frames) == len(timestamps_ns) else 1
    prepared = None
    for look in reversed(range(min(looks, 2))):
        departure = departure_index
        if departure is not None:  # the look's first frame at or after it
            departure = -(-(departure - look_start(trigger_index, looks, look)) // looks)
        one = _prepare_look(
            *one_look(frames, timestamps_ns, trigger_index, looks, look),
            focal_px,
            ball_hint,
            previous_ball,
            departure,
        )
        prepared = one if prepared is None else replace(one, other_look=prepared)
    if looks == 1:
        return prepared

    def every_frame() -> PreparedClip:
        return _prepare_look(
            frames,
            timestamps_ns,
            trigger_index,
            focal_px,
            ball_hint,
            previous_ball,
            departure_index,
            min_hits=WHOLE_CLIP_MIN_HITS,
        )

    return replace(prepared, whole=WholeClip(every_frame))


def _prepare_look(  # pylint: disable=too-many-arguments
    frames,
    timestamps_ns,
    trigger_index,
    focal_px,
    ball_hint,
    previous_ball,
    departure_index,
    *,
    min_hits: int = MIN_HITS,
) -> PreparedClip:
    """``prepare_launch`` on one run of frames, as it is."""
    prepared = replace(
        _prepare_launch(frames, timestamps_ns, trigger_index, focal_px, ball_hint, previous_ball),
        min_hits=min_hits,
    )
    if (
        departure_index is None
        or departure_index - trigger_index < DEPARTURE_SHIFT_FRAMES
        or departure_index - 1 >= len(frames)
        or prepared.status is not None
    ):
        return prepared
    shift = departure_index - 1 - trigger_index
    shifted = _prepare_launch(
        frames, timestamps_ns, trigger_index + shift, focal_px, ball_hint, previous_ball
    )
    shifted = replace(shifted, trigger_shift_frames=shift, min_hits=min_hits)
    return replace(prepared, shifted=shifted)


def _prepare_launch(  # pylint: disable=too-many-arguments
    frames, timestamps_ns, trigger_index, focal_px, ball_hint, previous_ball
) -> PreparedClip:
    clip = {
        "frames": frames,
        "timestamps_ns": timestamps_ns,
        "trigger_index": trigger_index,
        "focal_px": focal_px,
    }
    if frames.ndim != 3 or len(frames) != len(timestamps_ns):
        return PreparedClip(**clip, status="bad_clip")
    first = trigger_index - FRAMES_BEFORE_TRIGGER
    last = _window_end(timestamps_ns, trigger_index, FLIGHT_WINDOW_S, len(frames))
    quiet = frames[:QUIET_FRAMES].astype(np.float32)
    quiet_mean = quiet.mean(axis=0)
    if first < QUIET_FRAMES or last - first < MIN_MOVING_FRAMES:
        return PreparedClip(**clip, status="clip_too_short", quiet_mean=quiet_mean)
    background = np.median(quiet, axis=0)
    ball = choose_resting_ball(
        frames, quiet_mean, trigger_index, hint=ball_hint, previous=previous_ball
    )
    if ball is None:
        return PreparedClip(**clip, status="no_resting_ball", quiet_mean=quiet_mean)
    _count, height, width = frames.shape
    window = _flight_window(ball, width, height, focal_px)
    indices = np.arange(first, last + 1)
    blobs = BlobMaps(frames, background)
    return PreparedClip(
        **clip,
        quiet_mean=quiet_mean,
        ball=ball,
        window=window,
        times_s=(timestamps_ns[indices].astype(np.int64) - int(timestamps_ns[trigger_index])) / 1e9,
        maps=blobs.moved(window, indices),
        fresh_maps=blobs.fresh(window, indices),
        hit_threshold=blobs.hit_threshold(window),
        frames_dropped=_frame_gap(timestamps_ns, first, last),
        ball_left=_ball_left(frames, quiet_mean, ball, last),
        background=background,
        blob_maps=blobs,
    )


def warm_launch(prepared: PreparedClip) -> None:
    """Make the blob maps the slow and recovery searches would need, ahead of
    the ball speed. Changes no result: a search makes what is missing."""
    if prepared.other_look is not None:
        warm_launch(prepared.other_look)
    for clip in (prepared, prepared.shifted):
        if clip is None or clip.status is not None or clip.frames_dropped:
            continue
        _flight_frames(clip, SLOW_FLIGHT_WINDOW_S)
        recovery = _recovery_clip(clip)
        if recovery is not None:
            _recovery_frames(recovery)


def _check_prepared(prepared: PreparedClip, geometry: CameraGeometry) -> str | None:
    """Why a prepared clip cannot be fitted, or None. Raises ValueError when it
    was prepared for another focal length (its flight window would be wrong)."""
    if prepared.status is not None:
        return prepared.status
    if prepared.focal_px != geometry.focal_px:
        raise ValueError(
            f"clip prepared for focal {prepared.focal_px} px, geometry has {geometry.focal_px}"
        )
    return None


def _camera_for(prepared: PreparedClip, geometry: CameraGeometry) -> CameraModel:
    _count, height, width = prepared.frames.shape
    return CameraModel(geometry, width, height, prepared.ball)


def _verdict(prepared: PreparedClip, on_edge: bool, hits: int, moving_frames: int) -> str:
    """The fit's status: "ok", or the first reason it is not to be trusted."""
    if prepared.frames_dropped:
        return "frames_dropped"
    if on_edge:
        return "edge_of_search"
    if moving_frames < MIN_MOVING_FRAMES:
        return "too_few_frames"
    if not prepared.ball_left:
        return "ball_stayed"
    if hits < prepared.min_hits:
        return "ball_not_seen"
    return "ok"


def _search_launch(
    prepared: PreparedClip,
    camera: CameraModel,
    flight: FlightFrames,
    speed_mps: float,
    search: FlightSearch,
) -> tuple[CameraLaunch, tuple[float, float, float]]:
    """One flight search at ``speed_mps``, judged; and its (hla, vla, impact)."""
    r0, _r1, c0, _c1 = prepared.window
    (hla, vla, impact), score, on_edge = fit_flight(
        flight.maps, flight.times_s, camera, speed_mps, origin=(r0, c0), search=search
    )
    track = camera.flight(
        np.array(hla),
        np.array(vla),
        np.array(impact),
        flight.times_s,
        speed_mps,
        gravity=search.gravity,
    )
    hits, moving_frames = _count_hits(prepared, flight, track)
    status = _verdict(prepared, on_edge, hits, moving_frames)
    launch = CameraLaunch(
        accepted=status == "ok",
        status=status,
        hla_axis_deg=math.degrees(hla),
        vla_deg=math.degrees(vla),
        impact_ms=impact * 1000.0,
        hits=hits,
        moving_frames=moving_frames,
        score=score,
        ball_u=prepared.ball.u,
        ball_v=prepared.ball.v,
        pitch_deg=math.degrees(camera.pitch),
        ball_lateral_m=camera.ball_x,
        method="slow" if search is SLOW_SEARCH else "standard",
    )
    return launch, (hla, vla, impact)


def _apart_deg(one: CameraLaunch, other: CameraLaunch) -> float:
    """How far apart two launches are, in direction or height, whichever is more."""
    return max(abs(one.hla_axis_deg - other.hla_axis_deg), abs(one.vla_deg - other.vla_deg))


def _whole_launch(
    prepared: PreparedClip, ball_speed_mps: float, geometry: CameraGeometry
) -> CameraLaunch | None:
    """The flight through every frame of a faster camera's clip, found as a look's is and
    never the club's shaft, whichever search found it; None when there is none."""
    found = prepared.whole.launches
    key = (ball_speed_mps, geometry)
    if key not in found:
        whole = prepared.whole.prepared()
        launch = _finish_look(whole, ball_speed_mps, geometry, any_shaft=True)
        if not launch.accepted:
            chip = ball_speed_mps <= SLOW_BALL_MAX_MPH * MPH
            launch = None if chip else _follow_look(whole, ball_speed_mps, geometry)
        found[key] = launch
    return found[key]


def _both_looks(prepared: PreparedClip, fit, whole=None) -> CameraLaunch | None:
    """``fit`` (a prepared clip to its launch) on both looks at a faster camera's clip.

    Both read: their mean, or neither when they differ by more than LOOKS_AGREE_DEG
    or LOOKS_AGREE_SPEED ("looks_disagree"). One read: that one, but with ``whole`` (gives
    the launch through every frame, or None) only when the two agree, else
    "one_look_only". Impact stays timed from the clip's own trigger."""

    def alone(launch: CameraLaunch) -> CameraLaunch:
        if whole is None:
            return launch
        every = whole()
        if every is not None and _apart_deg(launch, every) <= LOOKS_AGREE_DEG:
            return launch
        return replace(launch, accepted=False, status="one_look_only")

    one = fit(prepared)
    if prepared.other_look is None:
        return one
    other = fit(prepared.other_look)
    if other is None or not other.accepted:
        if one is not None and one.accepted:
            return alone(one)
        if one is None or other is None:
            return one or other
        # "the ball stayed" doubts the strike itself: only when both looks say it
        return other if one.status == "ball_stayed" else one
    other = _retimed(prepared, prepared.other_look, other)
    if one is None or not one.accepted:
        return alone(other)
    speeds = [x.camera_speed_mph for x in (one, other) if x.camera_speed_mph is not None]
    differ = len(speeds) == 2 and max(speeds) > (1.0 + LOOKS_AGREE_SPEED) * min(speeds)
    if _apart_deg(one, other) > LOOKS_AGREE_DEG or (differ and one.method == "camera_speed"):
        return replace(one, accepted=False, status="looks_disagree")
    return replace(
        one,
        hla_axis_deg=(one.hla_axis_deg + other.hla_axis_deg) / 2.0,
        vla_deg=(one.vla_deg + other.vla_deg) / 2.0,
        impact_ms=(one.impact_ms + other.impact_ms) / 2.0,
        camera_speed_mph=sum(speeds) / len(speeds) if speeds else None,
        camera_speed_sigma_mph=(
            one.camera_speed_sigma_mph
            if one.camera_speed_mph is not None
            else other.camera_speed_sigma_mph
        ),
    )


def _denied_by_a_look(prepared: PreparedClip, every: CameraLaunch, fit) -> bool:
    """Whether ``fit`` reads another flight in one of the looks than ``every``, the one
    through every frame. Which of them is the ball's is then not known."""
    reads = (fit(look) for look in (prepared, prepared.other_look))
    return any(
        read is not None and read.accepted and _apart_deg(read, every) > LOOKS_AGREE_DEG
        for read in reads
    )


def finish_launch(
    prepared: PreparedClip, ball_speed_mps: float, geometry: CameraGeometry
) -> CameraLaunch:
    """The flight search on a prepared clip, once the radar has the ball speed
    (``_finish_look``); on a faster camera's clip, on both looks at it, and on every
    frame as one when the looks do not settle it.

    When neither look reads, a flight through every frame is taken, but not one followed
    spot by spot (``follow_unread_launch``), nor over looks that both saw the ball stay, nor
    when the spots followed in one look say otherwise."""

    def fit(look: PreparedClip) -> CameraLaunch:
        return _finish_look(look, ball_speed_mps, geometry)

    if prepared.whole is None:
        return _both_looks(prepared, fit)

    def whole() -> CameraLaunch | None:
        return _whole_launch(prepared, ball_speed_mps, geometry)

    launch = _both_looks(prepared, fit, whole)
    if launch.accepted or launch.status in NOT_SETTLED_BY_WHOLE:
        return launch
    every = whole()
    if every is None or every.method == "spots":
        return launch
    if _denied_by_a_look(
        prepared, every, lambda look: _follow_look(look, ball_speed_mps, geometry)
    ):
        return launch
    return every


def _finish_look(
    prepared: PreparedClip,
    ball_speed_mps: float,
    geometry: CameraGeometry,
    *,
    any_shaft: bool = False,
) -> CameraLaunch:
    """The flight search on a prepared clip, once the radar has the ball speed
    (``_finish_launch``); when it is not accepted and the clip was also prepared
    around the ball's departure (``PreparedClip.shifted``), the search there.
    Impact times stay from the clip's own trigger."""
    launch = _unless_the_shaft(prepared, ball_speed_mps, geometry, any_shaft=any_shaft)
    if launch.accepted or prepared.shifted is None:
        return launch
    shifted = _unless_the_shaft(prepared.shifted, ball_speed_mps, geometry, any_shaft=any_shaft)
    return _from_own_trigger(prepared, shifted) if shifted.accepted else launch


def _unless_the_shaft(
    prepared: PreparedClip, speed_mps: float, geometry: CameraGeometry, *, any_shaft: bool = False
) -> CameraLaunch:
    """``_finish_launch``, refused ("follows_the_shaft") when the flight the wider second
    search found runs up the club's shaft (``shaft_line``). That search takes weaker
    evidence. The standard one is left alone: it has never followed a shaft, and a ball it
    read right can fly in front of one (2026-12-11 #24). So is a chip's own: its
    club is slow and stays behind the ball. ``any_shaft`` refuses it from every search:
    on a faster clip's every frame the standard one has followed a shaft."""
    launch = _finish_launch(prepared, speed_mps, geometry)
    if not launch.accepted:
        return launch
    if not any_shaft and launch.method not in ("recovery", "recovery_faded"):
        return launch
    flight = (
        math.radians(launch.hla_axis_deg),
        math.radians(launch.vla_deg),
        launch.impact_ms / 1000.0,
    )
    if not follows_the_shaft(
        prepared.frames,
        prepared.timestamps_ns,
        prepared.trigger_index,
        prepared.ball,
        _camera_for(prepared, geometry),
        speed_mps,
        flight,
    ):
        return launch
    return CameraLaunch(
        accepted=False,
        status="follows_the_shaft",
        ball_u=launch.ball_u,
        ball_v=launch.ball_v,
        pitch_deg=launch.pitch_deg,
        ball_lateral_m=launch.ball_lateral_m,
        method=launch.method,
    )


def follow_unread_launch(
    prepared: PreparedClip, ball_speed_mps: float, geometry: CameraGeometry
) -> CameraLaunch | None:
    """The ball followed spot by spot (``spot_track``) on a full shot that
    ``finish_launch`` could not read; None unless accepted. For a known hit with
    no direction from any sensor: it is no proof of a strike, and callers must
    not let it replace or retime anything already measured."""
    if not (math.isfinite(ball_speed_mps) and ball_speed_mps > SLOW_BALL_MAX_MPH * MPH):
        return None

    def fit(look: PreparedClip) -> CameraLaunch | None:
        return _follow_look(look, ball_speed_mps, geometry)

    if prepared.whole is None:
        return fit(prepared)

    def every_frame() -> CameraLaunch | None:
        """The flight through every frame, unless a look's own search read another."""
        every = _whole_launch(prepared, ball_speed_mps, geometry)
        if every is None or _denied_by_a_look(
            prepared, every, lambda look: _finish_look(look, ball_speed_mps, geometry)
        ):
            return None
        return every

    whole = functools.cache(every_frame)
    spots = _both_looks(prepared, fit, whole)
    if spots is None:  # neither look has one
        return whole()
    return spots if spots.accepted else None


def _follow_look(
    prepared: PreparedClip, ball_speed_mps: float, geometry: CameraGeometry
) -> CameraLaunch | None:
    if _check_prepared(prepared, geometry) is not None:
        return None
    spots = _spot_launch(prepared, ball_speed_mps, geometry)
    if spots is None and prepared.shifted is not None:
        spots = _spot_launch(prepared.shifted, ball_speed_mps, geometry)
        spots = None if spots is None else _from_own_trigger(prepared, spots)
    return spots


def _from_own_trigger(prepared: PreparedClip, shifted: CameraLaunch) -> CameraLaunch:
    """A launch of ``prepared.shifted``, timed from the clip's own trigger."""
    return _retimed(prepared, prepared.shifted, shifted)


def _retimed(prepared: PreparedClip, other: PreparedClip, launch: CameraLaunch) -> CameraLaunch:
    """``other``'s launch, timed from ``prepared``'s trigger."""
    if launch.impact_ms is None:
        return launch
    moved = int(other.timestamps_ns[other.trigger_index]) - int(
        prepared.timestamps_ns[prepared.trigger_index]
    )
    return replace(launch, impact_ms=launch.impact_ms + moved / 1e6)


def _spot_launch(
    prepared: PreparedClip, speed_mps: float, geometry: CameraGeometry
) -> CameraLaunch | None:
    """``spot_track`` on one prepared clip; None unless it is accepted."""
    if not prepared.ball_left or prepared.frames_dropped:
        return None
    ball, camera = prepared.ball, _camera_for(prepared, geometry)
    track = follow_spots(
        prepared.frames, prepared.timestamps_ns, prepared.trigger_index, ball, camera, speed_mps
    )
    if track is None or not track.accepted:
        return None
    return CameraLaunch(
        accepted=True,
        status="ok",
        hla_axis_deg=track.hla_deg,
        vla_deg=track.vla_deg,
        impact_ms=track.impact_s * 1000.0,
        hits=track.hits,
        moving_frames=track.moving_frames,
        score=track.merit,
        ball_u=ball.u,
        ball_v=ball.v,
        pitch_deg=math.degrees(camera.pitch),
        ball_lateral_m=camera.ball_x,
        method="spots",
        camera_speed_mph=track.speed_ratio * speed_mps / MPH,
        camera_speed_sigma_mph=track.speed_sigma * speed_mps / MPH,
        track_rms_px=track.rms_px,
    )


def _finish_launch(
    prepared: PreparedClip, ball_speed_mps: float, geometry: CameraGeometry
) -> CameraLaunch:
    """The flight search on a prepared clip, once the radar has the ball speed.

    A slow ball (a chip, up to SLOW_BALL_MAX_MPH) gets the slow search first
    (``_slow_launch``); the standard search runs when it is not accepted, so a
    failed fit has the standard status (the recorder's phantom checks read
    it), and a full shot is fitted exactly as before. Raises ValueError when
    the clip was prepared for another focal length (its flight window would be
    wrong)."""
    if not (math.isfinite(ball_speed_mps) and ball_speed_mps > 0):
        return CameraLaunch(accepted=False, status="no_speed")
    problem = _check_prepared(prepared, geometry)
    if problem is not None:
        return CameraLaunch(accepted=False, status=problem)
    camera = _camera_for(prepared, geometry)
    if ball_speed_mps <= SLOW_BALL_MAX_MPH * MPH:
        slow = _slow_launch(prepared, camera, ball_speed_mps)
        if slow.accepted:
            return slow
    standard, _params = _search_launch(
        prepared, camera, _standard_frames(prepared), ball_speed_mps, STANDARD_SEARCH
    )
    if standard.status in RECOVERABLE:
        recovered = _recover_launch(prepared, geometry, ball_speed_mps)
        if recovered is not None:
            return recovered
        rising, _params = _search_launch(
            prepared, camera, _standard_frames(prepared), ball_speed_mps, RISING_SEARCH
        )
        if rising.accepted:
            return replace(rising, method="rising")
    return standard


def find_departed_ball(prepared: PreparedClip) -> RestingBall | None:
    """The small bright spot of the quiet frames that is gone at the clip's end.

    ``find_resting_ball`` takes the brightest spot, which on 2026-12-19 was a
    lit alignment stick beside the ball; the stick is still there afterwards,
    the struck ball is not.
    """
    quiet = prepared.quiet_mean.astype(np.float32)
    end = np.median(prepared.frames[-3:].astype(np.float32), axis=0)
    height, width = quiet.shape
    r0, r1 = int(REST_SEARCH[0] * height), int(REST_SEARCH[1] * height)
    c0, c1 = int(REST_SEARCH[2] * width), int(REST_SEARCH[3] * width)
    spots = _box_mean(quiet, 2) - _box_mean(quiet, 7)
    lost = np.minimum(spots, _box_mean(quiet - end, 2))[r0:r1, c0:c1]
    y, x = np.unravel_index(int(np.argmax(lost)), lost.shape)
    return find_resting_ball(quiet, hint=(float(x + c0), float(y + r0)))


def _recovery_clip(prepared: PreparedClip) -> PreparedClip | None:
    """The clip as the recovery search reads it: the whole width above the
    ball, and the ball that left; None when there is nothing to recover."""
    first = prepared.trigger_index - RECOVERY_FRAMES_BEFORE_TRIGGER
    if prepared.frames_dropped or first < QUIET_FRAMES:
        return None
    if not prepared.ball_left:
        ball = find_departed_ball(prepared)
        last = int(prepared.trigger_index - FRAMES_BEFORE_TRIGGER + len(prepared.times_s) - 1)
        if ball is None or not _ball_left(prepared.frames, prepared.quiet_mean, ball, last):
            return None
        prepared = replace(prepared, ball=ball, ball_left=True)
    _count, height, width = prepared.frames.shape
    bottom = min(int(prepared.ball.v + 3 * REST_PATCH_HALF_PX), height)
    return replace(prepared, window=(0, bottom, 0, width))


def _recovery_frames(prepared: PreparedClip) -> FlightFrames:
    return _flight_frames(prepared, FLIGHT_WINDOW_S, before_trigger=RECOVERY_FRAMES_BEFORE_TRIGGER)


def _recover_launch(
    prepared: PreparedClip, geometry: CameraGeometry, speed_mps: float
) -> CameraLaunch | None:
    """The wider, earlier search (see RECOVERY_*); None unless it is accepted.

    Only an accepted reading replaces the standard one, so a clip that stays
    unread keeps the standard status the phantom checks rely on.
    """
    prepared = _recovery_clip(prepared)
    if prepared is None:
        return None
    _count, _height, width = prepared.frames.shape
    bottom = prepared.window[1]
    flight = _recovery_frames(prepared)
    camera = _camera_for(prepared, geometry)
    cap = RECOVERY_CAP_THRESHOLDS * prepared.hit_threshold
    scored = np.minimum(np.minimum(flight.maps, flight.fresh_maps), cap)
    (hla, vla, impact), score, on_edge = fit_flight(
        scored, flight.times_s, camera, speed_mps, search=RECOVERY_SEARCH
    )
    track = camera.flight(np.array(hla), np.array(vla), np.array(impact), flight.times_s, speed_mps)
    hits, moving_frames = _count_hits(prepared, flight, track)
    u, v, travel = track
    in_view = (travel > MIN_TRAVEL_M) & (u >= 0) & (u < width - 1) & (v >= 0) & (v < bottom - 1)
    if on_edge or hits < prepared.min_hits or moving_frames < MIN_MOVING_FRAMES:
        return None
    method, rms = "recovery", None
    if hits < RECOVERY_MIN_SEEN * int(in_view.sum()):
        faded = _faded_ball(prepared, flight, camera, speed_mps, (hla, vla, impact), track, in_view)
        if faded is None:
            return None
        (hla, vla, impact), rms = faded
        method = "recovery_faded"
    return CameraLaunch(
        accepted=True,
        status="ok",
        hla_axis_deg=math.degrees(hla),
        vla_deg=math.degrees(vla),
        impact_ms=impact * 1000.0,
        hits=hits,
        moving_frames=moving_frames,
        score=score,
        ball_u=prepared.ball.u,
        ball_v=prepared.ball.v,
        pitch_deg=math.degrees(camera.pitch),
        ball_lateral_m=camera.ball_x,
        method=method,
        track_rms_px=rms,
    )


def _hit_mask(prepared: PreparedClip, flight: FlightFrames, track) -> np.ndarray:
    """Per frame, whether ``_count_hits`` counts it as a hit."""
    r0, _r1, c0, _c1 = prepared.window
    u, v, travel = track
    frame_idx = np.arange(len(flight.maps))
    seen = _sample(flight.maps, frame_idx, u - c0, v - r0) > prepared.hit_threshold
    fresh = _sample(flight.fresh_maps, frame_idx, u - c0, v - r0) > prepared.hit_threshold
    return seen & fresh & (travel > MIN_TRAVEL_M)


def _spot_centre(image: np.ndarray, u: float, v: float, radius: int) -> tuple[float, float] | None:
    """The centre of the bright spot at (u, v): its half-peak region,
    weighted, within ``radius``; None where there is none or it runs past
    ``radius`` (part of something bigger than a ball)."""
    x, y = int(round(u)), int(round(v))
    if not (radius <= y < image.shape[0] - radius and radius <= x < image.shape[1] - radius):
        return None
    patch = image[y - radius : y + radius + 1, x - radius : x + radius + 1]
    peak = float(patch.max())
    if peak <= 0:
        return None
    labels, _count = ndimage.label(patch > peak / 2)
    py, px = np.unravel_index(int(np.argmax(patch)), patch.shape)
    region = labels == labels[py, px]
    if region[0].any() or region[-1].any() or region[:, 0].any() or region[:, -1].any():
        return None
    weights = np.where(region, patch, 0.0)
    yy, xx = np.mgrid[-radius : radius + 1, -radius : radius + 1]
    total = float(weights.sum())
    return float((weights * xx).sum() / total) + x, float((weights * yy).sum() / total) + y


def _spot_centres(prepared, flight, camera, params, speed_mps, max_offset, first):
    """Centres of round new spots within ``max_offset`` of the flight
    ``params`` (hla, vla, impact), in the in-picture frames from ``first`` on:
    (frame numbers, times, centres)."""
    hla, vla, impact = params
    u, v, travel = camera.flight(hla, vla, impact, flight.times_s, speed_mps, gravity=True)
    frames, background = prepared.frames, prepared.background
    radius = max(int(math.ceil(FADE_CENTRE_RADIUS * prepared.ball.diameter_px)), 4)
    ks, centres = [], []
    for k in range(first, len(flight.indices)):
        if travel[k] <= MIN_TRAVEL_M:
            continue
        index = int(flight.indices[k])
        image = frames[index].astype(np.float32)
        spot = np.minimum(
            image - background, image - frames[index - FRESH_GAP_FRAMES].astype(np.float32)
        )
        centre = _spot_centre(np.clip(spot, 0.0, None), float(u[k]), float(v[k]), radius)
        if centre is not None and math.hypot(centre[0] - u[k], centre[1] - v[k]) <= max_offset:
            ks.append(k)
            centres.append(centre)
    return np.array(ks, dtype=int), np.array(centres).reshape(-1, 2)


def _leading_run(ks: np.ndarray, centres: np.ndarray, in_view: np.ndarray):
    """The centres up to the first FADE_GAP_FRAMES in-picture frames in a row
    without one: once the ball has faded, a later spot is not counted (for or
    against)."""
    for n in range(1, len(ks)):
        if int(in_view[ks[n - 1] + 1 : ks[n]].sum()) >= FADE_GAP_FRAMES:
            return ks[:n], centres[:n]
    return ks, centres


def _faded_ball(  # pylint: disable=too-many-arguments
    prepared: PreparedClip, flight: FlightFrames, camera, speed_mps, params, track, in_view
):
    """A recovery fit's flight re-fitted to the ball's centres, when its misses
    are a fast ball fading after it was seen (see FADE_*); else None.

    From the first hit on, round new spots near the blob track are centred
    and (hla, vla, impact) fitted to them at the radar's speed, under
    gravity (a robust fit), three times, each time gathering the spots closer to the last fit
    (FADE_SEARCH_OFFSETS_PX). Kept only with
    FADE_MIN_CENTRES centres within FADE_MAX_OFFSET_PX of the fit before the
    ball fades (``_leading_run``), at FADE_MAX_RMS_PX, seen in
    RECOVERY_MIN_SEEN of the in-picture frames from the first to the last of
    them, and within FADE_MAX_SHIFT_DEG of the blob
    fit (the two must be the same flight)."""
    hit = _hit_mask(prepared, flight, track)
    if not hit.any():
        return None
    first = int(np.nonzero(hit)[0][0])
    current = np.asarray(params, dtype=float)
    fit = ks = None
    for offset in FADE_SEARCH_OFFSETS_PX:
        ks, centres = _spot_centres(prepared, flight, camera, current, speed_mps, offset, first)
        ks, centres = _leading_run(ks, centres, in_view)
        if len(ks) < FADE_MIN_CENTRES:
            return None
        times = flight.times_s[ks]

        def residuals(x, times=times, centres=centres):
            u, v, _travel = camera.flight(x[0], x[1], x[2], times, speed_mps, gravity=True)
            return np.concatenate([u - centres[:, 0], v - centres[:, 1]])

        fit = least_squares(residuals, current, loss="soft_l1", f_scale=1.0)
        current = fit.x
    ks, centres = _spot_centres(
        prepared, flight, camera, current, speed_mps, FADE_MAX_OFFSET_PX, first
    )
    ks, centres = _leading_run(ks, centres, in_view)
    if len(ks) < FADE_MIN_CENTRES:
        return None
    u, v, _travel = camera.flight(*current, flight.times_s[ks], speed_mps, gravity=True)
    rms = math.sqrt(float(np.mean((u - centres[:, 0]) ** 2 + (v - centres[:, 1]) ** 2)))
    span = int(in_view[ks[0] : ks[-1] + 1].sum())
    shift = math.degrees(max(abs(current[0] - params[0]), abs(current[1] - params[1])))
    if rms > FADE_MAX_RMS_PX or len(ks) < RECOVERY_MIN_SEEN * span or shift > FADE_MAX_SHIFT_DEG:
        return None
    return current, rms


def _slow_launch(prepared: PreparedClip, camera: CameraModel, speed_mps: float) -> CameraLaunch:
    """The slow search at the radar's speed. Where the ball's centres can be
    followed, its angles and impact come from a track fit to them at that
    speed (finer than the blob search's on a ball that moves a few pixels a
    frame), and the camera's own speed goes alongside (diagnostic only)."""
    flight = _flight_frames(prepared, SLOW_FLIGHT_WINDOW_S)
    slow, params = _search_launch(prepared, camera, flight, speed_mps, SLOW_SEARCH)
    if not slow.accepted:
        return slow
    seed = _seed(speed_mps, params)
    track = _fit_track(prepared, camera, flight, seed, free_speed=False)
    if track is not None:
        slow = replace(
            slow,
            hla_axis_deg=math.degrees(track.hla),
            vla_deg=math.degrees(track.vla),
            impact_ms=track.impact_s * 1000.0,
            track_rms_px=track.rms_px,
        )
    speed = _fit_track(prepared, camera, flight, seed, free_speed=True)
    if speed is None:
        return slow
    return replace(
        slow,
        camera_speed_mph=speed.speed_mps / MPH,
        camera_speed_sigma_mph=speed.sigma_mps / MPH,
    )


@dataclass(frozen=True)
class SpeedTiming:
    """How the camera times a ball: seed speeds for the blob search, and the
    track fit's speed bounds, starting speeds and fewest centres."""

    seeds_mph: tuple[float, ...]
    range_mps: tuple[float, float]
    starts_mps: tuple[float, ...]
    min_points: int


def _timing() -> SpeedTiming:
    return SpeedTiming(SPEED_SEED_MPH, SPEED_RANGE_MPS, SPEED_START_MPS, SPEED_MIN_POINTS)


def _check_timing() -> SpeedTiming:
    return SpeedTiming(
        CHECK_SPEED_SEED_MPH, CHECK_SPEED_RANGE_MPS, CHECK_SPEED_START_MPS, CHECK_SPEED_MIN_POINTS
    )


def finish_launch_without_speed(prepared: PreparedClip, geometry: CameraGeometry) -> CameraLaunch:
    """The ball's speed and launch from the clip alone, for a strike neither
    radar read; accepted only for a slow ball whose track times it well.

    The slow search runs at a few seed speeds (the picture's track barely
    depends on which); the best-scoring one must be accepted like any fit
    (the ball left its spot, and was seen and new along the track in
    MIN_HITS frames, not on the search's edge). Then the ball's centres along
    that track are fitted with speed free (``_fit_track``), which must be
    tight. Its ``hits`` are the seed search's. Raises ValueError when the
    clip was prepared for another focal length."""
    return _both_looks(prepared, lambda look: _launch_without_speed(look, geometry, _timing()))


def camera_speed_check(prepared: PreparedClip, geometry: CameraGeometry) -> CameraLaunch:
    """``finish_launch_without_speed`` for checking a radar's speed, not for
    posting one: up to 70 m/s, from more seeds, one centre fewer (CHECK_*).
    A speed the radar may have read wrong (the OPS243 at 10 ksps, where every
    ball over ~70 mph folds to a slower one) stands only when this agrees."""
    timing = _check_timing()
    return _both_looks(prepared, lambda look: _launch_without_speed(look, geometry, timing))


def _launch_without_speed(
    prepared: PreparedClip, geometry: CameraGeometry, timing: SpeedTiming
) -> CameraLaunch:
    problem = _check_prepared(prepared, geometry)
    if problem is not None:
        return CameraLaunch(accepted=False, status=problem, method="camera_speed")
    if prepared.frames_dropped:
        return CameraLaunch(accepted=False, status="frames_dropped", method="camera_speed")
    if not prepared.ball_left:
        return CameraLaunch(accepted=False, status="ball_stayed", method="camera_speed")
    camera = _camera_for(prepared, geometry)
    flight = _flight_frames(prepared, SLOW_FLIGHT_WINDOW_S)
    seeds = [
        (*_search_launch(prepared, camera, flight, mph * MPH, SLOW_SEARCH), mph * MPH)
        for mph in timing.seeds_mph
    ]
    seed, params, seed_speed = max(seeds, key=lambda item: item[0].score)
    if not seed.accepted:
        return replace(seed, method="camera_speed")
    speed = _fit_track(
        prepared, camera, flight, _seed(seed_speed, params), free_speed=True, timing=timing
    )
    if speed is None:
        return replace(seed, accepted=False, status="speed_not_read", method="camera_speed")
    return replace(
        seed,
        hla_axis_deg=math.degrees(speed.hla),
        vla_deg=math.degrees(speed.vla),
        impact_ms=speed.impact_s * 1000.0,
        method="camera_speed",
        camera_speed_mph=speed.speed_mps / MPH,
        camera_speed_sigma_mph=speed.sigma_mps / MPH,
        track_rms_px=speed.rms_px,
    )


@dataclass(frozen=True)
class TrackFit:
    """A ballistic flight fitted to the ball's measured centres. ``sigma_mps``
    is the speed's standard error; None when the speed was held fixed."""

    speed_mps: float
    sigma_mps: float | None
    vla: float
    hla: float
    impact_s: float
    rms_px: float
    points: int


def _seed(speed_mps: float, params: tuple[float, float, float]) -> tuple[float, ...]:
    """(speed, vla, hla, impact) for ``_fit_track`` from a search's (hla, vla, impact)."""
    hla, vla, impact = params
    return (speed_mps, vla, hla, impact)


def _ball_centre(
    image: np.ndarray, u: float, v: float, ball: RestingBall
) -> tuple[float, float] | None:
    """The centre of the bright ball near (u, v) in a background-subtracted
    frame, measured the way ``find_resting_ball`` sizes the ball; None where
    what is there does not look like the ball."""
    half = REST_PATCH_HALF_PX
    x, y = int(round(u)), int(round(v))
    if not (half <= y < image.shape[0] - half and half <= x < image.shape[1] - half):
        return None
    patch = image[y - half : y + half + 1, x - half : x + half + 1]
    ring = np.concatenate(
        [patch[:3].ravel(), patch[-3:].ravel(), patch[:, :3].ravel(), patch[:, -3:].ravel()]
    )
    signal = patch - float(np.median(ring))
    yy, xx = np.mgrid[-half : half + 1, -half : half + 1]
    near = (yy**2 + xx**2) <= REST_DISC_RADIUS_PX**2
    peak = float(signal[near].max())
    if peak < CENTROID_MIN_PEAK * ball.contrast:
        return None
    lit = near & (signal > peak / 2)
    diameter = 2 * math.sqrt(float(lit.sum()) / math.pi)
    low, high = CENTROID_DIAMETER_RANGE
    if not low * ball.diameter_px <= diameter <= high * ball.diameter_px:
        return None
    cu, cv = float(xx[lit].mean()) + x, float(yy[lit].mean()) + y
    if math.hypot(cu - u, cv - v) > CENTROID_MAX_OFFSET_PX:
        return None
    return cu, cv


def _ball_centres(prepared, camera, flight, params) -> tuple[np.ndarray, np.ndarray]:
    """The ball's measured centres along the flight ``params`` (speed, vla, hla,
    impact) predicts, where it is clear of its resting spot: (times, centres)."""
    speed, vla, hla, impact = params
    u, v, _travel = camera.flight(hla, vla, impact, flight.times_s, speed, gravity=True)
    ball = prepared.ball
    clear = SPEED_CLEAR_OF_REST * ball.diameter_px
    times, centres = [], []
    for k, index in enumerate(flight.indices):
        if math.hypot(u[k] - ball.u, v[k] - ball.v) < clear:
            continue
        image = prepared.frames[index].astype(np.float32) - prepared.background
        centre = _ball_centre(image, u[k], v[k], ball)
        if centre is not None:
            times.append(flight.times_s[k])
            centres.append(centre)
    return np.array(times), np.array(centres).reshape(-1, 2)


def _fit_track(
    prepared: PreparedClip,
    camera: CameraModel,
    flight: FlightFrames,
    seed,
    *,
    free_speed: bool,
    timing: SpeedTiming | None = None,
) -> TrackFit | None:
    """A ballistic flight fitted to the ball's centres; None unless it fits well.

    ``seed`` is (speed, vla, hla, impact) from a blob search; with
    ``free_speed`` false the speed stays the seed's (the radar's). The
    centres are measured along the seed's track, fitted (with speed free,
    from a few starting speeds, the best kept), measured again along that fit
    and fitted once more. Kept only with SPEED_MIN_POINTS centres, a fit
    within SPEED_MAX_RMS_PX, no parameter on its bound, and a free speed known
    to SPEED_MAX_RELATIVE_SIGMA.
    """
    timing = _timing() if timing is None else timing
    low_impact, high_impact = SLOW_SEARCH.impact_range_s
    vla_low, vla_high = (math.radians(a) for a in SLOW_SEARCH.vla_range_deg)
    hla_low, hla_high = (math.radians(a) for a in SLOW_SEARCH.hla_range_deg)
    lower = np.array([timing.range_mps[0], vla_low, hla_low, low_impact])
    upper = np.array([timing.range_mps[1], vla_high, hla_high, high_impact])
    params = np.asarray(seed, dtype=float)
    if free_speed:
        params = np.clip(params, lower, upper)
    else:  # the speed is not fitted: only the angles and impact are bounded
        lower[0] = upper[0] = params[0]
        params[1:] = np.clip(params[1:], lower[1:], upper[1:])
    first = 0 if free_speed else 1
    starts = timing.starts_mps if free_speed else (params[0],)
    fit = None
    for _pass in range(2):
        times, centres = _ball_centres(prepared, camera, flight, params)
        if len(times) < timing.min_points:
            return None

        def residuals(free, times=times, centres=centres, fixed=params[:first]):
            p = np.concatenate([fixed, free])
            u, v, _travel = camera.flight(p[2], p[1], p[3], times, p[0], gravity=True)
            return np.concatenate([u - centres[:, 0], v - centres[:, 1]])

        fit = None
        for start in starts:
            x0 = np.clip([start, *params[1:]], lower, upper)[first:]
            trial = least_squares(residuals, x0, bounds=(lower[first:], upper[first:]))
            if fit is None or trial.cost < fit.cost:
                fit = trial
        params = np.concatenate([params[:first], fit.x])
    dof = len(fit.fun) - len(fit.x)
    if dof < 1:
        return None
    variance = 2.0 * fit.cost / dof
    rms = math.sqrt(variance)
    span = (upper - lower)[first:]
    free = params[first:]
    on_bound = np.any((free - lower[first:] < 0.01 * span) | (upper[first:] - free < 0.01 * span))
    if on_bound or rms > SPEED_MAX_RMS_PX:
        return None
    sigma = None
    if free_speed:
        try:
            covariance = np.linalg.inv(fit.jac.T @ fit.jac) * variance
        except np.linalg.LinAlgError:
            return None
        sigma = math.sqrt(max(float(covariance[0, 0]), 0.0))
        if not math.isfinite(sigma) or sigma > SPEED_MAX_RELATIVE_SIGMA * params[0]:
            return None
    return TrackFit(
        speed_mps=float(params[0]),
        sigma_mps=sigma,
        vla=float(params[1]),
        hla=float(params[2]),
        impact_s=float(params[3]),
        rms_px=rms,
        points=len(times),
    )


def load_clip(clip_dir: Path | str) -> tuple[np.ndarray, np.ndarray, int]:
    """Frames, sensor timestamps and the trigger frame index of a saved clip."""
    with np.load(Path(clip_dir) / "frames.npz") as archive:
        frames = archive["frames"]
        stamps = archive["sensor_timestamp_ns"].astype(np.int64)
        trigger_index = int(archive["pre_trigger_count"]) - 1
    return frames, stamps, trigger_index


def measure_clip(
    clip_dir: Path | str,
    ball_speed_mps: float,
    geometry: CameraGeometry,
    *,
    ball_hint: tuple[float, float] | None = None,
) -> CameraLaunch:
    """``measure_launch`` on a clip folder; a missing or broken clip is a status."""
    try:
        frames, stamps, trigger_index = load_clip(clip_dir)
    except (OSError, KeyError, ValueError) as error:
        return CameraLaunch(accepted=False, status=f"clip_unreadable: {type(error).__name__}")
    return measure_launch(
        frames, stamps, trigger_index, ball_speed_mps, geometry, ball_hint=ball_hint
    )


def clip_trigger_timestamp(clip_dir: Path | str) -> float | None:
    """The trigger time a clip's metadata records, or None."""
    try:
        return float(
            json.loads((Path(clip_dir) / "metadata.json").read_text())["trigger_timestamp"]
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None
