"""Setup's "Square & level" report (openflight.camera.square_level)."""

from __future__ import annotations

import pytest

from openflight.camera import square_level
from openflight.camera.aim import AimReading, CameraAim, SceneShift
from openflight.camera.self_geometry import CameraCalibration

SEEN = SceneShift(dx_px=-22.0, dy_px=0.0, match=0.91)


def reading(status="set", bump=0.0, yaw=1.0, shift=SEEN):
    target = None if yaw is None or bump is None else yaw + bump
    return AimReading(status=status, target_yaw_deg=target, bump_deg=bump, shift=shift)


@pytest.mark.parametrize(
    ("aim", "verdict"),
    [
        (reading(bump=0.4), "square"),
        (reading(bump=-1.0), "square"),
        (reading(bump=-2.4), "turned"),
        (reading(bump=3.0), "turned"),
        (reading(bump=-3.2), "off"),
        (reading(status="followed", bump=0.2), "square"),
        (reading(status="unverified", bump=-1.5), "turned"),
        (AimReading(status="moved", bump_deg=-10.17, shift=SEEN), "moved"),
        (AimReading(status="moved"), "moved"),
        (AimReading(status="unset"), "unset"),
        (reading(status="scene_lost", bump=0.0, shift=SceneShift(0, 0, 0.2)), "hidden"),
        # a line set with clubs whose reference scene is still to come
        (reading(bump=0.0, shift=None), "unknown"),
        (None, "no_camera"),
    ],
)
def test_the_verdict_follows_the_turn_and_the_status(aim, verdict):
    assert square_level.verdict(aim) == verdict


def test_a_negative_bump_is_the_monitor_turned_right(tmp_path):
    report = square_level.aim_report(_aim(tmp_path), reading(bump=-2.4), {"frames": 24})
    assert report["turn_direction"] == "right"
    assert report["turn_deg"] == pytest.approx(2.4)
    left = square_level.aim_report(_aim(tmp_path), reading(bump=1.2), {"frames": 24})
    assert left["turn_direction"] == "left"


def _aim(tmp_path, swings=()):
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(None, 1.66, "clubs")
    for hla in swings:
        aim.remember_swing(hla, 95.0, AimReading(status="moved", bump_deg=-10.17, shift=SEEN))
    return aim


def test_the_report_says_everything_setup_shows(tmp_path):
    aim = _aim(tmp_path, swings=(2.4, 2.6, 2.5, 2.7))
    now = AimReading(status="moved", bump_deg=-10.17, shift=SceneShift(-95.0, 1.0, 0.83))

    report = square_level.aim_report(aim, now, {"frames": 24, "moving": 0.0})

    assert report["status"] == "moved"
    assert report["verdict"] == "moved"
    assert report["usable"] is False
    assert report["bump_deg"] == -10.17
    assert report["turn_direction"] == "right"
    assert report["scene_match"] == 0.83
    assert report["target_yaw_deg"] == 1.66
    assert report["aimed_yaw_deg"] is None
    assert report["method"] == "clubs"
    assert report["still"] == {"frames": 24, "moving": 0.0}
    assert report["swings"] == {
        "count": 4,
        "needed": 0,
        "median_hla_axis_deg": 2.55,
        "kept": 4,
    }


def test_too_few_swings_say_how_many_more(tmp_path):
    report = square_level.aim_report(_aim(tmp_path, swings=(2.5,)), reading(), None)
    assert report["swings"]["count"] == 1
    assert report["swings"]["needed"] == 2


def test_without_a_camera_picture_the_report_still_comes(tmp_path):
    report = square_level.aim_report(_aim(tmp_path), None, None)
    assert report["verdict"] == "no_camera"
    assert report["status"] is None
    assert report["bump_deg"] is None and report["turn_deg"] is None
    assert report["target_yaw_deg"] == 1.66


def test_an_unset_line_reports_no_target(tmp_path):
    aim = CameraAim.load(tmp_path / "aim.json")
    report = square_level.aim_report(aim, AimReading(status="unset"), None)
    assert report["verdict"] == "unset"
    assert report["target_yaw_deg"] is None
    assert report["swings"]["median_hla_axis_deg"] is None


# --- level ------------------------------------------------------------------------------------


def calibration(**details):
    return CameraCalibration(
        pitch_offset_deg=10.0, focal_px=544.0, cx=320.0, cy=240.0, details=details
    )


def test_level_is_the_change_since_the_calibration():
    """Today's reading (X -0.023 g, Y -0.057 g, Z +1.017 g on axis x) against
    the Dec 6 calibration's -1.396 / +3.21."""
    level = square_level.level_report(
        -1.296, 3.21, calibration(tilt_reading_deg=-1.396, roll_reading_deg=3.21)
    )
    assert level == {
        "pitch_deg": -1.296,
        "roll_deg": 3.21,
        "pitch_change_deg": 0.1,
        "roll_change_deg": 0.0,
        "calibrated": True,
    }


def test_level_without_a_calibration_has_no_change():
    level = square_level.level_report(-1.3, 0.4, None)
    assert level["pitch_change_deg"] is None and level["roll_change_deg"] is None
    assert level["calibrated"] is False


def test_a_calibration_without_a_roll_reading_still_gives_the_pitch_change():
    level = square_level.level_report(-1.0, 0.4, calibration(tilt_reading_deg=-1.5))
    assert level["pitch_change_deg"] == 0.5
    assert level["roll_change_deg"] is None


def test_no_tilt_sensor_is_no_level_block_not_an_error():
    assert square_level.level_report(None, None, calibration(tilt_reading_deg=-1.4)) is None


def test_a_roll_missing_from_the_reading_is_none():
    level = square_level.level_report(
        -1.0, None, calibration(tilt_reading_deg=-1.0, roll_reading_deg=3.0)
    )
    assert level["roll_deg"] is None and level["roll_change_deg"] is None
    assert level["pitch_change_deg"] == 0.0
