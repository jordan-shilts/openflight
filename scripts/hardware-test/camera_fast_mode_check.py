#!/usr/bin/env python3
"""Can this camera run its fast mode steadily, with the picture in the right place?

Stop the swing recorder first (it owns the camera). Nobody hits during the check.
It runs the usual 640x400 picture for half a minute, then the fast one, with the
recorder's own ball trigger watching and a clip saved every few seconds, and prints
PASS or FAIL for each of:

- the usual 640x400 picture still runs at its usual rate, with no frame missed;
- the driver has the fast mode;
- the delivered rate is at least --min-fps;
- no frame was missed, and the trigger dropped none;
- every saved clip is whole;
- the picture sits where the usual one does (a shifted strip would shift every angle).

    uv run --no-project --python /usr/bin/python3 python \\
        scripts/hardware-test/camera_fast_mode_check.py --rotate-180

The clips and result.json stay on this machine. The exit code is 0 only on PASS.
"""

from __future__ import annotations

import argparse
import json
import queue
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from openflight.camera.ball_leaves_trigger import BallLeavesTrigger  # noqa: E402
from openflight.camera.capture_runtime import (  # noqa: E402
    FAST_MODE_ROWS,
    CameraCaptureRuntime,
    CameraCaptureSettings,
)

MAX_SHIFT_PX = 0.5
SEARCH_PX = 12
# The full picture asked for at 240 delivers about 230.
MIN_USUAL_FPS = 225.0
MIN_MATCH = 0.8
TRIGGER_FPS = 240.0


def picture_shift(usual: np.ndarray, fast: np.ndarray, rows: tuple[int, int]):
    """How far the fast picture sits from the usual one: (rows, columns, match 0-1).

    Both are full-height means of a still scene. Edges are compared, not
    brightness, so a light that changed between the two does not matter.
    """

    def edges(image):
        across = np.gradient(image.astype(np.float64), axis=1)
        down = np.gradient(image.astype(np.float64), axis=0)
        return down, across

    first, count = rows
    pad = SEARCH_PX + 2
    top, bottom = first + pad, first + count - pad
    here = [e[top:bottom, pad:-pad] for e in edges(fast)]
    there = edges(usual)
    size = np.sqrt(sum(float((e**2).sum()) for e in here))
    scores = np.zeros((2 * SEARCH_PX + 1, 2 * SEARCH_PX + 1))
    width = usual.shape[1]
    for i, dy in enumerate(range(-SEARCH_PX, SEARCH_PX + 1)):
        for j, dx in enumerate(range(-SEARCH_PX, SEARCH_PX + 1)):
            cut = [e[top - dy : bottom - dy, pad - dx : width - pad - dx] for e in there]
            norm = np.sqrt(sum(float((e**2).sum()) for e in cut)) * size
            if norm > 0:
                scores[i, j] = sum(float((a * b).sum()) for a, b in zip(here, cut)) / norm
    i, j = np.unravel_index(int(np.argmax(scores)), scores.shape)

    def peak(line, k):
        if not 0 < k < len(line) - 1:
            return 0.0
        bend = line[k - 1] - 2 * line[k] + line[k + 1]
        return 0.0 if bend == 0 else 0.5 * (line[k - 1] - line[k + 1]) / bend

    return (
        i - SEARCH_PX + peak(scores[:, j], i),
        j - SEARCH_PX + peak(scores[i], j),
        float(scores[i, j]),
    )


class TriggerLoad(threading.Thread):
    """The recorder's ball trigger on its own thread, as it runs during play."""

    def __init__(self):
        super().__init__(daemon=True)
        self.frames: queue.Queue = queue.Queue(maxsize=256)
        self.trigger = BallLeavesTrigger()
        self.dropped = 0
        self.seen = 0
        self.stopping = threading.Event()

    def listen(self, frame) -> None:
        """Camera thread: hand the frame over without waiting."""
        try:
            self.frames.put_nowait(frame.image)
        except queue.Full:
            self.dropped += 1

    def run(self) -> None:
        while not self.stopping.is_set():
            try:
                image = self.frames.get(timeout=0.5)
            except queue.Empty:
                continue
            self.trigger.feed(image)
            self.seen += 1


def mean_picture(runtime, count: int = 60, timeout_s: float = 5.0) -> np.ndarray:
    """The average of the next ``count`` different frames."""
    total, stamps = None, set()
    deadline = time.monotonic() + timeout_s
    while len(stamps) < count and time.monotonic() < deadline:
        frame = runtime.latest_frame()
        if frame is None or frame.sensor_timestamp_ns in stamps:
            time.sleep(0.001)
            continue
        stamps.add(frame.sensor_timestamp_ns)
        image = frame.image.astype(np.float64)
        total = image if total is None else total + image
    if total is None:
        raise RuntimeError("the camera gave no frames")
    return total / len(stamps)


def judge(result: dict, *, min_fps: float) -> list[tuple[str, bool, str]]:
    """Every check as (name, passed, what was seen)."""
    reason = result["full_frame_reason"]
    usual = result["usual"]
    checks = [
        (
            "usual mode",
            usual["fps"] >= MIN_USUAL_FPS and usual["gaps"] == 0,
            f"{usual['fps']:.1f} a second, {usual['gaps']} missed of {usual['frames']}",
        )
    ]
    checks += [("fast mode", reason is None, reason or "the driver has it")]
    if reason is not None:
        return checks
    dy, dx, match = result["shift"]
    clips = result["clips"]
    whole = [c for c in clips if c["error"] is None and c["gaps"] == 0]
    return checks + [
        ("rate", result["fps"] >= min_fps, f"{result['fps']:.1f} a second"),
        ("missed frames", result["gaps"] == 0, f"{result['gaps']} of {result['frames']}"),
        ("trigger drops", result["trigger_dropped"] == 0, str(result["trigger_dropped"])),
        (
            "saved clips",
            len(whole) == len(clips) == result["clips_asked"],
            f"{len(whole)} whole of {result['clips_asked']}",
        ),
        (
            "picture position",
            match >= MIN_MATCH and max(abs(dy), abs(dx)) <= MAX_SHIFT_PX,
            f"{dy:+.2f} rows, {dx:+.2f} columns (match {match:.2f})",
        ),
    ]


def parse_args(argv=None) -> argparse.Namespace:
    """Command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--first-row", type=int, default=FAST_MODE_ROWS[0])
    parser.add_argument("--rows", type=int, default=FAST_MODE_ROWS[1])
    parser.add_argument("--fps", type=float, default=480.0, help="Rate to ask for")
    parser.add_argument("--min-fps", type=float, default=455.0, help="Rate to accept")
    parser.add_argument("--seconds", type=float, default=300.0)
    parser.add_argument("--usual-seconds", type=float, default=30.0)
    parser.add_argument("--clip-every-s", type=float, default=10.0)
    parser.add_argument("--exposure-us", type=int, default=1250)
    parser.add_argument("--gain", type=float, default=16.0)
    parser.add_argument("--rotate-180", action="store_true")
    parser.add_argument("--outdir", type=Path, default=None)
    return parser.parse_args(argv)


def run_fast(args, outdir: Path, common: dict, usual: np.ndarray) -> dict:
    """Run the fast mode for the asked time and say what happened."""
    load = TriggerLoad()
    runtime = CameraCaptureRuntime(
        output_dir=outdir,
        settings=CameraCaptureSettings(
            fps=args.fps, post_ms=100.0, sensor_rows=(args.first_row, args.rows), **common
        ),
        use_gpio_trigger=False,
        frame_listener=load.listen,
        listener_fps=TRIGGER_FPS,
    )
    clips, asked = [], 0
    load.start()
    runtime.start()
    try:
        if runtime.full_frame_reason is not None:
            return {"full_frame_reason": runtime.full_frame_reason}
        shift = picture_shift(usual, mean_picture(runtime), runtime.settings.sensor_rows)
        end = time.monotonic() + args.seconds
        while time.monotonic() < end:
            time.sleep(min(args.clip_every_s, max(0.0, end - time.monotonic())))
            if not runtime.notify_trigger():
                continue
            asked += 1
            clip = runtime.capture_for_shot(None, timeout_s=5.0)
            if clip is not None:
                clips.append(
                    {
                        "error": clip.error,
                        "gaps": clip.metadata.get("gap_count"),
                        "fps": clip.metadata.get("delivered_fps"),
                        "save_ms": clip.metadata.get("save_time_ms"),
                    }
                )
        rate = runtime.frame_rate()
    finally:
        runtime.stop()
        load.stopping.set()
    return {
        "full_frame_reason": None,
        **rate,
        "trigger_seen": load.seen,
        "trigger_dropped": load.dropped,
        "clips_asked": asked,
        "clips": clips,
        "shift": shift,
    }


def main(argv=None) -> int:
    """Run both modes and print the verdict."""
    args = parse_args(argv)
    outdir = args.outdir or Path(tempfile.mkdtemp(prefix="camera-fast-mode-"))
    common = {
        "width": 640,
        "height": 400,
        "exposure_us": args.exposure_us,
        "gain": args.gain,
        "rotate_180": args.rotate_180,
        "auto_exposure": False,
    }
    usual_runtime = CameraCaptureRuntime(
        output_dir=outdir,
        settings=CameraCaptureSettings(fps=240.0, **common),
        use_gpio_trigger=False,
    )
    usual_runtime.start()
    try:
        usual = mean_picture(usual_runtime)
        time.sleep(args.usual_seconds)
        usual_rate = usual_runtime.frame_rate()
    finally:
        usual_runtime.stop()
    result = {"usual": usual_rate, **run_fast(args, outdir, common, usual)}
    checks = judge(result, min_fps=args.min_fps)
    for name, passed, seen in checks:
        print(f"{'PASS' if passed else 'FAIL'}  {name}: {seen}")
    passed = all(ok for _name, ok, _seen in checks)
    (outdir / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"{'PASS' if passed else 'FAIL'}: details in {outdir / 'result.json'}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
