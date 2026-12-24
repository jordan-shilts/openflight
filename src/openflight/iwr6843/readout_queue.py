"""Keep a swing made while the TI radar is still reading out the last one.

The camera re-arms 2.0 s after a trigger (its motion cooldown), but the TI
radar refuses a trigger until the last swing's dump is over: 2.41 s on the
ball profile, 3.6 s when a dump runs long. A swing in that gap used to get a
camera clip and nothing else: no radar row, no shot, no word on the screen
(five such clips in the rounds of 2026-12-06 to 2026-12-19, 2.05-2.31 s after
the trigger before).

``ReadoutQueue`` stands in front of ``IWR6843CaptureMonitor`` on the camera's
trigger path. A trigger the TI takes goes to the TI as before. A trigger it
refuses because a dump is in flight becomes a capture without the TI
(``raw=None``, error ``TI_BUSY_ERROR``), which ``RadarWorker.measure`` turns
into a camera + OPS243 shot, or says why it could not.

Captures come out in trigger order, numbered as they come out, so each
camera trigger gets one ``RADAR #n``. A capture without the TI is held
``hold_s`` after its trigger, long enough for the OPS243's own dump (1.9 s)
and the camera clip, as a TI dump would be.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import time
from collections import deque
from typing import Callable

from openflight.iwr6843.monitor import IWR6843Capture

logger = logging.getLogger(__name__)

# The error on a capture made for a swing the TI refused while reading out.
TI_BUSY_ERROR = "TI radar still reading the last swing"
# The error on a capture made for a swing the speed radar started: the Pi hears of it
# some 50 ms after the hit, when the TI would record only the end of the flight.
RADAR_START_ERROR = "started by the speed radar, too late for the TI radar"
# About an OPS243 dump plus its processing: the speed radar's reading of the
# swing, when it took it, is in by then (RadarWorker waits up to 1 s more).
DEFAULT_HOLD_S = 2.0
# A TI edge with no capture after this long is forgotten, so it can never hold
# the swings after it back for good.
MAX_PENDING_S = 30.0
# How long one look at the TI's captures lasts.
POLL_S = 0.1


class ReadoutQueue:
    """The TI capture monitor, plus a capture for each swing it was too busy for.

    Has the parts of ``IWR6843CaptureMonitor`` the recorder uses (``port``,
    ``trigger_input_active``, ``capture_busy``, ``notify_trigger``,
    ``capture_for_shot``, ``stop``) and counts the swings it kept
    (``busy_swings``).
    """

    def __init__(
        self,
        monitor,
        *,
        hold_s: float = DEFAULT_HOLD_S,
        debounce_s: float = 0.1,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        log: Callable[[str], None] | None = None,
    ):
        self._monitor = monitor
        self.hold_s = hold_s
        self._debounce_s = debounce_s
        self._clock = clock
        self._wall_clock = wall_clock
        self._log = log or logger.info
        self._lock = threading.Lock()
        # Edges the TI took whose capture has not come out of it yet.
        self._ti_edges: deque[float] = deque()
        # Captures taken from the TI, waiting for an older stand-in to go first.
        self._ti_ready: deque[IWR6843Capture] = deque()
        # (due on ``clock``, capture) for swings the TI refused while busy.
        self._stand_ins: deque[tuple[float, IWR6843Capture]] = deque()
        self._last_edge = float("-inf")
        self._handed_out = 0
        self._stopped = False
        self.busy_swings = 0

    # -- what the recorder reads of the monitor ------------------------------

    @property
    def port(self) -> str:
        """The TI's serial port."""
        return self._monitor.port

    @property
    def trigger_input_active(self) -> bool | None:
        """The TI monitor's trigger input level (sound sensor rigs)."""
        return getattr(self._monitor, "trigger_input_active", None)

    @property
    def capture_busy(self) -> bool:
        """Whether the TI is reading out a dump right now."""
        return bool(getattr(self._monitor, "capture_busy", False))

    # -- the trigger path ----------------------------------------------------

    def notify_trigger(self, timestamp: float | None = None) -> bool:
        """A camera trigger: to the TI, or a capture without it while the TI reads out.

        False only when nothing will come of the trigger: an echo of the swing
        just taken, a TI that is not armed (starting or stopping), or after
        ``stop``.
        """
        edge = self._wall_clock() if timestamp is None else float(timestamp)
        with self._lock:
            if self._stopped or 0.0 <= edge - self._last_edge < self._debounce_s:
                return False
        if self._ti_takes(edge):
            return True
        if not self.capture_busy:
            # Refused, yet idle: the dump ended in between, so the TI takes it
            # now. A TI that is not armed refuses again.
            return self._ti_takes(edge)
        with self._lock:
            if self._stopped:
                return False
            self._stand_in(edge, TI_BUSY_ERROR)
            self.busy_swings += 1
        self._log(
            "TRIGGER during the TI readout: the TI radar is still reading the last swing,"
            " so the camera (and the speed radar, if it is ready) measure this one"
        )
        return True

    def radar_started(self, timestamp: float) -> bool:
        """A swing the speed radar started (``RADAR_START_ERROR``): a capture
        without the TI, which stays free for the next one. False after ``stop``."""
        with self._lock:
            if self._stopped:
                return False
            self._stand_in(float(timestamp), RADAR_START_ERROR)
        return True

    def _stand_in(self, edge: float, error: str) -> None:
        """Queue a capture without the TI (caller holds the lock)."""
        self._last_edge = edge
        capture = IWR6843Capture(
            sequence=0,  # numbered when it comes out
            trigger_timestamp=edge,
            completed_timestamp=edge,
            dump_duration_s=0.0,
            raw=None,
            path=None,
            error=error,
            trigger_monotonic=self._clock(),
        )
        self._stand_ins.append((self._clock() + self.hold_s, capture))

    def clock_moved(self) -> None:
        """The wall clock was stepped: the last edge's wall stamp means nothing now."""
        with self._lock:
            self._last_edge = float("-inf")
        moved = getattr(self._monitor, "clock_moved", None)
        if moved is not None:
            moved()

    def _ti_takes(self, edge: float) -> bool:
        """Offer an edge to the TI; True when it reads the swing out."""
        # Noted first: a dump that fails at once must find its edge here, or
        # the edge would hold later swings back until MAX_PENDING_S.
        with self._lock:
            self._ti_edges.append(edge)
        if self._monitor.notify_trigger(edge):
            with self._lock:
                self._last_edge = edge
            return True
        with self._lock:
            if edge in self._ti_edges:
                self._ti_edges.remove(edge)
        return False

    # -- the radar worker's side ---------------------------------------------

    def capture_for_shot(
        self, impact_timestamp: float | None = None, *, timeout_s: float = 12.0
    ) -> IWR6843Capture | None:
        """The next capture in trigger order, or None after ``timeout_s``.

        ``impact_timestamp`` is ignored: the camera-triggered recorder takes
        captures in order.
        """
        del impact_timestamp
        deadline = self._clock() + timeout_s
        look_s = 0.0
        while True:
            self._pull(look_s)
            with self._lock:
                capture, wait_s = self._next(self._clock())
                if capture is not None:
                    return self._number(capture)
                if self._stopped and not self._stand_ins and not self._ti_ready:
                    return None
            remaining = deadline - self._clock()
            if remaining <= 0:
                return None
            look_s = min(remaining, POLL_S if wait_s is None else max(0.0, min(wait_s, POLL_S)))

    def _pull(self, timeout_s: float) -> None:
        """Take the TI's next capture, waiting up to ``timeout_s`` for it."""
        from_ti = self._monitor.capture_for_shot(None, timeout_s=timeout_s)
        if from_ti is None:
            return
        with self._lock:
            try:
                self._ti_edges.remove(from_ti.trigger_timestamp)
            except ValueError:
                pass  # an edge that did not come through here (sound sensor)
            self._ti_ready.append(from_ti)

    def _next(self, now: float) -> tuple[IWR6843Capture | None, float | None]:
        """The capture to hand out now, else (None, seconds until a stand-in is due).

        Caller holds the lock. The oldest swing goes first: a TI capture
        waits for an older stand-in, a stand-in for an older TI dump still
        being read.
        """
        cutoff = self._wall_clock() - MAX_PENDING_S
        while self._ti_edges and self._ti_edges[0] < cutoff:
            stale = self._ti_edges.popleft()
            logger.warning("[READOUT] No TI capture came for the edge at %.3f; going on", stale)
        if self._stand_ins:
            due, stand_in = self._stand_ins[0]
            older_ti = (
                self._ti_ready and self._ti_ready[0].trigger_timestamp < stand_in.trigger_timestamp
            ) or (self._ti_edges and self._ti_edges[0] < stand_in.trigger_timestamp)
            if not older_ti:
                if due <= now or self._stopped:
                    self._stand_ins.popleft()
                    return stand_in, None
                return None, due - now  # every TI capture is newer: it waits too
        if self._ti_ready:
            return self._ti_ready.popleft(), None
        return None, None

    def _number(self, capture: IWR6843Capture) -> IWR6843Capture:
        """Number a capture as it comes out (caller holds the lock)."""
        self._handed_out += 1
        if capture.sequence == self._handed_out:
            return capture
        return dataclasses.replace(capture, sequence=self._handed_out)

    def stop(self) -> None:
        """Stop the TI monitor; swings already kept still come out."""
        with self._lock:
            self._stopped = True
            self._ti_edges.clear()
        self._monitor.stop()


__all__ = ["DEFAULT_HOLD_S", "RADAR_START_ERROR", "ReadoutQueue", "TI_BUSY_ERROR"]
