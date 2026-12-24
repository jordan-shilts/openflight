"""Follow a struck ball spot by spot, for a clip the flight search cannot read.

The flight search (``flight_fit``) scores blob maps along every possible flight.
A driver's clubhead is far brighter than the ball it has just hit, follows close
behind it and passes in front of it, so on the round of 2026-12-23 most drives
and woods lost their direction although the ball is plain to see in 5-9 frames
of the clip. Here the ball is found first, frame by frame, and only then joined
into a flight:

* each frame is compared with a picture of the scene without the ball: the quiet
  frames, with the ball's own spot (and the tee under it) taken from the clip's
  end. A low drive climbs so slowly in the picture that it stays beside its own
  resting spot for several frames, where the plain background has a hole;
* a spot counts only when it is *isolated*: brighter (or, once the ball has left
  the lamp's light, darker) than what lies around it in all eight directions, at
  the size a ball has at that distance. A shaft, a clubhead's edge, a flying tee
  and the mat's edge all fail in at least one direction;
* at the radar's ball speed, one spot and an impact time give one flight. Every
  spot proposes its flights, and the flight that most frames' spots lie on is
  fitted to their centres.

A flight is accepted only when it cannot well be anything else: see
``TrackLimits``. It only fills in a direction no sensor read
(``flight_fit.follow_unread_launch``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np
from scipy import ndimage
from scipy.optimize import least_squares

from openflight.camera.shaft_line import follows_the_shaft

GRAVITY_MPS2 = 9.81
QUIET_FRAMES = 12
END_FRAMES = 6
# Frames searched, from the trigger: a full shot is out of the light or out of
# the picture ~50 ms after it.
FIRST_FRAME = -1
WINDOW_S = 0.056
SIDE_PX = 250  # either side of the resting ball
BELOW_PX = 40
# The ball's own spot, replaced by the clip's end, in ball diameters.
REST_SPOT_RADIUS = 0.9
MIN_RADIUS_PX = 1.6
# A spot must stand this many times the frame's noise above its surroundings to
# propose a flight; a fainter one can only join a flight others proposed.
SPOT_NOISE_K = 5.0
FAINT_NOISE_K = 3.0
SPOT_MIN_COUNTS = 1.5
# Measured width over the width of a ball at that distance. A bright ball blooms
# (1.0-1.4 in the first frames), a fading one shrinks to its lit middle (0.6).
SPOT_WIDTH_RATIO = (0.55, 1.6)

# Directions a real ball takes. A fast ball cannot also be a high one: up to
# 50 deg at 70 mph and below, 32 at 120 and 20 from 156 on.
HLA_LIMIT_DEG = 15.0
VLA_MIN_DEG = -3.0
VLA_MAX_DEG = (20.0, 50.0)
VLA_FULL_BELOW_MPH = 70.0
VLA_LOST_PER_MPH = 0.35
IMPACT_LIMITS_S = (-0.004, 0.014)
IMPACT_STEP_S = 0.0005
MIN_FLIGHT_S = 0.004  # a spot this soon after impact fixes no direction
MIN_TRAVEL_M = 0.10
JOIN_PX = 2.0
# A frame joined is worth this much chi-square: one whose spot lies off the flight
# (a clubhead's edge beside the ball) makes a flight worse, not better.
FRAME_WORTH = 6.0
FITTED = 300  # distinct flights fitted to their spots' centres
FIT_STEPS = 6
FIT_DELTAS = (1e-4, 1e-4, 1e-5)  # for the slopes: rad, rad, s
MPH = 0.44704
# When a full shot's impact comes after the trigger frame, and how much that
# varies: 5.5 +- 2.1 ms in 16 full shots of 2026-12-23. It is told to the fit with the speed free,
# which a low launch (hardly moving in the picture) could not time by itself.
IMPACT_USUAL_S = (0.0055, 0.0025)


@dataclass(frozen=True)
class TrackLimits:
    """What a flight must show to be accepted (see ``_judge``)."""

    min_frames: int = 5
    min_clear: int = 4  # of them, spots at SPOT_NOISE_K or better
    min_share: float = 0.7  # of the frames from its first spot to its last
    max_rms_px: float = 0.9
    # The same spots fitted with the speed free must give the radar's speed: a
    # clubhead or a tee goes slower. Allowed: this share, or two standard errors.
    speed_tolerance: float = 0.25
    # Known no better than this, that would let a tee (~0.15) through: refused.
    max_speed_sigma: float = 0.4
    # The typical width of its spots over a ball's: a clubhead's is ~2.5, and a ball
    # slower than the radar's looks wide too, being nearer than thought.
    max_width_ratio: float = 1.2
    # A ball lit hard against a dark room blooms (1.23 and 1.31 on two shots of
    # 2026-12-24): this wide only over many frames that give the radar's speed.
    max_bloom_ratio: float = 1.35
    bloom_min_frames: int = 7
    bloom_speed_tolerance: float = 0.12
    bloom_max_speed_sigma: float = 0.1
    # Another acceptable flight this different and nearly as good is a tie.
    rival_deg: float = 1.5
    rival_merit: float = 9.0


LIMITS = TrackLimits()


@dataclass(frozen=True)
class SpotTrack:
    """A flight through isolated ball-sized spots. Angles in degrees."""

    accepted: bool
    status: str
    hla_deg: float
    vla_deg: float
    impact_s: float
    frames: tuple[int, ...]  # from the trigger
    clear_spots: int  # of those, at SPOT_NOISE_K or better
    moving_frames: int
    rms_px: float
    width_ratio: float  # median, of its spots over a ball's at that distance
    speed_ratio: float  # the spots' own speed over the radar's
    speed_sigma: float
    merit: float  # FRAME_WORTH a frame, less its misfit (chi-square)
    hla_sigma_deg: float
    vla_sigma_deg: float

    @property
    def hits(self) -> int:
        return len(self.frames)


@dataclass(frozen=True, eq=False)
class Spots:
    """Every isolated spot of a clip, one row each."""

    frame: np.ndarray  # from the trigger
    time_s: np.ndarray
    u: np.ndarray
    v: np.ndarray
    width_ratio: np.ndarray
    strength: np.ndarray  # in noises
    dark: np.ndarray

    def __len__(self) -> int:
        return len(self.frame)


def isolation(image: np.ndarray, radius: float) -> np.ndarray:
    """How far each pixel's disc stands above the brightest of eight patches
    around it, two radii out: high on a lone ball, ~0 along a line or an edge."""
    smooth = ndimage.gaussian_filter(image, max(0.45 * radius, 0.7), mode="nearest")
    reach = 2.0 * radius + 0.5
    margin = int(math.ceil(reach)) + 1
    padded = np.pad(smooth, margin, mode="edge")
    height, width = image.shape
    around = np.full(image.shape, -np.inf, dtype=np.float32)
    for turn in range(8):
        dy = margin + int(round(reach * math.sin(turn * math.pi / 4)))
        dx = margin + int(round(reach * math.cos(turn * math.pi / 4)))
        np.maximum(around, padded[dy : dy + height, dx : dx + width], out=around)
    return smooth - around


def _scenes(frames: np.ndarray, u: float, v: float, diameter_px: float):
    """The scene without the ball, for bright spots and for dark ones: what a
    pixel shows at rest, quiet or at the clip's end, whichever hides less (a tee
    standing or fallen is no ball). (u, v) is the resting ball in ``frames``."""
    quiet = np.median(frames[:QUIET_FRAMES], axis=0).astype(np.float32)
    end = np.median(frames[-END_FRAMES:], axis=0).astype(np.float32)
    height, width = quiet.shape
    yy, xx = np.ogrid[:height, :width]
    radius = REST_SPOT_RADIUS * diameter_px
    quiet = np.where((xx - u) ** 2 + (yy - v) ** 2 < radius**2, end, quiet)
    return np.maximum(quiet, end), np.minimum(quiet, end)


def _level_and_noise(image: np.ndarray) -> tuple[float, float]:
    """The median and the noise (MAD) of an image, from one pixel in nine."""
    sample = image[::3, ::3]
    middle = float(np.median(sample))
    return middle, max(1.4826 * float(np.median(np.abs(sample - middle))), 1e-3)


def spot_centre(image: np.ndarray, x: int, y: int, radius: float):
    """(x, y, width) of the spot at a pixel: the weighted centre and width of its
    part above half its height, or None near the edge or with no spot there."""
    half = int(math.ceil(1.6 * radius)) + 1
    if not (half <= y < image.shape[0] - half and half <= x < image.shape[1] - half):
        return None
    patch = image[y - half : y + half + 1, x - half : x + half + 1]
    yy, xx = np.mgrid[-half : half + 1, -half : half + 1]
    distance = np.hypot(xx, yy)
    signal = patch - float(np.median(patch[distance > 1.4 * radius]))
    top = float(signal[distance <= max(0.7 * radius, 1.0)].max())
    labels, _count = ndimage.label(signal > top / 2)
    if top <= 0 or labels[half, half] == 0:
        return None
    region = labels == labels[half, half]
    weights = np.where(region, np.clip(signal, 0.0, top), 0.0)
    total = float(weights.sum())
    return (
        x + float((weights * xx).sum()) / total,
        y + float((weights * yy).sum()) / total,
        2.0 * math.sqrt(float(region.sum()) / math.pi),
    )


def find_spots(frames, timestamps_ns, trigger_index, ball, ball_distance_m, speed_mps) -> Spots:
    """The isolated ball-sized spots, bright and dark, of the frames after impact."""
    _count, height, width = frames.shape
    bottom = min(height, int(ball.v) + BELOW_PX)
    left, right = max(0, int(ball.u) - SIDE_PX), min(width, int(ball.u) + SIDE_PX)
    frames = frames[:, :bottom, left:right]
    scenes = _scenes(frames, ball.u - left, ball.v, ball.diameter_px)
    rows = []
    for index in range(max(trigger_index + FIRST_FRAME, 0), len(frames)):
        time_s = (int(timestamps_ns[index]) - int(timestamps_ns[trigger_index])) / 1e9
        if time_s > WINDOW_S:
            break
        distance = ball_distance_m + speed_mps * max(time_s, 0.0)
        radius = max(ball.diameter_px * ball_distance_m / distance / 2.0, MIN_RADIUS_PX)
        frame = frames[index].astype(np.float32)
        for dark, scene in enumerate(scenes):
            change = scene - frame if dark else frame - scene
            alone = isolation(change, radius)
            middle, noise = _level_and_noise(alone)
            level = max(middle + FAINT_NOISE_K * noise, SPOT_MIN_COUNTS)
            peaks = (alone > level) & (alone == ndimage.maximum_filter(alone, size=5))
            smooth = ndimage.gaussian_filter(change, 0.6, mode="nearest")
            for y, x in zip(*np.nonzero(peaks)):
                centre = spot_centre(smooth, int(x), int(y), radius)
                if centre is None:
                    continue
                ratio = centre[2] / (2.0 * radius)
                if SPOT_WIDTH_RATIO[0] <= ratio <= SPOT_WIDTH_RATIO[1]:
                    strength = (float(alone[y, x]) - middle) / noise
                    rows.append(
                        (index - trigger_index, time_s, centre[0] + left, centre[1])
                        + (ratio, strength, dark)
                    )
    table = np.array(rows, dtype=float).reshape(-1, 7)
    return Spots(
        frame=table[:, 0].astype(int),
        time_s=table[:, 1],
        u=table[:, 2],
        v=table[:, 3],
        width_ratio=table[:, 4],
        strength=table[:, 5],
        dark=table[:, 6].astype(bool),
    )


def highest_launch_deg(speed_mps: float) -> float:
    """The highest launch believed at a ball speed."""
    lost = VLA_LOST_PER_MPH * (speed_mps / MPH - VLA_FULL_BELOW_MPH)
    return float(np.clip(VLA_MAX_DEG[1] - lost, *VLA_MAX_DEG))


def _proposals(camera, spots: Spots, speed_mps: float) -> np.ndarray:
    """(hla, vla, impact) of the flight through each spot, for each impact time."""
    clear = spots.strength >= SPOT_NOISE_K
    x, y, z = camera.ray(spots.u[clear], spots.v[clear])
    spot_times = spots.time_s[clear]
    flights = []
    vla_low, vla_high = math.radians(VLA_MIN_DEG), math.radians(highest_launch_deg(speed_mps))
    for impact in np.arange(IMPACT_LIMITS_S[0], IMPACT_LIMITS_S[1], IMPACT_STEP_S):
        flown = spot_times - impact
        usable = flown > MIN_FLIGHT_S
        travel = np.where(usable, flown, 1.0) * speed_mps
        # the point on the spot's line of sight one travel away from the ball
        rest_z = camera.ball_z - 0.5 * GRAVITY_MPS2 * flown**2
        along = x * camera.ball_x + y * camera.ball_y + z * rest_z
        square = along**2 - (camera.ball_x**2 + camera.ball_y**2 + rest_z**2) + travel**2
        usable &= square > 0
        reach = along + np.sqrt(np.where(usable, square, 0.0))
        hla = np.arctan2(reach * x - camera.ball_x, reach * y - camera.ball_y)
        vla = np.arcsin(np.clip((reach * z - rest_z) / travel, -1.0, 1.0))
        usable &= np.abs(hla) < math.radians(HLA_LIMIT_DEG)
        usable &= (vla > vla_low) & (vla < vla_high)
        flights.append(np.column_stack([hla, vla, np.full(len(hla), impact)])[usable])
    return np.vstack(flights)


def _join(camera, spots: Spots, flights: np.ndarray, speed_mps: float):
    """For each flight, the spot nearest to it in each frame (-1: none within
    JOIN_PX), and a score: frames joined, less for looser spots."""
    frames = np.unique(spots.frame)
    times = np.array([spots.time_s[spots.frame == k][0] for k in frames])
    u, v, travel = camera.flight(
        flights[:, :1], flights[:, 1:2], flights[:, 2:], times[None, :], speed_mps, gravity=True
    )
    chosen = np.full((len(flights), len(frames)), -1)
    score = np.zeros(len(flights))
    for column, k in enumerate(frames):
        index = np.flatnonzero(spots.frame == k)
        gap = np.hypot(u[:, column, None] - spots.u[index], v[:, column, None] - spots.v[index])
        nearest = gap.argmin(axis=1)
        gap = gap[np.arange(len(flights)), nearest]
        joined = (gap < JOIN_PX) & (travel[:, column] > MIN_TRAVEL_M)
        chosen[joined, column] = index[nearest[joined]]
        score += np.where(joined, 1.0 - 0.7 * (gap / JOIN_PX) ** 2, 0.0)
    return chosen, score


def _sigma_px(strength: np.ndarray) -> np.ndarray:
    """How well a spot is centred: ~0.3 px for a strong one, ~0.6 at the threshold."""
    return np.clip(0.25 + 1.8 / np.maximum(strength, 1.0), 0.3, 1.0)


def _fit_flights(camera, spots: Spots, chosen: np.ndarray, starts: np.ndarray, speed_mps: float):
    """Every flight fitted at once to its own spots' centres (Gauss-Newton), at
    the radar's speed. Returns (params, chi-square, rms in px, angle sigmas)."""
    used = chosen >= 0
    rows = np.where(used, chosen, 0)
    times, weight = spots.time_s[rows], np.where(used, 1.0 / _sigma_px(spots.strength[rows]), 0.0)
    seen = np.stack([spots.u[rows], spots.v[rows]], axis=-1)

    def drawn(params):
        u, v, _travel = camera.flight(
            params[:, :1], params[:, 1:2], params[:, 2:3], times, speed_mps, gravity=True
        )
        return np.stack([u, v], axis=-1)

    def slopes(params, here):
        columns = []
        for column, delta in enumerate(FIT_DELTAS):
            moved = params.copy()
            moved[:, column] += delta
            columns.append((drawn(moved) - here) / delta)
        jacobian = np.stack(columns, axis=-1) * weight[..., None, None]
        return jacobian.reshape(len(params), -1, len(FIT_DELTAS))

    vla_high = math.radians(highest_launch_deg(speed_mps))
    low = [-math.radians(HLA_LIMIT_DEG), math.radians(VLA_MIN_DEG), IMPACT_LIMITS_S[0]]
    high = [math.radians(HLA_LIMIT_DEG), vla_high, IMPACT_LIMITS_S[1]]
    # keeps a fit no spot holds (all its frames alike) from running off
    damping = np.diag([1e-2, 1e-2, 1.0])
    params = starts.copy()
    for _step in range(FIT_STEPS):
        here = drawn(params)
        jacobian = slopes(params, here)
        miss = ((seen - here) * weight[..., None]).reshape(len(params), -1, 1)
        normal = jacobian.transpose(0, 2, 1) @ jacobian + damping
        params = params + np.linalg.solve(normal, jacobian.transpose(0, 2, 1) @ miss)[..., 0]
        params = np.clip(params, low, high)
    here = drawn(params)
    gap2 = ((seen - here) ** 2).sum(axis=-1)
    count = used.sum(axis=1)
    chi2 = (gap2 * weight**2).sum(axis=1)
    rms = np.sqrt((gap2 * used).sum(axis=1) / count)
    jacobian = slopes(params, here)
    spread = np.maximum(1.0, np.sqrt(chi2 / np.maximum(2 * count - 3, 1)))
    covariance = np.linalg.inv(jacobian.transpose(0, 2, 1) @ jacobian + damping)
    sigmas = np.sqrt(np.einsum("kii->ki", covariance)[:, :2]) * spread[:, None]
    return params, chi2, rms, sigmas


def _own_speed(camera, spots: Spots, index: np.ndarray, start: np.ndarray, speed_mps: float):
    """(speed over the radar's, its standard error) of the spots fitted with the
    speed free: what they would say without the radar, for a ball struck about
    when balls are (``IMPACT_USUAL_S``)."""
    times, u, v = spots.time_s[index], spots.u[index], spots.v[index]
    sigma = _sigma_px(spots.strength[index])

    def residuals(params):
        pu, pv, _travel = camera.flight(*params[:3], times, speed_mps * params[3], gravity=True)
        late = (params[2] - IMPACT_USUAL_S[0]) / IMPACT_USUAL_S[1]
        return np.concatenate([(pu - u) / sigma, (pv - v) / sigma, [late]])

    low = np.array([-0.7, -0.2, IMPACT_LIMITS_S[0] - 0.01, 0.2])
    high = np.array([0.7, 1.3, IMPACT_LIMITS_S[1] + 0.01, 4.0])
    fit = min(
        (
            least_squares(
                residuals, [*start, share], bounds=(low, high), x_scale=(0.05, 0.05, 0.002, 0.2)
            )
            for share in (1.0, 0.65)
        ),
        key=lambda one: one.cost,
    )
    spread = max(1.0, math.sqrt(2 * fit.cost / max(2 * len(index) - 4, 1)))
    try:
        variance = np.linalg.inv(fit.jac.T @ fit.jac)[3, 3]
    except np.linalg.LinAlgError:
        return float(fit.x[3]), math.inf
    return float(fit.x[3]), spread * math.sqrt(max(variance, 0.0))


def _judge(track: SpotTrack, speed_mps: float, limits: TrackLimits) -> str:
    """ "ok", or why the flight may not be the ball (all but its own speed)."""
    frames = track.frames
    margin = 0.0005
    if track.hits < limits.min_frames or track.clear_spots < limits.min_clear:
        return "too_few_spots"
    if track.hits < limits.min_share * (frames[-1] - frames[0] + 1):
        return "spots_missing"
    if track.rms_px > limits.max_rms_px:
        return "spots_off_the_flight"
    if not IMPACT_LIMITS_S[0] + margin < track.impact_s < IMPACT_LIMITS_S[1] - margin:
        return "edge_of_search"
    if track.vla_deg < 0:  # a ball on the ground cannot launch down
        return "into_the_ground"
    wide = track.hits >= limits.bloom_min_frames
    if track.width_ratio > (limits.max_bloom_ratio if wide else limits.max_width_ratio):
        return "too_wide"
    if not track.vla_deg < highest_launch_deg(speed_mps) - 0.1:
        return "edge_of_search"
    if abs(track.hla_deg) > HLA_LIMIT_DEG - 0.1:
        return "edge_of_search"
    return "ok"


def follow_spots(  # pylint: disable=too-many-arguments,too-many-locals
    frames: np.ndarray,
    timestamps_ns: np.ndarray,
    trigger_index: int,
    ball,
    camera,
    speed_mps: float,
    *,
    limits: TrackLimits = LIMITS,
) -> SpotTrack | None:
    """The flight through the clip's isolated spots at the radar's speed, with
    its verdict; None when no flight joins enough of them."""
    spots = find_spots(frames, timestamps_ns, trigger_index, ball, camera.ball_y, speed_mps)
    if len(np.unique(spots.frame)) < limits.min_frames:
        return None
    flights = _proposals(camera, spots, speed_mps)
    if not len(flights):
        return None
    chosen, score = _join(camera, spots, flights, speed_mps)
    enough = (chosen >= 0).sum(axis=1) >= limits.min_frames - 1
    chosen, flights, score = chosen[enough], flights[enough], score[enough]
    if not len(flights):
        return None
    order = np.argsort(-score, kind="stable")
    _sets, first = np.unique(chosen[order], axis=0, return_index=True)
    rows = order[np.sort(first)[:FITTED]]
    chosen = chosen[rows]
    params, chi2, rms, sigmas = _fit_flights(camera, spots, chosen, flights[rows], speed_mps)
    merit = FRAME_WORTH * (chosen >= 0).sum(axis=1) - chi2

    best = closest = None
    for row in np.argsort(-merit, kind="stable"):
        if best is not None and merit[row] < best.merit - limits.rival_merit:
            break
        index = chosen[row][chosen[row] >= 0]
        joined = spots.frame[index]
        track = SpotTrack(
            accepted=False,
            status="",
            hla_deg=math.degrees(params[row, 0]),
            vla_deg=math.degrees(params[row, 1]),
            impact_s=float(params[row, 2]),
            frames=tuple(int(k) for k in joined),
            clear_spots=int((spots.strength[index] >= SPOT_NOISE_K).sum()),
            moving_frames=int(joined.max() - joined.min() + 1),
            rms_px=float(rms[row]),
            width_ratio=float(np.median(spots.width_ratio[index])),
            speed_ratio=1.0,
            speed_sigma=math.inf,
            merit=float(merit[row]),
            hla_sigma_deg=math.degrees(sigmas[row, 0]),
            vla_sigma_deg=math.degrees(sigmas[row, 1]),
        )
        status = _judge(track, speed_mps, limits)
        if status == "ok":
            if best is not None and _apart(best, track) <= limits.rival_deg:
                continue  # the same flight, a spot more or less
            ratio, sigma = _own_speed(camera, spots, index, params[row], speed_mps)
            track = replace(track, speed_ratio=ratio, speed_sigma=sigma)
            blooms = track.width_ratio > limits.max_width_ratio
            if blooms and not (
                sigma <= limits.bloom_max_speed_sigma
                and abs(ratio - 1.0) <= limits.bloom_speed_tolerance
            ):
                closest = closest or replace(track, status="too_wide")
                continue
            if sigma > limits.max_speed_sigma:
                # It may be the ball: neither passed over for a worse flight that
                # happens to have a speed, nor ignored beside one as good.
                if best is not None:
                    return replace(best, status="two_flights", accepted=False)
                return replace(track, status="speed_unknown")
            elif abs(ratio - 1.0) > max(limits.speed_tolerance, 2.0 * sigma):
                status = "other_speed"
        if status == "ok" and follows_the_shaft(
            frames, timestamps_ns, trigger_index, ball, camera, speed_mps, tuple(params[row])
        ):
            status = "follows_the_shaft"
        track = replace(track, status=status, accepted=status == "ok")
        if closest is None:
            closest = track
        if not track.accepted:
            continue
        if best is not None:
            return replace(best, status="two_flights", accepted=False)
        best = track
    return best or closest


def _apart(one: SpotTrack, other: SpotTrack) -> float:
    return math.hypot(one.hla_deg - other.hla_deg, one.vla_deg - other.vla_deg)
