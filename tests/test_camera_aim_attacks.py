"""Attacks on the anchored ball line (review, 2026-12-23): each failed before the fix."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from test_camera_aim_ball_line_anchor import anchored, frame_from, garage

from openflight.camera.aim import scene_shift, scene_signature


@pytest.mark.parametrize("seed", [3, 4])
@pytest.mark.parametrize("lamp_px", [-30, 30, -45])
def test_a_lamp_stand_moved_is_never_a_recognised_turn(seed, lamp_px):
    scene = garage(seed)
    before = frame_from(scene, 0, seed=1)
    before[160:220, 560:600] = 230.0
    after = frame_from(scene, 0, seed=2)
    after[160:220, 560 + lamp_px : 600 + lamp_px] = 230.0
    shift = scene_shift(scene_signature(before), scene_signature(after))
    # before the fix: -30 px read as a 3.2 deg turn at match 0.74 ("high")
    assert shift.match < 0.45 or abs(shift.dx_px) < 1.0


def _flat():
    rng = np.random.default_rng(5)
    return np.full((400, 840), 40.0) + rng.normal(0, 0.5, (400, 840))


def test_a_line_taken_again_because_the_scene_was_unreadable_is_held_not_high(tmp_path):
    aim = anchored(tmp_path, garage())
    flat = _flat()
    readings = []
    for k, bearing in enumerate([0.4, -1.0, -1.2, -1.1]):
        frame = frame_from(flat, 0, seed=700 + k)
        readings.append(aim.ball_line_aim(aim.read(frame), bearing, frame, full_swing=True))
    retaken = [r for r in readings if r.status == "set" and r.bump_deg == 0.0]
    assert retaken, [r.status for r in readings]
    # one ball's spot after a blind scene: sent, but flagged
    assert all(r.confidence == "held" for r in retaken)


def test_setup_set_turns_the_ball_line_off_before_any_swing_can_retake_it(tmp_path):
    """The Setup handler now holds aim.lock across set_from_swings and set_ball_line(False)."""
    path = Path(__file__).resolve().parents[1] / "scripts" / "hardware-test" / "camera_motion_capture.py"
    source = path.read_text(encoding="utf-8")
    start = source.index("    def set_straight(self) -> tuple[int, dict]:")
    body = source[start : source.index("\ndef _ball_line_on", start)]
    lock_at = body.index("with self.aim.lock:")
    assert lock_at < body.index("set_from_swings(image)") < body.index("set_ball_line(False)")
