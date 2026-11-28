#!/usr/bin/env python3
"""Calibrate the camera against the case tilt sensor, once, with no tape.

After this the swing recorder measures, on every swing, the lens height
above the ball and the camera's tilt both ways (along the target line and
across it) on any floor, mat, tee or hillside (see
``openflight.camera.self_geometry``). Run it on the Pi while the swing
recorder runs: it reads the camera and the tilt sensor through the
recorder's loopback preview server.

1. Case in its spot facing the net. Balls all on one surface (all on the mat,
   or all on the floor beside it), spread sideways so none hides another:
   one where you hit from, two side by side about a foot apart and 2 ft
   from the monitor (they fix the camera's lean across as well), and, if
   you can, one well beyond the hitting spot (about 8 ft out). Light them
   from behind the monitor if you can (a lamp or a phone torch): the size
   of each ball matters, and a ball lit from behind shows only a crescent.
   Step out of view::

       camera_self_calibrate.py balls --new

   Move the other balls (not the one on the hitting spot) and run ``balls``
   again, two or three times: each set is measured on its own and they are
   averaged, so the turf under any one ball matters less.

2. Turn the case around on the same spot (its feet in the same places)::

       camera_self_calibrate.py tilt reversed

   Turn it back to face the net.

3. Work it out and save it (the recorder picks it up on the next swing)::

       camera_self_calibrate.py solve --save

``check`` shows what the camera measures right now for the ball in view;
``show`` prints the saved calibration.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from openflight.camera.self_geometry import (  # noqa: E402
    BALL_DIAMETER_M,
    DEFAULT_PATH,
    BallFit,
    CameraCalibration,
    Pinhole,
    PlaneSolve,
    auto_height,
    calibrate,
    combine_planes,
    find_balls,
    solve_plane,
    tilt_zero_by_reversal,
    tilt_zero_from_level,
)

WORK_PATH = DEFAULT_PATH.with_name("camera-geometry-work.json")
PREVIEW = "http://127.0.0.1:8091"
KIOSK = "http://127.0.0.1:8080"
MAX_MOVING = 0.005
DEFAULT_MAT_M = 0.030
TILT_SPREAD_WARN_DEG = 0.3


class CalibrationError(RuntimeError):
    """Something the person at the mat can fix; the message says what."""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--preview", default=PREVIEW, help="The recorder's preview server")
    parser.add_argument("--kiosk", default=KIOSK, help="The kiosk, for the setup's ball distance")
    parser.add_argument("--work", type=Path, default=WORK_PATH, help="Readings taken so far")
    parser.add_argument("--geometry", type=Path, default=DEFAULT_PATH, help="Where to save")
    parser.add_argument("--focal-px", type=float, default=535.0)
    parser.add_argument("--roll-deg", type=float, default=0.0)
    sub = parser.add_subparsers(dest="command", required=True)

    balls = sub.add_parser("balls", help="Find the resting balls in an averaged still")
    balls.add_argument("--new", action="store_true", help="Start over: forget earlier ball sets")
    balls.add_argument("--frames", type=int, default=240)
    balls.add_argument("--still", type=Path, help="Use this .npy still instead of the camera")
    balls.add_argument("--roll-reading-deg", type=float, help="Use this roll instead")
    balls.add_argument("--tilt-deg", type=float, help="Use this tilt instead of the sensor")

    tilt = sub.add_parser("tilt", help="Read and keep the case tilt")
    tilt.add_argument("position", choices=("forward", "reversed", "level"))
    tilt.add_argument("--samples", type=int, default=300)
    tilt.add_argument("--roll-reading-deg", type=float, help="Use this roll instead")
    tilt.add_argument("--tilt-deg", type=float, help="Use this reading instead of the sensor")

    solve = sub.add_parser("solve", help="Work out the calibration from the readings")
    solve.add_argument(
        "--distance-m",
        type=float,
        help="Monitor to the hitting-spot ball along the floor (default: the kiosk's setup)",
    )
    solve.add_argument("--reference", type=int, help="Ball number of the hitting-spot ball")
    solve.add_argument(
        "--floor",
        default="",
        help="Ball numbers sitting on the floor beside the mat, e.g. 2,3",
    )
    solve.add_argument("--mat-m", type=float, default=DEFAULT_MAT_M)
    solve.add_argument("--save", action="store_true")

    check = sub.add_parser("check", help="What the camera measures now for the ball in view")
    check.add_argument("--frames", type=int, default=120)
    check.add_argument("--distance-m", type=float)
    check.add_argument("--still", type=Path)
    check.add_argument("--roll-reading-deg", type=float, help="Use this roll instead")
    check.add_argument("--tilt-deg", type=float)

    sub.add_parser("show", help="Print the saved calibration")
    return parser.parse_args(argv)


# --- reading the recorder -------------------------------------------------------------


def fetch_still(
    preview: str, frames: int, opener=urllib.request.urlopen
) -> tuple[np.ndarray, dict]:
    try:
        with opener(f"{preview}/still.npy?frames={frames}", timeout=15.0) as response:
            body = response.read()
            moving = float(response.headers.get("X-Moving") or 0.0)
            count = int(response.headers.get("X-Frames") or 0)
    except (urllib.error.URLError, OSError) as error:
        raise CalibrationError(
            f"No picture from the swing recorder at {preview} ({error}). Is it running?"
        ) from error
    image = np.load(io.BytesIO(body), allow_pickle=False)
    return image, {"frames": count, "moving": moving}


def fetch_tilt(preview: str, samples: int, opener=urllib.request.urlopen) -> dict:
    try:
        with opener(f"{preview}/tilt.json?samples={samples}", timeout=15.0) as response:
            return json.loads(response.read())
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise CalibrationError(
            f"No tilt reading from the swing recorder at {preview} ({error}). "
            "Does it run with --pitch-axis?"
        ) from error


def kiosk_distance(kiosk: str, opener=urllib.request.urlopen) -> float | None:
    """The kiosk's ball distance for the active setup, or None."""
    try:
        with opener(f"{kiosk}/api/rig-setup", timeout=3.0) as response:
            snapshot = json.loads(response.read())
    except (urllib.error.URLError, OSError, ValueError):
        return None
    value = (snapshot.get("effective") or {}).get("ball_distance_m")
    return float(value) if isinstance(value, (int, float)) and value > 0 else None


# --- the work file --------------------------------------------------------------------


def load_work(path: Path) -> dict:
    try:
        work = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return work if isinstance(work, dict) else {}


def save_work(path: Path, work: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(work, indent=1) + "\n")
    tmp.replace(path)


def ball_to_dict(ball: BallFit) -> dict:
    return {
        "u": ball.u,
        "v": ball.v,
        "radius_px": ball.radius_px,
        "contrast": ball.contrast,
        "rms": ball.rms,
        "sigma_u": ball.sigma_u,
        "sigma_v": ball.sigma_v,
        "sigma_r": ball.sigma_r,
    }


def ball_from_dict(raw: dict) -> BallFit:
    return BallFit(**{key: float(raw[key]) for key in ball_to_dict(BallFit(0, 0, 1, 1, 0))})


def range_from_size(ball: BallFit, focal_px: float) -> float:
    """Lens-to-ball distance from its size alone (no lens-scale calibration)."""
    return (BALL_DIAMETER_M / 2) / math.sin(math.atan(ball.radius_px / focal_px))


# --- commands -------------------------------------------------------------------------


def take_still(args) -> tuple[np.ndarray, dict]:
    if getattr(args, "still", None):
        return np.load(args.still, allow_pickle=False).astype(np.float32), {
            "frames": 0,
            "moving": 0.0,
        }
    image, info = fetch_still(args.preview, args.frames)
    if info["moving"] > MAX_MOVING:
        raise CalibrationError(
            f"Something moved while the picture was taken ({info['moving']:.1%} of it). "
            "Step out of view and run it again."
        )
    return image, info


def take_tilt(args, samples: int) -> dict:
    if getattr(args, "tilt_deg", None) is not None:
        roll = getattr(args, "roll_reading_deg", None)
        return {
            "pitch_deg": float(args.tilt_deg),
            "roll_deg": None if roll is None else float(roll),
            "samples": 0,
            "spread_deg": 0.0,
        }
    tilt = fetch_tilt(args.preview, samples)
    if tilt.get("spread_deg", 0.0) > TILT_SPREAD_WARN_DEG:
        print(
            f"Note: the tilt readings wandered ({tilt['spread_deg']:.2f} deg). "
            "Keep the case still; the median is used."
        )
    return tilt


def command_balls(args, out=print) -> dict:
    image, info = take_still(args)
    tilt = take_tilt(args, 300)
    pinhole = Pinhole.for_frame(image.shape, args.focal_px)
    balls = find_balls(image, pinhole=pinhole, max_balls=6)
    if len(balls) < 2:
        raise CalibrationError(
            f"Found {len(balls)} ball(s); need two or more on the mat, spread sideways, "
            "one clearly nearer the monitor."
        )
    still_dir = args.work.parent / "camera-geometry-stills"
    still_dir.mkdir(parents=True, exist_ok=True)
    still_path = still_dir / time.strftime("still_%Y%m%d_%H%M%S.npy")
    np.save(still_path, image.astype(np.float32), allow_pickle=False)
    work = load_work(args.work)
    sets = [] if args.new else list(work.get("ball_sets", []))
    sets.append(
        {
            "taken": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "still": str(still_path),
            "shape": list(image.shape),
            "frames": info["frames"],
            "tilt_deg": tilt["pitch_deg"],
            "roll_deg": tilt.get("roll_deg"),
            "fits": [ball_to_dict(ball) for ball in balls],
        }
    )
    work["ball_sets"] = sets
    save_work(args.work, work)
    out(f"Set {len(sets)}:")
    out(
        f"{len(balls)} balls ({info['frames']} frames averaged), tilt {tilt['pitch_deg']:+.3f} deg:"
    )
    for number, ball in enumerate(balls, 1):
        out(
            f"  {number}: at ({ball.u:6.1f}, {ball.v:6.1f}) px, {2 * ball.radius_px:5.2f} px across "
            f"(+-{2 * ball.sigma_r:.2f}), about {range_from_size(ball, args.focal_px):.2f} m away"
        )
    if len(sets) < 3:
        out(
            "Move the other balls (not the hitting-spot one) and run `balls` again for another set,"
        )
        out("or turn the case around on the same spot and run `tilt reversed`.")
    else:
        out("Next: turn the case around on the same spot and run `tilt reversed`.")
    return work


def command_tilt(args, out=print) -> dict:
    tilt = take_tilt(args, args.samples)
    work = load_work(args.work)
    work.setdefault("tilt", {})[args.position] = {
        "taken": time.strftime("%Y-%m-%dT%H:%M:%S"),
        **tilt,
    }
    save_work(args.work, work)
    roll = tilt.get("roll_deg")
    out(
        f"Tilt {args.position}: {tilt['pitch_deg']:+.3f} deg"
        + ("" if roll is None else f", across {roll:+.3f} deg")
        + f" ({tilt.get('samples', 0)} samples)"
    )
    return work


def _pick_reference(balls: list[BallFit], distance_m: float, focal_px: float) -> int:
    """The ball whose size best matches the setup distance (0-based)."""
    return min(
        range(len(balls)), key=lambda i: abs(range_from_size(balls[i], focal_px) - distance_m)
    )


def _solve_set(taken: dict, args, distance: float) -> tuple[PlaneSolve, int]:
    balls = [ball_from_dict(raw) for raw in taken["fits"]]
    reference = (
        args.reference - 1 if args.reference else _pick_reference(balls, distance, args.focal_px)
    )
    if not 0 <= reference < len(balls):
        raise CalibrationError(f"There is no ball {reference + 1}.")
    floor = {int(part) - 1 for part in args.floor.split(",") if part.strip()}
    drops = [args.mat_m if i in floor else 0.0 for i in range(len(balls))]
    if reference in floor:
        drops = [d - args.mat_m for d in drops]
    pinhole = Pinhole.for_frame(tuple(taken["shape"]), args.focal_px)
    try:
        plane = solve_plane(
            balls,
            reference_index=reference,
            reference_distance_m=distance,
            focal_px=pinhole.focal_px,
            cx=pinhole.cx,
            cy=pinhole.cy,
            roll_deg=args.roll_deg,
            drops_m=drops,
        )
    except ValueError as error:
        raise CalibrationError(str(error)) from error
    return plane, reference


def command_solve(args, out=print) -> CameraCalibration:
    work = load_work(args.work)
    sets = work.get("ball_sets") or []
    if not sets:
        raise CalibrationError("No balls yet: run `balls --new` first.")
    shapes = {tuple(taken["shape"]) for taken in sets}
    if len(shapes) > 1:
        raise CalibrationError("The ball sets were taken at different frame sizes: `balls --new`.")
    tilts = work.get("tilt", {})
    set_tilt = statistics.median(taken["tilt_deg"] for taken in sets)
    set_rolls = [taken.get("roll_deg") for taken in sets]
    set_roll = None if None in set_rolls else statistics.median(set_rolls)
    forward = tilts.get("forward", {}).get("pitch_deg", set_tilt)
    forward_roll = tilts.get("forward", {}).get("roll_deg", set_roll)
    if "reversed" in tilts:
        zero = tilt_zero_by_reversal(
            forward,
            tilts["reversed"]["pitch_deg"],
            facing_roll_deg=forward_roll,
            turned_roll_deg=tilts["reversed"].get("roll_deg"),
        )
    elif "level" in tilts:
        zero = tilt_zero_from_level(
            tilts["level"]["pitch_deg"],
            forward,
            level_roll_deg=tilts["level"].get("roll_deg"),
            facing_roll_deg=forward_roll,
        )
    else:
        raise CalibrationError(
            "No tilt zero yet: turn the case around on the same spot and run `tilt reversed` "
            "(or put it on a known-level surface and run `tilt level`)."
        )
    moved_across = set_roll is not None and (
        max(set_rolls) - min(set_rolls) > 0.2  # type: ignore[type-var]
    )
    if max(t["tilt_deg"] for t in sets) - min(t["tilt_deg"] for t in sets) > 0.2 or moved_across:
        raise CalibrationError(
            "The case moved between ball sets (its tilt changed): `balls --new` and keep it still."
        )
    distance = args.distance_m or kiosk_distance(args.kiosk)
    if distance is None:
        raise CalibrationError(
            "No distance for the hitting-spot ball: the kiosk has none set. Pass --distance-m."
        )
    planes = []
    for number, taken in enumerate(sets, 1):
        plane, reference = _solve_set(taken, args, distance)
        planes.append(plane)
        roll_text = (
            ""
            if plane.roll_deg is None
            else f", leaning {plane.roll_deg:+.2f} deg (+-{plane.sigma_roll_deg:.2f})"
        )
        out(
            f"Set {number}: lens {plane.height_m * 100:.2f} cm above ball {reference + 1}, "
            f"camera {plane.pitch_down_deg:+.3f} deg down (+-{plane.sigma_pitch_deg:.3f})"
            + roll_text
        )
    plane = combine_planes(planes)
    pinhole = Pinhole.for_frame(next(iter(shapes)), args.focal_px)
    calibration = calibrate(
        plane,
        set_tilt,
        zero,
        focal_px=pinhole.focal_px,
        cx=pinhole.cx,
        cy=pinhole.cy,
        roll_deg=args.roll_deg,
        roll_reading_deg=set_roll,
        details={"ball_sets": len(sets), "reference_distance_m": distance},
    )
    out(f"Hitting-spot ball at {distance:.3f} m")
    out(
        f"Lens {plane.height_m * 100:.1f} cm above that ball's centre "
        f"(+-{plane.sigma_height_m * 1000:.1f} mm); camera looks "
        f"{abs(plane.pitch_down_deg):.2f} deg {'down' if plane.pitch_down_deg >= 0 else 'up'} "
        f"along the mat (+-{plane.sigma_pitch_deg:.2f})"
    )
    out(
        f"Floor rises {zero.slope_up_deg:+.2f} deg toward the net; the tilt sensor reads "
        f"{zero.offset_deg:+.2f} deg when level ({zero.method})"
    )
    if plane.roll_deg is not None:
        out(
            f"Camera leans {plane.roll_deg:+.2f} deg across (+-{plane.sigma_roll_deg:.2f}; "
            "+ is its left side down) against the mat"
        )
    else:
        out(
            f"Camera lean across not measured (two balls side by side near the monitor do it); "
            f"taken as {args.roll_deg:+.2f} deg"
        )
    if zero.side_slope_deg is not None:
        out(
            f"Floor leans {zero.side_slope_deg:+.2f} deg across; every swing now reads the "
            "case's lean and turns the camera's view to match"
        )
    else:
        out("No sideways tilt readings: the lean across stays fixed")
    if len(planes) > 1:
        out(f"The sets agree to {plane.residual_px:.2f} px")
    if args.save:
        if args.geometry.exists():
            backup = args.geometry.with_name(
                args.geometry.stem + time.strftime("_%Y%m%d_%H%M%S") + args.geometry.suffix
            )
            backup.write_bytes(args.geometry.read_bytes())
            out(f"Old calibration kept as {backup.name}")
        calibration.save(args.geometry)
        out(f"Saved {args.geometry}; the recorder uses it from the next swing.")
    else:
        out("Not saved: run again with --save to use it.")
    return calibration


def command_check(args, out=print) -> dict:
    calibration = CameraCalibration.load(args.geometry)
    if calibration is None:
        raise CalibrationError("Not calibrated yet: see `--help`.")
    image, _info = take_still(args)
    tilt = take_tilt(args, 60)
    pinhole = Pinhole(calibration.focal_px, calibration.cx, calibration.cy)
    balls = find_balls(image, pinhole=pinhole, max_balls=4)
    if not balls:
        raise CalibrationError("No ball in view.")
    known = args.distance_m or kiosk_distance(args.kiosk)
    ball = balls[_pick_reference(balls, known, pinhole.focal_px)] if known else balls[0]
    distance = known or range_from_size(ball, pinhole.focal_px)
    try:
        auto = auto_height(
            ball.u,
            ball.v,
            distance,
            tilt["pitch_deg"],
            calibration,
            roll_reading_deg=tilt.get("roll_deg"),
        )
    except ValueError as error:
        raise CalibrationError(str(error)) from error
    out(
        f"Ball at ({ball.u:.1f}, {ball.v:.1f}) px, {distance:.2f} m away; tilt "
        f"{tilt['pitch_deg']:+.2f} deg; camera looks {auto.camera_pitch_down_deg:+.2f} deg down; "
        f"lens {auto.height_m * 100:.1f} cm above the ball's centre; camera leans "
        f"{auto.roll_deg:+.2f} deg across"
    )
    result = {
        "height_m": auto.height_m,
        "pitch_down_deg": auto.camera_pitch_down_deg,
        "roll_deg": auto.roll_deg,
        "picture_roll_deg": None,
    }
    # Three or more balls side by side: the picture says the lean too. A coin
    # under one side of the case must move this and the sensor's lean together.
    if len(balls) >= 3:
        try:
            plane = solve_plane(
                balls,
                reference_index=balls.index(ball),
                reference_distance_m=distance,
                focal_px=pinhole.focal_px,
                cx=pinhole.cx,
                cy=pinhole.cy,
                roll_deg=calibration.roll_deg,
            )
        except ValueError:
            plane = None
        if plane is not None and plane.roll_deg is not None:
            result["picture_roll_deg"] = plane.roll_deg
            out(
                f"The balls say the camera leans {plane.roll_deg:+.2f} deg against their surface "
                f"(+-{plane.sigma_roll_deg:.2f})"
            )
    return result


def command_show(args, out=print) -> CameraCalibration | None:
    calibration = CameraCalibration.load(args.geometry)
    if calibration is None:
        out(f"Not calibrated ({args.geometry} missing).")
        return None
    out(json.dumps(calibration.__dict__, indent=1, default=str))
    return calibration


COMMANDS = {
    "balls": command_balls,
    "tilt": command_tilt,
    "solve": command_solve,
    "check": command_check,
    "show": command_show,
}


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        COMMANDS[args.command](args)
    except CalibrationError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
