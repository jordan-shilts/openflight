"""Low-light assessment and software brightening of camera clips."""

import numpy as np
import pytest

from openflight.camera.low_light import (
    MAX_BOOSTED_NOISE,
    MAX_DIGITAL_GAIN,
    MIN_CONTRAST_TO_NOISE,
    TARGET_HIGHLIGHT,
    apply_digital_gain,
    assess_low_light,
    brighten_dim_archive,
)

SHAPE = (48, 100, 140)
BALL_CENTER = (78, 78)  # (x, y), inside the lower-centre impact area


def _clip(background, *, ball=None, noise_sd=0.0, ball_frames=24, seed=7):
    """A still scene with an optional ball that leaves after ``ball_frames``."""
    rng = np.random.default_rng(seed)
    frames = np.full(SHAPE, float(background), dtype=np.float32)
    if ball is not None:
        yy, xx = np.indices(SHAPE[1:])
        disk = (xx - BALL_CENTER[0]) ** 2 + (yy - BALL_CENTER[1]) ** 2 <= 6**2
        frames[:ball_frames, disk] = ball
    if noise_sd:
        frames += rng.normal(0.0, noise_sd, size=SHAPE)
    return np.clip(np.rint(frames), 0, 255).astype(np.uint8)


def test_bright_clip_is_left_alone():
    frames = _clip(120, ball=240, noise_sd=2.0)
    archive = {"frames": frames, "pre_trigger_count": np.int32(27)}

    result = brighten_dim_archive(archive)

    assert result.status == "normal"
    assert result.digital_gain == 1.0
    assert archive["frames"] is frames


def test_bright_ball_on_dark_mat_is_left_alone():
    # The IR-lit case the detectors were built for: dark scene, bright ball.
    result = assess_low_light(_clip(8, ball=235, noise_sd=0.8))

    assert result.status == "normal"


def test_dim_clip_with_a_visible_ball_is_brightened():
    frames = _clip(4, ball=20, noise_sd=0.6)
    archive = {"frames": frames, "pre_trigger_count": np.int32(27)}

    result = brighten_dim_archive(archive)

    assert result.status == "boosted"
    assert 1.25 <= result.digital_gain <= MAX_DIGITAL_GAIN
    assert result.contrast_to_noise >= MIN_CONTRAST_TO_NOISE
    boosted = archive["frames"]
    assert boosted.dtype == np.uint8 and boosted.shape == frames.shape
    mat = float(np.median(boosted[0]))
    ball = int(boosted[0, BALL_CENTER[1], BALL_CENTER[0]])
    assert mat <= 10  # black subtracted, the mat stays dark
    assert ball - mat >= 45  # clears the impact detector's departure threshold


def test_gain_is_capped_by_noise():
    result = assess_low_light(_clip(4, ball=40, noise_sd=2.0))

    assert result.status == "boosted"
    assert result.digital_gain <= MAX_BOOSTED_NOISE / result.noise_sd + 0.01


def test_gain_brings_the_highlight_near_white_without_clipping_it():
    result = assess_low_light(_clip(10, ball=60, noise_sd=0.5))

    boosted_highlight = (result.impact_highlight - result.black_level) * result.digital_gain
    assert result.status == "boosted"
    assert boosted_highlight == pytest.approx(TARGET_HIGHLIGHT, abs=2.0)


def test_faint_ball_in_noise_is_too_dark_and_untouched():
    frames = _clip(4, ball=7, noise_sd=1.5)
    archive = {"frames": frames}

    result = brighten_dim_archive(archive)

    assert result.status == "too_dark"
    assert result.contrast_to_noise < MIN_CONTRAST_TO_NOISE
    assert "add light" in result.message
    assert archive["frames"] is frames


def test_featureless_dark_gradient_is_not_mistaken_for_a_ball():
    # What the bench camera saw in a ~5 lux room at 1.25 ms x16: black level 16,
    # a smooth brightness falloff across the view, noise ~1 count, no ball.
    rng = np.random.default_rng(11)
    ramp = np.linspace(16.0, 30.0, SHAPE[2])[None, None, :]
    frames = np.broadcast_to(ramp, SHAPE) + rng.normal(0.0, 1.0, size=SHAPE)
    frames = np.clip(np.rint(frames), 0, 255).astype(np.uint8)

    result = assess_low_light(frames)

    assert result.status == "too_dark"
    assert result.contrast_to_noise < MIN_CONTRAST_TO_NOISE


def test_dim_ball_on_a_dim_gradient_is_still_brightened():
    rng = np.random.default_rng(12)
    ramp = np.linspace(16.0, 30.0, SHAPE[2])[None, None, :]
    frames = np.broadcast_to(ramp, SHAPE).copy()
    yy, xx = np.indices(SHAPE[1:])
    frames[:24, (xx - BALL_CENTER[0]) ** 2 + (yy - BALL_CENTER[1]) ** 2 <= 6**2] += 18
    frames = np.clip(np.rint(frames + rng.normal(0.0, 1.0, size=SHAPE)), 0, 255).astype(np.uint8)

    result = assess_low_light(frames)

    assert result.status == "boosted"


def test_black_clip_is_too_dark():
    result = assess_low_light(np.zeros(SHAPE, dtype=np.uint8))

    assert result.status == "too_dark"
    assert result.digital_gain == 1.0


@pytest.mark.parametrize(
    "frames",
    [
        np.zeros((3, 100, 140), dtype=np.uint8),  # too few frames
        np.zeros((100, 140), dtype=np.uint8),  # not a clip
        np.zeros((10, 2, 2), dtype=np.uint8),  # no image to speak of
    ],
)
def test_unusable_input_is_unavailable(frames):
    assert assess_low_light(frames).status == "unavailable"


def test_archive_without_frames_is_unavailable():
    assert brighten_dim_archive({}).status == "unavailable"


def test_noise_estimate_ignores_a_club_passing_through():
    frames = _clip(6, ball=30, noise_sd=0.8)
    frames[5:9, 50:90, 30:110] = 200  # club head sweeping the hitting area

    result = assess_low_light(frames)

    assert result.noise_sd == pytest.approx(0.8, abs=0.35)


def test_still_window_follows_the_trigger():
    # The ball leaves at frame 10; only frames before the trigger are still.
    frames = _clip(4, ball=20, noise_sd=0.6, ball_frames=10)

    early = assess_low_light(frames, still_frames=8)

    assert early.impact_highlight >= 15  # the ball is in the still background


def test_apply_digital_gain_subtracts_black_and_clips():
    frames = np.array([[[0, 4, 10, 40, 200, 255]]], dtype=np.uint8)

    boosted = apply_digital_gain(frames, black_level=4.0, gain=2.0)

    assert boosted.tolist() == [[[0, 0, 12, 72, 255, 255]]]
    assert boosted.dtype == np.uint8


def test_apply_digital_gain_accepts_wider_types_and_rejects_bad_gain():
    frames = np.array([[[-5, 300]]], dtype=np.int16)

    assert apply_digital_gain(frames, black_level=0.0, gain=1.0).tolist() == [[[0, 255]]]
    with pytest.raises(ValueError, match="positive"):
        apply_digital_gain(frames, black_level=0.0, gain=0.0)


def test_brightening_lets_the_impact_detector_find_a_dim_ball():
    pytest.importorskip("cv2")
    from openflight.camera.club_motion import detect_impact_reference_ball

    frames = _clip(4, ball=18, noise_sd=0.6)
    with pytest.raises(ValueError, match="departure"):
        detect_impact_reference_ball(frames, trigger_frame_index=27)

    archive = {"frames": frames, "pre_trigger_count": np.int32(27)}
    assert brighten_dim_archive(archive).boosted
    ball = detect_impact_reference_ball(archive["frames"], trigger_frame_index=27)

    assert ball.x == pytest.approx(BALL_CENTER[0], abs=1.0)
    assert ball.y == pytest.approx(BALL_CENTER[1], abs=1.0)


def test_brightening_cannot_rescue_a_ball_lost_in_noise():
    pytest.importorskip("cv2")
    from openflight.camera.club_motion import detect_impact_reference_ball

    archive = {"frames": _clip(4, ball=7, noise_sd=1.5), "pre_trigger_count": np.int32(27)}

    assert brighten_dim_archive(archive).status == "too_dark"
    with pytest.raises(ValueError):
        detect_impact_reference_ball(archive["frames"], trigger_frame_index=27)
