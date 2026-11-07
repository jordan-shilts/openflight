"""Ball profiles: a golf ball keeps today's numbers, a toy ball is found and flown as itself."""

import argparse
import json
import math
from datetime import datetime

import numpy as np
import pytest
from spin_synth import synth_capture

from openflight import server as server_module
from openflight.ball_profiles import (
    BALL_PROFILES,
    DEFAULT_BALL_PROFILE,
    GOLF_BALL,
    BallPhysics,
    get_ball_profile,
    max_smash_factor,
)
from openflight.ballistics import (
    AIR_DENSITY_STD,
    GRAVITY,
    LaunchConditions,
    _cl,
    _derivatives,
    simulate,
)
from openflight.clubs import ClubType
from openflight.gspro.codec import GSProCodec
from openflight.launch_monitor import MAX_SMASH_FACTOR, Shot, compute_smash_factor
from openflight.rolling_buffer import (
    HardwareTriggeredCapture,
    IQCapture,
    ProcessedCapture,
    RollingBufferMonitor,
    RollingBufferProcessor,
    SoundTrigger,
    SpeedReading,
    SpeedTimeline,
    SpeedTriggeredCapture,
    TriggerStrategy,
)
from openflight.sim import PlayerState, load_sim_config, resolve_shot
from openflight.sim.codec import _codec_for

PLASTIC = BALL_PROFILES["plastic"]
FOAM = BALL_PROFILES["foam"]
WIFFLE = BALL_PROFILES["wiffle"]
TOY_KEYS = ("foam", "wiffle", "plastic")


def _conditions(speed_mph, launch_deg, spin_rpm, la_h=0.0, axis_deg=0.0) -> LaunchConditions:
    return LaunchConditions(speed_mph, launch_deg, la_h, spin_rpm, axis_deg, "measured")


def _slow_ball_capture(speed_mph: float, amplitude: float) -> IQCapture:
    """A smooth ball's Doppler tone: no seam AM/FM, white ADC noise."""
    i_samples, q_samples = synth_capture(
        rpm=3000,
        ball_speed_mph=speed_mph,
        am_depth=0.0,
        fm_dev_hz=0.0,
        decel_mph_per_s=15.0,
        amplitude=amplitude,
        noise_rms=2.0,
        seed=3,
    )
    return IQCapture(sample_time=0.0, trigger_time=0.068, i_samples=i_samples, q_samples=q_samples)


class TestProfiles:
    def test_golf_is_the_default_and_keeps_every_module_constant(self):
        golf = get_ball_profile(DEFAULT_BALL_PROFILE)
        detection = golf.detection

        assert golf is GOLF_BALL and golf.physics is None
        assert detection.magnitude_threshold == RollingBufferProcessor.MAGNITUDE_THRESHOLD == 3
        assert detection.dc_mask_bins == RollingBufferProcessor.DC_MASK_BINS == 150
        assert (
            detection.min_peak_separation_bins
            == RollingBufferProcessor.MIN_PEAK_SEPARATION_BINS
            == 50
        )
        assert (
            detection.club_contamination_ratio
            == RollingBufferProcessor.CLUB_BALL_CONTAMINATION_RATIO
            == 0.95
        )
        assert detection.club_window_ratio == (0.67, 0.85)
        assert detection.min_ball_speed_mph == TriggerStrategy.MIN_VALID_OUTBOUND_MPH == 15.0
        assert detection.max_smash_factor == MAX_SMASH_FACTOR == 1.5
        assert detection.trigger_min_ball_speed_mph == 35.0
        assert detection.detect_spin is True

    def test_toy_physics_are_open_birdies(self):
        assert FOAM.physics == BallPhysics(0.007, 0.021, 0.5, 0.25)
        assert WIFFLE.physics == BallPhysics(0.0073, 0.0215, 0.55, 0.2)
        assert PLASTIC.physics == BallPhysics(0.012, 0.021, 0.47, 0.2)
        assert [BALL_PROFILES[key].name for key in BALL_PROFILES] == [
            "Golf ball",
            "Foam ball",
            "Plastic ball with holes",
            "Hard plastic ball",
        ]

    @pytest.mark.parametrize("key", TOY_KEYS)
    def test_toy_detection_is_looser_than_golf(self, key):
        toy, golf = BALL_PROFILES[key].detection, GOLF_BALL.detection

        assert toy.min_ball_speed_mph == 12.0 < golf.min_ball_speed_mph
        assert toy.dc_mask_bins < golf.dc_mask_bins
        assert toy.magnitude_threshold == 1.5 < golf.magnitude_threshold
        assert toy.min_peak_separation_bins == 25 < golf.min_peak_separation_bins
        assert toy.club_window_ratio == (0.5, 1.0)
        assert toy.max_smash_factor == 2.2 > golf.max_smash_factor
        assert toy.trigger_min_ball_speed_mph == 18.0 < golf.trigger_min_ball_speed_mph

    def test_spin_is_skipped_only_for_smooth_balls(self):
        assert FOAM.detection.detect_spin is False
        assert PLASTIC.detection.detect_spin is False
        assert WIFFLE.detection.detect_spin is True

    def test_dc_mask_matches_the_toy_speed_floor(self):
        processor = RollingBufferProcessor()
        mph_per_bin = (
            processor.SAMPLE_RATE / processor.FFT_SIZE * processor.WAVELENGTH_M / 2
        ) * processor.MPS_TO_MPH
        assert PLASTIC.detection.dc_mask_bins * mph_per_bin == pytest.approx(12.0, abs=0.1)

    @pytest.mark.parametrize("key", ["tennis", "", None, 3, "GOLF"])
    def test_unknown_ball_is_refused(self, key):
        with pytest.raises(ValueError, match="Unknown ball"):
            get_ball_profile(key)

    def test_measurements_replace_weight_and_size(self):
        mine = PLASTIC.with_measurements(mass_g=9.5, diameter_mm=44)

        assert mine.physics.mass_kg == pytest.approx(0.0095)
        assert mine.physics.radius_m == pytest.approx(0.022)
        assert mine.physics.cd == PLASTIC.physics.cd
        assert mine.detection == PLASTIC.detection
        assert mine.to_dict() == {
            "key": "plastic",
            "name": "Hard plastic ball",
            "mass_g": 9.5,
            "diameter_mm": 44.0,
        }
        assert PLASTIC.with_measurements(mass_g="10").physics.radius_m == PLASTIC.physics.radius_m
        assert PLASTIC.with_measurements() is PLASTIC

    @pytest.mark.parametrize(
        ("mass_g", "diameter_mm"),
        [(0, None), (-3, None), (float("nan"), None), ("heavy", None), (500, None), (None, 5)],
    )
    def test_implausible_measurements_are_refused(self, mass_g, diameter_mm):
        with pytest.raises(ValueError, match="Ball (weight|diameter)"):
            PLASTIC.with_measurements(mass_g=mass_g, diameter_mm=diameter_mm)

    def test_golf_ball_cannot_be_reweighed(self):
        with pytest.raises(ValueError, match="golf ball"):
            GOLF_BALL.with_measurements(mass_g=45.0)
        assert GOLF_BALL.to_dict() == {
            "key": "golf",
            "name": "Golf ball",
            "mass_g": None,
            "diameter_mm": None,
        }


class TestBallisticsWithABall:
    # simulate() outputs recorded on main before ball physics existed.
    GOLF_REFERENCE = [
        (
            _conditions(167, 10.9, 2686),
            (278.7971210104291, 33.70767403110399, 0.0, 6.88777808806432, 135),
        ),
        (
            _conditions(50, 16, 1500),
            (32.12189515508567, 2.4546924068038525, 0.0, 1.4812562488917251, 31),
        ),
        (
            _conditions(120, 16.3, 7097, la_h=2.0, axis_deg=-8.0),
            (163.06204640092963, 30.63387253269835, -5.619053472165337, 5.9958594493136035, 118),
        ),
    ]

    # Open-Birdie lib/physics.js simulateShot (flat ground, opts.ball from
    # lib/balls.js, carryOnly): [kind, mph, VLA, spin rpm, carry yd, apex ft].
    OPEN_BIRDIE_TOY = [
        ("plastic", 50, 16, 1500, 20.42569668981626, 5.503668594822927),
        ("plastic", 30, 20, 2686, 10.85023904476666, 3.3446349063994867),
        ("foam", 40, 20, 2686, 14.42454681993433, 5.439221998668254),
        ("wiffle", 60, 12, 3000, 17.65830403427847, 4.364772033313996),
    ]

    @pytest.mark.parametrize(("conditions", "expected"), GOLF_REFERENCE)
    def test_golf_flight_is_unchanged_to_the_last_digit(self, conditions, expected):
        for trajectory in (simulate(conditions), simulate(conditions, ball=None)):
            carry, apex, lateral, flight_time, point_count = expected
            assert trajectory.carry_yards == carry
            assert trajectory.apex_yards == apex
            assert trajectory.lateral_yards == lateral
            assert trajectory.flight_time_s == flight_time
            assert len(trajectory.points) == point_count

    @pytest.mark.parametrize(
        ("kind", "speed", "launch", "spin", "carry_yd", "apex_ft"), OPEN_BIRDIE_TOY
    )
    def test_toy_ball_flies_as_in_open_birdie(self, kind, speed, launch, spin, carry_yd, apex_ft):
        trajectory = simulate(_conditions(speed, launch, spin), ball=BALL_PROFILES[kind].physics)

        assert trajectory.carry_yards == pytest.approx(carry_yd, abs=0.05)
        assert trajectory.apex_yards * 3 == pytest.approx(apex_ft, abs=0.01)

    def test_air_acceleration_is_open_birdies_formula(self):
        ball = PLASTIC.physics
        vx, vy, vz, omega = 20.0, 1.5, 6.0, 280.0
        axis = (0.0, -1.0, 0.0)
        derivative = _derivatives((0, 0, 0, vx, vy, vz), omega, axis, AIR_DENSITY_STD, ball)

        v = math.hypot(vx, vy, vz)
        cd = ball.cd
        cl = _cl(omega * ball.radius_m / v) * ball.cl_scale
        q = 0.5 * AIR_DENSITY_STD * math.pi * ball.radius_m**2 * v * v
        mx = axis[1] * vz - axis[2] * vy
        my = axis[2] * vx - axis[0] * vz
        mz = axis[0] * vy - axis[1] * vx
        mlen = math.hypot(mx, my, mz)
        expected = (
            -q * cd * (vx / v) / ball.mass_kg + q * cl * (mx / mlen) / ball.mass_kg,
            -q * cd * (vy / v) / ball.mass_kg + q * cl * (my / mlen) / ball.mass_kg,
            -q * cd * (vz / v) / ball.mass_kg + q * cl * (mz / mlen) / ball.mass_kg - GRAVITY,
        )
        assert derivative[:3] == (vx, vy, vz)
        assert derivative[3:] == pytest.approx(expected, rel=1e-12)

    def test_a_12_gram_ball_at_50_mph_carries_far_less_than_a_golf_ball(self):
        launch = _conditions(50, 16, 1500)
        golf = simulate(launch)
        plastic = simulate(launch, ball=PLASTIC.physics)

        assert PLASTIC.physics.mass_kg == 0.012
        assert 8 < plastic.carry_yards < 0.7 * golf.carry_yards
        assert plastic.landing_speed_mph < golf.landing_speed_mph

    def test_a_heavier_ball_of_the_same_size_carries_farther(self):
        launch = _conditions(50, 16, 1500)
        heavy = PLASTIC.with_measurements(mass_g=30)

        assert (
            simulate(launch, ball=heavy.physics).carry_yards
            > simulate(launch, ball=PLASTIC.physics).carry_yards
        )

    def test_no_lift_without_spin(self):
        trajectory = simulate(_conditions(40, 20, 0), ball=FOAM.physics)
        no_lift = BallPhysics(FOAM.physics.mass_kg, FOAM.physics.radius_m, FOAM.physics.cd, 0.0)

        assert trajectory.carry_yards == simulate(_conditions(40, 20, 0), ball=no_lift).carry_yards


class TestThresholdsFollowTheProfile:
    @staticmethod
    def _spectrum(*peaks: tuple[int, float]) -> np.ndarray:
        magnitude = np.zeros(2048)
        for index, value in peaks:
            magnitude[index] = value
            magnitude[index - 1] = magnitude[index + 1] = value / 4
        return magnitude

    def test_magnitude_threshold(self):
        processor = RollingBufferProcessor()
        faint = self._spectrum((500, 2.0))

        assert processor._find_peaks(faint, 1, 2048) == []
        processor.ball_profile = PLASTIC
        assert processor._find_peaks(faint, 1, 2048) == [(500, 2.0)]

    def test_peak_separation(self):
        processor = RollingBufferProcessor()
        close = self._spectrum((300, 50.0), (330, 40.0))

        assert [index for index, _ in processor._find_peaks(close, 1, 2048)] == [300]
        processor.ball_profile = PLASTIC
        assert [index for index, _ in processor._find_peaks(close, 1, 2048)] == [300, 330]

    def test_dc_mask(self):
        capture = _slow_ball_capture(13.0, amplitude=200.0)
        golf = RollingBufferProcessor().process_standard(capture)
        toy = RollingBufferProcessor(ball_profile=PLASTIC).process_standard(capture)

        assert not [r for r in golf.readings if r.is_outbound]
        outbound = [r.speed_mph for r in toy.readings if r.is_outbound]
        assert outbound and max(outbound) == pytest.approx(13.0, abs=0.5)

    @pytest.mark.parametrize("club_fraction", [0.55, 0.95])
    def test_club_window(self, club_fraction):
        ball_speed = 40.0
        timeline = SpeedTimeline(
            readings=[
                SpeedReading(ball_speed * club_fraction, 9.0, 40.0, "outbound"),
                SpeedReading(ball_speed, 12.0, 60.0, "outbound"),
            ],
            sample_rate_hz=937.5,
        )
        processor = RollingBufferProcessor()

        assert processor._find_club_speed_by_magnitude(timeline, ball_speed, 60.0, 100) == (
            None,
            None,
        )
        processor.ball_profile = PLASTIC
        club, _ = processor._find_club_speed_by_magnitude(timeline, ball_speed, 60.0, 100)
        assert club == pytest.approx(ball_speed * club_fraction)

    def test_smash_factor_ceiling(self):
        assert compute_smash_factor(60.0, 30.0) is None
        assert compute_smash_factor(60.0, 30.0, max_smash_factor("plastic")) == 2.0
        golf_shot = Shot(ball_speed_mph=60.0, club_speed_mph=30.0, timestamp=datetime.now())
        toy_shot = Shot(
            ball_speed_mph=60.0,
            club_speed_mph=30.0,
            timestamp=datetime.now(),
            ball_profile="plastic",
        )
        assert golf_shot.smash_factor is None
        assert toy_shot.smash_factor == 2.0
        assert toy_shot.to_dict()["ball_profile"] == "plastic"
        assert golf_shot.to_dict()["ball_profile"] == "golf"
        processed = ProcessedCapture(
            timeline=SpeedTimeline(readings=[], sample_rate_hz=937.5),
            ball_speed_mph=60.0,
            ball_timestamp_ms=68.0,
            club_speed_mph=30.0,
            ball_profile="foam",
        )
        assert processed.smash_factor == 2.0
        assert compute_smash_factor(70.0, 30.0, max_smash_factor("plastic")) is None

    def test_trigger_floors(self):
        sound, speed, hardware = SoundTrigger(), SpeedTriggeredCapture(), HardwareTriggeredCapture()

        assert sound.min_valid_outbound_mph == 15.0
        assert speed.ball_speed_floor_mph == hardware.ball_speed_floor_mph == 35.0
        for trigger in (sound, speed, hardware):
            trigger.ball_profile = PLASTIC
        assert sound.min_valid_outbound_mph == 12.0
        assert speed.ball_speed_floor_mph == hardware.ball_speed_floor_mph == 18.0

        explicit = SpeedTriggeredCapture(min_ball_speed_mph=40.0)
        explicit.ball_profile = PLASTIC
        assert explicit.ball_speed_floor_mph == 40.0

    def test_monitor_switches_processor_trigger_and_shot_floor(self):
        monitor = RollingBufferMonitor(port=None, trigger_type="sound")
        processed = ProcessedCapture(
            timeline=SpeedTimeline(readings=[], sample_rate_hz=937.5),
            ball_speed_mph=13.0,
            ball_timestamp_ms=68.0,
        )

        assert monitor.processor.ball_profile is GOLF_BALL
        assert monitor._create_shot(processed) is None

        monitor.set_ball_profile(PLASTIC)
        assert monitor.processor.ball_profile is PLASTIC
        assert monitor.trigger.ball_profile is PLASTIC
        shot = monitor._create_shot(processed)
        assert shot is not None and shot.ball_profile == "plastic"


class TestSlowFaintToyBall:
    """A ~30 mph hollow plastic ball whose echo is below the golf magnitude floor."""

    def test_detected_with_the_plastic_profile_only(self):
        capture = _slow_ball_capture(30.0, amplitude=40.0)

        assert RollingBufferProcessor().process_capture(capture) is None

        processed = RollingBufferProcessor(ball_profile=PLASTIC).process_capture(capture)
        assert processed is not None
        assert processed.ball_speed_mph == pytest.approx(30.0, abs=1.0)
        assert processed.ball_profile == "plastic"
        assert processed.spin.spin_rpm == 0 and processed.spin.method == "skipped"

        monitor = RollingBufferMonitor(port=None, trigger_type="sound", ball_profile=PLASTIC)
        shot = monitor._create_shot(processed)
        assert shot is not None
        assert shot.ball_profile == "plastic"
        assert shot.spin_rpm is None
        assert "Spin not measured" in shot.spin_rejection_reason

    def test_sound_trigger_keeps_it_only_with_the_plastic_profile(self):
        capture = _slow_ball_capture(30.0, amplitude=40.0)
        trigger = SoundTrigger()

        golf = trigger._summarize_capture_activity(RollingBufferProcessor(), capture)
        trigger.ball_profile = PLASTIC
        toy = trigger._summarize_capture_activity(
            RollingBufferProcessor(ball_profile=PLASTIC), capture
        )

        assert golf["valid_outbound_count"] == 0
        assert toy["valid_outbound_count"] > 0
        assert toy["valid_peak_outbound_mph"] == pytest.approx(30.0, abs=1.0)

    def test_a_strong_slow_ball_is_found_by_both(self):
        capture = _slow_ball_capture(30.0, amplitude=60.0)

        golf = RollingBufferProcessor().process_capture(capture)
        toy = RollingBufferProcessor(ball_profile=PLASTIC).process_capture(capture)

        assert golf.ball_speed_mph == pytest.approx(toy.ball_speed_mph)
        assert golf.spin.method == "multitaper_ungated"
        assert toy.spin.method == "skipped"


class TestServerBallProfile:
    @pytest.fixture(autouse=True)
    def _isolate(self, monkeypatch):
        server_module._reset_shot_sequence()
        monkeypatch.setattr(server_module, "active_ball_profile", GOLF_BALL)
        monkeypatch.setattr(server_module, "ball_measurements", {})
        monkeypatch.setattr(server_module, "monitor", None)
        monkeypatch.setattr(server_module, "kld7_vertical", None)
        monkeypatch.setattr(server_module, "kld7_horizontal", None)
        monkeypatch.setattr(server_module, "camera_capture_runtime", None)
        monkeypatch.setattr(server_module, "ball_speed_correction_enabled", False)
        monkeypatch.setattr(server_module, "calculated_spin_enabled", False)
        monkeypatch.setattr(server_module, "debug_mode", False)
        monkeypatch.setattr(server_module, "sim_connectors", [])
        monkeypatch.setattr(server_module, "get_session_logger", lambda: None)
        self.emitted = []
        monkeypatch.setattr(
            server_module.socketio,
            "emit",
            lambda event, data=None, **_kwargs: self.emitted.append((event, data)),
        )

    def test_cli_flags(self):
        parser = argparse.ArgumentParser()
        server_module._add_ball_arguments(parser)

        defaults = parser.parse_args([])
        assert (defaults.ball, defaults.ball_mass_g, defaults.ball_diameter_mm) == (
            "golf",
            None,
            None,
        )
        args = parser.parse_args(
            ["--ball", "plastic", "--ball-mass-g", "10.5", "--ball-diameter-mm", "43"]
        )
        assert (args.ball, args.ball_mass_g, args.ball_diameter_mm) == ("plastic", 10.5, 43.0)
        with pytest.raises(SystemExit):
            parser.parse_args(["--ball", "tennis"])

    def test_apply_sets_the_monitor_and_remembers_measurements(self, monkeypatch):
        mock = server_module.MockLaunchMonitor(processing_step_s=0)
        monkeypatch.setattr(server_module, "monitor", mock)

        profile = server_module.apply_ball_profile("plastic", mass_g=9.5, diameter_mm=44)

        assert server_module.active_ball_profile is profile
        assert mock._ball_profile is profile
        assert profile.physics.mass_kg == pytest.approx(0.0095)
        server_module.apply_ball_profile("golf")
        assert server_module.apply_ball_profile("plastic").physics.mass_kg == pytest.approx(0.0095)
        assert server_module.apply_ball_profile("foam").physics == FOAM.physics

    def test_bad_requests_change_nothing(self):
        with pytest.raises(ValueError):
            server_module.apply_ball_profile("golf", mass_g=45)
        with pytest.raises(ValueError):
            server_module.apply_ball_profile("plastic", mass_g=-1)
        assert server_module.active_ball_profile is GOLF_BALL
        assert server_module.ball_measurements == {}

    def test_socket_events(self):
        server_module.handle_set_ball_profile({"ball": "wiffle"})
        server_module.handle_set_ball_profile({"ball": "tennis"})
        server_module.handle_get_ball_profile()

        changed, error, current = self.emitted
        assert changed[0] == "ball_profile" and changed[1]["key"] == "wiffle"
        assert changed[1]["mass_g"] == 7.3 and changed[1]["diameter_mm"] == 43.0
        assert [ball["key"] for ball in changed[1]["profiles"]] == list(BALL_PROFILES)
        assert error[0] == "ball_profile_error" and "Unknown ball" in error[1]["error"]
        assert current == changed
        assert server_module._session_start_config()["ball_profile"]["key"] == "wiffle"

    @staticmethod
    def _toy_shot(**overrides) -> Shot:
        fields = {
            "ball_speed_mph": 50.0,
            "club_speed_mph": 34.0,
            "timestamp": datetime(2026, 11, 7, 10, 0, 0),
            "club": ClubType.IRON_7,
            "launch_angle_vertical": 16.0,
            "launch_angle_horizontal": 0.0,
            "launch_angle_confidence": 0.8,
            "mode": "rolling-buffer",
            "ball_profile": "plastic",
        }
        fields.update(overrides)
        return Shot(**fields)

    @pytest.mark.parametrize("ballistics_enabled", [True, False])
    def test_a_toy_ball_shot_flies_on_its_own_physics(self, monkeypatch, ballistics_enabled):
        monkeypatch.setattr(server_module, "ballistics_enabled", ballistics_enabled)
        shot = self._toy_shot()

        server_module._finalize_shot_detected(shot, emit_event="shot")

        conditions = server_module.resolve_launch(shot)
        toy = simulate(conditions, ball=PLASTIC.physics)
        assert shot.carry_spin_adjusted == pytest.approx(toy.carry_yards)
        assert shot.carry_spin_adjusted < 0.7 * simulate(conditions).carry_yards
        assert shot.trajectory["carry_yards"] == pytest.approx(toy.carry_yards, abs=0.05)
        assert shot.estimated_carry_yards == shot.carry_spin_adjusted
        shot_events = [data for event, data in self.emitted if event == "shot"]
        reported = shot_events[-1]["shot"]
        assert reported["ball_profile"] == "plastic"
        assert reported["estimated_carry_yards"] == round(toy.carry_yards)
        assert reported["carry_spin_adjusted"] == round(toy.carry_yards)

    def test_a_measured_toy_ball_flies_on_its_measurements(self, monkeypatch):
        monkeypatch.setattr(server_module, "ballistics_enabled", True)
        server_module.apply_ball_profile("plastic", mass_g=30)
        shot = self._toy_shot()

        server_module._finalize_shot_detected(shot, emit_event="shot")

        heavy = PLASTIC.with_measurements(mass_g=30).physics
        expected = simulate(server_module.resolve_launch(shot), ball=heavy).carry_yards
        assert shot.carry_spin_adjusted == pytest.approx(expected)

    def test_golf_shot_carry_is_unchanged(self, monkeypatch):
        monkeypatch.setattr(server_module, "ballistics_enabled", True)
        shot = self._toy_shot(ball_profile="golf")

        server_module._finalize_shot_detected(shot, emit_event="shot")

        expected = simulate(server_module.resolve_launch(shot)).carry_yards
        assert shot.carry_spin_adjusted == expected
        assert shot.estimated_carry_yards != shot.carry_spin_adjusted

    def test_mock_toy_ball_shots_are_slow_and_spinless(self):
        mock = server_module.MockLaunchMonitor(processing_step_s=0)
        mock.set_ball_profile(PLASTIC)

        for _ in range(50):
            shot = mock.simulate_shot()
            assert 20.0 <= shot.ball_speed_mph <= 70.0
            assert 25.0 <= shot.club_speed_mph <= 50.0
            assert shot.spin_rpm is None and shot.spin_confidence is None
            assert shot.ball_profile == "plastic"
            assert shot.smash_factor is not None

    def test_mock_golf_shots_are_unchanged(self):
        shot = server_module.MockLaunchMonitor(processing_step_s=0).simulate_shot()

        assert shot.ball_profile == "golf"
        assert shot.spin_rpm is not None
        assert 50.0 <= shot.ball_speed_mph <= 200.0


class TestOpenConnectBallKey:
    @staticmethod
    def _resolved(ball_profile: str):
        shot = Shot(
            ball_speed_mph=45.0,
            club_speed_mph=30.0,
            timestamp=datetime.now(),
            launch_angle_vertical=18.0,
            carry_spin_adjusted=15.0,
            ball_profile=ball_profile,
        )
        return resolve_shot(shot, PlayerState(shot_counter=41))

    def test_default_message_bytes_are_unchanged(self):
        golf, plastic = self._resolved("golf"), self._resolved("plastic")

        assert plastic.ball_profile == "plastic"
        assert GSProCodec().build_shot(plastic) == GSProCodec().build_shot(golf)
        assert b"BallProfile" not in GSProCodec().build_shot(plastic)

    def test_opted_in_connector_names_the_ball(self):
        plain = GSProCodec().build_shot(self._resolved("plastic"))
        marked = GSProCodec(send_ball_profile=True).build_shot(self._resolved("plastic"))

        assert marked == plain[:-1] + b',"BallProfile":"plastic"}'
        assert json.loads(marked)["BallProfile"] == "plastic"

    def test_sim_config_flag_defaults_off(self, tmp_path):
        path = tmp_path / "sim.json"
        path.write_text(
            json.dumps(
                {
                    "connectors": [
                        {"type": "gspro", "enabled": True},
                        {"type": "partee", "enabled": True, "send_ball_profile": True},
                    ]
                }
            ),
            encoding="utf-8",
        )

        gspro, partee = load_sim_config(path)

        assert gspro.send_ball_profile is False
        assert partee.send_ball_profile is True
        assert _codec_for(gspro).send_ball_profile is False
        assert _codec_for(partee).send_ball_profile is True
