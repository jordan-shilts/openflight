"""The ball-leaves trigger fires on a struck ball, not on a waggle or a rake."""

import numpy as np

from openflight.camera.ball_leaves_trigger import (
    HELD_AFTER_SHOT,
    HELD_MOVING,
    HELD_SMALL,
    BallLeavesSettings,
    BallLeavesTrigger,
)
from openflight.camera.motion_trigger import MotionTriggerSettings

FPS = 230.0
MOTION = MotionTriggerSettings(
    roi=(0.2, 0.5, 0.6, 0.4), min_fraction=0.002, min_delta=30, warmup_frames=3
)
BALL = BallLeavesSettings(search_every=4, stable_looks=3, fallback_after_s=99)


def scene(ball=(232, 320), club_x=None):
    rng = np.random.default_rng(7)
    image = np.full((400, 640), 30, dtype=np.float32) + rng.normal(0, 1.0, (400, 640))
    if ball is not None:
        row, column = ball
        yy, xx = np.ogrid[:400, :640]
        image[(yy - row) ** 2 + (xx - column) ** 2 <= 25] = 200
    if club_x is not None:
        image[215:300, club_x : club_x + 6] = 180  # a shaft through the zone
    return np.clip(image, 0, 255).astype(np.uint8)


def run(frames):
    trigger = BallLeavesTrigger(MOTION, BALL)
    fired = []
    for index, image in enumerate(frames):
        sample = trigger.feed(image, timestamp_s=index / FPS)
        if sample is not None and sample.triggered:
            fired.append(index)
    return trigger, fired


def test_a_struck_ball_fires_once_the_resting_ball_is_known():
    still = [scene() for _ in range(30)]
    strike = [scene(ball=None, club_x=300), scene(ball=None, club_x=360)]
    trigger, fired = run(still + strike + [scene(ball=None)] * 5)

    assert fired == [30]
    assert trigger.last_reason == "ball left"


def test_a_waggle_next_to_the_ball_does_not_fire():
    still = [scene(club_x=330) for _ in range(30)]  # club at address
    waggle = [scene(club_x=330 + abs((i + 10) % 20 - 10)) for i in range(60)]  # a pixel a frame

    _trigger, fired = run(still + waggle)

    assert fired == []


def test_a_ball_rolled_away_slowly_does_not_fire():
    still = [scene(club_x=300) for _ in range(30)]  # club resting by the ball
    rake = [scene(ball=(232, 320 + i), club_x=300 + i) for i in range(1, 40)]

    _trigger, fired = run(still + rake)

    assert fired == []


def test_with_no_ball_in_view_it_falls_back_to_motion():
    settings = BallLeavesSettings(search_every=4, stable_looks=3, fallback_after_s=0.05)
    trigger = BallLeavesTrigger(MOTION, settings)
    fired = []
    frames = [scene(ball=None) for _ in range(30)] + [scene(ball=None, club_x=300)]
    for index, image in enumerate(frames):
        sample = trigger.feed(image, timestamp_s=index / FPS)
        if sample is not None and sample.triggered:
            fired.append(index)

    assert fired == [30]
    assert trigger.last_reason.startswith("motion")


def glint_scene(ball=(232, 320), club_x=None):
    image = scene(ball=ball, club_x=club_x).astype(np.int16)
    image[236:239, 360:372] = 255  # a fixed glint brighter than the ball, beside it
    return image.clip(0, 255).astype(np.uint8)


def test_a_brighter_fixed_glint_does_not_hide_the_ball():
    still = [glint_scene() for _ in range(30)]
    strike = [glint_scene(ball=None, club_x=300), glint_scene(ball=None, club_x=360)]
    trigger, fired = run(still + strike + [glint_scene(ball=None)] * 5)

    assert fired == [30]
    assert trigger.last_reason == "ball left"


def test_very_strong_motion_fires_even_when_no_spot_left():
    still = [scene(ball=None) for _ in range(30)]
    big = scene(ball=None)
    big[215:330, 150:500] = 200  # most of the zone changes at once
    trigger, fired = run(still + [big])

    assert fired == [30]
    assert trigger.last_reason in ("strong motion", "motion (no resting ball seen)")


def address_scene(club_dx=0, ball=(232, 320), with_ball=True):
    """Camera behind the ball: the clubhead sits in front of it, the shaft glints."""
    image = scene(ball=ball if with_ball else None).astype(np.int16)
    row, column = ball[0], ball[1] + club_dx
    image[row - 9 : row + 9, column - 10 : column + 10] = 60  # clubhead hides the ball
    for k in range(60):  # a dim shaft running up and to the right
        image[row - 10 - k, column + 4 + k // 2 : column + 6 + k // 2] = 70
    for start in (8, 26, 44):  # three short, bright glints along it
        for k in range(start, start + 8):
            image[row - 10 - k, column + 4 + k // 2 : column + 6 + k // 2] = 255
    return image.clip(0, 255).astype(np.uint8)


def test_shaft_glints_at_address_do_not_fire_on_the_takeaway():
    still = [scene() for _ in range(40)]  # ball placed, zone quiet
    walk_in = [address_scene(club_dx=40 - i // 4) for i in range(161)]  # club soled slowly
    address = [address_scene() for _ in range(300)]  # longer than a second at address
    takeaway = [address_scene(club_dx=6 * i) for i in range(1, 16)]  # glints swept away
    backswing = [scene() for _ in range(60)]  # club up and out of the zone
    strike = [scene(ball=None, club_x=300), scene(ball=None, club_x=360)]
    frames = still + walk_in + address + takeaway + backswing + strike + [scene(ball=None)] * 5

    trigger, fired = run(frames)

    impact = len(still + walk_in + address + takeaway + backswing)
    assert fired == [impact]
    assert trigger.last_reason == "ball left"


def test_a_thin_streak_is_not_taken_for_the_ball():
    def streak_scene():
        image = scene()
        image[250:252, 400:416] = 255  # a bright edge-on glint, 2 x 16 px
        return image

    trigger, _fired = run([streak_scene() for _ in range(40)])

    assert len(trigger.tracked) == 1
    row, column = trigger.tracked[0]
    assert abs(row - 232) <= 1 and abs(column - 320) <= 1


HOLD = BallLeavesSettings(
    search_every=4, stable_looks=3, fallback_after_s=0.05, fallback_hold_after_shot_s=10.0
)


def _feed(trigger, frames, start_s):
    fired = []
    for index, image in enumerate(frames):
        sample = trigger.feed(image, timestamp_s=start_s + index / FPS)
        if sample is not None and sample.triggered:
            fired.append((start_s + index / FPS, trigger.last_reason))
    return fired


def _shot(trigger):
    still = [scene() for _ in range(30)]
    strike = [scene(ball=None, club_x=300), scene(ball=None, club_x=360)]
    return _feed(trigger, still + strike + [scene(ball=None)] * 5, 0.0)


def test_stepping_in_to_re_tee_after_a_shot_does_not_fire():
    """2026-11-19: the fallback fired on the golfer re-teeing ~5 s after a shot."""
    trigger = BallLeavesTrigger(MOTION, HOLD)
    assert [why for _t, why in _shot(trigger)] == ["ball left"]

    re_tee = [scene(ball=None)] * 5 + [scene(ball=None, club_x=300), scene(ball=None, club_x=340)]
    assert _feed(trigger, re_tee, 4.0) == []


def test_after_the_hold_the_fallback_still_catches_an_unseen_ball():
    trigger = BallLeavesTrigger(MOTION, HOLD)
    _shot(trigger)

    swing = [scene(ball=None)] * 5 + [scene(ball=None, club_x=300)]
    fired = _feed(trigger, swing, 11.0)
    assert [why for _t, why in fired] == ["motion (no resting ball seen)"]


def test_a_newly_teed_ball_fires_inside_the_hold():
    trigger = BallLeavesTrigger(MOTION, HOLD)
    _shot(trigger)

    next_ball = [scene() for _ in range(30)] + [
        scene(ball=None, club_x=300),
        scene(ball=None, club_x=360),
    ]
    fired = _feed(trigger, next_ball, 6.0)
    assert [why for _t, why in fired] == ["ball left"]


def test_strong_motion_is_held_right_after_a_shot_too():
    trigger = BallLeavesTrigger(MOTION, HOLD)
    _shot(trigger)
    big = scene(ball=None)
    big[215:330, 150:500] = 200

    assert _feed(trigger, [scene(ball=None)] * 5 + [big], 4.0) == []


# --- 2026-11-29 garage: the camera fired at address and on the light switch ---
#
# The camera sat a few cm above the mat with a lamp beside it. The lamp-lit
# clubhead hovering behind the ball moved 0.5-4.5% of the zone frame after
# frame, which set off "strong motion" and even "ball left", and each such
# trigger cost a 2.5 s radar readout the real swing then fell into. Every real
# strike that day came out of a still zone (mean motion under 0.15% for the
# 90 ms before impact); every address trigger came out of a busy one.


def waggle_scene(i, ball=(232, 320)):
    """The club at address, moving a few pixels a frame beside the ball."""
    return scene(ball=ball, club_x=330 + (i % 2))


def test_a_jolt_out_of_a_busy_zone_does_not_fire():
    still = [scene(club_x=330) for _ in range(30)]  # ball known, club soled beside it
    waggle = [waggle_scene(i) for i in range(40)]  # busy, every frame a little
    jolt = scene(ball=None)
    jolt[215:330, 150:500] = 200  # a big change, as from strong motion

    _trigger, fired = run(still + waggle + [jolt] + [scene(ball=None)] * 5)

    assert fired == []


def test_a_strike_after_the_zone_settles_still_fires():
    still = [scene(club_x=330) for _ in range(30)]
    waggle = [waggle_scene(i) for i in range(40)]
    backswing = [scene() for _ in range(60)]  # club up and away: the zone is still
    strike = [scene(ball=None, club_x=300), scene(ball=None, club_x=360)]

    trigger, fired = run(still + waggle + backswing + strike + [scene(ball=None)] * 5)

    assert fired == [len(still + waggle + backswing)]
    assert trigger.last_reason == "ball left"


def test_a_light_switched_off_does_not_fire():
    still = [scene() for _ in range(40)]
    dark = [(scene().astype(np.int16) - 60).clip(0, 255).astype(np.uint8) for _ in range(20)]

    _trigger, fired = run(still + dark)

    assert fired == []


def test_the_still_zone_check_reads_only_recent_frames():
    """A busy spell long ago (a shot, then a re-tee) says nothing about now."""
    trigger = BallLeavesTrigger(MOTION, HOLD)
    _feed(trigger, [waggle_scene(i) for i in range(40)], 0.0)

    swing = [scene(ball=None)] * 5 + [scene(ball=None, club_x=300)]
    fired = _feed(trigger, swing, 11.0)
    assert [why for _t, why in fired] == ["motion (no resting ball seen)"]


# The round of 2026-12-24: the lamp had the mat as white as the ball lying on it, and the
# trigger watched the ball on only 10 of 89 readings.


def bright_mat_scene(ball=True, club_x=None, lamp_foot=False):
    """A ball touching a mat strip that is at the camera's white, as it is."""
    image = scene(ball=None).astype(np.float32)
    if ball:
        yy, xx = np.ogrid[:400, :640]
        image[(yy - 230) ** 2 + (xx - 320) ** 2 <= 36] = 255
    image[236:246, 270:372] = 255
    if lamp_foot:
        image[226:236, 436:446] = 255
    if club_x is not None:
        image[215:300, club_x : club_x + 6] = 180
    return np.clip(image, 0, 255).astype(np.uint8)


def test_a_ball_on_a_mat_as_bright_as_itself_is_watched_and_fires():
    still = [bright_mat_scene() for _ in range(30)]
    strike = [bright_mat_scene(ball=False, club_x=300)]
    trigger = BallLeavesTrigger(MOTION, BALL)

    assert _feed(trigger, still, 0.0) == []
    assert any(abs(r - 230) <= 4 and abs(c - 320) <= 2 for r, c in trigger.tracked)
    assert [reason for _at, reason in _feed(trigger, strike, 30 / FPS)] == ["ball left"]


def test_a_mat_with_no_ball_on_it_is_not_watched():
    trigger, _fired = run([bright_mat_scene(ball=False) for _ in range(40)])

    assert trigger.tracked == []


def test_a_ball_on_a_bright_mat_keeps_the_motion_fallback():
    """A slow chip moves too gently for "ball left", so motion must still start it."""
    trigger = BallLeavesTrigger(MOTION, HOLD)

    assert _feed(trigger, [bright_mat_scene() for _ in range(40)], 0.0) == []
    fired = _feed(trigger, [bright_mat_scene(club_x=420)], 40 / FPS)

    assert [reason for _at, reason in fired] == ["motion (no resting ball seen)"]


def test_a_lamp_foot_that_outlived_a_shot_no_longer_passes_for_the_ball():
    """Taken for a ball at rest, it left only three times the usual motion to fire."""
    trigger = BallLeavesTrigger(MOTION, HOLD)
    still = [bright_mat_scene(lamp_foot=True) for _ in range(40)]
    empty = [bright_mat_scene(ball=False, lamp_foot=True) for _ in range(60)]

    _feed(trigger, still, 0.0)
    swing = bright_mat_scene(ball=False, club_x=300, lamp_foot=True)
    assert [r for _at, r in _feed(trigger, [swing], 40 / FPS)] == ["ball left"]
    _feed(trigger, empty[:2], 41 / FPS)
    assert _feed(trigger, empty, 12.0) == []
    fired = _feed(
        trigger, [bright_mat_scene(ball=False, club_x=300, lamp_foot=True)], 12.0 + 60 / FPS
    )

    assert [reason for _at, reason in fired] == ["motion (no resting ball seen)"]


# --- 2026-12-24: clean hits that started nothing ---
#
# The picture's own grain changed 0.12-0.24% of the zone with nobody moving, right at
# the 0.24% the zone may change to count as still, so a grainier moment before the
# hit held the camera back. And for 10 s after a ball left, only another ball the
# trigger had found could start a recording.


def grainy(frames, share, seed=3):
    """The same frames with ``share`` of the zone's pixels flickering, as grain does."""
    rng = np.random.default_rng(seed)
    out = []
    for image in frames:
        noisy = image.copy()
        flick = rng.random(image.shape) < share / 2  # each flick changes two frame pairs
        noisy[flick] = np.where(noisy[flick] > 127, noisy[flick] - 60, noisy[flick] + 60)
        out.append(noisy)
    return out


# the zone's limit is 0.3 x MOTION.min_fraction = 0.06%
GRAIN = 0.0009


def _big_swing():
    big = scene(ball=None)
    big[215:330, 150:500] = 200
    return big


def test_a_hit_in_a_grainy_picture_still_fires():
    trigger = BallLeavesTrigger(MOTION, BALL)
    frames = grainy([scene(ball=None)] * 300, GRAIN) + [_big_swing()]

    assert [why for _t, why in _feed(trigger, frames, 0.0)] == ["strong motion"]
    assert 0.0004 < trigger.grain < 0.0010


def test_a_busy_zone_is_not_taken_for_grain():
    """A club that never rests at address raises the quiet level only so far."""
    trigger = BallLeavesTrigger(MOTION, BALL)
    waggle = [waggle_scene(i) for i in range(400)]

    assert _feed(trigger, waggle + [_big_swing()], 0.0) == []
    assert trigger.grain <= BALL.grain_max_share * MOTION.min_fraction


def test_a_swing_seconds_before_leaves_the_grain_as_it_was():
    trigger = BallLeavesTrigger(MOTION, BALL)
    _feed(trigger, grainy([scene(ball=None)] * 600, GRAIN), 0.0)
    before = trigger.grain
    _feed(trigger, [scene(club_x=250 + 8 * (i % 20)) for i in range(60)], 600 / FPS)

    assert abs(trigger.grain - before) < 0.0003


def test_the_other_players_hit_seconds_after_a_shot_fires():
    """Hits 7-12 s apart, the second ball never found: strong motion is enough."""
    trigger = BallLeavesTrigger(MOTION, HOLD)
    _shot(trigger)

    fired = _feed(trigger, [scene(ball=None)] * 40 + [_big_swing()], 7.0)
    assert [why for _t, why in fired] == ["strong motion"]


def _near(trigger):
    misses = []
    while (miss := trigger.take_near_miss()) is not None:
        misses.append(miss)
    return misses


def test_a_swing_out_of_a_moving_zone_is_kept_as_one_near_miss():
    trigger = BallLeavesTrigger(MOTION, BALL)
    waggle = [waggle_scene(i) for i in range(60)]
    frames = [scene(club_x=330)] * 30 + waggle + [_big_swing()] + [scene(ball=None)] * 200

    assert _feed(trigger, frames, 0.0) == []
    (miss,) = _near(trigger)
    assert miss.held_by == HELD_MOVING
    assert miss.before > miss.before_limit
    assert miss.fraction > 0.2
    assert miss.image is not None and miss.image.shape == (400, 640)
    assert miss.to_record()["held_by"] == HELD_MOVING


def test_movement_just_after_a_hit_is_kept_as_a_near_miss():
    trigger = BallLeavesTrigger(MOTION, HOLD)
    _shot(trigger)
    step = [scene(ball=None)] * 5 + [scene(ball=None, club_x=300)] + [scene(ball=None)] * 200

    assert _feed(trigger, step, 4.0) == []
    assert [miss.held_by for miss in _near(trigger)] == [HELD_AFTER_SHOT]


def test_a_small_movement_with_a_ball_at_rest_is_kept_as_a_near_miss():
    trigger = BallLeavesTrigger(MOTION, BALL)
    nudge = scene()
    nudge[260:270, 200:217] = 200  # well under three times the usual motion

    assert _feed(trigger, [scene()] * 60 + [nudge] + [scene()] * 200, 0.0) == []
    assert [miss.held_by for miss in _near(trigger)] == [HELD_SMALL]


def test_a_hit_that_fires_leaves_no_near_miss():
    trigger = BallLeavesTrigger(MOTION, BALL)
    frames = [scene()] * 60 + [scene(ball=None, club_x=300), scene(ball=None, club_x=360)]

    assert len(_feed(trigger, frames + [scene(ball=None)] * 250, 0.0)) == 1
    assert _near(trigger) == []


def test_a_soft_strike_held_back_is_a_near_miss_however_little_moved():
    """Review of PR 99: a ball gone from its spot in a moving zone, with less change
    than the motion fallback asks for, left no line in the log."""

    def small_waggle(i, ball=(232, 320)):
        image = scene(ball=ball)
        column = 345 + abs((i + 10) % 20 - 10)
        image[240:275, column : column + 6] = 180
        return image

    trigger = BallLeavesTrigger(MOTION, BALL)
    frames = [small_waggle(0)] * 30 + [small_waggle(i) for i in range(60)]
    frames += [small_waggle(59, ball=None)] * 4 + [scene(ball=None)] * 200

    assert _feed(trigger, frames, 0.0) == []
    misses = [miss for miss in _near(trigger) if miss.ball_left]
    assert [miss.held_by for miss in misses] == [HELD_MOVING]
    assert misses[0].fraction < MOTION.min_fraction
    assert misses[0].to_record()["ball_left"] is True
