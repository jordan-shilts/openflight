"""The ball line taken once per placement, then followed by the scene.

Course round 2026-12-23: the line was re-read from every teed ball, the balls
crept ~2 deg left over the round while the monitor turned 0.4 deg, so late
shots went ~1.4 deg right. A ball put down sideways moves where it starts,
not where the target is."""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy import ndimage

from openflight.camera import aim as aim_mod
from openflight.camera.aim import BALL_LINE_ANCHOR_BALLS, CameraAim, scene_shift, scene_signature

WIDTH, HEIGHT = 640, 400
FOCAL = 535.0


def garage(seed: int = 3, width: int = WIDTH + 200) -> np.ndarray:
    rng = np.random.default_rng(seed)
    scene = ndimage.gaussian_filter(rng.normal(0, 1, (HEIGHT, width)), 3) * 60 + 22
    scene[:, ::37] += 15
    scene[180:190, :] += 10
    return np.clip(scene, 0, 255)


def frame_from(scene: np.ndarray, shift_px: int, *, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    start = 100 - shift_px
    view = scene[:, start : start + WIDTH].astype(np.float64)
    view = view + rng.normal(0, 2.0, view.shape)
    return view + np.random.default_rng(99).normal(0, 3.0, (1, WIDTH))


def turn_deg(shift_px: float) -> float:
    return math.degrees(shift_px / FOCAL)


@pytest.fixture
def scene():
    return garage()


def anchored(tmp_path, scene, balls=(0.5, 0.6, 0.4, 0.5, 0.6)) -> CameraAim:
    aim = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    aim.set_ball_line(True)
    for seed, bearing in enumerate(balls):
        frame = frame_from(scene, 0, seed=seed)
        aim.ball_line_aim(aim.read(frame), bearing, frame, full_swing=True)
    return aim


def swing(aim, scene, bearing, *, shift=0, full=True, seed=50):
    frame = frame_from(scene, shift, seed=seed)
    return aim.ball_line_aim(aim.read(frame), bearing, frame, full_swing=full)


def test_the_first_full_swings_ball_sets_the_line(tmp_path, scene):
    aim = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    aim.set_ball_line(True)
    reading = swing(aim, scene, 0.8)
    assert reading.usable and reading.source == "ball_line"
    assert reading.target_yaw_deg == pytest.approx(0.8)
    assert aim.method == "ball_line" and aim.ball_line_anchored


def test_balls_teed_further_left_later_do_not_turn_the_line(tmp_path, scene):
    aim = anchored(tmp_path, scene)
    assert aim.target_yaw_deg == pytest.approx(0.5)
    assert len(aim.ball_line_anchor) == BALL_LINE_ANCHOR_BALLS
    # the tee spot creeps 2 deg left over the round, the monitor never turns
    for seed, bearing in enumerate(np.linspace(0.3, -1.5, 12)):
        reading = swing(aim, scene, float(bearing), seed=100 + seed)
        assert reading.target_yaw_deg == pytest.approx(0.5, abs=0.05)


def test_a_ball_beside_the_tee_while_the_line_is_learned_says_nothing(tmp_path, scene):
    aim = anchored(tmp_path, scene, balls=(0.5, -1.6, 0.6))
    assert aim.target_yaw_deg == pytest.approx(0.55)


def test_a_lone_odd_first_ball_is_replaced_by_two_that_agree(tmp_path, scene):
    aim = anchored(tmp_path, scene, balls=(2.5, 0.4, 0.6))
    assert aim.target_yaw_deg == pytest.approx(0.5)


def test_a_turn_of_the_monitor_turns_the_line_whatever_the_ball_does(tmp_path, scene):
    aim = anchored(tmp_path, scene)
    reading = swing(aim, scene, 0.5, shift=23)
    assert reading.status == "set"
    assert reading.bump_deg == pytest.approx(turn_deg(23), abs=0.15)
    assert reading.target_yaw_deg == pytest.approx(0.5 + turn_deg(23), abs=0.15)


def test_a_chip_uses_the_line_and_never_teaches_it(tmp_path, scene):
    aim = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    aim.set_ball_line(True)
    before = swing(aim, scene, 1.1, full=False)  # nothing anchored yet: its own ball
    assert before.target_yaw_deg == pytest.approx(1.1)
    assert not aim.ball_line_anchored
    swing(aim, scene, 0.5)
    chip = swing(aim, scene, -2.5, full=False)
    assert chip.target_yaw_deg == pytest.approx(0.5)
    assert aim.ball_line_anchor == [0.5]


def test_a_moved_monitor_takes_the_line_from_the_ball_again(tmp_path, scene):
    aim = anchored(tmp_path, scene)
    moved = swing(aim, scene, 2.0, shift=-66, full=False)  # 7 deg: moved
    assert moved.status == "moved" and not moved.usable
    again = swing(aim, scene, -1.0, shift=-66)
    assert again.usable and again.target_yaw_deg == pytest.approx(-1.0)
    assert aim.ball_line_anchor == [-1.0]
    # and from here the scene follows the new placement (the ball turns with it)
    nudged = swing(aim, scene, -1.0 + turn_deg(6), shift=-60, seed=7)
    assert nudged.target_yaw_deg == pytest.approx(-1.0 + turn_deg(6), abs=0.15)


def test_the_anchor_is_kept_and_turning_the_ball_line_on_again_forgets_it(tmp_path, scene):
    anchored(tmp_path, scene)
    again = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    assert again.ball_line_anchored
    assert again.target_yaw_deg == pytest.approx(0.5)
    again.set_ball_line(True)
    assert not again.ball_line_anchored
    assert swing(again, scene, 1.4).target_yaw_deg == pytest.approx(1.4)


def test_setups_look_changes_nothing(tmp_path, scene):
    aim = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    aim.set_ball_line(True)
    frame = frame_from(scene, 0)
    peek = aim.ball_line_aim(aim.peek(frame), 0.7, None, full_swing=True, learn=False)
    assert peek.target_yaw_deg == pytest.approx(0.7)
    assert not aim.ball_line_anchored
    aim = anchored(tmp_path / "b", scene)
    peek = aim.ball_line_aim(aim.peek(frame), -2.0, None, full_swing=True, learn=False)
    assert peek.target_yaw_deg == pytest.approx(0.5, abs=0.05)
    assert len(aim.ball_line_anchor) == BALL_LINE_ANCHOR_BALLS


def test_off_it_leaves_the_reading_alone(tmp_path, scene):
    aim = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    reading = aim_mod.AimReading(status="unset")
    assert aim.ball_line_aim(reading, 0.5, frame_from(scene, 0), full_swing=True) is reading


# --- the scene's shift, voted by its blocks -------------------------------------------------


def test_one_part_of_the_scene_moving_is_not_a_turn(scene):
    # course 2026-12-23: the lamp stand and mat moved 6-7 px, the shelves not
    before = frame_from(scene, 0)
    after = frame_from(scene, 0, seed=1)
    rows = slice(int(aim_mod.SCENE_ROWS[0] * HEIGHT), int(aim_mod.SCENE_ROWS[1] * HEIGHT))
    c0 = int(aim_mod.SCENE_COLS[0] * WIDTH)
    lamp = slice(c0, c0 + 70)
    after[rows, lamp] = frame_from(scene, 8, seed=1)[rows, lamp]
    found = scene_shift(scene_signature(before), scene_signature(after))
    assert found.dx_px == pytest.approx(0.0, abs=0.5)
    assert found.match >= aim_mod.MIN_SCENE_MATCH


@pytest.mark.parametrize("shift", [0, 4, -7, 23])
def test_a_turn_moves_every_block_alike(scene, shift):
    found = scene_shift(
        scene_signature(frame_from(scene, 0)), scene_signature(frame_from(scene, shift, seed=1))
    )
    assert found.dx_px == pytest.approx(shift, abs=0.5)


def test_confidence_says_what_the_line_rests_on(tmp_path, scene):
    aim = CameraAim.load(tmp_path / "aim.json", focal_px=FOCAL)
    aim.set_ball_line(True)
    chip = swing(aim, scene, 0.4, full=False)
    assert chip.source == "own_ball" and chip.confidence == "held"
    taken = swing(aim, scene, 0.5)
    assert taken.confidence == "high"
    assert swing(aim, scene, 0.5, seed=3).confidence == "high"
    moved = swing(aim, scene, 0.5, shift=-66, full=False)
    assert moved.confidence == "none"
    assert aim_mod.AimReading(status="scene_lost", target_yaw_deg=0.1, bump_deg=0.0).confidence == "held"
