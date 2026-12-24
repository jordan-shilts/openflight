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
    assert check.verdict == "stayed"
    assert check.stayed_at == pytest.approx(BALL, abs=2)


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
    assert check.verdict == "unknown"  # no resting ball: the check can't say it stayed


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


def test_a_ball_outside_the_usual_spot_is_found_with_or_without_the_last_one():
    """A camera moved or a ball teed far to one side: the last accepted ball's
    surroundings are always looked at, and with no spot emptied in the usual
    window the whole width is (review item: a first shot, or a moved monitor,
    lost every strike outside SPOT_ROWS / SPOT_COLS)."""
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

    for previous in (None, (555.0, 152.0)):
        check = check_strike(frames, TRIGGER, previous=previous)
        assert check.left and check.verdict == "left"
        assert check.ball.x == pytest.approx(far[0], abs=1.5)


def test_no_change_at_all_is_no_strike():
    check = check_strike(scene_clip(ball_leaves=False), TRIGGER)

    assert not check.left and check.found is None
    assert check.verdict == "stayed"


def test_an_unreadable_clip_saw_no_ball(tmp_path):
    check = check_strike_in_clip(tmp_path)

    assert not check.left
    assert check.verdict == "unknown"


def test_a_corrupt_clip_is_unknown_not_a_crash(tmp_path):
    """A clip damaged on the SD card raised BadZipFile, which nothing caught, and
    the recorder's camera loop could stop."""
    (tmp_path / "frames.npz").write_bytes(b"PK\x03\x04 not a zip at all" * 40)

    check = check_strike_in_clip(tmp_path)

    assert not check.left and check.verdict == "unknown"
    assert check.note == "clip unreadable"


def test_the_record_says_what_was_checked():
    record = check_strike(scene_clip(ball_leaves=True), TRIGGER).to_record()

    assert record["left"] is True
    assert record["verdict"] == "left"
    assert record["rest_left"] is True
    assert len(record["ball"]) == 3
    assert record["spot"]["sharp_frames"] <= 4
    assert record["spot"]["end_level"] < 0.3


def test_a_clip_too_short_to_watch_the_spot_keeps_the_departure_search_s_word():
    frames = scene_clip(ball_leaves=True)

    check = check_strike(frames[10:], TRIGGER - 10)  # 25 frames before the trigger

    assert check.left and not check.rest_left
    assert "too short" in check.note


# The stress test (2026-12-23): the same strikes under another lamp, another
# trigger timing, another player. None of these may turn on the absolute numbers
# of the nine sessions the rule was tuned on.


def _plain_clip(*, mat, ball_level, gone_at=TRIGGER + 1, seed=11):
    """A ball on a plain mat that is gone from ``gone_at`` on."""
    rng = np.random.default_rng(seed)
    empty = np.full((HEIGHT, WIDTH), float(mat), dtype=np.float32)
    ball = disc(12.5, *BALL)
    with_ball = empty * (1.0 - ball) + float(ball_level) * ball
    frames = [
        (with_ball if index < gone_at else empty) + rng.normal(0.0, 2.0, empty.shape)
        for index in range(FRAMES)
    ]
    return np.clip(np.rint(frames), 0, 255).astype(np.uint8)


def test_a_ball_on_a_bright_mat_still_counts():
    """The ball is clipped at the sensor's white, so a brighter lamp or mat makes
    its level smaller, not larger: on 2026-12-11 the mat read 101 and the balls
    116-120, and 30 % more light took them under an absolute floor of 100."""
    check = check_strike(_plain_clip(mat=170, ball_level=255), TRIGGER)

    assert check.left and check.rest_left


def test_a_ball_under_a_dimmer_lamp_still_counts():
    """The 2026-12-11 mat (101) under 0.8 times the light: mat 80, ball 175,
    a level of 95 (the old floor was 100)."""
    check = check_strike(_plain_clip(mat=80, ball_level=175), TRIGGER)

    assert check.left and check.rest_left


def test_a_faint_spot_is_no_ball():
    """A spot well under the light's headroom is not a resting ball."""
    check = check_strike(_plain_clip(mat=40, ball_level=75), TRIGGER)

    assert not check.left


@pytest.mark.parametrize("frames_after_trigger", [7, 9, 10])
def test_a_ball_struck_after_an_early_trigger_still_counts(frames_after_trigger):
    """A slow swing fires the motion trigger early: on 2026-12-19 a 39 mph 7-iron
    left its spot 7 frames after the trigger, and a chip (clip 81) 9."""
    frames = _plain_clip(mat=40, ball_level=210, gone_at=TRIGGER + frames_after_trigger)

    check = check_strike(frames, TRIGGER)

    assert check.left and check.rest_left


def test_a_ball_that_left_long_after_the_trigger_is_no_strike():
    """Feet walking past (2026-12-23 #86) and a ball sliding off its tee (Dec 19
    clip 48) emptied the spot 13-14 frames after the trigger."""
    frames = _plain_clip(mat=40, ball_level=210, gone_at=TRIGGER + 14)

    assert not check_strike(frames, TRIGGER).left


@pytest.mark.parametrize("frames_early", [2, 4, 6])
def test_a_ball_that_left_just_before_a_late_trigger_still_counts(frames_early):
    """A trigger read late (the trigger thread behind, a dropped frame) puts the
    departure before the trigger frame; 3 frames lost 148 of 192 real strikes."""
    frames = _plain_clip(mat=40, ball_level=210, gone_at=TRIGGER + 1 - frames_early)

    check = check_strike(frames, TRIGGER)

    assert check.left and check.rest_left


def test_a_club_over_the_spot_just_after_impact_still_counts():
    """2026-12-23 #25 under a brighter lamp: the clubhead passing over the spot
    held it at 0.33-0.40 of the ball's level for 3 frames after the ball left."""
    levels = [1.0] * (TRIGGER) + [0.35, 0.4, 0.4, 0.45] + [0.0] * (FRAMES - TRIGGER - 4)

    check = check_strike(_with_level(scene_clip(ball_leaves=True), levels), TRIGGER)

    assert check.left


def test_a_dark_shoe_left_over_the_spot_is_no_strike():
    """An emptied spot shows the mat; a dark shoe over it is far darker than the
    mat was (Dec 19 clips 43 and 50, 2026-12-23 #102: -0.8 to -2.5 of the level)."""
    frames = _plain_clip(mat=100, ball_level=190).astype(np.float32)
    frames[TRIGGER + 1 :, 228:241, 294:307] = 5.0  # only the ball's spot, the ring stays
    frames = np.clip(frames, 0, 255).astype(np.uint8)

    assert not check_strike(frames, TRIGGER).left


# The accuracy review of 8d9c74e / 4a11977: "no ball left" must mean a resting
# ball was seen to stay. Every case below was a strike the older departure search
# posted and the spot check dropped; none of them may come out "stayed".


def test_only_a_resting_ball_still_there_is_stayed():
    """A ball that sat still to the end is "stayed"; a clip with no resting ball
    in it is "unknown": the check can't say no ball left."""
    assert check_strike(scene_clip(ball_leaves=False), TRIGGER).verdict == "stayed"
    rng = np.random.default_rng(2)
    empty = np.full((FRAMES, HEIGHT, WIDTH), 40.0) + rng.normal(0.0, 2.0, (FRAMES, HEIGHT, WIDTH))
    nothing = check_strike(np.clip(np.rint(empty), 0, 255).astype(np.uint8), TRIGGER)
    assert nothing.verdict == "unknown" and not nothing.left


def _clubhead_through_the_ring(frames, *, level=200.0, frames_before=(8, 3)):
    """A bright clubhead passing beside the ball, inside the ring 12-30 px around
    it, in the frames just before impact (an 18-24 mph chip's slow club)."""
    frames = frames.astype(np.float32)
    x0, y0 = int(BALL[0]) - 44, int(BALL[1]) - 7
    for step, index in enumerate(range(TRIGGER - frames_before[0], TRIGGER - frames_before[1] + 1)):
        x = x0 + 4 * step
        frames[index, y0 : y0 + 14, x : x + 24] = level
    return np.clip(frames, 0, 255).astype(np.uint8)


@pytest.mark.parametrize("seed", [5, 6])
def test_a_slow_chip_with_its_clubhead_in_view_is_never_stayed(seed):
    """Review item: 18 and 24 mph chips with the clubhead visible beside the ball
    before impact were dropped: the ring rule took the club for a hand or a foot,
    and "no spot emptied" overruled both radars. Ring motion alone can't tell."""
    frames = _clubhead_through_the_ring(scene_clip(ball_leaves=True, seed=seed))

    check = check_strike(frames, TRIGGER)

    assert check.verdict == "unknown"
    assert any("moved beside" in why for *_xy, why in check.unclear)


@pytest.mark.parametrize("frames_to_clear", [6, 8, 10])
def test_a_slow_low_chip_that_takes_many_frames_to_clear_is_never_stayed(frames_to_clear):
    """Review item: a 15 mph chip at 5 degrees rolls out of its spot over more than
    4 frames (SHARP_MAX_FRAMES); it was lost even with both radars agreeing. Its
    spot may pass as a departure (the 0.8 -> 0.5 drop within 2 frames) or not;
    it is never "stayed", so the radars and the camera's track keep their say
    (the recorder tests)."""
    fade = [1.0 - (step + 1) / frames_to_clear for step in range(frames_to_clear)]
    levels = [1.0] * (TRIGGER + 1) + fade + [0.0] * (FRAMES - TRIGGER - 1 - frames_to_clear)

    check = check_strike(_with_level(scene_clip(ball_leaves=True), levels), TRIGGER)

    assert check.verdict in ("left", "unknown")
    if frames_to_clear >= 8:
        assert check.verdict == "unknown"


@pytest.mark.parametrize("ball_xy", [(80.0, 160.0), (600.0, 290.0), (320.0, 140.0)])
def test_a_ball_outside_the_usual_window_still_counts(ball_xy):
    """Review item: a ball outside SPOT_ROWS / SPOT_COLS (a first shot, a moved
    monitor) was lost on every shot; with no last ball there was no recovery."""
    rng = np.random.default_rng(4)
    empty = np.full((HEIGHT, WIDTH), 40.0, dtype=np.float32)
    ball = disc(12.5, *ball_xy)
    with_ball = empty * (1.0 - ball) + 210.0 * ball
    frames = [
        (with_ball if index <= TRIGGER else empty) + rng.normal(0.0, 2.0, empty.shape)
        for index in range(FRAMES)
    ]
    frames = np.clip(np.rint(frames), 0, 255).astype(np.uint8)

    check = check_strike(frames, TRIGGER)

    assert check.left and check.verdict == "left"
    assert check.ball.x == pytest.approx(ball_xy[0], abs=4)
    assert check.ball.y == pytest.approx(ball_xy[1], abs=4)


@pytest.mark.parametrize("mat, ball_level", [(40, 110), (40, 130), (25, 100), (90, 160)])
def test_a_ball_not_far_above_the_mat_still_counts(mat, ball_level):
    """Review item: a ball under about 120 levels above its mat was dropped (a dim
    lamp: the ball no longer clips at white, so its level is a share of the mat's
    headroom far under 0.4). The 2026-12-06 balls read 109-116 under the lamp of
    that day; at 0.6 times its light they read about 65."""
    check = check_strike(_plain_clip(mat=mat, ball_level=ball_level), TRIGGER)

    assert check.left and check.verdict == "left"


def test_a_dim_ball_that_stayed_is_stayed():
    check = check_strike(_plain_clip(mat=40, ball_level=110, gone_at=FRAMES), TRIGGER)

    assert check.verdict == "stayed"


def test_a_ball_leaving_as_the_clip_ends_is_not_stayed():
    """Only a ball still there in the clip's last frames stayed."""
    check = check_strike(_plain_clip(mat=40, ball_level=210, gone_at=FRAMES - 2), TRIGGER)

    assert check.verdict != "stayed"


# --- a second ball in view: the one that stayed is no word on the one struck ------

SECOND = (420.0, 250.0, 12.5, 210.0)  # stays
STRUCK = (250.0, 235.0, 12.5)


def two_ball_clip(struck_level, *, shaded=(), left=True, second=SECOND):
    """A second ball that stays; the struck one at ``struck_level``, darker on the
    ``shaded`` frames, gone from the frame after the trigger."""
    rng = np.random.default_rng(8)
    x, y, diameter, level = second
    cover = disc(diameter, x, y)
    scene = 40.0 * (1.0 - cover) + level * cover
    ball = disc(STRUCK[2], *STRUCK[:2])
    frames = []
    for index in range(FRAMES):
        frame = scene
        if index <= TRIGGER or not left:
            share = 0.5 if index in shaded else 1.0
            frame = scene * (1.0 - ball) + (40.0 + share * (struck_level - 40.0)) * ball
        frames.append(frame + rng.normal(0.0, 1.5, frame.shape))
    return np.clip(np.rint(frames), 0, 255).astype(np.uint8)


@pytest.mark.parametrize(
    ("struck_level", "shaded"), [(75.0, ()), (210.0, range(18, 26)), (210.0, range(22, 27))]
)
def test_a_struck_ball_hard_to_watch_beside_one_that_stayed_is_unknown(struck_level, shaded):
    check = check_strike(two_ball_clip(struck_level, shaded=shaded), TRIGGER)

    assert not check.left
    assert check.verdict == "unknown"
    assert check.stayed_at == pytest.approx(SECOND[:2], abs=3)


def test_a_shaded_second_ball_that_is_still_there_leaves_the_verdict_stayed():
    frames = two_ball_clip(210.0, shaded=range(18, 26), left=False)

    assert check_strike(frames, TRIGGER).verdict == "stayed"


def test_a_club_moving_about_beside_the_ball_leaves_the_verdict_stayed():
    """A waggle beside the ball, then a practice swing: the clubhead was never still
    on one spot, so it was no ball there."""
    frames = scene_clip(ball_leaves=False).astype(np.float32)
    for index in range(TRIGGER + 1):
        x = 360 + int(round(12 * np.sin(index / 2.0)))
        frames[index, 228:240, x - 6 : x + 6] = 200.0
    frames = np.clip(frames, 0, 255).astype(np.uint8)

    assert check_strike(frames, TRIGGER).verdict == "stayed"


@pytest.mark.parametrize("spot", [(300.0, 110.0, 12.5, 160.0), (200.0, 260.0, 8.0, 75.0)])
def test_a_change_no_ball_makes_leaves_the_verdict_stayed(spot):
    """Above the mat, or much narrower than the ball that stayed (seq 60's legs)."""
    check = check_strike(scene_clip(ball_leaves=False, spots=[spot]), TRIGGER)

    assert check.verdict == "stayed"


# A ball covered or pushed is not a ball struck (2026-12-19 16:52, folder
# 20261219_164356 #4: a shoe slid over the resting ball, the TI read 101.7 mph).
# Synthetic frames with the shapes of those clips; no recordings of people here.


def _box(y0, y1, x0, x1):
    mask = np.zeros((HEIGHT, WIDTH), dtype=np.float32)
    mask[max(0, y0) : max(0, y1), max(0, x0) : max(0, x1)] = 1.0
    return mask


def _clip(frame_at, seed=7):
    rng = np.random.default_rng(seed)
    frames = [frame_at(index) + rng.normal(0.0, 2.0, (HEIGHT, WIDTH)) for index in range(FRAMES)]
    return np.clip(np.rint(frames), 0, 255).astype(np.uint8)


def _mat_with_ball(ball_xy=BALL, diameter=12.5):
    empty = np.full((HEIGHT, WIDTH), 40.0, dtype=np.float32)
    ball = disc(diameter, *ball_xy)
    return empty, empty * (1.0 - ball) + 210.0 * ball


def test_a_leg_standing_over_the_ball_after_it_went_dark_is_not_a_strike():
    """Dec 19 #7, #8, #12 and 20261219_165406 #35: a leg or a body came down over
    the ball, its spot went dark in one frame and stayed dark, as a struck ball's
    does; but the change over the spot is far bigger than any clubhead."""
    empty, with_ball = _mat_with_ball()
    leg = _box(150, 300, 230, 340)

    def frame_at(index):
        if index <= TRIGGER:
            return with_ball
        return empty * (1.0 - leg) + 15.0 * leg

    check = check_strike(_clip(frame_at), TRIGGER)

    assert not check.left
    assert check.verdict == "unknown" and check.covered
    assert "bigger than a club" in check.note
    assert check.to_record()["covered"] is True


def test_a_ball_pushed_a_little_aside_is_not_a_strike():
    """Dec 19 #5 and #6: a foot pushed the ball, which rolled a short way and came
    to rest beside its spot; the spot itself emptied in a frame."""
    empty, with_ball = _mat_with_ball()
    pushed = disc(12.5, BALL[0] + 35.0, BALL[1])
    pushed_frame = empty * (1.0 - pushed) + 210.0 * pushed

    check = check_strike(
        _clip(lambda index: with_ball if index <= TRIGGER else pushed_frame), TRIGGER
    )

    assert not check.left
    assert check.covered
    assert "came to rest beside it" in check.note


def test_a_shoe_sliding_over_a_small_ball_is_not_a_strike():
    """Dec 19 #4: a dark shoe that stood beside a small ball (about 6 px) slid
    over it, 3 px a frame, its toe's lit rim first, and covered the lit strip of
    mat under it. The shoe was there before the swing and is hardly darker than
    the mat, so little of the frame changed; but nothing ball-shaped left."""
    background = np.full((HEIGHT, WIDTH), 27.0, dtype=np.float32)
    background[238:246] = 48.0  # the lit strip of mat
    ball_xy = (266.0, 233.0)
    ball = disc(6.0, *ball_xy)
    rng = np.random.default_rng(11)

    def frame_at(index):
        toe = int(round(ball_xy[0] - 6.0 + 3.0 * (index - TRIGGER)))
        frame = background * (1.0 - ball) + 240.0 * ball
        frame[222:250, 150:toe] = 30.0  # the shoe
        frame[222:250, max(150, toe - 3) : toe] = 70.0  # its toe's rim
        return frame

    frames = [frame_at(index) + rng.normal(0.0, 2.0, (HEIGHT, WIDTH)) for index in range(FRAMES)]
    frames = np.clip(np.rint(frames), 0, 255).astype(np.uint8)

    check = check_strike(frames, TRIGGER)

    assert not check.left
    assert check.verdict == "unknown" and check.covered
    assert "nothing ball-shaped left it" in check.note


def test_a_struck_ball_with_its_clubhead_passing_still_counts():
    """The clubhead sweeps over the spot in a frame or two and is gone: small,
    fast, and nothing it leaves behind looks like a covered ball."""
    empty, with_ball = _mat_with_ball()

    def frame_at(index):
        if index <= TRIGGER:
            return with_ball
        if index <= TRIGGER + 2:
            head = disc(22.0, BALL[0] + 20.0 * (index - TRIGGER), BALL[1] - 4.0)
            return empty * (1.0 - head) + 150.0 * head
        return empty

    check = check_strike(_clip(frame_at), TRIGGER)

    assert check.left and check.verdict == "left"
    assert not check.covered


@pytest.mark.parametrize(
    ("light", "watched"), [(1.0, True), (0.6, True), (0.25, False), (0.0, False)]
)
def test_a_picture_too_dark_to_show_a_ball_gives_the_camera_no_word(light, watched):
    """Real strikes of 2026-12-23 at a quarter of the light: no ball is seen in any,
    and most chips are read by one radar only. "Nothing left" must not hide those."""
    lit = scene_clip(ball_leaves=True, spots=[(520.0, 60.0, 70.0, 200.0)])  # the lamp's glare
    frames = (lit * light).astype(np.uint8)
    frames[TRIGGER + 1 :] = frames[TRIGGER + 1 + 10]
    # the ball is under something the whole clip: no spot to watch
    frames[:, 210:260, 270:330] = int(40 * light)

    check = check_strike(frames, TRIGGER)

    assert check.verdict == "unknown"
    assert check.watched is watched
    assert ("too dark" in check.note) is not watched


def test_a_covered_ball_in_a_picture_too_dark_is_not_the_camera_s_word(monkeypatch):
    """At a third of the light the check took five of 28 real strikes for a ball
    covered by a foot."""
    from openflight.camera import strike_check

    monkeypatch.setattr(strike_check, "covered_by", lambda *_a: "something covered it")
    lit = scene_clip(ball_leaves=True, spots=[(520.0, 60.0, 70.0, 200.0)])

    bright = check_strike(lit, TRIGGER)
    dark = check_strike((lit * 0.3).astype(np.uint8), TRIGGER)

    assert (bright.verdict, bright.covered, bright.watched) == ("unknown", True, True)
    assert (dark.verdict, dark.covered, dark.watched) == ("unknown", True, False)


def test_a_monitor_being_carried_past_a_wall_is_no_dark_room():
    """2026-12-24: the monitor was in somebody's hands, the view panning over a plain
    wall. Its contrast is a dark room's, but no swing is made at a moving monitor."""
    shade = np.tile(np.linspace(40, 90, 1200), (400, 1))
    still = np.repeat(shade[None, :, :640], 60, axis=0).astype(np.uint8)
    carried = np.stack([shade[:, 8 * i : 8 * i + 640] for i in range(60)]).astype(np.uint8)

    room, wall = check_strike(still, TRIGGER), check_strike(carried, TRIGGER)

    assert (room.verdict, room.watched) == ("unknown", False)
    assert (wall.verdict, wall.watched) == ("unknown", True)
    assert "monitor was moving" in wall.note


def test_a_golfer_moving_in_a_dark_still_view_is_not_the_monitor_moving():
    dark = np.full((60, 400, 640), 20, np.uint8)
    for i in range(60):
        dark[i, 40:360, 10 + 2 * i : 110 + 2 * i] = 45

    assert check_strike(dark, TRIGGER).watched is False


# A club digging in under a soft mat bunches it up around the ball (2026-12-24: seven
# strikes of one golfer, four shown as unsure and three not at all).


def _mat_lifting(index, empty):
    """The scene with the mat thrown up around the spot by the strike, then down again."""
    if index <= TRIGGER or index > TRIGGER + 14:
        return empty
    y, x = int(BALL[1]), int(BALL[0])
    lifted = _box(y - 20, y + 18, x - 60, x + 60)
    return empty * (1.0 - lifted) + 85.0 * lifted


def _with_ball_at(frame, place, level=235.0, diameter=12.5):
    ball = disc(diameter, *place)
    return frame * (1.0 - ball) + level * ball


def _strike_through_a_lifting_mat(ball_at):
    """``ball_at(k)``: where the ball is k frames after it was hit, or None."""
    empty = np.full((HEIGHT, WIDTH), 40.0, dtype=np.float32)

    def frame_at(index):
        frame = _mat_lifting(index, empty)
        place = BALL if index <= TRIGGER else ball_at(index - TRIGGER)
        return frame if place is None else _with_ball_at(frame, place)

    return _clip(frame_at)


def test_a_ball_seen_flying_off_a_mat_that_lifted_is_a_strike():
    frames = _strike_through_a_lifting_mat(
        lambda k: (BALL[0] + 3.0 * k, BALL[1] - 16.0 * k) if k <= 7 else None
    )

    check = check_strike(frames, TRIGGER)

    assert check.verdict == "left" and check.left and not check.covered
    assert (check.ball.x, check.ball.y) == pytest.approx(BALL, abs=2.0)
    assert "seen flying" in check.note


def test_a_mat_that_lifted_with_no_ball_seen_is_still_doubted():
    check = check_strike(_strike_through_a_lifting_mat(lambda k: None), TRIGGER)

    assert check.verdict == "unknown" and check.covered and not check.popped
    assert "popped" not in check.to_record()


def test_a_ball_thrown_up_by_the_mat_is_seen_but_no_sure_strike():
    """The mat folded over the ball, which came up out of it well after, beside its
    spot and slow: something was hit, but its speed is nobody's word."""
    frames = _strike_through_a_lifting_mat(
        lambda k: (BALL[0] + 25.0 + 1.5 * k, BALL[1] - 1.8 * k) if k >= 9 else None
    )

    check = check_strike(frames, TRIGGER)

    assert check.verdict == "unknown" and check.covered and check.popped
    assert check.to_record()["popped"] is True


def test_a_foot_with_a_shining_buckle_over_the_ball_is_no_strike():
    """A bright spot riding on a shoe moves across the spot, not off it."""
    empty, with_ball = _mat_with_ball()

    def frame_at(index):
        if index <= TRIGGER:
            return with_ball
        k = index - TRIGGER
        shoe = _box(170, 262, 180, int(BALL[0]) + 10 + 6 * k)
        frame = empty * (1.0 - shoe) + 12.0 * shoe
        return _with_ball_at(frame, (BALL[0] - 60.0 + 6.0 * k, BALL[1] - 45.0))

    check = check_strike(_clip(frame_at), TRIGGER)

    assert check.verdict == "unknown" and check.covered
