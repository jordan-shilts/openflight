"""The measured lens (camera/lens.py) and how the camera fits use it."""

import json
import math

import numpy as np
import pytest

from openflight.camera import lens as camera_lens
from openflight.camera.flight_fit import CameraGeometry, CameraModel, RestingBall
from openflight.camera.lens import Lens
from openflight.camera.self_geometry import CameraCalibration, auto_height

# The OV9281 as measured on 2026-12-06 (checkerboard, 15 views, 0.38 px rms).
MEASURED = Lens(
    width=640, height=400, fx=544.3, fy=546.2, cx=312.6, cy=236.0, k1=-0.4323, k2=0.1779
)
# A lens that is exactly the ideal camera the fits assume.
IDEAL = Lens(width=640, height=400, fx=535.0, fy=535.0, cx=320.0, cy=200.0)


@pytest.mark.parametrize("u,v", [(330.5, 238.4), (20.0, 30.0), (620.0, 380.0), (320.0, 10.0)])
def test_round_trip(u, v):
    iu, iv = MEASURED.point_to_ideal(u, v)
    ru, rv = MEASURED.point_to_real(iu, iv)
    assert ru == pytest.approx(u, abs=0.02)
    assert rv == pytest.approx(v, abs=0.02)


def test_matches_opencv_reference_points():
    # cv2.undistortPoints(K, D, P=ideal K) on the Pi gave these.
    assert MEASURED.point_to_ideal(330.5, 238.4) == pytest.approx((337.60, 202.35), abs=0.02)
    assert MEASURED.point_to_ideal(600.0, 200.0) == pytest.approx((648.13, 159.04), abs=0.1)


def test_ideal_lens_changes_nothing():
    u = np.array([10.0, 320.0, 600.0])
    v = np.array([20.0, 200.0, 390.0])
    iu, iv = IDEAL.to_ideal(u, v)
    assert np.allclose(iu, u) and np.allclose(iv, v)


def test_scale_at_centre_is_focal_ratio():
    assert IDEAL.scale_at(320.0, 200.0) == pytest.approx(1.0, abs=1e-6)
    assert MEASURED.scale_at(312.6, 236.0) == pytest.approx(535.0 / 545.25, rel=2e-3)


def test_load(tmp_path, monkeypatch):
    path = tmp_path / "camera-lens.json"
    assert camera_lens.load(path) is None  # no file: the ideal pinhole
    path.write_text(
        json.dumps(
            {
                "image_size": [640, 400],
                "fx": 544.3,
                "fy": 546.2,
                "cx": 312.6,
                "cy": 236.0,
                "k1": -0.4323,
                "k2": 0.1779,
            }
        )
    )
    assert camera_lens.load(path) == MEASURED
    monkeypatch.setenv("OPENFLIGHT_LENS", "off")
    assert camera_lens.load(path) is None
    path.write_text("not json")
    monkeypatch.delenv("OPENFLIGHT_LENS")
    assert camera_lens.load(path) is None


def _model(lens):
    geometry = CameraGeometry(height_above_ball_m=0.02, ball_distance_m=1.549, lens=lens)
    return CameraModel(
        geometry, 640, 400, RestingBall(u=330.5, v=238.4, diameter_px=20.0, contrast=50.0)
    )


@pytest.mark.parametrize("lens", [None, IDEAL, MEASURED])
def test_resting_ball_projects_where_it_was_seen(lens):
    model = _model(lens)
    u, v = model.project(
        np.array([model.ball_x]), np.array([model.ball_y]), np.array([model.ball_z])
    )
    assert float(u[0]) == pytest.approx(330.5, abs=0.05)
    assert float(v[0]) == pytest.approx(238.4, abs=0.05)


def test_ideal_lens_gives_the_same_flight_as_none():
    times = np.linspace(0.0, 0.03, 8)
    a = _model(None).flight(0.02, 0.25, 0.0, times, 50.0)
    b = _model(IDEAL).flight(0.02, 0.25, 0.0, times, 50.0)
    assert np.allclose(a[0], b[0]) and np.allclose(a[1], b[1])


def test_measured_lens_bends_a_climbing_ball():
    # The same launch lands elsewhere in the picture once the lens is in.
    times = np.linspace(0.0, 0.04, 10)
    plain = _model(None).flight(0.0, math.radians(14.0), 0.0, times, 55.0)
    bent = _model(MEASURED).flight(0.0, math.radians(14.0), 0.0, times, 55.0)
    assert np.max(np.abs(plain[1] - bent[1])) > 1.0


def test_auto_height_maps_the_ball_through_the_lens():
    calibration = CameraCalibration(
        pitch_offset_deg=-2.35,
        focal_px=535.0,
        cx=320.0,
        cy=200.0,
        roll_deg=0.0,
        tilt_offset_deg=-2.62,
    )
    plain = auto_height(337.60, 202.35, 1.549, -1.4, calibration)
    mapped = auto_height(330.5, 238.4, 1.549, -1.4, calibration, lens=MEASURED)
    assert mapped.height_m == pytest.approx(plain.height_m, abs=1e-4)
