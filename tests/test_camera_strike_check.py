"""The recorder's clip check: a ball left only if the resting ball's own spot did."""

import numpy as np
import pytest

from openflight.camera.strike_check import check_strike, check_strike_in_clip

HEIGHT, WIDTH = 400, 640
TRIGGER = 35
FRAMES = 60
BALL = (300.0, 234.0)


def disc(diameter, cx, cy, oversample=4):
    yy, xx = np.mgrid[0 : HEIGHT * oversample, 0 : WIDTH * oversample]
    xx = (xx + 0.5) / oversample - 0.5
    yy = (yy + 0.5) / oversample - 0.5
    inside = (xx - cx) ** 2 + (yy - cy) ** 2 <= (diameter / 2.0) ** 2
    return inside.reshape(HEIGHT, oversample, WIDTH, oversample).mean(axis=(1, 3))


def scene_clip(*, ball_leaves, spots=(), seed=5, ball_level=210.0):
    """A ball resting at BALL on a dark mat; ``spots`` are (x, y, diameter, level)
    patches that are there before the trigger and gone after it."""
    rng = np.random.default_rng(seed)
    empty = np.full((HEIGHT, WIDTH), 40.0, dtype=np.float32)
    ball = disc(12.5, *BALL)
    with_ball = empty * (1.0 - ball) + ball_level * ball
    before = with_ball.copy()
    for x, y, diameter, level in spots:
        cover = disc(diameter, x, y)
        before = before * (1.0 - cover) + level * cover
    after = empty if ball_leaves else with_ball
    frames = []
    for index in range(FRAMES):
        frame = before if index <= TRIGGER else after
        frames.append(frame + rng.normal(0.0, 2.0, frame.shape))
    return np.clip(np.rint(frames), 0, 255).astype(np.uint8)


def test_a_struck_ball_is_seen_leaving_from_its_own_spot():
    check = check_strike(scene_clip(ball_leaves=True), TRIGGER)

    assert check.left and check.rest_left
    assert check.ball.x == pytest.approx(BALL[0], abs=1.5)
    assert check.ball.y == pytest.approx(BALL[1], abs=1.5)


def test_a_practice_swing_beside_the_ball_is_no_strike():
    """2026-12-23 seq 60, hole 12: the ball sat still; the clip check took a
    change on the golfer's legs at (70, 110), 240 px away, and the practice
    swing was played as the tee shot."""
    frames = scene_clip(ball_leaves=False, spots=[(70.0, 110.0, 9.0, 120.0)])

    check = check_strike(frames, TRIGGER)

    assert check.found is not None  # the departure search alone still takes the legs
    assert not check.left
    assert "no resting ball's spot emptied" in check.note


def test_with_the_last_ball_known_the_practice_swing_is_still_no_strike():
    frames = scene_clip(ball_leaves=False, spots=[(70.0, 110.0, 9.0, 120.0)])

    assert not check_strike(frames, TRIGGER, previous=(302.0, 233.0)).left


def test_a_ball_hit_from_elsewhere_on_the_mat_still_counts():
    """A second ball sits still while the struck one, on the same rows, leaves
    from 150 px beside it: that spot emptied, so it is the ball."""
    frames = scene_clip(ball_leaves=False, spots=[(450.0, 236.0, 12.5, 200.0)])

    check = check_strike(frames, TRIGGER)

    assert check.left


def test_a_reflection_below_an_emptied_spot_is_reported_at_the_spot(monkeypatch):
    """2026-12-23 seq 97 (and 24, 70, 77, 83): the change found was the floor
    reflection or the screen, 30-70 px from the ball; the ball itself had left.
    The check reports the resting ball's spot and size, not the reflection's."""
    from openflight.camera import strike_check
    from openflight.camera.ball_size import BallSize

    reflection = BallSize(x=300.0, y=264.0, diameter_px=9.4, contrast=23.0, found_by="loose")
    monkeypatch.setattr(strike_check, "measure_ball_before_impact", lambda *_a, **_k: reflection)

    check = check_strike(scene_clip(ball_leaves=True), TRIGGER)

    assert check.left and check.rest_left
    assert check.found is reflection
    assert check.ball.found_by == "resting_ball"
    assert check.ball.y == pytest.approx(BALL[1], abs=1.5)
    assert check.ball.diameter_px == pytest.approx(12.5, abs=1.5)


def test_a_hand_in_front_of_the_lens_with_no_ball_is_no_strike():
    """2026-12-19 15:28 (folder 20261212_230200) clip 10: no ball anywhere; a
    hand holding a phone moved in front of the lens (a 12.6 px change at the
    bottom edge) while the OPS read a 42 mph "chip", and it posted."""
    rng = np.random.default_rng(3)
    empty = np.full((HEIGHT, WIDTH), 40.0, dtype=np.float32)
    hand = disc(12.6, 281.5, 372.5)
    with_hand = empty * (1.0 - hand) + 180.0 * hand
    frames = [
        (with_hand if index <= TRIGGER else empty) + rng.normal(0.0, 2.0, empty.shape)
        for index in range(FRAMES)
    ]
    frames = np.clip(np.rint(frames), 0, 255).astype(np.uint8)

    check = check_strike(frames, TRIGGER)

    assert not check.left


def _with_level(frames, levels):
    """Set the ball's 15 x 15 patch to ``levels[i]`` of its resting brightness."""
    frames = frames.astype(np.float32)
    empty_value, ball_value = 40.0, 210.0
    ball = disc(12.5, *BALL)[226:243, 292:309]
    for index, fraction in enumerate(levels):
        value = empty_value + fraction * (ball_value - empty_value)
        frames[index, 226:243, 292:309] = empty_value * (1.0 - ball) + value * ball
    return np.clip(np.rint(frames), 0, 255).astype(np.uint8)


def test_a_club_resting_over_the_spot_after_impact_still_counts():
    """2026-12-12 14:11 seq 10, a 9-iron: the club stayed over the ball's spot
    for a while after impact. The ball left sharply and the spot was empty by
    the clip's end."""
    levels = [1.0] * (TRIGGER + 1) + [0.0] + [0.6] * 12 + [0.0] * (FRAMES - TRIGGER - 14)

    check = check_strike(_with_level(scene_clip(ball_leaves=True), levels), TRIGGER)

    assert check.left


def test_a_leg_sliding_over_the_ball_is_no_strike():
    """A leg or an arm that covers the ball takes many frames to darken its spot,
    a struck ball 1 to 4."""
    fade = [1.0 - 0.1 * step for step in range(1, 11)]
    levels = [1.0] * (TRIGGER - 3) + fade + [0.0] * (FRAMES - TRIGGER + 3 - len(fade))

    check = check_strike(_with_level(scene_clip(ball_leaves=True), levels), TRIGGER)

    assert not check.left


def test_a_ball_that_comes_back_to_its_spot_is_no_strike():
    """A ball nudged off its spot and set back (or a waggle hiding it for a
    few frames) is there again at the clip's end."""
    levels = [1.0] * (TRIGGER + 1) + [0.0] * 6 + [1.0] * (FRAMES - TRIGGER - 7)

    check = check_strike(_with_level(scene_clip(ball_leaves=True), levels), TRIGGER)

    assert not check.left


def test_something_moving_beside_the_ball_before_impact_is_no_strike():
    """Real strikes changed at most 4.7 % of the ring 12-30 px around the ball in
    the frames t-8..t-4; a hand or a foot there is not a club arriving."""
    frames = scene_clip(ball_leaves=True).astype(np.float32)
    for index in range(TRIGGER - 8, TRIGGER - 2):
        frames[index, 210:258, 320:328] = 200.0  # a foot beside the ball
    frames = np.clip(frames, 0, 255).astype(np.uint8)

    assert not check_strike(frames, TRIGGER).left


def test_a_ball_outside_the_usual_spot_is_found_near_the_last_one():
    """A camera moved or a ball teed far to one side: the last accepted ball's
    surroundings are always looked at."""
    far = (560.0, 150.0)
    rng = np.random.default_rng(9)
    empty = np.full((HEIGHT, WIDTH), 40.0, dtype=np.float32)
    ball = disc(12.5, *far)
    with_ball = empty * (1.0 - ball) + 210.0 * ball
    frames = [
        (with_ball if index <= TRIGGER else empty) + rng.normal(0.0, 2.0, empty.shape)
        for index in range(FRAMES)
    ]
    frames = np.clip(np.rint(frames), 0, 255).astype(np.uint8)

    assert not check_strike(frames, TRIGGER).left
    check = check_strike(frames, TRIGGER, previous=(555.0, 152.0))
    assert check.left
    assert check.ball.x == pytest.approx(far[0], abs=1.5)


def test_no_change_at_all_is_no_strike():
    check = check_strike(scene_clip(ball_leaves=False), TRIGGER)

    assert not check.left and check.found is None


def test_an_unreadable_clip_saw_no_ball(tmp_path):
    assert not check_strike_in_clip(tmp_path).left


def test_the_record_says_what_was_checked():
    record = check_strike(scene_clip(ball_leaves=True), TRIGGER).to_record()

    assert record["left"] is True
    assert record["rest_left"] is True
    assert len(record["ball"]) == 3
    assert record["spot"]["sharp_frames"] <= 4
    assert record["spot"]["end_level"] < 0.3


def test_a_clip_too_short_to_watch_the_spot_keeps_the_departure_search_s_word():
    frames = scene_clip(ball_leaves=True)

    check = check_strike(frames[10:], TRIGGER - 10)  # 25 frames before the trigger

    assert check.left and not check.rest_left
    assert "too short" in check.note
