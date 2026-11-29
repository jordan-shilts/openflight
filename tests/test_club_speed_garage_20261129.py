"""Club speed on fast 5-wood shots, garage 2026-11-29 (speed radar behind the ball).

The OPS243 saw every club clearly: a ramp to a 100-106 mph plateau, a sudden
drop at impact, then the ball. But the picker anchored its 30 ms look-back on
the processor's ball timestamp, which on these shots came 20-30 ms after the
ball first showed: a ball over 150 mph never entered the club branch it
searched for the onset, and a mishit's ball showed only late. The plateau
window then sat on the club slowing down after impact, and the club speeds
came out 52-80 mph (smash 1.6-3.0, so the kiosk showed none at all).
With no onset near the timestamp, the onset is now the start of the ball's own
run of readings.
"""

from pathlib import Path

import numpy as np
import pytest

from openflight.clubs import ClubType
from openflight.ops243_club_speed import SMASH_RANGE
from openflight.rolling_buffer.processor import RollingBufferProcessor
from openflight.rolling_buffer.types import IQCapture

FIXTURE = Path(__file__).parent / "fixtures" / "ops243_garage_20261129.npz"


def _club_and_ball(name: str) -> tuple[float, float]:
    with np.load(FIXTURE) as data:
        sample_time, trigger_time = data[f"{name}_times"]
        capture = IQCapture(
            sample_time=float(sample_time),
            trigger_time=float(trigger_time),
            i_samples=data[f"{name}_i"].astype(int).tolist(),
            q_samples=data[f"{name}_q"].astype(int).tolist(),
        )
    processor = RollingBufferProcessor()
    processed = processor.process_capture(capture)
    ball = processed.ball_speed_mph
    club, _at = processor.find_club_speed(
        processed.timeline,
        ball,
        processed.ball_timestamp_ms,
        club_type=ClubType("5-wood"),
    )
    return club, ball


def test_a_clean_shot_keeps_its_club_speed():
    club, ball = _club_and_ball("good_148")
    assert ball == pytest.approx(148.3, abs=0.2)
    assert club == pytest.approx(100.0, abs=1.0)


@pytest.mark.parametrize("name", ["fast_151", "fast_153"])
def test_a_ball_over_150_mph_does_not_hide_the_club(name):
    club, ball = _club_and_ball(name)
    assert 96.0 <= club <= 106.0
    assert 1.38 <= ball / club <= 1.58


def test_a_mishit_whose_ball_shows_late_gets_no_club_speed_rather_than_a_wrong_one():
    """Its ball showed only 2 ms before the processor's timestamp, so the window
    still reads the club slowing down (~80 mph against a ~100 mph club). Re-anchoring
    on the club's fall-off at impact fixed this shot but cost the committed TrackMan
    session 8 mph of RMSE, so the smash gate refuses it instead: no number beats a
    wrong one."""
    club, ball = _club_and_ball("mishit_130")
    low, high = SMASH_RANGE
    assert not low <= ball / club <= high  # so judge_club_speed refuses it
