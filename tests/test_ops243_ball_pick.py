"""Which radar's ball goes up when the TI and the OPS243 disagree (round of 2026-12-23).

#42, a 6-iron: the TI posted 79.4 mph off a clutter line the Net cap cut at
2.77 m; the OPS read the ball at 114.2 off an 82.7 mph club (smash 1.38) and was
refused as "ball speeds disagree". #19, a driver: the OPS's "ball" was 75.3 mph
under a 112 mph club, the TI's 154 was right. A ball counts only when it is a
strike's against the club, and the OPS's only when it is the fastest thing it saw.
"""

import pytest

import openflight.ops243_club_speed as ocs
from openflight.ops243_club_speed import OPSCapture, SwingEvidence, physical_smash, pick_ball
from openflight.rolling_buffer.processor import RollingBufferProcessor
from openflight.rolling_buffer.types import SpeedReading, SpeedTimeline
from openflight.clubs import ClubType


def ops_capture(monkeypatch, ball, club, *, trusted=True):
    capture = OPSCapture(0.0, "ok", ball_speed_mph=ball, club_speed_mph=club)
    evidence = SwingEvidence(20, club if not trusted else ball, ball if trusted else None)
    monkeypatch.setattr(ocs, "swing_evidence", lambda _c: evidence)
    return capture


def test_a_ti_line_slower_than_the_club_gives_way_to_the_ops_ball(monkeypatch):
    pick = pick_ball(ops_capture(monkeypatch, 114.2, 82.7), 79.4, club="6-iron")

    assert pick is not None and pick.reason == "smash"
    assert pick.ball_mph == 114.2
    assert pick.ti_smash == pytest.approx(0.96, abs=0.01)


def test_an_ops_ball_under_its_club_never_beats_the_ti(monkeypatch):
    assert (
        pick_ball(ops_capture(monkeypatch, 75.3, 112.5, trusted=False), 154.0, club="driver")
        is None
    )


def test_two_physical_balls_keep_the_ti(monkeypatch):
    # 2026-12-23 #57: TI 156.3, OPS 165.7, both a driver's off a 111 mph club
    assert pick_ball(ops_capture(monkeypatch, 165.7, 111.0), 156.3, club="driver") is None


def test_a_capped_ti_line_gives_way_even_when_physical(monkeypatch):
    pick = pick_ball(ops_capture(monkeypatch, 140.0, 96.0), 120.0, club="5-wood", ti_capped=True)

    assert pick is not None and pick.reason == "capped"


def test_an_unphysical_ops_ball_changes_nothing(monkeypatch):
    # an sw "ball" at smash 1.5 is not a wedge strike
    assert pick_ball(ops_capture(monkeypatch, 90.0, 60.0), 62.0, club="sw") is None


def test_a_low_ti_line_under_an_agreeing_ops_ball_gives_way(monkeypatch):
    pick = pick_ball(ops_capture(monkeypatch, 134.9, 93.5), 130.7, club="5-wood", ti_quality="low")

    assert pick is not None and pick.reason == "low_quality" and pick.ball_mph == 134.9


@pytest.mark.parametrize("quality, ti", [("ok", 130.7), ("low", 133.9), ("low", 136.0)])
def test_a_good_or_close_ti_line_is_kept(monkeypatch, quality, ti):
    assert (
        pick_ball(ops_capture(monkeypatch, 134.9, 93.5), ti, club="5-wood", ti_quality=quality)
        is None
    )


def test_no_ops_capture_or_no_club_changes_nothing(monkeypatch):
    assert pick_ball(None, 100.0) is None
    assert pick_ball(ops_capture(monkeypatch, 114.2, None), 79.4, club="6-iron") is None


def test_the_smash_band_follows_the_club():
    assert physical_smash("driver") == (1.0, 1.6)
    low, high = physical_smash("sw")
    assert low == 1.0 and high == pytest.approx(1.34)


# -- club speed: the wedges' terminal pick sat on the ball -------------------------


def timeline_wedge():
    """A sand wedge: the club rises to 74 mph, the ball's line (87 mph) starts at
    100 ms and the club's last readings merge into it."""
    readings = []
    for k in range(60):
        t = 70.0 + k * 1.07
        if t < 100.0:
            readings.append(SpeedReading(55.0 + (t - 70.0) * 0.65, 60.0, t))
        else:
            readings.append(SpeedReading(87.0, 30.0, t))
            readings.append(SpeedReading(85.0, 20.0, t))
    return SpeedTimeline(readings, 937.0)


def test_a_wedge_club_is_read_before_the_ball_appears():
    speed, _t = RollingBufferProcessor().find_club_speed(
        timeline_wedge(), 87.0, 103.0, club_type=ClubType.SW
    )

    assert speed is not None
    assert 1.1 <= 87.0 / speed <= 1.3


def test_a_wedge_without_a_clean_early_ball_line_keeps_the_terminal_pick():
    readings = [SpeedReading(60.0 + k * 0.5, 50.0, 80.0 + k) for k in range(25)]
    timeline = SpeedTimeline(readings, 937.0)
    proc = RollingBufferProcessor()

    speed, _t = proc.find_club_speed(timeline, 87.0, 103.0, club_type=ClubType.SW)

    assert proc._early_anchor_club(timeline, 87.0, 103.0, proc.WEDGE_EARLY_SMASH) is None
    assert speed is not None


# -- 2026-12-23 #64 and 2026-12-19 #88: both radars measured, the club decides -------


def test_the_driver_ti_ball_slower_than_its_club_gives_way(monkeypatch):
    """12-23 12:00:06: TI 74.3 mph off a 109.1 mph club (smash 0.68), OPS 159.8 (1.46)."""
    pick = pick_ball(ops_capture(monkeypatch, 159.76, 109.06), 74.3, club="driver")

    assert pick is not None and pick.reason == "smash"
    assert pick.ball_mph == pytest.approx(159.76)


def chip_capture(monkeypatch, ball, club, *, folds=None):
    """A chip's dump: no full swing, the chip's ball; ``club`` is the wedge's own pick."""
    capture = OPSCapture(0.0, "ok", ball_speed_mph=ball, club_speed_mph=club, folds_above_mph=folds)
    evidence = SwingEvidence(0, None, None, chip_ball_mph=ball)
    monkeypatch.setattr(ocs, "swing_evidence", lambda _c: evidence)
    return capture


def test_a_chip_ti_ball_twice_its_club_gives_way_to_the_chips_ball(monkeypatch):
    """12-19 17:49:45, lob wedge: TI 63.5 mph (smash 2.07 off 30.6), OPS 34.6 (1.13)."""
    pick = pick_ball(chip_capture(monkeypatch, 34.62, 30.65), 63.5, club="lw")

    assert pick is not None and pick.reason == "smash"
    assert pick.ball_mph == pytest.approx(34.62)
    assert pick.ti_smash == pytest.approx(63.5 / 30.65)


def test_a_folded_dump_never_overrules_a_ti_ball_past_its_fold(monkeypatch):
    """12-12 14:11, read at 10 ksps (folds above 69.5 mph): 9-irons at 108-129 mph
    off the TI looked like 17-20 mph chips on the OPS."""
    folded = chip_capture(monkeypatch, 17.9, 13.7, folds=69.5)

    assert pick_ball(folded, 108.9, club="9-iron") is None


def test_radars_the_club_cannot_settle_make_the_hit_unsure(monkeypatch):
    # neither 230 nor 200 mph is a 7-iron strike off a 90 mph club
    pick = pick_ball(ops_capture(monkeypatch, 200.0, 90.0), 230.0, club="7-iron")

    assert pick is not None and pick.reason == "unsure"


def swing_capture(monkeypatch, ball, club, fastest):
    monkeypatch.setattr(ocs, "swing_evidence", lambda _capture: SwingEvidence(34, fastest, ball))
    return OPSCapture(0.0, "ok", ball_speed_mph=ball, club_speed_mph=club)


@pytest.mark.parametrize(
    ("name", "ball", "club", "fastest", "ti"),
    [
        ("driver", 165.7, 81.9, 108.4, 70.2),
        ("driver", 164.9, 79.4, 107.7, 62.4),
        ("driver", 157.3, 88.8, 111.0, 71.7),
        ("3-wood", 152.9, 83.5, 102.4, 63.6),
    ],
)
def test_a_club_read_too_slow_does_not_doubt_a_real_strike(
    monkeypatch, name, ball, club, fastest, ti
):
    """2026-12-23 #26, #56, #77, #83: the TI's line was clutter."""
    pick = pick_ball(swing_capture(monkeypatch, ball, club, fastest), ti, club=name)

    assert pick.reason == "smash" and pick.ball_mph == ball
    assert pick.club_mph == fastest


@pytest.mark.parametrize(
    ("ball", "club", "fastest", "ti"),
    [
        (165.7, 81.9, 160.0, 70.2),  # the fastest reading is the ball's own line
        (165.7, 81.9, 90.0, 70.2),  # still no strike off it
        (165.7, 81.9, None, 70.2),
        (130.0, 75.0, 100.0, 155.0),  # the TI's could be the strike too
    ],
)
def test_the_fastest_reading_settles_nothing_it_should_not(monkeypatch, ball, club, fastest, ti):
    pick = pick_ball(swing_capture(monkeypatch, ball, club, fastest), ti, club="driver")

    assert pick.reason == "unsure"
