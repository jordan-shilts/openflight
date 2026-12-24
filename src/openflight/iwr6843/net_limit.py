"""Where the TI ball search stops, and how a wrong Setup "Net" is caught.

Setup's Net is the distance from the radar board to the net or screen. The
ball search stops ``NET_MARGIN_M`` short of it, so a ball riding up the net
never bends the angle fits. Read as anything else (ball-to-screen is the
usual mix-up) it cuts the ball line off before the ball is far enough out to
be told from the clubhead, and the radar quietly gives no direction: on
2026-12-19 and 2026-12-23 a Net of 3.05 m (10 ft, ball to screen) capped the
search at 2.80 m while the ball line runs from 2.25 m to the end of the
capture window (4.4-4.6 m), and the TI gave 2 directions in 220 swings.

So the Net is a trim, never a switch:

- ``search_limit`` ignores a Net that leaves less than ``MIN_BALL_LINE_M`` of
  ball line past the first ball gate (and past the ball itself).
- ``shot.process_dump`` searches again without the limit when the ball line
  it found ends at the limit (or no clean line was found under it), and takes
  the open line when it is a clean ball that runs well past the Net itself
  (or past the limit, when only slower clubhead clutter was left under it).
  A ball that really hits a net stops within its give, so a clean, straight
  line ``OVERRUN_PAST_NET_M`` beyond the Net means the Net is wrong.
- ``NetWatch`` keeps the session's line ends, tells the recorder (and the
  kiosk) when the Net looks wrong, and while most recent balls overrun it
  stops capping the search, which also saves the second search. It keeps
  watching the uncapped lines and uses the Net again once balls stop at it.
"""

from __future__ import annotations

import statistics
from collections import deque
from dataclasses import asdict, dataclass

from openflight.iwr6843.tracking import BALL_GATES_M, BallTrack, Geometry

NET_MARGIN_M = 0.25
# The ball line needs about this much range past the first ball gate to be a
# ball (tracking.ball_like wants >= 12 ms of span: 0.86 m at 160 mph).
MIN_BALL_LINE_M = 1.0
# A Net nearer than this past the resting ball cannot be a net the ball flies into.
MIN_NET_PAST_BALL_M = 1.5
# How far past the Net itself a clean ball line has to run to prove it wrong.
# A real net or screen stops the ball within its give (a hanging net 0.2-0.5 m),
# and the straight fit through a ball slowing in it overshoots the stop, so
# 0.25 m let a correct Net be switched off. 2026-12-23 wrong Nets: the ball
# still flies 0.6-0.9 m past a 3.63 m Net.
OVERRUN_PAST_NET_M = 0.6
# A line that ends this close to the limit was (probably) cut by it.
LIMIT_TOUCH_M = 0.15
# A limit this close to the top of the capture window trims a frame or two of
# ball line at most, so no second search is made for it.
NEAR_TOP_M = 0.25
# The session stops capping the search when more than half of the last
# ``NetWatch.window`` credible swings (at least this many) ran past the Net,
# and starts again when they no longer do.
MIN_SWINGS_TO_IGNORE = 4

STATUS_NO_NET = "no_net"
STATUS_TOO_SHORT = "net_too_short"
STATUS_NET = "net"
STATUS_OVERRUN = "net_overrun"
STATUS_CUT = "net_cut_ball"
STATUS_SESSION_IGNORED = "net_ignored_for_session"


@dataclass
class NetLimit:
    """How one swing's ball search used the Setup Net."""

    net_range_m: float | None
    search_limit_m: float | None
    status: str
    line_end_m: float | None = None
    capped_line_end_m: float | None = None
    # where a clean ball line ends when the whole window is searched (only
    # searched when the limit is well inside the window)
    open_line_end_m: float | None = None
    # radial speed of the line kept (m/s); a slow ball's line can end short
    # of the Net without saying anything about the Net
    ball_speed_ms: float | None = None

    def to_dict(self) -> dict:
        """JSON-ready record for the session log."""
        out = asdict(self)
        for key, value in out.items():
            if isinstance(value, float):
                out[key] = round(value, 3)
        return out


def search_limit(
    net_range_m: float | None,
    tee_range_m: float | None,
    *,
    gate_start_m: float = BALL_GATES_M[0][0],
) -> tuple[float | None, str]:
    """(range the ball search stops at or None for the whole window, status)."""
    if not net_range_m:
        return None, STATUS_NO_NET
    limit = net_range_m - NET_MARGIN_M
    floor = gate_start_m + MIN_BALL_LINE_M
    if tee_range_m is not None:
        floor = max(floor, tee_range_m + MIN_NET_PAST_BALL_M - NET_MARGIN_M)
    if limit < floor:
        return None, STATUS_TOO_SHORT
    return limit, STATUS_NET


def line_end_m(track: BallTrack | None, range_res_m: float) -> float | None:
    """Range of a track's last point (raw radar range, as the limit is)."""
    if track is None:
        return None
    return track.range_at(track.t_last, range_res_m)


def window_top_m(geo: Geometry) -> float:
    """Farthest raw range any frame of this capture stores (a peak needs 2 bins of room)."""
    res = geo.range_res_m
    if geo.range_bin_starts is None:
        return (geo.range_bin_start + geo.n_samples - 2) * res
    return max(
        (geo.frame_bin_start(frame) + geo.frame_bin_count(frame) - 2) * res
        for frame in range(geo.n_frames)
    )


def ran_past_net(limit: NetLimit) -> bool | None:
    """Whether this swing's ball line ran well past the Net: True, False, or None (says nothing).

    While the session ignores the Net the whole window is searched, so the
    line end tells whether balls still fly past the Net, or now stop at it.
    Only a fast ball's short line counts as stopping: wedges' lines often
    end early because their echo fades or the capture ends (2026-12-23 range:
    sand wedges ended at 3.6-3.7 m with nothing there).
    """
    if limit.status == STATUS_OVERRUN:
        return True
    if limit.status != STATUS_SESSION_IGNORED:
        return False
    end = limit.open_line_end_m if limit.open_line_end_m is not None else limit.line_end_m
    if limit.net_range_m is None or end is None:
        return None
    if end >= limit.net_range_m + OVERRUN_PAST_NET_M:
        return True
    if limit.ball_speed_ms is not None and limit.ball_speed_ms >= STOP_EVIDENCE_MIN_MS:
        return False
    return None


# a ball at least this fast (radial, about 110 mph) flies through the whole
# window in free flight, so its line ending at the Net means the Net stops it
STOP_EVIDENCE_MIN_MS = 50.0


class NetWatch:
    """The session's view of whether the Setup Net cuts the ball line.

    Fed one ``NetLimit`` per swing with whether its ball was credible,
    including swings searched without the Net because the session ignores it,
    so a Net that turns out right again (balls stop at it) is used again. A
    new Net value (the user fixed Setup) starts over.
    """

    def __init__(self, window: int = 8, min_swings: int = MIN_SWINGS_TO_IGNORE):
        self.window = window
        self.min_swings = min_swings
        self.net_range_m: float | None = None
        self._recent: deque[NetLimit] = deque(maxlen=window)
        self._ends: list[float] = []

    def _reset_for(self, net_range_m: float | None) -> None:
        if net_range_m != self.net_range_m:
            self.net_range_m = net_range_m
            self._recent.clear()
            self._ends.clear()

    def net_for_search(self, net_range_m: float | None) -> float | None:
        """The Net to give the ball search: None while this session shows it wrong."""
        self._reset_for(net_range_m)
        return None if self.ignored else net_range_m

    @property
    def ignored(self) -> bool:
        """Whether most recent clean ball lines ran well past this Net."""
        if self.net_range_m is None or len(self._recent) < self.min_swings:
            return False
        overruns = sum(1 for limit in self._recent if ran_past_net(limit))
        return overruns * 2 > len(self._recent)

    def observe(self, limit: NetLimit | None, credible: bool) -> None:
        """Note one swing; only credible balls count."""
        if limit is None or not credible:
            return
        self._reset_for(limit.net_range_m)
        if ran_past_net(limit) is None:
            return  # an ignored swing whose line says nothing about the Net
        self._recent.append(limit)
        end = limit.open_line_end_m if limit.open_line_end_m is not None else limit.line_end_m
        if end is not None:
            self._ends.append(end)

    def ball_line_reach_m(self) -> float | None:
        """Median end of this Net's credible ball lines (>= 3 of them), raw radar range.

        On fast shots the line ends where the capture window ends (about
        4.6 m), so this is a lower bound for where the ball stops.
        """
        if len(self._ends) < 3:
            return None
        return statistics.median(self._ends)

    def notice(self) -> str | None:
        """One line for the log and the kiosk when the Net looks wrong, else None.

        Reaching the Net is normal (the ball hits it), so only a Net that is
        too short to be radar-to-screen, or one most balls fly well past, is
        reported. The text only changes when the finding does (the reach is
        rounded to half a metre), so the log does not repeat it on every swing.
        """
        net = self.net_range_m
        if net is None or not self._recent:
            return None
        reach = self.ball_line_reach_m()
        reach_text = (
            "" if reach is None else f" (ball lines reach about {round(reach * 2) / 2:.1f} m)"
        )
        if self._recent[-1].status == STATUS_TOO_SHORT:
            return (
                f"Setup Net {net:.2f} m is too short to be radar-to-screen{reach_text}:"
                " the radar ignores it. Set Net to the radar-to-screen distance."
            )
        if self.ignored:
            return (
                f"Ball lines run past the Setup Net {net:.2f} m{reach_text}:"
                " the radar ignores it. Set Net to the radar-to-screen distance."
            )
        return None
