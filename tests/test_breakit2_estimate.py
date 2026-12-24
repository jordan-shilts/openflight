"""breakit2: an estimated ball speed (club x smash) above a ball the OPS measured.

The estimate is invented, not measured: the OPS's fastest clear line times the
club's typical smash. ``RadarWorker.doubt_estimate`` (76b4e6a) lets it stand as
"estimated", and sent to GSPro, while the OPS's measured ball is 80 % of it or
more (ESTIMATE_OPS_UNDER = 0.8), and below that shows it as unsure AT the
estimate.

1. BUG (medium): with the OPS ball at 85 % of the estimate the estimate is
   posted, and sent, 18 % above a measured ball. A measured value is in effect
   boosted. Suggested fix: keep "estimated" only when the OPS ball is within
   ``ball_tolerance_mph`` of it (or the OPS heard no ball at all); otherwise
   treat it as the doubted case below.
2. BUG (low, display only): the doubted case shows the invented number. On
   2026-12-19 #11 (driver) the shown 99.3 mph is 67.1 x 1.48 while the OPS read
   a 60.8 mph ball off a 41.9 mph club (smash 1.45; this player's other drivers
   that day were 52-60 mph off 41-51), and #55 shows 85.6 against an OPS 56.2
   off 41.4 (1.36). Unsure is right (it is never sent), but the history, the
   cloud copy and the screen carry a number nobody measured. Suggested fix: show
   the OPS's measured ball as the unsure speed, the estimate only in the log.
"""

from tests.test_camera_motion_capture_ball_pick import PickingOps
from tests.test_camera_motion_capture_strikes import (
    FULL_SWING_NO_BALL,
    SMASH_7_IRON,
    measure,
    worker_for,
)

ESTIMATE = round(88.6 * SMASH_7_IRON, 1)  # the strikes module's 88.6 mph club line


def test_breakit2_an_estimate_well_over_a_measured_ops_ball_is_not_sent(tmp_path, monkeypatch):
    ops = PickingOps(FULL_SWING_NO_BALL, heard_ball=round(0.85 * ESTIMATE, 1))
    worker, posted = worker_for(tmp_path, monkeypatch, ops)
    monkeypatch.setattr(worker, "clip_check_verdict", lambda _capture: "left")

    measure(worker, monkeypatch)

    # BUG: posted as "estimated" at ESTIMATE, 18 % over the OPS's measured ball
    assert not (
        posted[0]["ball_speed_source"] == "estimated" and posted[0]["ball_speed_mph"] == ESTIMATE
    ), posted[0]


def test_breakit2_a_doubted_estimate_is_shown_at_a_measured_speed(tmp_path, monkeypatch):
    ops = PickingOps(FULL_SWING_NO_BALL, heard_ball=73.9)
    worker, posted = worker_for(tmp_path, monkeypatch, ops)

    measure(worker, monkeypatch)

    assert posted[0]["ball_speed_source"] == "unsure"
    # BUG: shown at the invented estimate (contradicts the branch's own
    # test_an_estimate_far_over_the_ops_ball_goes_up_unsure, which pins it)
    assert posted[0]["ball_speed_mph"] != ESTIMATE
