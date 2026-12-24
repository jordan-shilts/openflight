"""A resting ball's apparent width, measured from the spot it leaves at impact."""

import numpy as np
import pytest

from openflight.camera.ball_size import measure_ball_before_impact, measure_ball_in_clip

HEIGHT, WIDTH = 400, 640
TRIGGER = 35
FRAMES = 60


def disc_mask(diameter, cx=416.0, cy=242.0, oversample=8):
    """Anti-aliased coverage of a disc: the fraction of each pixel it fills."""
    yy, xx = np.mgrid[0 : HEIGHT * oversample, 0 : WIDTH * oversample]
    xx = (xx + 0.5) / oversample - 0.5
    yy = (yy + 0.5) / oversample - 0.5
    inside = (xx - cx) ** 2 + (yy - cy) ** 2 <= (diameter / 2.0) ** 2
    return inside.reshape(HEIGHT, oversample, WIDTH, oversample).mean(axis=(1, 3))


def clip(
    diameter=15.0,
    *,
    background=30.0,
    ball=160.0,
    noise=2.0,
    seed=1,
    leaves=True,
    edit_before=None,
    edit_all=None,
):
    """A swing clip: the ball rests until impact and is gone after it."""
    rng = np.random.default_rng(seed)
    scene = np.full((HEIGHT, WIDTH), background, dtype=np.float32)
    scene[120:160, 150:520] = 230.0  # the bright strip of light under the door
    coverage = disc_mask(diameter)
    with_ball = scene * (1.0 - coverage) + ball * coverage
    if edit_before is not None:
        with_ball = edit_before(with_ball.copy(), scene)
    frames = []
    for index in range(FRAMES):
        frame = (with_ball if index <= TRIGGER or not leaves else scene).copy()
        if edit_all is not None:
            edit_all(frame, index)
        frames.append(frame + rng.normal(0.0, noise, frame.shape))
    return np.clip(np.rint(frames), 0, 255).astype(np.uint8)


@pytest.mark.parametrize("diameter", [10.0, 15.0, 22.5])
def test_the_width_of_a_resting_ball_is_measured_to_a_fraction_of_a_pixel(diameter):
    ball = measure_ball_before_impact(clip(diameter), trigger_frame_index=TRIGGER)

    assert ball is not None
    assert ball.diameter_px == pytest.approx(diameter, abs=0.35)
    assert ball.x == pytest.approx(416.0, abs=1.0)
    assert ball.y == pytest.approx(242.0, abs=1.0)


def test_a_dim_scene_still_measures():
    frames = clip(15.0, background=18.0, ball=60.0, noise=3.0)

    ball = measure_ball_before_impact(frames, trigger_frame_index=TRIGGER)

    assert ball is not None
    assert ball.diameter_px == pytest.approx(15.0, abs=0.7)


def test_width_survives_grass_hiding_the_bottom_of_the_ball():
    def hide_bottom(frame, scene):
        frame[248:] = scene[248:]  # everything below the ball's centre line + 6 px
        return frame

    ball = measure_ball_before_impact(
        clip(15.0, edit_before=hide_bottom), trigger_frame_index=TRIGGER
    )

    assert ball is not None
    assert ball.diameter_px == pytest.approx(15.0, abs=0.7)


def test_the_club_passing_through_does_not_disturb_the_measurement():
    def club(frame, index):
        if TRIGGER - 6 <= index <= TRIGGER + 4:
            x = 300 + (index - TRIGGER) * 30
            frame[225:255, x : x + 45] = 210.0

    ball = measure_ball_before_impact(clip(15.0, edit_all=club), trigger_frame_index=TRIGGER)

    assert ball is not None
    assert ball.diameter_px == pytest.approx(15.0, abs=0.35)


def test_a_bright_patch_that_slowly_dims_is_not_a_ball():
    """From a real clip: light drifting off a patch for 60 frames passed every shape test."""
    yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH]
    patch = (xx - 300) ** 2 + (yy - 250) ** 2 <= 7.5**2

    def fade(frame, index):
        frame[patch] = 227.0 - index * 0.5

    frames = clip(leaves=False, ball=30.0, edit_all=fade)

    assert measure_ball_before_impact(frames, trigger_frame_index=TRIGGER) is None


@pytest.mark.parametrize(("cx", "cy"), [(630.0, 200.0), (10.0, 200.0), (320.0, 30.0)])
def test_something_at_the_edge_of_the_frame_is_not_the_ball(cx, cy):
    coverage = disc_mask(15.0, cx=cx, cy=cy)
    before = 30.0 * (1.0 - coverage) + 160.0 * coverage
    frames = np.stack(
        [before if index <= TRIGGER else np.full_like(before, 30.0) for index in range(FRAMES)]
    )

    assert measure_ball_before_impact(frames.astype(np.uint8), trigger_frame_index=TRIGGER) is None


def test_a_slow_fade_elsewhere_does_not_hide_the_real_ball():
    yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH]
    patch = (xx - 200) ** 2 + (yy - 300) ** 2 <= 9.0**2

    def fade(frame, index):
        frame[patch] = 240.0 - index * 1.5  # stronger than the ball, but gradual

    ball = measure_ball_before_impact(clip(15.0, edit_all=fade), trigger_frame_index=TRIGGER)

    assert ball is not None
    assert ball.diameter_px == pytest.approx(15.0, abs=0.35)
    assert ball.x == pytest.approx(416.0, abs=1.0)


def test_a_ball_that_never_left_is_not_measured():
    assert measure_ball_before_impact(clip(leaves=False), trigger_frame_index=TRIGGER) is None


def test_something_large_leaving_is_not_a_ball():
    def foot(frame, scene):
        frame[250:330, 200:380] = 150.0
        return frame

    moved = clip(leaves=True, ball=30.0, edit_before=foot)

    assert measure_ball_before_impact(moved, trigger_frame_index=TRIGGER) is None


def test_a_thin_streak_leaving_is_not_a_ball():
    def shaft(frame, scene):
        frame[200:300, 300:304] = 200.0
        return frame

    assert (
        measure_ball_before_impact(clip(ball=30.0, edit_before=shaft), trigger_frame_index=TRIGGER)
        is None
    )


@pytest.mark.parametrize("trigger", [-1, FRAMES, 5])
def test_an_impossible_trigger_position_measures_nothing(trigger):
    assert measure_ball_before_impact(clip(), trigger_frame_index=trigger) is None


def test_a_clip_too_short_or_the_wrong_shape_measures_nothing():
    assert measure_ball_before_impact(clip()[:20], trigger_frame_index=10) is None
    assert measure_ball_before_impact(clip()[0], trigger_frame_index=10) is None


def test_a_saved_clip_is_measured(tmp_path):
    np.savez(tmp_path / "frames.npz", frames=clip(15.0), pre_trigger_count=TRIGGER + 1)

    ball = measure_ball_in_clip(tmp_path)

    assert ball is not None
    assert ball.diameter_px == pytest.approx(15.0, abs=0.35)


def test_a_missing_or_incomplete_clip_measures_nothing(tmp_path):
    assert measure_ball_in_clip(tmp_path / "nope") is None
    np.savez(tmp_path / "frames.npz", frames=clip(15.0))
    assert measure_ball_in_clip(tmp_path) is None


def test_a_fainter_change_touching_the_ball_does_not_hide_it():
    """The impact screen billowing after the strike darkened the mat beside the ball."""

    def screen_billows(frame, index):
        if index >= TRIGGER + 8:
            frame[236:250, 300:430] -= 20.0

    ball = measure_ball_before_impact(
        clip(15.0, edit_all=screen_billows), trigger_frame_index=TRIGGER
    )

    assert ball is not None
    assert ball.x == pytest.approx(416.0, abs=1.0)
    assert ball.y == pytest.approx(242.0, abs=1.5)
    assert ball.diameter_px == pytest.approx(15.0, abs=1.0)


def teed_clip(*, tee=True, cy=224.0, seed=3):
    """A ball on a low tee: ball, tee and the tee's lit top leave as one tall blob."""
    rng = np.random.default_rng(seed)
    scene = np.full((HEIGHT, WIDTH), 30.0, dtype=np.float32)
    coverage = disc_mask(12.5, cx=300.0, cy=cy)
    teed = scene * (1.0 - coverage) + 170.0 * coverage
    if tee:
        top = int(cy + 5)
        teed[top : top + 14, 299:302] = 170.0  # the tee under the ball (3 px), gone with it
    frames = []
    for index in range(FRAMES):
        frame = (teed if index <= TRIGGER else scene).copy()
        frames.append(frame + rng.normal(0.0, 2.0, frame.shape))
    return np.clip(np.rint(frames), 0, 255).astype(np.uint8)


def test_a_ball_on_a_low_tee_is_seen_leaving():
    """2026-12-23 seq 21, 22, 36, 63: the driver's teed ball and its tee made one
    tall blob, the clip check saw no ball leave and four real drives were lost."""
    ball = measure_ball_before_impact(teed_clip(), trigger_frame_index=TRIGGER)

    assert ball is not None
    assert ball.x == pytest.approx(300.0, abs=1.5)
    assert ball.y == pytest.approx(224.0, abs=2.0)
    assert ball.diameter_px == pytest.approx(12.5, abs=1.0)


def test_a_teed_blob_far_from_where_balls_rest_is_not_opened_into_a_ball():
    frames = teed_clip(cy=120.0)  # high in the frame: an arm or a shaft, never a resting ball

    assert measure_ball_before_impact(frames, trigger_frame_index=TRIGGER) is None


def test_the_search_that_found_the_ball_is_named():
    assert measure_ball_before_impact(clip(15.0), trigger_frame_index=TRIGGER).found_by == (
        "candidates"
    )
    assert measure_ball_before_impact(teed_clip(), trigger_frame_index=TRIGGER).found_by == "opened"


def test_the_opened_search_follows_the_resting_balls_row():
    """2026-12-19's ball sat at row ~248 (0.62 of the frame), below the fixed
    band: six wedge strikes from the mat went unseen. With the resting ball's
    row known, the band is taken around it."""
    frames = teed_clip(cy=250.0)

    assert measure_ball_before_impact(frames, trigger_frame_index=TRIGGER) is None
    ball = measure_ball_before_impact(frames, trigger_frame_index=TRIGGER, rest_row=250.0)
    assert ball is not None and ball.found_by == "opened"
    assert ball.y == pytest.approx(250.0, abs=2.0)
    assert measure_ball_before_impact(frames, trigger_frame_index=TRIGGER, rest_row=180.0) is None
