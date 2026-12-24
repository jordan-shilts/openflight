"""Target line in the camera's view (openflight.camera.aim)."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from scipy import ndimage

from openflight.camera import aim as aim_mod
from openflight.camera.aim import CameraAim, scene_shift, scene_signature
from openflight.camera.flight_fit import CameraGeometry, CameraModel, RestingBall

WIDTH, HEIGHT = 640, 400


def garage(seed: int = 3, width: int = WIDTH + 200) -> np.ndarray:
    """A dim scene with structure, wider than the frame so it can slide."""
    rng = np.random.default_rng(seed)
    scene = ndimage.gaussian_filter(rng.normal(0, 1, (HEIGHT, width)), 3) * 60 + 22
    scene[:, ::37] += 15  # door and shelf edges
    scene[180:190, :] += 10
    return np.clip(scene, 0, 255)


def frame_from(
    scene: np.ndarray, shift_px: int, *, seed: int = 0, column_pattern: bool = True
) -> np.ndarray:
    """The camera's view of ``scene`` with the content slid right by ``shift_px``."""
    rng = np.random.default_rng(seed)
    start = 100 - shift_px
    view = scene[:, start : start + WIDTH].astype(np.float64)
    view = view + rng.normal(0, 2.0, view.shape)
    if column_pattern:
        view = view + np.random.default_rng(99).normal(0, 3.0, (1, WIDTH))  # fixed per sensor
    return view


@pytest.mark.parametrize("shift", [0, 23, -17, 41, -60])
def test_scene_shift_is_recovered(shift):
    scene = garage()
    found = scene_shift(
        scene_signature(frame_from(scene, 0)), scene_signature(frame_from(scene, shift, seed=1))
    )
    assert found.dx_px == pytest.approx(shift, abs=1)
    assert found.dy_px == 0
    assert found.match > 0.6


def test_different_scene_does_not_match():
    found = scene_shift(
        scene_signature(frame_from(garage(1), 0)), scene_signature(frame_from(garage(2), 0))
    )
    assert found.match < aim_mod.MIN_SCENE_MATCH


def test_signature_sizes_must_agree():
    with pytest.raises(ValueError):
        scene_shift(np.zeros((10, 10)), np.zeros((10, 12)))


def test_shift_to_yaw_sign_and_scale():
    yaw = aim_mod.shift_to_yaw_deg(41, 535.0, WIDTH)
    assert yaw == pytest.approx(4.39, abs=0.01)  # 2026-11-19: 41 px for the 4.3 deg turn
    assert aim_mod.shift_to_yaw_deg(-27, 535.0, WIDTH) < 0
    assert aim_mod.shift_to_yaw_deg(0, 535.0, WIDTH) == 0


def _ground_line(camera: CameraModel, x0: float, yaw_deg: float, z: float):
    yaw = math.radians(yaw_deg)
    points = []
    for s in (0.3, 1.5):
        x = x0 + s * math.sin(yaw)
        y = camera.ball_y - 0.4 + s * math.cos(yaw)
        u, v = camera.project(x, y, z)
        points.append((float(u), float(v)))
    return tuple(points)


@pytest.mark.parametrize("yaw, roll", [(0.0, 0.0), (3.0, 0.0), (-5.0, 1.5), (8.0, -2.0)])
def test_target_yaw_from_two_clubs(yaw, roll):
    geometry = CameraGeometry(height_above_ball_m=0.08, roll_deg=roll)
    camera = CameraModel(geometry, WIDTH, HEIGHT, RestingBall(380.0, 232.0, 15.0, 30.0))
    mat = camera.ball_z - 0.0213
    left = _ground_line(camera, camera.ball_x - 0.35, yaw, mat)
    right = _ground_line(camera, camera.ball_x + 0.30, yaw, mat)
    found = aim_mod.target_yaw_from_lines(
        left,
        right,
        focal_px=geometry.focal_px,
        pitch_deg=math.degrees(camera.pitch),
        width=WIDTH,
        height=HEIGHT,
        roll_deg=roll,
    )
    assert found == pytest.approx(yaw, abs=0.05)


def test_parallel_image_lines_are_refused():
    with pytest.raises(ValueError):
        aim_mod.vanishing_point(((0, 0), (10, 10)), ((5, 0), (15, 10)))


def test_target_yaw_from_shots_is_the_median_and_needs_enough():
    assert aim_mod.target_yaw_from_shots([1.0, -2.0, 0.5, 3.0, -1.0, 2.0, 0.0, 1.5, None]) == 0.75
    with pytest.raises(ValueError):
        aim_mod.target_yaw_from_shots([1.0, 2.0])


def test_unset_aim(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    reading = aim.read(frame_from(garage(), 0))
    assert reading.status == "unset"
    assert not reading.usable


def test_set_follow_and_reload(tmp_path):
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 1.25, "clubs")
    bumped = aim.read(frame_from(scene, 30, seed=5))
    assert bumped.status == "set" and bumped.usable
    assert bumped.bump_deg == pytest.approx(aim_mod.shift_to_yaw_deg(30, 535.0, WIDTH), abs=0.15)
    assert bumped.target_yaw_deg == pytest.approx(1.25 + bumped.bump_deg)
    aim.save()
    again = CameraAim.load(tmp_path / "aim.json")
    assert again.target_yaw_deg == 1.25
    assert again.method == "clubs"
    assert again.read(frame_from(scene, 30, seed=6)).bump_deg == pytest.approx(
        bumped.bump_deg, abs=0.15
    )
    saved = json.loads((tmp_path / "aim.json").read_text())
    assert saved["target_yaw_deg"] == 1.25


def test_scene_lost_uses_last_bump_then_says_moved(tmp_path):
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 0.0, "clubs")
    first = aim.read(frame_from(scene, 20))
    # the golfer in the way: a different view every clip, none agreeing
    others = [frame_from(garage(7 + i), 0) for i in range(aim_mod.LOST_CLIPS_MEAN_MOVED)]
    for other in others[:-1]:
        lost = aim.read(other)
        assert lost.status == "scene_lost" and lost.usable
        assert lost.target_yaw_deg == pytest.approx(first.target_yaw_deg)
    assert aim.read(others[-1]).status == "moved"
    assert aim.read(frame_from(scene, 20)).status == "set"  # back in place: followed again


def test_large_turn_means_moved(tmp_path):
    scene = garage(width=WIDTH + 400)
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 0.0, "clubs")
    reading = aim.read(frame_from(scene, 68))
    assert reading.status == "moved"
    assert not reading.usable


@pytest.mark.parametrize(
    "content", ["{not json", json.dumps({"target_yaw_deg": "x"}), json.dumps({})]
)
def test_unreadable_aim_is_unset(tmp_path, content):
    (tmp_path / "aim.json").write_text(content)
    np.save(tmp_path / "aim.scene.npy", np.zeros((3, 3)))
    assert CameraAim.load(tmp_path / "aim.json").target_yaw_deg is None


def test_missing_scene_file_is_unset(tmp_path):
    (tmp_path / "aim.json").write_text(json.dumps({"target_yaw_deg": 1.0}))
    assert CameraAim.load(tmp_path / "aim.json").target_yaw_deg is None


def test_set_straight_refuses_a_bad_yaw(tmp_path):
    with pytest.raises(ValueError):
        CameraAim.load(tmp_path / "aim.json").set_straight(
            frame_from(garage(), 0), float("nan"), "clubs"
        )


def test_radar_offset_is_learned_from_pairs(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    for k in range(aim_mod.RADAR_PAIRS_NEEDED - 1):
        aim.learn_radar(2.0 + 0.1 * k, 0.0)
    assert aim.radar_offset_deg() is None
    aim.learn_radar(2.3, 0.0)
    assert aim.radar_offset_deg() == pytest.approx(2.35, abs=0.06)
    aim.learn_radar(float("nan"), 0.0)
    assert len(aim.radar_pairs) == aim_mod.RADAR_PAIRS_NEEDED
    for _ in range(aim_mod.RADAR_PAIRS_KEPT + 5):
        aim.learn_radar(1.0, 0.0)
    assert len(aim.radar_pairs) == aim_mod.RADAR_PAIRS_KEPT
    assert aim.radar_offset_deg() == 1.0


def test_pending_reference_is_taken_from_the_next_clip(tmp_path):
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(None, 2.0, "clubs")
    reloaded = CameraAim.load(tmp_path / "aim.json")
    assert reloaded.reference_pending and reloaded.target_yaw_deg == 2.0
    first = reloaded.read(frame_from(scene, 0))
    assert first.status == "set" and first.bump_deg == 0.0 and first.target_yaw_deg == 2.0
    later = CameraAim.load(tmp_path / "aim.json").read(frame_from(scene, 25, seed=4))
    assert later.bump_deg == pytest.approx(aim_mod.shift_to_yaw_deg(25, 535.0, WIDTH), abs=0.15)


def test_a_new_radar_zero_starts_the_learning_over(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(garage(), 0), 0.0, "clubs")
    for _ in range(aim_mod.RADAR_PAIRS_NEEDED):
        aim.learn_radar(3.0, 1.0, radar_zero=-0.8)
    assert aim.radar_offset_deg(-0.8) == 2.0
    assert aim.radar_offset_deg(-0.5) is None
    aim.learn_radar(5.0, 1.0, radar_zero=-0.5)
    assert aim.radar_pairs == [4.0]
    aim.save()
    assert CameraAim.load(tmp_path / "aim.json").radar_zero == -0.5


YAW = aim_mod.shift_to_yaw_deg


def test_a_stale_reference_is_followed_from_the_last_good_clip(tmp_path):
    """Lights changed: the reference is not recognised, the clip before is."""
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 1.0, "clubs")
    assert aim.read(frame_from(scene, 10, seed=1)).status == "set"
    aim.reference = scene_signature(frame_from(garage(7), 0))  # no longer recognised

    followed = aim.read(frame_from(scene, 40, seed=2))

    assert followed.status == "followed" and followed.usable
    assert followed.bump_deg == pytest.approx(YAW(40, 535.0, WIDTH), abs=0.15)
    assert followed.target_yaw_deg == pytest.approx(1.0 + followed.bump_deg)
    # its scene is the reference now, at that bump
    again = aim.read(frame_from(scene, 40, seed=3))
    assert again.status == "set"
    assert again.bump_deg == pytest.approx(followed.bump_deg, abs=0.15)
    reloaded = CameraAim.load(tmp_path / "aim.json")
    assert reloaded.reference_bump_deg == pytest.approx(followed.bump_deg)
    assert reloaded.read(frame_from(scene, 40, seed=4)).bump_deg == pytest.approx(
        followed.bump_deg, abs=0.15
    )


def test_the_dec_11_session_keeps_its_sideways(tmp_path):
    """Garage 2026-12-11: the saved scene was never recognised, then the
    monitor was turned 46 px mid-session. Sideways must carry on throughout."""
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(garage(7), 0), 1.66, "clubs")
    today = garage()
    readings = [aim.read(frame_from(today, 0, seed=i)) for i in range(4)]
    assert [r.status for r in readings[:2]] == ["scene_lost", "scene_lost"]
    assert [r.status for r in readings[2:]] == ["unverified", "unverified"]
    assert all(r.usable and r.target_yaw_deg == pytest.approx(1.66) for r in readings)

    turned = aim.read(frame_from(today, -46, seed=9))

    assert turned.status == "unverified" and turned.usable
    assert turned.bump_deg == pytest.approx(YAW(-46, 535.0, WIDTH), abs=0.15)
    assert turned.target_yaw_deg == pytest.approx(1.66 + turned.bump_deg)
    assert CameraAim.load(tmp_path / "aim.json").unverified


def test_setting_the_line_again_clears_unverified(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(garage(7), 0), 0.0, "clubs")
    for i in range(3):
        aim.read(frame_from(garage(), 0, seed=i))
    assert aim.unverified

    aim.set_straight(frame_from(garage(), 0), 0.5, "clubs")

    assert not aim.unverified
    reading = aim.read(frame_from(garage(), 0, seed=8))
    assert reading.status == "set"
    assert reading.target_yaw_deg == pytest.approx(0.5, abs=0.15)


def test_a_followed_turn_too_large_still_says_moved(tmp_path):
    scene = garage(width=WIDTH + 400)
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 0.0, "clubs")
    assert aim.read(frame_from(scene, 40, seed=1)).status == "set"
    aim.reference = scene_signature(frame_from(garage(7), 0))

    reading = aim.read(frame_from(scene, 80, seed=2))

    assert reading.status == "moved"
    assert not reading.usable


BALL_V = 240.0


def test_the_dec_12_turns_are_read_from_the_resting_ball(tmp_path):
    """Garage 2026-12-11/12: the monitor was turned ~6 deg left while the scene
    was not recognised (lights changed), and later ~5 deg right. Carrying the
    last bump on read the first turn as none, and the line ended ~10 deg off:
    shots that started a little left were sent ~10 deg right. The resting ball
    sits at the same spot on the mat, so where it lies in the frame says how
    far the monitor turned when the scene cannot."""
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 1.66, "clubs")
    first = aim.read(frame_from(scene, 0, seed=1), ball=(335.0, BALL_V))
    assert first.status == "set" and first.bump_deg == pytest.approx(0.0, abs=0.15)

    other_lights = garage(7)
    turned_left = aim.read(frame_from(other_lights, 0, seed=2), ball=(390.0, BALL_V + 1.5))

    assert turned_left.usable and turned_left.source == "ball"
    assert turned_left.bump_deg == pytest.approx(YAW(55, 535.0, WIDTH), abs=0.05)
    assert turned_left.target_yaw_deg == pytest.approx(1.66 + turned_left.bump_deg)
    assert not aim.unverified

    # the new scene is the reference now, at the ball's bump: the next turn is
    # followed by the scene itself
    turned_right = aim.read(frame_from(other_lights, -46, seed=3), ball=(344.0, BALL_V))
    assert turned_right.status == "set" and turned_right.source == "scene"
    assert turned_right.bump_deg == pytest.approx(YAW(9, 535.0, WIDTH), abs=0.2)

    reloaded = CameraAim.load(tmp_path / "aim.json")
    assert reloaded.ball_zero() == pytest.approx((335.0, BALL_V), abs=1.0)


def test_a_recognised_scene_is_not_overruled_by_the_ball(tmp_path):
    """The ball can be teed at another spot; while the scene is recognised it decides."""
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 0.0, "clubs")
    aim.read(frame_from(scene, 0, seed=1), ball=(335.0, BALL_V))
    moved_tee = aim.read(frame_from(scene, 0, seed=2), ball=(380.0, BALL_V))
    assert moved_tee.status == "set" and moved_tee.source == "scene"
    assert moved_tee.bump_deg == pytest.approx(0.0, abs=0.15)


def test_something_else_than_the_ball_is_not_used(tmp_path):
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 0.0, "clubs")
    aim.read(frame_from(scene, 0, seed=1), ball=(335.0, BALL_V))
    off_row = aim.read(frame_from(garage(7), 0, seed=2), ball=(390.0, BALL_V + 20))
    assert off_row.source == "scene" and off_row.status == "scene_lost"
    too_far = aim.read(frame_from(garage(8), 0, seed=2), ball=(335.0 + 150, BALL_V))
    assert too_far.source == "scene"


def test_a_moved_monitor_is_aimed_again_from_the_ball(tmp_path):
    """A turn past MOVED_DEG used to switch sideways off until Set; the ball
    measures the turn, so sideways carries on."""
    scene = garage(width=WIDTH + 400)
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 0.0, "clubs")
    aim.read(frame_from(scene, 0, seed=1), ball=(335.0, BALL_V))
    reading = aim.read(frame_from(scene, 68, seed=2), ball=(335.0 + 68, BALL_V))
    assert reading.usable and reading.source == "ball"
    assert reading.bump_deg == pytest.approx(YAW(68, 535.0, WIDTH), abs=0.05)


def test_peek_reads_the_ball_without_changing_anything(tmp_path):
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 1.0, "clubs")
    aim.read(frame_from(scene, 0, seed=1), ball=(335.0, BALL_V))
    before = (aim.reference_bump_deg, aim.last_bump_deg, list(aim.ball_zeros))
    peeked = aim.peek(frame_from(garage(7), 0, seed=2), ball=(360.0, BALL_V))
    assert peeked.usable and peeked.measured and peeked.source == "ball"
    assert peeked.bump_deg == pytest.approx(YAW(25, 535.0, WIDTH), abs=0.05)
    assert (aim.reference_bump_deg, aim.last_bump_deg, list(aim.ball_zeros)) == before


def test_setting_the_line_again_forgets_the_ball_spot(tmp_path):
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 0.0, "clubs")
    aim.read(frame_from(scene, 0, seed=1), ball=(335.0, BALL_V))
    aim.set_straight(frame_from(scene, 0), 0.5, "shots")
    assert aim.ball_zero() is None


# Round 2026-12-24: a line set from shots, last seen 5 deg turned; after a restart the
# scene was another and nothing vouched for it, yet every shot of the round used it.


def _restarted_elsewhere(tmp_path, *, line=-0.3, turned_px=40):
    """A hand-set line followed to a turn, then a restart in front of another scene."""
    old = garage(1)
    aim = CameraAim(tmp_path / "aim.json")
    aim.set_straight(frame_from(old, 0), line, "shots")
    assert aim.read(frame_from(old, turned_px, seed=1)).status == "set"
    return CameraAim.load(tmp_path / "aim.json"), garage(2)


def _swing(aim, scene, bearing, *, seed, full_swing=True, accepted=True, shift=0):
    frame = frame_from(scene, shift, seed=seed)
    reading = aim.read(frame, swing=seed)
    before = aim.ball_line_aim(reading, bearing, frame, full_swing=full_swing, learn=False)
    if not accepted:
        return before
    return aim.ball_line_aim(reading, bearing, frame, full_swing=full_swing, learn=True, swing=seed)


def test_a_line_nothing_vouches_for_after_a_restart_gives_way_to_the_balls(tmp_path):
    aim, scene = _restarted_elsewhere(tmp_path)

    readings = [_swing(aim, scene, b, seed=10 + i) for i, b in enumerate((1.7, 1.6, 1.9, 1.7))]

    assert [r.target_yaw_deg for r in readings] == pytest.approx([1.7, 1.65, 1.7, 1.7], abs=0.3)
    assert {r.confidence for r in readings} == {"held"}
    assert aim.target_yaw_deg == -0.3 and aim.method == "shots"  # the saved line is kept


def test_balls_teed_elsewhere_later_do_not_turn_the_stand_in_line(tmp_path):
    aim, scene = _restarted_elsewhere(tmp_path)
    for index in range(aim_mod.BALL_LINE_ANCHOR_BALLS):
        _swing(aim, scene, 1.6, seed=10 + index)

    later = [_swing(aim, scene, 0.4, seed=30 + index) for index in range(6)]
    turned = _swing(aim, scene, 0.4, seed=50, shift=-20)

    assert [r.target_yaw_deg for r in later] == pytest.approx([1.6] * 6, abs=0.3)
    # 20 px is 2.1 deg: the scene still follows the monitor
    assert turned.target_yaw_deg == pytest.approx(1.6 - 2.14, abs=0.3)


def test_a_rejected_swing_or_a_chip_teaches_the_stand_in_line_nothing(tmp_path):
    aim, scene = _restarted_elsewhere(tmp_path)

    _swing(aim, scene, 2.8, seed=10, accepted=False)
    _swing(aim, scene, 2.8, seed=11, full_swing=False)

    assert aim.doubt_anchor == []


def test_a_ball_far_off_the_axis_leaves_the_saved_line(tmp_path):
    """The monitor is not behind the ball, so its line says nothing of the target."""
    aim, scene = _restarted_elsewhere(tmp_path)

    reading = _swing(aim, scene, 6.0, seed=10)

    assert reading.target_yaw_deg == pytest.approx(-0.3 + 4.3, abs=0.4)


def test_the_doubt_outlives_the_next_restart_and_ends_when_the_line_is_set(tmp_path):
    aim, scene = _restarted_elsewhere(tmp_path)
    for index in range(4):
        _swing(aim, scene, 1.6, seed=10 + index)

    again = CameraAim.load(tmp_path / "aim.json")
    assert _swing(again, scene, 0.4, seed=20).target_yaw_deg == pytest.approx(1.6, abs=0.3)

    again.set_straight(frame_from(scene, 0), 0.9, "clubs")
    reading = _swing(again, scene, 1.6, seed=21)
    assert (reading.status, reading.confidence) == ("set", "high")
    assert reading.target_yaw_deg == pytest.approx(0.9, abs=0.1)


def test_the_scene_coming_back_ends_the_doubt(tmp_path):
    """Somebody stood in the way of the first clip after a restart: the line is right."""
    scene = garage(1)
    aim = CameraAim(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 4.0, "clubs")
    aim = CameraAim.load(tmp_path / "aim.json")
    _swing(aim, garage(2), 1.0, seed=10)
    assert aim.line_in_doubt

    back = [_swing(aim, scene, 1.0, seed=11 + index) for index in range(4)]
    hidden = _swing(aim, garage(3), 1.0, seed=20)

    assert {(r.status, r.confidence) for r in back} == {("set", "high")}
    assert hidden.target_yaw_deg == pytest.approx(4.0, abs=0.1)
    assert not CameraAim.load(tmp_path / "aim.json").line_in_doubt


def test_a_line_whose_scene_is_there_after_a_restart_stands(tmp_path):
    scene = garage(1)
    aim = CameraAim(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 4.0, "clubs")
    aim = CameraAim.load(tmp_path / "aim.json")

    reading = _swing(aim, scene, 1.0, seed=10)

    assert not aim.line_in_doubt
    assert reading.target_yaw_deg == pytest.approx(4.0, abs=0.1)


def test_a_scene_already_lost_when_an_older_recorder_stopped_is_in_doubt(tmp_path):
    """The rig's own state: saved as unverified before the doubt was noted."""
    aim, scene = _restarted_elsewhere(tmp_path)
    for index in range(4):
        aim.read(frame_from(scene, 0, seed=10 + index))
    state = json.loads((tmp_path / "aim.json").read_text())
    del state["line_in_doubt"], state["doubt_anchor"]
    (tmp_path / "aim.json").write_text(json.dumps(state))

    aim = CameraAim.load(tmp_path / "aim.json")

    assert state["unverified"] and aim.line_in_doubt
    assert _swing(aim, scene, 1.6, seed=20).target_yaw_deg == pytest.approx(1.6, abs=0.3)
