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


def _track(speed_ms, end_m, *, inliers=80, rms=0.2, low=False, res=0.046875, t1=0.040):
    t0 = 0.005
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
    ball = _track(65.0, 4.40)
    assert _past_net(ball, clutter, RES, 3.38, 3.63) == net_limit.STATUS_OVERRUN
    # net 4.4: the ball line stops short of the net but the limit cut it
    assert _past_net(ball, clutter, RES, 4.15 - 0.2, 4.4) == net_limit.STATUS_CUT


def test_slower_line_past_the_net_does_not_replace_the_ball():
    ball = _track(65.0, 3.35)
    riding_up_the_net = _track(20.0, 4.3)
    assert _past_net(riding_up_the_net, ball, RES, 3.38, 3.63) is None


def test_same_ball_cut_by_the_limit_only_overrules_well_past_the_net():
    capped = _track(65.0, 3.30)
    # the same line carried on in time (65 m/s for 6 ms more is 0.39 m)
    longer = _track(65.0, 3.69, t1=0.046)  # inside the Net's give
    assert _past_net(longer, capped, RES, 3.38, 3.63) is None
    # 0.3 m past a correct Net: a soft net's give plus the fit's overshoot
    give = _track(65.0, 3.93, t1=0.0497)
    assert _past_net(give, capped, RES, 3.38, 3.63) is None
    farther = _track(65.0, 4.30, t1=0.0554)
    assert _past_net(farther, capped, RES, 3.38, 3.63) == net_limit.STATUS_OVERRUN


def test_same_line_at_another_speed_is_not_the_ball_flying_on():
    # 2026-12-23 free-flight extensions read within 2.5 % of the capped line;
    # a 74 m/s ball must not become an 81 m/s one
    capped = _track(74.0, 3.30)
    faster = _track(81.0, 3.30 + 81.0 * 0.016, t1=0.056)
    assert _past_net(faster, capped, RES, 3.38, 3.63) is None


def test_a_different_line_as_fast_as_the_ball_is_not_the_ball_flying_on():
    capped = _track(65.0, 3.30)
    # same speed, 0.65 m farther out at the same times: another object
    other = _track(65.5, 3.95)
    assert _past_net(other, capped, RES, 3.38, 3.63) is None


def test_clutter_that_starts_past_the_limit_never_overrules():
    capped = _track(45.0, 3.45)
    # a clean, fast line that first appears behind the net (r0 = 3.9 m)
    behind = _track(60.0, 3.9 + 60.0 * 0.035)
    assert _past_net(behind, capped, RES, 3.55, 3.8) is None
    assert _past_net(behind, None, RES, 3.55, 3.8) is None


def test_real_net_keeps_its_trim_with_fast_clutter_behind_it(cal):
    # a ball into a real net at 3.8 m (0.15 m of give) and a 60 m/s clutter
    # line behind it: the branch took the clutter as the ball (net_overrun)
    raw = synth_movers([_net_ball(45.0, 3.8), _mover(3.9, 60.0)])
    shot = process_dump(raw, cal, coherent_loops=1, two_ray=False, net_range_m=3.8)
    assert shot.net_limit.status == net_limit.STATUS_NET
    assert shot.track.speed_ms == pytest.approx(45.0, abs=1.0)
    assert shot.net_limit.open_line_end_m is None


def _net_ball(speed, net, tee=1.5, give=0.15, launch=12.0):
    tan = np.tan(np.radians(launch))

    def at(t):
        if t < 0:
            return None
        x, v = tee + speed * t, speed
        if x > net:
            dt = t - (net - tee) / speed
            a = speed**2 / (2 * give)
            if dt <= speed / a:
                x, v = net + speed * dt - 0.5 * a * dt * dt, speed - a * dt
            else:
                x, v = net + give, 0.0
        return x, tan * (x - tee), v, 400.0, x - tee

    return at


def _mover(x0, speed, h=0.3):
    def at(t):
        x = x0 + speed * t
        return x, h, speed, 300.0, x - x0

    return at


def synth_movers(movers, *, n_frames=12, n_loops=16, n_samples=128, frame_period_us=6000,
                 trigger_frame=3, noise=6.0, tilt_deg=10.4, seed=0):
    """Raw dump with several point movers (ball, net, clutter), as synth_shot builds one."""
    from test_iwr6843_pipeline import TAU_S

    from openflight.iwr6843.dump import pack_dump
    from openflight.iwr6843.music import LAM, steer
    from openflight.iwr6843.tracking import LOOP_PRI_S, RANGE_SPAN_M

    rng = np.random.default_rng(seed)
    res = RANGE_SPAN_M / n_samples
    cube = np.zeros((n_frames, 2 * n_loops, 4, n_samples), dtype=complex)
    samples = np.arange(n_samples)
    for slot in range(n_frames):
        t_slot = ((slot - trigger_frame) % n_frames) * frame_period_us / 1e6
        for loop in range(n_loops):
            t_s = t_slot + loop * LOOP_PRI_S
            for mover in movers:
                state = mover(t_s)
                if state is None:
                    continue
                x_m, h_m, v, amp, disp = state
                rbin = x_m / res
                if rbin >= n_samples - 2:
                    continue
                theta = np.arctan2(h_m, x_m) - np.radians(tilt_deg)
                tone = np.exp(2j * np.pi * rbin * samples / n_samples)
                chip = steer(theta, 8)[::-1].copy()
                doppler = np.exp(1j * 4 * np.pi * disp / LAM)
                tdm = np.exp(1j * 4 * np.pi * v * TAU_S / LAM)
                for rx in range(4):
                    cube[slot, 2 * loop, rx] += amp * doppler * chip[rx] * tone
                    cube[slot, 2 * loop + 1, rx] += amp * doppler * chip[4 + rx] * tdm * tone
    cube += rng.standard_normal(cube.shape) * noise + 1j * rng.standard_normal(cube.shape) * noise
    return pack_dump(cube, n_tx=2, trigger_frame=trigger_frame, version=3,
                     frame_period_us=frame_period_us)


def test_ragged_open_line_never_overrules():
    capped = _track(28.0, 3.30)
    ragged = _track(65.0, 4.4, inliers=10, rms=0.8)
    assert _past_net(ragged, capped, RES, 3.38, 3.63) is None


def _limit(status, net=3.63, end=4.4, limit=3.38, open_end=None, speed=65.0):
    return NetLimit(
        net_range_m=net,
        search_limit_m=limit,
        status=status,
        line_end_m=end,
        open_line_end_m=open_end,
        ball_speed_ms=speed,
    )


def test_watch_stops_using_a_net_most_balls_run_past_and_comes_back():
    watch = NetWatch()
    assert watch.net_for_search(3.63) == 3.63
    for _ in range(3):
        watch.observe(_limit(net_limit.STATUS_OVERRUN), credible=True)
    # three swings are not enough to switch a Net off
    assert watch.net_for_search(3.63) == 3.63
    watch.observe(_limit(net_limit.STATUS_OVERRUN), credible=True)
    assert watch.ignored
    assert watch.net_for_search(3.63) is None
    assert "run past the Setup Net 3.63 m" in watch.notice()
    # still ignored while the uncapped balls keep flying past it
    watch.observe(_limit(net_limit.STATUS_SESSION_IGNORED, end=4.45, limit=None), credible=True)
    assert watch.ignored
    # wedges whose lines end short say nothing: still ignored
    for _ in range(6):
        watch.observe(
            _limit(net_limit.STATUS_SESSION_IGNORED, end=3.65, limit=None, speed=38.0),
            credible=True,
        )
    assert watch.ignored
    # fast balls now stop at the Net (it was right, or the screen moved): used again
    for _ in range(4):
        watch.observe(_limit(net_limit.STATUS_SESSION_IGNORED, end=3.75, limit=None), credible=True)
    assert not watch.ignored
    assert watch.net_for_search(3.63) == 3.63
    # the user fixes Setup: start over with the new value
    assert watch.net_for_search(4.6) == 4.6
    assert watch.notice() is None


def test_a_minority_of_overruns_never_switches_the_net_off():
    watch = NetWatch()
    watch.net_for_search(3.63)
    for i in range(8):
        status = net_limit.STATUS_OVERRUN if i % 2 else net_limit.STATUS_NET
        watch.observe(_limit(status, end=3.35), credible=True)
    assert not watch.ignored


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


def test_balls_reaching_a_correct_net_raise_no_notice():
    # the ball hits a real net, so its line reaching the Net is normal
    watch = NetWatch()
    watch.net_for_search(4.4)
    for _ in range(8):
        watch.observe(
            _limit(net_limit.STATUS_NET, net=4.4, end=4.10, limit=4.15, open_end=4.45),
            credible=True,
        )
    assert watch.notice() is None
    assert not watch.ignored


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
