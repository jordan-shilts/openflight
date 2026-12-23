"""What was selected at the moment of a swing.

A swing reaches the kiosk seconds after it was made: the radar's readout alone
takes about seven. A club or player picked in that time is for the next shot,
so the one in play when the ball was hit is looked up here.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Generic, List, Tuple, TypeVar

T = TypeVar("T")

# The oldest swing that can be looked up: well past the readout, the analysis
# and the recorder's retries while the kiosk restarts.
MAX_SWING_AGE_S = 120.0


class SelectionHistory(Generic[T]):
    """The recent values of one selection, and when each was picked.

    Timed on the monotonic clock: the Pi's own clock can jump when it is set.
    """

    def __init__(self, initial: T, *, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._picks: List[Tuple[float, T]] = [(clock(), initial)]

    def record(self, value: T) -> None:
        """Note a pick, and forget those too old to be asked for."""
        now = self._clock()
        with self._lock:
            self._picks.append((now, value))
            while len(self._picks) > 1 and self._picks[1][0] <= now - MAX_SWING_AGE_S:
                self._picks.pop(0)

    def at(self, age_s: float) -> T:
        """What was selected ``age_s`` seconds ago; the oldest known before that."""
        when = self._clock() - age_s
        with self._lock:
            for picked_at, value in reversed(self._picks):
                if picked_at <= when:
                    return value
            return self._picks[0][1]
