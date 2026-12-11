"""The swing recorder measures the camera's height on every swing, and the
calibration tool that makes that possible (camera_self_calibrate.py)."""

from __future__ import annotations

import importlib.util
import io
import json
import math
import socket
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from openflight.camera import self_geometry as sg
from openflight.camera.flight_fit import CameraGeometry, CameraModel, RestingBall
from tests.camera_scene import FOCAL_PX, SceneBall, render
from tests.test_camera_flight_fit import BALL_UV, make_clip
from tests.test_camera_motion_capture_ops243 import (
    radar_worker,
    recorder as ops_recorder,
    swing_capture,
)

HERE = Path(__file__).resolve().parents[1]


def _load(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, HERE / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


recorder = _load("camera_motion_capture_auto", "scripts/hardware-test/camera_motion_capture.py")
tool = _load("camera_self_calibrate_test", "scripts/hardware-test/camera_self_calibrate.py")

# The CAD's lens height with the mat: the camera sits lower than the fixed 8 cm.
TRUE_HEIGHT = 0.03
SPEED_MPS = 50.0


def reader_args(tmp_path, **overrides):
    args = recorder.parse_args(
        [
            "--iwr6843",
            "--camera-aim",
            str(tmp_path / "aim.json"),
            "--camera-geometry",
            str(tmp_path / "geometry.json"),
        ]
    )
    for key, value in overrides.items():
        setattr(args, key, value)
    return args


def calibration_for(
    pitch_down_deg: float, tilt_deg: float, roll_offset_deg: float | None = None
) -> sg.CameraCalibration:
    """A calibration under which ``tilt_deg`` means the camera looks ``pitch_down_deg`` down
    (and a roll reading r means the camera leans ``roll_offset_deg`` + r)."""
    return sg.CameraCalibration(
        pitch_offset_deg=pitch_down_deg + tilt_deg,
        focal_px=535.0,
        cx=320.0,
        cy=200.0,
        roll_offset_deg=roll_offset_deg,
    )


def true_pitch_down() -> float:
    """The camera pitch the clip was made with (CameraModel's convention flipped)."""
    dv = BALL_UV[1] - 200.0
    return -(math.degrees(math.atan(dv / 535.0)) - math.degrees(math.atan2(TRUE_HEIGHT, 1.549)))


BALL = RestingBall(BALL_UV[0], BALL_UV[1], 15.0, 40.0)


# --- choosing the geometry per swing ----------------------------------------------------


def test_uncalibrated_swings_keep_the_fixed_height_and_say_why(tmp_path):
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), recorder.BallSizes())
    geometry, note = reader.swing_geometry({"ball_distance_m": 1.6}, BALL, (400, 640), -2.0)
    assert geometry.height_above_ball_m == 0.08
    assert geometry.ball_distance_m == 1.6
    assert note == {"source": "fixed", "height_m": 0.08, "why": "not calibrated"}


@pytest.mark.parametrize(
    "case, why",
    [
        ({"tilt": None}, "no tilt reading"),
        ({"ball": None}, "no resting ball"),
        ({"shape": (480, 640)}, "another frame size"),
        ({"focal": 600.0}, "another focal length"),
        ({"tilt": -40.0}, "pitch"),
    ],
)
def test_auto_height_falls_back_whenever_it_cannot_be_trusted(tmp_path, case, why):
    calibration_for(true_pitch_down(), -2.0).save(tmp_path / "geometry.json")
    args = reader_args(tmp_path, camera_focal_px=case.get("focal", 535.0))
    reader = recorder.CameraLaunchReader(args, recorder.BallSizes())
    geometry, note = reader.swing_geometry(
        {"ball_distance_m": 1.549},
        case.get("ball", BALL),
        case.get("shape", (400, 640)),
        case.get("tilt", -2.0),
    )
    assert note["source"] == "fixed"
    assert why in note["why"]
    assert geometry.height_above_ball_m == 0.08


def test_the_flag_turns_auto_height_off(tmp_path):
    calibration_for(true_pitch_down(), -2.0).save(tmp_path / "geometry.json")
    reader = recorder.CameraLaunchReader(
        reader_args(tmp_path, no_auto_camera_height=True), recorder.BallSizes()
    )
    _geometry, note = reader.swing_geometry({"ball_distance_m": 1.549}, BALL, (400, 640), -2.0)
    assert note["why"] == "auto height off"


def test_calibrated_swings_measure_the_height_from_the_tilt(tmp_path):
    calibration_for(true_pitch_down(), -2.0).save(tmp_path / "geometry.json")
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), recorder.BallSizes())
    geometry, note = reader.swing_geometry({"ball_distance_m": 1.549}, BALL, (400, 640), -2.0)
    assert note["source"] == "auto"
    assert geometry.height_above_ball_m == pytest.approx(TRUE_HEIGHT, abs=2e-4)
    assert note["case_pitch_deg"] == -2.0
    # Tipped back half a degree, the same ball reads as half a degree less depression.
    tipped, _ = reader.swing_geometry({"ball_distance_m": 1.549}, BALL, (400, 640), -1.5)
    assert tipped.height_above_ball_m == pytest.approx(
        TRUE_HEIGHT - 1.549 * math.radians(0.5), abs=5e-4
    )


def test_the_case_lean_across_sets_the_camera_roll(tmp_path):
    calibration_for(true_pitch_down(), -2.0, roll_offset_deg=0.3).save(tmp_path / "geometry.json")
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), recorder.BallSizes())
    geometry, note = reader.swing_geometry({"ball_distance_m": 1.549}, BALL, (400, 640), -2.0, 1.7)
    assert geometry.roll_deg == pytest.approx(2.0)  # 0.3 in the case + 1.7 of ground
    assert note["camera_roll_deg"] == 2.0
    assert note["roll_from_tilt"] is True
    # No roll reading: the calibration's fixed roll, and the note says so.
    level, note = reader.swing_geometry({"ball_distance_m": 1.549}, BALL, (400, 640), -2.0)
    assert level.roll_deg == 0.0
    assert note["roll_from_tilt"] is False
    # A case leaning further than any real setup is a bad reading, not a hillside.
    _g, note = reader.swing_geometry({"ball_distance_m": 1.549}, BALL, (400, 640), -2.0, 35.0)
    assert note["source"] == "fixed"
    assert "roll" in note["why"]


def test_a_new_calibration_applies_from_the_next_swing(tmp_path):
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), recorder.BallSizes())
    _g, before = reader.swing_geometry({"ball_distance_m": 1.549}, BALL, (400, 640), -2.0)
    calibration_for(true_pitch_down(), -2.0).save(tmp_path / "geometry.json")
    _g, after = reader.swing_geometry({"ball_distance_m": 1.549}, BALL, (400, 640), -2.0)
    assert (before["source"], after["source"]) == ("fixed", "auto")


# --- the launch angle with it ------------------------------------------------------------


def _clip(tmp_path) -> Path:
    frames, stamps, trig = make_clip(
        4.0, 15.0, geometry=CameraGeometry(height_above_ball_m=TRUE_HEIGHT)
    )
    directory = tmp_path / "clip"
    directory.mkdir(parents=True)
    np.savez(
        directory / "frames.npz",
        frames=frames,
        sensor_timestamp_ns=stamps,
        pre_trigger_count=trig + 1,
    )
    (directory / "metadata.json").write_text(json.dumps({"trigger_timestamp": 100.0}))
    return directory


def _apply(tmp_path, case_pitch_deg):
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=_clip(tmp_path), ball_xy=BALL_UV)
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), sizes)
    record: dict = {}
    measurement = SimpleNamespace(
        ball_speed_corrected_mph=SPEED_MPS / 0.44704, ball_speed_mph=SPEED_MPS / 0.44704
    )
    out = reader.apply(
        SimpleNamespace(trigger_timestamp=100.2, sequence=4),
        measurement,
        None,
        {"ball_speed_mph": SPEED_MPS / 0.44704, "launch_angle_vertical": 20.0},
        {"ball_distance_m": 1.549, "tee_range_m": 1.55},
        record,
        case_pitch_deg=case_pitch_deg,
    )
    return out, record


def test_the_measured_height_fixes_the_vertical_launch(tmp_path):
    """The camera sits 3 cm above the ball, not the assumed 8: uncalibrated the
    vertical launch reads ~1.8 deg high; calibrated it reads true."""
    from tests.test_camera_flight_fit import SPEED_MPS as CLIP_SPEED  # noqa: PLC0415

    assert CLIP_SPEED == SPEED_MPS
    fixed_out, fixed_record = _apply(tmp_path / "a", -2.0)
    assert fixed_record["camera_geometry"]["source"] == "fixed"
    assert abs(fixed_out["launch_angle_vertical"] - 15.0) > 1.2

    calibration_for(true_pitch_down(), -2.0).save(tmp_path / "b" / "geometry.json")
    auto_out, auto_record = _apply(tmp_path / "b", -2.0)
    assert auto_record["camera_geometry"]["source"] == "auto"
    assert auto_record["camera_geometry"]["height_m"] == pytest.approx(TRUE_HEIGHT, abs=0.002)
    assert auto_out["launch_angle_vertical"] == pytest.approx(15.0, abs=0.4)


def test_the_measured_lean_keeps_the_climb_out_of_the_start_line(tmp_path):
    """On ground leaning 3 deg across, a straight 20 deg shot reads ~1 deg off line
    with the camera taken as level; with the lean from the tilt sensor it reads straight."""
    leaning = CameraGeometry(height_above_ball_m=TRUE_HEIGHT, roll_deg=3.0)
    frames, stamps, trig = make_clip(0.0, 20.0, geometry=leaning)
    directory = tmp_path / "clip"
    directory.mkdir(parents=True)
    np.savez(
        directory / "frames.npz",
        frames=frames,
        sensor_timestamp_ns=stamps,
        pre_trigger_count=trig + 1,
    )
    (directory / "metadata.json").write_text(json.dumps({"trigger_timestamp": 100.0}))

    def run(folder, roll_reading):
        sizes = recorder.BallSizes()
        sizes.add(100.0, 15.0, clip_path=directory, ball_xy=BALL_UV)
        reader = recorder.CameraLaunchReader(reader_args(folder), sizes)
        record: dict = {}
        reader.apply(
            SimpleNamespace(trigger_timestamp=100.2, sequence=5),
            SimpleNamespace(
                ball_speed_corrected_mph=SPEED_MPS / 0.44704, ball_speed_mph=SPEED_MPS / 0.44704
            ),
            None,
            {"ball_speed_mph": SPEED_MPS / 0.44704},
            {"ball_distance_m": 1.549},
            record,
            case_pitch_deg=-2.0,
            case_roll_deg=roll_reading,
        )
        return record

    # The pitch is calibrated for the rolled camera: the clip's own pitch.
    pitch_down = -math.degrees(CameraModel(leaning, 640, 400, BALL).pitch)
    (tmp_path / "a").mkdir()
    calibration_for(pitch_down, -2.0).save(tmp_path / "a" / "geometry.json")
    level = run(tmp_path / "a", None)["camera_launch"]
    (tmp_path / "b").mkdir()
    calibration_for(pitch_down, -2.0, roll_offset_deg=0.5).save(tmp_path / "b" / "geometry.json")
    measured = run(tmp_path / "b", 2.5)
    assert measured["camera_geometry"]["camera_roll_deg"] == pytest.approx(3.0)
    assert abs(level["hla_axis_deg"]) > 0.6
    assert measured["camera_launch"]["hla_axis_deg"] == pytest.approx(0.0, abs=0.3)
    assert measured["camera_launch"]["vla_deg"] == pytest.approx(20.0, abs=0.4)


def test_the_worker_reads_the_tilt_once_and_hands_it_to_the_camera(tmp_path, monkeypatch):
    class FakeOps:
        def result(self, **_kwargs):
            return None

    class FakeCameraLaunch:
        def __init__(self):
            self.calls = []

        def apply(self, capture, measurement, launch, payload, rig, record, **kwargs):
            self.calls.append(kwargs)
            return payload

        def log_club(self, capture, record):
            return None

    class FakePitch:
        reads = 0

        def read_tilt(self):
            FakePitch.reads += 1
            return -1.234567, 0.4321

    worker, _posted = radar_worker(tmp_path, monkeypatch, None)
    camera = FakeCameraLaunch()
    worker.camera_launch = camera
    worker.case_pitch = FakePitch()
    worker.args.no_camera_confirm = True
    worker.ball_sizes = None
    assert worker.measure(swing_capture()) == "shot"
    assert camera.calls == [
        {"case_pitch_deg": -1.234567, "case_roll_deg": 0.4321, "speed_mph": None}
    ]  # None: fitted at the radar's own ball speed
    assert FakePitch.reads == 1  # one burst gives both
    logged = json.loads((tmp_path / "radar.jsonl").read_text())
    assert logged["case_pitch_deg"] == -1.235
    assert logged["case_roll_deg"] == 0.432
    assert ops_recorder is not None


# --- the recorder's still and tilt for calibration --------------------------------------


class Frames:
    """A camera that gives a new frame per call: noise around a fixed picture."""

    def __init__(self, base: np.ndarray, *, move_at: int | None = None):
        self.base = base
        self.count = 0
        self.rng = np.random.default_rng(0)
        self.move_at = move_at

    def __call__(self):
        self.count += 1
        image = self.base + self.rng.normal(0.0, 2.0, self.base.shape)
        if self.move_at is not None and self.count >= self.move_at:
            image[:, :100] += 100.0  # someone walks into a quarter of the view
        return SimpleNamespace(image=image.astype(np.float32), sensor_timestamp_ns=self.count)


def test_average_still_means_distinct_frames_and_flags_motion():
    base = np.full((40, 400), 60.0)
    image, info = recorder.average_still(Frames(base), 50, poll_s=0.0)
    assert info["frames"] == 50
    assert np.abs(image - 60.0).max() < 2.0
    assert info["moving"] == 0.0
    _image, moved = recorder.average_still(Frames(base, move_at=25), 50, poll_s=0.0)
    assert moved["moving"] == pytest.approx(0.25, abs=0.01)
    assert recorder.average_still(lambda: None, 5, timeout_s=0.05) is None


def test_average_still_counts_a_repeated_frame_once():
    frame = SimpleNamespace(image=np.ones((4, 4), dtype=np.float32), sensor_timestamp_ns=7)
    _image, info = recorder.average_still(lambda: frame, 3, timeout_s=0.05, poll_s=0.0)
    assert info["frames"] == 1


class FakeRuntime:
    def __init__(self, frames=None):
        self.latest_frame = frames

    def capture_preview_jpeg(self):
        return None

    def exposure_quality(self):
        return {}

    def auto_exposure_status(self):
        return {}


class FakeCasePitch:
    def burst_tilt(self, samples):
        return [(-2.0 + 0.01 * (i % 3), 0.5) for i in range(samples)]


def _serve(runtime, case_pitch=None):
    server = recorder.PreviewServer(runtime, 0, case_pitch=case_pitch, still_timeout_s=0.3)
    server.start()
    return server, f"http://127.0.0.1:{server.port}"


def test_preview_server_serves_an_averaged_still_and_the_tilt():
    base = np.full((40, 400), 80.0)
    server, url = _serve(FakeRuntime(Frames(base)), FakeCasePitch())
    try:
        with urllib.request.urlopen(f"{url}/still.npy?frames=20", timeout=5) as response:
            image = np.load(io.BytesIO(response.read()), allow_pickle=False)
            assert response.headers["X-Frames"] == "20"
            assert float(response.headers["X-Moving"]) == 0.0
        assert image.shape == (40, 400)
        assert abs(float(image.mean()) - 80.0) < 0.5
        with urllib.request.urlopen(f"{url}/tilt.json?samples=9", timeout=5) as response:
            tilt = json.loads(response.read())
        assert tilt["samples"] == 9
        assert tilt["pitch_deg"] == pytest.approx(-1.99)
        assert tilt["roll_deg"] == pytest.approx(0.5)
    finally:
        server.close()


def test_preview_server_says_503_without_a_camera_or_a_tilt_sensor():
    server, url = _serve(FakeRuntime(lambda: None))
    try:
        for path in ("/still.npy?frames=2", "/tilt.json"):
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(f"{url}{path}", timeout=5)
            assert error.value.code == 503
    finally:
        server.close()


def test_still_size_is_capped():
    assert recorder._query_int("frames=99999", "frames", 5, 1000) == 1000
    assert recorder._query_int("frames=abc", "frames", 5, 1000) == 5
    assert recorder._query_int("", "frames", 5, 1000) == 5
    assert recorder._query_int("frames=-3", "frames", 5, 1000) == 1


# --- the calibration tool, end to end ------------------------------------------------------


def _tool(tmp_path, *argv):
    lines: list[str] = []
    args = tool.parse_args(
        [
            "--work",
            str(tmp_path / "work.json"),
            "--geometry",
            str(tmp_path / "geometry.json"),
            "--kiosk",
            "http://127.0.0.1:9",
            *argv,
        ]
    )
    result = tool.COMMANDS[args.command](args, out=lines.append)
    return result, lines


def test_the_calibration_tool_end_to_end(tmp_path):
    """Two ball sets, a reversal, a solve: the saved calibration gives the
    camera's true pitch against gravity at the tilt it was taken at."""
    height, pitch_floor, slope, offset = 0.04, 0.9, 0.7, -2.3
    facing, turned = offset + slope, offset - slope
    for number, near in enumerate([SceneBall(-0.25, 0.95), SceneBall(0.22, 1.0)]):
        image, _ = render(
            [SceneBall(0.0, 1.549), near],
            height_m=height,
            pitch_down_deg=pitch_floor,
            seed=30 + number,
            noise=0.3,
        )
        still = tmp_path / f"still{number}.npy"
        np.save(still, image.astype(np.float32))
        command = [
            "balls",
            "--still",
            str(still),
            "--tilt-deg",
            str(facing),
            "--roll-reading-deg",
            "0.9",
        ]
        _work, lines = _tool(tmp_path, *(command + (["--new"] if number == 0 else [])))
        assert lines[0] == f"Set {number + 1}:"
    _tool(tmp_path, "tilt", "reversed", "--tilt-deg", str(turned), "--roll-reading-deg", "-0.5")
    with pytest.raises(tool.CalibrationError, match="distance"):
        _tool(tmp_path, "solve")  # no kiosk and no --distance-m
    calibration, lines = _tool(tmp_path, "solve", "--distance-m", "1.549", "--save")
    assert any("Saved" in line for line in lines)
    assert calibration.camera_pitch_down_deg(facing) == pytest.approx(pitch_floor - slope, abs=0.05)
    # Across: the sensor reads 0.2 when level (0.9 and -0.5 around), the floor
    # leans 0.7, and these balls cannot say the camera's own lean (taken as 0).
    assert calibration.camera_roll_deg(0.9) == pytest.approx(0.7)
    assert calibration.camera_roll_deg(1.9) == pytest.approx(1.7)
    saved = sg.CameraCalibration.load(tmp_path / "geometry.json")
    assert saved == calibration
    assert saved.details["ball_sets"] == 2
    shown, _ = _tool(tmp_path, "show")
    assert shown == saved
    # Saving again keeps the old one.
    _tool(tmp_path, "solve", "--distance-m", "1.549", "--save")
    assert len(list(tmp_path.glob("geometry_*.json"))) == 1


def test_the_tool_says_what_is_missing(tmp_path):
    with pytest.raises(tool.CalibrationError, match="balls --new"):
        _tool(tmp_path, "solve", "--distance-m", "1.5")
    image, _ = render([SceneBall(0.0, 1.549)], height_m=0.04, pitch_down_deg=0.5, noise=0.3)
    still = tmp_path / "one.npy"
    np.save(still, image.astype(np.float32))
    with pytest.raises(tool.CalibrationError, match="need two or more"):
        _tool(tmp_path, "balls", "--new", "--still", str(still), "--tilt-deg", "-2")
    two, _ = render(
        [SceneBall(0.0, 1.549), SceneBall(-0.25, 0.95)],
        height_m=0.04,
        pitch_down_deg=0.5,
        noise=0.3,
    )
    np.save(still, two.astype(np.float32))
    _tool(tmp_path, "balls", "--new", "--still", str(still), "--tilt-deg", "-2")
    with pytest.raises(tool.CalibrationError, match="tilt reversed"):
        _tool(tmp_path, "solve", "--distance-m", "1.549")
    _tool(tmp_path, "balls", "--still", str(still), "--tilt-deg", "-1.5")
    _tool(tmp_path, "tilt", "reversed", "--tilt-deg", "-3")
    with pytest.raises(tool.CalibrationError, match="case moved"):
        _tool(tmp_path, "solve", "--distance-m", "1.549")


def test_the_tool_reports_an_unreachable_recorder():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with pytest.raises(tool.CalibrationError, match="swing recorder"):
        tool.fetch_still(f"http://127.0.0.1:{port}", 5)
    with pytest.raises(tool.CalibrationError, match="pitch-axis"):
        tool.fetch_tilt(f"http://127.0.0.1:{port}", 5)


def test_check_reports_the_live_height(tmp_path):
    calibration_for(0.2, -2.0).save(tmp_path / "geometry.json")
    image, _ = render([SceneBall(0.05, 1.549)], height_m=0.04, pitch_down_deg=0.2, noise=0.3)
    still = tmp_path / "now.npy"
    np.save(still, image.astype(np.float32))
    result, lines = _tool(
        tmp_path, "check", "--still", str(still), "--tilt-deg", "-2", "--distance-m", "1.55"
    )
    assert result["height_m"] == pytest.approx(0.04, abs=0.002)
    assert "lens 4.0 cm" in lines[0]
    assert FOCAL_PX == 535.0


def test_check_reads_the_lean_from_the_picture_too(tmp_path):
    calibration_for(0.2, -2.0, roll_offset_deg=-0.3).save(tmp_path / "geometry.json")
    image, _ = render(
        [SceneBall(0.0, 1.549), SceneBall(-0.18, 0.6), SceneBall(0.18, 0.6)],
        height_m=0.04,
        pitch_down_deg=0.2,
        roll_deg=1.0,
        noise=0.3,
    )
    still = tmp_path / "lean.npy"
    np.save(still, image.astype(np.float32))
    result, lines = _tool(
        tmp_path,
        "check",
        "--still",
        str(still),
        "--tilt-deg",
        "-2",
        "--roll-reading-deg",
        "1.3",
        "--distance-m",
        "1.549",
    )
    assert result["roll_deg"] == pytest.approx(1.0)  # -0.3 + 1.3, from the sensor
    assert result["picture_roll_deg"] == pytest.approx(1.0, abs=0.15)
    assert result["height_m"] == pytest.approx(0.04, abs=0.003)
    assert "leans" in lines[-1]


def test_light_flicker_is_not_motion():
    """LED lights pulse whole frames ~10% at 230 fps (measured on the Pi)."""
    base = np.full((40, 400), 80.0)
    base[10:30, 100:120] = 200.0  # something bright, so the pulse is large there
    count = {"n": 0}

    def flickering():
        count["n"] += 1
        gain = 1.0 + 0.12 * math.sin(count["n"] * 2.1)
        return SimpleNamespace(
            image=(base * gain).astype(np.float32), sensor_timestamp_ns=count["n"]
        )

    _image, info = recorder.average_still(flickering, 60, poll_s=0.0)
    assert info["moving"] == 0.0
