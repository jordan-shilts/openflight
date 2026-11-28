#!/usr/bin/env python3
"""Compare Doppler-phase ball speed with the range-walk speed on saved swings.

Offline only: it reads session folders copied from the Pi and writes a report.

Every capture a recorder session saved (a line in radar.jsonl plus its dump in
iwr6843/) is run through today's shot pipeline with the rig geometry the
kiosk gave it at the time, exactly as the recorder does. Captures the pipeline
calls a credible ball (found, not rejected, not low confidence: the
recorder's ``credible_ball``) then get the Doppler estimator
(``openflight.iwr6843.doppler_speed``) along the pipeline's own track.

    uv run python scripts/analysis/evaluate_doppler_speed.py DATA_ROOT... --out DIR

DATA_ROOT is searched for session folders (a radar.jsonl beside an iwr6843/
folder). OUT gets swings.csv (one row per credible track), frames.jsonl (the
per-frame speeds), summary.json and summary.txt, which is also printed.

Speeds: "radial" is what each method measures. "corrected" divides both by
the pipeline's own cosine factor for that swing, so the two stay comparable;
a swing the pipeline could not correct keeps factor 1. Delta is always
Doppler minus range walk.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import statistics
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from openflight.iwr6843 import Calibration  # noqa: E402
from openflight.iwr6843.calibration_session import clone_calibration  # noqa: E402
from openflight.iwr6843.doppler_speed import (  # noqa: E402
    MS_TO_MPH,
    STATUS_OK,
    ChirpProfile,
    doppler_ball_speed,
)
from openflight.iwr6843.dump import parse_dump  # noqa: E402
from openflight.iwr6843.shot import process_dump  # noqa: E402

CALIBRATION_PATH = REPO_ROOT / "config" / "iwr6843_calibration_reference.json"
DUMP_NAME = re.compile(r"iwr6843_(\d{8})_(\d{6})_\d+_(\d+)\.l3dump$")
NET_MARGIN_M = 0.25  # process_dump keeps this far short of the net
CAMERA_VETO = "no ball left"
# The same balls read by a separate 24 GHz Doppler radar (OPS243), radial mph,
# 2026-11-19 (user's notes). Keyed by (session folder, capture sequence).
OPS243_REFERENCE_MPH = {
    ("20261119_184801", 15): 107.8,
    ("20261119_184801", 16): 120.3,
    ("20261119_184801", 20): 101.6,
}
# The tracker's own fit residual, the best predictor of whether Doppler works.
TRACK_RMS_CLASSES = (
    ("under 0.30 bins", 0.0, 0.30),
    ("0.30 to 0.35", 0.30, 0.35),
    ("0.35 and over", 0.35, math.inf),
)
DISAGREEMENT_MS = 1.0  # Doppler against the tracker's line, worth a second opinion
BEST_SESSION_DATE = "20261119"
BEST_SESSION_FROM = "214400"  # the 6-iron and 3-hybrid swings start here
CSV_FIELDS = (
    "session",
    "sequence",
    "date",
    "clock",
    "club",
    "frames_in_dump",
    "camera",
    "kiosk",
    "track_rms_bins",
    "track_inliers",
    "track_span_ms",
    "cos_factor",
    "rw_radial_ms",
    "rw_radial_mph",
    "rw_corrected_mph",
    "dop_status",
    "dop_radial_ms",
    "dop_radial_mph",
    "dop_corrected_mph",
    "delta_radial_ms",
    "delta_corrected_mph",
    "alias_index",
    "fold_ms",
    "near_static_alias",
    "matched_walk_ms",
    "frames_used",
    "frames_read",
    "dop_frame_scatter_ms",
    "rw_frame_scatter_ms",
    "slope_ms2",
    "coherence",
    "contrast_db",
    "ops243_radial_mph",
    "pipeline_ms",
    "doppler_ms",
)


def find_sessions(roots: list[Path]) -> list[Path]:
    """Session folders under the roots: a radar.jsonl beside an iwr6843 folder."""
    sessions = set()
    for root in roots:
        candidates = [root / "radar.jsonl"] if (root / "radar.jsonl").exists() else []
        candidates += root.rglob("radar.jsonl")
        for results in candidates:
            if (results.parent / "iwr6843").is_dir():
                sessions.add(results.parent.resolve())
    return sorted(sessions)


def session_jobs(session: Path) -> list[dict]:
    """One job per radar.jsonl line whose dump is on disk. Bad lines are skipped."""
    jobs = []
    text = (session / "radar.jsonl").read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        name = Path(record.get("dump_path") or "").name
        dump = session / "iwr6843" / name
        if not name or not dump.is_file():
            continue
        jobs.append(
            {
                "session": session.name,
                "dump": str(dump),
                "sequence": record.get("sequence"),
                "club": record.get("club"),
                "rig": record.get("rig"),
                "camera": record.get("camera"),
                "kiosk": record.get("kiosk"),
            }
        )
    return jobs


def calibration_for(base: Calibration, rig: dict | None) -> Calibration:
    """The calibration the recorder used for this swing (RadarWorker.calibration_for)."""
    if rig is None:
        return base
    return clone_calibration(
        base,
        tee_range_m=rig.get("tee_range_m"),
        tilt_deg=math.degrees(base.tilt_rad) + rig.get("tilt_offset_deg", 0.0),
        radar_height_m=rig.get("radar_height_m"),
        ball_height_m=rig.get("ball_height_m"),
    )


def credible_ball(measurement) -> bool:
    """The recorder's test for a swing worth showing (camera_motion_capture.credible_ball)."""
    track = measurement.track
    return bool(
        measurement.ball_found
        and track is not None
        and measurement.quality != "reject"
        and not track.low_confidence
    )


def robust_sd(values) -> float:
    """1.4826 x median absolute deviation about the median."""
    array = np.asarray(values, dtype=float)
    return 1.4826 * float(np.median(np.abs(array - np.median(array))))


def range_step_scatter_ms(frames: list[dict]) -> float | None:
    """Frame-to-frame scatter of the range-walk method's own per-frame speed.

    The range walk has no speed inside one frame; its finest speed is the
    range step between consecutive frames over their 3 ms. The ranges are the
    ball's re-centred peak in each burst (all 36 chirps and 4 RX), which is at
    least as good as the tracker's per-loop peaks.
    """
    used = [frame for frame in frames if frame["used"]]
    steps = [
        (later["range_m"] - earlier["range_m"]) / (later["t_s"] - earlier["t_s"])
        for earlier, later in zip(used, used[1:])
        if later["frame"] - earlier["frame"] == 1
    ]
    return robust_sd(steps) if len(steps) >= 3 else None


def evaluate_capture(job: dict) -> dict:
    """Pipeline verdict for one capture and, for a credible ball, the Doppler speed."""
    raw = Path(job["dump"]).read_bytes()
    rig = job["rig"]
    net_m = None if rig is None else rig.get("net_range_m")
    base = Calibration.load(str(CALIBRATION_PATH))
    row = {key: job[key] for key in ("session", "sequence", "club", "camera", "kiosk", "dump")}
    row["rig"] = rig
    named = DUMP_NAME.search(job["dump"])
    row["date"], row["clock"] = (named.group(1), named.group(2)) if named else ("", "")
    started = time.perf_counter()
    try:
        parsed = parse_dump(raw)
        measurement = process_dump(
            raw, calibration_for(base, rig), club=job["club"], net_range_m=net_m
        )
    except Exception as error:  # pylint: disable=broad-exception-caught
        row["error"] = str(error)
        return row
    row["pipeline_ms"] = 1e3 * (time.perf_counter() - started)
    row["frames_in_dump"] = parsed[0]["n_frames"]
    row["sample_fmt"] = parsed[0]["sample_fmt"]
    row["credible"] = credible_ball(measurement)
    if not row["credible"]:
        return row
    track = measurement.track
    raw_mph = measurement.ball_speed_mph
    corrected_mph = measurement.ball_speed_corrected_mph
    factor = raw_mph / corrected_mph if corrected_mph else 1.0
    started = time.perf_counter()
    result = doppler_ball_speed(
        parsed, track, max_range_m=(net_m - NET_MARGIN_M) if net_m else None
    )
    row["doppler_ms"] = 1e3 * (time.perf_counter() - started)
    record = result.to_dict()
    row.update(
        track_rms_bins=track.rms_bins,
        track_inliers=track.n_inliers,
        track_span_ms=1e3 * (track.t_last - track.t_first),
        cos_factor=factor,
        rw_radial_ms=track.speed_ms,
        rw_radial_mph=raw_mph,
        rw_corrected_mph=raw_mph / factor,
        dop_status=result.status,
        alias_index=result.alias_index,
        fold_ms=result.fold_ms,
        near_static_alias=result.near_static_alias,
        matched_walk_ms=result.matched_walk_ms,
        frames_used=result.n_frames_used,
        frames_read=sum(1 for frame in result.frames if frame.speed_ms is not None),
        dop_frame_scatter_ms=result.frame_scatter_ms,
        rw_frame_scatter_ms=range_step_scatter_ms(record["frames"]),
        slope_ms2=result.slope_ms2,
        coherence=result.coherence,
        contrast_db=result.contrast_db,
        ops243_radial_mph=OPS243_REFERENCE_MPH.get((job["session"], job["sequence"])),
        frames=record["frames"],
    )
    if result.speed_ms is not None:
        row.update(
            dop_radial_ms=result.speed_ms,
            dop_radial_mph=result.speed_mph,
            dop_corrected_mph=result.speed_mph / factor,
            delta_radial_ms=result.speed_ms - track.speed_ms,
            delta_corrected_mph=(result.speed_mph - raw_mph) / factor,
        )
    return row


def time_per_swing(rows: list[dict], sample: int) -> dict:
    """Run time of each method, one swing at a time in this process."""
    trusted = [row for row in rows if row.get("dop_status") == STATUS_OK]
    if not trusted or sample <= 0:
        return {}
    picked = trusted[:: max(1, len(trusted) // sample)][:sample]
    base = Calibration.load(str(CALIBRATION_PATH))
    pipeline_ms, doppler_ms = [], []
    for row in picked:
        raw = Path(row["dump"]).read_bytes()
        rig = row["rig"]
        net_m = None if rig is None else rig.get("net_range_m")
        started = time.perf_counter()
        measurement = process_dump(
            raw, calibration_for(base, rig), club=row["club"], net_range_m=net_m
        )
        pipeline_ms.append(1e3 * (time.perf_counter() - started))
        started = time.perf_counter()  # from the capture's bytes, parse included
        doppler_ball_speed(
            raw, measurement.track, max_range_m=(net_m - NET_MARGIN_M) if net_m else None
        )
        doppler_ms.append(1e3 * (time.perf_counter() - started))
    return {
        "swings_timed": len(picked),
        "doppler_ms_median": statistics.median(doppler_ms),
        "doppler_ms_max": max(doppler_ms),
        "pipeline_ms_median": statistics.median(pipeline_ms),
        "pipeline_ms_max": max(pipeline_ms),
    }


def agreement(rows: list[dict]) -> dict:
    """Doppler against range walk over trusted swings."""
    trusted = [row for row in rows if row.get("dop_status") == STATUS_OK]
    out = {"credible": len(rows), "trusted": len(trusted)}
    if not trusted:
        return out
    radial = np.array([row["delta_radial_ms"] for row in trusted])
    corrected = np.array([row["delta_corrected_mph"] for row in trusted])
    out.update(
        usable_fraction=len(trusted) / len(rows),
        delta_radial_ms_median=float(np.median(radial)),
        delta_radial_ms_mean=float(radial.mean()),
        delta_radial_ms_robust_sd=robust_sd(radial),
        delta_radial_ms_sd=float(radial.std()),
        delta_corrected_mph_median=float(np.median(corrected)),
        delta_corrected_mph_robust_sd=robust_sd(corrected),
        delta_corrected_mph_sd=float(corrected.std()),
        delta_corrected_mph_max_abs=float(np.abs(corrected).max()),
        changed_over_1mph=int((np.abs(corrected) > 1.0).sum()),
        changed_over_2mph=int((np.abs(corrected) > 2.0).sum()),
        changed_over_3mph=int((np.abs(corrected) > 3.0).sum()),
    )
    return out


def summarise(rows: list[dict], all_rows: list[dict], timing: dict) -> dict:
    """Everything the report states, as numbers."""
    credible = [row for row in all_rows if row.get("credible")]
    kept = [row for row in credible if row["camera"] != CAMERA_VETO]
    vetoed = [row for row in credible if row["camera"] == CAMERA_VETO]
    best = [
        row
        for row in kept
        if row["date"] == BEST_SESSION_DATE and row["clock"] >= BEST_SESSION_FROM
    ]
    trusted = [row for row in kept if row["dop_status"] == STATUS_OK]
    untrusted = [row for row in kept if row["dop_status"] != STATUS_OK]
    profile = ChirpProfile()
    summary = {
        "profile": {
            "range_bin_mm": 1e3 * profile.range_bin_m,
            "wavelength_mm": 1e3 * profile.wavelength_m,
            "ambiguity_ms": profile.ambiguity_ms(3),
            "ambiguity_mph": profile.ambiguity_ms(3) * MS_TO_MPH,
        },
        "captures": len(all_rows),
        "capture_errors": sum(1 for row in all_rows if "error" in row),
        "dump_formats": dict(
            Counter(
                f"{row['frames_in_dump']} frames, sample_fmt {row['sample_fmt']}"
                for row in all_rows
                if "frames_in_dump" in row
            )
        ),
        "credible_tracks": len(credible),
        "camera_vetoed": len(vetoed),
        "status_counts": dict(Counter(row["dop_status"] for row in kept)),
        "all": agreement(kept),
        "best_session": agreement(best),
        "camera_vetoed_status": dict(Counter(row["dop_status"] for row in vetoed)),
        "by_date": {},
        "by_track_rms": {},
        "timing": timing,
    }
    for day in sorted({row["session"][:8] for row in kept}):
        summary["by_date"][day] = agreement([row for row in kept if row["session"][:8] == day])
    for label, low, high in TRACK_RMS_CLASSES:
        group = [row for row in kept if low <= row["track_rms_bins"] < high]
        summary["by_track_rms"][label] = {
            "credible": len(group),
            "trusted": sum(1 for row in group if row["dop_status"] == STATUS_OK),
        }
    if trusted:
        dop_scatter = [row["dop_frame_scatter_ms"] for row in trusted]
        rw_scatter = [
            row["rw_frame_scatter_ms"] for row in trusted if row["rw_frame_scatter_ms"] is not None
        ]
        slopes = np.array([row["slope_ms2"] for row in trusted])
        factors = np.array([row["cos_factor"] for row in trusted])
        summary["frames"] = {
            "doppler_scatter_ms_median": float(np.median(dop_scatter)),
            "doppler_scatter_ms_p90": float(np.percentile(dop_scatter, 90)),
            "range_walk_scatter_ms_median": float(np.median(rw_scatter)) if rw_scatter else None,
            "range_walk_scatter_ms_p90": (
                float(np.percentile(rw_scatter, 90)) if rw_scatter else None
            ),
            "frames_used_median": float(np.median([row["frames_used"] for row in trusted])),
            "frames_used_share": float(
                sum(row["frames_used"] for row in trusted)
                / max(1, sum(row["frames_read"] for row in trusted))
            ),
            "slope_ms2_median": float(np.median(slopes)),
            "slope_ms2_p10": float(np.percentile(slopes, 10)),
            "slope_ms2_p90": float(np.percentile(slopes, 90)),
            "slowing_share": float((slopes < 0).mean()),
            "near_blind_speed": sum(1 for row in trusted if row["near_static_alias"]),
        }
        summary["cosine_factor"] = {
            "median": float(np.median(factors)),
            "min": float(factors.min()),
            "swings_corrected_over_3_percent": int((factors < 0.97).sum()),
        }
    summary["untrusted"] = {
        "count": len(untrusted),
        "static_like": sum(1 for row in untrusted if row["near_static_alias"]),
        "shown_on_kiosk": sum(1 for row in untrusted if "on screen" in str(row["kiosk"])),
        "rw_speed_mph_p10_p90": (
            [float(np.percentile([row["rw_radial_mph"] for row in untrusted], q)) for q in (10, 90)]
            if untrusted
            else None
        ),
        "track_rms_bins_median": (
            float(np.median([row["track_rms_bins"] for row in untrusted])) if untrusted else None
        ),
        "track_rms_bins_median_trusted": (
            float(np.median([row["track_rms_bins"] for row in trusted])) if trusted else None
        ),
    }
    # Where Doppler and the tracker's line disagree, the range walk re-measured
    # from the frames Doppler used is a second opinion on which is right.
    disputed = [
        row
        for row in kept
        if row.get("matched_walk_ms") is not None and abs(row["delta_radial_ms"]) > DISAGREEMENT_MS
    ]
    summary["disputed"] = {
        "count": len(disputed),
        "matched_walk_nearer_doppler": sum(
            1
            for row in disputed
            if abs(row["matched_walk_ms"] - row["dop_radial_ms"])
            < abs(row["matched_walk_ms"] - row["rw_radial_ms"])
        ),
    }
    ambiguity = profile.ambiguity_ms(3)
    summary["mismatches"] = [
        {
            "session": row["session"],
            "sequence": row["sequence"],
            "kiosk": row["kiosk"],
            "rw_radial_mph": row["rw_radial_mph"],
            "dop_radial_mph": row["dop_radial_mph"],
            "matched_walk_mph": (
                None if row["matched_walk_ms"] is None else row["matched_walk_ms"] * MS_TO_MPH
            ),
            # the Doppler speed in the alias the ball's own range steps point to
            "dop_at_matched_alias_mph": (
                None
                if row["matched_walk_ms"] is None
                else MS_TO_MPH
                * (
                    row["dop_radial_ms"]
                    + ambiguity * round((row["matched_walk_ms"] - row["dop_radial_ms"]) / ambiguity)
                )
            ),
        }
        for row in kept
        if row["dop_status"] == "range_walk_mismatch"
    ]
    summary["ops243"] = [
        {
            "session": row["session"],
            "sequence": row["sequence"],
            "ops243_radial_mph": row["ops243_radial_mph"],
            "rw_radial_mph": row["rw_radial_mph"],
            "dop_radial_mph": row.get("dop_radial_mph"),
            "dop_status": row["dop_status"],
        }
        for row in rows
        if row.get("ops243_radial_mph") is not None
    ]
    return summary


def agreement_line(label: str, stats: dict) -> str:
    """One line of the report for a group of swings."""
    if not stats.get("trusted"):
        return f"  {label:<22} {stats['credible']:>4} credible, Doppler usable on 0"
    return (
        f"  {label:<22} {stats['credible']:>4} credible, usable {stats['trusted']:>4} "
        f"({100 * stats['usable_fraction']:.0f}%)  bias {stats['delta_corrected_mph_median']:+.2f} mph  "
        f"scatter {stats['delta_corrected_mph_robust_sd']:.2f} (sd {stats['delta_corrected_mph_sd']:.2f}) mph  "
        f">1 mph: {stats['changed_over_1mph']}  >2 mph: {stats['changed_over_2mph']}"
    )


def report(summary: dict) -> str:
    """The summary as text."""
    profile = summary["profile"]
    lines = [
        "Doppler-phase ball speed against the range walk",
        f"  range bin {profile['range_bin_mm']:.2f} mm, phase wavelength "
        f"{profile['wavelength_mm']:.3f} mm, unambiguous span {profile['ambiguity_ms']:.2f} m/s "
        f"({profile['ambiguity_mph']:.1f} mph)",
        f"  {summary['captures']} captures ({summary['capture_errors']} unreadable): "
        + ", ".join(f"{count} x {name}" for name, count in summary["dump_formats"].items()),
        f"  {summary['credible_tracks']} credible ball tracks by today's pipeline, "
        f"{summary['camera_vetoed']} of them vetoed by the camera at the time (kept apart below)",
        "",
        "Agreement (delta = Doppler - range walk, cosine-corrected mph, trusted swings):",
        agreement_line("all sessions", summary["all"]),
        agreement_line("2026-11-19 from 21:44", summary["best_session"]),
    ]
    lines += [
        agreement_line(f"sessions of {day}", stats) for day, stats in summary["by_date"].items()
    ]
    lines += ["", f"Doppler status over the credible tracks: {summary['status_counts']}"]
    lines.append(
        "  usable by the tracker's own fit residual: "
        + "; ".join(
            f"{label}: {stats['trusted']} of {stats['credible']}"
            for label, stats in summary["by_track_rms"].items()
        )
    )
    untrusted = summary["untrusted"]
    if untrusted["count"]:
        lines.append(
            f"  not trusted: {untrusted['count']}; {untrusted['static_like']} of them show only a "
            f"static-like tone (fold speed within 0.75 m/s of zero) that is there at all times; "
            f"{untrusted['shown_on_kiosk']} went on screen as shots; track rms "
            f"{untrusted['track_rms_bins_median']:.2f} bins against "
            f"{untrusted['track_rms_bins_median_trusted']:.2f} for trusted swings"
        )
    lines.append(f"  camera-vetoed tracks: {summary['camera_vetoed_status']}")
    disputed = summary["disputed"]
    lines.append(
        f"  Doppler and the tracker's line differ by over {DISAGREEMENT_MS:.0f} m/s on "
        f"{disputed['count']} swings; the range walk re-measured from the frames Doppler used "
        f"is nearer Doppler on {disputed['matched_walk_nearer_doppler']} of them"
    )
    for item in summary["mismatches"]:
        matched = item["matched_walk_mph"]
        lines.append(
            f"  mismatch {item['session']} #{item['sequence']}: range walk "
            f"{item['rw_radial_mph']:.1f} mph, Doppler {item['dop_radial_mph']:.1f}"
            + (
                ""
                if matched is None
                else f", re-measured range walk {matched:.1f} (Doppler in that alias: "
                f"{item['dop_at_matched_alias_mph']:.1f})"
            )
            + (f" [{item['kiosk']}]" if item["kiosk"] else "")
        )
    if "frames" in summary:
        frames = summary["frames"]
        lines += [
            "",
            "Frame by frame (trusted swings):",
            f"  Doppler frame scatter: median {frames['doppler_scatter_ms_median']:.3f} m/s, "
            f"90th percentile {frames['doppler_scatter_ms_p90']:.3f}",
            f"  range-walk frame scatter (range step between frames): median "
            f"{frames['range_walk_scatter_ms_median']:.2f} m/s, 90th percentile "
            f"{frames['range_walk_scatter_ms_p90']:.2f}",
            f"  frames used per swing: median {frames['frames_used_median']:.0f} "
            f"({100 * frames['frames_used_share']:.0f}% of the frames read)",
            f"  trend of radial speed: median {frames['slope_ms2_median']:+.1f} m/s^2 "
            f"(10th to 90th percentile {frames['slope_ms2_p10']:+.1f} to "
            f"{frames['slope_ms2_p90']:+.1f}); slowing on {100 * frames['slowing_share']:.0f}% "
            f"of swings",
            f"  swings at a blind speed (fold within 0.75 m/s of zero): "
            f"{frames['near_blind_speed']}",
        ]
        factor = summary["cosine_factor"]
        lines.append(
            f"  pipeline cosine factor on these swings: median {factor['median']:.3f}, "
            f"smallest {factor['min']:.3f}; {factor['swings_corrected_over_3_percent']} swings "
            f"corrected by more than 3%"
        )
    if summary["ops243"]:
        lines += ["", "Against the 24 GHz Doppler radar (radial mph):"]
        for item in summary["ops243"]:
            doppler = item["dop_radial_mph"]
            lines.append(
                f"  #{item['sequence']}: 24 GHz {item['ops243_radial_mph']:.1f}  "
                f"range walk {item['rw_radial_mph']:.1f} "
                f"({item['rw_radial_mph'] - item['ops243_radial_mph']:+.1f})  Doppler "
                + (
                    f"{doppler:.1f} ({doppler - item['ops243_radial_mph']:+.1f})"
                    if doppler is not None
                    else item["dop_status"]
                )
            )
    if summary["timing"]:
        timing = summary["timing"]
        lines += [
            "",
            f"Run time on this machine ({timing['swings_timed']} swings, one at a time): Doppler "
            f"median {timing['doppler_ms_median']:.0f} ms (max {timing['doppler_ms_max']:.0f}), "
            f"range-walk pipeline median {timing['pipeline_ms_median']:.0f} ms "
            f"(max {timing['pipeline_ms_max']:.0f})",
        ]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("data_root", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument(
        "--timing-sample", type=int, default=30, help="swings to time one at a time (0: none)"
    )
    args = parser.parse_args(argv)

    sessions = find_sessions(args.data_root)
    jobs = [job for session in sessions for job in session_jobs(session)]
    if not jobs:
        print("no saved captures found under", *args.data_root)
        return 1
    print(f"{len(jobs)} captures in {len(sessions)} sessions", flush=True)
    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        all_rows = list(pool.map(evaluate_capture, jobs, chunksize=4))
    rows = [row for row in all_rows if row.get("credible")]
    summary = summarise(rows, all_rows, time_per_swing(rows, args.timing_sample))

    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "swings.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    with (args.out / "frames.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            entry = {key: row.get(key) for key in ("session", "sequence", "dop_status", "frames")}
            handle.write(json.dumps(entry) + "\n")
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    text = report(summary)
    (args.out / "summary.txt").write_text(text + "\n", encoding="utf-8")
    print(text)
    print(f"\nper-swing rows: {args.out / 'swings.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
