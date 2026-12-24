#!/usr/bin/env python3
"""Replay recorded swings through the swing recorder's measuring path, offline.

Each swing the recorder saw left a radar dump (iwr6843/*.l3dump), a camera
clip (camera_*/frames.npz) and a line in radar.jsonl with the rig geometry the
kiosk gave it. This rebuilds every capture from those files and runs the
recorder's own RadarWorker.measure on it, with today's code: ball speed and
LCMF launch from the radar, the camera's launch fit and aim, the merge, the
payload. Results go to OUT/radar.jsonl; with --post-to each payload is also
posted to a kiosk, which must be a TEST instance (--mock), never the live one.

    uv run python scripts/analysis/replay_recorder_session.py SESSION... --out DIR \
        [--aim AIM.json] [--post-to http://127.0.0.1:8090/api/shots/measured] \
        [--no-ops] [--prepare-ahead] [--busy-clips]

Each session's ops243.jsonl (the OPS243's raw dumps) is processed again and
served to the worker as the speed radar, so the strike checks run as they did
live (--no-ops replays without it). --prepare-ahead prepares each clip and
waits for it before the swing is measured, as the live camera loop does
during the TI readout, so the stage times match the live ones. --busy-clips
also replays the clips that got no radar row (a swing during the readout)
as swings without the TI. A timing summary per stage ends the run.

Paths in radar.jsonl point at the Pi; dumps are looked up by file name in
each session's iwr6843 folder instead.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from openflight.camera.ball_size import measure_ball_in_clip  # noqa: E402
from openflight.camera.flight_fit import clip_trigger_timestamp  # noqa: E402
from openflight.iwr6843 import Calibration  # noqa: E402
from openflight.iwr6843.dump import parse_dump  # noqa: E402

SCRIPT = REPO_ROOT / "scripts" / "hardware-test" / "camera_motion_capture.py"
BALL_CONFIG = REPO_ROOT / "config" / "iwr6843_l3dump_ball_16f3ms_53bin_iq8.cfg"
CLUB_CONFIG = REPO_ROOT / "config" / "iwr6843_l3dump_club_14pre_16f3ms_53bin_iq8.cfg"


def load_recorder():
    spec = importlib.util.spec_from_file_location("camera_motion_capture_replay", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The longest TI readout seen (3.62 s) and a little: a clip this soon after a
# taken swing with no radar row of its own came while the TI was busy.
BUSY_WINDOW_S = 4.0


def capture_config(raw: bytes) -> Path:
    """The capture profile a dump was taken with: the club one has more range bins."""
    meta, _ = parse_dump(raw)
    return CLUB_CONFIG if len(meta.get("range_bin_starts") or []) > 16 else BALL_CONFIG


def load_ops(session: Path, keep: int = 100_000):
    """The session's OPS243 dumps, processed again, as an ``OPS243ClubSpeed``
    that answers by trigger time; None without an ops243.jsonl."""
    # pylint: disable=import-outside-toplevel
    from openflight.ops243_club_speed import (
        SAMPLE_RATE_KSPS,
        OPS243ClubSpeed,
        OPSCapture,
        folding_speed_mph,
        settings_from_split,
    )
    from openflight.rolling_buffer.processor import RollingBufferProcessor
    from openflight.rolling_buffer.types import IQCapture

    path = session / "ops243.jsonl"
    if not path.exists():
        return None
    ops = OPS243ClubSpeed(port="replay", keep=keep, log=lambda _line: None)
    ops.radar = object()  # "connected": its results are all it serves
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        capture = OPSCapture(
            entry["trigger_timestamp"],
            entry.get("status") or "no_ball",
            detail=entry.get("detail") or "",
            send_delay_ms=entry.get("send_delay_ms"),
            ops_trigger_lag_ms=entry.get("ops_trigger_lag_ms"),
            dump_s=entry.get("dump_s"),
            response_bytes=entry.get("response_bytes") or 0,
            trigger_offset_ms=entry.get("trigger_offset_ms"),
        )
        rate = entry.get("sample_rate_hz") or SAMPLE_RATE_KSPS * 1000
        if capture.status == "wrong_rate" and entry.get("i_samples"):
            # sessions from before the recorder read these dumps itself
            settings = settings_from_split(
                capture.trigger_offset_ms or 0.0, len(entry["i_samples"])
            )
            rate = settings[0] if settings else None
        if (
            capture.status in ("ok", "no_ball", "wrong_rate")
            and rate is not None
            and entry.get("i_samples")
        ):
            standard = rate == SAMPLE_RATE_KSPS * 1000
            processor = ops.processor if standard else RollingBufferProcessor(sample_rate=rate)
            processed = processor.process_capture(
                IQCapture(
                    sample_time=entry.get("sample_time") or 0.0,
                    trigger_time=entry.get("trigger_time") or 0.0,
                    i_samples=entry["i_samples"],
                    q_samples=entry["q_samples"],
                )
            )
            if processed is not None:
                capture.status = "ok"
                capture.sample_rate_hz = rate
                if not standard:
                    capture.folds_above_mph = round(folding_speed_mph(rate), 1)
                capture.processed = processed
                capture.ball_speed_mph = processed.ball_speed_mph
                capture.club_speed_mph = processed.club_speed_mph
                capture.impact_ms = processed.impact.timestamp_ms if processed.impact else None
                capture.impact_source = processed.impact.source if processed.impact else None
            elif capture.status == "ok":
                capture.status = "no_ball"
        ops._results.append(capture)  # pylint: disable=protected-access
    return ops


class MergedOps:
    """Several sessions' OPS243 stores answering as one (by trigger time)."""

    def __init__(self, stores):
        self.stores = [store for store in stores if store is not None]

    def _store_for(self, timestamp: float):
        for store in self.stores:
            if store.near(timestamp) is not None:
                return store
        return self.stores[0]

    def __getattr__(self, name):
        if not self.stores:
            raise AttributeError(name)
        if name in ("enabled", "off_reason", "processor"):
            return getattr(self.stores[0], name)

        def by_time(timestamp, *args, **kwargs):
            return getattr(self._store_for(timestamp), name)(timestamp, *args, **kwargs)

        return by_time


def timing_summary(results_path: Path) -> list[str]:
    """Median and worst of each stage over the replayed swings."""
    import statistics  # pylint: disable=import-outside-toplevel

    stages: dict[str, list[float]] = {}
    if not results_path.exists():
        return ["  (no swings)"]
    for line in results_path.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        for name, seconds in (record.get("analysis_stages_s") or {}).items():
            stages.setdefault(name, []).append(seconds)
        for name in ("analysis_s", "prepare_s", "measure_s"):
            if record.get(name) is not None:
                stages.setdefault(name, []).append(record[name])
    lines = []
    for name, values in stages.items():
        lines.append(
            f"  {name:<12} n={len(values):<4} median {statistics.median(values):.3f} s"
            f"  worst {max(values):.3f} s"
        )
    return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("session", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--aim", type=Path, default=None, help="camera aim file (default: OUT/camera-aim.json)"
    )
    parser.add_argument("--post-to", default=None, help="a TEST kiosk's /api/shots/measured")
    parser.add_argument("--since", default="00:00:00", help="first swing to replay, HH:MM:SS")
    parser.add_argument(
        "--recorder-arg", action="append", default=[], help="extra recorder flag, repeatable"
    )
    parser.add_argument("--no-ops", action="store_true", help="replay without the OPS243")
    parser.add_argument(
        "--prepare-ahead",
        action="store_true",
        help="prepare each clip before its swing is measured, as the live camera loop does",
    )
    parser.add_argument(
        "--busy-clips",
        action="store_true",
        help="also replay clips with no radar row, as swings the TI was too busy for",
    )
    a = parser.parse_args(argv)

    recorder = load_recorder()
    a.out.mkdir(parents=True, exist_ok=True)
    aim_path = a.aim or a.out / "camera-aim.json"
    base_args = [
        "--iwr6843",
        "--horizontal-coherence-min",
        "0.8",
        "--camera-aim",
        str(aim_path),
        *a.recorder_arg,
    ]
    if a.post_to:
        base_args += ["--post-to", a.post_to]
    calibration = Calibration.load(str(REPO_ROOT / "config" / "iwr6843_calibration_reference.json"))

    from datetime import datetime  # pylint: disable=import-outside-toplevel

    ball_sizes = recorder.BallSizes(keep=4096)
    swings = []
    ops_stores = []
    clip_balls = {}
    for session in a.session:
        clips = []
        for clip in sorted(session.glob("camera_*")):
            when = clip_trigger_timestamp(clip)
            if when is None or not (clip / "frames.npz").exists():
                continue
            ball = measure_ball_in_clip(clip)
            ball_xy = (ball.x, ball.y) if ball else None
            diameter = ball.diameter_px if ball else None
            ball_sizes.add(when, diameter, clip_path=clip, ball_xy=ball_xy)
            clip_balls[clip] = ball_xy
            clips.append((when, clip))
        if not a.no_ops:
            ops_stores.append(load_ops(session))
        records = []
        for line in (session / "radar.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                records.append(json.loads(line.strip("\x00 ")))
            except ValueError:
                continue
        for record in records:
            dump = session / "iwr6843" / Path(record.get("dump_path") or "").name
            if not record.get("dump_path") or not dump.exists():
                continue
            if datetime.fromtimestamp(record["trigger_timestamp"]).strftime("%H:%M:%S") < a.since:
                continue
            swings.append((record["trigger_timestamp"], record, dump))
        if a.busy_clips:
            # A clip with no radar row, within a TI readout of a taken swing
            # (BUSY_WINDOW_S after it): a swing the TI refused while busy.
            by_time = sorted(records, key=lambda r: r["trigger_timestamp"])
            for when, _clip in clips:
                before = [r for r in by_time if r["trigger_timestamp"] < when - 0.5]
                if any(abs(when - r["trigger_timestamp"]) < 0.5 for r in by_time) or not before:
                    continue
                if when - before[-1]["trigger_timestamp"] <= BUSY_WINDOW_S:
                    swings.append((when, {**before[-1], "sequence": None}, None))
    swings.sort(key=lambda item: item[0])
    ops = MergedOps(ops_stores) if any(store is not None for store in ops_stores) else None

    from openflight.iwr6843.readout_queue import (  # pylint: disable=import-outside-toplevel
        RADAR_START_ERROR,
        TI_BUSY_ERROR,
    )

    workers = {}
    for when, record, dump in swings:
        raw = None if dump is None else dump.read_bytes()
        config = BALL_CONFIG if raw is None else capture_config(raw)
        if config not in workers:
            args = recorder.parse_args(
                base_args
                + ["--iwr6843-config", str(config), "--club", record.get("club") or "6-iron"]
            )
            reader = (
                None if args.no_camera_launch else recorder.CameraLaunchReader(args, ball_sizes)
            )
            workers[config] = recorder.RadarWorker(
                None,
                calibration,
                args=args,
                outdir=a.out,
                ball_sizes=ball_sizes,
                camera_launch=reader,
                ops_club_speed=ops,
            )
            if len(workers) > 1:  # one aim shared across profiles
                workers[config].camera_launch = next(iter(workers.values())).camera_launch
        worker = workers[config]
        rig = record.get("rig")
        worker.swing_geometry = lambda _capture, _pitch=None, rig=rig: rig
        worker.read_case_tilt = lambda record=record: (
            record.get("case_pitch_deg"),
            record.get("case_roll_deg"),
        )
        worker.club_for = lambda _capture, record=record: record.get("club") or worker.args.club
        capture = SimpleNamespace(
            raw=raw,
            sequence=record.get("sequence") or 0,
            trigger_timestamp=when,
            completed_timestamp=None,
            valid=raw is not None,
            dump_duration_s=record.get("dump_s") or 0.0 if raw is not None else 0.0,
            path=dump,
            error=(
                None
                if raw is not None
                else RADAR_START_ERROR
                if record.get("started_by") == "speed_radar"
                else TI_BUSY_ERROR
            ),
        )
        clock = datetime.fromtimestamp(when).strftime("%H:%M:%S.%f")[:-3]
        print(f"--- {clock}{'' if raw is not None else ' (during the TI readout)'}", flush=True)
        extra = {}
        if a.prepare_ahead and worker.camera_launch is not None:
            clip = ball_sizes.clip_near(when)
            if clip is not None and clip.clip_path is not None:
                started = time.monotonic()
                worker.camera_launch.prepare(clip.clip_path, clip_balls.get(clip.clip_path))
                prepared = worker.camera_launch._prepared  # pylint: disable=protected-access
                prepared[clip.clip_path].result()
                # one at a time, in order: this ends once the clip's maps are made too
                # pylint: disable-next=protected-access
                worker.camera_launch._preparer.submit(lambda: None).result()
                extra["prepare_s"] = round(time.monotonic() - started, 3)
        started = time.monotonic()
        result = worker.measure(capture)
        extra["measure_s"] = round(time.monotonic() - started, 3)
        extra["result"] = result
        add_to_last_record(a.out / "radar.jsonl", extra)
    print(f"{len(swings)} swings replayed -> {a.out / 'radar.jsonl'}")
    print("Time per stage (this machine):")
    for line in timing_summary(a.out / "radar.jsonl"):
        print(line)
    return 0


def add_to_last_record(path: Path, extra: dict) -> None:
    """Add the replay's own timings to the record the worker just wrote."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines:
        return
    lines[-1] = json.dumps({**json.loads(lines[-1]), **extra}, default=str)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
