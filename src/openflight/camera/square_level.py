"""How square to the target line and how level the monitor stands, for Setup.

The swing recorder serves this as ``GET /aim`` (the kiosk passes it on as
``/api/camera-aim``); Setup's "Square & level" card polls it every second.

Square: the camera's straight line (``openflight.camera.aim``) read from the
idle scene now. ``bump_deg`` is how far the monitor turned since the line was
set; negative = the scene slid left in the image = the monitor turned right
(``aim.shift_to_yaw_deg``). Up to ``SQUARE_DEG`` either way it is square, up
to ``TURNED_DEG`` the line still follows the turn but the screen asks to turn
it back or set it again, beyond that (or "moved"/"unset") sideways is off.

Level: the case tilt sensor now, and its change since the camera was
calibrated (``camera-geometry.json``'s ``details``). Pitch + = tilted back
(nose up), roll + = left side down as seen from behind facing the target
(``openflight.inclinometer.service.roll_degrees``, the sense
``camera_self_calibrate.py`` stored).
"""

from __future__ import annotations

import statistics

from .aim import RECENT_SWINGS_KEPT, SWINGS_TO_SET, AimReading, CameraAim
from .self_geometry import CameraCalibration

SQUARE_DEG = 1.0
TURNED_DEG = 3.0

# verdict: what Setup's big line says
#   square / turned (amber) / off (red): the turn since the line was set
#   moved (red): the camera gives no sideways until the line is set again
#   unset (red): the line was never set
#   hidden: the background is not recognised (someone in view?)
#   unknown: a line set with clubs, waiting for its first swing's scene
#   no_camera: no picture to read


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


def aim_report(aim: CameraAim, reading: AimReading | None, still: dict | None) -> dict:
    """The square half of ``GET /aim``: the reading of the idle scene now (None
    without a picture) and the swings "Set straight" would use."""
    swings = aim.placement_swings()
    bump = None if reading is None else reading.bump_deg
    return {
        "status": None if reading is None else reading.status,
        "verdict": verdict(reading),
        "usable": reading is not None and reading.usable,
        "bump_deg": _rounded(bump),
        "turn_deg": None if bump is None else round(abs(bump), 2),
        "turn_direction": None if bump is None else ("right" if bump < 0 else "left"),
        "scene_match": None
        if reading is None or reading.shift is None
        else round(reading.shift.match, 3),
        "scene_dx_px": None if reading is None or reading.shift is None else reading.shift.dx_px,
        "target_yaw_deg": _rounded(aim.target_yaw_deg),
        "aimed_yaw_deg": _rounded(reading.target_yaw_deg) if reading and reading.usable else None,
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
