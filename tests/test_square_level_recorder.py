"""The swing recorder's "Square & level" endpoints: GET /aim and POST /aim/straight.

The recorder owns the camera and the tilt sensor, so Setup asks it (through
the kiosk) how square and level the monitor stands, and asks it to set the
camera's straight line from the recent full swings.
"""

from __future__ import annotations

import importlib.util
import json
import math
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from openflight.camera import aim as aim_mod
from openflight.camera.aim import AimReading, CameraAim, SceneShift
from openflight.camera.flight_fit import CameraGeometry, RestingBall
from openflight.camera.self_geometry import CalibrationFile, CameraCalibration
from tests.test_camera_aim import WIDTH, frame_from, garage

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "hardware-test" / "camera_motion_capture.py"
)
spec = importlib.util.spec_from_file_location("camera_motion_capture_square", SCRIPT)
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)

SEEN = SceneShift(dx_px=0.0, dy_px=0.0, match=0.9)


class Camera:
    """A camera looking at ``scene`` slid by ``shift`` px; a new noisy frame per call."""

    def __init__(self, scene, shift=0, *, moving=False):
        self.scene, self.shift, self.moving = scene, shift, moving
        self.count = 0
        self.capture_busy = False

    def latest_frame(self):
        self.count += 1
        image = frame_from(self.scene, self.shift, seed=self.count)
        if self.moving and self.count % 2:
            image[:, : WIDTH // 3] += 120.0  # someone walking through
        return SimpleNamespace(image=image.astype(np.float32), sensor_timestamp_ns=self.count)

    def capture_preview_jpeg(self):
        return None

    def exposure_quality(self):
        return {}

    def auto_exposure_status(self):
        return {}


class Tilt:
    reads = 0

    def read_tilt(self):
        Tilt.reads += 1
        return -1.296, 3.21


class Level:
    """A tilt sensor on a level, still case."""

    def read_tilt(self):
        return 0.0, 0.0


def real_ball(monkeypatch):
    """The stubbed spot passes the ball checks (setup_checks; tested there)."""
    monkeypatch.setattr(recorder.setup_checks, "ball_problems", lambda *_a, **_k: [])


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def scene():
    return garage()


@pytest.fixture
def geometry(tmp_path):
    path = tmp_path / "camera-geometry.json"
    CameraCalibration(
        pitch_offset_deg=10.0,
        focal_px=544.0,
        cx=320.0,
        cy=240.0,
        details={"tilt_reading_deg": -1.396, "roll_reading_deg": 3.21},
    ).save(path)
    return CalibrationFile(path)


def make_check(tmp_path, camera, *, tilt=None, geometry=None, clock=None):
    aim = CameraAim.load(tmp_path / "aim.json")
    check = recorder.AimCheck(
        aim,
        camera,
        case_pitch=tilt,
        calibration_file=geometry,
        clock=clock or Clock(),
        still_timeout_s=1.0,
    )
    return aim, check


def serve(camera, check):
    server = recorder.PreviewServer(camera, 0, aim_check=check)
    server.start()
    return server, f"http://127.0.0.1:{server.port}"


def get_json(url):
    with urllib.request.urlopen(url, timeout=10) as reply:
        return reply.status, json.loads(reply.read())


def post_json(url):
    request = urllib.request.Request(url, data=b"{}", method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


# --- GET /aim ---------------------------------------------------------------------------------


def test_aim_reports_the_turn_and_the_level_live(tmp_path, scene, geometry, monkeypatch):
    real_ball(monkeypatch)
    camera = Camera(scene, shift=-22)  # the monitor turned ~2.4 deg right since the line was set
    aim, check = make_check(tmp_path, camera, tilt=Tilt(), geometry=geometry)
    aim.set_straight(frame_from(scene, 0), 1.66, "clubs")
    server, url = serve(camera, check)
    try:
        status, body = get_json(f"{url}/aim")
    finally:
        server.close()

    assert status == 200
    assert body["status"] == "set"
    assert body["verdict"] == "turned"
    assert body["turn_direction"] == "right"
    assert body["bump_deg"] == pytest.approx(aim_mod.shift_to_yaw_deg(-22, 535.0, WIDTH), abs=0.15)
    assert body["scene_match"] > 0.6
    assert body["target_yaw_deg"] == 1.66
    assert body["still"]["frames"] == recorder.AIM_STILL_FRAMES
    assert body["level"] == {
        "pitch_deg": -1.296,
        "roll_deg": 3.21,
        "pitch_change_deg": 0.1,
        "roll_change_deg": 0.0,
        "calibrated": True,
    }
    # peeking left the aim alone
    assert json.loads((tmp_path / "aim.json").read_text())["last_bump_deg"] == 0.0


def test_aim_says_what_to_draw_over_the_live_picture(tmp_path, scene):
    camera = Camera(scene, shift=-22)
    aim, check = make_check(tmp_path, camera)
    aim.set_straight(frame_from(scene, 0), 1.66, "clubs")
    assert check.report()["view"] is None  # no camera geometry

    check.geometry = CameraGeometry
    check._cached = None  # pylint: disable=protected-access
    server, url = serve(camera, check)
    try:
        view = get_json(f"{url}/aim")[1]["view"]
    finally:
        server.close()
    assert [view["height"], view["width"]] == list(camera.latest_frame().image.shape)
    # turned right: the straight line slid left of where it was set
    assert view["line"][5][0] < view["guide"][5][0] - 15


def test_aim_rings_the_ball_the_ball_line_uses(tmp_path, scene):
    camera = Camera(scene)
    aim, check = make_check(tmp_path, camera)
    aim.set_ball_line(True)
    check.geometry = CameraGeometry
    body = check.report()
    ball = body["view"]["ball"]
    assert (ball is not None) == body["ball_line"]["ball_seen"]
    assert body["view"]["guide"]


def test_aim_without_a_tilt_sensor_has_a_null_level(tmp_path, scene):
    camera = Camera(scene)
    _aim, check = make_check(tmp_path, camera)
    body = check.report()
    assert body["level"] is None
    assert body["verdict"] == "unset"


def test_a_reading_is_reused_for_a_second(tmp_path, scene):
    camera = Camera(scene)
    clock = Clock()
    _aim, check = make_check(tmp_path, camera, clock=clock)
    first = check.report()
    frames = camera.count
    clock.now += 0.5
    again = check.report()
    assert camera.count == frames
    assert again["age_s"] == 0.5 and again["stale"] is False
    clock.now += 0.6
    check.report()
    assert camera.count > frames
    assert first["age_s"] == 0.0


def test_no_frames_are_read_while_a_swing_is_being_captured(tmp_path, scene, monkeypatch):
    real_ball(monkeypatch)
    camera = Camera(scene)
    clock = Clock()
    aim, check = make_check(tmp_path, camera, clock=clock, tilt=Level())
    aim.set_straight(frame_from(scene, 0), 0.0, "clubs")
    check.report()
    frames = camera.count
    camera.capture_busy = True
    clock.now += 5.0

    body = check.report()

    assert camera.count == frames
    assert body["stale"] is True and body["verdict"] == "square"


def test_without_a_picture_the_verdict_says_so(tmp_path):
    camera = SimpleNamespace(latest_frame=lambda: None, capture_busy=False)
    _aim, check = make_check(tmp_path, camera, tilt=Tilt())
    body = check.report()
    assert body["verdict"] == "no_camera"
    assert body["level"]["pitch_deg"] == -1.296


def test_aim_is_404_when_the_camera_launch_is_off(scene):
    server = recorder.PreviewServer(Camera(scene), 0)
    server.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(f"http://127.0.0.1:{server.port}/aim", timeout=5)
        assert error.value.code == 404
        status, body = post_json(f"http://127.0.0.1:{server.port}/aim/straight")
        assert status == 404 and body["reason"] == "camera_launch_off"
    finally:
        server.close()


# --- POST /aim/straight -----------------------------------------------------------------------


def test_set_straight_needs_three_full_swings(tmp_path, scene):
    camera = Camera(scene)
    aim, check = make_check(tmp_path, camera)
    aim.remember_swing(2.5, 95.0, AimReading(status="unset"))
    server, url = serve(camera, check)
    try:
        status, body = post_json(f"{url}/aim/straight")
    finally:
        server.close()

    assert status == 409
    assert body["ok"] is False
    assert body["reason"] == "too_few_swings"
    assert body["needed"] == 2
    assert "2 more full swings" in body["error"]
    assert CameraAim.load(tmp_path / "aim.json").target_yaw_deg is None


def test_set_straight_uses_the_swings_and_the_scene_now(tmp_path, scene, monkeypatch):
    real_ball(monkeypatch)
    camera = Camera(scene, shift=-50)
    aim, check = make_check(tmp_path, camera, tilt=Level())
    for hla in (2.4, 2.5, 2.7):
        aim.remember_swing(hla, 95.0, AimReading(status="unset"))
    check.report()  # a cached reading is dropped once the line changes
    server, url = serve(camera, check)
    try:
        status, body = post_json(f"{url}/aim/straight")
        _status, after = get_json(f"{url}/aim")
    finally:
        server.close()

    assert status == 200
    assert body == {"ok": True, "target_yaw_deg": 2.5, "swings": 3, "method": "shots"}
    saved = CameraAim.load(tmp_path / "aim.json")
    assert saved.method == "shots" and saved.target_yaw_deg == 2.5
    assert after["status"] == "set" and after["verdict"] == "square"


def test_set_straight_refuses_while_someone_moves_in_view(tmp_path, scene):
    camera = Camera(scene, moving=True)
    aim, check = make_check(tmp_path, camera)
    for hla in (2.4, 2.5, 2.7):
        aim.remember_swing(hla, 95.0, AimReading(status="unset"))

    status, body = check.set_straight()

    assert status == 409 and body["reason"] == "moving"
    assert CameraAim.load(tmp_path / "aim.json").target_yaw_deg is None


def test_set_straight_without_a_picture_is_503(tmp_path):
    camera = SimpleNamespace(latest_frame=lambda: None, capture_busy=False)
    _aim, check = make_check(tmp_path, camera)
    status, body = check.set_straight()
    assert status == 503 and body["reason"] == "no_camera"


def test_set_straight_waits_out_a_swing_then_gives_up(tmp_path, scene):
    camera = Camera(scene)
    camera.capture_busy = True
    _aim, check = make_check(tmp_path, camera)
    status, body = check.set_straight()
    assert status == 409 and body["reason"] == "busy"
    assert camera.count == 0


# --- swings are remembered as they are measured -----------------------------------------------


def test_each_fitted_full_swing_is_remembered_for_set_straight(tmp_path):
    from tests.test_camera_motion_capture_camera_launch import (  # noqa: PLC0415
        RADAR_PAYLOAD,
        _write_clip,
        radar_launch,
        reader_args,
    )

    clip, speed_mps = _write_clip(tmp_path / "clip")
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=clip, ball_xy=(380.0, 232.0))
    aim = CameraAim.load(tmp_path / "aim.json")
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), sizes, aim=aim)
    measurement = SimpleNamespace(
        ball_speed_corrected_mph=speed_mps / 0.44704, ball_speed_mph=speed_mps / 0.44704
    )
    reader.apply(
        SimpleNamespace(trigger_timestamp=100.2, sequence=7),
        measurement,
        radar_launch(-1.0),
        dict(RADAR_PAYLOAD),
        {"tee_range_m": 1.549},
        {},
    )

    swings = CameraAim.load(tmp_path / "aim.json").recent_swings
    assert len(swings) == 1
    assert swings[0]["hla_axis_deg"] == pytest.approx(4.0, abs=0.3)
    assert swings[0]["bump_deg"] is None  # the line was never set


def test_the_runtime_says_when_a_swing_is_being_captured():
    from openflight.camera.capture_runtime import CameraCaptureRuntime  # noqa: PLC0415

    runtime = CameraCaptureRuntime.__new__(CameraCaptureRuntime)
    runtime._ring = SimpleNamespace(capture_busy=True)  # pylint: disable=protected-access
    assert runtime.capture_busy is True


# --- POST /aim/ball-line ----------------------------------------------------------------------


def post_body(url, body):
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_the_ball_line_is_turned_on_and_off_and_shows_in_the_report(tmp_path, scene):
    camera = Camera(scene)
    aim, check = make_check(tmp_path, camera)
    server, url = serve(camera, check)
    try:
        assert post_body(f"{url}/aim/ball-line", {"on": "yes"})[0] == 400
        status, body = post_body(f"{url}/aim/ball-line", {"on": True})
        assert (status, body) == (200, {"ok": True, "ball_line": True})
        assert aim.ball_line is True
        _, report = get_json(f"{url}/aim")
        assert report["ball_line"] is not None
        post_body(f"{url}/aim/ball-line", {"on": False})
        _, report = get_json(f"{url}/aim")
    finally:
        server.close()
    assert aim.ball_line is False
    assert report["ball_line"] is None
    assert json.loads((tmp_path / "aim.json").read_text())["ball_line"] is False


def test_setting_the_line_from_swings_turns_the_ball_line_off(tmp_path, scene):
    camera = Camera(scene)
    aim, check = make_check(tmp_path, camera)
    aim.set_ball_line(True)
    for hla in (1.0, 1.2, 0.8):
        aim.remember_swing(hla, 100.0, AimReading(status="unset"))
    status, _ = check.set_straight()
    assert status == 200
    assert aim.ball_line is False


def test_the_idle_balls_bearing_reaches_the_report(tmp_path, scene, monkeypatch):
    camera = Camera(scene)
    aim, _ = make_check(tmp_path, camera)
    aim.set_ball_line(True)
    check = recorder.AimCheck(
        aim,
        camera,
        case_pitch=Level(),
        clock=Clock(),
        still_timeout_s=1.0,
        geometry=lambda: CameraGeometry(focal_px=544.0, ball_distance_m=1.549),
    )
    real_ball(monkeypatch)
    hints = []

    def found(image, hint=None):
        hints.append(hint)
        return RestingBall(324.0, 230.0, 8.0, 1.0)

    monkeypatch.setattr(recorder, "find_resting_ball", found)
    report = check.report()
    # the teed ball is looked for straight ahead until a swing shows where it rests
    assert hints[-1] == pytest.approx((320.0, 400 * (0.50 + 0.655) / 2))
    aim.remember_ball_px((337.0, 240.0))
    check._cached = None  # pylint: disable=protected-access
    check.report()
    assert hints[-1] == (337.0, 240.0)
    assert report["verdict"] == "behind_ball"
    assert report["usable"] is True
    assert report["ball_line"]["used"] is True
    assert report["aimed_yaw_deg"] == pytest.approx(math.degrees(math.atan(4 / 544)), abs=0.1)
