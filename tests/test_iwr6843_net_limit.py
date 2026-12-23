"""A wrong Setup Net trims the TI ball search at most; it never switches the radar off.

2026-12-19 and 2026-12-23: Net 3.05 m (ball to screen, entered where the
radar-to-screen distance belongs) capped the ball search at 2.80 m, and the
TI gave 2 directions in 220 swings.
"""

from __future__ import annotations

import numpy as np
import pytest
from test_iwr6843_pipeline import RADAR_HEIGHT_M, synth_shot

from openflight.iwr6843 import Calibration, net_limit, process_dump
from openflight.iwr6843.net_limit import NetLimit, NetWatch, search_limit
from openflight.iwr6843.shot import _past_net
from openflight.iwr6843.tracking import BallTrack
from openflight.measuring_status import MeasuringStatus, parse_report


@pytest.fixture(name="cal")
def _cal():
    cal = Calibration.identity()
    cal.tilt_rad = np.radians(10.4)
    cal.tee_range_m = 1.5
    cal.tee_ball_height_m = RADAR_HEIGHT_M
    cal.meta["radar_height_m"] = RADAR_HEIGHT_M
    return cal


def test_no_net_searches_the_whole_window():
    assert search_limit(None, 1.57) == (None, net_limit.STATUS_NO_NET)


def test_ball_to_screen_entered_as_net_is_ignored():
    # 2026-12-23: Net 3.0478 m, ball 1.5747 m from the radar
    assert search_limit(3.0478, 1.5747) == (None, net_limit.STATUS_TOO_SHORT)


def test_a_plausible_net_still_limits_the_search():
    limit, status = search_limit(4.62, 1.5747)
    assert status == net_limit.STATUS_NET
    assert limit == pytest.approx(4.37)


def test_net_must_leave_room_past_the_ball():
    # far enough past the first ball gate, but not 1.5 m past a ball at 2.4 m
    assert search_limit(3.6, 2.4)[1] == net_limit.STATUS_TOO_SHORT
    assert search_limit(3.6, 1.5)[1] == net_limit.STATUS_NET


def test_too_short_net_finds_the_same_ball_as_no_net(cal):
    raw = synth_shot(speed_ms=45.0, launch_deg=12.0)
    open_shot = process_dump(raw, cal, coherent_loops=1, two_ray=False)
    short = process_dump(raw, cal, coherent_loops=1, two_ray=False, net_range_m=3.0)
    assert short.net_limit.status == net_limit.STATUS_TOO_SHORT
    assert short.net_limit.search_limit_m is None
    assert short.track.speed_ms == pytest.approx(open_shot.track.speed_ms)
    assert short.net_limit.line_end_m == pytest.approx(open_shot.net_limit.line_end_m)


def test_ball_line_past_a_wrong_net_overrules_it(cal):
    raw = synth_shot(speed_ms=45.0, launch_deg=12.0)
    open_shot = process_dump(raw, cal, coherent_loops=1, two_ray=False)
    assert open_shot.net_limit.line_end_m > 3.9
    shot = process_dump(raw, cal, coherent_loops=1, two_ray=False, net_range_m=3.6)
    assert shot.net_limit.status == net_limit.STATUS_OVERRUN
    assert shot.net_limit.capped_line_end_m <= 3.35 + 1e-6
    assert shot.track.speed_ms == pytest.approx(open_shot.track.speed_ms)
    assert shot.to_dict()["net_limit"]["status"] == net_limit.STATUS_OVERRUN


def test_a_net_past_the_ball_line_changes_nothing(cal):
    raw = synth_shot(speed_ms=45.0, launch_deg=12.0)
    open_shot = process_dump(raw, cal, coherent_loops=1, two_ray=False)
    shot = process_dump(raw, cal, coherent_loops=1, two_ray=False, net_range_m=6.5)
    assert shot.net_limit.status == net_limit.STATUS_NET
    assert shot.track.speed_ms == pytest.approx(open_shot.track.speed_ms)


def _track(speed_ms, end_m, *, inliers=80, rms=0.2, low=False, res=0.046875):
    t0, t1 = 0.005, 0.040
    slope = speed_ms / res
    return BallTrack(
        speed_ms=speed_ms,
        slope_bins=slope,
        intercept_bins=end_m / res - slope * t1,
        rms_bins=rms,
        n_inliers=inliers,
        t_first=t0,
        t_last=t1,
        low_confidence=low,
    )


RES = 0.046875


def test_clutter_under_the_limit_loses_to_the_ball_past_it():
    clutter = _track(28.0, 3.30)  # 63 mph clubhead line, clean
    ball = _track(65.0, 4.20)
    assert _past_net(ball, clutter, RES, 3.38, 3.63) == net_limit.STATUS_OVERRUN
    # net 4.4: the ball line stops short of the net but the limit cut it
    assert _past_net(ball, clutter, RES, 4.15 - 0.2, 4.4) == net_limit.STATUS_CUT


def test_slower_line_past_the_net_does_not_replace_the_ball():
    ball = _track(65.0, 3.35)
    riding_up_the_net = _track(20.0, 4.3)
    assert _past_net(riding_up_the_net, ball, RES, 3.38, 3.63) is None


def test_same_ball_cut_by_the_limit_only_overrules_well_past_the_net():
    capped = _track(65.0, 3.30)
    longer = _track(65.5, 3.70)  # inside net + 0.25
    assert _past_net(longer, capped, RES, 3.38, 3.63) is None
    assert _past_net(_track(65.5, 3.95), capped, RES, 3.38, 3.63) == net_limit.STATUS_OVERRUN


def test_ragged_open_line_never_overrules():
    capped = _track(28.0, 3.30)
    ragged = _track(65.0, 4.4, inliers=10, rms=0.8)
    assert _past_net(ragged, capped, RES, 3.38, 3.63) is None


def _limit(status, net=3.63, end=4.4, limit=3.38, open_end=None):
    return NetLimit(
        net_range_m=net,
        search_limit_m=limit,
        status=status,
        line_end_m=end,
        open_line_end_m=open_end,
    )


def test_watch_stops_using_a_net_the_ball_keeps_running_past():
    watch = NetWatch()
    assert watch.net_for_search(3.63) == 3.63
    for _ in range(2):
        watch.observe(_limit(net_limit.STATUS_OVERRUN), credible=True)
    assert watch.net_for_search(3.63) == 3.63
    watch.observe(_limit(net_limit.STATUS_OVERRUN), credible=True)
    assert watch.ignored
    assert watch.net_for_search(3.63) is None
    assert "run past the Setup Net 3.63 m" in watch.notice()
    # the user fixes Setup: start over with the new value
    assert watch.net_for_search(4.6) == 4.6
    assert watch.notice() is None


def test_watch_ignores_balls_it_cannot_trust():
    watch = NetWatch()
    watch.net_for_search(3.63)
    for _ in range(5):
        watch.observe(_limit(net_limit.STATUS_OVERRUN), credible=False)
    assert not watch.ignored
    assert watch.notice() is None


def test_watch_says_so_when_the_net_is_too_short():
    watch = NetWatch()
    watch.net_for_search(3.0478)
    for end in (4.4, 4.5, 4.45):
        watch.observe(
            _limit(net_limit.STATUS_TOO_SHORT, net=3.0478, end=end, limit=None), credible=True
        )
    notice = watch.notice()
    assert "Setup Net 3.05 m is too short" in notice
    assert "about 4.5 m" in notice


def test_watch_flags_ball_lines_that_reach_the_net():
    watch = NetWatch()
    watch.net_for_search(4.4)
    for _ in range(4):
        watch.observe(
            _limit(net_limit.STATUS_NET, net=4.4, end=4.10, limit=4.15, open_end=4.45),
            credible=True,
        )
    assert "reach the Setup Net (4.40 m)" in watch.notice()


def test_correct_net_raises_no_notice():
    watch = NetWatch()
    watch.net_for_search(4.62)
    for _ in range(8):
        watch.observe(_limit(net_limit.STATUS_NET, net=4.62, end=4.5, limit=4.37), credible=True)
    assert watch.notice() is None


def test_kiosk_status_carries_the_radar_notice():
    report = parse_report({"state": "ready", "radar_notice": "  Setup Net 3.05 m is too short  "})
    assert report["radar_notice"] == "Setup Net 3.05 m is too short"
    with pytest.raises(ValueError):
        parse_report({"state": "ready", "radar_notice": 3})
    seen = []
    status = MeasuringStatus(seen.append, timer_factory=_NoTimer)
    status.report("ready", radar_notice="Setup Net 3.05 m is too short")
    assert seen[-1]["radar_notice"] == "Setup Net 3.05 m is too short"
    status.report("ready")
    assert "radar_notice" not in seen[-1]
    status.stop()


class _NoTimer:
    def __init__(self, *_args, **_kwargs):
        self.daemon = True

    def start(self):
        pass

    def cancel(self):
        pass
