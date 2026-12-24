"""Tell a flight that follows the club's shaft from one that follows the ball.

Round of 2026-12-24: three shots of 37 were sent 14 to 24 degrees off (#23, #29 and
#55). The lamp shines off the shaft of the club following through, as bright as the ball
and in some light broken into ball-sized spots, and the flight ran up it.

A ball stands alone in the picture. A shaft goes on past any point of it, both ways, in
one straight line. So in each frame the flight's own point is asked: does some direction
have a bright (or dark) ridge on both sides of it, from about a ball's width out to three?
On that round's 38 read flights the three wrong ones had such a line in 4 to 6 frames;
the others had none, but for one with 1 and one with 2 (the club just behind the ball).
"""

from __future__ import annotations

import numpy as np
from scipy import ndimage

QUIET_FRAMES = 12
FRAMES = (2, 12)  # from the trigger
MIN_TRAVEL_M = 0.10  # nearer, the club is beside the ball anyway
# The stretch looked along on each side of the point, in ball radii, and how far to
# either side of it the ridge must fall away.
NEAR_RADII, FAR_RADII = 2.2, 6.0
SIDE_RADII, SIDE_MIN_PX = 1.6, 4.0
MIN_RADIUS_PX = 1.6
DIRECTIONS = np.radians(np.arange(0, 180, 5.0))
# A ridge: its middle this many noises above its sides, and above both along this share.
RIDGE_NOISE_K = 3.0
RIDGE_MIN_SHARE = 0.8
# A flight with a line through it in this many frames is the shaft's.
MAX_LINE_FRAMES = 2


def on_a_line(change: np.ndarray, u: float, v: float, radius: float) -> bool:
    """Whether a straight ridge runs through (u, v) and on past it, both ways."""
    along = np.arange(NEAR_RADII * radius, FAR_RADII * radius, 1.0)
    side = max(SIDE_RADII * radius, SIDE_MIN_PX)
    cos, sin = np.cos(DIRECTIONS)[:, None], np.sin(DIRECTIONS)[:, None]
    strength = np.full(len(DIRECTIONS), np.inf)
    share = np.ones(len(DIRECTIONS))
    for way in (1.0, -1.0):
        x, y = u + way * along * cos, v + way * along * sin
        middle, left, right = (
            ndimage.map_coordinates(change, [y + off * cos, x - off * sin], order=1, mode="nearest")
            for off in (0.0, side, -side)
        )
        strength = np.minimum(strength, np.median(middle - 0.5 * (left + right), axis=1))
        share = np.minimum(share, (middle > np.maximum(left, right)).mean(axis=1))
    sample = change[::3, ::3]
    noise = max(1.4826 * float(np.median(np.abs(sample - np.median(sample)))), 1e-3)
    return bool(((strength > RIDGE_NOISE_K * noise) & (share >= RIDGE_MIN_SHARE)).any())


def line_frames(  # pylint: disable=too-many-arguments,too-many-locals
    frames: np.ndarray,
    timestamps_ns: np.ndarray,
    trigger_index: int,
    ball,
    camera,
    speed_mps: float,
    flight: tuple[float, float, float],
) -> int:
    """In how many frames a line runs through this flight's point. ``flight`` is its
    (hla, vla, impact) in radians and seconds from the trigger frame."""
    hla, vla, impact = flight
    index = np.arange(trigger_index + FRAMES[0], min(trigger_index + FRAMES[1] + 1, len(frames)))
    times = (timestamps_ns[index].astype(np.int64) - int(timestamps_ns[trigger_index])) / 1e9
    u, v, _travel = camera.flight(np.array(hla), np.array(vla), np.array(impact), times, speed_mps)
    travel = speed_mps * (times - impact)
    _count, height, width = frames.shape
    seen = (travel >= MIN_TRAVEL_M) & (u > 5) & (u < width - 5) & (v > 5) & (v < height - 5)
    quiet = np.median(frames[:QUIET_FRAMES], axis=0).astype(np.float32)
    count = 0
    for k, x, y, flown in zip(index[seen], u[seen], v[seen], travel[seen]):
        change = ndimage.gaussian_filter(np.abs(frames[k].astype(np.float32) - quiet), 0.7)
        radius = ball.diameter_px * camera.ball_y / (camera.ball_y + flown) / 2.0
        count += on_a_line(change, float(x), float(y), max(radius, MIN_RADIUS_PX))
    return count


def follows_the_shaft(*args) -> bool:
    """Whether a flight (as for ``line_frames``) is the shaft's, not the ball's."""
    return line_frames(*args) > MAX_LINE_FRAMES
