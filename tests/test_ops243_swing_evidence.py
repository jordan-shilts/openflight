"""What the OPS243 saw of a swing the TI radar could not read (garage 2026-11-29).

16:51:42, 6-iron: the ball left low and left; the camera saw it go. The OPS
showed the club coming through at ~87 mph and no ball line at all (its "ball"
pick, 69 mph, was the club's own approach), and the TI read 60 mph at low
confidence. 13:44:05, 5-wood: another low strike; the OPS did read the ball,
102 mph, faster than the club. 13:28:23: a trigger at address; nothing on the
OPS moved fast. A real swing shows plenty of strong fast readings; a waggle,
a ball raked into place or a bumped camera shows none.
"""

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from openflight.ops243_club_speed import (
    SWING_FAST_MPH,
    SWING_MIN_FAST_READINGS,
    judge_club_speed,
    OPSCapture,
    swing_evidence,
)
from openflight.rolling_buffer.processor import RollingBufferProcessor
from openflight.rolling_buffer.types import IQCapture

FIXTURE = Path(__file__).parent / "fixtures" / "ops243_strikes_20261129.npz"


def capture(name: str, status: str = "ok") -> OPSCapture:
    with np.load(FIXTURE) as data:
        sample_time, trigger_time = data[f"{name}_times"]
        iq = IQCapture(
            sample_time=float(sample_time),
            trigger_time=float(trigger_time),
            i_samples=data[f"{name}_i"].astype(int).tolist(),
            q_samples=data[f"{name}_q"].astype(int).tolist(),
        )
    processed = RollingBufferProcessor().process_capture(iq)
    return OPSCapture(
        trigger_timestamp=0.0,
        status=status,
        ball_speed_mph=None if processed is None else processed.ball_speed_mph,
        processed=processed,
    )


def test_the_low_strike_nobody_read_was_a_full_swing_with_no_ball_line():
    evidence = swing_evidence(capture("low_left_6iron"))

    assert evidence.full_swing
    assert evidence.fast_readings >= 20
    assert evidence.ball_mph is None  # 69 mph was the club, not the ball
    assert 84.0 <= evidence.fastest_clear_mph <= 92.0


def test_a_clean_strike_reads_its_ball():
    evidence = swing_evidence(capture("clean_6iron"))

    assert evidence.full_swing
    assert evidence.ball_mph == pytest.approx(121.2, abs=0.3)


def test_a_ball_faster_than_the_club_is_the_ball_even_when_the_ti_missed_it():
    evidence = swing_evidence(capture("low_strike_5wood"))

    assert evidence.full_swing
    assert evidence.ball_mph == pytest.approx(102.3, abs=0.3)


def test_a_trigger_at_address_shows_no_swing():
    evidence = swing_evidence(capture("address_waggle"))

    assert not evidence.full_swing
    assert evidence.fast_readings < SWING_MIN_FAST_READINGS
    assert evidence.ball_mph is None


def processed(readings, ball=None):
    """A processed dump with just these (speed mph, magnitude) outbound readings."""
    timeline = SimpleNamespace(
        readings=[
            SimpleNamespace(is_outbound=True, speed_mph=speed, magnitude=magnitude)
            for speed, magnitude in readings
        ]
    )
    return SimpleNamespace(timeline=timeline, ball_speed_mph=ball)


def test_a_half_swing_or_chip_is_a_swing():
    """Thin and soft shots must be seen too: a 42-46 mph club is a swing."""
    chip = OPSCapture(
        trigger_timestamp=0.0,
        status="ok",
        processed=processed([(42.0, 60), (43.5, 70), (44.8, 75), (45.6, 72), (46.1, 66)], 58.0),
    )

    evidence = swing_evidence(chip)

    assert evidence.full_swing
    assert evidence.ball_mph == 58.0


def test_the_fastest_waggle_today_stays_below_the_swing_floor():
    """The strongest motion at address on 2026-11-29 read 32 mph."""
    waggle = OPSCapture(
        trigger_timestamp=0.0,
        status="ok",
        processed=processed([(28.0, 40), (30.5, 38), (31.4, 35), (32.0, 38), (32.4, 30)] * 3),
    )

    assert not swing_evidence(waggle).full_swing
    assert SWING_FAST_MPH > 32.4


def test_faint_fast_readings_are_not_a_swing():
    faint = OPSCapture(
        trigger_timestamp=0.0,
        status="ok",
        processed=processed([(70.0, 9), (72.0, 11), (74.5, 8), (73.0, 12), (71.0, 10)], 73.2),
    )

    evidence = swing_evidence(faint)

    assert not evidence.full_swing
    assert evidence.ball_mph is None


def test_a_dump_with_nothing_outbound_is_no_swing():
    evidence = swing_evidence(OPSCapture(trigger_timestamp=0.0, status="no_ball"))

    assert evidence is not None and not evidence.full_swing


@pytest.mark.parametrize("status", ["refused", "late", "no_dump", "unparseable"])
def test_a_swing_the_ops_never_read_tells_nothing(status):
    assert swing_evidence(OPSCapture(trigger_timestamp=0.0, status=status)) is None


def test_no_capture_tells_nothing():
    assert swing_evidence(None) is None


def test_the_evidence_goes_into_the_swing_record():
    record = swing_evidence(capture("low_left_6iron")).to_record()

    assert record["full_swing"] is True
    assert record["ball_mph"] is None
    assert isinstance(record["fast_readings"], int)


CHIPS = Path(__file__).parent / "fixtures" / "ops243_chips_20261211.npz"


def chip_capture(name: str) -> OPSCapture:
    with np.load(CHIPS) as data:
        sample_time, trigger_time = data[f"{name}_times"]
        iq = IQCapture(
            sample_time=float(sample_time),
            trigger_time=float(trigger_time),
            i_samples=data[f"{name}_i"].astype(int).tolist(),
            q_samples=data[f"{name}_q"].astype(int).tolist(),
        )
    processed = RollingBufferProcessor().process_capture(iq)
    return OPSCapture(
        trigger_timestamp=0.0,
        status="ok",
        ball_speed_mph=processed.ball_speed_mph,
        processed=processed,
    )


@pytest.mark.parametrize(
    ("name", "ball_mph"), [("chip_lw", 29.8), ("chip_sw", 37.6)]
)
def test_the_chips_that_were_dropped_are_chips(name, ball_mph):
    """Garage 2026-12-11: lob and sand wedge chips, club 20-25 mph, no full swing."""
    evidence = swing_evidence(chip_capture(name))

    assert not evidence.full_swing
    assert evidence.chip
    assert evidence.chip_ball_mph == pytest.approx(ball_mph, abs=0.3)
    assert evidence.to_record()["chip_ball_mph"] == pytest.approx(ball_mph, abs=0.3)


def test_a_waggle_at_address_is_not_a_chip():
    """Its 'club' read 66 mph, above any chip's club."""
    assert not swing_evidence(capture("address_waggle")).chip


def test_no_chip_without_a_ball_faster_than_the_club():
    slow = OPSCapture(trigger_timestamp=0.0, status="ok", processed=processed([], 18.0))
    slow.processed.club_speed_mph = 20.0
    assert not swing_evidence(slow).chip
    no_club = OPSCapture(trigger_timestamp=0.0, status="ok", processed=processed([], 30.0))
    no_club.processed.club_speed_mph = None
    assert not swing_evidence(no_club).chip


def test_a_chip_with_no_ti_ball_gets_its_club_speed():
    """Dec 11: no TI ball on the lob wedge chip, so no club speed; the OPS's own
    ball checks it. The wedges' club pick (club-to-ball merge) is the one used."""
    verdict = judge_club_speed(chip_capture("chip_lw"), None, club="LW")

    assert verdict.club_speed_mph == pytest.approx(28.5, abs=0.2)
    assert verdict.smash == pytest.approx(29.8 / 28.5, abs=0.01)
    assert "on its own" in verdict.line()


def test_the_smash_gate_still_holds_on_the_ops_ball():
    """The sand wedge chip's wedge pick, 38.3 mph, is faster than its 37.6 mph ball."""
    verdict = judge_club_speed(chip_capture("chip_sw"), None, club="SW")

    assert verdict.club_speed_mph is None
    assert verdict.reason.startswith("smash 0.98 outside")


def test_a_clean_strike_with_no_ti_ball_gets_its_club_speed():
    verdict = judge_club_speed(capture("clean_6iron"), None, club="6-iron")

    assert verdict.club_speed_mph == pytest.approx(83.8, abs=0.2)
    assert verdict.smash == pytest.approx(121.2 / 83.8, abs=0.01)


@pytest.mark.parametrize("name", ["low_left_6iron", "address_waggle"])
def test_no_club_speed_when_the_ops_ball_may_be_the_club(name):
    """16:51:42: the OPS's 69 mph 'ball' was the club; the waggle had no swing."""
    verdict = judge_club_speed(capture(name), None, club="6-iron")

    assert verdict.club_speed_mph is None
    assert verdict.reason == "no TI ball speed to check the OPS against"
