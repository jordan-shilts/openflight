"""A putter chip (round of 2026-12-23, hole 1): the camera saw 18.7 mph at 20.3 deg and
24.1 mph at 29.7 deg with the putter selected. Only the club label changes."""

from datetime import datetime

import pytest

from openflight.clubs import ClubType
from openflight.launch_monitor import Shot
from openflight.server import _airborne_putt_as_chip


def shot(club=ClubType.PUTTER, vla=20.3, source="camera", speed=18.7):
    s = Shot(ball_speed_mph=speed, timestamp=datetime.now(), club=club)
    s.launch_angle_vertical = vla
    s.launch_angle_vertical_source = source
    return s


def test_an_airborne_putt_goes_as_a_wedge_chip_with_its_measurements_untouched():
    s = shot()
    assert _airborne_putt_as_chip(s) is True
    assert s.club is ClubType.SW
    assert s.ball_speed_mph == 18.7 and s.launch_angle_vertical == 20.3


@pytest.mark.parametrize(
    "kw",
    [dict(vla=3.0), dict(speed=8.0), dict(source="estimated"), dict(club=ClubType.LW), dict(vla=None)],
)
def test_a_real_putt_or_another_club_is_left_alone(kw):
    s = shot(**kw)
    club = s.club
    assert _airborne_putt_as_chip(s) is False
    assert s.club is club
