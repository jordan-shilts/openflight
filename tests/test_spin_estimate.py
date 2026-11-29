"""Tests for the kinematic calculated-spin model."""

import math

import pytest

from openflight.spin_estimate import (
    MAX_SPIN_RPM,
    SPIN_COEFF_RPM_PER_MPH,
    SPIN_LA_EXPONENT,
    calculated_spin_rpm,
)


class TestCalculatedSpin:
    def test_seven_iron_regime(self):
        """115 mph at 17.8 deg (TrackMan 7i medians) lands in 7i spin range."""
        spin = calculated_spin_rpm(115.0, 17.8)
        assert spin == pytest.approx(
            SPIN_COEFF_RPM_PER_MPH * 115.0 * math.sin(math.radians(17.8)) ** SPIN_LA_EXPONENT
        )
        assert 3500 <= spin <= 5500

    def test_wedge_spins_more_than_long_iron(self):
        """At realistic speed/LA pairs, wedges out-spin long irons."""
        wedge = calculated_spin_rpm(92.0, 28.0)
        long_iron = calculated_spin_rpm(130.0, 12.0)
        assert wedge > long_iron

    def test_monotonic_in_launch_angle(self):
        spins = [calculated_spin_rpm(110.0, la) for la in (10, 15, 20, 25, 30)]
        assert spins == sorted(spins)

    def test_monotonic_in_ball_speed(self):
        spins = [calculated_spin_rpm(v, 20.0) for v in (80, 100, 120, 140)]
        assert spins == sorted(spins)

    def test_capped_at_physical_maximum(self):
        assert calculated_spin_rpm(200.0, 55.0) == MAX_SPIN_RPM

    def test_none_outside_calibrated_launch_range(self):
        assert calculated_spin_rpm(110.0, 1.0) is None
        assert calculated_spin_rpm(110.0, -5.0) is None
        assert calculated_spin_rpm(110.0, 65.0) is None

    def test_none_for_missing_or_invalid_inputs(self):
        assert calculated_spin_rpm(None, 20.0) is None
        assert calculated_spin_rpm(110.0, None) is None
        assert calculated_spin_rpm(0.0, 20.0) is None
        assert calculated_spin_rpm(-10.0, 20.0) is None


class TestClubAnchoredSpin:
    """The club's typical spin, nudged for speed and launch within limits."""

    def test_typical_spin_at_tour_launch_and_average_speed(self):
        from openflight.clubs import ClubType
        from openflight.clubs.physics import CLUB_PHYSICS
        from openflight.spin_estimate import TOUR_LAUNCH_DEG, club_anchored_spin_rpm

        physics = CLUB_PHYSICS[ClubType.IRON_6]
        spin = club_anchored_spin_rpm(
            ClubType.IRON_6, physics.average_ball_speed_mph, TOUR_LAUNCH_DEG[ClubType.IRON_6]
        )
        assert spin == pytest.approx(physics.typical_spin_rpm)

    def test_garage_six_iron_lands_in_real_iron_range(self):
        """115 mph at 14.5 deg (2026-11-19 median) spins like a real 6-iron."""
        from openflight.clubs import ClubType
        from openflight.spin_estimate import club_anchored_spin_rpm

        spin = club_anchored_spin_rpm(ClubType.IRON_6, 115.0, 14.5)
        assert 5500 <= spin <= 6800
        # The kinematic model puts the same shot near 3,900 rpm.
        assert spin > calculated_spin_rpm(115.0, 14.5) * 1.4

    def test_launch_misreads_move_spin_only_within_limits(self):
        from openflight.clubs import ClubType
        from openflight.clubs.physics import CLUB_PHYSICS
        from openflight.spin_estimate import CLUB_SPIN_LAUNCH_LIMITS, club_anchored_spin_rpm

        base = club_anchored_spin_rpm(ClubType.IRON_6, 115.0)
        low = club_anchored_spin_rpm(ClubType.IRON_6, 115.0, 3.0)
        high = club_anchored_spin_rpm(ClubType.IRON_6, 115.0, 45.0)
        assert low == pytest.approx(base * CLUB_SPIN_LAUNCH_LIMITS[0])
        assert high == pytest.approx(base * CLUB_SPIN_LAUNCH_LIMITS[1])
        assert CLUB_PHYSICS[ClubType.IRON_6].typical_spin_rpm * 0.6 < low

    def test_speed_adjustment_is_clamped(self):
        from openflight.clubs import ClubType
        from openflight.clubs.physics import CLUB_PHYSICS
        from openflight.spin_estimate import CLUB_SPIN_SPEED_LIMITS, club_anchored_spin_rpm

        typical = CLUB_PHYSICS[ClubType.IRON_6].typical_spin_rpm
        assert club_anchored_spin_rpm(ClubType.IRON_6, 400.0) == pytest.approx(
            typical * CLUB_SPIN_SPEED_LIMITS[1]
        )
        assert club_anchored_spin_rpm(ClubType.IRON_6, 20.0) == pytest.approx(
            typical * CLUB_SPIN_SPEED_LIMITS[0]
        )

    def test_monotonic_in_launch_and_speed_inside_limits(self):
        from openflight.clubs import ClubType
        from openflight.spin_estimate import club_anchored_spin_rpm

        assert club_anchored_spin_rpm(ClubType.IRON_6, 115.0, 16.0) > club_anchored_spin_rpm(
            ClubType.IRON_6, 115.0, 13.0
        )
        assert club_anchored_spin_rpm(ClubType.IRON_6, 118.0, 14.0) > club_anchored_spin_rpm(
            ClubType.IRON_6, 110.0, 14.0
        )

    def test_clubs_keep_their_order(self):
        """Same strike quality: driver < hybrid < 6-iron < pitching wedge."""
        from openflight.clubs import ClubType
        from openflight.clubs.physics import CLUB_PHYSICS
        from openflight.spin_estimate import TOUR_LAUNCH_DEG, club_anchored_spin_rpm

        def typical_strike(club):
            return club_anchored_spin_rpm(
                club, CLUB_PHYSICS[club].average_ball_speed_mph, TOUR_LAUNCH_DEG[club]
            )

        order = [ClubType.DRIVER, ClubType.HYBRID_3, ClubType.IRON_6, ClubType.PW]
        spins = [typical_strike(club) for club in order]
        assert spins == sorted(spins)

    def test_every_club_but_putter_and_unknown_has_a_tour_launch(self):
        from openflight.clubs import ClubType
        from openflight.spin_estimate import TOUR_LAUNCH_DEG

        missing = {c for c in ClubType if c not in TOUR_LAUNCH_DEG}
        assert missing == {ClubType.PUTTER, ClubType.UNKNOWN}

    @pytest.mark.parametrize("speed", [None, 0.0, -5.0, float("nan")])
    def test_none_for_invalid_speed(self, speed):
        from openflight.clubs import ClubType
        from openflight.spin_estimate import club_anchored_spin_rpm

        assert club_anchored_spin_rpm(ClubType.IRON_6, speed, 14.0) is None

    @pytest.mark.parametrize("club", ["putter", "unknown", None])
    def test_none_for_putter_unknown_or_missing_club(self, club):
        from openflight.clubs import ClubType
        from openflight.spin_estimate import club_anchored_spin_rpm

        assert club_anchored_spin_rpm(None if club is None else ClubType(club), 100.0, 10.0) is None
