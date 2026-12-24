#!/usr/bin/env python3
"""Score OpenFlight against any commercial launch monitor hit side by side.

Reads the OpenFlight session log and the other monitor's CSV export (TrackMan,
Foresight, Uneekor, SkyTrak or a hand-typed sheet), works out which shots are
the same swing, and writes a report: missed shots, shots with no direction, and
the error of every measurement for each club.

    uv run python scripts/analysis/score_monitor_comparison.py \\
        --openflight ~/openflight_sessions/session_20260101_*.jsonl \\
        --reference export.csv --reference-name TrackMan \\
        --hit 7-iron=10 --hit driver=10 --output-dir ~/comparison

Writes ``report.md`` and ``comparison.csv`` (the layout ``compare_trackman.py``
writes, so the other analysis scripts read it). With ``--recorder`` pointing at
the swing recorder's session folder it also writes ``spin_truth.csv``, keyed by
the recorder's radar dumps, for checking spin measured offline.

How shots are paired
--------------------
``compare_trackman.py`` pairs the first shot with the first and so on, so one
missed shot shifts every later pair of that club. Here the two lists are lined
up as sequences that may skip shots on either side. When both have times, the
constant difference between the two clocks is found from the shots themselves
and only swings at the same moment may pair. Otherwise order, ball speed and
club decide, and the report says so.

No pair is dropped for disagreeing: a large ball-speed difference is listed to
check by hand but still counts, because it may be OpenFlight's error.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import compare_trackman as ct  # noqa: E402  pylint: disable=wrong-import-position
from reference_export import (  # noqa: E402  pylint: disable=wrong-import-position
    METRIC_KEYS,
    OVERRIDABLE_COLUMNS,
    MonitorShot,
    club_name,
    load_reference,
)

from openflight.cloud_shots import is_simulated  # noqa: E402  pylint: disable=wrong-import-position

# ---------------------------------------------------------------------------
# What is scored
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Metric:
    """One scored measurement, and how close counts as a pass."""

    key: str
    label: str
    unit: str
    target: float
    percent: bool = False  # target and errors are a percentage of the reference
    digits: int = 1


# The targets are starting points, not a standard: change them with --target.
METRICS = (
    Metric("ball_speed", "Ball speed", "mph", 2.0),
    Metric("club_speed", "Club speed", "mph", 3.0),
    Metric("launch_v", "Launch angle", "deg", 1.5),
    Metric("launch_h", "Direction", "deg", 1.5),
    Metric("spin", "Spin", "%", 10.0, percent=True, digits=0),
    Metric("spin_axis", "Spin axis", "deg", 3.0),
    Metric("carry", "Carry", "yd", 5.0),
    Metric("club_path", "Club path", "deg", 2.0),
    Metric("attack_angle", "Attack angle", "deg", 2.0),
)

# A pair further apart than this in ball speed is listed to check by hand.
CHECK_SPEED_MPH = 5.0
# How far a swing may sit from the clocks' usual difference. The kiosk stamps a
# shot after a readout that takes a few seconds, never the same number twice.
SAME_SWING_S = 10.0
# Beyond this the times alone do not settle it: the next ball can be 15 s away.
SURE_SWING_S = 5.0
# How closely the swings must agree on the clocks' difference, tightest first. With
# balls 12-20 s apart, matching each to its neighbour also agrees to within 10 s.
CLOCK_WINDOWS_S = (2.0, 4.0, SAME_SWING_S)
# Two clocks are trusted only if this share of the shorter list lines up...
MIN_CLOCK_SHARE = 0.6
# ...and no other difference between them explains nearly as many shots.
MAX_RUNNER_UP_SHARE = 0.75
MIN_CLOCK_SHOTS = 4
# Alignment costs. Two skips cost more than the worst pair, so a badly read
# shot stays paired with its swing instead of becoming a miss plus an extra.
SKIP_COST = 2.5
MAX_SPEED_COST = 2.5
UNKNOWN_SPEED_COST = 1.0
CLUB_MISMATCH_COST = 1.0  # and up to 1.0 more for times that differ

MEASURED_ANGLE_SOURCES = ("radar", "camera")
UNTIMED_BALL_SPEED = ("estimated", "unsure")


_CLUB_ORDER = ("driver", "wood", "hybrid", "iron", "pw", "gw", "sw", "lw")


def _club_sort_key(club: str) -> tuple:
    kind = club.split("-")[-1]
    rank = _CLUB_ORDER.index(kind) if kind in _CLUB_ORDER else len(_CLUB_ORDER)
    return (rank, club)


# ---------------------------------------------------------------------------
# OpenFlight's side
# ---------------------------------------------------------------------------


def _first(data: dict, *keys: str) -> Optional[float]:
    for key in keys:
        value = ct._to_float(data.get(key))  # pylint: disable=protected-access
        if value is not None:
            return value
    return None


def openflight_shot(shot: ct.Shot) -> MonitorShot:
    """Every scored value of one logged shot, and which are estimates."""
    data = shot.raw
    values = {
        "ball_speed": shot.ball_speed_mph,
        "club_speed": shot.club_speed_mph,
        "launch_v": shot.launch_angle_vertical,
        "launch_h": shot.launch_angle_horizontal,
        "spin": shot.spin_rpm,
        "spin_axis": _first(data, "spin_axis_deg"),
        "carry": shot.carry_yards,
        "club_path": _first(data, "club_path_deg", "experimental_fused_club_path_deg"),
        "attack_angle": _first(data, "club_angle_deg", "experimental_fused_attack_angle_deg"),
    }
    estimated = {"spin_axis", "carry"}  # always worked out, never read by a sensor
    for key, radar, camera in (
        ("club_path", "club_path_deg", "experimental_fused_club_path"),
        ("attack_angle", "club_angle_deg", "experimental_fused_attack_angle"),
    ):
        # The kiosk never acts on a low-confidence camera reading, so it is no measurement.
        if data.get(radar) is None and data.get(f"{camera}_confidence") == "low":
            estimated.add(key)
    if data.get("ball_speed_source") in UNTIMED_BALL_SPEED:
        estimated.add("ball_speed")
    for key, axis in (("launch_v", "vertical"), ("launch_h", "horizontal")):
        # Older logs name one source for both axes.
        source = data.get(f"launch_angle_{axis}_source") or data.get("angle_source")
        if source is not None and source not in MEASURED_ANGLE_SOURCES:
            estimated.add(key)
    if data.get("spin_source") == "calculated":
        estimated.add("spin")
    if "launch_h" in estimated:
        # The kiosk's neutral 0.0 stands for "not seen", never for "straight".
        values["launch_h"] = None
    present = {key: value for key, value in values.items() if value is not None}
    return MonitorShot(shot, present, estimated & set(present))


def load_openflight(paths: Iterable[Path]) -> list[MonitorShot]:
    """Every real shot in the session logs, in the order the logs are given."""
    return [
        openflight_shot(shot)
        for path in paths
        for shot in ct.load_openflight(path)
        if not is_simulated(shot.raw)
    ]


# ---------------------------------------------------------------------------
# Pairing
# ---------------------------------------------------------------------------


@dataclass
class ScoredPair:
    """The same swing on both monitors, or a swing only one of them has."""

    of: Optional[MonitorShot]
    ref: Optional[MonitorShot]
    doubt: str = ""  # why these may not be the same swing

    @property
    def club(self) -> str:
        """OpenFlight's club when it has one: its estimates used that club."""
        for side in (self.of, self.ref):
            if side is not None and side.club and side.club != "unknown":
                return side.club
        return "(no club)"

    @property
    def speed_gap(self) -> Optional[float]:
        """How far apart the ball speeds are, when both were read."""
        if self.of is None or self.ref is None:
            return None
        if self.of.ball_speed is None or self.ref.ball_speed is None:
            return None
        return abs(self.of.ball_speed - self.ref.ball_speed)

    @property
    def clubs_differ(self) -> bool:
        """Both monitors name a club and the names differ."""
        if self.of is None or self.ref is None:
            return False
        names = {self.of.club, self.ref.club} - {"", "unknown"}
        return len(names) > 1


@dataclass
class Pairing:
    """Every swing in order, and how the two lists were lined up."""

    pairs: list[ScoredPair]
    clock_offset: Optional[timedelta] = None  # reference clock minus OpenFlight's

    @property
    def both(self) -> list[ScoredPair]:
        """Swings both monitors saw."""
        return [pair for pair in self.pairs if pair.of and pair.ref]

    @property
    def missed(self) -> list[ScoredPair]:
        """Swings only the reference saw."""
        return [pair for pair in self.pairs if pair.of is None]

    @property
    def extra(self) -> list[ScoredPair]:
        """Swings only OpenFlight saw."""
        return [pair for pair in self.pairs if pair.ref is None]


def _offset_s(of: MonitorShot, ref: MonitorShot) -> Optional[float]:
    if of.shot.timestamp is None or ref.shot.timestamp is None:
        return None
    return (ref.shot.timestamp - of.shot.timestamp.replace(tzinfo=None)).total_seconds()


def find_clock_offset(of: list[MonitorShot], ref: list[MonitorShot]) -> Optional[float]:
    """Seconds the reference clock runs ahead, or None when the shots can't show it.

    The right difference is the one under which the most swings coincide with
    similar ball speeds. It has to explain most shots, and clearly more than
    any other difference does. A tight agreement is looked for first.
    """
    offsets = []
    for mine in of:
        for theirs in ref:
            offset = _offset_s(mine, theirs)
            if offset is None:
                continue
            gap = ScoredPair(mine, theirs).speed_gap
            if gap is None or gap <= 2 * CHECK_SPEED_MPH:
                offsets.append(offset)
    offsets.sort()
    needed = max(MIN_CLOCK_SHOTS, MIN_CLOCK_SHARE * min(len(of), len(ref)))
    for window in CLOCK_WINDOWS_S:
        best = _busiest_offset(offsets, window, needed)
        if best is not None:
            return best
    return None


def _busiest_offset(offsets: list[float], window: float, needed: float) -> Optional[float]:
    """The middle of the busiest ``window`` seconds, if it clearly beats the others."""
    runs = []
    end = 0
    for start, low in enumerate(offsets):
        while end < len(offsets) and offsets[end] <= low + window:
            end += 1
        runs.append((end - start, statistics.median(offsets[start:end])))
    if not runs:
        return None
    count, best = max(runs)
    others = [size for size, middle in runs if abs(middle - best) > window]
    if count < needed or max(others, default=0) > MAX_RUNNER_UP_SHARE * count:
        return None
    return best


def _pair_cost(of: MonitorShot, ref: MonitorShot) -> float:
    pair = ScoredPair(of, ref)
    gap = pair.speed_gap
    cost = UNKNOWN_SPEED_COST if gap is None else min(gap / CHECK_SPEED_MPH, MAX_SPEED_COST)
    return cost + (CLUB_MISMATCH_COST if pair.clubs_differ else 0.0)


def pair_swings(
    of: list[MonitorShot], ref: list[MonitorShot], *, use_clocks: bool = True
) -> Pairing:
    """Line the two lists up in order, skipping shots only one monitor has."""
    offset = find_clock_offset(of, ref) if use_clocks else None

    def cost(mine: MonitorShot, theirs: MonitorShot) -> float:
        if offset is not None:
            apart = _offset_s(mine, theirs)
            if apart is not None:
                late = abs(apart - offset)
                if late > SAME_SWING_S:
                    return math.inf
                return _pair_cost(mine, theirs) + late / SAME_SWING_S
        return _pair_cost(mine, theirs)

    # best[i][j]: the cheapest way to line up the first i and first j shots.
    best = [[0.0] * (len(ref) + 1) for _ in range(len(of) + 1)]
    for i in range(len(of) + 1):
        for j in range(len(ref) + 1):
            if i == 0 or j == 0:
                best[i][j] = SKIP_COST * (i + j)
                continue
            best[i][j] = min(
                best[i - 1][j - 1] + cost(of[i - 1], ref[j - 1]),
                best[i - 1][j] + SKIP_COST,
                best[i][j - 1] + SKIP_COST,
            )
    pairs = []
    i, j = len(of), len(ref)
    while i or j:
        if i and j and best[i][j] == best[i - 1][j - 1] + cost(of[i - 1], ref[j - 1]):
            i, j = i - 1, j - 1
            pairs.append(ScoredPair(of[i], ref[j]))
        elif i and best[i][j] == best[i - 1][j] + SKIP_COST:
            i -= 1
            pairs.append(ScoredPair(of[i], None))
        else:
            j -= 1
            pairs.append(ScoredPair(None, ref[j]))
    pairs.reverse()
    _mark_doubts(pairs, offset, unsettled=use_clocks and offset is None)
    return Pairing(pairs, None if offset is None else timedelta(seconds=offset))


def _mark_doubts(pairs: list[ScoredPair], offset: Optional[float], *, unsettled: bool) -> None:
    """Say which pairs could be two different swings.

    ``unsettled``: the times were tried, and did not show the clocks' difference.
    """
    skipped = {pair.club for pair in pairs if pair.of is None or pair.ref is None}
    for pair in pairs:
        if pair.of is None or pair.ref is None:
            continue
        apart = _offset_s(pair.of, pair.ref)
        if apart is not None and offset is not None:
            if abs(apart - offset) > SURE_SWING_S:
                pair.doubt = f"times {abs(apart - offset):.0f} s off the usual difference"
        elif apart is not None and unsettled:
            pair.doubt = "paired by order, and the times could not confirm it"
        elif pair.club in skipped:
            pair.doubt = "paired by order, and a shot with this club is missing"
        elif pair.speed_gap is None:
            pair.doubt = "paired by order, with no ball speed to confirm it"
        else:
            # One ball missed by each monitor leaves two lists that line up perfectly.
            pair.doubt = "paired by order, which cannot show a ball each monitor missed"


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Score:
    """How one measurement did over a group of shots (OpenFlight minus reference)."""

    count: int
    possible: int  # shots the reference could have judged
    typical: float  # median size of the error
    bias: float  # median error: the part that is the same every time
    scatter: float  # median size of the error once the bias is taken out
    worst: float
    within: int


def _error(pair: ScoredPair, metric: Metric) -> Optional[float]:
    mine = pair.of.values.get(metric.key) if pair.of else None
    theirs = pair.ref.values.get(metric.key) if pair.ref else None
    if mine is None or theirs is None or (metric.percent and not theirs):
        return None
    return (mine / theirs - 1) * 100 if metric.percent else mine - theirs


def _usable(pair: ScoredPair, metric: Metric) -> bool:
    """The reference has a value here worth judging against."""
    if pair.ref is None or metric.key not in pair.ref.values:
        return False
    # Carry is calculated by every indoor monitor; it is compared and labelled.
    return metric.key == "carry" or metric.key not in pair.ref.estimated


def score(
    pairs: Iterable[ScoredPair], metric: Metric, *, estimates: bool = False
) -> Optional[Score]:
    """Score OpenFlight's readings, or with ``estimates`` its estimates."""
    usable = [pair for pair in pairs if pair.of and _usable(pair, metric)]
    errors = [
        error
        for pair in usable
        if (metric.key in pair.of.estimated) == estimates
        and (error := _error(pair, metric)) is not None
    ]
    if not errors:
        return None
    bias = statistics.median(errors)
    return Score(
        count=len(errors),
        possible=len(usable),
        typical=statistics.median(abs(error) for error in errors),
        bias=bias,
        scatter=statistics.median(abs(error - bias) for error in errors),
        worst=max(errors, key=abs),
        within=sum(abs(error) <= metric.target for error in errors),
    )


def direction_looks_reversed(pairs: Iterable[ScoredPair]) -> bool:
    """The two monitors' directions move opposite ways."""
    both = [
        (pair.of.values["launch_h"], pair.ref.values["launch_h"])
        for pair in pairs
        if pair.of and pair.ref and "launch_h" in pair.of.values and "launch_h" in pair.ref.values
    ]
    if len(both) < 5:
        return False
    return ct._correlation(*map(list, zip(*both))) < -0.6  # pylint: disable=protected-access


# ---------------------------------------------------------------------------
# The swing recorder's own files
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RecordedSwing:
    """One camera-triggered swing in the recorder's ``radar.jsonl``."""

    sequence: int
    trigger: float
    kiosk_shot: Optional[int]
    dump_number: Optional[int]  # the matching capture in ops243.jsonl


def _read_jsonl(path: Path) -> list[dict]:
    entries = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue  # a line cut short by a power loss
    return entries


def load_recorder(folder: Path) -> list[RecordedSwing]:
    """Every swing the recorder caught, joined to its radar dump."""
    dumps = [
        (entry["trigger_timestamp"], entry.get("shot_number"))
        for entry in _read_jsonl(folder / "ops243.jsonl")
        if entry.get("trigger_timestamp") is not None
    ]
    swings = []
    for entry in _read_jsonl(folder / "radar.jsonl"):
        trigger = entry.get("trigger_timestamp")
        if trigger is None:
            continue
        near = sorted((abs(when - trigger), number) for when, number in dumps)
        posted = re.match(r"on screen as shot (\d+)", str(entry.get("kiosk") or ""))
        swings.append(
            RecordedSwing(
                sequence=entry.get("sequence"),
                trigger=float(trigger),
                kiosk_shot=int(posted[1]) if posted else None,
                dump_number=near[0][1] if near and near[0][0] <= 0.5 else None,
            )
        )
    return swings


def _wall_clock_s(stamp: datetime) -> float:
    return stamp.replace(tzinfo=timezone.utc).timestamp()


def match_recorder(pairing: Pairing, swings: list[RecordedSwing]) -> dict[int, RecordedSwing]:
    """Position in ``pairing.pairs`` -> the recorder's swing for it.

    A shot on screen is found by the number the recorder logged for it. One
    that never reached the screen is found by time, when both clocks are known.
    """
    lags = []  # kiosk wall clock minus recorder epoch, for shots sharing a number
    for pair in pairing.pairs:
        if pair.of is None or pair.of.shot.timestamp is None:
            continue
        for swing in swings:
            if swing.kiosk_shot is not None and swing.kiosk_shot == pair.of.shot.shot_number:
                lags.append(_wall_clock_s(pair.of.shot.timestamp) - swing.trigger)
    if not lags:
        return {}
    # Shot numbers restart with the kiosk, so keep only the usual difference.
    lag = max(lags, key=lambda one: sum(abs(one - other) <= SAME_SWING_S for other in lags))
    candidates = []  # (seconds apart, pair, swing)
    for index, pair in enumerate(pairing.pairs):
        if pair.of is not None:
            stamp, allowed = pair.of.shot.timestamp, SAME_SWING_S
        elif pairing.clock_offset is not None and pair.ref.shot.timestamp is not None:
            stamp, allowed = pair.ref.shot.timestamp - pairing.clock_offset, SURE_SWING_S
        else:
            continue
        if stamp is None:
            continue
        shown_as = pair.of.shot.shot_number if pair.of else None
        for position, swing in enumerate(swings):
            apart = abs(_wall_clock_s(stamp) - swing.trigger - lag)
            if swing.kiosk_shot == shown_as and apart <= allowed:
                candidates.append((apart, index, position))
    # Closest first, and each swing once: one radar dump is one ball.
    matched: dict[int, RecordedSwing] = {}
    taken: set[int] = set()
    for _, index, position in sorted(candidates):
        if index not in matched and position not in taken:
            matched[index] = swings[position]
            taken.add(position)
    return matched


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def _shared_pair(pair: ScoredPair) -> ct.Pair:
    """The compare_trackman row. Other scripts take only "good" ones as truth."""
    of = pair.of.shot if pair.of else None
    ref = pair.ref.shot if pair.ref else None
    if ref is None:
        return ct.Pair(of, None, "unmatched_openflight", "only OpenFlight has this shot")
    if of is None:
        return ct.Pair(None, ref, "unmatched_trackman", "OpenFlight missed this shot")
    of = replace(of, club=pair.club)
    if pair.speed_gap is not None and pair.speed_gap > CHECK_SPEED_MPH:
        notes = "; ".join(filter(None, (f"{pair.speed_gap:.1f} mph apart", pair.doubt)))
        return ct.Pair(of, ref, "ball_speed_mismatch", notes)
    return ct.Pair(of, ref, "unsure_pair" if pair.doubt else "good", pair.doubt)


def shared_pairs(pairing: Pairing) -> list[ct.Pair]:
    """All pairs in compare_trackman's own form."""
    return [_shared_pair(pair) for pair in pairing.pairs]


def spin_truth_pairs(pairing: Pairing, recorded: dict[int, RecordedSwing]) -> list[ct.Pair]:
    """Reference spin keyed by the recorder's radar dump instead of the shot number.

    Doubtful pairs keep their label, so a script that takes only "good" rows as
    truth never judges a radar reading by another swing's spin.
    """
    rows = []
    for index, swing in sorted(recorded.items()):
        pair = pairing.pairs[index]
        if pair.ref is None or swing.dump_number is None or pair.ref.shot.spin_rpm is None:
            continue
        if pair.of is None:
            # Never on screen, so only its time says which swing it was.
            shot = ct.Shot("of", swing.dump_number, None, pair.club)
            rows.append(ct.Pair(shot, pair.ref.shot, "good", "never shown; matched by time"))
            continue
        row = _shared_pair(pair)
        rows.append(replace(row, of=replace(row.of, shot_number=swing.dump_number)))
    return rows


def _number(value: float, metric: Metric, *, signed: bool = False) -> str:
    text = f"{value:+.{metric.digits}f}" if signed else f"{value:.{metric.digits}f}"
    return "0" if float(text) == 0 else text


_TABLE_HEAD = (
    "| | Shots | Usual error | Always off by | Scatter | Worst | On target |",
    "|---|---:|---:|---:|---:|---:|---:|",
)


def _score_row(name: str, result: Score, metric: Metric) -> str:
    return (
        f"| {name} | {result.count} of {result.possible} "
        f"| {_number(result.typical, metric)} "
        f"| {_number(result.bias, metric, signed=True)} "
        f"| {_number(result.scatter, metric)} "
        f"| {_number(result.worst, metric, signed=True)} "
        f"| {result.within} of {result.count} |"
    )


def _where(pair: ScoredPair, pairing: Pairing) -> str:
    """How to find a shot again: OpenFlight's number, or its time on that clock."""
    if pair.of is not None:
        return f"shot {pair.of.shot.shot_number}"
    ref = pair.ref.shot
    if ref.timestamp is not None and pairing.clock_offset is not None:
        return f"about {ref.timestamp - pairing.clock_offset:%H:%M:%S} on OpenFlight's clock"
    if ref.shot_number is not None:
        return f"reference shot {ref.shot_number}"
    return "time unknown"


def _speed(side: Optional[MonitorShot]) -> str:
    speed = side.values.get("ball_speed") if side else None
    return "no speed" if speed is None else f"{speed:.0f} mph"


def _count_section(pairing: Pairing, hit: dict[str, int], name: str) -> list[str]:
    clubs = sorted({pair.club for pair in pairing.pairs} | set(hit), key=_club_sort_key)
    lines = [
        "## Shots caught",
        "",
        f"| Club | Balls hit | OpenFlight | {name} | No direction | Speed not measured |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    totals = [0] * 5
    for club in [*clubs, None]:
        if club is None:
            cells = totals
        else:
            pairs = [pair for pair in pairing.pairs if pair.club == club]
            mine = [pair.of for pair in pairs if pair.of]
            cells = [
                hit.get(club, len(pairs)),
                len(mine),
                sum(pair.ref is not None for pair in pairs),
                sum("launch_h" not in shot.values for shot in mine),
                sum(shot.ball_speed is None for shot in mine),
            ]
            totals = [total + cell for total, cell in zip(totals, cells)]
        lines.append(f"| {club or '**All**'} | " + " | ".join(map(str, cells)) + " |")
    lines.append("")
    if not hit:
        lines += [
            "Balls hit is every swing either monitor saw. A ball both missed is not in it: "
            "count them as you hit and pass `--hit CLUB=COUNT`.",
            "",
        ]
    return lines


def _shot_lists(
    pairing: Pairing, recorded: Optional[dict[int, RecordedSwing]], name: str
) -> list[str]:
    lines = []
    if pairing.missed:
        lines += ["## Missed by OpenFlight", ""]
        for index, pair in enumerate(pairing.pairs):
            if pair.of is not None:
                continue
            line = f"- {pair.club}, {_speed(pair.ref)}, {_where(pair, pairing)}"
            if recorded is not None and pairing.clock_offset is not None:
                swing = recorded.get(index)
                line += (
                    f". Recorded as swing {swing.sequence} but never shown"
                    if swing
                    else ". Not recorded either"
                )
            lines.append(line)
        lines.append("")
    if pairing.extra:
        lines += [f"## Only on OpenFlight ({name} missed it, or it was not a shot)", ""]
        lines += [f"- {p.club}, {_speed(p.of)}, {_where(p, pairing)}" for p in pairing.extra]
        lines.append("")
    # Paired by order, every shot near a missing one is in doubt; the report says so once.
    by_time = pairing.clock_offset is not None
    check = [
        pair
        for pair in pairing.both
        if (pair.speed_gap or 0) > CHECK_SPEED_MPH or pair.clubs_differ or (by_time and pair.doubt)
    ]
    if check:
        lines += ["## Check these by hand (they still count above)", ""]
        for pair in check:
            line = f"- {pair.club}, {_where(pair, pairing)}: OpenFlight {_speed(pair.of)}, "
            line += f"{name} {_speed(pair.ref)}"
            if pair.clubs_differ:
                line += f" (OpenFlight had {pair.of.club}, {name} had {pair.ref.club})"
            if by_time and pair.doubt:
                line += f". Perhaps two different swings: {pair.doubt}"
            lines.append(line)
        lines.append("")
    return lines


def _metric_sections(pairing: Pairing, metrics: Iterable[Metric]) -> list[str]:
    lines = []
    clubs = sorted({pair.club for pair in pairing.both}, key=_club_sort_key)
    for metric in metrics:
        for estimates in (False, True):
            total = score(pairing.both, metric, estimates=estimates)
            if total is None:
                continue
            title = f"## {metric.label} ({metric.unit})"
            if metric.key == "carry":
                title += ", calculated by both"
            elif estimates:
                low = metric.key in ("club_path", "attack_angle")
                title += ", low-confidence readings" if low else ", OpenFlight's estimate"
            lines += [title, "", f"On target means within {metric.target:g} {metric.unit}.", ""]
            lines += _TABLE_HEAD
            for club in clubs:
                group = [pair for pair in pairing.both if pair.club == club]
                result = score(group, metric, estimates=estimates)
                if result is not None:
                    lines.append(_score_row(club, result, metric))
            lines += [_score_row("**All**", total, metric), ""]
    return lines


def build_report(
    pairing: Pairing,
    *,
    name: str = "Reference",
    metrics: Iterable[Metric] = METRICS,
    hit: Optional[dict[str, int]] = None,
    notes: Iterable[str] = (),
    recorded: Optional[dict[int, RecordedSwing]] = None,
) -> str:
    """The whole comparison as Markdown."""
    metrics = tuple(metrics)
    seen = len(pairing.both) + len(pairing.missed)
    lines = [
        f"# OpenFlight against {name}",
        "",
        f"OpenFlight caught {'at most ' if pairing.clock_offset is None else ''}"
        f"{len(pairing.both)} of the {seen} shots {name} saw.",
        "",
    ]
    scored = []
    for metric in metrics:
        estimated = metric.key == "carry"
        result = score(pairing.both, metric, estimates=estimated)
        if result is None and metric.key == "spin":
            estimated = True  # the rig does not measure spin yet: say how its guess did
            result = score(pairing.both, metric, estimates=True)
        if result is not None:
            kind = " (estimated)" if estimated else ""
            scored.append(
                f"- **{metric.label}{kind}:** usually within {_number(result.typical, metric)} "
                f"{metric.unit}, on target {result.within} of {result.count}"
            )
    lines += [*scored, ""] if scored else []
    if pairing.clock_offset is not None:
        unsure = sum(bool(pair.doubt) for pair in pairing.both)
        line = "Shots were matched by time."
        if unsure:
            line += f" {unsure} pair(s) may still be two different swings; they are listed below."
        lines += [line, ""]
    else:
        lines += [
            "Shots were matched by order, club and ball speed because the clocks could not be "
            "lined up. Some misses may be hidden: if each monitor missed a different ball, the "
            "lists still line up, one ball apart. So no pair is certain, and none is marked as "
            "truth for other scripts.",
            "",
        ]
    warnings = list(notes)
    if len(pairing.missed) >= 3 and len(pairing.extra) >= 3:
        warnings.append(
            "Both monitors have several shots the other lacks. A clock may have changed "
            "partway: try `--pair-by order` and compare."
        )
    if direction_looks_reversed(pairing.both):
        warnings.append(
            f"{name}'s directions run opposite to OpenFlight's. Its export probably counts left "
            "as positive: run again with `--flip-direction`."
        )
    if warnings:
        lines += ["## Read this first", "", *(f"- {warning}" for warning in warnings), ""]
    lines += _count_section(pairing, hit or {}, name)
    lines += _shot_lists(pairing, recorded, name)
    lines += _metric_sections(pairing, metrics)
    lines += [
        "## What the columns mean",
        "",
        f"Errors are OpenFlight minus {name}; for direction, spin axis and path, plus is right.",
        "",
        "- **Shots:** how many OpenFlight had a value for, of those it could be judged on.",
        "- **Usual error:** half the shots were closer than this.",
        "- **Always off by:** the middle error. For direction, most of it is the two monitors "
        "being aimed slightly differently.",
        "- **Scatter:** the usual error once that constant part is removed.",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def _assignments(items: Iterable[str], flag: str) -> dict[str, str]:
    found = {}
    for item in items:
        key, equals, value = item.partition("=")
        if not equals or not key.strip() or not value.strip():
            raise ValueError(f"{flag} needs NAME=VALUE, not {item!r}")
        found[key.strip()] = value.strip()
    return found


def _known(names: Iterable[str], allowed: Iterable[str], flag: str) -> None:
    unknown = sorted(set(names) - set(allowed))
    if unknown:
        raise ValueError(f"{flag}: unknown {', '.join(unknown)}. Use: {', '.join(allowed)}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add = parser.add_argument
    add("--openflight", required=True, nargs="+", type=Path, help="session log(s), oldest first")
    add("--reference", required=True, type=Path, help="the other monitor's CSV export")
    add("--reference-name", default="Reference", help="what to call it in the report")
    add("--output-dir", required=True, type=Path)
    add("--recorder", type=Path, help="swing recorder session folder (radar.jsonl, ops243.jsonl)")
    add("--hit", action="append", default=[], metavar="CLUB=COUNT", help="balls really hit")
    add("--target", action="append", default=[], metavar="METRIC=VALUE", help="on-target limit")
    add("--club", action="append", default=[], metavar="THEIRS=OURS", help="rename a club")
    add("--column", action="append", default=[], metavar="FIELD=HEADER", help="name a column")
    add(
        "--not-measured",
        action="append",
        default=[],
        metavar="METRIC",
        help="the reference only calculates this, so do not judge by it",
    )
    add("--flip-direction", action="store_true", help="the reference counts left as positive")
    add("--newest-first", action="store_true", help="the export lists the last shot first")
    add("--overwrite", action="store_true", help="replace an earlier report in --output-dir")
    add("--pair-by", choices=("time", "order"), default="time")
    return parser


def _check_outputs(outputs: list[Path], inputs: list[Path], overwrite: bool) -> None:
    """Never write over an input, nor over an earlier report unless told to."""
    sources = {path.resolve() for path in inputs}
    for path in outputs:
        if path.resolve() in sources:
            raise ValueError(f"{path} is one of the inputs. Choose another --output-dir")
        if path.exists() and not overwrite:
            raise ValueError(f"{path} already exists. Add --overwrite or choose another folder")


def run(args: argparse.Namespace) -> str:
    """Read, pair, score and write; returns the report."""
    targets = _assignments(args.target, "--target")
    _known(targets, METRIC_KEYS, "--target")
    _known(args.not_measured, METRIC_KEYS, "--not-measured")
    columns = _assignments(args.column, "--column")
    _known(columns, OVERRIDABLE_COLUMNS, "--column")
    renames = {
        theirs.lower(): club_name(ours)
        for theirs, ours in _assignments(args.club, "--club").items()
    }
    hit = {club_name(club): int(count) for club, count in _assignments(args.hit, "--hit").items()}
    metrics = [
        replace(metric, target=float(targets.get(metric.key, metric.target))) for metric in METRICS
    ]
    outputs = [args.output_dir / name for name in ("report.md", "comparison.csv")]
    if args.recorder:
        outputs.append(args.output_dir / "spin_truth.csv")
    _check_outputs(outputs, [*args.openflight, args.reference], args.overwrite)
    mine = load_openflight(args.openflight)
    reference = load_reference(
        args.reference,
        renames=renames,
        columns=columns,
        flip_direction=args.flip_direction,
        not_measured=args.not_measured,
        newest_first=args.newest_first,
    )
    for name, shots in (("OpenFlight log", mine), (args.reference.name, reference.shots)):
        if not shots:
            raise ValueError(f"No shots found in the {name}")
    pairing = pair_swings(mine, reference.shots, use_clocks=args.pair_by == "time")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    recorded = None
    if args.recorder:
        swings = load_recorder(args.recorder)
        if not swings:
            raise ValueError(f"No recorded swings in {args.recorder}")
        recorded = match_recorder(pairing, swings)
        ct.write_comparison_csv(
            spin_truth_pairs(pairing, recorded), args.output_dir / "spin_truth.csv"
        )
    ct.write_comparison_csv(shared_pairs(pairing), args.output_dir / "comparison.csv")
    report = build_report(
        pairing,
        name=args.reference_name,
        metrics=metrics,
        hit=hit,
        notes=reference.notes,
        recorded=recorded,
    )
    (args.output_dir / "report.md").write_text(report, encoding="utf-8")
    return report


def main(argv: Optional[list[str]] = None) -> int:
    """Command-line entry point."""
    args = _parser().parse_args(argv)
    try:
        print(run(args))
    except (OSError, ValueError) as error:
        print(f"Could not score this: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
