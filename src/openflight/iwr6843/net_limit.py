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
  A ball that really hits a net there stops within a few tens of cm, so a
  clean line ``OVERRUN_PAST_NET_M`` beyond the Net means the Net is wrong.
- ``NetWatch`` keeps the session's line ends, tells the recorder (and the
  kiosk) when the Net looks wrong, and after a few overruns stops capping the
  search for the session, which also saves the second search.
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
# How far past the Net itself a clean ball line has to run to prove it wrong:
# a real net or screen stops the ball within a few tens of cm.
OVERRUN_PAST_NET_M = 0.25
# A line that ends this close to the limit was (probably) cut by it.
LIMIT_TOUCH_M = 0.15
# A limit this close to the top of the capture window trims a frame or two of
# ball line at most, so no second search is made for it.
NEAR_TOP_M = 0.25
# Overruns among the last ``NetWatch.window`` credible swings before the
# session stops capping the search.
OVERRUNS_TO_IGNORE = 3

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


def reached_net(limit: NetLimit) -> bool:
    """Whether a clean ball line was seen at or past the Net itself."""
    if limit.net_range_m is None:
        return False
    end = limit.open_line_end_m if limit.open_line_end_m is not None else limit.line_end_m
    return end is not None and end >= limit.net_range_m


class NetWatch:
    """The session's view of whether the Setup Net cuts the ball line.

    Fed one ``NetLimit`` per swing with whether its ball was credible. A new
    Net value (the user fixed Setup) starts over.
    """

    def __init__(self, window: int = 8, overruns_to_ignore: int = OVERRUNS_TO_IGNORE):
        self.window = window
        self.overruns_to_ignore = overruns_to_ignore
        self.net_range_m: float | None = None
        self._recent: deque[NetLimit] = deque(maxlen=window)
        self._ends: list[float] = []
        self._reaching_shown = False

    def _reset_for(self, net_range_m: float | None) -> None:
        if net_range_m != self.net_range_m:
            self.net_range_m = net_range_m
            self._recent.clear()
            self._ends.clear()
            self._reaching_shown = False

    def net_for_search(self, net_range_m: float | None) -> float | None:
        """The Net to give the ball search: None once this session proved it wrong."""
        self._reset_for(net_range_m)
        return None if self.ignored else net_range_m

    @property
    def ignored(self) -> bool:
        """Whether enough clean ball lines ran past this Net to stop using it."""
        overruns = sum(1 for limit in self._recent if limit.status == STATUS_OVERRUN)
        return self.net_range_m is not None and overruns >= self.overruns_to_ignore

    def observe(self, limit: NetLimit | None, credible: bool) -> None:
        """Note one swing; only credible balls count."""
        if limit is None or not credible:
            return
        self._reset_for(limit.net_range_m)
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

        The text only changes when the finding does (the reach is rounded to
        half a metre), so the log does not repeat it on every swing.
        """
        net = self.net_range_m
        if net is None or not self._recent:
            return None
        reach = self.ball_line_reach_m()
        reach_text = "" if reach is None else f" (ball lines reach about {round(reach * 2) / 2:.1f} m)"
        statuses = [limit.status for limit in self._recent]
        if statuses[-1] == STATUS_TOO_SHORT:
            return (
                f"Setup Net {net:.2f} m is too short to be radar-to-screen{reach_text}:"
                " the radar ignores it. Set Net to the radar-to-screen distance."
            )
        overruns = statuses.count(STATUS_OVERRUN)
        if self.ignored or overruns * 2 >= len(statuses) >= 2:
            return (
                f"Ball lines run past the Setup Net {net:.2f} m{reach_text}:"
                " the radar ignores it. Set Net to the radar-to-screen distance."
            )
        reaching = sum(1 for limit in self._recent if reached_net(limit))
        # shown from 60 % of recent lines, kept down to 40 %, so it does not flicker
        share = 3 if not self._reaching_shown else 2
        self._reaching_shown = len(statuses) >= 4 and reaching * 5 >= len(statuses) * share
        if self._reaching_shown:
            return (
                f"Most ball lines reach the Setup Net ({net:.2f} m){reach_text}:"
                " check that Net is the radar-to-screen distance."
            )
        return None
