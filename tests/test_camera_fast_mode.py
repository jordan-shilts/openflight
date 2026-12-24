"""The camera's fast mode: part of the picture read twice as often.

Frames keep their 640x400 shape with the unread rows black, so nothing that knows
the picture's geometry changes; without the driver the camera runs as before.
"""

import importlib.util
import os
import re
import sys
from pathlib import Path

import numpy as np
import pytest

from openflight.camera.aim import SCENE_ROWS
from openflight.camera.auto_exposure import measure_exposure
from openflight.camera.capture_runtime import (
    FAST_MODE_LIBCAMERA_CONFIG,
    FAST_MODE_ROWS,
    LIBCAMERA_CONFIG_VARIABLE,
    CameraCaptureRuntime,
    CameraCaptureSettings,
    FrameGap,
)

REPO = Path(__file__).parents[1]
ROWS = FAST_MODE_ROWS


def load_script(name):
    path = REPO / "scripts" / "hardware-test" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def scene() -> np.ndarray:
    """A 640x400 picture, different everywhere."""
    rng = np.random.default_rng(4)
    coarse = rng.integers(20, 230, (50, 80)).astype(np.uint8)
    return np.kron(coarse, np.ones((8, 8), dtype=np.uint8))


class FakeCamera:
    """A camera whose driver has ``modes``; asked for another it gives the full picture."""

    def __init__(self, modes):
        self.modes = modes
        self.configured = []
        self.size = None

    def create_video_configuration(self, **config):
        return config

    def configure(self, config):
        self.configured.append(config)
        size = config["raw"]["size"]
        self.size = size if size in self.modes else (640, 400)

    def camera_configuration(self):
        return {"raw": {"size": self.size}}


class Request:
    """One frame as the sensor sends it."""

    def __init__(self, raw, stamp_ns):
        self.raw, self.stamp_ns = raw, stamp_ns

    def get_metadata(self):
        return {"SensorTimestamp": self.stamp_ns, "ExposureTime": 800, "AnalogueGain": 16.0}

    def make_array(self, _name):
        return self.raw


def runtime_for(tmp_path, **kwargs):
    parameter = tmp_path / "strip_y_offset"
    parameter.write_text("0\n", encoding="ascii")
    settings = CameraCaptureSettings(fps=480.0, rotate_180=True, sensor_rows=ROWS)
    return CameraCaptureRuntime(
        output_dir=tmp_path,
        settings=kwargs.pop("settings", settings),
        use_gpio_trigger=False,
        vertical_offset_path=kwargs.pop("vertical_offset_path", parameter),
        **kwargs,
    )


def set_up(runtime, modes, monkeypatch):
    """Everything start() does before frames arrive."""
    camera = FakeCamera(modes)
    module = type(sys)("picamera2")

    def open_camera():
        camera.libcamera_config = os.environ.get(LIBCAMERA_CONFIG_VARIABLE)
        return camera

    module.Picamera2 = open_camera
    monkeypatch.setitem(sys.modules, "picamera2", module)
    camera.start = lambda: None
    camera.stop = lambda: None
    camera.close = lambda: None
    monkeypatch.setattr(runtime, "_wait_for_prebuffer", lambda: None)
    monkeypatch.setattr(runtime, "_start_auto_exposure", lambda: None)
    runtime.start()
    return camera


def strip_seen_by_sensor(upright: np.ndarray, offset: int) -> np.ndarray:
    """What the driver's 640x240 mode sends of a scene seen by an upside-down camera."""
    sensor = upright[::-1, ::-1]
    first = (400 - 240) // 2 + offset
    return sensor[first : first + 240].copy()


@pytest.mark.parametrize("rows", [(28, 240), (36, 240), (80, 240), (160, 240)])
def test_a_strip_lands_on_its_own_rows_of_the_full_picture(tmp_path, rows):
    settings = CameraCaptureSettings(fps=480.0, rotate_180=True, sensor_rows=rows)
    runtime = runtime_for(tmp_path, settings=settings)
    upright = scene()

    runtime._on_frame(Request(strip_seen_by_sensor(upright, settings.strip_offset), 1))

    image = runtime._ring.latest_frame.image
    first, count = rows
    assert image.shape == (400, 640)
    np.testing.assert_array_equal(image[first : first + count], upright[first : first + count])
    assert not image[:first].any() and not image[first + count :].any()


def test_an_upright_camera_counts_its_rows_from_the_top():
    assert CameraCaptureSettings(sensor_rows=(32, 240)).strip_offset == -48
    assert CameraCaptureSettings(sensor_rows=(32, 240), rotate_180=True).strip_offset == 48
    assert CameraCaptureSettings().strip_offset == 0


@pytest.mark.parametrize("rows", [(-1, 240), (200, 240), (0, 0)])
def test_rows_outside_the_picture_are_refused(rows):
    with pytest.raises(ValueError, match="sensor_rows"):
        CameraCaptureSettings(sensor_rows=rows)


def test_fast_mode_points_the_driver_and_asks_for_the_strip(tmp_path, monkeypatch):
    runtime = runtime_for(tmp_path)
    camera = set_up(runtime, {(640, 240)}, monkeypatch)

    assert (tmp_path / "strip_y_offset").read_text(encoding="ascii") == "44\n"
    assert [c["raw"]["size"] for c in camera.configured] == [(640, 240)]
    assert camera.configured[0]["controls"]["FrameDurationLimits"] == (2083, 2083)
    assert runtime.full_frame_reason is None
    runtime.stop()


def test_a_driver_without_the_mode_runs_the_full_picture(tmp_path, monkeypatch):
    runtime = runtime_for(tmp_path, listener_fps=240.0)
    camera = set_up(runtime, set(), monkeypatch)

    assert [c["raw"]["size"] for c in camera.configured] == [(640, 240), (640, 400)]
    assert "no 640x240 mode" in runtime.full_frame_reason
    assert runtime.settings.fps == 240.0 and runtime.settings.sensor_rows is None
    assert runtime._ring.pre_trigger_frames == 36
    assert runtime.listener_every == 1
    runtime._on_frame(Request(scene()[::-1, ::-1].copy(), 1))
    np.testing.assert_array_equal(runtime._ring.latest_frame.image, scene())
    runtime.stop()


def test_a_camera_that_refuses_the_strip_still_records_the_full_picture(tmp_path, monkeypatch):
    runtime = runtime_for(tmp_path)
    usual_configure = FakeCamera.configure

    def configure(self, config):
        usual_configure(self, config)
        if config["raw"]["size"] == (640, 240):
            raise RuntimeError("no such format")

    monkeypatch.setattr(FakeCamera, "configure", configure)
    camera = set_up(runtime, {(640, 240)}, monkeypatch)

    assert camera.size == (640, 400)
    assert "refused the 640x240 mode (no such format)" in runtime.full_frame_reason
    assert runtime.settings.sensor_rows is None and runtime.settings.fps == 240.0
    runtime.stop()


def test_the_strip_holds_the_patch_that_recognizes_the_saved_aim():
    """A black edge inside the patch makes a camera that never moved look moved."""
    first, count = FAST_MODE_ROWS
    assert first <= int(SCENE_ROWS[0] * 400)
    assert first + count >= int(SCENE_ROWS[1] * 400)


def test_the_stock_driver_runs_the_full_picture(tmp_path, monkeypatch):
    runtime = runtime_for(tmp_path, vertical_offset_path=tmp_path / "missing" / "strip_y_offset")
    camera = set_up(runtime, {(640, 240)}, monkeypatch)

    assert [c["raw"]["size"] for c in camera.configured] == [(640, 400)]
    assert "not ready" in runtime.full_frame_reason
    runtime.stop()


def test_a_strip_the_driver_did_not_move_is_never_used(tmp_path, monkeypatch):
    """A strip somewhere else would shift every angle, so it is read back."""
    runtime = runtime_for(tmp_path)
    monkeypatch.setattr(Path, "write_text", lambda *_a, **_k: None)

    assert "did not keep" in runtime._aim_sensor_rows()


def test_the_trigger_keeps_its_cadence_and_the_clip_gets_every_frame(tmp_path):
    seen = []
    runtime = runtime_for(tmp_path, frame_listener=seen.append, listener_fps=240.0)
    strip = np.zeros((240, 640), dtype=np.uint8)
    for k in range(10):
        runtime._on_frame(Request(strip, 1 + k * 2_171_000))

    assert runtime.listener_every == 2
    assert len(seen) == 5
    assert {b.sensor_timestamp_ns - a.sensor_timestamp_ns for a, b in zip(seen, seen[1:])} == {
        4_342_000
    }
    assert runtime._ring.buffered_frames == 10


def test_missed_frames_are_counted(tmp_path):
    runtime = runtime_for(tmp_path)
    strip = np.zeros((240, 640), dtype=np.uint8)
    for k in (0, 1, 2, 4, 5):  # the fourth never came
        runtime._on_frame(Request(strip, 1 + k * 2_171_000))

    rate = runtime.frame_rate()
    assert rate["frames"] == 5 and rate["gaps"] == 1
    (gap,) = runtime.frame_gaps()
    assert gap.frames_lost == 1 and gap.sensor_timestamp_ns == 1 + 4 * 2_171_000
    assert rate["fps"] == pytest.approx(4 / (5 * 2.171e-3))


def test_a_gap_says_how_far_behind_the_program_was(tmp_path):
    runtime = runtime_for(tmp_path)
    ms = 1_000_000
    runtime._count_frame(10 * ms, 12 * ms)
    runtime._count_frame(12 * ms, 30 * ms)  # held up 18 ms: the buffers ran out
    runtime._count_frame(20 * ms, 31 * ms)

    (gap,) = runtime.frame_gaps()
    assert (gap.late_before_ms, gap.late_after_ms) == (18.0, 11.0)
    assert gap.frames_lost == 3


def test_the_fast_mode_gets_at_least_the_slack_the_usual_one_has(tmp_path, monkeypatch):
    usual, fast = CameraCaptureSettings(fps=230.0), CameraCaptureSettings(sensor_rows=ROWS)
    assert usual.camera_buffers == 8
    assert fast.camera_buffers / 460.0 > usual.camera_buffers / 230.0
    assert fast.camera_buffers <= 32  # the kernel's limit for one video queue

    runtime = runtime_for(tmp_path)
    camera = set_up(runtime, set(), monkeypatch)  # no such mode: back to the full picture
    assert [c["buffer_count"] for c in camera.configured] == [fast.camera_buffers, 8]
    runtime.stop()


def test_only_the_fast_mode_opens_the_camera_with_its_own_settings(tmp_path, monkeypatch):
    monkeypatch.delenv(LIBCAMERA_CONFIG_VARIABLE, raising=False)
    runtime = runtime_for(tmp_path)
    camera = set_up(runtime, {(640, 240)}, monkeypatch)
    runtime.stop()
    assert camera.libcamera_config == str(FAST_MODE_LIBCAMERA_CONFIG)
    assert LIBCAMERA_CONFIG_VARIABLE not in os.environ

    usual = runtime_for(tmp_path, settings=CameraCaptureSettings(rotate_180=True))
    camera = set_up(usual, set(), monkeypatch)
    usual.stop()
    assert camera.libcamera_config is None

    monkeypatch.setenv(LIBCAMERA_CONFIG_VARIABLE, "/my/own.yaml")
    runtime = runtime_for(tmp_path)
    camera = set_up(runtime, {(640, 240)}, monkeypatch)
    runtime.stop()
    assert camera.libcamera_config == os.environ[LIBCAMERA_CONFIG_VARIABLE] == "/my/own.yaml"


def test_the_cameras_settings_file_keeps_enough_jobs_ready():
    text = FAST_MODE_LIBCAMERA_CONFIG.read_text(encoding="utf-8")
    numbers = {k: float(v) for k, v in re.findall(r'"(\w+)": ([\d.]+)', text)}
    assert re.search(r'"target": "pisp"', text) and numbers["version"] == 1.0
    ready = numbers["num_cfe_config_queue"]
    assert 2 / 230.0 < ready / 460.0  # more slack than the usual mode has
    assert ready < numbers["num_cfe_config_stats_buffers"] <= 32


def test_falling_back_keeps_the_history_for_a_late_trigger(tmp_path, monkeypatch):
    settings = CameraCaptureSettings(fps=480.0, rotate_180=True, sensor_rows=ROWS, history_ms=100.0)
    runtime = runtime_for(tmp_path, settings=settings)
    set_up(runtime, set(), monkeypatch)
    assert runtime.settings.fps == 240.0
    assert runtime._ring._pre.maxlen == 36 + 24
    runtime.stop()


def test_the_check_says_what_ran_when_frames_went_missing():
    check = load_script("camera_fast_mode_check")
    ms = 1_000_000
    gaps = [FrameGap(1000 * ms, 2, 17.0, 20.0), FrameGap(9000 * ms, 1, 3.0, 3.0)]

    told = check.explain_gaps(gaps, 0, [(900 * ms, 990 * ms)], [(8990 * ms, 9001 * ms)])

    assert [(g["at_s"], g["lost"], g["saving"], g["gc"]) for g in told] == [
        (1.0, 2, True, False),
        (9.0, 1, False, True),
    ]
    line = check.gap_summary({"gaps": 2, "gap_list": told})
    assert "2 gaps, 3 frames: 1 while saving a clip, 1 in a garbage collection" in line
    assert check.gap_summary({"gaps": 0, "gap_list": []}) == "no gaps"


def test_the_black_rows_do_not_make_the_picture_look_dark():
    image = np.zeros((400, 640), dtype=np.uint8)
    image[36:276] = np.linspace(40, 190, 640).astype(np.uint8)

    live = measure_exposure(image, ROWS)
    assert measure_exposure(image).p10 == 0.0  # the black rows counted as mat
    assert live.p10 > 40 and live.dark_pct == 0.0 and live.status == "good"
    full = np.tile(np.linspace(40, 190, 640).astype(np.uint8), (400, 1))
    assert measure_exposure(full, (0, 400)) == measure_exposure(full)


def test_the_recorder_takes_the_rows_and_is_off_by_default():
    recorder = load_script("camera_motion_capture")

    assert recorder.parse_args([]).camera_rows is None
    assert recorder.parse_args(["--camera-rows", "36,240"]).camera_rows == ROWS
    for bad in ("32", "a,b", "200,240", "-1,240"):
        with pytest.raises(SystemExit):
            recorder.parse_args([f"--camera-rows={bad}"])


def good_result(**changes):
    clip = {"error": None, "gaps": 0, "fps": 460.0, "save_ms": 280.0}
    return {
        "usual": {"frames": 6900, "fps": 230.3, "gaps": 0},
        "full_frame_reason": None,
        "frames": 27600,
        "fps": 460.3,
        "gaps": 0,
        "trigger_dropped": 0,
        "clips_asked": 2,
        "clips": [clip, clip],
        "shift": (0.1, -0.1, 0.97),
        **changes,
    }


@pytest.mark.parametrize(
    "changes, failing",
    [
        ({}, set()),
        ({"usual": {"frames": 6900, "fps": 200.0, "gaps": 0}}, {"usual mode"}),
        ({"usual": {"frames": 6900, "fps": 230.3, "gaps": 2}}, {"usual mode"}),
        ({"full_frame_reason": "no mode"}, {"fast mode"}),
        ({"fps": 430.0}, {"rate"}),
        ({"gaps": 1}, {"missed frames"}),
        ({"trigger_dropped": 3}, {"trigger drops"}),
        ({"clips": []}, {"saved clips"}),
        ({"shift": (1.0, 0.0, 0.97)}, {"picture position"}),
        ({"shift": (0.0, 0.0, 0.2)}, {"picture position"}),
    ],
)
def test_the_check_fails_on_each_fault(changes, failing):
    check = load_script("camera_fast_mode_check")

    verdicts = check.judge(good_result(**changes), min_fps=455.0)

    assert {name for name, passed, _seen in verdicts if not passed} == failing


@pytest.mark.parametrize("down, across", [(0, 0), (3, -2), (-7, 5)])
def test_the_check_measures_where_the_picture_sits(down, across):
    check = load_script("camera_fast_mode_check")
    usual = scene().astype(np.float64)
    moved = np.roll(usual, (down, across), axis=(0, 1)) * 0.7  # and dimmer
    fast = np.zeros_like(moved)
    fast[36:276] = moved[36:276]

    dy, dx, match = check.picture_shift(usual, fast, ROWS)

    assert dy == pytest.approx(down, abs=0.1) and dx == pytest.approx(across, abs=0.1)
    assert match > 0.95


def test_the_driver_mode_reads_480_native_rows_and_moves_with_the_offset():
    patch = (REPO / "drivers/ov9281/ov9282-high-speed.patch").read_text(encoding="utf-8")
    mode = patch.split("mode_640x240_regs[] = {", 1)[1].split("};", 1)[0]
    regs = {int(a, 16): int(b, 16) for a, b in re.findall(r"\{(0x\w+), (0x\w+)\}", mode)}

    start, end = (regs[0x3802] << 8) | regs[0x3803], (regs[0x3806] << 8) | regs[0x3807]
    assert (start, end) == (160, 160 + 480 + 15)
    assert (regs[0x380A] << 8) | regs[0x380B] == 240
    assert patch.count("mode->height == 240 ||") == 2
    # The strip stays inside the sensor: 800 native rows, 2 per output row
    offset = CameraCaptureSettings(sensor_rows=ROWS, rotate_180=True).strip_offset
    assert 160 + 2 * offset + 480 <= 800
