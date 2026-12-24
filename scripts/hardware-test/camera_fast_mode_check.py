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

A missed frame is listed with when it happened, how late its neighbours reached this
program, and what was running (a clip being saved, Python's garbage collector).
``--probe-seconds 60`` first runs the fast mode with the usual few camera buffers,
with and without clips, to show where frames go missing. Those runs are not judged.

The clips and result.json stay on this machine. The exit code is 0 only on PASS.
"""

from __future__ import annotations

import argparse
import gc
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
    FULL_FRAME_BUFFERS,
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
    parser.add_argument(
        "--probe-seconds",
        type=float,
        default=0.0,
        help="Also run this long with the usual few buffers, to find lost frames",
    )
    parser.add_argument("--clip-every-s", type=float, default=10.0)
    parser.add_argument("--exposure-us", type=int, default=1250)
    parser.add_argument("--gain", type=float, default=16.0)
    parser.add_argument("--rotate-180", action="store_true")
    parser.add_argument("--outdir", type=Path, default=None)
    return parser.parse_args(argv)


class PauseLog:
    """When Python's garbage collector held everything up, as (start_ns, end_ns)."""

    def __init__(self):
        self.pauses: list[tuple[int, int]] = []
        self._started = 0

    def __call__(self, phase, _info) -> None:
        now = time.monotonic_ns()
        if phase == "start":
            self._started = now
        elif now - self._started > 1_000_000:
            self.pauses.append((self._started, now))


def explain_gaps(gaps, started_ns: int, saving, pauses) -> list[dict]:
    """Each gap with its time in the run and what ran in the 50 ms up to its end."""

    def during(spans, end_ns):
        return any(a <= end_ns and b >= end_ns - 50_000_000 for a, b in spans)

    return [
        {
            "at_s": round((g.sensor_timestamp_ns - started_ns) / 1e9, 3),
            "lost": g.frames_lost,
            "late_before_ms": round(g.late_before_ms, 1),
            "late_after_ms": round(g.late_after_ms, 1),
            "saving": during(saving, g.sensor_timestamp_ns),
            "gc": during(pauses, g.sensor_timestamp_ns),
        }
        for g in gaps
    ]


def gap_summary(result: dict) -> str:
    """One line on where a run's frames went missing."""
    gaps = result["gap_list"]
    if not gaps:
        return "no gaps"
    late = sorted(g["late_before_ms"] for g in gaps)
    return (
        f"{result['gaps']} gaps, {sum(g['lost'] for g in gaps)} frames: "
        f"{sum(g['saving'] for g in gaps)} while saving a clip, "
        f"{sum(g['gc'] for g in gaps)} in a garbage collection, "
        f"{sum(g['at_s'] < 5 for g in gaps)} in the first 5 s; the frame before was "
        f"{late[len(late) // 2]:.0f} ms late (median), {late[-1]:.0f} at most"
    )


def run_fast(
    args,
    outdir: Path,
    common: dict,
    usual: np.ndarray,
    *,
    seconds: float,
    buffers: int | None = None,
    save_clips: bool = True,
) -> dict:
    """Run the fast mode for the asked time and say what happened."""
    load = TriggerLoad()
    runtime = CameraCaptureRuntime(
        output_dir=outdir,
        settings=CameraCaptureSettings(
            fps=args.fps,
            post_ms=100.0,
            sensor_rows=(args.first_row, args.rows),
            buffer_count=buffers,
            **common,
        ),
        use_gpio_trigger=False,
        frame_listener=load.listen,
        listener_fps=TRIGGER_FPS,
    )
    clips, asked, saving = [], 0, []
    pauses = PauseLog()
    load.start()
    started_ns = time.monotonic_ns()
    gc.callbacks.append(pauses)
    runtime.start()
    try:
        if runtime.full_frame_reason is not None:
            return {"full_frame_reason": runtime.full_frame_reason}
        shift = picture_shift(usual, mean_picture(runtime), runtime.settings.sensor_rows)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            time.sleep(min(args.clip_every_s, max(0.0, end - time.monotonic())))
            if not save_clips:
                continue
            asked_ns = time.monotonic_ns()
            if not runtime.notify_trigger():
                continue
            asked += 1
            clip = runtime.capture_for_shot(None, timeout_s=5.0)
            saving.append((asked_ns, time.monotonic_ns()))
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
        gaps = runtime.frame_gaps()
    finally:
        gc.callbacks.remove(pauses)
        runtime.stop()
        load.stopping.set()
    return {
        "full_frame_reason": None,
        **rate,
        "buffers": runtime.settings.camera_buffers,
        "gap_list": explain_gaps(gaps, started_ns, saving, pauses.pauses),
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
    probes = []
    if args.probe_seconds > 0:
        for save_clips in (True, False):
            probe = run_fast(
                args,
                outdir,
                common,
                usual,
                seconds=args.probe_seconds,
                buffers=FULL_FRAME_BUFFERS,
                save_clips=save_clips,
            )
            probes.append({"save_clips": save_clips, **probe})
            if probe["full_frame_reason"] is None:
                kind = "with" if save_clips else "without"
                print(f"probe {probe['buffers']} buffers, {kind} clips: {gap_summary(probe)}")
    result = {
        "usual": usual_rate,
        "probes": probes,
        **run_fast(args, outdir, common, usual, seconds=args.seconds),
    }
    checks = judge(result, min_fps=args.min_fps)
    for name, passed, seen in checks:
        print(f"{'PASS' if passed else 'FAIL'}  {name}: {seen}")
    if result["full_frame_reason"] is None:
        print(f"{result['buffers']} buffers: {gap_summary(result)}")
    passed = all(ok for _name, ok, _seen in checks)
    (outdir / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"{'PASS' if passed else 'FAIL'}: details in {outdir / 'result.json'}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
