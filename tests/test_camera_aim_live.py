"""The camera's straight line read live for Setup, and set again from recent swings.

``CameraAim.peek`` reads the idle scene without changing anything, so the
Setup tab can poll it every second; ``remember_swing`` keeps the recent full
swings' start lines; ``set_from_swings`` is the one-tap "Set straight".
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from openflight.camera import aim as aim_mod
from openflight.camera.aim import (
    AimReading,
    AimSetError,
    CameraAim,
    SceneShift,
    scene_signature,
)
from tests.test_camera_aim import WIDTH, frame_from, garage

YAW = aim_mod.shift_to_yaw_deg
SEEN = SceneShift(dx_px=0.0, dy_px=0.0, match=0.9)  # the clip's scene was recognised
SET = AimReading(status="set", target_yaw_deg=1.0, bump_deg=0.0, shift=SEEN)


def _state(aim: CameraAim) -> dict:
    """Everything ``read`` may change, to show ``peek`` changed none of it."""
    return {
        "reference": None if aim.reference is None else aim.reference.copy(),
        "reference_bump_deg": aim.reference_bump_deg,
        "reference_pending": aim.reference_pending,
        "last_bump_deg": aim.last_bump_deg,
        "lost_streak": aim.lost_streak,
        "unverified": aim.unverified,
        "last_good": aim.last_good,
        "last_lost": aim.last_lost,
    }


def _same_state(before: dict, after: dict) -> None:
    for key, value in before.items():
        if isinstance(value, np.ndarray):
            assert np.array_equal(value, after[key]), key
        elif key in ("last_good", "last_lost"):
            assert after[key] is value, key
        else:
            assert after[key] == value, key


# --- peek: a reading that never changes the aim ---------------------------------------------


def test_peek_reads_the_turn_without_saving_or_changing_anything(tmp_path):
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 1.25, "clubs")
    aim.read(frame_from(scene, 10, seed=1))
    saved = (tmp_path / "aim.json").read_text()
    before = _state(aim)

    reading = aim.peek(frame_from(scene, -30, seed=2))

    assert reading.status == "set" and reading.usable and reading.measured
    assert reading.bump_deg == pytest.approx(YAW(-30, 535.0, WIDTH), abs=0.15)
    assert reading.target_yaw_deg == pytest.approx(1.25 + reading.bump_deg)
    assert (tmp_path / "aim.json").read_text() == saved
    _same_state(before, _state(aim))


@pytest.mark.parametrize("shift", [0, 25, -40])
def test_peek_agrees_with_read(tmp_path, shift):
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 0.5, "clubs")
    frame = frame_from(scene, shift, seed=3)

    peeked = aim.peek(frame)
    read = aim.read(frame)

    assert (peeked.status, peeked.bump_deg, peeked.target_yaw_deg) == (
        read.status,
        read.bump_deg,
        read.target_yaw_deg,
    )


def test_peek_of_an_unset_line_is_unset(tmp_path):
    reading = CameraAim.load(tmp_path / "aim.json").peek(frame_from(garage(), 0))
    assert reading.status == "unset" and not reading.usable and not reading.measured


def test_peek_says_moved_for_a_large_turn(tmp_path):
    scene = garage(width=WIDTH + 400)
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 0.0, "clubs")

    reading = aim.peek(frame_from(scene, 68))

    assert reading.status == "moved" and not reading.usable
    assert reading.measured  # the scene still matched: the turn itself is known
    assert reading.bump_deg == pytest.approx(YAW(68, 535.0, WIDTH), abs=0.15)


def test_peek_with_a_pending_reference_keeps_it_pending(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(None, 2.0, "clubs")

    reading = aim.peek(frame_from(garage(), 0))

    assert reading.status == "set" and reading.bump_deg == 0.0
    assert not reading.measured
    assert aim.reference_pending and aim.reference is None
    assert CameraAim.load(tmp_path / "aim.json").reference_pending


def test_peek_follows_from_the_last_good_clip_without_re_anchoring(tmp_path):
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 1.0, "clubs")
    aim.read(frame_from(scene, 10, seed=1))
    stale = scene_signature(frame_from(garage(7), 0))
    aim.reference = stale

    reading = aim.peek(frame_from(scene, 40, seed=2))

    assert reading.status == "followed" and reading.usable
    assert reading.bump_deg == pytest.approx(YAW(40, 535.0, WIDTH), abs=0.15)
    assert aim.reference is stale


def test_peeking_at_a_hidden_scene_never_counts_towards_moved(tmp_path):
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 0.0, "clubs")
    for i in range(aim_mod.LOST_CLIPS_MEAN_MOVED + 2):
        reading = aim.peek(frame_from(garage(7 + i), 0))
        assert reading.status == "scene_lost" and not reading.measured
    assert aim.lost_streak == 0
    assert aim.read(frame_from(garage(20), 0)).status == "scene_lost"


# --- recent full swings ----------------------------------------------------------------------


def test_only_full_swings_are_remembered_and_they_persist(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    assert aim.remember_swing(2.5, 92.0, SET)
    assert not aim.remember_swing(9.0, aim_mod.FULL_SWING_MIN_MPH - 1, SET)  # a chip
    assert not aim.remember_swing(float("nan"), 100.0, SET)
    assert not aim.remember_swing(None, 100.0, SET)
    assert not aim.remember_swing(1.0, None, SET)

    again = CameraAim.load(tmp_path / "aim.json")

    assert [swing["hla_axis_deg"] for swing in again.recent_swings] == [2.5]
    assert again.recent_swings[0]["bump_deg"] == 0.0
    saved = json.loads((tmp_path / "aim.json").read_text())
    assert saved["recent_swings"][0]["hla_axis_deg"] == 2.5


def test_a_bump_carried_over_a_hidden_scene_is_not_kept_as_a_reading(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    lost = AimReading(status="scene_lost", target_yaw_deg=1.0, bump_deg=0.4, shift=SEEN)
    aim.remember_swing(1.5, 80.0, lost)
    assert aim.recent_swings[0]["bump_deg"] is None


def test_swings_are_remembered_with_the_aim_unset_too(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.remember_swing(1.5, 80.0, AimReading(status="unset"))
    assert CameraAim.load(tmp_path / "aim.json").recent_swings[0]["bump_deg"] is None


def test_only_the_last_few_swings_are_kept(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    for k in range(aim_mod.RECENT_SWINGS_KEPT + 4):
        aim.remember_swing(float(k), 100.0, SET)
    values = [
        swing["hla_axis_deg"] for swing in CameraAim.load(tmp_path / "aim.json").recent_swings
    ]
    assert values == [float(k) for k in range(4, aim_mod.RECENT_SWINGS_KEPT + 4)]


def test_bad_saved_swings_are_skipped(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(None, 0.0, "clubs")
    data = json.loads((tmp_path / "aim.json").read_text())
    data["recent_swings"] = [
        {"hla_axis_deg": 1.0, "bump_deg": -2.0, "at": 5.0},
        {"hla_axis_deg": "x"},
        "nonsense",
        {"hla_axis_deg": 2.0, "bump_deg": True, "at": None},
    ]
    (tmp_path / "aim.json").write_text(json.dumps(data))

    swings = CameraAim.load(tmp_path / "aim.json").recent_swings

    assert swings == [
        {"hla_axis_deg": 1.0, "bump_deg": -2.0, "at": 5.0},
        {"hla_axis_deg": 2.0, "bump_deg": None, "at": None},
    ]


def test_set_straight_keeps_the_swings(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.remember_swing(2.0, 100.0, SET)
    aim.set_straight(None, 0.0, "clubs")
    assert len(CameraAim.load(tmp_path / "aim.json").recent_swings) == 1


def test_swings_from_before_the_monitor_turned_are_left_out(tmp_path):
    """Garage 2026-12-12: +6.5 deg before the monitor was turned ~5 deg right, +2.5 after."""
    aim = CameraAim.load(tmp_path / "aim.json")
    before = AimReading(status="unverified", target_yaw_deg=-3.05, bump_deg=-4.71, shift=SEEN)
    after = AimReading(status="moved", bump_deg=-10.17, shift=SEEN)
    for hla in (6.4, 6.6, 6.5, 6.3):
        aim.remember_swing(hla, 100.0, before)
    for hla in (2.4, 2.6, 2.5):
        aim.remember_swing(hla, 95.0, after)

    assert aim.placement_swings() == [2.4, 2.6, 2.5]


def test_a_swing_that_could_not_see_the_scene_breaks_the_run(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.remember_swing(1.0, 100.0, SET)
    aim.remember_swing(2.0, 100.0, AimReading(status="moved"))
    aim.remember_swing(3.0, 100.0, AimReading(status="moved"))
    assert aim.placement_swings() == [2.0, 3.0]


def test_target_yaw_from_shots_takes_a_smaller_minimum():
    assert aim_mod.target_yaw_from_shots([1.0, 3.0, 2.0], minimum=3) == 2.0
    with pytest.raises(ValueError, match="at least 3"):
        aim_mod.target_yaw_from_shots([1.0, 3.0], minimum=3)


# --- one tap: set straight from the recent swings --------------------------------------------


def test_set_from_swings_needs_three_and_says_how_many_more(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.remember_swing(2.5, 100.0, AimReading(status="unset"))

    with pytest.raises(AimSetError) as error:
        aim.set_from_swings(frame_from(garage(), 0))

    assert error.value.reason == "too_few_swings"
    assert error.value.needed == aim_mod.SWINGS_TO_SET - 1
    assert "2 more" in str(error.value)
    assert aim.target_yaw_deg is None


def test_set_from_swings_calls_their_median_straight_with_this_scene(tmp_path):
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    for hla in (2.4, 2.9, 2.5, 1.0):
        aim.remember_swing(hla, 100.0, AimReading(status="unset"))

    yaw, count = aim.set_from_swings(frame_from(scene, 0))

    assert yaw == pytest.approx(2.45) and count == 4
    reloaded = CameraAim.load(tmp_path / "aim.json")
    assert reloaded.method == "shots" and reloaded.target_yaw_deg == pytest.approx(2.45)
    assert not reloaded.reference_pending
    reading = reloaded.read(frame_from(scene, 0, seed=4))
    assert reading.status == "set" and abs(reading.bump_deg) < 0.15


def test_set_from_swings_refuses_when_the_monitor_turned_since_them(tmp_path):
    scene = garage()
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 0.0, "clubs")
    for hla in (1.0, 1.2, 0.8):
        aim.remember_swing(hla, 100.0, aim.read(frame_from(scene, 0, seed=1)))

    with pytest.raises(AimSetError) as error:
        aim.set_from_swings(frame_from(scene, -30, seed=2))  # turned ~3.2 deg right since

    assert error.value.reason == "moved_since_swings"
    assert aim.target_yaw_deg == 0.0 and aim.method == "clubs"


def test_the_dec_12_garage_is_set_straight_in_one_tap(tmp_path):
    """The line drifted through re-anchors (reference bump -4.71), the turn read
    -10.17 deg: "moved", sideways dropped. After three swings at +2.5 deg on the
    camera's axis, one tap makes the next such swing read straight."""
    scene = garage(width=WIDTH + 400)
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(frame_from(scene, 0), 1.659, "clubs")
    aim.reference_bump_deg = -4.71
    turned = frame_from(scene, -50, seed=1)
    for hla in (2.4, 2.5, 2.7):
        reading = aim.read(turned)
        assert reading.status == "moved" and reading.bump_deg < -MOVED
        aim.remember_swing(hla, 95.0, reading)

    aim.set_from_swings(frame_from(scene, -50, seed=2))

    after = aim.read(frame_from(scene, -50, seed=3))
    assert after.status == "set" and after.usable
    assert 2.5 - after.target_yaw_deg == pytest.approx(0.0, abs=0.2)


MOVED = aim_mod.MOVED_DEG
