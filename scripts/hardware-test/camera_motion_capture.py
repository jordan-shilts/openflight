#!/usr/bin/env python3
"""Capture swings with the OV9281 alone: sudden motion in the hitting zone triggers.

Use this before a sound trigger or radar is wired. It runs OpenFlight's camera
runtime (ring buffer, automatic exposure, clip format) and stands a motion
trigger in for the sound trigger: when the clubhead flashes through the hitting
zone, the ring freezes and the clip around impact is saved like a shot capture.

Run it with the Pi's system Python, which has Picamera2:

    uv run --no-project --python /usr/bin/python3 \\
      python scripts/hardware-test/camera_motion_capture.py --rotate-180

Each clip directory gets frames.npz (the shot-capture format) and sheet.jpg,
the frames around the biggest change with the hitting zone outlined. aim.jpg,
saved at start, shows the first frame and the zone for aiming. --calibrate
prints what the trigger sees once a second, for tuning --min-fraction.

With --iwr6843 each trigger also captures the TI radar. --trigger sound starts
each reading from the sound sensor instead (SEN-14262 GATE on GPIO 17): it fires
on the strike itself, in any light, and the camera saves a clip around it
without ever triggering on its own. --rig-setup-url follows the
kiosk's Setup tab on every swing: the ball's apparent size and the case tilt go to
the kiosk, and the geometry for that swing comes back. --status-to tells the kiosk
when the radar is ready and when it is busy with a dump, so the Live screen can
say Ready or Measuring. --ops243-club-speed (off until tested on the Pi) also
dumps the OPS243 speed radar on every trigger the TI takes and sends its club
speed when its ball speed agrees with the TI's (openflight/ops243_club_speed.py).
"""

from __future__ import annotations

import argparse
import functools
import io
import json
import math
import queue
import statistics
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import zipfile
import zlib
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, NamedTuple

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

import numpy as np  # noqa: E402

from openflight import measure_reasons  # noqa: E402
from openflight.camera import (  # noqa: E402
    lens as camera_lens,
    setup_checks,
)
from openflight.camera.aim import (  # noqa: E402
    FULL_SWING_MIN_MPH,
    AimReading,
    AimSetError,
    CameraAim,
    ball_bearing_deg,
)
from openflight.camera.aim_view import aim_view  # noqa: E402
from openflight.camera.ball_leaves_trigger import BallLeavesTrigger  # noqa: E402
from openflight.camera.capture_runtime import (  # noqa: E402
    SENSOR_OUTPUT_ROWS,
    CameraCaptureRuntime,
    CameraCaptureSettings,
)
from openflight.camera.club_track import (  # noqa: E402
    ClubTrackGeometry,
    estimate_club_delivery,
)
from openflight.camera.flight_fit import (  # noqa: E402
    QUIET_FRAMES,
    REST_SEARCH,
    CameraGeometry,
    CameraLaunch,
    CameraModel,
    PreparedClip,
    RestingBall,
    camera_speed_check,
    find_resting_ball,
    finish_launch,
    finish_launch_without_speed,
    follow_unread_launch,
    load_clip,
    prepare_launch,
    warm_launch,
)
from openflight.camera.motion_trigger import (  # noqa: E402
    MotionTrigger,
    MotionTriggerSettings,
)
from openflight.camera.self_geometry import (  # noqa: E402
    CalibrationFile,
    CameraCalibration,
    auto_height,
)
from openflight.camera.square_level import (  # noqa: E402
    aim_report,
    level_report,
    slide_deg,
)
from openflight.camera.strike_check import (  # noqa: E402
    SAME_BALL_PX,
    StrikeCheck,
    check_strike_in_clip,
)
from openflight.clock_sync import ClockGuard, RecorderClockNotes, mono_at  # noqa: E402
from openflight.clubs.physics import get_club_physics  # noqa: E402
from openflight.durable import sync_soon, wait_for_sync  # noqa: E402
from openflight.ops243_club_speed import (  # noqa: E402
    SELF_TRIGGER_MAGNITUDE,
    SELF_TRIGGER_MPH,
    ball_tolerance_mph,
    club_type_of,
    physical_smash,
)
from openflight.selection_history import MAX_SWING_AGE_S  # noqa: E402

# The trigger's rules were tuned on the camera at this requested rate (about 230
# delivered); a faster camera shows it every n-th frame, so they still hold.
TRIGGER_FPS = 240.0


def parse_roi(value: str) -> tuple[float, float, float, float]:
    """x,y,width,height as fractions of the frame."""
    parts = [float(part) for part in value.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("--roi needs x,y,width,height fractions")
    return tuple(parts)  # type: ignore[return-value]


def parse_camera_rows(value: str) -> tuple[int, int]:
    """FIRST,COUNT rows of the picture."""
    try:
        first, count = (int(part) for part in value.split(","))
    except ValueError as error:
        raise argparse.ArgumentTypeError("--camera-rows needs FIRST,COUNT") from error
    if first < 0 or count <= 0 or first + count > SENSOR_OUTPUT_ROWS:
        raise argparse.ArgumentTypeError(
            f"--camera-rows must lie inside the {SENSOR_OUTPUT_ROWS} rows"
        )
    return first, count


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=400)
    parser.add_argument("--fps", type=float, default=240.0)
    parser.add_argument(
        "--camera-rows",
        type=parse_camera_rows,
        default=None,
        metavar="FIRST,COUNT",
        help=(
            "Read only these rows of the 640x400 picture so the camera can run faster, "
            'e.g. "36,240" with --fps 480 (about 460 delivered). Needs the OpenFlight '
            "OV9281 driver; without it the camera runs the full picture at 240"
        ),
    )
    parser.add_argument("--pre-ms", type=float, default=150.0)
    parser.add_argument("--post-ms", type=float, default=100.0)
    parser.add_argument("--exposure-us", type=int, default=1000, help="Starting exposure")
    parser.add_argument("--gain", type=float, default=4.0, help="Starting analogue gain")
    parser.add_argument(
        "--fixed-exposure",
        action="store_true",
        help="Keep --exposure-us/--gain instead of running automatic exposure",
    )
    parser.add_argument("--rotate-180", action="store_true", help="Camera mounted upside down")
    defaults = MotionTriggerSettings()
    parser.add_argument("--roi", type=parse_roi, default=defaults.roi, help="Hitting zone x,y,w,h")
    parser.add_argument("--min-fraction", type=float, default=defaults.min_fraction)
    parser.add_argument("--min-delta", type=float, default=defaults.min_delta)
    parser.add_argument("--cooldown", type=float, default=defaults.cooldown_s)
    parser.add_argument(
        "--trigger",
        choices=("camera", "ball", "sound"),
        default="camera",
        help=(
            "What starts each reading: camera motion in the hitting zone, the resting "
            "ball suddenly leaving its spot (ignores waggles), or the "
            "sound sensor's GATE on --sound-pin (needs --iwr6843)"
        ),
    )
    parser.add_argument(
        "--sound-pin", type=int, default=17, help="BCM pin the sound sensor's GATE drives"
    )
    parser.add_argument("--captures", type=int, default=0, help="Stop after N clips (0: no limit)")
    parser.add_argument(
        "--duration", type=float, default=0.0, help="Stop after N seconds (0: none)"
    )
    parser.add_argument("--calibrate", action="store_true", help="Print trigger stats every second")
    parser.add_argument(
        "--preview-port",
        type=int,
        default=8091,
        help=(
            "Serve the camera's latest frame on 127.0.0.1:PORT for the kiosk's Camera "
            "tab (the recorder owns the camera, so the kiosk cannot open it); 0: off"
        ),
    )
    parser.add_argument(
        "--outdir",
        type=Path,
        default=Path.home() / "openflight_sessions" / "camera_motion",
    )
    radar = parser.add_argument_group(
        "TI IWR6843 angle radar",
        "Each camera trigger also freezes the radar ring; the radar-only pipeline "
        "then reports ball speed from the range walk and, with --tee-m, launch angle.",
    )
    radar.add_argument("--iwr6843", action="store_true", help="Capture the TI radar on triggers")
    radar.add_argument("--iwr6843-port", default=None, help="TI CLI port (default: detect)")
    radar.add_argument(
        "--radar-retry-s",
        type=float,
        default=3.0,
        help=(
            "When the TI radar does not answer at start, try again this often "
            "(and tell the kiosk to ask for its RESET) instead of exiting"
        ),
    )
    radar.add_argument(
        "--ti-power-cycle",
        choices=("auto", "uhubctl", "sysfs", "off"),
        default="auto",
        help=(
            "When the TI does not take its config at start, power-cycle its USB port "
            "(sudo -n uhubctl, or the kernel's port disable file) before asking for "
            "RESET. Only before the TI's first start, never while it records. "
            "auto is off on a Raspberry Pi 5: its USB ports share one VBUS switch, so "
            "one port cannot cut the TI's power (uhubctl/sysfs there only re-enumerate)."
        ),
    )
    radar.add_argument(
        "--ti-ask-reset-after",
        type=int,
        default=6,
        help="Failed TI starts before the kiosk asks for its RESET button",
    )
    radar.add_argument(
        "--iwr6843-config",
        type=Path,
        default=REPO_ROOT / "config" / "iwr6843_l3dump_ball_16f3ms_53bin_iq8.cfg",
        help="Capture profile (default: the fast ball-only one, about 2.4 s per swing)",
    )
    radar.add_argument(
        "--horizontal-method",
        choices=("colocated", "midpoint"),
        default="colocated",
        help=(
            "Horizontal launch estimator: colocated ignores floor reflections and needs "
            "the Setup tab's straight line set; midpoint is upstream HLCMF-v1"
        ),
    )
    radar.add_argument(
        "--horizontal-coherence-min",
        type=float,
        default=0.90,
        help=(
            "Phase coherence a sideways reading needs (0-1). 0.80 roughly triples "
            "sideways coverage on the 2026-11-19 garage swings while keeping the "
            "readings within the golfer's start-line spread."
        ),
    )
    radar.add_argument(
        "--iwr6843-cal",
        type=Path,
        default=REPO_ROOT / "config" / "iwr6843_calibration_reference.json",
    )
    radar.add_argument("--tee-m", type=float, default=None, help="Radar-to-ball slant range")
    radar.add_argument("--net-m", type=float, default=None, help="Radar-to-net range")
    radar.add_argument("--radar-height-m", type=float, default=None)
    radar.add_argument("--ball-height-m", type=float, default=None)
    radar.add_argument("--tilt-deg", type=float, default=None, help="Radar mount tilt")
    radar.add_argument(
        "--club", default=None, help='Club in play, e.g. "7-iron" (fallback for --club-from)'
    )
    radar.add_argument(
        "--no-camera-confirm",
        action="store_true",
        help="Post a radar ball even when the swing's clip shows no ball leaving",
    )
    radar.add_argument(
        "--club-from",
        default=None,
        help="Kiosk club URL read on every swing, e.g. http://127.0.0.1:8080/api/club",
    )
    radar.add_argument(
        "--rig-setup-url",
        default=None,
        help=(
            "Kiosk observation URL read on every swing, "
            "e.g. http://127.0.0.1:8080/api/rig-setup/observation"
        ),
    )
    radar.add_argument(
        "--pitch-axis",
        choices=("x", "y"),
        default=None,
        help="Read the case tilt sensor on this board axis each swing (default: don't)",
    )
    radar.add_argument(
        "--post-to",
        default=None,
        help="Kiosk measured-shot URL, e.g. http://127.0.0.1:8080/api/shots/measured",
    )
    radar.add_argument(
        "--status-to",
        default=None,
        help=(
            "Kiosk ready/measuring URL, so the screen shows the radar wait, "
            "e.g. http://127.0.0.1:8080/api/shots/measuring"
        ),
    )
    camera = parser.add_argument_group(
        "Camera launch",
        "With the radar, each swing's clip is also fitted for launch angles; they "
        "replace the radar's when the fit follows the ball. Sideways is relative to "
        "the straight line set with scripts/hardware-test/camera_aim.py.",
    )
    camera.add_argument(
        "--no-camera-launch",
        action="store_true",
        help="Send the radar's launch angles only (the camera still confirms the ball left)",
    )
    camera.add_argument(
        "--no-camera-club-log",
        action="store_true",
        help=(
            "Skip the experimental camera club path. It is only logged (radar.jsonl), "
            "never sent to the kiosk, until it is validated"
        ),
    )
    camera.add_argument(
        "--camera-height-above-ball-m",
        type=float,
        default=0.08,
        help="Lens height above the resting ball's centre (VLA errs ~0.4 deg per cm)",
    )
    camera.add_argument("--camera-focal-px", type=float, default=535.0)
    camera.add_argument(
        "--camera-roll-deg", type=float, default=0.0, help="Image rotation, + clockwise"
    )
    camera.add_argument(
        "--camera-aim",
        type=Path,
        default=Path.home() / ".config" / "openflight" / "camera-aim.json",
        help="Where the camera's straight line is kept",
    )
    camera.add_argument(
        "--no-lens",
        action="store_true",
        help="Ignore camera-lens.json: fit with the ideal pinhole (the pre-Dec-6 behaviour)",
    )
    camera.add_argument(
        "--camera-geometry",
        type=Path,
        default=Path.home() / ".config" / "openflight" / "camera-geometry.json",
        help=(
            "The camera's self-calibration (camera_self_calibrate.py). With it, each swing's "
            "lens height comes from the tilt sensor and the resting ball, not "
            "--camera-height-above-ball-m"
        ),
    )
    camera.add_argument(
        "--no-auto-camera-height",
        action="store_true",
        help="Always use --camera-height-above-ball-m, even when calibrated",
    )
    ops = parser.add_argument_group(
        "OPS243 club speed",
        "Every trigger the TI radar takes also dumps the OPS243's rolling buffer (S!); "
        "its club speed goes to the kiosk when its ball speed agrees with the TI's and "
        "the smash factor is physical (openflight/ops243_club_speed.py).",
    )
    ops.add_argument(
        "--ops243-club-speed", action="store_true", help="Measure club speed with the OPS243"
    )
    ops.add_argument("--ops243-port", default="/dev/ttyAMA0", help="OPS243 serial port")
    ops.add_argument(
        "--ops243-pre-trigger-segments",
        type=int,
        default=16,
        help="S#n: 4.27 ms segments kept from before the trigger, of 32 (default 16: 68/68 ms)",
    )
    ops.add_argument(
        "--ops243-transmit-power", type=int, default=3, help="0 (max) to 7 (min); default 3"
    )
    ops.add_argument(
        "--ops243-self-trigger",
        action="store_true",
        help="Let the OPS243 start a recording itself when a club comes through, for the "
        "swings the camera misses (firmware 1.3.2+; run test_ops243_self_trigger.py first)",
    )
    ops.add_argument(
        "--ops243-self-trigger-mph",
        type=float,
        default=SELF_TRIGGER_MPH,
        help="Club speed that starts one",
    )
    ops.add_argument(
        "--ops243-self-trigger-magnitude",
        type=int,
        default=SELF_TRIGGER_MAGNITUDE,
        help="How strong its echo must be (the board's SM setting)",
    )
    args = parser.parse_args(argv)
    if args.camera_focal_px <= 0:
        parser.error("--camera-focal-px must be positive")
    for name in ("tee_m", "net_m", "radar_height_m"):
        value = getattr(args, name)
        if value is not None and value <= 0:
            parser.error(f"--{name.replace('_', '-')} must be positive")
    if args.ball_height_m is not None and args.ball_height_m < 0:
        parser.error("--ball-height-m cannot be negative")
    if args.trigger == "sound" and not args.iwr6843:
        parser.error("--trigger sound drives the TI radar's capture; add --iwr6843")
    if args.ops243_club_speed and not args.iwr6843:
        parser.error("--ops243-club-speed checks the OPS ball against the TI's; add --iwr6843")
    if args.ops243_self_trigger and (not args.ops243_club_speed or args.trigger == "sound"):
        parser.error("--ops243-self-trigger needs --ops243-club-speed and a camera trigger")
    if not 5 <= args.ops243_self_trigger_mph <= 100:
        parser.error("--ops243-self-trigger-mph must be 5-100")
    if not 1 <= args.ops243_self_trigger_magnitude <= 2000:
        parser.error("--ops243-self-trigger-magnitude must be 1-2000")
    if not 1 <= args.ops243_pre_trigger_segments <= 32:
        parser.error("--ops243-pre-trigger-segments must be 1-32")
    if not 0 <= args.ops243_transmit_power <= 7:
        parser.error("--ops243-transmit-power must be 0-7")
    return args


def zone_box(shape: tuple[int, ...], roi: tuple[float, float, float, float]) -> tuple[int, ...]:
    height, width = shape[:2]
    x, y, w, h = roi
    return (
        round(width * x),
        round(height * y),
        round(width * (x + w)) - 1,
        round(height * (y + h)) - 1,
    )


def save_with_zone(path: Path, image: np.ndarray, roi, label: str | None = None) -> None:
    """Grayscale JPEG with the hitting zone outlined."""
    try:
        from PIL import Image, ImageDraw  # pylint: disable=import-outside-toplevel
    except ImportError:
        return
    picture = Image.fromarray(image).convert("RGB")
    draw = ImageDraw.Draw(picture)
    draw.rectangle(zone_box(image.shape, roi), outline=(255, 200, 0), width=2)
    if label:
        draw.text((6, 4), label, fill=(255, 200, 0))
    picture.save(path, quality=88)


def motion_energy(frames: np.ndarray, roi) -> np.ndarray:
    """Mean absolute change in the zone from the previous frame, per frame."""
    left, top, right, bottom = zone_box(frames.shape[1:], roi)
    zone = frames[:, top : bottom + 1 : 2, left : right + 1 : 2].astype(np.float32)
    energy = np.zeros(len(frames), dtype=np.float32)
    energy[1:] = np.abs(np.diff(zone, axis=0)).mean(axis=(1, 2))
    return energy


def save_contact_sheet(clip_dir: Path, roi, columns: int = 4, rows: int = 3) -> int | None:
    """Tile the frames around the biggest change; return that frame's index."""
    try:
        from PIL import Image, ImageDraw  # pylint: disable=import-outside-toplevel
    except ImportError:
        return None
    try:
        with np.load(clip_dir / "frames.npz") as archive:
            frames = archive["frames"]
            trigger_index = int(archive["pre_trigger_count"]) - 1
    except (OSError, KeyError, ValueError, EOFError, zipfile.BadZipFile, zlib.error) as error:
        print(f"clip {clip_dir.name} unreadable, no contact sheet: {error!r}")
        return None
    peak = int(np.argmax(motion_energy(frames, roi)))
    count = columns * rows
    start = max(0, min(len(frames) - count, peak - count // 2))
    tile_w = 320
    tile_h = round(frames.shape[1] * tile_w / frames.shape[2])
    sheet = Image.new("RGB", (tile_w * columns, tile_h * rows), (16, 16, 16))
    for slot, index in enumerate(range(start, min(len(frames), start + count))):
        tile = Image.fromarray(frames[index]).convert("RGB").resize((tile_w, tile_h))
        draw = ImageDraw.Draw(tile)
        box = [round(v * tile_w / frames.shape[2]) for v in zone_box(frames.shape[1:], roi)]
        draw.rectangle(box, outline=(255, 200, 0), width=1)
        marker = " peak" if index == peak else ""
        draw.text((4, 3), f"{index - trigger_index:+d}{marker}", fill=(255, 200, 0))
        sheet.paste(tile, ((slot % columns) * tile_w, (slot // columns) * tile_h))
    sheet.save(clip_dir / "sheet.jpg", quality=85)
    return peak - trigger_index


# A camera trigger and a speed radar start this close together are one swing.
SAME_SWING_S = 0.25
# Late starts: the speed radar's comes 26-73 ms after the camera's would have.
RADAR_START_HISTORY_MS = 100.0
# A ball the speed radar read alone, in a swing it started: this much faster than its
# club, or it may be the club.
LONE_BALL_MIN_SMASH = 1.045
# What the trigger held back, beside the clips: one line each, the first ones with
# a picture (~10 KB), and the zone's own level once a minute.
NEAR_MISS_LOG = "near_misses.jsonl"
NEAR_MISS_PICTURES = 300
LEVEL_EVERY_S = 60.0


class TriggerWorker(threading.Thread):
    """Feeds camera frames to the motion trigger off the camera thread."""

    def __init__(
        self,
        runtime,
        trigger: MotionTrigger,
        *,
        roi,
        outdir: Path,
        calibrate: bool,
        on_trigger: Callable[[float], object] | None = None,
        motion_triggers: bool = True,
        gate_state: Callable[[], bool | None] | None = None,
    ):
        super().__init__(name="motion-trigger", daemon=True)
        self.frames: queue.Queue[np.ndarray] = queue.Queue(maxsize=256)
        self.runtime = runtime
        self.trigger = trigger
        self.roi = roi
        self.outdir = outdir
        self.calibrate = calibrate
        self.on_trigger = on_trigger
        # False with --trigger sound: frames still feed aim.jpg and the stats
        # line, but only the sound sensor starts a reading.
        self.motion_triggers = motion_triggers
        self.gate_state = gate_state
        self.dropped = 0
        self.triggers = 0
        self.stop_event = threading.Event()
        self._saved_aim = False
        self._aim_frames: list[np.ndarray] | None = []
        # When the motion trigger leaves its cooldown after the last trigger.
        self._armed_after = float("-inf")
        self._clock = time.monotonic
        # Takes a swing the speed radar started (``ReadoutQueue.radar_started``).
        self.on_radar_start: Callable[[float], object] | None = None
        # The last start: when its swing was (monotonic), its wall stamp, and whether
        # the speed radar made it. The camera and the speed radar each start one on
        # their own thread; both on one swing are one recording.
        self._start_lock = threading.Lock()
        self._last_start: tuple[float, float, bool] | None = None
        self.radar_starts = 0
        self.near_misses = 0
        self._level_since = self._clock()
        self._level_peak = 0.0

    @property
    def camera_armed(self) -> bool:
        """Whether a swing now would trigger the camera (its cooldown is over)."""
        return self._clock() >= self._armed_after

    def listen(self, frame) -> None:
        """Camera-thread hook: hand the frame over without blocking."""
        try:
            self.frames.put_nowait(frame.image)
        except queue.Full:
            self.dropped += 1

    def run(self) -> None:
        window_start = time.monotonic()
        seen = 0
        peak = 0.0
        last = None
        while not self.stop_event.is_set():
            try:
                image = self.frames.get(timeout=0.5)
            except queue.Empty:
                continue
            if not self._saved_aim:
                save_with_zone(self.outdir / "aim.jpg", image, self.roi, "hitting zone")
                self._saved_aim = True
            self.keep_aim_frame(image)
            sample = self.trigger.feed(image)
            seen += 1
            if sample is None:
                continue
            last = sample
            peak = max(peak, sample.fraction)
            self.handle_sample(sample)
            self.log_near_misses(sample)
            now = time.monotonic()
            if self.calibrate and now - window_start >= 1.0 and last is not None:
                print(self.stats_line(seen / (now - window_start), peak, last))
                window_start, seen, peak = now, 0, 0.0

    def keep_aim_frame(self, image: np.ndarray) -> None:
        """Average the first frames into aim_mean.npy: the raw scene at start,
        for setting the camera's straight line (camera_aim.py)."""
        if self._aim_frames is None:
            return
        self._aim_frames.append(np.asarray(image, dtype=np.float32))
        if len(self._aim_frames) >= QUIET_FRAMES:
            np.save(self.outdir / "aim_mean.npy", np.mean(self._aim_frames, axis=0))
            self._aim_frames = None

    def handle_sample(self, sample) -> None:
        """Act on a motion sample: with camera triggering, a trigger starts a reading."""
        if not (sample.triggered and self.motion_triggers):
            return
        cooldown_s = getattr(getattr(self.trigger, "settings", None), "cooldown_s", 0.0)
        self._armed_after = self._clock() + cooldown_s
        # The swing's wall stamp is read once, here, and carried to the radar,
        # the OPS and the clip, so a clock step can never split one swing.
        stamp = time.time()
        with self._start_lock:
            last = self._last_start
            if last is not None and last[2] and self._clock() - last[0] < SAME_SWING_S:
                print("trigger ignored: the speed radar already started this swing")
                return
            self._last_start = (self._clock(), stamp, False)
        # Freeze the radar first: its ring is only ~72 ms long.
        if self.on_trigger is not None:
            self.on_trigger(stamp)
        if self.runtime.notify_trigger(stamp):
            self.triggers += 1
            reason = getattr(self.trigger, "last_reason", "")
            why = f", {reason}" if reason else ""
            print(f"TRIGGER #{self.triggers}: {sample.fraction:.1%} of the zone changed{why}")
        else:
            print("trigger ignored: previous clip still saving")

    def radar_start(self, timestamp: float, age_s: float) -> float | None:
        """The speed radar saw a club come through ``age_s`` ago (``OPS243ClubSpeed``).

        The camera started this swing too: its stamp comes back, and nothing else
        happens. Else the clip around that moment is saved and the swing goes to be
        measured by the camera and the speed radar. Runs on the speed radar's thread
        with its dump arriving, so it only freezes the ring and queues the swing.
        """
        with self._start_lock:
            swing = self._clock() - age_s
            last = self._last_start
            if last is not None and not last[2] and abs(swing - last[0]) < SAME_SWING_S:
                return last[1]
            if not self.runtime.notify_trigger(timestamp, age_s=age_s):
                print("speed radar start ignored: previous clip still saving")
                return None
            self._last_start = (swing, timestamp, True)
        self.triggers += 1
        self.radar_starts += 1
        if self.on_radar_start is not None:
            self.on_radar_start(timestamp)
        print(f"TRIGGER #{self.triggers}: the speed radar saw a club, {age_s * 1000:.0f} ms ago")
        return timestamp

    def log_near_misses(self, sample) -> None:
        """Save what the trigger held back (``NearMiss``), with a small picture, and
        once a minute the zone's own level, so a hit that started nothing can be
        looked up afterwards (2026-12-24: it could not)."""
        self._level_peak = max(self._level_peak, sample.fraction)
        now = self._clock()
        if now - self._level_since >= LEVEL_EVERY_S:
            self._write_near(
                {
                    "type": "level",
                    "time": round(time.time(), 3),
                    "grain_pct": round(100 * getattr(self.trigger, "grain", 0.0), 3),
                    "peak_pct": round(100 * self._level_peak, 2),
                    "dropped": self.dropped,
                }
            )
            self._level_since, self._level_peak = now, 0.0
        take = getattr(self.trigger, "take_near_miss", None)
        miss = None if take is None else take()
        if miss is None:
            return
        self.near_misses += 1
        row = {"type": "near_miss", "time": round(time.time() - (now - miss.at_s), 3)}
        row.update(miss.to_record())
        if miss.image is not None and self.near_misses <= NEAR_MISS_PICTURES:
            name = f"near_miss_{self.near_misses:03d}.jpg"
            save_with_zone(self.outdir / name, miss.image[::2, ::2], self.roi)
            if (self.outdir / name).exists():  # not without Pillow
                row["picture"] = name
        self._write_near(row)
        print(f"NEAR MISS: {miss.fraction:.1%} of the zone changed, not started: {miss.held_by}")

    def _write_near(self, row: dict) -> None:
        try:
            with (self.outdir / NEAR_MISS_LOG).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
        except OSError as error:
            print(f"near miss not logged: {error}")

    def sound_trigger(self, timestamp: float) -> None:
        """The radar took a sound-trigger edge: save the camera clip around it too."""
        self.triggers += 1
        saved = self.runtime.notify_trigger(timestamp)
        print(f"TRIGGER #{self.triggers}: sound" + ("" if saved else " (camera busy, no clip)"))

    def stats_line(self, fps: float, peak: float, last) -> str:
        """The once-a-second --calibrate line."""
        if self.motion_triggers:
            fires = f"fires at {self.trigger.settings.min_fraction:.1%}"
        else:
            fires = "sound triggers"
        line = (
            f"  {fps:5.0f} fps | peak change {peak:.2%} ({fires}) | threshold "
            f"{last.threshold:.0f} counts | noise {last.diff_noise:.1f} | "
            f"{'armed' if last.armed else 'not armed'} | dropped {self.dropped}"
        )
        status = getattr(self.trigger, "status", None)
        if callable(status):
            line += f" | {status()}"
        gate = None if self.gate_state is None else self.gate_state()
        if gate:
            line += " | sound GATE stuck high"
        return line


class NoTriggerInput:
    """Stands in for the BCM17 sound-trigger input: the camera triggers the radar."""

    when_pressed = None

    def __init__(self, *_args, **_kwargs):
        pass

    def close(self) -> None:
        """Nothing to release."""


MAX_POSTED_HORIZONTAL_DEG = 45.0  # the kiosk refuses a shot whose horizontal exceeds this
# No real start line is this far off; beyond it the reading is the radar's
# error (2026-11-19: -60 to -70 deg at high coherence on tracked balls),
# so the shot goes up without sideways rather than flying sideways.
MAX_SIDEWAYS_DEG = 15.0
# The swing's clip is measured a moment after it saves; the radar dump takes
# seconds, so the camera's verdict is normally in first. Wait this long for it.
CAMERA_CONFIRM_WAIT_S = 1.5
# The OPS243's dump (1.8 s) normally lands before the TI's (2.4 s); when it is
# still in flight, the shot waits this long for its club speed, then goes without.
OPS_RESULT_WAIT_S = 1.0
# A radar track cut short is kept, when the camera saw the ball leave, down to
# this span (the radar's own floor is 15 ms; the 20% 5-iron swings of
# 2026-11-15 gave clean 39-point tracks of 13-14 ms).
SHORT_TRACK_MIN_SPAN_S = 0.008
# A strike no radar read is estimated from this many of the club's last
# measured shots (their median), so one mishit or a new club moves it little.
ESTIMATE_FROM_LAST = 5


# What following the ball takes to count as a strike (``camera_followed``), and
# what an unsure hit rests on (``unsure_hit``). From every trigger of the round
# of 2026-12-19: 10 of its 12 lost hits pass, none of its 80 other triggers.
FOLLOWED_MIN_HITS = 8
FOLLOWED_MIN_SHARE = 0.6
UNSURE_MIN_MPH = 15.0
UNSURE_MIN_TRACK_POINTS = 25
# A covered ball was swung at when the speed radar's club was at least this fast. Feet
# walking by read 16-33 mph on the round of 2026-12-24; the club that folded the mat
# over the ball there, 49.
SWUNG_CLUB_MIN_MPH = 40.0
# An estimated strike speed (the OPS's club times the club's smash) is posted
# as "estimated" only when the OPS heard no ball, or heard one within
# ``ball_tolerance_mph`` of the estimate: on 2026-12-19 all four estimates sat
# 30-50% over the OPS's ball (17:24:42, a "7-iron" at 123.3 estimated: TI 65,
# OPS 74, 178 yd posted for ~70), and an estimate even 15% over a measured
# ball would in effect boost it.
# A TI line that ends this close to the Net cap was cut there (net_limit.LIMIT_TOUCH_M).
TI_CAPPED_M = 0.15
# Launch keys a strike carries over from the TI's held reading of the same ball
# (the vertical only: the sideways needs the radar's launch for the aim merge).
TI_LAUNCH_KEYS = (
    "launch_angle_vertical",
    "vertical_single_channel",
    "vertical_component_std_deg",
)


def estimate_code(basis: str) -> str:
    """The ``measure_reasons`` code for ``estimated_ball_mph``'s basis."""
    if basis.startswith("the speed radar's club"):
        return "estimated_from_club"
    if basis.startswith("median of the last"):
        return "estimated_from_history"
    return "estimated_typical"


def phantom_reason(record: dict, *, ops_counts: bool = True) -> str | None:
    """Why this swing's radar ball is no strike, from the camera and the OPS243; None to post it.

    The TI radar finds fast lines with no strike in them: on 2026-11-29 three
    were posted from triggers at address (84, 99 and 95 mph) while the ball sat
    still. The camera's fit then says the ball stayed, or that it saw no ball
    leave. Only a speed radar that read the same ball overrules it (a strike the
    camera missed). Without an OPS243 on the rig, only "stayed" holds a shot
    back: "not seen" also covers a dark or hidden ball. ``ops_counts`` is False for
    a dump read at a low rate whose ball the camera did not time: a fast ball folds
    onto any slow speed, so its agreement is no word (``ops_speed_counts``).
    """
    camera = record.get("camera_launch")
    status = camera.get("status") if isinstance(camera, dict) else None
    if status not in ("ball_stayed", "ball_not_seen"):
        return None
    camera_says = (
        "the camera saw the ball stay put"
        if status == "ball_stayed"
        else "the camera saw no ball leave"
    )
    ops = record.get("ops243")
    if not isinstance(ops, dict):
        return camera_says if status == "ball_stayed" else None
    ops_ball, ti_ball = ops.get("ops_ball_mph"), ops.get("ti_ball_mph")
    if (
        ops_counts
        and isinstance(ops_ball, (int, float))
        and isinstance(ti_ball, (int, float))
        and abs(ops_ball - ti_ball) <= ball_tolerance_mph(ti_ball)
    ):
        return None
    return f"{camera_says} and the speed radar didn't read the same ball"


def credible_ball(measurement) -> bool:
    """A found, unrejected, confident ball track: the only swings worth showing.

    A low-confidence track counts once the other two sensors confirmed it
    (``RadarWorker.keep_confirmed_track``).
    """
    track = measurement.track
    confirmed = getattr(measurement, "confirmed_by", None) is not None
    return bool(
        measurement.ball_found
        and track is not None
        and measurement.quality != "reject"
        and (confirmed or not track.low_confidence)
    )


def ball_speed(measurement) -> float:
    """Cosine-corrected ball speed when the geometry allows it, else radial."""
    return measurement.ball_speed_corrected_mph or measurement.ball_speed_mph


def radar_line(measurement, *, launch=None, tee_known: bool, horizontal_zeroed: bool = True) -> str:
    """One line per swing: ball speed, then LCMF-v1 launch or why there is none."""
    if not measurement.ball_found or measurement.track is None:
        return "no ball in the radar data"
    track = measurement.track
    parts = [f"ball {ball_speed(measurement):.1f} mph"]
    side = ""
    if launch is not None and getattr(launch, "horizontal_deg", None) is not None:
        if not horizontal_zeroed:
            side = ", sideways read but the straight line is not set"
        elif abs(launch.horizontal_deg) > MAX_SIDEWAYS_DEG:
            side = f", sideways {launch.horizontal_deg:+.1f} deg dropped as implausible"
        else:
            side = f", {launch.horizontal_deg:+.1f} deg sideways"
    if launch is not None and launch.accepted:
        parts.append(f"launch {launch.angle_deg:.1f} deg up{side}")
    elif launch is not None:
        parts.append(f"launch withheld ({launch.status}){side}")
    elif not tee_known:
        parts.append("launch needs a ball distance")
    parts.append(f"({track.n_inliers} points, quality {measurement.quality})")
    if track.low_confidence:
        parts.append("LOW CONFIDENCE")
    return ", ".join(parts)


def shot_payload(measurement, *, launch=None, horizontal_zeroed: bool = True) -> dict | None:
    """What the kiosk gets for one swing, or None without a credible ball.

    Launch angles come only from an accepted LCMF-v1 result, with the evidence
    the kiosk derives its confidences from. The colocated horizontal method has
    no meaning until the rig's straight line is set (``horizontal_zeroed``):
    until then the angle is held back, and only the raw phase goes along so the
    kiosk can set that line from it.
    """
    if not credible_ball(measurement):
        return None
    payload = {"ball_speed_mph": round(ball_speed(measurement), 1)}
    if launch is None:
        return payload
    phase = getattr(launch, "horizontal_phase_rad", None)
    if phase is not None:
        payload["horizontal_phase_rad"] = round(phase, 5)
    if launch.accepted:
        payload["launch_angle_vertical"] = round(launch.angle_deg, 2)
        payload["vertical_single_channel"] = bool(launch.single_channel)
        if launch.component_std_deg is not None:
            payload["vertical_component_std_deg"] = round(launch.component_std_deg, 3)
    # Sideways rests on the ball track alone, so it goes up even when the
    # vertical was withheld; the kiosk then estimates the vertical.
    if (
        horizontal_zeroed
        and getattr(launch, "horizontal_deg", None) is not None
        and abs(launch.horizontal_deg) <= min(MAX_SIDEWAYS_DEG, MAX_POSTED_HORIZONTAL_DEG)
    ):
        payload["launch_angle_horizontal"] = round(launch.horizontal_deg, 2)
        if launch.horizontal_confidence is not None:
            payload["horizontal_coherence"] = round(launch.horizontal_confidence, 3)
    return payload


# The camera's own plausibility limit for a start line: a shank can start 20+
# deg off. The recovery search reads shanks out to +-60 deg (2026-12-19); the
# kiosk and the simulators take up to 45. The radar keeps MAX_SIDEWAYS_DEG.
MAX_CAMERA_SIDEWAYS_DEG = 45.0
# Clips prepared for the fit ahead of their radar reading (the camera loop
# starts each one as soon as it is saved; the TI readout takes ~2.5 s and the
# preparation ~0.3 s on the Pi 5). The radar side waits at most PREPARE_WAIT_S
# for one before preparing the clip itself; only the newest PREPARED_KEEP are
# kept (~25 MB each).
PREPARE_WAIT_S = 5.0
PREPARED_KEEP = 4


def _rounded(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


def camera_diagnostics(camera: CameraLaunch, aim: AimReading, hla_target: float | None) -> dict:
    """The camera's reading of one swing, for the kiosk and the session log."""
    return {
        "accepted": camera.accepted,
        "status": camera.status[:40],
        "vla_deg": _rounded(camera.vla_deg),
        "hla_deg": _rounded(hla_target),
        "hla_axis_deg": _rounded(camera.hla_axis_deg),
        "aim_yaw_deg": _rounded(aim.target_yaw_deg),
        "bump_yaw_deg": _rounded(aim.bump_deg),
        "aim_status": aim.status,
        "aim_source": aim.source,
        "aim_confidence": aim.confidence,
        "hits": camera.hits,
        "frames": camera.moving_frames,
        "t0_ms": _rounded(camera.impact_ms),
        "fit_score": _rounded(camera.score, 1),
        "method": camera.method,
        "camera_speed_mph": _rounded(camera.camera_speed_mph, 1),
        "camera_speed_sigma_mph": _rounded(camera.camera_speed_sigma_mph, 1),
        "track_rms_px": _rounded(camera.track_rms_px),
    }


def speed_at_camera_angle(payload: dict, measurement, vla_deg: float, record: dict) -> dict:
    """The radar's ball speed with its cosine correction redone at the camera's angle.

    The TI reads the ball's speed along its line of sight and corrects it for
    the launch angle; the radar's own angle can be far off where the camera's
    is not (garage 2026-12-12 17:10:26, a 9-iron punch: tee fit 37.5 deg, camera
    5 deg; 104.2 mph went to the screen at 111.2). Only a speed that is the
    radar's own corrected one is redone.
    """
    corrected_speed_at = getattr(measurement, "corrected_speed_at", None)
    if corrected_speed_at is None:
        return payload
    shown = payload.get("ball_speed_mph")
    if shown is None or round(ball_speed(measurement), 1) != shown:
        return payload
    speed = corrected_speed_at(vla_deg)
    if speed is None:
        return payload
    out = dict(payload)
    out["ball_speed_mph"] = round(speed, 1)
    record["ball_speed_radar_angle_mph"] = shown
    return out


def merge_camera_launch(
    payload: dict,
    *,
    launch,
    camera: CameraLaunch,
    aim: AimReading,
    radar_offset_deg: float | None,
) -> dict:
    """The kiosk payload with the camera's launch where it is trustworthy.

    Vertical: an accepted camera fit replaces the radar's (garage 2026-11-19:
    the radar's had no shot-to-shot relation to the ball's flight; the
    camera's follows the ball itself). Sideways, by the straight line's state:

    * set (or scene briefly hidden): the camera's direction relative to the
      target line; when the camera missed, the radar's, carried into the
      same frame by its learned offset from the camera; else none;
    * moved: none at all; the radar turned with the monitor too;
    * unset: the same, with the monitor's own axis as the straight line (no
      target yaw). Garage 2026-11-29: the radar's own zero, the median shot of
      an older session, read 7.3 deg left of the camera on every shot; the
      camera turns with the monitor, so its axis is the better straight until
      the line is set (the kiosk shows it as unaimed). With no camera reading
      and no learned offset, the radar's own zero as before.

    The radar's replaced readings go along in ``radar_launch``.
    """
    out = dict(payload)
    radar_hla = getattr(launch, "horizontal_deg", None) if launch is not None else None
    radar: dict = {}
    hla_target = None
    if camera.accepted and camera.vla_deg is not None:
        if "launch_angle_vertical" in out:
            radar["vla_deg"] = out["launch_angle_vertical"]
            radar["single_channel"] = out.pop("vertical_single_channel", False)
            if "vertical_component_std_deg" in out:
                radar["component_std_deg"] = out.pop("vertical_component_std_deg")
        out["launch_angle_vertical"] = round(camera.vla_deg, 2)
        out["launch_angle_vertical_source"] = "camera"

    def drop_horizontal() -> None:
        if "launch_angle_horizontal" in out:
            radar["hla_deg"] = out.pop("launch_angle_horizontal")
        if "horizontal_coherence" in out:
            radar["horizontal_coherence"] = out.pop("horizontal_coherence")

    if aim.status == "moved":
        drop_horizontal()
    elif aim.usable or aim.status == "unset":
        target_yaw = _target_yaw(aim)
        if camera.accepted and camera.hla_axis_deg is not None:
            hla_target = camera.hla_axis_deg - target_yaw
            drop_horizontal()
            if abs(hla_target) <= MAX_CAMERA_SIDEWAYS_DEG:
                out["launch_angle_horizontal"] = round(hla_target, 2)
                out["launch_angle_horizontal_source"] = "camera"
        elif radar_hla is not None and radar_offset_deg is not None:
            pointed = radar_hla - radar_offset_deg - target_yaw
            coherence = out.get("horizontal_coherence")
            drop_horizontal()
            if abs(pointed) <= MAX_SIDEWAYS_DEG:
                out["launch_angle_horizontal"] = round(pointed, 2)
                out["launch_angle_horizontal_source"] = "radar"
                if coherence is not None:
                    out["horizontal_coherence"] = coherence
        elif aim.usable:
            # No camera direction and no way to carry the radar's into the
            # target frame yet: a radar reading on its own zero would disagree
            # with the camera's line, so none goes.
            drop_horizontal()
    if (
        radar_hla is not None
        and "hla_deg" not in radar
        and out.get("launch_angle_horizontal_source") == "camera"
    ):
        radar["hla_deg"] = round(radar_hla, 2)
    if radar:
        out["radar_launch"] = radar
    out["camera_launch"] = camera_diagnostics(camera, aim, hla_target)
    return out


# Speed sources with no radar-measured, confirmed ball behind them.
SPOTS_NOT_FOR_SOURCES = ("unsure", "estimated", "camera")


def _target_yaw(aim: AimReading) -> float:
    """The target line from the camera's axis: 0 while no straight line is set."""
    return aim.target_yaw_deg if aim.usable else 0.0


def launch_is_missing(payload: dict, aim: AimReading) -> bool:
    """Whether a shot has an angle no sensor read that the camera may still give
    (never a sideways once the monitor has moved)."""
    return "launch_angle_vertical" not in payload or (
        "launch_angle_horizontal" not in payload and aim.status != "moved"
    )


# How far the radar's angle may stand from the spots' and still be the same ball:
# about twice their usual scatter on the 41 shots of 2026-12-23 that had both
# (launch 1.4 +- 2.2 deg apart, sideways +- 2.5 once the offset is taken out).
MAX_SPOTS_FROM_RADAR_DEG = 6.0


def spots_against_radar(payload: dict, spots: CameraLaunch, aim: AimReading) -> dict:
    """The radar's angles in the payload less the spots' (deg), where they can be
    compared: sideways only once carried into the camera's frame by the learned
    offset (source "radar")."""
    apart = {}
    if "launch_angle_vertical" in payload:
        apart["vla_deg"] = round(payload["launch_angle_vertical"] - spots.vla_deg, 2)
    if payload.get("launch_angle_horizontal_source") == "radar":
        sideways = spots.hla_axis_deg - _target_yaw(aim)
        apart["hla_deg"] = round(payload["launch_angle_horizontal"] - sideways, 2)
    return apart


def fill_missing_launch(payload: dict, spots: CameraLaunch, aim: AimReading) -> dict:
    """The payload with the angles nothing else read taken from ``spots``
    (``follow_unread_launch``). A speed or an angle already there stays as it is."""
    out = dict(payload)
    hla_target = None
    if "launch_angle_vertical" not in out:
        out["launch_angle_vertical"] = round(spots.vla_deg, 2)
        out["launch_angle_vertical_source"] = "camera"
    if aim.status != "moved":
        hla_target = spots.hla_axis_deg - _target_yaw(aim)
        if "launch_angle_horizontal" not in out and abs(hla_target) <= MAX_CAMERA_SIDEWAYS_DEG:
            out["launch_angle_horizontal"] = round(hla_target, 2)
            out["launch_angle_horizontal_source"] = "camera"
    out["camera_launch"] = camera_diagnostics(spots, aim, hla_target)
    return out


class CameraLaunchReader:
    """Fits each swing's clip and points it at the target line (radar worker side)."""

    def __init__(
        self, args: argparse.Namespace, ball_sizes: "BallSizes", *, aim: CameraAim | None = None
    ):
        self.args = args
        self.ball_sizes = ball_sizes
        self.aim = (
            aim
            if aim is not None
            else CameraAim.load(args.camera_aim, focal_px=args.camera_focal_px)
        )
        self._club_inputs: tuple | None = None
        # the last swing's clip when its fit was not accepted (``fill_unread``)
        self._unread: tuple | None = None
        # the last swing's ball-line inputs, to teach the line once its fit
        # is accepted: (swing key, scene reading, bearing, quiet mean, full swing)
        self._ball_line_inputs: tuple | None = None
        geometry_path = getattr(args, "camera_geometry", None)
        self.calibration_file = (
            None
            if getattr(args, "no_auto_camera_height", False) or geometry_path is None
            else CalibrationFile(geometry_path)
        )
        self._prepared: dict[Path, Future] = {}
        # The last clip used, kept: one swing can be fitted at several speeds.
        self._last_prepared: tuple[Path, PreparedClip] | None = None
        self._prepared_lock = threading.Lock()
        self._preparer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="camera-prepare")
        # The resting ball of the last swing whose flight fit was accepted, in
        # pixels: where to look for the ball when no spot emptied in a clip (a
        # waggle, a practice swing). Never from a swing that was not accepted,
        # whose pick may be a lamp leg or a hand (flight_fit.choose_resting_ball).
        self.previous_ball: tuple[float, float] | None = None

    def prepare(
        self,
        clip_path: Path | str,
        ball_xy: tuple[float, float] | None,
        departure_index: int | None = None,
    ) -> None:
        """Start a saved clip's speed-independent fit work now, while the radar
        reads out, so only the flight search waits for the ball speed.

        ``departure_index``: the frame the clip check saw the ball's spot empty
        in (``flight_fit.prepare_launch``). ``apply`` picks the result up for
        this clip; for a clip never prepared (the replay tool, or one evicted)
        it prepares the clip itself, with the same result."""
        path = Path(clip_path)
        future = self._preparer.submit(
            self._prepare_clip, path, ball_xy, self.previous_ball, departure_index
        )
        # Then, while the radar still reads out, the maps the harder searches use.
        self._preparer.submit(self._warm, future)
        with self._prepared_lock:
            self._prepared[path] = future
            while len(self._prepared) > PREPARED_KEEP:
                self._prepared.pop(next(iter(self._prepared)))

    @staticmethod
    def _warm(future: Future) -> None:
        """``warm_launch`` on a clip just prepared. A failure costs only time:
        the search makes what is missing."""
        try:
            warm_launch(future.result())
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"CAMERA: getting a clip's maps ready ahead failed: {error!r}")

    def _prepare_clip(
        self,
        path: Path,
        ball_xy: tuple[float, float] | None,
        previous_ball: tuple[float, float] | None = None,
        departure_index: int | None = None,
    ) -> PreparedClip:
        frames, stamps, trigger_index = load_clip(path)
        return prepare_launch(
            frames,
            stamps,
            trigger_index,
            focal_px=self.args.camera_focal_px,
            ball_hint=ball_xy,
            previous_ball=previous_ball,
            departure_index=departure_index,
        )

    def _prepared_clip(self, clip: ClipBall) -> PreparedClip:
        """This clip prepared: by the camera loop if it got to it, else here."""
        with self._prepared_lock:
            if self._last_prepared is not None and self._last_prepared[0] == clip.clip_path:
                return self._last_prepared[1]
            future = self._prepared.pop(clip.clip_path, None)
        prepared = self._prepare_now(clip, future)
        with self._prepared_lock:
            self._last_prepared = (clip.clip_path, prepared)
        return prepared

    def _prepare_now(self, clip: ClipBall, future: Future | None) -> PreparedClip:
        if future is not None:
            try:
                return future.result(timeout=PREPARE_WAIT_S)
            except Exception as error:  # pylint: disable=broad-exception-caught
                print(
                    f"CAMERA: preparing {clip.clip_path.name} ahead failed ({error!r}); redoing it"
                )
        return self._prepare_clip(
            clip.clip_path, clip.ball_xy, self.previous_ball, clip_departure(clip.check)
        )

    def geometry(self, rig: dict | None) -> CameraGeometry:
        """The fixed camera geometry; the ball distance follows the kiosk's setup
        (its distance along the floor when it has one, else its radar range)."""
        rig = rig or {}
        distance = rig.get("ball_distance_m") or rig.get("tee_range_m") or self.args.tee_m or 1.549
        if not hasattr(self, "_lens"):  # the measured lens (camera-lens.json), once
            self._lens = None if getattr(self.args, "no_lens", False) else camera_lens.load()
            print(
                f"CAMERA: lens {'measured ' + str(self._lens) if self._lens else 'ideal pinhole'}"
            )
        return CameraGeometry(
            focal_px=self.args.camera_focal_px,
            height_above_ball_m=self.args.camera_height_above_ball_m,
            ball_distance_m=float(distance),
            roll_deg=self.args.camera_roll_deg,
            lens=self._lens,
        )

    def swing_geometry(
        self,
        rig: dict | None,
        ball: RestingBall | None,
        frame_shape: tuple[int, ...],
        case_pitch_deg: float | None,
        case_roll_deg: float | None = None,
    ) -> tuple[CameraGeometry, dict]:
        """This swing's camera geometry and a note of where it came from.

        Calibrated (camera_self_calibrate.py), the lens height is measured on
        every swing: the camera's pitch from the tilt sensor, and the resting
        ball's row, give the height above the ball, so a sloped floor, a tee or
        a hillside needs no measuring. ``CameraModel`` then reproduces the
        sensor's pitch, and the camera's vertical launch is read against
        gravity. The case's lean across sets the camera's roll the same way
        (uneven ground on the course), which keeps the ball's climb out of its
        start line. Anything missing or out of range falls back to the fixed
        height and roll, and the note says why.
        """
        fixed = self.geometry(rig)
        note: dict = {"source": "fixed", "height_m": round(fixed.height_above_ball_m, 4)}
        calibration = None if self.calibration_file is None else self.calibration_file.get()
        problem = None
        if self.calibration_file is None:
            problem = "auto height off"
        elif calibration is None:
            problem = "not calibrated"
        elif case_pitch_deg is None:
            problem = "no tilt reading"
        elif ball is None:
            problem = "no resting ball"
        elif abs(calibration.focal_px - fixed.focal_px) > 0.5:
            problem = "calibrated with another focal length: calibrate again"
        elif len(frame_shape) < 2 or (
            abs(calibration.cx - frame_shape[1] / 2.0) > 0.5
            or abs(calibration.cy - frame_shape[0] / 2.0) > 0.5
        ):
            problem = "calibrated at another frame size: calibrate again"
        if problem is None:
            try:
                auto = auto_height(
                    ball.u,
                    ball.v,
                    fixed.ball_distance_m,
                    float(case_pitch_deg),
                    calibration,
                    roll_reading_deg=case_roll_deg,
                    lens=fixed.lens,
                )
            except ValueError as error:
                problem = str(error)
        if problem is not None:
            note["why"] = problem
            return fixed, note
        measured = CameraGeometry(
            focal_px=fixed.focal_px,
            height_above_ball_m=auto.height_m,
            ball_distance_m=auto.distance_m,
            roll_deg=auto.roll_deg,
            lens=fixed.lens,
        )
        note = {
            "source": "auto",
            "height_m": round(auto.height_m, 4),
            "distance_m": round(auto.distance_m, 4),
            "camera_pitch_down_deg": round(auto.camera_pitch_down_deg, 3),
            "camera_roll_deg": round(auto.roll_deg, 3),
            "roll_from_tilt": calibration.roll_offset_deg is not None and case_roll_deg is not None,
            "case_pitch_deg": round(float(case_pitch_deg), 3),
        }
        return measured, note

    def _swing_inputs(
        self,
        clip: ClipBall,
        rig: dict | None,
        record: dict,
        case_pitch_deg: float | None,
        case_roll_deg: float | None,
        *,
        full_swing: bool = False,
    ) -> tuple[PreparedClip, AimReading, CameraGeometry]:
        """This swing's prepared clip, aim reading and camera geometry.

        Only a full swing's resting ball reads the monitor's turn: chips and
        putts are often hit from elsewhere on the mat (garage 2026-12-11, three
        sand-wedge chips in a minute rested 60 px apart, the monitor still).
        With the ball line on, the ball is never read as a turn: the line is
        taken from it once per placement and the scene follows it after that
        (``CameraAim.ball_line_aim``; course 2026-12-23, the teed ball crept
        2 deg left over the round with the monitor still).

        The scene counts each swing once however often it is read (``swing``,
        the clip), and the ball line learns nothing here: only a swing whose
        fit is then accepted teaches it (``_ball_line_accepted``)."""
        prepared = self._prepared_clip(clip)
        swing = str(clip.clip_path) if clip.clip_path is not None else clip.trigger_timestamp
        quiet_mean = prepared.quiet_mean
        if quiet_mean is None:  # a malformed clip; the fit says which way
            quiet_mean = prepared.frames[:QUIET_FRAMES].astype(np.float32).mean(axis=0)
        ball = prepared.ball if full_swing and not self.aim.ball_line else None
        # the resting ball's spot measures a turn of the monitor the scene missed
        aim = self.aim.read(
            quiet_mean, ball=None if ball is None else (ball.u, ball.v), swing=swing
        )
        geometry, record["camera_geometry"] = self.swing_geometry(
            rig, prepared.ball, quiet_mean.shape, case_pitch_deg, case_roll_deg
        )
        # standing behind the ball, the line through it is straight (aim.py)
        bearing = resting_ball_bearing(geometry, quiet_mean.shape, prepared.ball)
        if bearing is not None:
            record["ball_bearing_deg"] = round(bearing, 2)
        refused = self._ball_line_refusal(
            rig, quiet_mean, prepared.ball, case_pitch_deg, case_roll_deg
        )
        if refused is not None and self.aim.ball_line:
            record["ball_line_refused"] = refused
        self._ball_line_inputs = (
            swing,
            aim,
            bearing,
            quiet_mean,
            full_swing,
            prepared.ball,
            refused,
        )
        aim = self.aim.ball_line_aim(aim, bearing, quiet_mean, full_swing=full_swing, learn=False)
        return prepared, aim, geometry

    def _ball_line_accepted(self, aim: AimReading) -> AimReading:
        """The aim of the swing just fitted and accepted, with its ball taught
        to the ball line (taken, or joining the anchor); ``aim`` unchanged
        with the ball line off. A rejected fit (a misfound ball, the club
        taken for it) never moves the line: before, the line was taken from
        the ball before the fit was judged."""
        inputs, self._ball_line_inputs = self._ball_line_inputs, None
        if inputs is None or not (self.aim.ball_line or self.aim.line_in_doubt):
            return aim
        swing, scene, bearing, quiet_mean, full_swing, ball, refused = inputs
        if refused is not None:  # not level, or not a ball: it teaches nothing
            return self.aim.ball_line_aim(
                scene, bearing, quiet_mean, full_swing=full_swing, learn=False
            )
        if full_swing and ball is not None:
            self.aim.remember_ball_px((ball.u, ball.v))
        return self.aim.ball_line_aim(
            scene, bearing, quiet_mean, full_swing=full_swing, learn=True, swing=swing
        )

    def _ball_line_refusal(  # pylint: disable=too-many-arguments
        self,
        rig: dict | None,
        quiet_mean: np.ndarray,
        ball: RestingBall | None,
        case_pitch_deg: float | None,
        case_roll_deg: float | None,
    ) -> dict | None:
        """Why this swing's ball may not anchor the ball line, or None: the
        case not level or not read, or the spot not a ball (size, shape,
        brightness, on the mat plane; ``setup_checks``). The same checks as
        Setup's green, so a monitor held in the air or a lamp taken for the
        ball never sets the line. The shot itself is measured as before."""
        calibration = None if self.calibration_file is None else self.calibration_file.get()
        level = setup_checks.level_problem(case_pitch_deg, case_roll_deg, calibration)
        problems = setup_checks.ball_problems(
            quiet_mean,
            ball,
            self.geometry(rig),
            calibration=calibration,
            pitch_deg=case_pitch_deg,
            roll_deg=case_roll_deg,
        )
        if level is None and not problems:
            return None
        return {"level": level, "ball": problems}

    def apply(
        self,
        capture,
        measurement,
        launch,
        payload: dict,
        rig: dict | None,
        record: dict,
        *,
        case_pitch_deg: float | None = None,
        case_roll_deg: float | None = None,
        speed_mph: float | None = None,
    ) -> dict:
        """The payload with the camera's launch merged in; unchanged on any failure,
        so a camera problem never costs a shot. The flight is fitted at the
        radar's ball speed, or at ``speed_mph`` when the shot's speed came from
        elsewhere (``RadarWorker.camera_strike``)."""
        self._unread = None
        clip = self.ball_sizes.clip_near(capture.trigger_timestamp)
        if clip is None or clip.clip_path is None:
            record["camera_launch"] = "no clip"
            return payload
        # the folder this swing's fit came from: its number can differ from the swing's
        record["camera_clip"] = clip.clip_path.name
        try:
            speed_mps = (speed_mph if speed_mph is not None else ball_speed(measurement)) * 0.44704
            prepared, aim, geometry = self._swing_inputs(
                clip,
                rig,
                record,
                case_pitch_deg,
                case_roll_deg,
                full_swing=speed_mps / 0.44704 >= FULL_SWING_MIN_MPH,
            )
            camera = finish_launch(prepared, speed_mps, geometry)
            if camera.accepted:
                aim = self._ball_line_accepted(aim)
            if camera.accepted:  # for Setup's one-tap "Set straight"
                self.aim.remember_swing(camera.hla_axis_deg, speed_mps / 0.44704, aim)
            if camera.accepted and prepared.ball is not None:
                self.previous_ball = (prepared.ball.u, prepared.ball.v)
            if camera.accepted:
                self._club_inputs = (
                    prepared.frames,
                    prepared.timestamps_ns,
                    prepared.trigger_index,
                    camera,
                    clip,
                    speed_mps,
                    geometry,
                )
            zero = None if rig is None else rig.get("horizontal_phase_reference_rad")
            radar_hla = getattr(launch, "horizontal_deg", None) if launch is not None else None
            if camera.accepted and radar_hla is not None and camera.hla_axis_deg is not None:
                self.aim.learn_radar(radar_hla, camera.hla_axis_deg, zero)
                self.aim.save()
            merged = merge_camera_launch(
                payload,
                launch=launch,
                camera=camera,
                aim=aim,
                radar_offset_deg=self.aim.radar_offset_deg(zero),
            )
            if camera.accepted and speed_mph is None and camera.vla_deg is not None:
                merged = speed_at_camera_angle(merged, measurement, camera.vla_deg, record)
            if not camera.accepted:
                self._unread = (capture.trigger_timestamp, prepared, geometry, aim)
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"CAMERA #{capture.sequence}: launch fit failed: {error}")
            record["camera_launch"] = f"failed: {error}"
            return payload
        record["camera_launch"] = merged["camera_launch"]
        print(f"CAMERA #{capture.sequence}: {camera_line(merged)}")
        return merged

    def fill_unread(self, capture, payload: dict, record: dict) -> dict:
        """The shot about to be posted, with an angle nothing read filled from the
        ball's spots (``follow_unread_launch``); as it was on any failure.

        Refused when an angle the radar did read is far from the spots' own
        (``MAX_SPOTS_FROM_RADAR_DEG``): they may have followed something else.
        Only for a confirmed strike whose speed a radar measured: moving things
        with no strike in them gave a flight too (2026-12-11 #15 and #26). Asked
        last, so it cannot make a strike or teach the aim or the radar's offset."""
        unread, self._unread = self._unread, None
        if unread is None or payload.get("ball_speed_source") in SPOTS_NOT_FOR_SOURCES:
            return payload
        timestamp, prepared, geometry, aim = unread
        if timestamp != capture.trigger_timestamp or not launch_is_missing(payload, aim):
            return payload
        started = time.monotonic()
        try:
            spots = follow_unread_launch(prepared, payload["ball_speed_mph"] * 0.44704, geometry)
            record["camera_spots"] = {"elapsed_s": round(time.monotonic() - started, 3)}
            if spots is None:
                return payload
            apart = spots_against_radar(payload, spots, aim)
            refused = any(abs(gap) > MAX_SPOTS_FROM_RADAR_DEG for gap in apart.values())
            record["camera_spots"].update(
                hla_axis_deg=_rounded(spots.hla_axis_deg),
                vla_deg=_rounded(spots.vla_deg),
                own_speed_mph=_rounded(spots.camera_speed_mph, 1),
                own_speed_sigma_mph=_rounded(spots.camera_speed_sigma_mph, 1),
                radar_minus_spots=apart,
                used=not refused,
            )
            if refused:
                print(f"CAMERA #{capture.sequence}: the ball's spots disagree with the radar")
                return payload
            # its own speed is only a check, far too rough to be shown as a reading
            spots = replace(spots, camera_speed_mph=None, camera_speed_sigma_mph=None)
            filled = fill_missing_launch(payload, spots, aim)
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"CAMERA #{capture.sequence}: following the ball's spots failed: {error}")
            return payload
        record["camera_launch"] = filled["camera_launch"]
        print(f"CAMERA #{capture.sequence}: {camera_line(filled)}")
        return filled

    def follow_ball(
        self,
        capture,
        speed_mph: float,
        record: dict,
        *,
        geometry: dict | None = None,
        case_pitch_deg: float | None = None,
        case_roll_deg: float | None = None,
    ) -> CameraLaunch | None:
        """The flight fit at ``speed_mph``, for judging whether a ball flew; None
        without a clip or on any failure."""
        clip = self.ball_sizes.clip_near(capture.trigger_timestamp)
        if clip is None or clip.clip_path is None:
            return None
        try:
            prepared, _aim, camera_geometry = self._swing_inputs(
                clip, geometry, record, case_pitch_deg, case_roll_deg
            )
            return finish_launch(prepared, speed_mph * 0.44704, camera_geometry)
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"CAMERA #{capture.sequence}: following the ball failed: {error}")
            return None

    def time_ball(
        self,
        capture,
        record: dict,
        *,
        geometry: dict | None = None,
        case_pitch_deg: float | None = None,
        case_roll_deg: float | None = None,
    ) -> CameraLaunch | None:
        """The camera's own speed for the ball (``camera_speed_check``), for
        checking a radar's; None without a clip or on any failure."""
        clip = self.ball_sizes.clip_near(capture.trigger_timestamp)
        if clip is None or clip.clip_path is None:
            return None
        try:
            prepared, _aim, camera_geometry = self._swing_inputs(
                clip, geometry, record, case_pitch_deg, case_roll_deg
            )
            return camera_speed_check(prepared, camera_geometry)
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"CAMERA #{capture.sequence}: timing the ball failed: {error}")
            return None

    def camera_ball(
        self,
        capture,
        rig: dict | None,
        record: dict,
        *,
        case_pitch_deg: float | None = None,
        case_roll_deg: float | None = None,
    ) -> dict | None:
        """A shot timed by the camera alone, for a strike neither radar read; None
        unless the camera timed a slow ball in flight (``finish_launch_without_speed``).

        Its speed is marked as the camera's, its angles are the camera's.
        Any failure posts nothing: with no radar behind it, the camera's own
        fit is the only evidence that a ball flew.
        """
        clip = self.ball_sizes.clip_near(capture.trigger_timestamp)
        if clip is None or clip.clip_path is None:
            record["camera_launch"] = "no clip"
            return None
        try:
            prepared, aim, geometry = self._swing_inputs(
                clip, rig, record, case_pitch_deg, case_roll_deg
            )
            camera = finish_launch_without_speed(prepared, geometry)
            if not camera.accepted:
                record["camera_launch"] = camera_diagnostics(camera, aim, None)
                print(f"CAMERA #{capture.sequence}: ball not timed ({camera.status})")
                return None
            zero = None if rig is None else rig.get("horizontal_phase_reference_rad")
            merged = merge_camera_launch(
                {
                    "ball_speed_mph": round(camera.camera_speed_mph, 1),
                    "ball_speed_source": "camera",
                },
                launch=None,
                camera=camera,
                aim=aim,
                radar_offset_deg=self.aim.radar_offset_deg(zero),
            )
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"CAMERA #{capture.sequence}: ball timing failed: {error}")
            record["camera_launch"] = f"failed: {error}"
            return None
        record["camera_launch"] = merged["camera_launch"]
        print(
            f"CAMERA #{capture.sequence}: ball timed at {camera.camera_speed_mph:.1f}"
            f" +- {camera.camera_speed_sigma_mph:.1f} mph, {camera_line(merged)}"
        )
        return merged

    def log_club(self, capture, record: dict) -> None:
        """Experimental camera club path and attack angle, into the swing's record only.

        Runs after the shot is posted, so it never delays it. Its confidence
        is capped at "low": on 2026-11-19 fits from the frames before impact
        and from those after disagreed by ~3 deg of path, so nothing of it
        reaches the kiosk until it is validated against a reference.
        """
        inputs, self._club_inputs = self._club_inputs, None
        if inputs is None or self.args.no_camera_club_log:
            return
        frames, stamps, trigger_index, camera, clip, speed_mps, geometry = inputs
        try:
            club = estimate_club_delivery(
                frames,
                stamps,
                trigger_index,
                (camera.ball_u, camera.ball_v),
                clip.diameter_px,
                None if camera.impact_ms is None else camera.impact_ms / 1000.0,
                speed_mps,
                geometry=_club_track_geometry(geometry),
                ball_hla_deg=camera.hla_axis_deg,
                ball_vla_deg=camera.vla_deg,
            )
        except Exception as error:  # pylint: disable=broad-exception-caught
            record["camera_club"] = f"failed: {error}"
            return
        record["camera_club"] = {
            "status": club.status,
            "path_axis_deg": _rounded(club.path_deg),
            "attack_angle_deg": _rounded(club.attack_angle_deg),
            "confidence": club.confidence,
            "raw_confidence": club.raw_confidence,
            "n_pre": club.n_pre,
            "n_post": club.n_post,
            "rms_px": _rounded(club.rms_px),
            "elapsed_ms": _rounded(club.elapsed_ms, 0),
        }
        if club.path_deg is not None:
            print(
                f"CLUB #{capture.sequence}: path {club.path_deg:+.1f} deg (camera axis), attack "
                f"{club.attack_angle_deg:+.1f} deg, {club.raw_confidence} -> logged only"
            )


def _club_track_geometry(geometry: CameraGeometry) -> ClubTrackGeometry:
    return ClubTrackGeometry(
        focal_px=geometry.focal_px,
        camera_height_m=geometry.height_above_ball_m,
        ball_distance_m=geometry.ball_distance_m,
    )


def camera_line(payload: dict) -> str:
    """One line per swing on what the camera added."""
    camera = payload["camera_launch"]
    if not camera["accepted"]:
        return f"launch not read ({camera['status']}), radar angles kept"
    parts = [f"launch {camera['vla_deg']:.1f} deg up"]
    if payload.get("launch_angle_horizontal_source") == "camera":
        if camera["aim_status"] == "unset":
            parts.append(
                f"{payload['launch_angle_horizontal']:+.1f} deg from the monitor's own line"
                " (set the straight line with camera_aim.py)"
            )
        else:
            parts.append(f"{payload['launch_angle_horizontal']:+.1f} deg from the target line")
    elif camera["aim_status"] == "unset":
        parts.append("sideways needs the straight line set (camera_aim.py)")
    elif camera["aim_status"] == "moved":
        parts.append("monitor moved: set the straight line again")
    parts.append(f"{camera['hits']} frames, aim {camera['aim_status']}")
    return ", ".join(parts)


class ClipBall(NamedTuple):
    """What the camera loop learned from one clip, for the radar worker.

    (A NamedTuple, not a dataclass: the tests load this script without
    registering it as a module, which dataclasses need.)"""

    trigger_timestamp: float
    diameter_px: float | None
    clip_path: Path | None = None
    ball_xy: tuple[float, float] | None = None
    check: dict | None = None  # the clip check's record (StrikeCheck.to_record)


# A clip and a radar capture of one swing carry the same trigger time; the
# camera's clip numbers can run ahead of the radar's (``BallSizes.clip_near``).
CLIP_PAIR_S = 0.25
# Clips this close that are not within CLIP_PAIR_S are reported as refused.
CLIP_NEAR_S = 1.0


class BallSizes:
    """Per-clip ball results by trigger time, from the camera loop to the radar worker."""

    def __init__(self, keep: int = 16):
        self._items: deque[ClipBall] = deque(maxlen=keep)
        self._lock = threading.Lock()

    def add(
        self,
        trigger_timestamp: float,
        diameter_px: float | None,
        clip_path: Path | str | None = None,
        ball_xy: tuple[float, float] | None = None,
        check: dict | None = None,
    ) -> None:
        """Remember one clip's result, including that it found no ball."""
        item = ClipBall(
            trigger_timestamp,
            diameter_px,
            None if clip_path is None else Path(clip_path),
            ball_xy,
            check,
        )
        with self._lock:
            self._items.append(item)

    def clip_near(self, timestamp: float, tolerance_s: float = CLIP_PAIR_S) -> ClipBall | None:
        """The clip triggered with this swing: the closest within ``tolerance_s``.

        The camera and the radar stamp a swing with the same trigger time (to
        0.1 ms in every session through 2026-12-23), but number it separately:
        a trigger the TI did not take still leaves a clip, so from then on the
        clip numbers run ahead of the radar's (2026-12-19 from swing 43). Only
        the time pairs them. A clip near the swing but not at it is another
        swing's: it is refused and the refusal printed, never fitted.
        """
        with self._lock:
            items = [
                item
                for item in self._items
                if abs(item.trigger_timestamp - timestamp) <= max(tolerance_s, CLIP_NEAR_S)
            ]
        if not items:
            return None
        best = min(items, key=lambda item: abs(item.trigger_timestamp - timestamp))
        off_s = best.trigger_timestamp - timestamp
        if abs(off_s) > tolerance_s:
            name = None if best.clip_path is None else best.clip_path.name
            print(
                f"CAMERA: clip {name} was triggered {off_s:+.3f} s from this swing;"
                " not paired with it"
            )
            return None
        return best

    def near(self, timestamp: float, tolerance_s: float = CLIP_PAIR_S) -> float | None:
        """The width from the clip triggered closest to ``timestamp``, if any."""
        clip = self.clip_near(timestamp, tolerance_s)
        return None if clip is None else clip.diameter_px

    def left_near(self, timestamp: float, tolerance_s: float = CLIP_PAIR_S) -> bool | None:
        """Whether the clip triggered with this swing saw a ball leave; None without a
        clip, or when its check could not tell (``StrikeCheck.verdict`` "unknown")."""
        clip = self.clip_near(timestamp, tolerance_s)
        if clip is None or clip_verdict(clip.check) == "unknown":
            return None
        return clip.diameter_px is not None


def clip_verdict(check: dict | None) -> str | None:
    """A clip check record's verdict: "left", "stayed" or "unknown"; None without one.

    A record from before the verdict was kept says only whether a ball left."""
    if not check:
        return None
    verdict = check.get("verdict")
    if verdict is not None:
        return verdict
    return "left" if check.get("left") else "unknown"


def ball_left_a_doubted_spot(check: dict) -> bool:
    """Whether the departure search saw a ball-sized change on the very spot that
    went dark in a way the clip check doubts (a slow chip clearing its spot late):
    not proof of a strike, but the camera did see something ball-shaped go."""
    found = check.get("found")
    if not found or check.get("found_by") == "loose" or check.get("covered"):
        return False
    return any(
        math.hypot(found[0] - x, found[1] - y) <= SAME_BALL_PX
        for x, y, *_why in check.get("unclear") or ()
    )


def check_saved_clip(
    clip_path: Path | str,
    trigger_timestamp: float,
    ball_sizes: BallSizes,
    camera_launch: "CameraLaunchReader | None" = None,
) -> StrikeCheck:
    """The camera loop's work on one saved clip: did a ball leave (``check_strike``),
    told to the radar worker (``BallSizes``), and the clip's fit prepared ahead.

    The check is made against the resting ball of the last accepted swing
    (``CameraLaunchReader.previous_ball``); the spot it reports, the ball's own
    and not a reflection, is the flight fit's hint.
    """
    previous = None if camera_launch is None else camera_launch.previous_ball
    check = check_strike_in_clip(clip_path, previous=previous)
    ball = check.ball
    ball_xy = (ball.x, ball.y) if ball else None
    ball_sizes.add(
        trigger_timestamp,
        ball.diameter_px if ball else None,
        clip_path=clip_path,
        ball_xy=ball_xy,
        check=check.to_record(),
    )
    if check.found is not None and ball is not check.found:
        print(f"CAMERA: clip check of {Path(clip_path).name}: {check.note}")
    if camera_launch is not None:
        camera_launch.prepare(clip_path, ball_xy, clip_departure(check.to_record()))
    return check


def clip_departure(check: dict | None) -> int | None:
    """The first frame a clip check saw the resting ball leaving its spot in
    (the frame after the last one it was still there), or None."""
    spot = (check or {}).get("spot") if (check or {}).get("left") else None
    if not spot or spot.get("gone_at") is None:
        return None
    return int(spot["gone_at"]) - int(spot.get("sharp_frames") or 1) + 1


class CasePitch:
    """The case tilt sensor. A missing or failing sensor just means no reading."""

    def __init__(self, axis: str, *, sensor=None, samples: int = 15):
        self.axis = axis
        self.samples = samples
        self.sensor = sensor
        # The radar worker reads on each swing and the preview server for
        # calibration: one bus transaction at a time.
        self._lock = threading.Lock()
        if self.sensor is not None:
            return
        try:
            from openflight.inclinometer import (  # pylint: disable=import-outside-toplevel
                detect_accelerometer,
            )

            self.sensor = detect_accelerometer(bus_number=1, address=None)
            self.sensor.initialize()
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"Case tilt sensor unavailable: {error}")
            self.sensor = None

    def read(self) -> float | None:
        """Median pitch over a burst of samples, or None."""
        return self.read_tilt()[0]

    def read_tilt(self) -> tuple[float | None, float | None]:
        """Median (pitch, roll) over one burst of samples; (None, None) without a sensor.

        Pitch + tilted back; roll + left side down (as seen from behind, facing
        the target): the camera's own roll sense.
        """
        readings = self.burst_tilt(self.samples)
        if not readings:
            return None, None
        return (
            statistics.median(pitch for pitch, _ in readings),
            statistics.median(roll for _, roll in readings),
        )

    def burst(self, samples: int) -> list[float]:
        """``samples`` pitch readings in a row; empty when there is no sensor."""
        return [pitch for pitch, _ in self.burst_tilt(samples)]

    def burst_tilt(self, samples: int) -> list[tuple[float, float]]:
        """``samples`` (pitch, roll) readings in a row; empty when there is no sensor."""
        if self.sensor is None:
            return []
        from openflight.inclinometer.service import (  # pylint: disable=import-outside-toplevel
            pitch_degrees,
            roll_degrees,
        )

        try:
            with self._lock:
                samples_read = [self.sensor.read() for _ in range(samples)]
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"Case tilt read failed: {error}")
            return []
        return [
            (pitch_degrees(sample, self.axis), roll_degrees(sample, self.axis))
            for sample in samples_read
        ]


def rig_geometry(
    url: str,
    *,
    diameter_px: float | None,
    pitch_deg: float | None,
    opener=urllib.request.urlopen,
) -> dict | None:
    """Give the kiosk this swing's readings; return its geometry, or None."""
    request = urllib.request.Request(
        url,
        data=json.dumps({"diameter_px": diameter_px, "pitch_deg": pitch_deg}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener(request, timeout=3.0) as response:
            geometry = json.loads(response.read() or b"{}")
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return geometry if isinstance(geometry, dict) and "tee_range_m" in geometry else None


def kiosk_club(
    url: str, age_s: float | None = None, *, opener=urllib.request.urlopen
) -> str | None:
    """The club selected on the kiosk ``age_s`` seconds ago (now, without it).

    None when it can't be read. A kiosk that doesn't know ``swing_age_s``
    answers with its club now.
    """
    if age_s is not None:
        url = f"{url}{'&' if '?' in url else '?'}swing_age_s={age_s}"
    try:
        with opener(url, timeout=2.0) as response:
            club = json.loads(response.read() or b"{}").get("club")
    except (urllib.error.URLError, OSError, ValueError, AttributeError):
        return None
    return club if isinstance(club, str) and club.strip() else None


# A kiosk that is restarting refuses connections for a few seconds; 9 of 115 real
# swings on 2026-11-19 were lost to that. A refused connection means the kiosk
# never saw the shot, so sending it again cannot play it twice.
POST_RETRY_S = 10.0
POST_RETRY_EVERY_S = 0.5


def _connection_refused(error: BaseException) -> bool:
    reason = getattr(error, "reason", error)
    return isinstance(reason, ConnectionRefusedError)


def post_shot(
    url: str,
    payload: dict,
    *,
    opener=urllib.request.urlopen,
    retry_s: float = POST_RETRY_S,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    """Send one swing to the kiosk; return a short status for the log.

    A refused connection (the kiosk is restarting) is tried again for up to
    ``retry_s``. Nothing else is: after a timeout the kiosk may already have
    the shot.
    """
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    give_up_at = clock() + retry_s
    tries = 0
    while True:
        tries += 1
        try:
            with opener(request, timeout=3.0) as response:
                body = json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            return f"kiosk refused it ({error.code}: {error.read()[:160].decode(errors='replace')})"
        except (urllib.error.URLError, OSError) as error:
            if _connection_refused(error) and clock() < give_up_at:
                sleep(POST_RETRY_EVERY_S)
                continue
            waited = f" after {tries} tries" if tries > 1 else ""
            return f"kiosk unreachable{waited} ({error})"
        except ValueError as error:
            return f"kiosk reply unreadable ({error})"
        again = f" (kiosk was restarting: try {tries})" if tries > 1 else ""
        unsaved = " (not saved to the card yet)" if body.get("saved") is False else ""
        return f"on screen as shot {body.get('shot_number')}{again}{unsaved}"


UART_BAUD = 1_041_667
UART_BITS_PER_BYTE = 10  # start + 8 data + stop
RADAR_RX_CHANNELS = 4
RADAR_RESET_HINT = "press RESET on the red radar board (keep the case still)"
# From the end of the TI readout to Ready on the screen, before one has been
# timed: the OPS243 is usually still re-arming (its dump, 1.9 s, processing and
# a 0.55 s re-arm, against the TI's 2.4 s). KioskStatus then learns it.
AFTER_READOUT_S = 0.5
# Longest the Ready waits for the speed radar to re-arm after the TI is free.
REARM_WAIT_S = 2.0
# Which notice wins when two swings' results meet in one Ready.
RESULT_RANK = {None: 0, "shot": 1, "no_ball": 2, "failed": 3, "missed": 4}
# What a report says about the swing it ends.
RESULT_KEYS = ("result", "reason", "result_reason")


def dump_seconds_from_config(path: Path) -> float | None:
    """How long one capture takes to arrive with this profile, or None if unclear.

    The transfer is the whole wait, so the kiosk's countdown starts from the
    profile instead of from a guess: chirps x RX x saved bins x bytes per sample,
    at the firmware's fixed UART rate.
    """
    chirps = None
    bytes_per_sample = 4
    saved_bins = None
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        parts = line.split()
        if not parts or parts[0].startswith("%"):
            continue
        try:
            if parts[0] == "frameCfg":
                chirps = (int(parts[2]) - int(parts[1]) + 1) * int(parts[3])
            elif parts[0] == "captureFormat":
                bytes_per_sample = 2 if parts[1] == "iq8" else 4
            elif parts[0] == "phaseCaptureCfg":
                values = [int(value) for value in parts[1:12]]
                saved_bins = values[1] * values[2] + values[4] * values[5] + values[7] * values[9]
        except (IndexError, ValueError):
            return None
    if not chirps or not saved_bins:
        return None
    nbytes = chirps * RADAR_RX_CHANNELS * saved_bins * bytes_per_sample
    return nbytes * UART_BITS_PER_BYTE / UART_BAUD


class KioskStatus(threading.Thread):
    """Tells the kiosk when the radars can take a swing and when they are busy.

    Posts happen on this thread so the trigger path never waits on HTTP, and the
    current state is repeated as a heartbeat: the kiosk drops back to "offline"
    when the heartbeats stop, so it never shows Ready for a dead recorder.

    Ready comes as soon as everything can take the next swing (``rearmed``):
    the camera's trigger is out of its cooldown, the TI's readout is over and
    the OPS243 has re-armed. It is marked ``pending`` while the last swing's
    analysis goes on; the result follows with a second Ready (``ready(result)``).
    A result whose Ready would cut into the next swing's readout is held and
    goes out with the next swing's result instead.

    The camera and the TI are always waited for. The OPS243 is waited for up
    to REARM_WAIT_S: past that, Ready goes out saying the speed radar is not
    ready (``speed_radar_ready`` false), and a plain Ready follows once it is.
    """

    # The default profile's 7.0 s dump plus the re-arm, for when the profile's
    # own size cannot be read; the first real dump corrects it either way.
    DEFAULT_EXPECTED_S = 7.5
    # How many re-arm times the countdown's allowance is the median of.
    AFTER_KEEP = 5

    def __init__(
        self,
        url: str,
        *,
        dump_s: float | None = None,
        heartbeat_s: float = 10.0,
        opener=urllib.request.urlopen,
        clock: Callable[[], float] = time.time,
    ):
        super().__init__(name="kiosk-status", daemon=True)
        self.url = url
        self.heartbeat_s = heartbeat_s
        self.opener = opener
        self.clock = clock
        self.expected_s = self.DEFAULT_EXPECTED_S if dump_s is None else dump_s + AFTER_READOUT_S
        self.stop_event = threading.Event()
        # Whether the OPS243 answers (``OPS243ClubSpeed.enabled``), asked on every
        # report; None on a rig without one.
        self.speed_radar_ok: Callable[[], bool] | None = None
        # A setup problem the radar found on its own (``NetWatch.notice``), or
        # None; asked on every report.
        self.radar_notice: Callable[[], str | None] | None = None
        # The TI's start state (supervisor.TI_OK / TI_RESTARTING / TI_NEEDS_RESET),
        # asked on every report; None when the TI is not supervised.
        self.ti_radar_state: Callable[[], str | None] | None = None
        self._ti_sent: str | None = None
        # Asked for by ``refresh``. A flag, not a queued report: a queued one would
        # make a Ready being settled look superseded, and drop it.
        self._refresh_due = threading.Event()
        # Whether the TI is reading out a dump now (``ReadoutQueue.capture_busy``).
        self.radar_busy: Callable[[], bool] | None = None
        # Whether the OPS243 would take a trigger now (``OPS243ClubSpeed.armed``).
        self.speed_radar_armed: Callable[[], bool] | None = None
        # Whether the camera trigger is out of its cooldown (``TriggerWorker.camera_armed``).
        self.camera_armed: Callable[[], bool] | None = None
        # A Ready went out before the OPS243 re-armed; cleared once it has.
        self._ops_arming = False
        self._reports: queue.Queue[dict] = queue.Queue()
        self._state: str | None = None
        self._lock = threading.Lock()
        self._held: dict | None = None
        self._recent_after_s: deque[float] = deque(maxlen=self.AFTER_KEEP)

    def _reading_out(self) -> bool:
        busy = self.radar_busy
        try:
            return bool(busy()) if busy is not None else False
        except Exception:  # pylint: disable=broad-exception-caught
            return False

    def _camera_ready(self) -> bool:
        armed = self.camera_armed
        try:
            return True if armed is None else bool(armed())
        except Exception:  # pylint: disable=broad-exception-caught
            return True

    def _speed_radar_ready(self) -> bool:
        armed, ok = self.speed_radar_armed, self.speed_radar_ok
        try:
            if ok is not None and not ok():
                return True  # an OPS that does not answer is not waited for
            return True if armed is None else bool(armed())
        except Exception:  # pylint: disable=broad-exception-caught
            return True

    def ready(self, result: str | None = None, reason: str | None = None) -> None:
        """The last swing's wait is over; ``result`` says how it ended.

        Sent once the speed radar has re-armed too. While the TI is already
        reading out a newer swing the screen stays on that wait, and the
        result goes out with the next Ready (a missed swing is never dropped).

        ``reason`` says why there was no shot: a ``measure_reasons`` code goes
        out as ``result_reason``, any other text (a missed swing's, for the
        session log) as ``reason``. A miss always carries its code too.
        """
        report = {"state": "ready", "result": result}
        if result not in (None, "shot"):
            if reason in measure_reasons.STATUS_REASONS:
                report["result_reason"] = reason
            elif reason is not None:
                report["reason"] = reason
            if result == "missed":
                report.setdefault("result_reason", measure_reasons.MISSED_CODE)
        self._reports.put(report)

    def rearmed(self, completed_timestamp: float | None = None, *, pending: bool = False) -> None:
        """The TI's readout is over: Ready once the camera and the speed radar
        can take a swing too.

        ``completed_timestamp`` (the end of the readout) times the re-arm for
        the next countdown, and marks the Ready as ``pending``: the swing's
        result is still coming. ``pending`` alone says so for a swing the TI
        does not read out (``radar_trigger``), which times nothing."""
        report = {"state": "ready", "result": None, "_completed": completed_timestamp}
        if pending or completed_timestamp is not None:
            report["pending"] = True
        self._reports.put(report)

    def _merge_held(self, report: dict) -> dict:
        """``report`` with the held result, keeping the one that matters more (caller locks).

        ``_shot_first`` marks a miss that came after a held shot: the shot is
        told first, or the screen takes the miss for that shot's own and drops it."""
        held, self._held = self._held, None
        if held is None:
            return report
        if report.get("result") != "shot" and (
            held.get("result") == "shot" or held.get("_shot_first")
        ):
            report = {**report, "_shot_first": True}
        if RESULT_RANK.get(held.get("result"), 0) > RESULT_RANK.get(report.get("result"), 0):
            # Each result keeps its own reasons (None is not sent).
            return {**report, **{key: held.get(key) for key in RESULT_KEYS}}
        return report

    def measuring(self) -> None:
        """A swing froze the radar; the dump is on its way."""
        self._reports.put({"state": "measuring", "expected_s": round(self.expected_s, 1)})

    def offline(self) -> None:
        """The recorder is stopping."""
        self._reports.put({"state": "offline"})

    def no_radar(self) -> None:
        """The recorder runs but the TI radar does not answer: it needs its RESET."""
        self._reports.put({"state": "no_radar"})

    def refresh(self) -> None:
        """Send the current state again now, e.g. when the TI's state changed.

        Says nothing about a swing: a held result, or a Ready still waiting
        for the radars, goes out in its own time."""
        self._refresh_due.set()

    def after_readout_s(self) -> float:
        """What the countdown allows after the readout: the median of the last
        few re-arms, or AFTER_READOUT_S before the first one."""
        with self._lock:
            recent = list(self._recent_after_s)
        return statistics.median(recent) if recent else AFTER_READOUT_S

    def learn_wait(self, dump_s: float, after_s: float | None = None) -> None:
        """Set the next countdown from the last dump's real duration plus the
        time from the end of the readout to Ready (``after_readout_s``)."""
        if 0.5 <= dump_s <= 30.0:
            self.expected_s = dump_s + (self.after_readout_s() if after_s is None else after_s)

    def post(self, report: dict) -> bool:
        """Send one report; False when the kiosk did not take it.

        Every report carries the radars' state now, so any one answers a ``refresh``."""
        self._refresh_due.clear()
        if self.speed_radar_ok is not None:
            report = {**report, "speed_radar_ok": bool(self.speed_radar_ok())}
        if self.radar_notice is not None:
            report = {**report, "radar_notice": self.radar_notice()}
        if self.ti_radar_state is not None and report.get("state") != "offline":
            self._ti_sent = self.ti_radar_state()
            report = {**report, "ti_radar": self._ti_sent}
        if self.speed_radar_armed is not None and report.get("state") == "ready":
            report = {**report, "speed_radar_ready": not self._ops_arming}
        body = {k: v for k, v in report.items() if v is not None and not k.startswith("_")}
        request = urllib.request.Request(
            self.url,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self.opener(request, timeout=2.0) as response:
                response.read()
        except (urllib.error.URLError, OSError):
            return False
        return True

    def _settle_ready(self, report: dict) -> dict | None:
        """The Ready to send once the camera, the TI and the speed radar can
        take a swing; None when a newer report (a new swing's wait, the result
        that follows) makes it moot. A result that is not sent is held for the
        next result."""
        # The speed radar's grace runs from when the camera is ready: a swing the TI
        # does not read out is settled from its trigger on, not from a readout's end.
        ops_deadline = time.monotonic() + REARM_WAIT_S
        moot = False
        while True:
            now = time.monotonic()
            if not self._camera_ready():
                ops_deadline = now + REARM_WAIT_S
            elif self._speed_radar_ready() or now >= ops_deadline:
                break
            if not self._reports.empty() or self.stop_event.wait(0.02):
                moot = True
                break
        # Asked outside the lock: the TI monitor holds its own lock when it
        # calls ``rearmed``, so the two locks are never taken in turn here.
        moot = moot or self._reading_out()
        with self._lock:
            if report.get("result") is not None:
                report = self._merge_held(report)
            if moot:
                if report.get("result") is not None:
                    self._held = report
                return None
        # Past the cap with the OPS243 still re-arming: the screen says so.
        self._ops_arming = not self._speed_radar_ready()
        completed = report.get("_completed")
        if completed is not None:
            after_s = self.clock() - completed
            if 0.0 <= after_s <= REARM_WAIT_S + 3.0:
                with self._lock:
                    self._recent_after_s.append(after_s)
        return report

    def _check_ops_armed(self) -> None:
        """After a Ready that said the speed radar was not ready: say when it is."""
        if not self._ops_arming or not self._speed_radar_ready():
            return
        self._ops_arming = False
        if self._state == "ready":
            self.post({"state": "ready"})

    def run(self) -> None:
        last_post = time.monotonic()
        while not self.stop_event.is_set():
            try:
                # A short wait, so close() is noticed without waiting out a heartbeat.
                wait_s = 0.05 if self._ops_arming else 0.25
                report = self._reports.get(timeout=min(self.heartbeat_s, wait_s))
            except queue.Empty:
                self._check_ops_armed()
                if self._state is None:
                    continue
                # A TI state change goes out within a quarter second, even one no
                # callback announced (the monitor finding a RESET mid-session).
                refresh = self._refresh_due.is_set() or (
                    self.ti_radar_state is not None and self.ti_radar_state() != self._ti_sent
                )
                if not refresh and time.monotonic() - last_post < self.heartbeat_s:
                    continue
                report = {"state": self._state, "_heartbeat": True}
            if report["state"] == "ready" and not report.get("_heartbeat"):
                report = self._settle_ready(report)
                if report is None:
                    continue
            if self._refresh_due.is_set() and self._state and not report.get("_heartbeat"):
                self.post({"state": self._state})  # what was asked for, before moving on
            self._state = report["state"]
            if report.get("_shot_first"):
                self.post({"state": "ready", "result": "shot"})
            self.post(report)
            last_post = time.monotonic()

    def close(self) -> None:
        """Say goodbye and stop; anything still queued is sent first."""
        self.offline()
        deadline = time.monotonic() + 3.0
        while not self._reports.empty() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.stop_event.set()
        if self.is_alive():
            self.join(timeout=3.0)


def _ti_ball_mph(measurement) -> float | None:
    """The TI's ball speed at any quality, None when it found no ball."""
    if measurement is None or not getattr(measurement, "ball_found", False):
        return None
    return getattr(measurement, "ball_speed_corrected_mph", None) or getattr(
        measurement, "ball_speed_mph", None
    )


# An OPS speed read at a low rate (10 ksps: everything over ~70 mph folds to a
# slower speed) stands only when the camera's own timing of the ball
# (``camera_speed_check``) is within this fraction of it. A follow test cannot
# tell: on 2026-12-23's 53 strikes at 75+ mph the camera "followed" the ball at
# some wrong speed of 17-65 mph in 29. Camera vs OPS at 30 ksps, 9 sessions, 21
# balls where the OPS line is not known wrong: -18..+18 % in 20, +33 % in one
# (Dec 19 16:54 #83, 41.8 vs 31.4); the folded chip 2026-12-23 #85: 32.7 vs 33.2.
FOLDED_SPEED_TOLERANCE = 0.2


def completed_monotonic(capture, *, fallback: float | None) -> float | None:
    """When a capture's readout ended, on the monotonic clock.

    From its trigger's monotonic time plus the readout's length (the two wall
    stamps are carried from one reading, so their difference is never a clock
    step); ``fallback`` when the capture has no monotonic time.
    """
    mono = getattr(capture, "trigger_monotonic", None)
    trigger = getattr(capture, "trigger_timestamp", None)
    completed = getattr(capture, "completed_timestamp", None)
    if mono is None or trigger is None or completed is None:
        return fallback
    return float(mono) + max(0.0, float(completed) - float(trigger))


def swing_age_s(capture, *, clock: Callable[[], float] = time.monotonic) -> float | None:
    """Seconds since this swing's trigger, or None if unknown or implausible.

    The kiosk files the shot under the club and player in play at the strike,
    and dates it there on its own clock. Read on the monotonic clock, so a
    wall-clock step between the trigger and the post changes nothing; a capture
    without that stamp goes by its wall time.
    """
    mono = getattr(capture, "trigger_monotonic", None)
    age = time.time() - capture.trigger_timestamp if mono is None else clock() - float(mono)
    return round(age, 3) if 0 <= age <= MAX_SWING_AGE_S else None


def trigger_mono(capture) -> float:
    """The uptime at this swing's trigger, read from its wall time when not stamped."""
    mono = getattr(capture, "trigger_monotonic", None)
    return mono_at(capture.trigger_timestamp) if mono is None else round(float(mono), 3)


def mark_clock_busy(write=None, *, clock: Callable[[], float] = time.monotonic) -> None:
    """Tell the set-clock wrapper a swing has started, at the trigger edge itself.

    The kiosk writes the same file when the recorder's "measuring" report
    reaches it, a few ms later through a queue; writing it here first closes
    that window. Best effort, and never raises into the trigger path.
    """
    from openflight import clock_sync  # pylint: disable=import-outside-toplevel

    try:
        (write or clock_sync.write_busy_until)(clock() + clock_sync.IDLE_AFTER_S)
    except Exception:  # pylint: disable=broad-exception-caught
        pass


class RadarWorker(threading.Thread):
    """Analyze each TI dump with the radar-only pipeline as it arrives."""

    class Stages:
        """Where one swing's time went, from the end of its readout on.

        Laps are back to back, so the stages add up to the whole wait.
        """

        def __init__(self, capture):
            self._mark = time.monotonic()
            # The readout ended when the capture completed; the time it then
            # sat queued (a previous swing still being logged) is waited too.
            # (on the monotonic clock when the capture has its trigger's, so a
            # wall-clock step meanwhile is never counted as waiting)
            completed = completed_monotonic(capture, fallback=None)
            if completed is not None:
                queued_s = max(0.0, self._mark - completed)
            else:
                stamp = getattr(capture, "completed_timestamp", None)
                queued_s = 0.0 if stamp is None else max(0.0, time.time() - stamp)
            self.seconds: dict[str, float] = {"queued": queued_s}

        def lap(self, name: str) -> float:
            """Charge the time since the last lap to ``name``; returns that time."""
            now = time.monotonic()
            spent = now - self._mark
            self._mark = now
            self.seconds[name] = self.seconds.get(name, 0.0) + spent
            return spent

        def total(self) -> float:
            """Seconds from the end of the readout to the last lap."""
            return sum(self.seconds.values())

        def rounded(self) -> dict[str, float]:
            """The stages for the swing's record."""
            return {name: round(seconds, 3) for name, seconds in self.seconds.items()}

    def __init__(
        self,
        monitor,
        calibration,
        *,
        args: argparse.Namespace,
        outdir: Path,
        ball_sizes: BallSizes | None = None,
        case_pitch: CasePitch | None = None,
        kiosk_status: KioskStatus | None = None,
        camera_launch: CameraLaunchReader | None = None,
        ops_club_speed=None,
    ):
        super().__init__(name="radar-results", daemon=True)
        from openflight.iwr6843.monitor import (  # pylint: disable=import-outside-toplevel
            tx_order_from_config,
        )

        self.monitor = monitor
        self.calibration = calibration
        self.args = args
        self.ball_sizes = ball_sizes
        self.case_pitch = case_pitch
        self.kiosk_status = kiosk_status
        self.camera_launch = camera_launch
        self.ops_club_speed = ops_club_speed
        self.tx_order = tx_order_from_config(args.iwr6843_config)
        self.results_path = outdir / "radar.jsonl"
        self.stop_event = threading.Event()
        from openflight.iwr6843.net_limit import NetWatch  # pylint: disable=import-outside-toplevel

        # Whether Setup's Net cuts the TI ball line (a wrong Net must never
        # switch the radar off quietly); its notice goes to the log and kiosk.
        self.net_watch = NetWatch()
        self.net_notice: str | None = None
        if kiosk_status is not None:
            kiosk_status.radar_notice = lambda: self.net_notice

    def watch_net(self, capture, measurement, net_m, record: dict) -> None:
        """Feed one swing to the NetWatch; print its notice when it changes."""
        from openflight.iwr6843 import net_limit  # pylint: disable=import-outside-toplevel

        watch = getattr(self, "net_watch", None)
        if watch is None:
            return
        limit = getattr(measurement, "net_limit", None)
        if limit is not None and limit.net_range_m is None and net_m is not None:
            # the session already stopped using this Net
            limit.net_range_m = net_m
            limit.status = net_limit.STATUS_SESSION_IGNORED
        if limit is not None:
            # ignored swings count too: their whole-window line end says
            # whether balls still fly past the Net, so a right Net comes back
            watch.observe(limit, credible_ball(measurement))
        notice = watch.notice()
        if notice != getattr(self, "net_notice", None):
            self.net_notice = notice
            if notice is not None:
                print(f"RADAR #{capture.sequence}: {notice}")
        if notice is not None:
            record["net_notice"] = notice

    # What RadarWatchdog reads: the swing being measured and since when
    # (monotonic), how many swings were read, and why the thread ended.
    busy_since: float | None = None
    busy_sequence: int | None = None
    handled = 0
    failure: str | None = None

    def run(self) -> None:
        try:
            while not self.stop_event.is_set():
                try:
                    capture = self.monitor.capture_for_shot(None, timeout_s=0.5)
                except Exception:  # pylint: disable=broad-exception-caught
                    # The swings wait in the monitor's queue; try again shortly.
                    print("RADAR: reading the next swing failed, trying again")
                    traceback.print_exc()
                    self.stop_event.wait(0.5)
                    continue
                if capture is None:
                    continue
                self.busy_sequence = capture.sequence
                self.busy_since = time.monotonic()
                try:
                    self.handle(capture)
                except Exception:  # pylint: disable=broad-exception-caught
                    # One swing lost; this thread must live, or every later one is too.
                    print(f"RADAR #{capture.sequence}: this swing failed, on to the next")
                    traceback.print_exc()
                finally:
                    self.busy_since = self.busy_sequence = None
                    self.handled += 1
        except BaseException as error:
            # Whatever ended the thread, the watchdog says it on the screen.
            self.failure = repr(error)
            raise

    def decode(self, raw: bytes):
        """The capture decoded once, shared by the ball track and the launch analysis.

        Both used to decode it, filter it and search it for the ball on their
        own: the same answer twice, and the larger half of each swing's wait.
        None when it does not decode; the analysis then runs unshared and
        reports the problem itself.
        """
        from openflight.iwr6843.lcmf import (  # pylint: disable=import-outside-toplevel
            prepare_lcmf_capture,
        )

        try:
            return prepare_lcmf_capture(raw)
        except Exception:  # pylint: disable=broad-exception-caught
            return None

    def camera_saw_no_ball(self, capture, *, sleep=time.sleep, clock=time.monotonic) -> bool:
        """True when this swing's clip shows the resting ball never left.

        The radar finds ball-like tracks in captures with no strike: on
        2026-11-13 it read 90 mph while a new ball was being raked into place,
        and 104 mph while the camera was being handled. The clip settles it.
        With no clip (camera off, or later than the wait), nothing is held here;
        a shot with no clip check in time goes up unsure (``unsure_without_clip_check``).
        When the clip check could not tell ("unknown": no resting ball seen, or
        its spot went dark some other way), the older rule holds: the departure
        search saw no ball-shaped change leave (``StrikeCheck.found``).
        """
        verdict = self.camera_verdict(capture, sleep=sleep, clock=clock)
        if verdict is not None:
            return verdict is False
        if self.clip_check_verdict(capture) != "unknown":
            return False
        check = getattr(self.ball_sizes.clip_near(capture.trigger_timestamp), "check", None)
        return not (check or {}).get("found")

    def camera_verdict(self, capture, *, sleep=time.sleep, clock=time.monotonic) -> bool | None:
        """Whether this swing's clip saw the ball leave; None with no clip or no check,
        and at once when the check is in and could not tell ("unknown")."""
        if self.ball_sizes is None or getattr(self.args, "no_camera_confirm", False):
            return None
        deadline = clock() + CAMERA_CONFIRM_WAIT_S
        while True:
            left = self.ball_sizes.left_near(capture.trigger_timestamp)
            if left is not None or self.clip_check_verdict(capture) == "unknown":
                return left
            if clock() >= deadline:
                if not self.clip_check_answered(capture):
                    self._note_late_clip_check(capture)
                return left
            sleep(0.05)

    def clip_check_answered(self, capture) -> bool:
        """Whether this swing's clip is in with its check (or, for a clip from
        before the check, its ball measured): the camera loop has answered."""
        if self.ball_sizes.left_near(capture.trigger_timestamp) is not None:
            return True
        return self.clip_check_verdict(capture) is not None

    def _note_late_clip_check(self, capture) -> None:
        """Remember that this swing's clip check had not answered within
        CAMERA_CONFIRM_WAIT_S (``unsure_without_clip_check``)."""
        late = self.__dict__.setdefault("_late_clip_checks", {})
        late[capture.trigger_timestamp] = True
        while len(late) > 64:
            late.pop(next(iter(late)))

    def unsure_without_clip_check(self, capture, payload: dict | None, record: dict) -> dict | None:
        """A shot goes up unsure when the clip check gave no answer in time.

        The clip check is what tells a strike from a radar line with no ball
        leaving (2026-12-19 16:54 #110: the TI read 92.8 mph off a ball that
        stayed; 15:28 #10: the OPS read 29.6 with hands at the lens). Live it
        runs while the TI reads out, so it is nearly always in; when it is
        late past CAMERA_CONFIRM_WAIT_S, or fails before it records anything,
        nothing confirmed the strike, and the shot is kept as unsure (in the
        history, never sent to a simulator), its speed unchanged. A check that
        comes in late and says the ball stayed counts as no answer: it held
        nothing back in time. A late check that saw the ball leave, or could
        not tell, goes on as any other (``unsure_unless_seen``). Without a
        camera, or with --no-camera-confirm, nothing changes.
        """
        late = self.__dict__.get("_late_clip_checks", {}).pop(capture.trigger_timestamp, False)
        if payload is None or payload.get("ball_speed_source") == "unsure":
            return payload
        if self.ball_sizes is None or getattr(self.args, "no_camera_confirm", False):
            return payload
        if not late and not self.clip_check_answered(capture):
            self.camera_verdict(capture)  # its last chance, at most CAMERA_CONFIRM_WAIT_S
        if self.clip_check_answered(capture) and not (
            late and self.clip_check_verdict(capture) == "stayed"
        ):
            return payload
        record["unsure_hit"] = {
            "ball_speed_mph": payload.get("ball_speed_mph"),
            "basis": "the clip check gave no answer in time",
            "code": "unsure_strike_unclear",
        }
        print(f"RADAR #{capture.sequence}: shot kept as unsure, the clip check gave no answer")
        return {**payload, "ball_speed_source": "unsure"}

    def camera_followed(
        self, capture, speed_mph: float | None, record: dict, **rig
    ) -> CameraLaunch | None:
        """The camera's flight fit at ``speed_mph`` when it is proof of a strike.

        The clip check (``camera_verdict``) wants a clean resting ball and lost
        nine real hits on the dark mat of 2026-12-19. Following the ball itself
        is stronger: gone from its spot, upward, and seen in most frames of its
        flight. The 80 triggers of that round with no strike in them had at
        most half of those frames, or a flight into the ground.
        """
        follow = getattr(getattr(self, "camera_launch", None), "follow_ball", None)
        if follow is None or speed_mph is None or not 0 < speed_mph < 250:
            return None
        camera = follow(capture, speed_mph, record, **rig)
        if camera is None or not camera.accepted or camera.vla_deg is None:
            return None
        if camera.method == "rising":  # gives a known hit its direction; proves no strike
            return None
        if camera.vla_deg < 0 or camera.hits < FOLLOWED_MIN_HITS:
            return None
        if camera.hits < FOLLOWED_MIN_SHARE * camera.moving_frames:
            return None
        return camera

    def camera_timing(self, capture, record: dict, **rig) -> CameraLaunch | None:
        """The camera's own timing of this swing's ball when it read one (once
        per swing); None when it did not."""
        cached = getattr(self, "_camera_timing", None)
        if cached is not None and cached[0] is capture:
            return cached[1]
        time_ball = getattr(getattr(self, "camera_launch", None), "time_ball", None)
        camera = None if time_ball is None else time_ball(capture, record, **rig)
        if camera is not None and (not camera.accepted or camera.camera_speed_mph is None):
            camera = None
        self._camera_timing = (capture, camera)
        return camera

    def folded_speed_stands(self, capture, speed_mph, record: dict, **rig) -> bool:
        """Whether an OPS speed read at a low rate is the ball's: the camera timed
        the ball within FOLDED_SPEED_TOLERANCE of it."""
        if speed_mph is None or speed_mph <= 0:
            return False
        camera = self.camera_timing(capture, record, **rig)
        return (
            camera is not None
            and abs(camera.camera_speed_mph - speed_mph) <= FOLDED_SPEED_TOLERANCE * speed_mph
        )

    def ops_speed_counts(self, capture, speed_mph, record: dict, **rig) -> bool:
        """Whether the OPS's speed for this swing can be used: always at the full
        rate; read at a low rate, only when the camera timed the ball at it."""
        near = getattr(getattr(self, "ops_club_speed", None), "near", None)
        heard = near(capture.trigger_timestamp) if near is not None else None
        if getattr(heard, "folds_above_mph", None) is None:
            return True
        return self.folded_speed_stands(capture, speed_mph, record, **rig)

    def unsure_hit(
        self, capture, measurement, club: str | None, record: dict, **rig
    ) -> dict | None:
        """A hit the camera saw whose speed no check confirmed; None when it was no hit.

        Nothing else kept it, so it used to vanish (12 hits on 2026-12-19, five
        of them after the speed radar stopped answering). It goes up with the
        best speed there is, marked "unsure": kept in the history, never sent
        to a simulator. The camera must have followed the ball at one of the
        radars' speeds. Only when the speed radar has no say on the swing (it is off)
        is its clip check enough, with a long TI track: with the
        radar's word that nothing swung, that is a waggle at address.
        Never when the clip check saw the resting ball stay on its spot.
        A speed radar read at a low rate (``folded_evidence``) counts first only
        when the camera's timing agrees with it, and last otherwise, after the TI.
        """
        if self.spot_stayed(capture):
            return None
        ops = getattr(self, "ops_club_speed", None)
        near = getattr(ops, "near", None)
        heard = near(capture.trigger_timestamp) if near is not None else None
        ops_ball = getattr(heard, "ball_speed_mph", None)
        folded = getattr(heard, "folds_above_mph", None) is not None
        track = getattr(measurement, "track", None)
        ti_ball = ball_speed(measurement) if track is not None and measurement.ball_found else None
        speed, basis = None, None
        candidates = [(ops_ball, "speed radar"), (ti_ball, "TI radar")]
        if folded:
            if ops_ball is not None and self.folded_speed_stands(capture, ops_ball, record, **rig):
                speed, basis = ops_ball, "the speed radar's at a low rate, the camera timed it"
            candidates = [(ti_ball, "TI radar"), (ops_ball, "speed radar's at a low rate")]
        for candidate, name in candidates if speed is None else ():
            if candidate is None or candidate < UNSURE_MIN_MPH:
                continue
            if self.camera_followed(capture, candidate, record, **rig) is not None:
                speed, basis = candidate, f"the {name}'s, the camera followed the ball"
                break
        if (
            speed is None
            and heard is None
            and getattr(ops, "enabled", True) is False
            and ti_ball is not None
            and track.n_inliers >= UNSURE_MIN_TRACK_POINTS
            and self.camera_verdict(capture) is True
        ):
            speed, basis = ti_ball, "the TI radar's, the camera saw the ball leave"
        if speed is None:
            return None
        speed = round(speed, 1)
        record["unsure_hit"] = {
            "ball_speed_mph": speed,
            "basis": basis,
            "code": "unsure_speed_unconfirmed",
        }
        print(f"RADAR #{capture.sequence}: hit kept, speed unsure: {speed:.1f} mph ({basis})")
        payload = {"ball_speed_mph": speed, "ball_speed_source": "unsure"}
        camera_launch = getattr(self, "camera_launch", None)
        if camera_launch is None:
            return payload
        return camera_launch.apply(
            capture,
            measurement,
            None,
            payload,
            rig.get("geometry"),
            record,
            case_pitch_deg=rig.get("case_pitch_deg"),
            case_roll_deg=rig.get("case_roll_deg"),
            speed_mph=speed,
        )

    def keep_short_track(self, capture, measurement) -> bool:
        """Keep a clean radar track that was cut short, when the camera saw the ball leave.

        A soft swing (a punch, or the 20% 5-iron swings of 2026-11-15 at 61 and
        77 mph) reaches the radar's ball gates later than a full one, so the
        dump holds only 13-14 ms of its flight and the radar's 15 ms floor
        rejects it, though its 39 points sat on a clean line. Such shots are
        real and must reach the screen. With the camera's word that the ball
        left, a short track is kept as low quality; a ragged or thin one is
        still refused, and nothing changes without a clip that saw the ball go.
        """
        from openflight.iwr6843.shot import (  # pylint: disable=import-outside-toplevel
            REJECT_MIN_INLIERS,
            REJECT_RMS_BINS,
        )

        track = measurement.track
        if measurement.quality != "reject" or not measurement.ball_found or track is None:
            return False
        if track.low_confidence or track.rms_bins >= REJECT_RMS_BINS:
            return False
        if track.n_inliers < REJECT_MIN_INLIERS:
            return False
        if track.t_last - track.t_first < SHORT_TRACK_MIN_SPAN_S:
            return False
        if self.camera_verdict(capture) is not True:
            return False
        measurement.quality = "low"
        return True

    def keep_confirmed_track(
        self, capture, measurement, club: str | None, record: dict | None = None, **rig
    ) -> bool:
        """Post a weak but clean radar track when the OPS243 read the same ball and the camera saw it go.

        2026-11-29 13:41:32: a thin 5-wood strike gave a clean but short track
        (62 points, rms 0.25, low confidence) at 63.0 mph; the OPS243 read the
        ball at 66.7 mph and the camera saw it leave, yet nothing was shown. A
        ragged or thin track is still refused, and so is any the camera saw no
        strike in (a practice swing: both radars read ~60 mph off the club).
        The camera's word is its clip check or, failing that, its having
        followed the ball at this speed (``camera_followed``).
        """
        from openflight.iwr6843.shot import (  # pylint: disable=import-outside-toplevel
            THIN_TRACK_MIN_INLIERS,
        )
        from openflight.iwr6843.tracking import (  # pylint: disable=import-outside-toplevel
            BALL_LINE_MAX_RMS_BINS,
        )

        ops = getattr(self, "ops_club_speed", None)
        track = measurement.track
        if ops is None or not measurement.ball_found or track is None:
            return False
        if credible_ball(measurement):
            return False
        # As clean as the tracker asks of any ball line: a ragged one can be a stray.
        if track.rms_bins >= BALL_LINE_MAX_RMS_BINS or track.n_inliers < THIN_TRACK_MIN_INLIERS:
            return False
        ti_ball = ball_speed(measurement)
        if self.camera_verdict(capture) is not True and (
            self.camera_followed(capture, ti_ball, {} if record is None else record, **rig) is None
        ):
            return False
        try:
            verdict = ops.verdict_for(
                capture.trigger_timestamp, ti_ball, club=club, wait_s=OPS_RESULT_WAIT_S
            )
        except Exception:  # pylint: disable=broad-exception-caught
            return False
        ops_ball = getattr(verdict, "ops_ball_mph", None)
        if ops_ball is None or abs(ops_ball - ti_ball) > ball_tolerance_mph(ti_ball):
            return False
        folds = (getattr(verdict, "capture", None) or {}).get("folds_above_mph")
        if folds is not None and not self.folded_speed_stands(
            capture, ops_ball, {} if record is None else record, **rig
        ):
            # At 10 ksps a fast ball folds to a slow reading that can match a false
            # slow TI track: real 116-163 mph shots, thinned to 10 ksps, "agreed"
            # with a 60 mph TI line. Only the camera's own timing confirms it.
            return False
        measurement.quality = "low"
        measurement.confirmed_by = "speed radar and camera"
        return True

    def club_for(self, capture) -> str | None:
        """The kiosk's club when this swing was made, if it can be read, else --club."""
        if self.args.club_from:
            club = kiosk_club(self.args.club_from, swing_age_s(capture))
            if club is not None:
                return club
        return self.args.club

    def read_case_tilt(self) -> tuple[float | None, float | None]:
        """The case's (pitch, roll) now; the camera's follow them. (None, None) without one."""
        return (None, None) if self.case_pitch is None else self.case_pitch.read_tilt()

    def swing_geometry(self, capture, pitch_deg: float | None = None) -> dict | None:
        """Tell the kiosk what the camera and tilt sensor saw; get this swing's setup."""
        if not self.args.rig_setup_url:
            return None
        diameter_px = (
            None if self.ball_sizes is None else self.ball_sizes.near(capture.trigger_timestamp)
        )
        return rig_geometry(self.args.rig_setup_url, diameter_px=diameter_px, pitch_deg=pitch_deg)

    def calibration_for(self, geometry: dict | None):
        """The calibration for one swing; flags apply when the kiosk has no answer."""
        if geometry is None:
            return self.calibration
        from openflight.iwr6843.calibration_session import (  # pylint: disable=import-outside-toplevel
            clone_calibration,
        )

        return clone_calibration(
            self.calibration,
            tee_range_m=geometry.get("tee_range_m"),
            tilt_deg=math.degrees(self.calibration.tilt_rad) + geometry.get("tilt_offset_deg", 0.0),
            radar_height_m=geometry.get("radar_height_m"),
            ball_height_m=geometry.get("ball_height_m"),
        )

    def measure_launch(
        self,
        capture,
        measurement,
        *,
        club,
        calibration,
        net_m,
        horizontal_zero_rad=None,
        prepared=None,
    ):
        """LCMF-v1, the live kiosk's launch method, fed the radar's own ball speed.

        The live path feeds it the OPS243's radial speed; the range walk's
        radial speed stands in. None without a tee range or a credible ball.
        ``horizontal_zero_rad`` is the rig's straight line for the configured
        horizontal method. ``prepared`` is the capture as ``decode`` gave it,
        so the ball track found for the speed is not searched for again.
        """
        if calibration.tee_range_m is None or not credible_ball(measurement):
            return None
        from openflight.iwr6843.lcmf import (  # pylint: disable=import-outside-toplevel
            estimate_lcmf_v1,
        )

        try:
            return estimate_lcmf_v1(
                capture.raw,
                calibration,
                ball_speed_mph=measurement.ball_speed_mph,
                club=club,
                net_range_m=net_m,
                tx_order=self.tx_order,
                horizontal_method=self.args.horizontal_method,
                horizontal_phase_reference_rad=horizontal_zero_rad,
                horizontal_coherence_min=getattr(self.args, "horizontal_coherence_min", 0.90),
                **({} if prepared is None else {"prepared": prepared}),
            )
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"RADAR #{capture.sequence}: launch analysis failed: {error}")
            return None

    def overrule_unseen_ti_ball(self, capture, payload, record: dict):
        """The OPS's ball in place of a TI ball the OPS never saw (``unseen_ti_ball``).

        Dec 11 17:33: sand wedge chips went up at 75 and 96 mph from the TI while
        the OPS read 40 and 44 mph and nothing faster than 57. The TI's angles
        came from that same wrong track, so they go too; the camera fits its own
        at the OPS's speed. Any failure keeps the TI's shot.
        """
        ops = getattr(self, "ops_club_speed", None)
        if ops is None or payload is None:
            return payload
        ti_ball = payload["ball_speed_mph"]
        try:
            ball = ops.unseen_ti_ball_for(
                capture.trigger_timestamp, ti_ball, wait_s=OPS_RESULT_WAIT_S
            )
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"RADAR #{capture.sequence}: speed radar cross-check failed: {error}")
            return payload
        if ball is None:
            return payload
        print(
            f"RADAR #{capture.sequence}: the speed radar saw nothing near {ti_ball:.1f} mph;"
            f" its own {ball:.1f} mph ball goes up"
        )
        record["ti_ball_overruled"] = {"ti_ball_mph": ti_ball, "ops_ball_mph": round(ball, 2)}
        return {"ball_speed_mph": round(ball, 1), "ball_speed_source": "ops243"}

    def pick_ball_speed(self, capture, measurement, payload, club, record: dict, **rig):
        """The OPS's ball in place of the TI's when the two disagree and only the
        OPS's is a strike, or the TI's low line reads under it (``pick_ball``).

        2026-12-23 #42: a capped TI clutter line (79.4 mph, smash 0.96) went up
        over the OPS's 114.2 (smash 1.38). On a disagreement the TI's angles came
        from the wrong line and go too, as in ``overrule_unseen_ti_ball``; on a
        low line of the same ball only its speed is replaced. Any failure keeps
        the TI's shot, and so does an OPS ball read at a low rate that the camera
        did not time (``ops_speed_counts``).
        """
        ops = getattr(self, "ops_club_speed", None)
        pick_for = getattr(ops, "ball_pick_for", None)
        if pick_for is None or payload is None or "ti_ball_overruled" in record:
            return payload
        ti_ball = payload["ball_speed_mph"]
        limit = getattr(measurement, "net_limit", None)
        capped = bool(
            limit is not None
            and getattr(limit, "status", None) == "net"
            and limit.search_limit_m is not None
            and limit.line_end_m is not None
            and limit.search_limit_m - limit.line_end_m <= TI_CAPPED_M
        )
        try:
            pick = pick_for(
                capture.trigger_timestamp,
                ti_ball,
                club=club,
                ti_quality=getattr(measurement, "quality", None),
                ti_capped=capped,
                wait_s=OPS_RESULT_WAIT_S,
            )
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"RADAR #{capture.sequence}: speed radar ball pick failed: {error}")
            return payload
        if pick is None:
            return payload
        ball = round(pick.ball_mph, 1)
        record["ball_pick"] = pick.to_record()
        if not self.ops_speed_counts(capture, pick.ops_ball_mph, record, **rig):
            record["ball_pick"]["folded"] = True
            print(
                f"RADAR #{capture.sequence}: the speed radar's {ball:.1f} mph ball was read at a"
                f" low rate and the camera did not time it: the TI's {ti_ball:.1f} mph is kept"
            )
            if pick.reason != "unsure":
                return payload
            record["unsure_hit"] = {
                "ball_speed_mph": ti_ball,
                "basis": "the TI radar's; the speed radar read another ball at a low rate",
                "code": "unsure_low_rate",
            }
            return {**payload, "ball_speed_source": "unsure"}
        if pick.reason == "unsure":
            return self.unsettled_ball(capture, payload, ball, pick, record)
        if pick.reason == "low_quality":
            print(
                f"RADAR #{capture.sequence}: the TI's low line read {ti_ball:.1f} mph, under"
                f" the speed radar's {ball:.1f} mph ball; that goes up"
            )
            out = dict(payload)
            out["ball_speed_mph"] = ball
            out["ball_speed_source"] = "ops243"
            return out
        why = (
            f"its ball is no strike off a {pick.club_mph:.1f} mph club (smash {pick.ti_smash:.2f})"
            if pick.reason == "smash"
            else "its line ended at the Net cap"
        )
        print(
            f"RADAR #{capture.sequence}: the TI's {ti_ball:.1f} mph and the speed radar's"
            f" {ball:.1f} mph disagree; {why}: the speed radar's ball goes up"
        )
        record["ti_ball_overruled"] = {
            "ti_ball_mph": ti_ball,
            "ops_ball_mph": round(pick.ops_ball_mph, 2),
            "reason": pick.reason,
        }
        return {"ball_speed_mph": ball, "ball_speed_source": "ops243"}

    def unsettled_ball(self, capture, payload: dict, ops_ball: float, pick, record: dict) -> dict:
        """A hit whose radars disagree with neither ball a strike off the club.

        It can't be settled, so it goes up as unsure: shown, never sent to a
        simulator, and never posted as a measured shot at either number. It is
        shown at the reading the camera followed, else the TI's (with its
        angles). Neither speed is changed.
        """
        ti_ball = payload["ball_speed_mph"]
        speed, basis = ti_ball, "the TI radar's; the radars disagree and neither fits the club"
        if self.camera_followed(capture, ti_ball, record) is None and (
            self.camera_followed(capture, ops_ball, record) is not None
        ):
            speed, basis = ops_ball, "the speed radar's, the camera followed the ball"
            record["ti_ball_overruled"] = {
                "ti_ball_mph": ti_ball,
                "ops_ball_mph": round(pick.ops_ball_mph, 2),
                "reason": "unsure",
            }
        print(
            f"RADAR #{capture.sequence}: the TI's {ti_ball:.1f} mph and the speed radar's"
            f" {ops_ball:.1f} mph disagree, neither a strike off a {pick.club_mph:.1f} mph"
            f" club: hit kept, speed unsure: {speed:.1f} mph"
        )
        record["unsure_hit"] = {
            "ball_speed_mph": speed,
            "basis": basis,
            "code": "unsure_radars_disagree",
        }
        out = dict(payload) if speed == ti_ball else {"ball_speed_mph": speed}
        out["ball_speed_source"] = "unsure"
        return out

    def add_club_speed(self, capture, measurement, payload, club, record: dict):
        """The payload with the OPS243's club speed when its gates pass, else unchanged.

        The OPS dump (1.8 s) is normally in before the TI's; this waits only
        while this swing's own dump is still in flight, and not at all for a
        swing with nothing to post. Whatever happens, the shot goes on.
        """
        ops = getattr(self, "ops_club_speed", None)
        if ops is None:
            return payload
        # the speed the shot carries: the TI's, its correction redone at the
        # camera's angle when the camera saw the launch
        ti_ball = (
            (payload or {}).get("ball_speed_mph", ball_speed(measurement))
            if credible_ball(measurement) and "ti_ball_overruled" not in record
            else None
        )
        try:
            verdict = ops.verdict_for(
                capture.trigger_timestamp,
                ti_ball,
                club=club,
                wait_s=OPS_RESULT_WAIT_S if payload is not None else 0.0,
            )
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"OPS #{capture.sequence}: club speed check failed: {error}")
            record["ops243"] = {"club_speed_mph": None, "reason": f"failed: {error}"}
            return payload
        record["ops243"] = verdict.to_record()
        print(f"OPS #{capture.sequence}: {verdict.line()}")
        return payload if payload is None else verdict.add_to(payload)

    def camera_strike(
        self,
        capture,
        measurement,
        launch,
        club: str | None,
        record: dict,
        *,
        held_payload: dict | None = None,
        geometry: dict | None = None,
        case_pitch_deg: float | None = None,
        case_roll_deg: float | None = None,
    ) -> dict | None:
        """A shot for a strike no radar ball got through; None when it was no strike.

        Garage 2026-11-29 16:51:42: a 6-iron left low and left; the camera saw
        it go and the OPS243 saw the club come through at ~87 mph, but the TI
        read 60 mph at low confidence and the OPS's "ball" was the club's own
        approach, so the swing was dropped. Every strike must reach the screen.
        A strike is the camera seeing the ball leave (its clip check, not the
        flight fit) and the OPS seeing a full swing: either alone also fires on
        a waggle at address (the clip check, 13:28:23) or a practice swing (the
        OPS). The speed is the OPS's ball when it read one faster than the club,
        else the TI's credible ball held back on the camera's fit alone, else
        an estimate (``estimated_ball_mph``), which the kiosk marks as such.
        A chip (2026-12-11) never shows a full swing: the OPS's slow club with
        a faster ball (``SwingEvidence.chip``) stands in for it, at its ball.
        A chip the OPS read nothing of (2026-12-12 10:18:02, under its 15 mph
        floor) is timed by the camera alone (``camera_timed_strike``).
        """
        evidence_for = getattr(getattr(self, "ops_club_speed", None), "evidence_for", None)
        camera_launch = getattr(self, "camera_launch", None)
        camera_timing = getattr(camera_launch, "camera_ball", None)
        if evidence_for is None and camera_timing is None:
            return None
        seen_leaving = self.camera_verdict(capture) is True
        if not seen_leaving and evidence_for is None:
            return None
        evidence = None
        if evidence_for is not None:
            try:
                evidence = evidence_for(capture.trigger_timestamp, wait_s=OPS_RESULT_WAIT_S)
            except Exception as error:  # pylint: disable=broad-exception-caught
                print(f"OPS #{capture.sequence}: swing check failed: {error}")
        if evidence is not None and getattr(evidence, "folds_above_mph", None) is not None:
            evidence = self.folded_evidence(
                capture,
                evidence,
                record,
                ti_mph=_ti_ball_mph(measurement),
                geometry=geometry,
                case_pitch_deg=case_pitch_deg,
                case_roll_deg=case_roll_deg,
            )
        chip = evidence is not None and getattr(evidence, "chip", False)
        short_ball = getattr(evidence, "short_ball_mph", None)
        if self.spot_stayed(capture):
            # The resting ball was still on its spot at the clip's end: the
            # camera's track is not to overrule that. A clip check that could not
            # tell ("unknown") leaves the rescues below their say.
            return None
        if short_ball is not None or (chip and not seen_leaving):
            # Round of 2026-12-19: the clip check missed four chips the OPS had read.
            # The camera following the ball at the OPS's speed is proof too, but not
            # its wide search: that took a 50 deg sideways path no chip flew (Dec 6).
            followed = self.camera_followed(
                capture,
                short_ball if short_ball is not None else evidence.chip_ball_mph,
                record,
                geometry=geometry,
                case_pitch_deg=case_pitch_deg,
                case_roll_deg=case_roll_deg,
            )
            if followed is not None and followed.method in ("slow", "standard"):
                seen_leaving = chip = True
            else:
                short_ball = None
        if not seen_leaving:
            return None
        check: dict = {"swing": None if evidence is None else evidence.to_record()}
        record["camera_strike"] = check
        if evidence is None or not (evidence.full_swing or chip):
            payload = self.camera_timed_strike(
                capture,
                club,
                record,
                check,
                geometry=geometry,
                case_pitch_deg=case_pitch_deg,
                case_roll_deg=case_roll_deg,
            )
            if payload is None and evidence is None and "ops243_folded" in record:
                # the camera saw the ball leave and the OPS saw a swing, at a rate
                # whose speeds no check confirmed: a strike, its speed unsure
                payload = self.unsure_folded_strike(
                    capture,
                    measurement,
                    held_payload,
                    record,
                    geometry=geometry,
                    case_pitch_deg=case_pitch_deg,
                    case_roll_deg=case_roll_deg,
                )
            return payload
        code = None  # why the speed is an estimate or unsure (``measure_reasons``)
        if evidence.ball_mph is not None:
            speed, source, basis = evidence.ball_mph, "ops243", "the speed radar's ball"
        elif chip:
            speed, source, basis = (
                short_ball if short_ball is not None else evidence.chip_ball_mph,
                "ops243",
                "the speed radar's ball, a chip",
            )
        elif held_payload is not None:
            speed, source, basis = held_payload["ball_speed_mph"], "radar", "the TI radar's ball"
        else:
            speed, basis = self.estimated_ball_mph(club, evidence.fastest_clear_mph)
            source = "estimated"
            code = estimate_code(basis)
            doubted = self.doubt_estimate(capture, measurement, speed, evidence, club)
            if doubted is not None:
                check["estimate_mph"] = round(speed, 1)  # kept in the log only
                speed, source, basis = doubted
                code = "unsure_estimate_contradicted" if source == "unsure" else None
            # The clip check and a full swing on the OPS are not enough for an
            # estimate: a dark club stopping over the ball after a full practice
            # swing passes both. Unless the camera followed a ball at it, it is unsure.
            # Not when the clip check saw the resting ball's own spot empty the way a
            # struck ball's does ("left"): a club stopping over the ball leaves the
            # spot dark some other way ("unknown"). Four real strikes estimated in the
            # saved sessions were seen leaving that way but not followed in flight.
            elif (
                self.clip_check_verdict(capture) != "left"
                and self.camera_followed(
                    capture,
                    speed,
                    record,
                    geometry=geometry,
                    case_pitch_deg=case_pitch_deg,
                    case_roll_deg=case_roll_deg,
                )
                is None
            ):
                source = "unsure"
                basis += "; the camera did not follow a ball"
                code = "unsure_estimate_not_followed"
                record["unsure_hit"] = {
                    "ball_speed_mph": round(speed, 1),
                    "basis": basis,
                    "code": code,
                }
        speed = round(speed, 1)
        check.update({"ball_speed_mph": speed, "ball_speed_source": source, "basis": basis})
        if code is not None:
            check["code"] = code
        print(
            f"RADAR #{capture.sequence}: strike kept, the camera saw the ball leave and the"
            f" speed radar saw the swing: ball {speed:.1f} mph ({basis})"
        )
        if source == "radar" and held_payload is not None:
            # already carries the camera's reading
            return self.strike_club_speed(capture, held_payload, speed, club, record)
        payload = self.strike_club_speed(
            capture, {"ball_speed_mph": speed, "ball_speed_source": source}, None, club, record
        )
        payload = self.carry_ti_launch(payload, held_payload, measurement, record)
        if camera_launch is None:
            return payload
        return camera_launch.apply(
            capture,
            measurement,
            None,  # no radar launch: it rests on a ball track the radar did not have
            payload,
            geometry,
            record,
            case_pitch_deg=case_pitch_deg,
            case_roll_deg=case_roll_deg,
            speed_mph=speed,
        )

    @staticmethod
    def keep_unsure(capture, payload: dict | None, held: dict | None, record: dict) -> dict | None:
        """A strike ``camera_strike`` rebuilt from a swing already unsure stays unsure.

        TI 140 and OPS 95 mph off a 55 mph club: neither is a strike
        (``unsettled_ball``), and with the fit seeing no ball leave the rebuilt
        shot went up at 95 as the speed radar's measured ball. Neither speed
        is changed.
        """
        unsettled = (record.get("ball_pick") or {}).get("reason") == "unsure"
        doubted = held is not None and held.get("ball_speed_source") == "unsure"
        if payload is None or payload.get("ball_speed_source") == "unsure":
            return payload
        if not (unsettled or doubted):
            return payload
        strike = record.setdefault("camera_strike", {})
        record["unsure_hit"] = {
            "ball_speed_mph": payload["ball_speed_mph"],
            "basis": f"{strike.get('basis', 'the kept strike')}; the radars' balls were unsettled",
            "code": (record.get("unsure_hit") or {}).get("code", "unsure_radars_disagree"),
        }
        strike["ball_speed_source"] = "unsure"
        print(f"RADAR #{capture.sequence}: kept as unsure, the radars' balls were unsettled")
        return {**payload, "ball_speed_source": "unsure"}

    def unsure_unless_seen(
        self, capture, measurement, payload: dict | None, club: str | None, record: dict, **rig
    ) -> dict | None:
        """The shot as it goes when the clip check could not tell ("unknown").

        The strike check is the camera's word only when it watched a resting
        ball: "left" or "stayed". With no resting ball seen at all (a hidden or
        dim ball, a moved monitor, an unreadable clip, or no ball: 2026-12-19
        15:28, hands and a phone at the lens), whatever the radars and the rescues
        kept goes up as unsure: kept in the history, never sent to a simulator.
        With a resting ball whose spot went dark some other way (a slow chip, a
        club over it), the rescues keep their word. And a swing nothing kept,
        when a radar had a ball, goes up unsure rather than vanishing. A ball that
        "stayed" holds back all but ``unsure_ball_in_place``. A ball seen leaving
        ("left") that nothing kept goes up the same way.

        A radar's word alone is no strike when the camera watched and saw no ball
        leave (``strike_unwitnessed``): that is somebody moving by the monitor,
        and it shows no shot at all.
        """
        payload = self.unsure_without_clip_check(capture, payload, record)
        verdict = self.clip_check_verdict(capture)
        if verdict == "stayed" and payload is None:
            return self.unsure_ball_in_place(capture, club, record)
        if verdict != "unknown" and not (verdict == "left" and payload is None):
            return payload
        check = getattr(self.ball_sizes.clip_near(capture.trigger_timestamp), "check", None) or {}
        no_ball = verdict == "unknown" and not check.get("unclear")
        covered = bool(check.get("covered"))
        if verdict == "unknown" and self.strike_unwitnessed(
            capture, measurement, payload, check, record
        ):
            return self.drop_unwitnessed(capture, measurement, payload, record)
        if payload is not None and covered:
            # the resting ball's spot went dark under a foot or a shoe, not a club
            # (20261219_164356 #4): whatever kept a ball goes up unsure, never sent
            if payload.get("ball_speed_source") == "unsure":
                return payload
            out = dict(payload)
            out["ball_speed_source"] = "unsure"
            record["unsure_hit"] = {
                "ball_speed_mph": out.get("ball_speed_mph"),
                "basis": "the clip check saw the resting ball covered, not hit",
                "code": "unsure_ball_covered",
            }
            print(
                f"RADAR #{capture.sequence}: shot kept as unsure, the resting ball was"
                f" covered, not hit ({check.get('note', 'unknown')})"
            )
            return out
        if payload is not None:
            if not no_ball or payload.get("ball_speed_source") == "unsure":
                return payload
            out = dict(payload)
            out["ball_speed_source"] = "unsure"
            basis, code = "the clip check saw no resting ball", "unsure_no_resting_ball"
            if check.get("stayed_at"):  # and maybe another ball leaving
                basis, code = "the clip check saw a ball stay in place", "unsure_ball_in_place"
            record["unsure_hit"] = {
                "ball_speed_mph": out.get("ball_speed_mph"),
                "basis": basis,
                "code": code,
            }
            print(
                f"RADAR #{capture.sequence}: shot kept as unsure, {basis}"
                f" ({check.get('note', 'unknown')})"
            )
            return out
        track = getattr(measurement, "track", None)
        found = measurement is not None and getattr(measurement, "ball_found", False)
        ti_ball = ball_speed(measurement) if found and track is not None else None
        speed, basis = None, None
        for candidate, name in (
            (self.ops_ball_heard(capture, ti_ball), "speed radar"),
            (ti_ball, "TI radar"),
        ):
            if candidate is not None and candidate >= UNSURE_MIN_MPH:
                seen = "saw the ball leave" if verdict == "left" else "could not tell"
                speed, basis = candidate, f"the {name}'s; the clip check {seen}"
                break
        if speed is None:
            return None
        speed = round(speed, 1)
        record["unsure_hit"] = {
            "ball_speed_mph": speed,
            "basis": basis,
            "code": (
                "unsure_speed_unconfirmed"
                if verdict == "left"
                else "unsure_ball_covered"
                if covered
                else "unsure_strike_unclear"
            ),
        }
        print(f"RADAR #{capture.sequence}: hit kept, speed unsure: {speed:.1f} mph ({basis})")
        out = {"ball_speed_mph": speed, "ball_speed_source": "unsure"}
        camera_launch = getattr(self, "camera_launch", None)
        if camera_launch is None:
            return out
        return camera_launch.apply(
            capture,
            measurement,
            None,
            out,
            rig.get("geometry"),
            record,
            case_pitch_deg=rig.get("case_pitch_deg"),
            case_roll_deg=rig.get("case_roll_deg"),
            speed_mph=speed,
        )

    def strike_unwitnessed(
        self, capture, measurement, payload: dict | None, check: dict, record: dict
    ) -> bool:
        """Whether nothing backs a radar's word that this swing was a strike, though the
        camera watched its clip and saw no ball leave.

        2026-12-24: somebody moved by the monitor, with no ball and no swing, and
        a 33.7 mph shot came up as unsure. Across the nine sessions replayed, the
        clip check saw the ball leave ("left") on all 192 real strikes; the 30
        triggers with no strike that still showed as unsure were all "unknown",
        and in none did the two radars read the same ball. The same morning a hand
        over the mat gave the TI a confident 99.0 mph line while the ball lay still,
        so a confident TI line alone is one radar's word too. So an "unknown" is
        kept only on one of:

        * a clip the camera could not watch (damaged, too short or too dark to show a
          ball): it has no word. But not a TI line the speed radar, listening, heard
          no ball for (``only_the_ti_heard_it``);
        * both radars on the same ball;
        * a ball-shaped change on the spot that went dark (``ball_left_a_doubted_spot``);
        * a covered ball with a club swung at it (``a_club_was_swung``), or one seen in
          the air afterwards (``popped``) with a ball on the speed radar: the club dug in
          under a soft mat, which folded over the ball (2026-12-24 11:16 and 11:44), or
          hid a soft chip until it rose (2026-12-19 #80). Its speed stays unsure. The
          angle radar's word is not enough: on 2026-12-19 #35 it read 65.5 mph off a
          hand by the camera, with the lamp shining through the fingers like a ball;
        * a ball at rest whose spot went dark, and the camera following the ball from
          it. Following proves nothing when no ball was at rest, or a foot covered
          it: the fit follows a hand or a shoe as well.
        """
        if check.get("left") or ball_left_a_doubted_spot(check):
            return False
        if check.get("covered") and self.a_club_was_swung(capture):
            return False
        if not check.get("watched"):
            return self.only_the_ti_heard_it(capture, measurement)
        found = measurement is not None and getattr(measurement, "ball_found", False)
        ti_ball = ball_speed(measurement) if found and measurement.track is not None else None
        ops_ball = self.ops_ball_heard(capture, ti_ball)
        if check.get("popped") and ops_ball is not None:
            return False
        if (
            ti_ball is not None
            and ops_ball is not None
            and abs(ops_ball - ti_ball) <= ball_tolerance_mph(ti_ball)
        ):
            return False
        if payload is None or check.get("covered"):
            return True
        if not check.get("unclear"):
            return True
        # a strike rescued as sure had the camera follow its ball (``camera_strike``)
        if "camera_strike" in record and payload.get("ball_speed_source") != "unsure":
            return False
        launch = record.get("camera_launch") or {}
        followed = launch.get("accepted") and (launch.get("hits") or 0) >= FOLLOWED_MIN_HITS
        return not followed

    def a_club_was_swung(self, capture) -> bool:
        """Whether the speed radar read something as fast as a swung club before the ball
        (``SWUNG_CLUB_MIN_MPH``): no foot walking over a ball moves like that."""
        near = getattr(getattr(self, "ops_club_speed", None), "near", None)
        heard = None if near is None else near(capture.trigger_timestamp)
        club = getattr(heard, "club_speed_mph", None)
        return club is not None and club >= SWUNG_CLUB_MIN_MPH

    def only_the_ti_heard_it(self, capture, measurement) -> bool:
        """Whether the TI read a ball in a swing the speed radar recorded and heard no
        ball in. 2026-12-24 09:26: the monitor was being carried, the TI read 84.5 mph.
        In the nine saved sessions that was 22 triggers with no strike and none of the
        192 real strikes; the 8 of those only the TI read had no speed radar dump."""
        if measurement is None or not getattr(measurement, "ball_found", False):
            return False
        near = getattr(getattr(self, "ops_club_speed", None), "near", None)
        heard = None if near is None else near(capture.trigger_timestamp)
        return getattr(heard, "status", None) == "no_ball"

    def drop_unwitnessed(self, capture, measurement, payload: dict | None, record: dict) -> None:
        """No shot, with what the radars read kept in the record
        (``unconfirmed_reading``) so a wrong call can be found later."""
        found = measurement is not None and getattr(measurement, "ball_found", False)
        ti_ball = ball_speed(measurement) if found and measurement.track is not None else None
        ops_ball = self.ops_ball_heard(capture, ti_ball)
        record.pop("unsure_hit", None)
        readings = {
            "ops_ball_mph": ops_ball,
            "ti_ball_mph": ti_ball,
            "held_shot_mph": None if payload is None else payload.get("ball_speed_mph"),
        }
        readings = {name: round(mph, 1) for name, mph in readings.items() if mph is not None}
        if readings:
            record["unconfirmed_reading"] = readings
            print(
                f"RADAR #{capture.sequence}: no shot, the camera saw no ball leave and nothing"
                f" backs what the radars read ({readings})"
            )

    @staticmethod
    def unsure_ball_in_place(capture, club: str | None, record: dict) -> dict | None:
        """The unsure shot when the clip check saw a ball stay but both radars read
        one strike: the same ball (``judge_club_speed``'s tolerance, a dump read at
        the full rate) at a smash that club can give. None otherwise: a practice
        swing past the ball. The ball that stayed can be a second one on the mat."""
        ops = record.get("ops243")
        ops = ops if isinstance(ops, dict) else {}
        ti_ball, ops_ball = ops.get("ti_ball_mph"), ops.get("ops_ball_mph")
        swing_club = ops.get("club_speed_mph")
        if ti_ball is None or ops_ball is None or not swing_club:
            return None
        low, high = physical_smash(club)
        if abs(ops_ball - ti_ball) > ball_tolerance_mph(ti_ball):
            return None
        if not low <= ti_ball / swing_club <= high:
            return None
        speed = round(ti_ball, 1)
        basis = "both radars'; the clip check saw a ball stay in place"
        record["unsure_hit"] = {
            "ball_speed_mph": speed,
            "basis": basis,
            "code": "unsure_ball_in_place",
        }
        print(f"RADAR #{capture.sequence}: hit kept, speed unsure: {speed:.1f} mph ({basis})")
        return {
            "ball_speed_mph": speed,
            "ball_speed_source": "unsure",
            "club_speed_mph": swing_club,
            "club_speed_source": "ops243",
        }

    def ops_ball_heard(self, capture, ti_ball: float | None) -> float | None:
        """The OPS243's ball for this swing, a chip's included, or None; not one read
        at a low rate when the TI has a ball (it may have folded)."""
        ops = getattr(self, "ops_club_speed", None)
        evidence_for = getattr(ops, "evidence_for", None)
        evidence = None
        if evidence_for is not None:
            try:
                evidence = evidence_for(capture.trigger_timestamp, wait_s=0.0)
            except Exception:  # pylint: disable=broad-exception-caught
                evidence = None
        if evidence is not None:
            if ti_ball is not None and getattr(evidence, "folds_above_mph", None) is not None:
                return None
            for speed in (
                getattr(evidence, "ball_mph", None),
                getattr(evidence, "chip_ball_mph", None),
                getattr(evidence, "short_ball_mph", None),
            ):
                if speed is not None:
                    return speed
        near = getattr(ops, "near", None)
        heard = near(capture.trigger_timestamp) if near is not None else None
        if ti_ball is not None and getattr(heard, "folds_above_mph", None) is not None:
            return None
        return getattr(heard, "ball_speed_mph", None)

    def clip_check_verdict(self, capture) -> str | None:
        """This swing's clip check verdict (``strike_check``): "left", "stayed",
        "unknown", or None with no clip check."""
        return clip_verdict(self.clip_check(capture))

    def clip_check(self, capture) -> dict | None:
        """This swing's clip check as it was saved, or None with no clip check."""
        clip_near = getattr(getattr(self, "ball_sizes", None), "clip_near", None)
        clip = None if clip_near is None else clip_near(capture.trigger_timestamp)
        return getattr(clip, "check", None)

    def spot_stayed(self, capture) -> bool:
        """Whether this swing's clip check saw the resting ball still on its spot at
        the clip's end, with no spot emptied: the only "no ball left" that is its
        word. No resting ball seen, or a spot that went dark some other way, is
        "unknown" and overrules nothing."""
        return self.clip_check_verdict(capture) == "stayed"

    def folded_evidence(self, capture, evidence, record: dict, *, ti_mph=None, **rig):
        """The OPS's evidence from a dump read at a low rate, or None unless the
        camera timed the ball at its speed.

        At 10 ksps everything above ~70 mph folds back into the readings: on
        2026-12-12 14:11 twelve such dumps gave 17-61 mph for 9-irons the TI
        timed at 93-127 mph. A chip reads true (2026-12-23 seq 85, 33.2 mph; the
        camera's own timing 32.7). Neither the TI (it may have read nothing, or
        a false slow track) nor the camera following the ball at the folded speed
        (it does at wrong speeds on most fast clips) tells the two apart; the
        camera's own speed (``FOLDED_SPEED_TOLERANCE``) does. Without it the
        evidence, its speeds and its swing count, is not used: the strike is
        timed by the camera alone, or kept as unsure (``unsure_hit``).
        """
        speed = evidence.ball_mph or evidence.chip_ball_mph or evidence.short_ball_mph
        fold = evidence.folds_above_mph
        stands = speed is not None and self.folded_speed_stands(capture, speed, record, **rig)
        camera = self.camera_timing(capture, record, **rig) if speed is not None else None
        record["ops243_folded"] = {
            "ball_mph": speed,
            "folds_above_mph": fold,
            "ti_mph": None if ti_mph is None else round(ti_mph, 1),
            "camera_mph": None if camera is None else round(camera.camera_speed_mph, 1),
            "camera_agrees": stands,
        }
        if not stands:
            seen = "no ball" if camera is None else f"{camera.camera_speed_mph:.1f} mph"
            print(
                f"OPS #{capture.sequence}: the dump was read at a low rate (speeds over"
                f" {fold:.0f} mph fold) and the camera timed {seen}, not"
                f" {'no speed' if speed is None else f'{speed:.1f} mph'}: its speeds are not used"
            )
            return None
        return evidence

    def unsure_folded_strike(
        self, capture, measurement, held_payload, record: dict, **rig
    ) -> dict | None:
        """A strike the camera saw leave whose only speed radar read it at a low
        rate the camera's timing did not confirm (``folded_evidence``): kept as
        unsure (in the history, never sent to a simulator), at the TI's ball when
        it read one, else the OPS's read. Thinning the 9 saved sessions' 30 ksps
        dumps to 10 ksps, 2026-12-23 #88 (a 44 mph lob wedge, no TI ball, the
        camera did not time it) was otherwise lost."""
        folded = record.get("ops243_folded") or {}
        if held_payload is not None:
            speed, basis = held_payload["ball_speed_mph"], "the TI radar's, held back"
        elif folded.get("ti_mph") is not None:
            speed, basis = folded["ti_mph"], "the TI radar's"
        elif folded.get("ball_mph") is not None:
            speed, basis = folded["ball_mph"], "the speed radar's at a low rate, unconfirmed"
        else:
            return None
        speed = round(speed, 1)
        record["unsure_hit"] = {"ball_speed_mph": speed, "basis": basis, "code": "unsure_low_rate"}
        print(
            f"RADAR #{capture.sequence}: strike kept, speed unsure: {speed:.1f} mph ({basis};"
            " the speed radar read the swing at a low rate)"
        )
        payload = {"ball_speed_mph": speed, "ball_speed_source": "unsure"}
        camera_launch = getattr(self, "camera_launch", None)
        if camera_launch is None:
            return payload
        return camera_launch.apply(
            capture,
            measurement,
            None,
            payload,
            rig.get("geometry"),
            record,
            case_pitch_deg=rig.get("case_pitch_deg"),
            case_roll_deg=rig.get("case_roll_deg"),
            speed_mph=speed,
        )

    def doubt_estimate(
        self, capture, measurement, estimate_mph: float, evidence, club: str | None
    ) -> tuple[float, str, str] | None:
        """A better speed than the estimate, or "unsure" at the OPS's ball, when the
        OPS read a ball outside ``ball_tolerance_mph`` of it; None leaves the estimate.

        The estimate is the OPS's fastest clear line times the club's smash, and
        that line can be the ball itself or a club the ball never matched (Dec 19
        17:24:42: 123.3 mph estimated off a 92.1 mph line; OPS ball 73.9, TI 65).
        A TI line of this swing whose speed is a strike's off that club (it was
        not credible enough to post on its own) goes up instead; with none, the
        shot goes up as "unsure" (kept, never sent to a simulator) at the OPS's
        measured ball, never at the invented estimate. Today's #19 (OPS ball 75.3
        under a 112 mph club, TI 154) shows the OPS can be wrong the other way, so
        the OPS's ball is only ever shown as unsure here, never sent.
        """
        ops = getattr(self, "ops_club_speed", None)
        near = getattr(ops, "near", None)
        heard = near(capture.trigger_timestamp) if near is not None else None
        ops_ball = getattr(heard, "ball_speed_mph", None)
        if ops_ball is None or abs(ops_ball - estimate_mph) <= ball_tolerance_mph(ops_ball):
            return None
        swing_club = evidence.fastest_clear_mph
        track = getattr(measurement, "track", None)
        if (
            measurement is not None
            and track is not None
            and measurement.ball_found
            and measurement.quality != "reject"
            and swing_club
        ):
            ti_ball = ball_speed(measurement)
            low, high = physical_smash(club)
            if low <= ti_ball / swing_club <= high:
                return (
                    ti_ball,
                    "radar",
                    f"the TI radar's line, a strike off the {swing_club:.1f} mph club (the"
                    f" speed radar's ball, {ops_ball:.1f} mph, was under the {estimate_mph:.1f}"
                    " mph estimate)",
                )
        # unsure, shown at the ball the OPS measured: the estimate is invented
        # and stays in the log (the basis) only
        return (
            ops_ball,
            "unsure",
            f"the speed radar's ball; estimate {estimate_mph:.1f} mph unconfirmed: the"
            f" speed radar read a {ops_ball:.1f} mph ball",
        )

    @staticmethod
    def carry_ti_launch(
        payload: dict, held_payload: dict | None, measurement, record: dict
    ) -> dict:
        """A strike posted at the OPS's ball keeps the TI's launch of the same ball.

        2026-12-23 #57 (seq 83) style: the TI read the ball and its angles, the
        camera said "stayed", the phantom check held the TI back, and the strike
        went up at the OPS's ball with the club's typical launch. When the held
        TI ball agrees with the strike's (same ball), its measured angles go
        along; the camera's own reading still replaces them when it has one.
        """
        if held_payload is None or payload.get("ball_speed_source") != "ops243":
            return payload
        if "launch_angle_vertical" not in held_payload:
            return payload
        if held_payload.get("launch_angle_vertical_source") == "camera":
            return payload  # the strike's own camera fit decides that one
        if "ti_ball_overruled" in record:
            return payload
        ti_ball = held_payload.get("ball_speed_mph")
        if ti_ball is None or abs(ti_ball - payload["ball_speed_mph"]) > ball_tolerance_mph(
            ti_ball
        ):
            return payload
        out = dict(payload)
        for key in TI_LAUNCH_KEYS:
            if key in held_payload and key not in out:
                out[key] = held_payload[key]
        record.setdefault("camera_strike", {})["ti_launch_kept"] = True
        return out

    def camera_timed_strike(
        self,
        capture,
        club: str | None,
        record: dict,
        check: dict,
        *,
        geometry: dict | None = None,
        case_pitch_deg: float | None = None,
        case_roll_deg: float | None = None,
    ) -> dict | None:
        """A strike the camera saw leave and no speed radar timed, at the camera's speed.

        Garage 2026-12-12 10:18:02, a lob wedge chip: the camera saw the ball pop
        up and leave; the OPS read nothing outbound (its floor is ~15 mph), the
        TI no ball; nothing went up. Without a swing on the OPS the clip check
        alone is no strike (an address waggle passes it), so the camera's own
        flight fit must also time a slow ball in flight; anything else posts
        nothing, as before.
        """
        camera_timing = getattr(getattr(self, "camera_launch", None), "camera_ball", None)
        if camera_timing is None:
            return None
        payload = camera_timing(
            capture,
            geometry,
            record,
            case_pitch_deg=case_pitch_deg,
            case_roll_deg=case_roll_deg,
        )
        if payload is None:
            print(
                f"RADAR #{capture.sequence}: no strike posted: the camera saw the ball leave,"
                " but no radar read it and the camera's track did not time it (not timed)"
            )
            return None
        speed = payload["ball_speed_mph"]
        check.update(
            {
                "ball_speed_mph": speed,
                "ball_speed_source": "camera",
                "basis": "the camera's own track of the ball",
            }
        )
        print(
            f"RADAR #{capture.sequence}: strike kept, no radar read the ball and the camera"
            f" timed it: ball {speed:.1f} mph (the camera's own track)"
        )
        return self.strike_club_speed(capture, payload, None, club, record)

    def strike_club_speed(self, capture, payload: dict, ti_ball, club, record: dict) -> dict:
        """A kept strike's payload with the OPS club speed when its gates pass.

        The swing's first club check ran before the strike was kept, against
        no TI ball; this one checks the club against the ball the strike went
        out with (the TI's held one, else the OPS's own).
        """
        if "club_speed_mph" in payload:
            return payload
        ops = getattr(self, "ops_club_speed", None)
        if ops is None:
            return payload
        try:
            verdict = ops.verdict_for(capture.trigger_timestamp, ti_ball, club=club, wait_s=0.0)
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"OPS #{capture.sequence}: strike club speed check failed: {error}")
            return payload
        record["ops243_strike"] = verdict.to_record()
        print(f"OPS #{capture.sequence}: strike {verdict.line()}")
        return verdict.add_to(payload)

    def remember_ball(self, club: str | None, speed_mph: float) -> None:
        """Keep a measured ball speed for this club's estimate (``estimated_ball_mph``)."""
        recent = getattr(self, "recent_ball_mph", None)
        if recent is None:
            recent = self.recent_ball_mph = {}
        recent.setdefault(club, deque(maxlen=ESTIMATE_FROM_LAST)).append(speed_mph)

    def estimated_ball_mph(
        self, club: str | None, swing_club_mph: float | None = None
    ) -> tuple[float, str]:
        """A ball speed for a strike no radar read, and what it rests on.

        This swing's own club speed, the fastest clear line the OPS243 saw,
        times the club's typical smash, when it read one: the swing that was
        hit, not the ones before it (garage 2026-12-11 17:50:24, a sand wedge
        the OPS saw come through at 56.6 mph went to the screen at the typical
        73 mph, the recorder having just restarted). Without one, the median of
        this club's last few measured shots this session (never an estimated
        one); before any, the club's typical amateur speed.
        """
        if swing_club_mph is not None and swing_club_mph > 0:
            smash = get_club_physics(club_type_of(club)).optimal_smash
            return (
                swing_club_mph * smash,
                f"the speed radar's club, {swing_club_mph:.1f} mph x {smash:.2f}",
            )
        recent = (getattr(self, "recent_ball_mph", None) or {}).get(club)
        if recent:
            return statistics.median(recent), f"median of the last {len(recent)} {club} shots"
        typical = get_club_physics(club_type_of(club)).average_ball_speed_mph
        return typical, f"typical {club or 'unknown club'} speed"

    def post(self, capture, payload: dict, club: str | None, record: dict, shown_s: float) -> str:
        """Send one shot to the kiosk, log it and learn from it; returns "shot".

        An angle nothing read is filled here (``CameraLaunchReader.fill_unread``).
        Why the shot is unsure or estimated, and why any value is missing, go
        along with it and into its record (``measure_reasons``); all added in place,
        so whoever holds the payload sees them."""
        payload = self.unless_both_saw_it(capture, payload, record)
        fill_unread = getattr(getattr(self, "camera_launch", None), "fill_unread", None)
        if fill_unread is not None:
            payload.update(fill_unread(capture, payload, record))
        reasons = measure_reasons.explain_shot(
            record, payload, speed_radar=getattr(self, "ops_club_speed", None) is not None
        )
        payload.update(reasons)
        record.update(reasons)
        if self.args.post_to:
            # The readout took seconds: the kiosk files the shot under the club and
            # player in play when the ball was hit, not the ones picked since.
            age_s = swing_age_s(capture)
            if age_s is not None:
                payload = {**payload, "swing_age_s": age_s}
            posting = time.monotonic()
            status = post_shot(self.args.post_to, payload)
            post_s = time.monotonic() - posting
            print(f"RADAR #{capture.sequence}: {status}")
            record["kiosk"] = status
            record["post_s"] = round(post_s, 3)
            shown_s += post_s
        record["shown_s"] = round(shown_s, 3)
        # Only full radar readings feed the next estimate: an estimate would feed
        # itself, and a camera-timed ball is a chip, never the club's usual shot.
        if payload.get("ball_speed_source") not in ("estimated", "camera", "unsure"):
            self.remember_ball(club, payload["ball_speed_mph"])
        return "shot"

    def unless_both_saw_it(self, capture, payload: dict, record: dict) -> dict:
        """A shot counts only when the camera and a radar both saw it; seen by one
        alone it goes up unsure: on the screen, never sent to a simulator.

        The camera's word is its clip check seeing the ball leave, or its flight fit
        following the ball. A radar's is a ball, or the club coming through (a strike
        whose speed is estimated from it). Of the 192 labelled strikes in nine
        sessions 191 have both; the other is a soft chip under both radars' floor
        (2026-12-12 10:18:02), timed by the camera alone. The speed never changes.
        Without a camera to ask, or with --no-camera-confirm, nothing changes.
        """
        if payload.get("ball_speed_source") == "unsure":
            return payload
        if self.ball_sizes is None or getattr(self.args, "no_camera_confirm", False):
            return payload
        by_camera = self.camera_saw_the_strike(capture, payload, record) or (
            # its spot went dark too slowly to judge, and a ball was found gone from it
            ball_left_a_doubted_spot(self.clip_check(capture) or {})
        )
        by_radar = self.a_radar_saw_the_strike(capture, payload, record)
        if by_camera and by_radar:
            return payload
        basis, code = "only a radar saw it", "unsure_strike_unclear"
        if by_camera:
            basis, code = "only the camera saw it", "unsure_camera_only"
        record["unsure_hit"] = {
            "ball_speed_mph": payload.get("ball_speed_mph"),
            "basis": basis,
            "code": code,
        }
        print(f"RADAR #{capture.sequence}: shot kept as unsure, {basis}")
        return {**payload, "ball_speed_source": "unsure"}

    def camera_saw_the_strike(self, capture, payload: dict, record: dict) -> bool:
        """Whether the clip check saw the ball leave, or the camera followed or
        timed it in flight."""
        if self.clip_check_verdict(capture) == "left":
            return True
        if self.ball_sizes.left_near(capture.trigger_timestamp) is True:
            return True
        launch = record.get("camera_launch") or {}
        if launch.get("accepted") and (launch.get("hits") or 0) >= FOLLOWED_MIN_HITS:
            return True
        if self.camera_followed(capture, payload.get("ball_speed_mph"), record) is not None:
            return True
        return self.camera_timing(capture, record) is not None

    def a_radar_saw_the_strike(self, capture, payload: dict, record: dict) -> bool:
        """Whether a radar read this swing's ball, or its club coming through."""
        if payload.get("ball_speed_source") in ("radar", "ops243", None):
            return True
        if record.get("ball_found"):
            return True
        swing = (record.get("camera_strike") or {}).get("swing") or {}
        if swing.get("full_swing"):
            return True
        near = getattr(getattr(self, "ops_club_speed", None), "near", None)
        heard = None if near is None else near(capture.trigger_timestamp)
        return getattr(heard, "status", None) == "ok"

    def handle(self, capture) -> None:
        """Measure one capture, then tell the kiosk how it ended.

        The screen already said Ready when the radars re-armed (the TI
        monitor's status callback); this Ready carries the result."""
        result = "failed"
        self.missed_reason_last = None
        self.quiet_result = False  # a practice swing: the screen never heard of it
        try:
            result = self.measure(capture)
        finally:
            if self.kiosk_status is not None and not self.quiet_result:
                if capture.valid:
                    self.kiosk_status.learn_wait(capture.dump_duration_s)
                # A miss in its own words, any other wait's end by its code.
                reason = getattr(self, "last_reason", None)
                if result == "missed":
                    reason = self.missed_reason_last
                if reason is None:
                    self.kiosk_status.ready(result)
                else:
                    self.kiosk_status.ready(result, reason)

    def measure_busy_swing(self, capture, club: str | None, record: dict, stages) -> str:
        """A swing the TI was too busy to read (``ReadoutQueue``): "shot", "no_ball" or "missed".

        The camera and the OPS243 measure it as any swing the TI did not read
        (``measure_without_ti``). When they post nothing, the swing is called a
        miss, and the screen says so: a real strike is never dropped without a word.
        Not when the camera watched and saw no ball leave (the resting ball stayed,
        or none was there): somebody moving by the monitor, or moving it.
        """
        print(
            f"RADAR #{capture.sequence}: the TI radar was still reading the last swing;"
            " the camera and the speed radar measure this one"
        )
        record["error"] = capture.error
        record["readout_busy"] = True
        payload = self.measure_without_ti(capture, club, record)
        if "camera_strike" in record:
            stages.lap("strike")
        if payload is not None:
            return self.post(capture, payload, club, record, stages.total())
        sizes = self.ball_sizes
        left = None if sizes is None else sizes.left_near(capture.trigger_timestamp)
        if left is False:
            print(f"RADAR #{capture.sequence}: no strike in it, the camera saw the ball stay")
            return "no_ball"
        check = self.clip_check(capture)
        if (
            clip_verdict(check) == "unknown"
            and check.get("watched")
            and not ball_left_a_doubted_spot(check)
        ):
            print(f"RADAR #{capture.sequence}: no strike in it, the camera saw no ball leave")
            return "no_ball"
        reason = self.missed_reason(capture)
        print(f"RADAR #{capture.sequence}: SWING MISSED: {reason}")
        record["missed"] = reason
        self.missed_reason_last = reason
        return "missed"

    def measure_radar_start(self, capture, club: str | None, record: dict, stages) -> str:
        """A swing only the speed radar started: "shot" or "no_ball".

        Measured by the camera and the speed radar, as any swing without the TI. Most
        of them are practice swings, so nothing is said of one unless the camera saw
        the ball leave (``handle``).
        """
        record["started_by"] = "speed_radar"
        payload = self.measure_without_ti(capture, club, record)
        if "camera_strike" in record:
            stages.lap("strike")
        if payload is not None and self.radar_start_counts(capture, payload, record):
            payload = self.doubt_a_club_speed(capture, payload, record)
            return self.post(capture, payload, club, record, stages.total())
        seen = payload is None and self.clip_check_verdict(capture) == "left"
        self.quiet_result = not seen
        why = "the camera saw the ball leave, no speed for it" if seen else "no ball seen leaving"
        print(f"RADAR #{capture.sequence}: started by the speed radar, no shot: {why}")
        return "no_ball"

    def doubt_a_club_speed(self, capture, payload: dict, record: dict) -> dict:
        """The payload, unsure when the ball is no faster than the club: the speed radar
        may have taken the club for the ball, and here there is no TI to tell.

        Of 77 real strikes measured this way (2026-12-23 and 24) 71 were sure and three
        had a wrong speed. This catches two of them (74 mph for 91, 56 for 69) and one
        right one; the third (73 for 95) looks like any other ball.
        """
        club = (record.get("ops243_strike") or {}).get("club_speed_mph")
        if payload.get("ball_speed_source") != "ops243" or not club:
            return payload
        if payload["ball_speed_mph"] >= LONE_BALL_MIN_SMASH * club:
            return payload
        record["unsure_hit"] = {
            "ball_speed_mph": payload["ball_speed_mph"],
            "basis": "the speed radar's ball is no faster than its club",
            "code": "unsure_speed_unconfirmed",
        }
        print(f"RADAR #{capture.sequence}: speed unsure, the ball is no faster than the club")
        return {**payload, "ball_speed_source": "unsure"}

    def radar_start_counts(self, capture, payload: dict, record: dict) -> bool:
        """Whether a swing the speed radar started goes on the screen: the camera saw
        the ball go or be covered by the mat (unsure), or had no view of it and the
        speed radar read a club and its ball (unsure).

        A practice swing shows the radar a whole swing too, so the club alone, or a
        camera that watched and saw no ball go, is not a shot. It stays in the log.
        """
        if self.ball_sizes is None or self.camera_saw_the_strike(capture, payload, record):
            return True
        if (record.get("unsure_hit") or {}).get("code") == "unsure_ball_covered":
            return True  # the mat came up over the ball as a fast club went through
        check = self.clip_check(capture) or {}
        if check.get("watched") or clip_verdict(check) == "stayed":
            return False
        return self.ops_heard_a_hit(capture)

    def ops_heard_a_hit(self, capture) -> bool:
        """Whether the speed radar's dump of this swing read a ball and the club before it.

        A slow ball with no such club is not enough here: in a dark room on 2026-12-24
        a lamp's pulse was read as one at 17, 18 and 20 mph, and each went on the screen.
        """
        evidence_for = getattr(getattr(self, "ops_club_speed", None), "evidence_for", None)
        evidence = None
        if evidence_for is not None:
            evidence = evidence_for(capture.trigger_timestamp, wait_s=OPS_RESULT_WAIT_S)
        return any(
            getattr(evidence, name, None) is not None for name in ("ball_mph", "chip_ball_mph")
        )

    def missed_reason(self, capture) -> str:
        """Why a swing made during the readout got no shot, in a few words."""
        ops = getattr(self, "ops_club_speed", None)
        near = getattr(ops, "near", None)
        seen = None if near is None else near(capture.trigger_timestamp)
        if ops is None:
            speed_radar = "there is no speed radar"
        elif seen is None or seen.status == "refused":
            speed_radar = "the speed radar was still re-arming"
        else:
            speed_radar = f"the speed radar saw no strike ({seen.status})"
        return f"the TI radar was still reading the last swing, {speed_radar}"

    def strike_without_ti(self, capture, club: str | None, record: dict, **rig) -> dict | None:
        """The strike decision for a swing with no TI reading (its dump failed,
        the TI was not up yet, or its analysis failed): the same as a swing the
        TI found no ball in, ``camera_strike`` and then ``unsure_hit``, so a real
        hit the clip check missed is kept (as "unsure") and never dropped.
        """
        payload = self.camera_strike(capture, None, None, club, record, **rig)
        if payload is None:
            payload = self.unsure_hit(capture, None, club, record, **rig)
        return payload

    def measure_without_ti(self, capture, club: str | None, record: dict) -> dict | None:
        """The shot for a swing the TI sent no dump for (not up yet, a failed
        dump, or busy reading out the last one), or None.

        Setup's distances and the case tilt hold without the TI: the camera's
        launch angles rest on them as on any other shot.
        """
        case_pitch, case_roll = self.read_case_tilt()
        geometry = self.swing_geometry(capture, case_pitch)
        record["rig"] = geometry
        record["case_pitch_deg"] = None if case_pitch is None else round(case_pitch, 3)
        record["case_roll_deg"] = None if case_roll is None else round(case_roll, 3)
        rig = {
            "geometry": geometry,
            "case_pitch_deg": case_pitch,
            "case_roll_deg": case_roll,
        }
        payload = self.strike_without_ti(capture, club, record, **rig)
        return self.unsure_unless_seen(capture, None, payload, club, record, **rig)

    def measure(self, capture) -> str:
        """Print and log one capture's result: "shot", "no_ball" or "failed"."""
        # pylint: disable=import-outside-toplevel
        from openflight.iwr6843.readout_queue import RADAR_START_ERROR, TI_BUSY_ERROR
        from openflight.iwr6843.shot import process_dump

        result = "failed"
        self.last_reason = None
        stages = self.Stages(capture)
        club = self.club_for(capture)
        camera_launch = getattr(self, "camera_launch", None)
        record = {
            "sequence": capture.sequence,
            "trigger_timestamp": capture.trigger_timestamp,
            "mono": trigger_mono(capture),  # re-dates the row after a clock jump
            "dump_s": round(capture.dump_duration_s, 2),
            "dump_path": str(capture.path) if capture.path else None,
            "tee_m": self.args.tee_m,
            "club": club,
        }
        if not capture.valid and capture.error == TI_BUSY_ERROR:
            result = self.measure_busy_swing(capture, club, record, stages)
        elif not capture.valid and capture.error == RADAR_START_ERROR:
            result = self.measure_radar_start(capture, club, record, stages)
        elif not capture.valid:
            print(f"RADAR #{capture.sequence}: capture failed: {capture.error}")
            record["error"] = capture.error
            payload = self.measure_without_ti(capture, club, record)
            if payload is not None:
                result = self.post(capture, payload, club, record, stages.total())
        else:
            case_pitch, case_roll = self.read_case_tilt()
            geometry = self.swing_geometry(capture, case_pitch)
            calibration = self.calibration_for(geometry)
            net_m = self.args.net_m if geometry is None else geometry.get("net_range_m")
            setup_net_m = net_m
            watch = getattr(self, "net_watch", None)
            if watch is not None:
                # None once this session's ball lines proved the Net wrong
                net_m = watch.net_for_search(net_m)
            record["rig"] = geometry
            record["case_pitch_deg"] = None if case_pitch is None else round(case_pitch, 3)
            record["case_roll_deg"] = None if case_roll is None else round(case_roll, 3)
            stages.lap("setup")
            prepared = self.decode(capture.raw)
            shared = (
                {}
                if prepared is None
                else {
                    "prepared": prepared.vertical,
                    "loop_period_s": prepared.loop_period_s,
                    "tdm_tau_s": prepared.tdm_tau_s,
                }
            )
            try:
                measurement = process_dump(
                    capture.raw,
                    calibration,
                    club=club,
                    net_range_m=net_m,
                    tx_order=self.tx_order,
                    **shared,
                )
            except Exception as error:  # pylint: disable=broad-exception-caught
                print(f"RADAR #{capture.sequence}: analysis failed: {error}")
                record["error"] = f"analysis: {error}"
                stages.lap("ball")
                payload = self.strike_without_ti(
                    capture,
                    club,
                    record,
                    geometry=geometry,
                    case_pitch_deg=case_pitch,
                    case_roll_deg=case_roll,
                )
                payload = self.unsure_unless_seen(
                    capture,
                    None,
                    payload,
                    club,
                    record,
                    geometry=geometry,
                    case_pitch_deg=case_pitch,
                    case_roll_deg=case_roll,
                )
                if "camera_strike" in record:
                    stages.lap("strike")
                if payload is not None:
                    result = self.post(capture, payload, club, record, stages.total())
            else:
                self.watch_net(capture, measurement, setup_net_m, record)
                if self.keep_short_track(capture, measurement):
                    print(
                        f"RADAR #{capture.sequence}: short track kept, the camera saw the ball leave"
                    )
                    record["camera"] = "short track kept"
                elif self.keep_confirmed_track(
                    capture,
                    measurement,
                    club,
                    record,
                    geometry=geometry,
                    case_pitch_deg=case_pitch,
                    case_roll_deg=case_roll,
                ):
                    print(
                        f"RADAR #{capture.sequence}: weak track kept, the speed radar read"
                        " the same ball and the camera saw it leave"
                    )
                    record["camera"] = "weak track kept: speed radar and camera agree"
                stages.lap("ball")
                horizontal_zero = (
                    None if geometry is None else geometry.get("horizontal_phase_reference_rad")
                )
                launch = self.measure_launch(
                    capture,
                    measurement,
                    club=club,
                    calibration=calibration,
                    net_m=net_m,
                    horizontal_zero_rad=horizontal_zero,
                    prepared=prepared,
                )
                tee_known = calibration.tee_range_m is not None
                # The colocated method reads about 15 degrees off until it is zeroed.
                zeroed = self.args.horizontal_method != "colocated" or horizontal_zero is not None
                line = radar_line(
                    measurement, launch=launch, tee_known=tee_known, horizontal_zeroed=zeroed
                )
                print(f"RADAR #{capture.sequence} ({club or 'no club'}): {line}")
                record.update(measurement.to_dict())
                if launch is not None:
                    record["lcmf"] = launch.to_dict()
                payload = shot_payload(measurement, launch=launch, horizontal_zeroed=zeroed)
                payload = self.overrule_unseen_ti_ball(capture, payload, record)
                rig = {
                    "geometry": geometry,
                    "case_pitch_deg": case_pitch,
                    "case_roll_deg": case_roll,
                }
                payload = self.pick_ball_speed(capture, measurement, payload, club, record, **rig)
                stages.lap("launch")
                if (
                    payload is not None
                    and "camera" not in record
                    and self.camera_saw_no_ball(capture)
                ):
                    print(f"RADAR #{capture.sequence}: held back, the camera saw no ball leave")
                    record["camera"] = "no ball left"
                    payload = None
                if payload is not None and camera_launch is not None:
                    payload = camera_launch.apply(
                        capture,
                        measurement,
                        launch,
                        payload,
                        geometry,
                        record,
                        case_pitch_deg=case_pitch,
                        case_roll_deg=case_roll,
                        speed_mph=(
                            payload["ball_speed_mph"]
                            if payload.get("ball_speed_source") == "ops243"
                            or "ti_ball_overruled" in record
                            else None
                        ),
                    )
                stages.lap("camera")
                payload = self.add_club_speed(capture, measurement, payload, club, record)
                stages.lap("club_speed")
                held = None
                if payload is not None and phantom_reason(record, ops_counts=False):
                    ops_ball = (record.get("ops243") or {}).get("ops_ball_mph")
                    counts = self.ops_speed_counts(capture, ops_ball, record, **rig)
                    held = phantom_reason(record, ops_counts=counts)
                held_payload = None
                if held:
                    print(f"RADAR #{capture.sequence}: held back, {held}")
                    record["held_back"] = held
                    held_payload, payload = payload, None
                if payload is None:
                    payload = self.camera_strike(
                        capture,
                        measurement,
                        launch,
                        club,
                        record,
                        held_payload=held_payload,
                        geometry=geometry,
                        case_pitch_deg=case_pitch,
                        case_roll_deg=case_roll,
                    )
                    payload = self.keep_unsure(capture, payload, held_payload, record)
                    if payload is None:
                        payload = self.unsure_hit(
                            capture,
                            measurement,
                            club,
                            record,
                            geometry=geometry,
                            case_pitch_deg=case_pitch,
                            case_roll_deg=case_roll,
                        )
                    if "camera_strike" in record:
                        stages.lap("strike")
                payload = self.unsure_unless_seen(
                    capture,
                    measurement,
                    payload,
                    club,
                    record,
                    geometry=geometry,
                    case_pitch_deg=case_pitch,
                    case_roll_deg=case_roll,
                )
                if payload is not None:
                    result = self.post(capture, payload, club, record, stages.total())
                elif self.clip_check_verdict(capture) != "left":
                    result = "no_ball"  # else "failed": a strike seen, its speed not measured
                if camera_launch is not None:
                    camera_launch.log_club(capture, record)
            # From the end of the readout to the measured result, and where it
            # went. Posting it to the kiosk (post_s) and the club log come after.
            record["analysis_s"] = round(stages.total(), 3)
            record["analysis_stages_s"] = stages.rounded()
        clip_near = getattr(getattr(self, "ball_sizes", None), "clip_near", None)
        clip = None if clip_near is None else clip_near(capture.trigger_timestamp)
        check = getattr(clip, "check", None)
        if check is not None:
            record["clip_check"] = check
        no_shot = measure_reasons.explain_no_shot(record, result, clip_verdict=clip_verdict(check))
        if no_shot is not None:
            record.update(measure_reasons.status_fields(no_shot))
            self.last_reason = no_shot
        with self.results_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")
        sync_soon(self.results_path)
        return result


def rearm_notice(kiosk_status: KioskStatus) -> Callable[[str], None]:
    """The TI monitor's status callback: its readout is over, so Ready can show
    (``KioskStatus.rearmed``) while the analysis goes on.

    Arming at start is not told: the camera is not running yet, and ``main``
    says Ready once it is."""
    from openflight.measuring_status import (  # pylint: disable=import-outside-toplevel
        MEASURING,
        READY,
    )

    last = {"state": None}

    def on_status(state: str) -> None:
        if state == READY and last["state"] == MEASURING:
            kiosk_status.rearmed(time.time())
        last["state"] = state

    return on_status


def radar_trigger(
    monitor, kiosk_status: KioskStatus | None, ops_club_speed=None
) -> Callable[[float], bool]:
    """Freeze the radar on a swing and, when it took the trigger, start the wait on screen.

    ``monitor`` is the ``ReadoutQueue``: a trigger the TI refuses while it reads
    out the last swing becomes a swing without the TI, measured by the camera
    and the OPS243. A taken trigger also goes to the OPS243 (only queued there;
    its thread sends S!, or keeps a "refused" note while it re-arms). A
    trigger nothing takes (an echo, a radar not armed) changes nothing.

    Ready follows the end of the readout (``rearm_notice``). A swing with no
    readout to wait for asks for it here, so it comes once the camera and the
    OPS243 have re-armed, whatever state the TI is in.
    """

    def on_trigger(timestamp: float) -> bool:
        accepted = monitor.notify_trigger(timestamp)
        if accepted and kiosk_status is not None:
            mark_clock_busy()  # before the queued "measuring" report reaches the kiosk
        if accepted and ops_club_speed is not None:
            ops_club_speed.trigger(timestamp)
        if accepted and kiosk_status is not None:
            kiosk_status.measuring()
            if not getattr(monitor, "capture_busy", True):
                # No readout whose end would say Ready: the TI is not up, or its
                # dump ended while this swing was being taken.
                kiosk_status.rearmed(pending=True)
        return accepted

    return on_trigger


def sound_trigger(
    worker_holder: dict, kiosk_status: KioskStatus | None, ops_club_speed=None
) -> Callable[[float], None]:
    """Called for each sound edge the radar accepted: show the wait, save the clip.

    The radar refuses echoes within 0.1 s and anything while a dump is in
    flight (the ball hitting the net, a second strike), so this runs once per
    reading. An edge before the camera is up still gets its radar reading.
    """

    def on_edge(timestamp: float) -> None:
        if kiosk_status is not None:
            mark_clock_busy()  # before the queued "measuring" report reaches the kiosk
        if ops_club_speed is not None:
            ops_club_speed.trigger(timestamp)
        if kiosk_status is not None:
            kiosk_status.measuring()
        worker = worker_holder.get("worker")
        if worker is not None:
            worker.sound_trigger(timestamp)

    return on_edge


def wait_for_radar(
    args: argparse.Namespace,
    kiosk_status: KioskStatus | None,
    *,
    detect: Callable[[], str | None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    log: Callable[[str], None] = print,
) -> str:
    """Wait until the TI radar's CLI answers; return its port.

    After the Pi powers on, the radar sometimes stays silent until its RESET
    button is pressed (2026-11-14, 11-20, 11-28). Exiting made systemd restart
    the recorder every few seconds, each try leaving an empty session folder,
    while the kiosk said nothing. So wait here and have the kiosk ask for the
    RESET; the recorder carries on by itself once the radar answers.
    """
    if args.iwr6843_port:
        return args.iwr6843_port
    if detect is None:
        from openflight.iwr6843.driver import IWR6843Radar  # pylint: disable=import-outside-toplevel

        detect = IWR6843Radar.detect_port
    started = clock()
    warned = False
    while True:
        port = detect()
        if port:
            if warned:
                log(f"TI radar answered on {port} after {clock() - started:.0f} s")
            return port
        if not warned:
            log(f"TI radar not answering on /dev/ttyUSB*: {RADAR_RESET_HINT}. Waiting for it...")
            if kiosk_status is not None:
                kiosk_status.no_radar()
            warned = True
        sleep(max(args.radar_retry_s, 0.5))


STILL_FRAMES_DEFAULT = 120
STILL_MOVING_LEVELS = 40.0  # ~20x the sensor's noise
STILL_FRAMES_MAX = 1000
TILT_SAMPLES_DEFAULT = 60
TILT_SAMPLES_MAX = 400


def average_still(
    latest_frame: Callable[[], object],
    frames: int,
    *,
    timeout_s: float = 5.0,
    poll_s: float = 0.001,
) -> tuple[np.ndarray, dict] | None:
    """The mean of the next ``frames`` distinct camera frames, and how still they were.

    Averaging N frames cuts the sensor's noise by sqrt(N), so a resting ball
    is placed to a few hundredths of a pixel. ``moving`` is the fraction of
    pixels that changed by more than ``STILL_MOVING_LEVELS`` while the frames
    were taken; sensor noise never does, so anything above ~0.5% means
    something moved (someone in view) and the still should be taken again.
    Each frame is scaled to the first one's brightness before that test:
    LED lights flicker at 120 Hz and at 230 fps whole frames pulse ~10%
    (measured on the Pi, 2026-11-28), which is not motion.
    None when the camera gives no frames.
    """
    seen: set[int] = set()
    total = None
    low = high = None
    reference = None
    deadline = time.monotonic() + timeout_s
    while len(seen) < frames and time.monotonic() < deadline:
        frame = latest_frame()
        stamp = None if frame is None else getattr(frame, "sensor_timestamp_ns", None)
        if frame is None or stamp in seen:
            time.sleep(poll_s)
            continue
        seen.add(stamp)
        image = np.asarray(frame.image, dtype=np.float32)
        # The median (of a sparse grid: cheap) so someone walking in does not
        # move it the way a flicker of the whole frame does.
        brightness = float(np.median(image[::8, ::8]))
        if total is None:
            total = image.astype(np.float64)
            reference = max(brightness, 1.0)
            low, high = image.copy(), image.copy()
        elif image.shape != total.shape:
            continue
        else:
            total += image
            steady = image * (reference / max(brightness, 1.0))
            np.minimum(low, steady, out=low)
            np.maximum(high, steady, out=high)
    if total is None:
        return None
    mean = (total / len(seen)).astype(np.float32)
    moving = float(np.mean((high - low) > STILL_MOVING_LEVELS))
    return mean, {"frames": len(seen), "moving": round(moving, 5)}


def _spread(values: list[float]) -> float:
    return round(statistics.pstdev(values) if len(values) > 1 else 0.0, 4)


def _query_int(query: str, name: str, default: int, limit: int) -> int:
    for part in query.split("&"):
        key, _, value = part.partition("=")
        if key == name:
            try:
                return max(1, min(int(value), limit))
            except ValueError:
                return default
    return default


# Setup's "Square & level" (GET /aim, POST /aim/straight): the idle scene is
# the mean of this many frames, read at most once a second.
AIM_STILL_FRAMES = 24
AIM_STILL_TIMEOUT_S = 2.0
AIM_READING_MAX_AGE_S = 1.0
# While a swing's frames are being captured the camera is left alone; a set
# waits this long for it to finish.
AIM_BUSY_WAIT_S = 0.5
# The scene a set takes as its reference must be still: nobody walking through.
AIM_SET_MAX_MOVING = 0.005


def resting_ball_bearing(
    geometry: CameraGeometry, frame_shape: tuple[int, ...], ball: RestingBall | None
) -> float | None:
    """The resting ball's direction from the camera axis (deg, + right), or None."""
    if ball is None or len(frame_shape) < 2:
        return None
    try:
        return ball_bearing_deg(CameraModel(geometry, frame_shape[1], frame_shape[0], ball))
    except (ValueError, ZeroDivisionError):
        return None


class SquareReading(NamedTuple):
    """What ``AimCheck`` read of the idle scene: the scene's own reading, the
    reading shots would use (the ball line's when it is on), the teed ball's
    bearing and distance, and the camera geometry and ball it was read with."""

    scene: AimReading
    reading: AimReading
    bearing_deg: float | None
    distance_m: float | None
    geometry: CameraGeometry | None
    teed: RestingBall | None


class AimCheck:
    """How square and level the monitor stands now, and the one-tap set straight.

    ``report`` peeks at the camera's straight line from the idle scene
    (``CameraAim.peek``: nothing saved or re-anchored) and reads the case tilt;
    a reading under a second old is reused, and none is taken while a swing is
    being captured. ``set_straight`` sets the line from the recent full swings
    with the idle scene now as its reference.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        aim: CameraAim,
        runtime,
        *,
        case_pitch: CasePitch | None = None,
        calibration_file: CalibrationFile | None = None,
        geometry: Callable[[], CameraGeometry] | None = None,
        clock: Callable[[], float] = time.monotonic,
        still_timeout_s: float = AIM_STILL_TIMEOUT_S,
        busy_wait_s: float = AIM_BUSY_WAIT_S,
    ):
        self.aim = aim
        self.runtime = runtime
        self.case_pitch = case_pitch
        self.calibration_file = calibration_file
        self.geometry = geometry
        self.clock = clock
        self.still_timeout_s = still_timeout_s
        self.busy_wait_s = busy_wait_s
        self._lock = threading.Lock()
        self._cached: tuple[float, dict] | None = None
        # Setup showed "slide" (the monitor beside the ball) since it last
        # showed it behind the ball
        self._saw_slide = False
        # the last reading's tilt, scene and ball, to see the monitor move
        self._steadiness = setup_checks.Steadiness()

    def _busy(self) -> bool:
        return bool(getattr(self.runtime, "capture_busy", False))

    def _wait_until_idle(self) -> bool:
        deadline = time.monotonic() + self.busy_wait_s
        while self._busy():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)
        return True

    def _idle_scene(self) -> tuple[np.ndarray, dict] | None:
        latest = getattr(self.runtime, "latest_frame", None)
        if latest is None:
            return None
        return average_still(latest, AIM_STILL_FRAMES, timeout_s=self.still_timeout_s)

    def _calibration(self) -> CameraCalibration | None:
        return None if self.calibration_file is None else self.calibration_file.get()

    def _setup_check(  # pylint: disable=too-many-arguments
        self,
        now: float,
        square: "SquareReading | None",
        still,
        tilt: setup_checks.TiltReading,
        calibration: CameraCalibration | None,
    ) -> tuple[str | None, dict] | None:
        """Whether Setup may say the monitor is square or behind the ball
        (``setup_checks``): level, still, light enough and a real ball in view
        (the teed ball with the ball line on, else the resting ball). None
        without a picture (the verdict says so already)."""
        if square is None or still is None:
            return None
        level = setup_checks.level_problem(tilt.pitch_deg, tilt.roll_deg, calibration)
        shift = square.scene.shift
        moving = self._steadiness.moved(
            now,
            tilt,
            None if shift is None else shift.dx_px,
            square.teed,
            still[1].get("moving"),
        )
        ball = setup_checks.ball_problems(
            still[0],
            square.teed,
            square.geometry,
            calibration=calibration,
            pitch_deg=tilt.pitch_deg,
            roll_deg=tilt.roll_deg,
        )
        return setup_checks.gate(level, moving, ball, dark=setup_checks.too_dark(still[0]))

    def report(self) -> dict:
        """The body of ``GET /aim``."""
        with self._lock:
            now = self.clock()
            if self._cached is not None:
                taken, body = self._cached
                age = now - taken
                if age < AIM_READING_MAX_AGE_S or self._busy():
                    return {**body, "age_s": round(age, 2), "stale": age >= AIM_READING_MAX_AGE_S}
            still = self._idle_scene() if self._wait_until_idle() else None
            square = None if still is None else self.square_reading(still[0])
            tilt = setup_checks.read_tilt(self.case_pitch)
            calibration = self._calibration()
            check = self._setup_check(now, square, still, tilt, calibration)
            body = self._square_body(square, still, check)
            if self._slid_behind_ball(square, body):
                # Setup asked to slide the monitor behind the ball and it was:
                # the anchored line belongs to where it stood, so the next full
                # swing's ball takes it again, and the picture shows that now
                square = self.square_reading(still[0])
                body = self._square_body(square, still, check)
            body["level"] = level_report(tilt.pitch_deg, tilt.roll_deg, calibration)
            body["view"] = self._aim_view(square, still)
            self._cached = (now, body)
            return {**body, "age_s": 0.0, "stale": False}

    def square_reading(self, image: np.ndarray) -> "SquareReading":
        """The idle scene's reading, as the next shot would be aimed (nothing
        learned): the scene's (``peek``), then the ball line's. ``reading`` is
        the line shots use now (``reading.target_yaw_deg``): with the ball line
        anchored, the anchored line followed by the scene, not the line through
        the ball now. Setup's picture should draw that line (``aimed_yaw_deg``
        and ``lines`` in the report)."""
        resting = find_resting_ball(image)
        ball = None if resting is None else (resting.u, resting.v)
        scene = self.aim.peek(image, ball=None if self.aim.ball_line else ball)
        geometry = None if self.geometry is None else self.geometry()
        teed = bearing = distance = None
        if geometry is not None and self.aim.ball_line:
            distance = geometry.ball_distance_m
            teed = find_resting_ball(image, hint=self._teed_ball_hint(image.shape))
            bearing = resting_ball_bearing(geometry, image.shape, teed)
        reading = self.aim.ball_line_aim(scene, bearing, None, full_swing=True, learn=False)
        if teed is None:
            teed = resting  # the ball Setup's checks judge, with the ball line off
        return SquareReading(scene, reading, bearing, distance, geometry, teed)

    def _square_body(self, square: "SquareReading | None", still, check=None) -> dict:
        return aim_report(
            self.aim,
            None if square is None else square.reading,
            None if still is None else still[1],
            ball_bearing_deg=None if square is None else square.bearing_deg,
            ball_distance_m=None if square is None else square.distance_m,
            setup_check=check,
        )

    def _aim_view(self, square: "SquareReading | None", still) -> dict | None:
        """What Setup draws over the live picture (``aim_view``), from the same
        reading the verdict rests on. Only a ball the ball line used is drawn."""
        if square is None:
            return None
        ball = None if square.bearing_deg is None else square.teed
        return aim_view(self.aim, square.reading, square.geometry, still[0].shape, ball)

    def _slid_behind_ball(self, square: "SquareReading | None", body: dict) -> bool:
        """Whether Setup just saw the monitor slid from beside the ball to
        behind it, off the anchored line, and the line was dropped to be taken
        again (``CameraAim.retake_ball_line``). Before, Setup turned green
        while every shot was measured against the line taken where the monitor
        stood before (review: 2.9 deg left on every shot)."""
        line = body.get("ball_line")
        if square is None or not line or not line.get("ball_seen"):
            return False
        if body["verdict"] == "slide":
            self._saw_slide = True
            return False
        if body["verdict"] != "behind_ball" or not self._saw_slide:
            return False
        self._saw_slide = False
        reading, bearing = square.reading, square.bearing_deg
        if not reading.usable or bearing is None or square.distance_m is None:
            return False
        if abs(reading.target_yaw_deg - bearing) <= slide_deg(square.distance_m):
            return False  # the line in use already runs through the ball
        return self.aim.retake_ball_line("setup_slide")

    def _teed_ball_hint(self, shape: tuple[int, ...]) -> tuple[float, float]:
        """Where to look for the teed ball: where the newest full swing's rested,
        else straight ahead. Searched unhinted, the lamp-lit mat corner outshines
        it (garage 2026-12-12: found 20 deg right, the ball 3 deg right)."""
        if self.aim.ball_px is not None:
            return self.aim.ball_px
        return shape[1] / 2.0, shape[0] * sum(REST_SEARCH[:2]) / 2.0

    def set_ball_line(self, raw: bytes) -> tuple[int, dict]:
        """``POST /aim/ball-line`` ``{"on": bool}``: (HTTP status, body). On, the
        line through the resting ball is straight while the monitor stands
        behind it (``CameraAim.ball_line``)."""
        on = _ball_line_on(raw)
        if on is None:
            return 400, _refused("bad_request", 'Send {"on": true} or {"on": false}')
        with self._lock:
            self.aim.set_ball_line(on)
            self._cached = None
        print(f"AIM: ball line {'on' if on else 'off'}")
        return 200, {"ok": True, "ball_line": on}

    def set_straight(self) -> tuple[int, dict]:
        """``POST /aim/straight``: (HTTP status, body)."""
        with self._lock:
            if not self._wait_until_idle():
                return 409, _refused("busy", "A swing is being measured: press Set again")
            still = self._idle_scene()
            if still is None:
                return 503, _refused("no_camera", "The camera is not running")
            image, info = still
            if info["moving"] > AIM_SET_MAX_MOVING:
                return 409, _refused(
                    "moving", "Something moved in the picture: step out of view and press Set again"
                )
            # Under the aim's own lock, with the ball line switched off in the
            # same step: a swing measured in between (the radar thread takes
            # only aim.lock) would otherwise take the ball line again over the
            # line just set (method "shots" is not an anchored ball line).
            with self.aim.lock:
                try:
                    yaw, count = self.aim.set_from_swings(image)
                except AimSetError as error:
                    return 409, _refused(error.reason, str(error), needed=error.needed)
                if self.aim.ball_line:  # a line set by hand is the line: the ball's is off
                    self.aim.set_ball_line(False)
            self._cached = None
        print(f"AIM: straight line set from {count} swings, {yaw:+.2f} deg from the camera axis")
        return 200, {
            "ok": True,
            "target_yaw_deg": round(yaw, 2),
            "swings": count,
            "method": "shots",
        }


def _ball_line_on(raw: bytes) -> bool | None:
    """``{"on": true|false}`` from a request body, else None."""
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        return None
    on = body.get("on") if isinstance(body, dict) else None
    return on if isinstance(on, bool) else None


def _refused(reason: str, message: str, **extra) -> dict:
    return {"ok": False, "reason": reason, "error": message, **extra}


class PreviewServer(threading.Thread):
    """Serves the camera's latest frame to the kiosk's Camera tab, loopback only.

    The recorder owns the camera, so the kiosk cannot open it; the kiosk asks
    here instead (``--recorder-camera-url``). A JPEG is made only when asked,
    so this costs nothing between asks. Setup asks a few times a second; while
    a swing is being captured the last JPEG is served again, so watching the
    picture never takes time from the swing.
    For the camera's self-calibration it also serves an averaged still
    (``/still.npy?frames=N``) and the case tilt (``/tilt.json?samples=N``),
    since only the recorder may hold the camera and the tilt sensor.
    """

    def __init__(
        self,
        runtime,
        port: int,
        host: str = "127.0.0.1",
        *,
        case_pitch=None,
        still_timeout_s: float = 8.0,
        aim_check: AimCheck | None = None,
    ):
        super().__init__(name="camera-preview", daemon=True)
        self.runtime = runtime
        self.case_pitch = case_pitch
        self.aim_check = aim_check
        self.still_timeout_s = still_timeout_s
        self.httpd = ThreadingHTTPServer((host, port), self._handler())
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self._last_jpeg: bytes | None = None

    def preview_jpeg(self) -> bytes | None:
        """The camera's picture now, or the last one while a swing is captured."""
        if self._last_jpeg is not None and getattr(self.runtime, "capture_busy", False):
            return self._last_jpeg
        self._last_jpeg = self.runtime.capture_preview_jpeg()
        return self._last_jpeg

    def _handler(self):
        runtime = self.runtime
        case_pitch = self.case_pitch
        still_timeout_s = self.still_timeout_s
        aim_check = self.aim_check
        preview_jpeg = self.preview_jpeg

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 (http.server's name)
                path, _, query = self.path.partition("?")
                if path == "/aim":
                    self._aim(None if aim_check is None else (200, aim_check.report()))
                elif path == "/still.npy":
                    self._still(query)
                elif path == "/tilt.json":
                    self._tilt(query)
                elif path == "/preview.jpg":
                    jpeg = preview_jpeg()
                    if jpeg is None:
                        self._send(503, b"Camera not running", "text/plain")
                    else:
                        self._send(200, jpeg, "image/jpeg")
                elif path == "/exposure-quality":
                    quality = dict(runtime.exposure_quality())
                    quality["auto_exposure"] = runtime.auto_exposure_status()
                    self._send(200, json.dumps(quality).encode(), "application/json")
                else:
                    self._send(404, b"Not found", "text/plain")

            def do_POST(self):  # noqa: N802 (http.server's name)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(min(length, 65536)) if length else b""
                path = self.path.partition("?")[0]
                if path == "/aim/straight":
                    self._aim(None if aim_check is None else aim_check.set_straight())
                elif path == "/aim/ball-line":
                    self._aim(None if aim_check is None else aim_check.set_ball_line(raw))
                else:
                    self._send(404, b"Not found", "text/plain")

            def _aim(self, answer: tuple[int, dict] | None) -> None:
                if answer is None:
                    answer = 404, _refused("camera_launch_off", "The camera launch is off")
                status, body = answer
                self._send(status, json.dumps(body).encode(), "application/json")

            def _still(self, query: str) -> None:
                latest = getattr(runtime, "latest_frame", None)
                frames = _query_int(query, "frames", STILL_FRAMES_DEFAULT, STILL_FRAMES_MAX)
                still = (
                    None
                    if latest is None
                    else average_still(latest, frames, timeout_s=still_timeout_s)
                )
                if still is None:
                    self._send(503, b"Camera not running", "text/plain")
                    return
                image, info = still
                buffer = io.BytesIO()
                np.save(buffer, image, allow_pickle=False)
                self._send(
                    200,
                    buffer.getvalue(),
                    "application/octet-stream",
                    {"X-Frames": str(info["frames"]), "X-Moving": str(info["moving"])},
                )

            def _tilt(self, query: str) -> None:
                samples = _query_int(query, "samples", TILT_SAMPLES_DEFAULT, TILT_SAMPLES_MAX)
                readings = [] if case_pitch is None else case_pitch.burst_tilt(samples)
                if not readings:
                    self._send(503, b"No tilt sensor", "text/plain")
                    return
                pitches = [pitch for pitch, _ in readings]
                rolls = [roll for _, roll in readings]
                body = {
                    "pitch_deg": round(statistics.median(pitches), 4),
                    "roll_deg": round(statistics.median(rolls), 4),
                    "samples": len(readings),
                    "spread_deg": _spread(pitches),
                    "roll_spread_deg": _spread(rolls),
                }
                self._send(200, json.dumps(body).encode(), "application/json")

            def _send(
                self, status: int, body: bytes, content_type: str, headers: dict | None = None
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):  # quiet: the screen polls
                return

        return Handler

    def run(self) -> None:
        self.httpd.serve_forever(poll_interval=0.5)

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def start_preview_server(
    runtime, port: int, *, case_pitch=None, aim_check: AimCheck | None = None
) -> PreviewServer | None:
    """The preview server, or None (with one line why) when it cannot listen."""
    if port <= 0:
        return None
    try:
        server = PreviewServer(runtime, port, case_pitch=case_pitch, aim_check=aim_check)
    except OSError as error:
        print(f"Camera preview for the kiosk unavailable on port {port}: {error}")
        return None
    server.start()
    print(f"Camera preview for the kiosk on http://127.0.0.1:{server.port}/preview.jpg")
    return server


def radar_calibration(args: argparse.Namespace):
    """The TI calibration with this rig's command-line geometry."""
    # pylint: disable=import-outside-toplevel
    from openflight.iwr6843.calibration import Calibration
    from openflight.iwr6843.calibration_session import clone_calibration

    return clone_calibration(
        Calibration.load(str(args.iwr6843_cal)),
        tee_range_m=args.tee_m,
        tilt_deg=args.tilt_deg,
        radar_height_m=args.radar_height_m,
        ball_height_m=args.ball_height_m,
    )


def start_radar(
    args: argparse.Namespace,
    session_dir: Path,
    trigger_observers: list[Callable[[float], None]] | None = None,
    *,
    port: str | None = None,
    status_callback: Callable[[str], None] | None = None,
):
    """Configure the TI radar; return (monitor, calibration).

    With --trigger camera the radar takes software triggers from the camera;
    with --trigger sound it listens to the sound sensor's GATE on --sound-pin.
    ``status_callback`` hears the monitor's ready/measuring/offline changes.
    The monitor's start sends the whole profile (sensorStop, flushCfg, every
    line, sensorStart) and checks the TI is capturing, so this is also how a
    TI is brought back after a power cycle or RESET.
    """
    # pylint: disable=import-outside-toplevel
    from openflight.iwr6843.monitor import IWR6843CaptureMonitor

    calibration = radar_calibration(args)
    sound = args.trigger == "sound"
    monitor = IWR6843CaptureMonitor(
        config_path=args.iwr6843_config,
        output_dir=session_dir / "iwr6843",
        port=port or args.iwr6843_port,
        gpio_pin=args.sound_pin,
        # None: the monitor opens the real GPIO input (gpiozero on lgpio).
        button_factory=None if sound else NoTriggerInput,
        save_dumps=True,
        trigger_observers=trigger_observers if sound else None,
        status_callback=status_callback,
    )
    try:
        monitor.start(armed=True)
    except Exception as error:  # pylint: disable=broad-exception-caught
        if not sound:
            raise
        raise SystemExit(
            f"Sound trigger unavailable on GPIO {args.sound_pin}: {error}. "
            "Check gpiozero and lgpio in this Python, or use --trigger camera."
        ) from error
    return monitor, calibration


def supervise_radar(
    args: argparse.Namespace,
    session_dir: Path,
    kiosk_status: KioskStatus | None,
    *,
    detect: Callable[[], str | None] | None = None,
    make_monitor: Callable[[str], object] | None = None,
    power=None,
):
    """Start the TI in the background; return (switching monitor, calibration, supervisor).

    Camera triggers reach the TI once it is up; until then each becomes a
    capture without the TI, which the radar worker turns into a camera +
    OPS243 shot. The supervisor re-sends the config, power-cycles the TI's
    USB port and finally asks the kiosk for RESET (``supervisor`` module).
    """
    # pylint: disable=import-outside-toplevel
    from openflight.iwr6843.supervisor import SwitchingMonitor, TiStartSupervisor, UsbPortPower

    probe = None
    if detect is None:
        from openflight.iwr6843.driver import IWR6843Radar

        detect = IWR6843Radar.detect_port

        def probe(hint: str | None) -> str | None:
            # the fast "does it answer yet" check while RESET is asked for
            return IWR6843Radar.detect_port(window_s=0.6, prefer=hint)

    if make_monitor is None:

        def make_monitor(port: str):
            return start_radar(
                args,
                session_dir,
                port=port,
                status_callback=None if kiosk_status is None else rearm_notice(kiosk_status),
            )[0]

    if power is None:
        power = UsbPortPower(args.ti_power_cycle)
    restored = power.restore()  # a port a killed run left off
    if restored:
        print(f"TI radar: {restored}")

    # Hand each swing without the TI to the worker when the TI's dump would
    # have arrived, so the OPS243's own dump is in by then (OPS_RESULT_WAIT_S).
    switch = SwitchingMonitor(hold_s=dump_seconds_from_config(args.iwr6843_config) or 2.5)
    supervisor = TiStartSupervisor(
        switch,
        detect=detect,
        make_monitor=make_monitor,
        power=power,
        probe=probe,
        log=print,
        ask_reset_after=args.ti_ask_reset_after,
        base_backoff_s=max(args.radar_retry_s, 0.5),
        fixed_port=args.iwr6843_port,
    )

    def on_state(state: str) -> None:
        if state == "ok":
            print(f"TI radar armed on {switch.port}")
        if kiosk_status is not None:
            kiosk_status.refresh()  # the next report carries the new ti_radar state

    supervisor.on_state = on_state
    if kiosk_status is not None:
        kiosk_status.ti_radar_state = lambda: supervisor.state
    return switch, radar_calibration(args), supervisor


# How often a speed radar that does not answer is tried again.
OPS_RETRY_S = 10.0


class RadarWatchdog:
    """Keeps a RadarWorker reading the TI's swings, and says so when it stops.

    On 2026-12-19 an error in one swing ended the radar thread; the camera
    went on arming and the TI on dumping, so nine more triggers were saved with
    no radar result and the screen never said. The worker now survives a
    failing swing, but a thread can still end (an error outside a swing, or
    anything that is not an Exception) or hang inside one swing. ``check``,
    called from the recorder's loop, finds both: it shows a notice on the
    kiosk, prints why, and starts a fresh worker. The finished dumps wait in
    the monitor's queue, so the new worker reads every swing behind the lost
    one; a stuck worker is told to stop and leaves once its swing returns.
    """

    # A swing's measuring takes about 2 s, 10 s at the very most (camera and
    # OPS waits included); a minute means it will not return.
    STUCK_S = 60.0
    # A worker that dies at once is not restarted more often than this.
    RESTART_GAP_S = 5.0

    def __init__(
        self,
        make_worker: Callable[[], RadarWorker],
        kiosk_status: KioskStatus | None = None,
        *,
        stuck_s: float = STUCK_S,
        restart_gap_s: float = RESTART_GAP_S,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.make_worker = make_worker
        self.kiosk_status = kiosk_status
        self.stuck_s = stuck_s
        self.restart_gap_s = restart_gap_s
        self.clock = clock
        self.worker: RadarWorker | None = None
        self.notice: str | None = None
        self.restarts = 0
        self.stopping = False
        self._last_restart: float | None = None
        self._handled_at_restart = 0

    def start(self) -> RadarWorker:
        self.worker = self._new_worker()
        return self.worker

    def _new_worker(self) -> RadarWorker:
        worker = self.make_worker()
        if self.kiosk_status is not None:
            # the worker points the kiosk at its own Net notice; ours comes first
            self.kiosk_status.radar_notice = self.radar_notice
        worker.start()
        return worker

    def radar_notice(self) -> str | None:
        """The kiosk's radar notice: ours while the radar side is in trouble,
        else the worker's own (the Net check's)."""
        if self.notice is not None:
            return self.notice
        return getattr(self.worker, "net_notice", None)

    def _show(self, notice: str | None) -> None:
        if notice == self.notice:
            return
        self.notice = notice
        if self.kiosk_status is not None:
            self.kiosk_status.refresh()

    def check(self) -> None:
        """Restart the worker when it ended or is stuck; clear the notice once
        the new one has read a swing."""
        worker = self.worker
        if worker is None or self.stopping or worker.stop_event.is_set():
            return
        now = self.clock()
        stuck = worker.is_alive()
        if stuck:
            busy_since = getattr(worker, "busy_since", None)
            if busy_since is None or now - busy_since < self.stuck_s:
                if self.notice is not None and worker.handled > self._handled_at_restart:
                    self._show(None)
                return
            sequence = worker.busy_sequence
            print(
                f"RADAR #{sequence}: stuck for {now - busy_since:.0f} s; a fresh radar "
                "worker reads the swings behind it"
            )
            notice = (
                f"The radar side was stuck on swing #{sequence} and was restarted; "
                "later swings are read again"
            )
        else:
            if self._last_restart is not None and now - self._last_restart < self.restart_gap_s:
                return
            why = getattr(worker, "failure", None)
            print(
                "RADAR: the radar side stopped"
                + (f" ({why})" if why else "")
                + "; restarting it so later swings are read"
            )
            notice = "The radar side stopped and was restarted; swings are read again"
        worker.stop_event.set()  # a stuck one leaves once its swing returns
        self._last_restart = now
        self.restarts += 1
        try:
            self.worker = self._new_worker()
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"RADAR: the radar side could not restart: {error!r}")
            traceback.print_exc()
            # the dead one stays, so the next check tries again after the gap
            worker.stop_event.clear()
            self._show("The radar side stopped; swings are not being measured")
            return
        self._handled_at_restart = 0
        self._show(notice)
        if stuck and self.kiosk_status is not None:
            # The stuck swing never says how it ended, and its Ready may already
            # have promised a result: say here that it gave none.
            self.kiosk_status.ready("failed", "failed_stuck")

    def stop(self, timeout: float = 2.0) -> None:
        self.stopping = True
        worker = self.worker
        if worker is None:
            return
        worker.stop_event.set()
        if worker.is_alive():
            worker.join(timeout=timeout)


def start_ops243(args: argparse.Namespace, session_dir: Path, worker_holder: dict | None = None):
    """Start the OPS243 club-speed worker. It connects in the background; a
    missing or silent radar prints one warning, shows on the kiosk and is tried
    again every OPS_RETRY_S while the recorder runs on."""
    # pylint: disable=import-outside-toplevel
    from openflight.ops243_club_speed import OPS243ClubSpeed

    def on_self_start(timestamp: float, age_s: float) -> float | None:
        worker = (worker_holder or {}).get("worker")
        # one before the camera is up starts nothing
        return None if worker is None else worker.radar_start(timestamp, age_s)

    ops = OPS243ClubSpeed(
        args.ops243_port,
        pre_trigger_segments=args.ops243_pre_trigger_segments,
        transmit_power=args.ops243_transmit_power,
        save_path=session_dir / "ops243.jsonl",
        retry_s=OPS_RETRY_S,
        self_trigger_mph=args.ops243_self_trigger_mph if args.ops243_self_trigger else None,
        self_trigger_magnitude=args.ops243_self_trigger_magnitude,
        on_self_start=on_self_start,
    )
    ops.start()
    print(f"OPS243 club speed: connecting on {args.ops243_port}")
    return ops


def describe(capture) -> str:
    meta = capture.metadata or {}
    return (
        f"{meta.get('frame_count', '?')} frames, {meta.get('delivered_fps', 0):.0f} fps, "
        f"gaps {meta.get('gap_count', '?')}, brightness {meta.get('mean_brightness', 0):.0f}/255"
    )


def main(argv: list[str] | None = None) -> int:
    """Run until the clip count, the duration or Ctrl-C."""
    args = parse_args(argv)
    kiosk_status = None
    if args.iwr6843 and args.status_to:
        kiosk_status = KioskStatus(
            args.status_to, dump_s=dump_seconds_from_config(args.iwr6843_config)
        )
        kiosk_status.start()
    sound = args.trigger == "sound"
    # The sound trigger's GPIO belongs to the TI monitor, so a sound-triggered
    # recorder still waits for the TI. A camera-triggered one starts the TI in
    # the background (supervise_radar) and records without it meanwhile.
    if args.iwr6843 and sound:
        try:
            args.iwr6843_port = wait_for_radar(args, kiosk_status)
        except KeyboardInterrupt:
            if kiosk_status is not None:
                kiosk_status.close()
            return 0
    clock_guard = ClockGuard().prime()  # before the name: a step from here on is noticed
    # Named after the wait, so a session folder holds what was recorded.
    session_dir = args.outdir / time.strftime("%Y%m%d_%H%M%S")
    session_dir.mkdir(parents=True, exist_ok=True)
    # No RTC battery: the Mac or a phone may set the clock after this name was taken.
    clock_notes = RecorderClockNotes(session_dir, guard=clock_guard).start()
    settings = CameraCaptureSettings(
        width=args.width,
        height=args.height,
        fps=args.fps,
        pre_ms=args.pre_ms,
        post_ms=args.post_ms,
        exposure_us=args.exposure_us,
        gain=args.gain,
        rotate_180=args.rotate_180,
        auto_exposure=not args.fixed_exposure,
        auto_exposure_state_path=None,
        sensor_rows=args.camera_rows,
        history_ms=RADAR_START_HISTORY_MS if args.ops243_self_trigger else 0.0,
    )
    motion_settings = MotionTriggerSettings(
        roi=args.roi,
        min_fraction=args.min_fraction,
        min_delta=args.min_delta,
        cooldown_s=args.cooldown,
    )
    if args.trigger == "ball":
        trigger = BallLeavesTrigger(motion_settings)
    else:
        trigger = MotionTrigger(motion_settings)
    radar_monitor = radar_watchdog = ball_sizes = ops_club_speed = preview = None
    camera_launch = case_pitch = None
    worker_holder: dict[str, TriggerWorker] = {}
    ti_supervisor = None
    if args.iwr6843:
        if args.ops243_club_speed:
            ops_club_speed = start_ops243(args, session_dir, worker_holder)
            if kiosk_status is not None:
                kiosk_status.speed_radar_ok = lambda: ops_club_speed.enabled
        if sound:
            radar_monitor, calibration = start_radar(
                args,
                session_dir,
                trigger_observers=[sound_trigger(worker_holder, kiosk_status, ops_club_speed)],
                status_callback=None if kiosk_status is None else rearm_notice(kiosk_status),
            )
        else:
            switch, calibration, ti_supervisor = supervise_radar(args, session_dir, kiosk_status)
            # pylint: disable-next=import-outside-toplevel
            from openflight.iwr6843.readout_queue import ReadoutQueue

            # A swing in the TI's readout gets the camera (and the OPS243 when it
            # is ready) instead of vanishing (ReadoutQueue). It stands in front of
            # the supervised radar, so it holds whichever monitor that has.
            radar_monitor = ReadoutQueue(switch, log=print)
        if kiosk_status is not None:
            kiosk_status.radar_busy = lambda: radar_monitor.capture_busy
            if ops_club_speed is not None:
                kiosk_status.speed_radar_armed = lambda: ops_club_speed.armed
        ball_sizes = BallSizes()
        if not args.no_camera_launch:
            camera_launch = CameraLaunchReader(args, ball_sizes)
            aim = camera_launch.aim
            print(
                "Camera launch on; straight line "
                + (
                    f"set ({aim.method}, target {aim.target_yaw_deg:+.2f} deg)"
                    + (
                        ", in doubt since the picture changed: the first full swings' balls"
                        " give it until its own picture is back"
                        if aim.line_in_doubt
                        else ""
                    )
                    if aim.target_yaw_deg is not None
                    else "not set: sideways stays on the radar's zero"
                )
            )
        case_pitch = CasePitch(args.pitch_axis) if args.pitch_axis else None
        radar_watchdog = RadarWatchdog(
            functools.partial(
                RadarWorker,
                radar_monitor,
                calibration,
                args=args,
                outdir=session_dir,
                ball_sizes=ball_sizes,
                case_pitch=case_pitch,
                kiosk_status=kiosk_status,
                camera_launch=camera_launch,
                ops_club_speed=ops_club_speed,
            ),
            kiosk_status,
        )
        geometry = "no --tee-m: ball speed only" if args.tee_m is None else f"tee {args.tee_m} m"
        if ti_supervisor is None:
            print(f"TI radar armed on {radar_monitor.port} ({geometry})")
        else:
            print(f"TI radar starting in the background ({geometry})")
        if sound:
            print(f"Sound trigger on GPIO {args.sound_pin}: the strike starts each reading")
            if radar_monitor.trigger_input_active:
                print(
                    f"WARNING: GPIO {args.sound_pin} is already high with no swing. The sound "
                    "sensor's GATE is stuck on (R17 missing or too large at 3.3 V, or it is "
                    "too sensitive), so no strike can trigger until it drops."
                )
    runtime = CameraCaptureRuntime(
        output_dir=session_dir,
        settings=settings,
        use_gpio_trigger=False,
        frame_listener=lambda frame: worker_holder["worker"].listen(frame),
        listener_fps=TRIGGER_FPS,
    )
    worker = TriggerWorker(
        runtime,
        trigger,
        roi=args.roi,
        outdir=session_dir,
        calibrate=args.calibrate,
        on_trigger=(
            radar_trigger(radar_monitor, kiosk_status, ops_club_speed)
            if radar_monitor and not sound
            else None
        ),
        motion_triggers=not sound,
        gate_state=(lambda: radar_monitor.trigger_input_active) if sound else None,
    )
    worker.on_radar_start = getattr(radar_monitor, "radar_started", None)
    worker_holder["worker"] = worker
    if kiosk_status is not None and not sound:
        # Ready waits for the camera's cooldown too, not only the radars.
        kiosk_status.camera_armed = lambda: worker.camera_armed
    if radar_monitor is not None and hasattr(radar_monitor, "clock_moved"):
        # a step forgets the last edge (the echo check is on the monotonic clock anyway)
        clock_notes.on_jump = lambda _jump: radar_monitor.clock_moved()

    if radar_watchdog is not None:
        radar_watchdog.start()
    runtime.start()
    if ti_supervisor is not None:
        # After the camera, so swings record while the TI is brought up.
        ti_supervisor.start()
    status = runtime.auto_exposure_status()
    print(
        f"Camera armed at {args.width}x{runtime.settings.sensor_height}, "
        f"{runtime.settings.fps:.0f} fps requested, "
        f"{runtime.settings.exposure_us}us x{runtime.settings.gain:g} "
        f"({status.get('status')}: {status.get('message')})"
    )
    if runtime.full_frame_reason is not None:
        print(f"CAMERA: fast mode off, full picture instead: {runtime.full_frame_reason}")
    aim_check = (
        None
        if camera_launch is None
        else AimCheck(
            camera_launch.aim,
            runtime,
            case_pitch=case_pitch,
            calibration_file=CalibrationFile(args.camera_geometry),
            geometry=lambda: camera_launch.geometry(None),
        )
    )
    preview = start_preview_server(
        runtime, args.preview_port, case_pitch=case_pitch, aim_check=aim_check
    )
    print(f"Swing away. Clips go to {session_dir}; Ctrl-C to stop.")
    worker.start()
    if kiosk_status is not None:
        kiosk_status.ready()
    started = time.monotonic()
    saved = 0
    try:
        while True:
            if args.captures and saved >= args.captures:
                break
            if args.duration and time.monotonic() - started >= args.duration:
                break
            if radar_watchdog is not None:
                # a radar thread that ended or hangs is shown and replaced
                radar_watchdog.check()
            capture = runtime.capture_for_shot(None, timeout_s=0.5)
            if capture is None:
                continue
            if not capture.valid:
                print(f"clip failed to save: {capture.error}")
                continue
            saved += 1
            if ball_sizes is not None:
                try:
                    check_saved_clip(
                        capture.path, capture.trigger_timestamp, ball_sizes, camera_launch
                    )
                except Exception as error:  # pylint: disable=broad-exception-caught
                    # the camera loop must go on: this swing's clip check can't tell
                    print(f"CAMERA: clip check of {Path(capture.path).name} failed: {error!r}")
                    ball_sizes.add(
                        capture.trigger_timestamp,
                        None,
                        clip_path=capture.path,
                        check={"left": False, "verdict": "unknown", "note": "check failed"},
                    )
            peak = save_contact_sheet(Path(capture.path), args.roi)
            sync_soon(Path(capture.path) / "sheet.jpg")
            where = "" if peak is None else f", biggest change at frame {peak:+d} from the trigger"
            print(f"clip {saved}: {describe(capture)}{where} -> {capture.path}")
    except KeyboardInterrupt:
        pass
    finally:
        worker.stop_event.set()
        if preview is not None:
            preview.close()
        runtime.stop()
        if radar_watchdog is not None:
            radar_watchdog.stop(timeout=2.0)
        if radar_monitor is not None:
            radar_monitor.stop()
        if ti_supervisor is not None and ti_supervisor.is_alive():
            ti_supervisor.join(timeout=10.0)
        restore = getattr(getattr(ti_supervisor, "power", None), "restore", None)
        if restore is not None:
            restored = restore()  # never leave the TI's port off behind us
            if restored:
                print(f"TI radar: {restored}")
        if ops_club_speed is not None:
            ops_club_speed.stop()
        if kiosk_status is not None:
            kiosk_status.close()
        wait_for_sync(5.0)
        clock_notes.finish()
    print(f"{saved} clip(s), {worker.triggers} trigger(s), {worker.dropped} frame(s) dropped")
    if ops_club_speed is not None and ops_club_speed.rearm_times:
        print(ops_club_speed.rearm_summary())
        print(ops_club_speed.overload_summary())
    if worker.radar_starts:
        print(f"{worker.radar_starts} recording(s) started by the speed radar alone")
    if worker.near_misses:
        print(f"{worker.near_misses} near miss(es), in {NEAR_MISS_LOG}")
    busy_swings = getattr(radar_monitor, "busy_swings", 0)
    if busy_swings:
        print(f"{busy_swings} swing(s) came during a TI readout: measured without the TI")
    return 0


if __name__ == "__main__":
    sys.exit(main())
