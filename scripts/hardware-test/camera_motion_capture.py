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
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, NamedTuple

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

import numpy as np  # noqa: E402

from openflight.camera import lens as camera_lens  # noqa: E402
from openflight.camera.aim import (  # noqa: E402
    FULL_SWING_MIN_MPH,
    AimReading,
    AimSetError,
    CameraAim,
    ball_bearing_deg,
)
from openflight.camera.ball_leaves_trigger import BallLeavesTrigger  # noqa: E402
from openflight.camera.ball_size import measure_ball_in_clip  # noqa: E402
from openflight.camera.capture_runtime import (  # noqa: E402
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
    find_resting_ball,
    finish_launch,
    finish_launch_without_speed,
    load_clip,
    prepare_launch,
)
from openflight.camera.motion_trigger import (  # noqa: E402
    MotionTrigger,
    MotionTriggerSettings,
)
from openflight.camera.self_geometry import (  # noqa: E402
    CalibrationFile,
    auto_height,
)
from openflight.camera.aim_view import aim_view  # noqa: E402
from openflight.camera.square_level import aim_report, level_report  # noqa: E402
from openflight.clubs.physics import get_club_physics  # noqa: E402
from openflight.durable import sync_soon, wait_for_sync  # noqa: E402
from openflight.ops243_club_speed import ball_tolerance_mph, club_type_of  # noqa: E402
from openflight.selection_history import MAX_SWING_AGE_S  # noqa: E402


def parse_roi(value: str) -> tuple[float, float, float, float]:
    """x,y,width,height as fractions of the frame."""
    parts = [float(part) for part in value.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("--roi needs x,y,width,height fractions")
    return tuple(parts)  # type: ignore[return-value]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=400)
    parser.add_argument("--fps", type=float, default=240.0)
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
    with np.load(clip_dir / "frames.npz") as archive:
        frames = archive["frames"]
        trigger_index = int(archive["pre_trigger_count"]) - 1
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
        # Freeze the radar first: its ring is only ~72 ms long.
        if self.on_trigger is not None:
            self.on_trigger(time.time())
        if self.runtime.notify_trigger():
            self.triggers += 1
            reason = getattr(self.trigger, "last_reason", "")
            why = f", {reason}" if reason else ""
            print(f"TRIGGER #{self.triggers}: {sample.fraction:.1%} of the zone changed{why}")
        else:
            print("trigger ignored: previous clip still saving")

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


def phantom_reason(record: dict) -> str | None:
    """Why this swing's radar ball is no strike, from the camera and the OPS243; None to post it.

    The TI radar finds fast lines with no strike in them: on 2026-11-29 three
    were posted from triggers at address (84, 99 and 95 mph) while the ball sat
    still. The camera's fit then says the ball stayed, or that it saw no ball
    leave. Only a speed radar that read the same ball overrules it (a strike the
    camera missed). Without an OPS243 on the rig, only "stayed" holds a shot
    back: "not seen" also covers a dark or hidden ball.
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
        isinstance(ops_ball, (int, float))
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
        target_yaw = aim.target_yaw_deg if aim.usable else 0.0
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

    def prepare(self, clip_path: Path | str, ball_xy: tuple[float, float] | None) -> None:
        """Start a saved clip's speed-independent fit work now, while the radar
        reads out, so only the flight search waits for the ball speed.

        ``apply`` picks the result up for this clip; for a clip never prepared
        (the replay tool, or one evicted) it prepares the clip itself, with
        the same result."""
        path = Path(clip_path)
        future = self._preparer.submit(self._prepare_clip, path, ball_xy)
        with self._prepared_lock:
            self._prepared[path] = future
            while len(self._prepared) > PREPARED_KEEP:
                self._prepared.pop(next(iter(self._prepared)))

    def _prepare_clip(self, path: Path, ball_xy: tuple[float, float] | None) -> PreparedClip:
        frames, stamps, trigger_index = load_clip(path)
        return prepare_launch(
            frames, stamps, trigger_index, focal_px=self.args.camera_focal_px, ball_hint=ball_xy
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
        return self._prepare_clip(clip.clip_path, clip.ball_xy)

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
        sand-wedge chips in a minute rested 60 px apart, the monitor still)."""
        prepared = self._prepared_clip(clip)
        quiet_mean = prepared.quiet_mean
        if quiet_mean is None:  # a malformed clip; the fit says which way
            quiet_mean = prepared.frames[:QUIET_FRAMES].astype(np.float32).mean(axis=0)
        ball = prepared.ball if full_swing else None
        # the resting ball's spot measures a turn of the monitor the scene missed
        aim = self.aim.read(quiet_mean, ball=None if ball is None else (ball.u, ball.v))
        geometry, record["camera_geometry"] = self.swing_geometry(
            rig, prepared.ball, quiet_mean.shape, case_pitch_deg, case_roll_deg
        )
        # standing behind the ball, the line through it is straight (aim.py)
        bearing = resting_ball_bearing(geometry, quiet_mean.shape, prepared.ball)
        if bearing is not None:
            record["ball_bearing_deg"] = round(bearing, 2)
        by_ball = self.aim.ball_line_reading(bearing, full_swing=full_swing)
        if by_ball is not None:
            aim = by_ball
        if self.aim.ball_line and full_swing and prepared.ball is not None:
            self.aim.remember_ball_px((prepared.ball.u, prepared.ball.v))
        return prepared, aim, geometry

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
        clip = self.ball_sizes.clip_near(capture.trigger_timestamp)
        if clip is None or clip.clip_path is None:
            record["camera_launch"] = "no clip"
            return payload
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
            if camera.accepted:  # for Setup's one-tap "Set straight"
                self.aim.remember_swing(camera.hla_axis_deg, speed_mps / 0.44704, aim)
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
        except Exception as error:  # pylint: disable=broad-exception-caught
            print(f"CAMERA #{capture.sequence}: launch fit failed: {error}")
            record["camera_launch"] = f"failed: {error}"
            return payload
        record["camera_launch"] = merged["camera_launch"]
        print(f"CAMERA #{capture.sequence}: {camera_line(merged)}")
        return merged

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
    ) -> None:
        """Remember one clip's result, including that it found no ball."""
        item = ClipBall(
            trigger_timestamp,
            diameter_px,
            None if clip_path is None else Path(clip_path),
            ball_xy,
        )
        with self._lock:
            self._items.append(item)

    def clip_near(self, timestamp: float, tolerance_s: float = 1.0) -> ClipBall | None:
        """The clip triggered closest to ``timestamp``, within the tolerance."""
        with self._lock:
            items = [
                item
                for item in self._items
                if abs(item.trigger_timestamp - timestamp) <= tolerance_s
            ]
        if not items:
            return None
        return min(items, key=lambda item: abs(item.trigger_timestamp - timestamp))

    def near(self, timestamp: float, tolerance_s: float = 1.0) -> float | None:
        """The width from the clip triggered closest to ``timestamp``, if any."""
        clip = self.clip_near(timestamp, tolerance_s)
        return None if clip is None else clip.diameter_px

    def left_near(self, timestamp: float, tolerance_s: float = 1.0) -> bool | None:
        """Whether the clip triggered with this swing saw a ball leave; None without a clip."""
        clip = self.clip_near(timestamp, tolerance_s)
        return None if clip is None else clip.diameter_px is not None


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


def swing_age_s(trigger_timestamp: float) -> float | None:
    """Seconds since the swing, or None when the clock was set in between."""
    age = time.time() - trigger_timestamp
    return round(age, 3) if 0 <= age <= MAX_SWING_AGE_S else None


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
        """
        self._reports.put({"state": "ready", "result": result, "reason": reason})

    def rearmed(self, completed_timestamp: float | None = None) -> None:
        """The TI's readout is over: Ready once the camera and the speed radar
        can take a swing too.

        ``completed_timestamp`` (the end of the readout) times the re-arm for
        the next countdown, and marks the Ready as ``pending``: the swing's
        result is still coming. Without it nothing is timed or pending."""
        report = {"state": "ready", "result": None, "_completed": completed_timestamp}
        if completed_timestamp is not None:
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
            return {**report, "result": held["result"], "reason": held.get("reason")}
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
        """Send one report; False when the kiosk did not take it."""
        if self.speed_radar_ok is not None:
            report = {**report, "speed_radar_ok": bool(self.speed_radar_ok())}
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
        ops_deadline = time.monotonic() + REARM_WAIT_S
        moot = False
        while not (
            self._camera_ready() and (self._speed_radar_ready() or time.monotonic() >= ops_deadline)
        ):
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
                if self._state is None or time.monotonic() - last_post < self.heartbeat_s:
                    continue
                report = {"state": self._state, "_heartbeat": True}
            if report["state"] == "ready" and not report.get("_heartbeat"):
                report = self._settle_ready(report)
                if report is None:
                    continue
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
            completed = getattr(capture, "completed_timestamp", None)
            queued_s = 0.0 if completed is None else max(0.0, time.time() - completed)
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

    def run(self) -> None:
        while not self.stop_event.is_set():
            capture = self.monitor.capture_for_shot(None, timeout_s=0.5)
            if capture is None:
                continue
            try:
                self.handle(capture)
            except Exception:  # pylint: disable=broad-exception-caught
                # One swing lost; this thread must live, or every later one is too.
                print(f"RADAR #{capture.sequence}: this swing failed, on to the next")
                traceback.print_exc()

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
        With no clip (camera off, or later than the wait), nothing is held.
        """
        return self.camera_verdict(capture, sleep=sleep, clock=clock) is False

    def camera_verdict(self, capture, *, sleep=time.sleep, clock=time.monotonic) -> bool | None:
        """Whether this swing's clip saw the ball leave; None with no clip or no check."""
        if self.ball_sizes is None or getattr(self.args, "no_camera_confirm", False):
            return None
        deadline = clock() + CAMERA_CONFIRM_WAIT_S
        while True:
            left = self.ball_sizes.left_near(capture.trigger_timestamp)
            if left is not None or clock() >= deadline:
                return left
            sleep(0.05)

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
        """
        ops = getattr(self, "ops_club_speed", None)
        near = getattr(ops, "near", None)
        heard = near(capture.trigger_timestamp) if near is not None else None
        ops_ball = getattr(heard, "ball_speed_mph", None)
        track = getattr(measurement, "track", None)
        ti_ball = ball_speed(measurement) if track is not None and measurement.ball_found else None
        speed, basis = None, None
        for candidate, name in ((ops_ball, "speed radar"), (ti_ball, "TI radar")):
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
        record["unsure_hit"] = {"ball_speed_mph": speed, "basis": basis}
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
        measurement.quality = "low"
        measurement.confirmed_by = "speed radar and camera"
        return True

    def club_for(self, capture) -> str | None:
        """The kiosk's club when this swing was made, if it can be read, else --club."""
        if self.args.club_from:
            club = kiosk_club(self.args.club_from, swing_age_s(capture.trigger_timestamp))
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
        chip = evidence is not None and getattr(evidence, "chip", False)
        short_ball = getattr(evidence, "short_ball_mph", None)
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
            return self.camera_timed_strike(
                capture,
                club,
                record,
                check,
                geometry=geometry,
                case_pitch_deg=case_pitch_deg,
                case_roll_deg=case_roll_deg,
            )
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
        speed = round(speed, 1)
        check.update({"ball_speed_mph": speed, "ball_speed_source": source, "basis": basis})
        print(
            f"RADAR #{capture.sequence}: strike kept, the camera saw the ball leave and the"
            f" speed radar saw the swing: ball {speed:.1f} mph ({basis})"
        )
        if source == "radar":
            # already carries the camera's reading
            return self.strike_club_speed(capture, held_payload, speed, club, record)
        payload = self.strike_club_speed(
            capture, {"ball_speed_mph": speed, "ball_speed_source": source}, None, club, record
        )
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
        """Send one shot to the kiosk, log it and learn from it; returns "shot"."""
        if self.args.post_to:
            # The readout took seconds: the kiosk files the shot under the club and
            # player in play when the ball was hit, not the ones picked since.
            age_s = swing_age_s(capture.trigger_timestamp)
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

    def handle(self, capture) -> None:
        """Measure one capture, then tell the kiosk how it ended.

        The screen already said Ready when the radars re-armed (the TI
        monitor's status callback); this Ready carries the result."""
        result = "failed"
        self.missed_reason_last = None
        try:
            result = self.measure(capture)
        finally:
            if self.kiosk_status is not None:
                if capture.valid:
                    self.kiosk_status.learn_wait(capture.dump_duration_s)
                reason = self.missed_reason_last if result == "missed" else None
                if reason is None:
                    self.kiosk_status.ready(result)
                else:
                    self.kiosk_status.ready(result, reason)

    def measure_busy_swing(self, capture, club: str | None, record: dict, stages) -> str:
        """A swing the TI was too busy to read (``ReadoutQueue``): "shot", "no_ball" or "missed".

        The camera and the OPS243 measure it as they do a strike the TI missed
        (``camera_strike``). When they post nothing, the swing is called a
        miss unless the camera saw the resting ball stay put, and the screen
        says so: a real strike is never dropped without a word.
        """
        print(
            f"RADAR #{capture.sequence}: the TI radar was still reading the last swing;"
            " the camera and the speed radar measure this one"
        )
        record["error"] = capture.error
        record["readout_busy"] = True
        payload = self.camera_strike(capture, None, None, club, record)
        if "camera_strike" in record:
            stages.lap("strike")
        if payload is not None:
            return self.post(capture, payload, club, record, stages.total())
        sizes = self.ball_sizes
        left = None if sizes is None else sizes.left_near(capture.trigger_timestamp)
        if left is False:
            print(f"RADAR #{capture.sequence}: no strike in it, the camera saw the ball stay")
            return "no_ball"
        reason = self.missed_reason(capture)
        print(f"RADAR #{capture.sequence}: SWING MISSED: {reason}")
        record["missed"] = reason
        self.missed_reason_last = reason
        return "missed"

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

    def measure(self, capture) -> str:
        """Print and log one capture's result: "shot", "no_ball" or "failed"."""
        # pylint: disable=import-outside-toplevel
        from openflight.iwr6843.readout_queue import TI_BUSY_ERROR
        from openflight.iwr6843.shot import process_dump

        result = "failed"
        stages = self.Stages(capture)
        club = self.club_for(capture)
        camera_launch = getattr(self, "camera_launch", None)
        record = {
            "sequence": capture.sequence,
            "trigger_timestamp": capture.trigger_timestamp,
            "dump_s": round(capture.dump_duration_s, 2),
            "dump_path": str(capture.path) if capture.path else None,
            "tee_m": self.args.tee_m,
            "club": club,
        }
        if not capture.valid and capture.error == TI_BUSY_ERROR:
            result = self.measure_busy_swing(capture, club, record, stages)
        elif not capture.valid:
            print(f"RADAR #{capture.sequence}: capture failed: {capture.error}")
            record["error"] = capture.error
            payload = self.camera_strike(capture, None, None, club, record)
            if payload is not None:
                result = self.post(capture, payload, club, record, stages.total())
        else:
            case_pitch, case_roll = self.read_case_tilt()
            geometry = self.swing_geometry(capture, case_pitch)
            calibration = self.calibration_for(geometry)
            net_m = self.args.net_m if geometry is None else geometry.get("net_range_m")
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
                payload = self.camera_strike(
                    capture,
                    None,
                    None,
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
                            payload["ball_speed_mph"] if "ti_ball_overruled" in record else None
                        ),
                    )
                stages.lap("camera")
                payload = self.add_club_speed(capture, measurement, payload, club, record)
                stages.lap("club_speed")
                held = phantom_reason(record) if payload is not None else None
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
                result = (
                    "no_ball"
                    if payload is None
                    else self.post(capture, payload, club, record, stages.total())
                )
                if camera_launch is not None:
                    camera_launch.log_club(capture, record)
            # From the end of the readout to the measured result, and where it
            # went. Posting it to the kiosk (post_s) and the club log come after.
            record["analysis_s"] = round(stages.total(), 3)
            record["analysis_stages_s"] = stages.rounded()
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
    """

    def on_trigger(timestamp: float) -> bool:
        accepted = monitor.notify_trigger(timestamp)
        if accepted and ops_club_speed is not None:
            ops_club_speed.trigger(timestamp)
        if accepted and kiosk_status is not None:
            kiosk_status.measuring()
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

    def _level(self) -> dict | None:
        pitch, roll = (None, None) if self.case_pitch is None else self.case_pitch.read_tilt()
        calibration = None if self.calibration_file is None else self.calibration_file.get()
        return level_report(pitch, roll, calibration)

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
            reading = None
            bearing = None
            distance = None
            view = None
            if still is not None:
                resting = find_resting_ball(still[0])
                ball = None if resting is None else (resting.u, resting.v)
                reading = self.aim.peek(still[0], ball=ball)
                geometry = None if self.geometry is None else self.geometry()
                teed = None
                if geometry is not None and self.aim.ball_line:
                    distance = geometry.ball_distance_m
                    teed = find_resting_ball(still[0], hint=self._teed_ball_hint(still[0].shape))
                    bearing = resting_ball_bearing(geometry, still[0].shape, teed)
                by_ball = self.aim.ball_line_reading(bearing, full_swing=True, learn=False)
                if by_ball is not None:
                    reading = by_ball
                view = aim_view(self.aim, reading, geometry, still[0].shape, teed)
            body = aim_report(
                self.aim,
                reading,
                None if still is None else still[1],
                ball_bearing_deg=bearing,
                ball_distance_m=distance,
            )
            body["level"] = self._level()
            body["view"] = view
            self._cached = (now, body)
            return {**body, "age_s": 0.0, "stale": False}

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
            try:
                yaw, count = self.aim.set_from_swings(image)
            except AimSetError as error:
                return 409, _refused(error.reason, str(error), needed=error.needed)
            self._cached = None
        print(f"AIM: straight line set from {count} swings, {yaw:+.2f} deg from the camera axis")
        if self.aim.ball_line:  # a line set by hand is the line: the ball's is off
            self.aim.set_ball_line(False)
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


def start_radar(
    args: argparse.Namespace,
    session_dir: Path,
    trigger_observers: list[Callable[[float], None]] | None = None,
    status_callback: Callable[[str], None] | None = None,
):
    """Configure the TI radar; return (monitor, calibration).

    With --trigger camera the radar takes software triggers from the camera;
    with --trigger sound it listens to the sound sensor's GATE on --sound-pin.
    ``status_callback`` hears the monitor's ready/measuring/offline changes.
    """
    # pylint: disable=import-outside-toplevel
    from openflight.iwr6843.calibration import Calibration
    from openflight.iwr6843.calibration_session import clone_calibration
    from openflight.iwr6843.monitor import IWR6843CaptureMonitor

    calibration = clone_calibration(
        Calibration.load(str(args.iwr6843_cal)),
        tee_range_m=args.tee_m,
        tilt_deg=args.tilt_deg,
        radar_height_m=args.radar_height_m,
        ball_height_m=args.ball_height_m,
    )
    sound = args.trigger == "sound"
    monitor = IWR6843CaptureMonitor(
        config_path=args.iwr6843_config,
        output_dir=session_dir / "iwr6843",
        port=args.iwr6843_port,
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


# How often a speed radar that does not answer is tried again.
OPS_RETRY_S = 10.0


def start_ops243(args: argparse.Namespace, session_dir: Path):
    """Start the OPS243 club-speed worker. It connects in the background; a
    missing or silent radar prints one warning, shows on the kiosk and is tried
    again every OPS_RETRY_S while the recorder runs on."""
    # pylint: disable=import-outside-toplevel
    from openflight.ops243_club_speed import OPS243ClubSpeed

    ops = OPS243ClubSpeed(
        args.ops243_port,
        pre_trigger_segments=args.ops243_pre_trigger_segments,
        transmit_power=args.ops243_transmit_power,
        save_path=session_dir / "ops243.jsonl",
        retry_s=OPS_RETRY_S,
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
    if args.iwr6843:
        try:
            args.iwr6843_port = wait_for_radar(args, kiosk_status)
        except KeyboardInterrupt:
            if kiosk_status is not None:
                kiosk_status.close()
            return 0
    # Named after the wait, so a session folder holds what was recorded.
    session_dir = args.outdir / time.strftime("%Y%m%d_%H%M%S")
    session_dir.mkdir(parents=True, exist_ok=True)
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
    radar_monitor = radar_worker = ball_sizes = ops_club_speed = preview = None
    camera_launch = case_pitch = None
    worker_holder: dict[str, TriggerWorker] = {}
    sound = args.trigger == "sound"
    if args.iwr6843:
        if args.ops243_club_speed:
            ops_club_speed = start_ops243(args, session_dir)
            if kiosk_status is not None:
                kiosk_status.speed_radar_ok = lambda: ops_club_speed.enabled
        radar_monitor, calibration = start_radar(
            args,
            session_dir,
            trigger_observers=(
                [sound_trigger(worker_holder, kiosk_status, ops_club_speed)] if sound else None
            ),
            status_callback=None if kiosk_status is None else rearm_notice(kiosk_status),
        )
        if not sound:
            # pylint: disable-next=import-outside-toplevel
            from openflight.iwr6843.readout_queue import ReadoutQueue

            # A swing in the TI's readout gets the camera (and the OPS243 when it
            # is ready) instead of vanishing (ReadoutQueue).
            radar_monitor = ReadoutQueue(radar_monitor, log=print)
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
                    if aim.target_yaw_deg is not None
                    else "not set: sideways stays on the radar's zero"
                )
            )
        case_pitch = CasePitch(args.pitch_axis) if args.pitch_axis else None
        radar_worker = RadarWorker(
            radar_monitor,
            calibration,
            args=args,
            outdir=session_dir,
            ball_sizes=ball_sizes,
            case_pitch=case_pitch,
            kiosk_status=kiosk_status,
            camera_launch=camera_launch,
            ops_club_speed=ops_club_speed,
        )
        geometry = "no --tee-m: ball speed only" if args.tee_m is None else f"tee {args.tee_m} m"
        print(f"TI radar armed on {radar_monitor.port} ({geometry})")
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
    worker_holder["worker"] = worker
    if kiosk_status is not None and not sound:
        # Ready waits for the camera's cooldown too, not only the radars.
        kiosk_status.camera_armed = lambda: worker.camera_armed

    if radar_worker is not None:
        radar_worker.start()
    runtime.start()
    status = runtime.auto_exposure_status()
    print(
        f"Camera armed at {args.width}x{args.height}, {args.fps:.0f} fps requested, "
        f"{runtime.settings.exposure_us}us x{runtime.settings.gain:g} "
        f"({status.get('status')}: {status.get('message')})"
    )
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
            capture = runtime.capture_for_shot(None, timeout_s=0.5)
            if capture is None:
                continue
            if not capture.valid:
                print(f"clip failed to save: {capture.error}")
                continue
            saved += 1
            if ball_sizes is not None:
                ball = measure_ball_in_clip(capture.path)
                ball_xy = (ball.x, ball.y) if ball else None
                ball_sizes.add(
                    capture.trigger_timestamp,
                    ball.diameter_px if ball else None,
                    clip_path=capture.path,
                    ball_xy=ball_xy,
                )
                if camera_launch is not None:
                    camera_launch.prepare(capture.path, ball_xy)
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
        if radar_worker is not None:
            radar_worker.stop_event.set()
            radar_worker.join(timeout=2.0)
        if radar_monitor is not None:
            radar_monitor.stop()
        if ops_club_speed is not None:
            ops_club_speed.stop()
        if kiosk_status is not None:
            kiosk_status.close()
        wait_for_sync(5.0)
    print(f"{saved} clip(s), {worker.triggers} trigger(s), {worker.dropped} frame(s) dropped")
    if ops_club_speed is not None and ops_club_speed.rearm_times:
        print(ops_club_speed.rearm_summary())
    busy_swings = getattr(radar_monitor, "busy_swings", 0)
    if busy_swings:
        print(f"{busy_swings} swing(s) came during a TI readout: measured without the TI")
    return 0


if __name__ == "__main__":
    sys.exit(main())
