"""What to draw over the live camera picture on Setup's "Square & level" card.

``GET /aim`` carries this as ``view``. All points are pixels of the picture
``GET /preview.jpg`` serves (the same upright frame the aim is read from):

* ``guide``: where the line belongs. Ball line: the camera's straight-ahead.
  Otherwise where the straight line stood when it was set.
* ``line``: where it is now. Ball line: the one shots are measured from; through
  the ball until a full swing has taken it. Otherwise the
  straight line, slid with the scene by the monitor's turn since.
* ``ball``: the spot taken for the teed ball (ball line only), so a glint
  taken for the ball can be seen for what it is.

The monitor is lined up when ``line`` lies on ``guide``. It only draws what
``square_level`` already decided: nothing here is a measurement.
"""

from __future__ import annotations

import math

from .aim import AimReading, CameraAim, ball_bearing_deg
from .flight_fit import CameraGeometry, CameraModel, RestingBall

# A line is the upright plane through the camera at a bearing, sampled up and
# down this far (deg) and cut to the picture.
_ELEVATION_DEG = 32
_ELEVATION_STEP_DEG = 2


def bearing_line(
    model: CameraModel, bearing_deg: float, width: int, height: int
) -> list[list[float]] | None:
    """The picture's points, top to bottom, straight along ``bearing_deg``."""
    across = math.tan(math.radians(bearing_deg))
    points = []
    for elevation in range(_ELEVATION_DEG, -_ELEVATION_DEG - 1, -_ELEVATION_STEP_DEG):
        u, v = model.project(across, 1.0, math.tan(math.radians(elevation)))
        u, v = float(u), float(v)
        if 0 <= u <= width and 0 <= v <= height:
            points.append([round(u, 1), round(v, 1)])
    return points if len(points) >= 2 else None


def aim_view(
    aim: CameraAim,
    reading: AimReading | None,
    geometry: CameraGeometry | None,
    frame_shape: tuple[int, ...],
    ball: RestingBall | None,
) -> dict | None:
    """The overlay for the idle scene ``reading`` was taken from.

    ``ball`` is the teed ball the ball line uses, None when none was found.
    None when the camera's geometry is not known.
    """
    if geometry is None or len(frame_shape) < 2:
        return None
    height, width = int(frame_shape[0]), int(frame_shape[1])
    # The ball's row gives the camera's pitch; without one, a level camera.
    stand_in = RestingBall(u=width / 2.0, v=height / 2.0, diameter_px=0.0, contrast=0.0)
    guide = now = None
    try:
        model = CameraModel(geometry, width, height, ball or stand_in)
        if aim.ball_line:
            guide = 0.0
            if aim.ball_line_anchored:
                # the line shots use: taken once, then followed by the scene
                now = reading.target_yaw_deg if reading is not None and reading.usable else None
            else:
                now = None if ball is None else ball_bearing_deg(model)
        elif aim.target_yaw_deg is not None:
            guide = aim.target_yaw_deg
            if reading is not None and reading.measured:
                # a turn too large to aim by has no direction, only the turn
                now = reading.target_yaw_deg if reading.usable else guide + reading.bump_deg
        lines = {
            name: None if bearing is None else bearing_line(model, bearing, width, height)
            for name, bearing in (("guide", guide), ("line", now))
        }
    except (ValueError, ZeroDivisionError):
        return None
    return {
        "width": width,
        "height": height,
        **lines,
        "ball": None
        if ball is None or not aim.ball_line
        else {
            "x": round(float(ball.u), 1),
            "y": round(float(ball.v), 1),
            "diameter": round(float(ball.diameter_px), 1),
        },
    }
