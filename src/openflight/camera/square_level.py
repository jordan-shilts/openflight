"""How square to the target line and how level the monitor stands, for Setup.

The swing recorder serves this as ``GET /aim`` (the kiosk passes it on as
``/api/camera-aim``); Setup's "Square & level" card polls it every second.

Square: the camera's straight line (``openflight.camera.aim``) read from the
idle scene now. ``bump_deg`` is how far the monitor turned since the line was
set; negative = the scene slid left in the image = the monitor turned right
(``aim.shift_to_yaw_deg``). Up to ``SQUARE_DEG`` either way it is square, up
to ``TURNED_DEG`` the line still follows the turn but the screen asks to turn
it back or set it again, beyond that (or "moved"/"unset") sideways is off.

Ball line (``CameraAim.ball_line``): the monitor stands behind the ball, so
the line through the resting ball is straight and a turn costs nothing.
``behind_ball`` while the ball is within ``SLIDE_IN`` of the camera's line,
``slide`` (and by how much, which way) beyond it; past ``BALL_LINE_MAX_DEG``
the ball line is not used at all.

Level: the case tilt sensor now, and its change since the camera was
calibrated (``camera-geometry.json``'s ``details``). Pitch + = tilted back
(nose up), roll + = left side down as seen from behind facing the target
(``openflight.inclinometer.service.roll_degrees``, the sense
``camera_self_calibrate.py`` stored).
"""

from __future__ import annotations

import math
import statistics

from .aim import BALL_LINE_MAX_DEG, RECENT_SWINGS_KEPT, SWINGS_TO_SET, AimReading, CameraAim
from .self_geometry import CameraCalibration

SQUARE_DEG = 1.0
TURNED_DEG = 3.0
# Behind the ball to within this many inches reads as behind it (~0.9 deg/in).
SLIDE_IN = 1.0
INCH_M = 0.0254

# verdict: what Setup's big line says
#   square / turned (amber) / off (red): the turn since the line was set
#   moved (red): the camera gives no sideways until the line is set again
#   unset (red): the line was never set
#   hidden: the background is not recognised (someone in view?)
#   unknown: a line set with clubs, waiting for its first swing's scene
#   no_camera: no picture to read
#   behind_ball (green) / slide (amber): the ball line, see above
#   level / hold_still / too_dark / no_ball: in place of any of square, hidden, unknown,
#     turned, off, behind_ball and slide when the monitor is not level, not
#     still, the picture is too dark, or no real ball is in view (``setup_checks``)


# The verdicts that say how to stand the monitor: none is shown while it is
# not level, not still, the picture is too dark or no ball is in view. With
# the ball line on the ball is the line, so the reason replaces any verdict
# but no_camera; with it off, "unset" and "moved" still say to set the line.
GATED_VERDICTS = ("square", "turned", "off", "behind_ball", "slide", "hidden", "unknown")


def verdict(reading: AimReading | None) -> str:
    """One word for Setup's big line."""
    if reading is None:
        return "no_camera"
    if reading.status in ("moved", "unset"):
        return reading.status
    if reading.status == "scene_lost":
        return "hidden"
    if not reading.measured:
        return "unknown"
    turn = abs(reading.bump_deg)
    if turn <= SQUARE_DEG:
        return "square"
    return "turned" if turn <= TURNED_DEG else "off"


def _rounded(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


def slide_deg(distance_m: float) -> float:
    """The bearing of a ball ``SLIDE_IN`` beside the camera's line at this distance."""
    return math.degrees(math.atan2(SLIDE_IN * INCH_M, max(distance_m, 1e-6)))


def lines_report(aim: CameraAim, reading: AimReading | None, bearing_deg: float | None) -> dict:
    """The three directions Setup's picture draws (deg from the camera axis, + right).

    ``in_use``: the line shots are measured against now, the one to draw as
    "the line" (``reading.target_yaw_deg``; None when no sideways goes out).
    With the ball line anchored it is the anchored line followed by the
    scene, not the line through the ball now: the two differ when the ball
    was put down beside the anchor's spot, or the monitor slid.
    ``guide``: where the line belongs: the camera's straight-ahead with the
    ball line on (the monitor behind the ball), else where the line was set.
    ``ball``: the teed ball's bearing (ball line only).
    Lined up: ``in_use`` on ``guide``.
    """
    in_use = reading.target_yaw_deg if reading is not None and reading.usable else None
    guide = 0.0 if aim.ball_line else aim.target_yaw_deg
    return {
        "in_use_deg": _rounded(in_use),
        "guide_deg": _rounded(guide),
        "ball_deg": _rounded(bearing_deg) if aim.ball_line else None,
    }


def ball_line_report(
    aim: CameraAim, bearing_deg: float | None, distance_m: float | None
) -> dict | None:
    """Where the monitor stands against the ball's line; None with the ball line off.

    ``slide_in`` is how far to slide the monitor (toward ``slide_direction``,
    as seen from behind it facing the target) to stand behind the ball.
    """
    if not aim.ball_line:
        return None
    if bearing_deg is None or distance_m is None:
        return {"ball_seen": False, "used": False}
    offset_in = math.tan(math.radians(bearing_deg)) * distance_m / INCH_M
    return {
        "ball_seen": True,
        "used": abs(bearing_deg) <= BALL_LINE_MAX_DEG,
        "bearing_deg": round(bearing_deg, 2),
        "slide_in": round(abs(offset_in), 1),
        "slide_direction": "right" if offset_in > 0 else "left",
    }


def aim_report(  # pylint: disable=too-many-arguments
    aim: CameraAim,
    reading: AimReading | None,
    still: dict | None,
    *,
    ball_bearing_deg: float | None = None,
    ball_distance_m: float | None = None,
    setup_check: tuple[str | None, dict] | None = None,
) -> dict:
    """The square half of ``GET /aim``: the reading of the idle scene now (None
    without a picture) and the swings "Set straight" would use.

    ``setup_check`` is ``setup_checks.gate``'s answer: a verdict that replaces
    a green or a turn (the monitor not level, not still, or no ball), and why."""
    swings = aim.placement_swings()
    bump = None if reading is None else reading.bump_deg
    ball_line = ball_line_report(aim, ball_bearing_deg, ball_distance_m)
    said = verdict(reading)
    if ball_line is not None and ball_line["ball_seen"]:
        said = "behind_ball" if ball_line["slide_in"] < SLIDE_IN else "slide"
    refused, why = setup_check if setup_check is not None else (None, None)
    if refused is not None and (
        said in GATED_VERDICTS or (aim.ball_line and said != "no_camera")
    ):
        said = refused
    return {
        "status": None if reading is None else reading.status,
        "verdict": said,
        "ball_line": ball_line,
        "setup_check": why,
        "usable": reading is not None and reading.usable,
        "bump_deg": _rounded(bump),
        "turn_deg": None if bump is None else round(abs(bump), 2),
        "turn_direction": None if bump is None else ("right" if bump < 0 else "left"),
        "scene_match": None
        if reading is None or reading.shift is None
        else round(reading.shift.match, 3),
        "scene_dx_px": None if reading is None or reading.shift is None else reading.shift.dx_px,
        "target_yaw_deg": _rounded(aim.target_yaw_deg),
        # the line shots use now (``lines_report``'s in_use) and what it rests on
        "aimed_yaw_deg": _rounded(reading.target_yaw_deg) if reading and reading.usable else None,
        "aim_source": None if reading is None else reading.source,
        "aim_confidence": None if reading is None else reading.confidence,
        "lines": lines_report(aim, reading, ball_bearing_deg),
        # the ball line taken at this placement, or why it is to be taken again
        "ball_line_anchored": aim.ball_line_anchored,
        "ball_line_retake": aim.ball_line_retake if aim.ball_line else None,
        "method": aim.method,
        "set_at": aim.set_at,
        "still": still,
        "swings": {
            "count": len(swings),
            "needed": max(0, SWINGS_TO_SET - len(swings)),
            "median_hla_axis_deg": _rounded(statistics.median(swings)) if swings else None,
            "kept": min(len(aim.recent_swings), RECENT_SWINGS_KEPT),
        },
    }


def _change(now: float | None, then) -> float | None:
    if now is None or isinstance(then, bool) or not isinstance(then, (int, float)):
        return None
    return round(now - float(then), 2)


def level_report(
    pitch_deg: float | None,
    roll_deg: float | None,
    calibration: CameraCalibration | None,
) -> dict | None:
    """The level half of ``GET /aim``; None without a tilt sensor."""
    if pitch_deg is None:
        return None
    details = calibration.details if calibration is not None else {}
    return {
        "pitch_deg": round(pitch_deg, 3),
        "roll_deg": _rounded(roll_deg, 3),
        "pitch_change_deg": _change(pitch_deg, details.get("tilt_reading_deg")),
        "roll_change_deg": _change(roll_deg, details.get("roll_reading_deg")),
        "calibrated": calibration is not None,
    }
