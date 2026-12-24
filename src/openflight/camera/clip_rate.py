"""Read a clip from a faster camera with rules that count frames.

The clip check, the ball's size and the flight fit were tuned on clips at about 230
frames a second, and many of their rules count frames: seen in 7 of them, gone within 4,
still for 30. At twice the rate the same counts mean half the time, and in simulation the
clip check then lost half the strikes it had found.

So a clip at twice the rate is read as what it is: two clips at the usual rate, taken a
half step apart. Every rule holds for each of them as it was tuned. The clip check reads
the one with the trigger frame in it, and the flight fit reads both
(``flight_fit.finish_launch``). A clip at the usual rate has one look: itself.
"""

from __future__ import annotations

import numpy as np

# The rate the rules were tuned at: what the camera delivers when asked for 240.
RULES_FPS = 230.0


def look_count(timestamps_ns: np.ndarray | None) -> int:
    """How many clips at the usual rate a clip holds; 1 without usable timestamps."""
    if timestamps_ns is None or np.ndim(timestamps_ns) != 1 or len(timestamps_ns) < 2:
        return 1
    # the median: a dropped frame or two does not change the rate
    interval_s = float(np.median(np.diff(np.asarray(timestamps_ns).astype(np.int64)))) / 1e9
    if interval_s <= 0:
        return 1
    return max(1, round(1.0 / (RULES_FPS * interval_s)))


def look_start(trigger_index: int, looks: int, look: int = 0) -> int:
    """The clip's first frame in a look. Look 0 has the trigger frame in it, look 1
    the frame after it, and so on."""
    return (trigger_index + look) % looks


def one_look(
    frames: np.ndarray, timestamps_ns: np.ndarray, trigger_index: int, looks: int, look: int = 0
) -> tuple[np.ndarray, np.ndarray, int]:
    """One look at a clip: its frames, timestamps and trigger index. Nothing is copied."""
    start = look_start(trigger_index, looks, look)
    return frames[start::looks], timestamps_ns[start::looks], (trigger_index + look) // looks
