#!/usr/bin/env python3
"""Measure spin on recorded shots, offline, and score it when truth exists.

Reads any JSONL holding raw OPS243 dumps: a kiosk session log, or the swing
recorder's ``ops243.jsonl``. Nothing is sent anywhere and no log is changed.

    # Against the TrackMan session in the repo
    uv run python scripts/analysis/replay_spin_harmonics.py \
        session_logs/session_20260506_152406_range.jsonl \
        --comparison session_logs/comparison_20260506.csv

    # A recorder session (clubs come from radar.jsonl beside it)
    uv run python scripts/analysis/replay_spin_harmonics.py \
        SESSION/ops243.jsonl --flight-ft 6.75

``--flight-ft`` is ball to screen: the radar must not read past it.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from experiment_spin_windows import (  # noqa: E402
    _club_enum,
    _json_entries,
    _load_session_entries,
    _load_trackman_by_shot,
)

from openflight.clubs import ClubType  # noqa: E402
from openflight.rolling_buffer.processor import RollingBufferProcessor  # noqa: E402
from openflight.rolling_buffer.spin_harmonics import (  # noqa: E402
    SAMPLE_RATE_HZ,
    SpinReading,
    centered_iq,
    measure_spin,
)
from openflight.rolling_buffer.types import IQCapture  # noqa: E402
from openflight.spin_estimate import club_anchored_spin_rpm  # noqa: E402

FEET_TO_M = 0.3048
SAME_SWING_S = 0.5  # the recorder's two logs number swings differently


@dataclass(frozen=True)
class ReplayedShot:
    """One recorded dump and what the spin method made of it."""

    number: Optional[int]
    club: ClubType
    ball_speed_mph: Optional[float]
    reading: SpinReading


def _recorder_clubs(log: Path) -> list[tuple[float, str]]:
    """(trigger time, club) of each swing in the radar.jsonl beside the log."""
    path = log.with_name("radar.jsonl")
    if not path.exists():
        return []
    return [
        (float(entry["trigger_timestamp"]), entry["club"])
        for entry in _json_entries(path)
        if entry.get("club") and entry.get("trigger_timestamp") is not None
    ]


def _unusable(capture: dict) -> Optional[str]:
    """Why a dump's samples cannot be measured, or None when they can."""
    if capture.get("status") == "wrong_rate":
        return "wrong_rate"  # the recorder saw it was not sampled at 30 ksps
    if capture.get("sample_rate_hz") not in (None, SAMPLE_RATE_HZ):
        return "wrong_rate"  # read at its own rate (a 10 ksps chip): 3x off at 30 ksps
    i_samples, q_samples = capture.get("i_samples"), capture.get("q_samples")
    if not i_samples or not q_samples or len(i_samples) != len(q_samples):
        return "bad_dump"
    return None


def _club_for(
    capture: dict, by_shot: dict[int, str], by_time: list[tuple[float, str]], default: ClubType
) -> ClubType:
    name = by_shot.get(capture.get("shot_number"))
    trigger = capture.get("trigger_timestamp")
    if trigger is not None and by_time:
        when, nearest = min(by_time, key=lambda item: abs(item[0] - trigger))
        name = nearest if abs(when - trigger) <= SAME_SWING_S else None
    club = _club_enum(name) if name else ClubType.UNKNOWN
    return default if club is ClubType.UNKNOWN else club


def replay(
    log: Path, *, default_club: ClubType = ClubType.UNKNOWN, flight_m: Optional[float] = None
) -> Iterator[ReplayedShot]:
    """Measure spin on every raw dump in ``log``."""
    shots, captures = _load_session_entries(log)
    by_shot = {}
    for shot in shots:
        data = shot.get("data", shot)
        by_shot[data.get("shot_number")] = data.get("club")
    by_time = _recorder_clubs(log)
    processor = RollingBufferProcessor(sample_rate=SAMPLE_RATE_HZ)
    for entry in captures:
        number = entry.get("shot_number")
        club = _club_for(entry, by_shot, by_time, default_club)
        problem = _unusable(entry)
        if problem:
            yield ReplayedShot(number, club, None, SpinReading(problem))
            continue
        capture = IQCapture(
            sample_time=entry.get("sample_time", 0),
            trigger_time=entry.get("trigger_time", 0),
            i_samples=entry["i_samples"],
            q_samples=entry["q_samples"],
        )
        processed = processor.process_capture(capture)
        if not processed:
            yield ReplayedShot(number, club, None, SpinReading("no_ball"))
            continue
        speed = processed.ball_speed_mph
        expected = club_anchored_spin_rpm(club, speed)
        if expected is None:
            reading = SpinReading("no_club")
        else:
            onset = int(processed.ball_timestamp_ms * SAMPLE_RATE_HZ / 1000)
            reading = measure_spin(centered_iq(capture), speed, onset, expected, flight_m=flight_m)
        yield ReplayedShot(number, club, speed, reading)


def main() -> None:
    """Print one line a shot, then the score against truth when given."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", type=Path, help="session JSONL or the recorder's ops243.jsonl")
    parser.add_argument("--comparison", type=Path, help="paired TrackMan CSV")
    parser.add_argument("--club", default="unknown", help="club for swings that name none")
    parser.add_argument("--flight-ft", type=float, help="ball to screen, in feet")
    args = parser.parse_args()

    truth = _load_trackman_by_shot(args.comparison) if args.comparison else {}
    flight_m = args.flight_ft * FEET_TO_M if args.flight_ft else None
    errors, measured, total = [], 0, 0
    for shot in replay(args.log, default_club=_club_enum(args.club), flight_m=flight_m):
        total += 1
        reading = shot.reading
        speed = f"{shot.ball_speed_mph:.0f} mph" if shot.ball_speed_mph else "-"
        line = f"{shot.number!s:>4} {shot.club.value:<9} {speed:>8}  "
        line += f"{reading.rpm:.0f} rpm" if reading.rpm else f"not measured ({reading.status})"
        if reading.peak_ratio is not None:
            line += f"  peak {reading.peak_ratio:.2f}, {reading.usable_ms:.0f} ms"
        if reading.rpm:
            measured += 1
            row = truth.get(shot.number, {})
            if row.get("match_quality") == "good" and row.get("spin_tm"):
                errors.append(abs(reading.rpm / row["spin_tm"] - 1) * 100)
                line += f"  TrackMan {row['spin_tm']:.0f}"
        print(line)
    print(f"\nMeasured {measured} of {total} dumps")
    if errors:
        print(
            f"Against TrackMan ({len(errors)} shots): median error "
            f"{statistics.median(errors):.1f}%, worst {max(errors):.1f}%"
        )


if __name__ == "__main__":
    main()
