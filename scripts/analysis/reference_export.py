"""Read any launch monitor's CSV export into shots OpenFlight can be scored on.

Every brand names, signs and measures its columns differently, so this finds the
header row wherever it is, converts to mph and yards, and makes right positive
("3.2 L" is -3.2). Whatever it cannot read or has to assume is noted for the
report instead of being guessed at quietly. Used by ``score_monitor_comparison.py``.
"""

from __future__ import annotations

import csv
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import compare_trackman as ct  # noqa: E402  pylint: disable=wrong-import-position

METRIC_KEYS = (
    "ball_speed",
    "club_speed",
    "launch_v",
    "launch_h",
    "spin",
    "spin_axis",
    "carry",
    "club_path",
    "attack_angle",
)


@dataclass
class MonitorShot:
    """One monitor's shot: the shared record, plus every scored value."""

    shot: ct.Shot
    values: dict[str, float] = field(default_factory=dict)
    estimated: set[str] = field(default_factory=set)

    @property
    def club(self) -> str:
        """The normalized club name, or an empty string."""
        return self.shot.club

    @property
    def ball_speed(self) -> Optional[float]:
        """Ball speed fit for pairing: one the monitor actually read."""
        return None if "ball_speed" in self.estimated else self.values.get("ball_speed")


# ---------------------------------------------------------------------------
# Clubs
# ---------------------------------------------------------------------------

_WEDGE_LOFTS = ((44, 49, "pw"), (50, 53, "gw"), (54, 57, "sw"), (58, 64, "lw"))
_WEDGE_WORDS = (
    ("pitching", "pw"),
    ("gap", "gw"),
    ("approach", "gw"),
    ("sand", "sw"),
    ("lob", "lw"),
)


def club_name(raw: object, renames: Optional[dict[str, str]] = None) -> str:
    """OpenFlight's name for a club; wedges named by loft ("52 Wedge") included."""
    text = str(raw or "").strip().lower()
    if renames and text in renames:
        return renames[text]
    name = ct.normalize_club(text)
    if name != text or not name:
        return name
    for word, wedge in _WEDGE_WORDS:
        if word in text:
            return wedge
    compact = re.fullmatch(r"(\d)\s*(iron|wood|hybrid)|(iron|wood|hybrid)\s*(\d)", text)
    if compact:
        return f"{compact[1] or compact[4]}-{compact[2] or compact[3]}"
    loft = re.fullmatch(r"(\d{2})\s*(?:°|deg|degrees?)?\s*(?:wedge|w)?", text)
    if loft:
        for low, high, wedge in _WEDGE_LOFTS:
            if low <= int(loft[1]) <= high:
                return wedge
    return name


# ---------------------------------------------------------------------------
# The reference monitor's side
# ---------------------------------------------------------------------------

# Column names after _plain_header. Checked in this order, exact match only:
# loose matching picks "Last data Point - Time" for a time, or "Carry Flat -
# Ball Speed" for the ball speed.
REFERENCE_COLUMNS: dict[str, tuple[str, ...]] = {
    "club": ("club", "club type", "club name"),
    "shot_number": ("shot number", "shot no", "shot", "no", "number", ""),
    "timestamp": ("date time", "datetime", "timestamp", "shot time", "date"),
    "time": ("time", "time of day"),
    "ball_speed": ("ball speed", "ballspeed", "ball velocity"),
    "club_speed": ("club speed", "clubspeed", "club head speed", "clubhead speed"),
    "launch_v": (
        "launch angle",
        "vertical launch angle",
        "vertical launch",
        "launch angle v",
        "launch v",
        "vla",
    ),
    "launch_h": (
        "launch direction",
        "horizontal launch angle",
        "horizontal launch",
        "launch angle h",
        "launch h",
        "side angle",
        "azimuth",
        "hla",
    ),
    "spin": ("spin rate", "spinrate", "total spin", "spin"),
    "spin_type": ("spin rate type",),
    "back_spin": ("back spin", "backspin"),
    "side_spin": ("side spin", "sidespin"),
    "spin_axis": ("spin axis", "spin tilt axis", "spin tilt", "axis tilt"),
    "carry": ("carry flat length", "carry distance", "carry"),
    "club_path": ("club path", "swing path", "path"),
    "attack_angle": ("attack angle", "angle of attack", "aoa"),
}
SIGNED_COLUMNS = ("launch_h", "side_spin", "spin_axis", "club_path")
OVERRIDABLE_COLUMNS = tuple(REFERENCE_COLUMNS)

_SPEED_TO_MPH = {"mph": 1.0, "kph": 1 / 1.609344, "m/s": 2.236936}
_LENGTH_TO_YD = {"yd": 1.0, "m": 1.093613, "ft": 1 / 3}
_UNIT_WORDS = {
    "mph": "mph",
    "mi/h": "mph",
    "kph": "kph",
    "km/h": "kph",
    "kmh": "kph",
    "m/s": "m/s",
    "mps": "m/s",
    "yd": "yd",
    "yds": "yd",
    "yards": "yd",
    "yard": "yd",
    "m": "m",
    "meters": "m",
    "metres": "m",
    "ft": "ft",
    "feet": "ft",
}
_SUMMARY_ROWS = re.compile(
    r"^(average|avg\.?|mean|median|total|std\.?\s*dev.*|standard deviation|consistency|deviation)$",
    re.IGNORECASE,
)
_SIDED_NUMBER = re.compile(
    r"^(?P<before>[LR]|left|right)?\s*(?P<number>[-+]?\d*\.?\d+)\s*(?:°|deg|rpm)?\s*"
    r"(?P<after>[LR]|left|right)?$",
    re.IGNORECASE,
)


def _header_unit(header: str) -> Optional[str]:
    """The unit named in a header or units-row cell: "Carry (m)", "[mph]"."""
    named = re.findall(r"[\[(]([^\])]*)[\])]", header)
    words = named or header.replace("_", " ").split()[-1:]
    for word in words:
        unit = _UNIT_WORDS.get(word.strip().lower())
        if unit:
            return unit
    return None


def _plain_header(header: str) -> str:
    """A header without units, punctuation or case: "Ball Speed (mph)" -> "ball speed"."""
    text = re.sub(r"[\[(][^\])]*[\])]", " ", header.lstrip("\ufeff").lower())
    text = " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())
    without_unit = re.sub(
        r" (mph|kph|kmh|km h|mps|m s|yds?|yards|meters|metres|m|ft|deg|rpm)$", "", text
    )
    return without_unit


def parse_side(cell: object) -> Optional[float]:
    """A sideways number, right positive: "3.2 L" and "L3.2" are -3.2.

    Raises ValueError for text that is neither blank nor a number.
    """
    text = str(cell or "").strip().replace("\u2212", "-")
    if text in ("", "-", "--"):
        return None
    match = _SIDED_NUMBER.match(text)
    if match is None or (match["before"] and match["after"]):
        raise ValueError(f"not a sideways number: {text}")
    value = float(match["number"])
    side = (match["before"] or match["after"] or "").lower()[:1]
    if side == "l":
        return -abs(value)
    return abs(value) if side == "r" else value


def parse_number(cell: object) -> Optional[float]:
    """A plain number, None when blank; ValueError for any other text."""
    text = str(cell or "").strip().replace("\u2212", "-")
    if text in ("", "-", "--"):
        return None
    text = re.sub(r"(?<=\d),(?=\d{3}(\D|$))", "", text)
    match = re.fullmatch(r"([-+]?\d*\.?\d+)\s*(?:°|[a-z/%]+)?", text, re.IGNORECASE)
    if match is None:
        raise ValueError(f"not a number: {text}")
    return float(match[1])


@dataclass
class ReferenceLog:
    """The other monitor's shots, and anything the reader should know."""

    shots: list[MonitorShot]
    columns: dict[str, str]
    notes: list[str] = field(default_factory=list)


def _read_table(path: Path) -> tuple[list[str], list[list[str]], bool]:
    """(headers, rows, decimal comma) from a CSV with any preamble and separator."""
    text = path.read_text(encoding="utf-8-sig", errors="replace").lstrip("\ufeff")
    lines = text.splitlines()
    ball_speed = set(REFERENCE_COLUMNS["ball_speed"])
    for start, line in enumerate(lines):
        delimiter = max(",;\t", key=line.count)
        if line.lower().startswith("sep=") or not line.count(delimiter):
            continue
        headers = next(csv.reader([line], delimiter=delimiter))
        if ball_speed & {_plain_header(header) for header in headers}:
            rows = list(csv.reader(lines[start + 1 :], delimiter=delimiter))
            return [header.strip() for header in headers], rows, delimiter == ";"
    raise ValueError(
        f"No ball speed column found in {path.name}. If the export names it differently, "
        "rename that heading to 'Ball Speed'."
    )


def _find_columns(headers: list[str], overrides: dict[str, str]) -> dict[str, int]:
    """Field name -> column position."""
    plain = [_plain_header(header) for header in headers]
    found: dict[str, int] = {}
    for name, header in overrides.items():
        if header not in headers:
            raise ValueError(f"No column called {header!r}. Columns: {', '.join(headers)}")
        found[name] = headers.index(header)
    for name, aliases in REFERENCE_COLUMNS.items():
        for alias in aliases:
            if name not in found and alias in plain:
                found[name] = plain.index(alias)
    return found


def _is_units_row(row: list[str]) -> bool:
    filled = [cell.strip() for cell in row if cell.strip()]
    return bool(filled) and all(re.fullmatch(r"[\[(].*[\])]", cell) for cell in filled)


def _is_not_a_shot(row: list[str], headers: list[str]) -> bool:
    cells = [cell.strip() for cell in row]
    if not any(cells) or cells == headers:
        return True
    return any(_SUMMARY_ROWS.match(cell) for cell in cells[:4])


def load_reference(
    path: Path,
    *,
    renames: Optional[dict[str, str]] = None,
    columns: Optional[dict[str, str]] = None,
    flip_direction: bool = False,
    not_measured: Iterable[str] = (),
    newest_first: bool = False,
) -> ReferenceLog:
    """Read another monitor's export into shots, right-positive, mph and yards."""
    headers, rows, decimal_comma = _read_table(path)
    found = _find_columns(headers, columns or {})
    units = {name: _header_unit(headers[index]) for name, index in found.items()}
    unreadable: Counter[str] = Counter()
    log = ReferenceLog([], {name: headers[index] for name, index in found.items()})

    def cell(row: list[str], name: str) -> str:
        index = found.get(name)
        return row[index].strip() if index is not None and index < len(row) else ""

    def number(row: list[str], name: str) -> Optional[float]:
        text = cell(row, name)
        if decimal_comma:
            text = text.replace(",", ".")
        try:
            return parse_side(text) if name in SIGNED_COLUMNS else parse_number(text)
        except ValueError:
            unreadable[headers[found[name]]] += 1
            return None

    for row in rows:
        if _is_units_row(row):
            for name, index in found.items():
                units[name] = _header_unit(row[index]) if index < len(row) else units[name]
            continue
        if _is_not_a_shot(row, headers):
            continue
        shot = _reference_shot(row, cell, number, units, renames)
        if not shot.values:
            continue
        if flip_direction:
            for name in ("launch_h", "spin_axis", "club_path"):
                if name in shot.values:
                    shot.values[name] = -shot.values[name]
        shot.estimated |= set(not_measured) & set(shot.values)
        shot.shot = _as_shared_record(shot)
        log.shots.append(shot)

    _put_in_order(log.shots, newest_first)
    for header, count in unreadable.items():
        log.notes.append(f"{count} value(s) under '{header}' could not be read and were left out.")
    for name, kind in (("ball_speed", "mph"), ("club_speed", "mph"), ("carry", "yards")):
        if name in found and units[name] is None:
            log.notes.append(f"'{headers[found[name]]}' names no unit, so {kind} was assumed.")
    estimated = sum("spin" in shot.estimated for shot in log.shots)
    if estimated:
        log.notes.append(
            f"The reference only estimated spin on {estimated} shot(s); those are not used "
            "to judge spin."
        )
    return log


def _put_in_order(shots: list[MonitorShot], newest_first: bool) -> None:
    """Oldest first: by time, else by shot number, else as listed (or told)."""
    stamps = [shot.shot.timestamp for shot in shots]
    numbers = [shot.shot.shot_number for shot in shots]
    if None not in stamps:
        shots.sort(key=lambda shot: shot.shot.timestamp)
    elif newest_first or (
        None not in numbers and len(shots) > 1 and numbers == sorted(set(numbers), reverse=True)
    ):
        shots.reverse()


def _reference_shot(
    row: list[str],
    cell: Callable[[list[str], str], str],
    number: Callable[[list[str], str], Optional[float]],
    units: dict[str, Optional[str]],
    renames: Optional[dict[str, str]],
) -> MonitorShot:
    """One export row as a shot, before direction flips."""
    values = {key: number(row, key) for key in METRIC_KEYS}
    for key in ("ball_speed", "club_speed"):
        if values[key] is not None:
            values[key] *= _SPEED_TO_MPH.get(units.get(key) or "mph", 1.0)
    if values["carry"] is not None:
        values["carry"] *= _LENGTH_TO_YD.get(units.get("carry") or "yd", 1.0)
    back, side = number(row, "back_spin"), number(row, "side_spin")
    if back is not None and side is not None:
        if values["spin"] is None:
            values["spin"] = math.hypot(back, side)
        if values["spin_axis"] is None and back:
            values["spin_axis"] = math.degrees(math.atan2(side, back))
    # A monitor that has no reading for these writes 0, and no swing has one.
    for key in ("ball_speed", "club_speed", "spin", "carry"):
        if values[key] == 0:
            values[key] = None
    when = cell(row, "timestamp")
    clock = cell(row, "time")
    stamp = _timestamp(f"{when} {clock}".strip()) or _timestamp(when) or _timestamp(clock)
    shot_number = ct._to_int(cell(row, "shot_number"))  # pylint: disable=protected-access
    shot = ct.Shot("tm", shot_number, stamp, club_name(cell(row, "club"), renames))
    present = {key: value for key, value in values.items() if value is not None}
    estimated = {"carry"} & set(present)
    if cell(row, "spin_type").lower() not in ("", "measured"):
        estimated |= {"spin", "spin_axis"} & set(present)
    return MonitorShot(shot, present, estimated)


_TIMES_ONLY = ("%H:%M:%S", "%I:%M:%S %p", "%H:%M", "%I:%M %p")


def _timestamp(text: str) -> Optional[datetime]:
    """A naive wall-clock time that can order swings, or None (a bare date)."""
    if ":" not in text:
        return None
    stamp = ct._parse_timestamp(text)  # pylint: disable=protected-access
    if stamp is not None:
        return stamp.replace(tzinfo=None)
    for pattern in ("%m/%d/%Y %I:%M %p", "%m/%d/%Y %H:%M", "%Y-%m-%d %I:%M:%S %p"):
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            continue
    for pattern in _TIMES_ONLY:
        try:
            clock = datetime.strptime(text, pattern)
        except ValueError:
            continue
        return clock.replace(year=2000)
    return None


def _as_shared_record(shot: MonitorShot) -> ct.Shot:
    """The compare_trackman record; a spin the reference guessed is left out."""
    values = shot.values
    ball, club = values.get("ball_speed"), values.get("club_speed")
    return replace(
        shot.shot,
        ball_speed_mph=ball,
        club_speed_mph=club,
        smash_factor=ball / club if ball and club else None,
        launch_angle_vertical=values.get("launch_v"),
        launch_angle_horizontal=values.get("launch_h"),
        spin_rpm=None if "spin" in shot.estimated else values.get("spin"),
        carry_yards=values.get("carry"),
    )
