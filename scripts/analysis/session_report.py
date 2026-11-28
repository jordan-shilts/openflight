"""What happened to each swing in a recorder session, in one screen.

usage: session_report.py SESSION_DIR [SESSION_DIR ...] [--since HH:MM]

Reads ``radar.jsonl`` (one record per camera trigger) and prints, per swing:
the time, the radar's ball speed and verdict, the camera's launch, the OPS243
club-speed verdict, how long the read-out and the analysis took, and what the
kiosk said. Ends with counts, so a night of hitting can be judged at a glance:
how many triggers became shots, and why the others did not.
"""

from __future__ import annotations

import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path


def _records(session: Path) -> list[dict]:
    path = session / "radar.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(errors="replace").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def outcome(record: dict) -> str:
    """Why this trigger did or did not become a shot, in a few words."""
    kiosk = record.get("kiosk")
    if isinstance(kiosk, str) and kiosk.startswith("on screen"):
        return "shot"
    if record.get("error"):
        return "radar read failed" if "short" in str(record["error"]) else "error"
    if record.get("ball_found") is False:
        return "no ball in the radar"
    if isinstance(kiosk, str):
        return "kiosk: " + kiosk.split("(")[0].strip()
    quality = record.get("quality")
    if quality in ("reject", "low"):
        return f"radar track {quality}"
    return "not posted"


def _camera(record: dict) -> str:
    camera = record.get("camera_launch") or record.get("camera") or {}
    if not isinstance(camera, dict) or not camera:
        return "-"
    status = camera.get("status")
    if status == "ok":
        vla, hla = camera.get("vla_deg"), camera.get("hla_deg")
        if vla is not None:
            return f"{vla:.1f} up, {hla:+.1f} side" if hla is not None else f"{vla:.1f} up"
    return str(status or "-")


def _ops(record: dict) -> str:
    ops = record.get("ops243")
    if not isinstance(ops, dict):
        return "-"
    if ops.get("club_speed_mph") is not None:
        return f"club {ops['club_speed_mph']:.1f}"
    return str(ops.get("reason") or ops.get("status") or "-")[:28]


def report(sessions: list[Path], since: str | None = None) -> int:
    counts: Counter = Counter()
    dumps, analyses, speeds = [], [], []
    for session in sessions:
        rows = _records(session)
        print(f"\n{session.name}: {len(rows)} trigger(s)")
        for record in rows:
            stamp = record.get("trigger_timestamp")
            clock = time.strftime("%H:%M:%S", time.localtime(stamp)) if stamp else "?"
            if since and clock[:5] < since:
                continue
            what = outcome(record)
            counts[what] += 1
            speed = record.get("ball_speed_mph")
            if what == "shot" and speed:
                speeds.append(speed)
            if record.get("dump_s"):
                dumps.append(record["dump_s"])
            if record.get("analysis_s"):
                analyses.append(record["analysis_s"])
            timing = f"read {record.get('dump_s') or 0:.2f}s"
            if record.get("analysis_s"):
                timing += f" + {record['analysis_s']:.2f}s"
            print(
                f"  {clock} #{record.get('sequence', '?'):>3} {str(record.get('club') or '-'):<9}"
                f" {f'{speed:.1f} mph' if speed else '   -    ':>9}  cam {_camera(record):<22}"
                f" ops {_ops(record):<28} {timing:<19} {what}"
            )
    total = sum(counts.values())
    if not total:
        print("no triggers")
        return 0
    print(f"\n{total} trigger(s): " + ", ".join(f"{n} {what}" for what, n in counts.most_common()))
    if dumps:
        print(f"radar read-out: median {statistics.median(dumps):.2f} s, worst {max(dumps):.2f} s")
    if analyses:
        print(f"analysis: median {statistics.median(analyses):.2f} s, worst {max(analyses):.2f} s")
    if speeds:
        print(
            f"ball speed of the shots: {min(speeds):.0f}-{max(speeds):.0f} mph, median {statistics.median(speeds):.0f}"
        )
    return 0


def main(argv: list[str]) -> int:
    since = None
    if "--since" in argv:
        index = argv.index("--since")
        since = argv[index + 1]
        argv = argv[:index] + argv[index + 2 :]
    if not argv:
        print(__doc__)
        return 2
    return report([Path(arg) for arg in argv], since)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
