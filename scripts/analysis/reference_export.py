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
from pathlib import Path
from typing import Iterable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import compare_trackman as ct  # noqa: E402  pylint: disable=wrong-import-position
from export_times import order_rows  # noqa: E402  pylint: disable=wrong-import-position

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
# Which letters may stand in for a sign, and which one is negative.
SIDEWAYS = {"l": -1, "left": -1, "r": 1, "right": 1}
UP_DOWN = {"d": -1, "dn": -1, "down": -1, "u": 1, "up": 1}
SIGN_WORDS = {
    "launch_h": SIDEWAYS,
    "side_spin": SIDEWAYS,
    "spin_axis": SIDEWAYS,
    "club_path": SIDEWAYS,
    "launch_v": UP_DOWN,
    "attack_angle": UP_DOWN,
}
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
_OTHER_UNITS = ("", "°", "deg", "degrees", "rpm", "%")
_BLANKS = ("", "-", "--", "\u2013", "\u2014", "n/a", "na", "null", "none")
_CELL = re.compile(r"(?P<before>[a-z]*)\s*(?P<number>[-+]?\d*\.?\d+)\s*(?P<after>[a-z°/%\s]*)")

# Labels of a row that sums up others: "Session Average", "7 Iron StdDev", "Avg of PW".
# The weak words can also be a real club or drill ("Driver Max", "Consistency").
_STRONG_WORD = (
    r"averages?|avg|mean|median|variance|(?:st|std|standard) ?dev(?:iations?)?|deviation|std"
)
_WEAK_WORD = r"min|max|minimum|maximum|totals?|range|spread|best|worst|sd|cv|consistency"
_SUMMARY_LABEL = re.compile(
    rf"(?:(?P<of>.*?) ?\b)??(?:(?P<strong>{_STRONG_WORD})|{_WEAK_WORD})"
    r"(?: (?:of |for )?(?P<after>.+))?"
)
_SUMMED_UP = re.compile(r"(?:(?:session|overall|all|total|club|data|\d+|shots?)(?: |$))*")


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


def _plain_number(text: str, decimal_comma: bool) -> str:
    """Digits with a decimal point and no thousands separators."""
    text = re.sub(r"(?<=\d)[\s'\u2019](?=\d{3}(\D|$))", "", text)
    if decimal_comma:
        return re.sub(r"(?<=\d)\.(?=\d{3}(\D|$))", "", text).replace(",", ".")
    return re.sub(r"(?<=\d),(?=\d{3}(\D|$))", "", text)


def parse_cell(
    cell: object, signs: Optional[dict[str, int]] = None, *, decimal_comma: bool = False
) -> tuple[Optional[float], Optional[str]]:
    """(value, unit written in the cell): "3.2 L" is -3.2, "53.6 m/s" is (53.6, "m/s").

    A blank is (None, None). Raises ValueError for text it does not understand.
    """
    text = str(cell or "").strip().lower().replace("\u2212", "-")
    if text in _BLANKS:
        return None, None
    match = _CELL.fullmatch(_plain_number(text, decimal_comma))
    if match is None:
        raise ValueError(f"not a number: {text}")
    value, sign, unit = float(match["number"]), None, None
    for word in (match["before"], *match["after"].replace("°", " ").split()):
        if signs and word in signs and sign is None:
            sign = signs[word]
        elif word in _UNIT_WORDS and word != match["before"]:
            unit = _UNIT_WORDS[word]
        elif word not in _OTHER_UNITS:
            raise ValueError(f"not a number: {text}")
    return (value if sign is None else sign * abs(value)), unit


def _uses_decimal_comma(cells: Iterable[str], speeds: Iterable[str], delimiter: str) -> bool:
    """Whether 101,5 means 101.5 in this file, judged on every number in it.

    A ball speed is never in the thousands, so its separator is the decimal one.
    """
    marks = [mark for cell in speeds for mark in re.findall(r"\d([.,])\d", cell)]
    if marks.count(",") != marks.count("."):
        return marks.count(",") > marks.count(".")
    commas = points = 0
    for cell in cells:
        text = re.sub(r"[^\d.,]", "", cell)
        commas += bool(re.search(r"\.\d{3},|^\d*,(\d{1,2}|\d{4,})$", text))
        points += bool(re.search(r",\d{3}\.|^\d*\.(\d{1,2}|\d{4,})$", text))
    return commas > points if commas or points else delimiter == ";"


@dataclass
class ReferenceLog:
    """The other monitor's shots, and anything the reader should know."""

    shots: list[MonitorShot]
    columns: dict[str, str]
    notes: list[str] = field(default_factory=list)


def _read_text(path: Path) -> str:
    """The file's text; Excel saves "Unicode text" as UTF-16 and older files as Windows-1252."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    elif b"\x00" in data[:200]:
        text = data.decode("utf-16-le" if data[1:2] == b"\x00" else "utf-16-be")
    else:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    return text.lstrip("\ufeff")


def _read_table(path: Path) -> tuple[list[str], list[list[str]], str]:
    """(headers, rows, separator) from a CSV with any preamble and separator."""
    lines = _read_text(path).splitlines()
    ball_speed = set(REFERENCE_COLUMNS["ball_speed"])
    for start, line in enumerate(lines):
        delimiter = max(",;\t", key=line.count)
        if line.lower().startswith("sep=") or not line.count(delimiter):
            continue
        headers = next(csv.reader([line], delimiter=delimiter))
        if ball_speed & {_plain_header(header) for header in headers}:
            rows = list(csv.reader(lines[start + 1 :], delimiter=delimiter))
            return [header.strip() for header in headers], rows, delimiter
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


_KNOWN_CLUB = re.compile(r"driver|putter|[pgsl]w|\d-(iron|wood|hybrid)")


def _summary_kind(label: str) -> str:
    """ "sure" for "Session Average", "maybe" for "Driver Max" or "Morgan Average", else ""."""
    match = _SUMMARY_LABEL.fullmatch(" ".join(re.sub(r"[_():.,-]", " ", label.lower()).split()))
    if match is None:
        return ""
    known = all(
        _SUMMED_UP.fullmatch(part) or _KNOWN_CLUB.fullmatch(club_name(part))
        for part in (match["of"] or "", match["after"] or "")
    )
    if match["strong"] and known:
        return "sure"
    return "maybe" if known or (match["strong"] and not match["after"]) else ""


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
    headers, rows, delimiter = _read_table(path)
    found = _find_columns(headers, columns or {})
    units = {name: _header_unit(headers[index]) for name, index in found.items()}
    log = ReferenceLog([], {name: headers[index] for name, index in found.items()})
    measured = [index for name, index in found.items() if name not in _LABEL_COLUMNS]
    reader = _RowReader(
        found,
        units,
        _uses_decimal_comma(
            [row[index] for row in rows for index in measured if index < len(row)],
            [row[found["ball_speed"]] for row in rows if found["ball_speed"] < len(row)],
            delimiter,
        ),
        renames,
    )
    # The first column often holds the row's label under no name, or a wrong one.
    labels = {found[name] for name in _LABEL_COLUMNS if name in found} | (
        set() if _plain_header(headers[0]) in ("player", "golfer", "name", "ball") else {0}
    )
    summaries = 0
    kept: list[tuple[MonitorShot, str]] = []
    for row in rows:
        cells = [cell.strip() for cell in row]
        if not any(cells) or cells == headers:
            continue
        if _is_units_row(row):
            units.update(
                {name: _header_unit(row[at]) for name, at in found.items() if at < len(row)}
            )
            continue
        kinds = {_summary_kind(cells[index]) for index in labels if index < len(cells)}
        # With a time or number of its own, a row that only may be a summary is a shot.
        if "sure" in kinds or (
            "maybe" in kinds
            and not (":" in reader.when(row) or reader.text(row, "shot_number").isdigit())
        ):
            summaries += 1
            continue
        shot = reader.shot(row)
        if not shot.values:
            continue
        if flip_direction:
            for name in ("launch_h", "spin_axis", "club_path"):
                if name in shot.values:
                    shot.values[name] = -shot.values[name]
        shot.estimated |= set(not_measured) & set(shot.values)
        shot.shot = _as_shared_record(shot)
        kept.append((shot, reader.when(row)))

    order, stamps, order_notes = order_rows(
        [when for _, when in kept],
        [shot.shot.shot_number for shot, _ in kept],
        newest_first=newest_first,
    )
    for row_number in order:
        shot = kept[row_number][0]
        shot.shot.timestamp = stamps[row_number]
        log.shots.append(shot)

    log.notes += order_notes
    if summaries:
        log.notes.append(
            f"{summaries} summary row(s), such as averages, were not counted as shots."
        )
    for name, count in reader.unreadable.items():
        log.notes.append(
            f"{count} value(s) under '{headers[found[name]]}' could not be read and were left out."
        )
    for name, kind in (("ball_speed", "mph"), ("club_speed", "mph"), ("carry", "yards")):
        if reader.unitless[name]:
            log.notes.append(f"'{headers[found[name]]}' names no unit, so {kind} was assumed.")
    estimated = sum("spin" in shot.estimated for shot in log.shots)
    if estimated:
        log.notes.append(
            f"The reference only estimated spin on {estimated} shot(s); those are not used "
            "to judge spin."
        )
    return log


_LABEL_COLUMNS = ("club", "shot_number", "timestamp", "time", "spin_type")
_CONVERSIONS = {"ball_speed": _SPEED_TO_MPH, "club_speed": _SPEED_TO_MPH, "carry": _LENGTH_TO_YD}


@dataclass
class _RowReader:
    """Turns one export row into a shot, counting what it could not read."""

    found: dict[str, int]
    units: dict[str, Optional[str]]
    decimal_comma: bool
    renames: Optional[dict[str, str]]
    unreadable: Counter[str] = field(default_factory=Counter)
    unitless: Counter[str] = field(default_factory=Counter)

    def text(self, row: list[str], name: str) -> str:
        """The cell under a column, or an empty string."""
        index = self.found.get(name)
        return row[index].strip() if index is not None and index < len(row) else ""

    def when(self, row: list[str]) -> str:
        """The row's date and time as written, joined when in two columns."""
        when, clock = self.text(row, "timestamp"), self.text(row, "time")
        return when if ":" in when or not clock else f"{when} {clock}".strip()

    def number(self, row: list[str], name: str) -> Optional[float]:
        """One value in mph, yards, degrees or rpm. The cell's own unit wins."""
        try:
            value, unit = parse_cell(
                self.text(row, name), SIGN_WORDS.get(name), decimal_comma=self.decimal_comma
            )
            if value is None or name not in _CONVERSIONS:
                return value
            unit = unit or self.units.get(name)
            if unit is None:
                self.unitless[name] += 1
                return value
            if unit not in _CONVERSIONS[name]:
                raise ValueError(f"{name} in {unit}")
        except ValueError:
            self.unreadable[name] += 1
            return None
        return value * _CONVERSIONS[name][unit]

    def shot(self, row: list[str]) -> MonitorShot:
        """The row as a shot, before direction flips and without its time."""
        values = {key: self.number(row, key) for key in METRIC_KEYS}
        back, side = self.number(row, "back_spin"), self.number(row, "side_spin")
        if back is not None and side is not None:
            if values["spin"] is None:
                values["spin"] = math.hypot(back, side)
            if values["spin_axis"] is None and back:
                values["spin_axis"] = math.degrees(math.atan2(side, back))
        # A monitor that has no reading for these writes 0, and no swing has one.
        for key in ("ball_speed", "club_speed", "spin", "carry"):
            if values[key] == 0:
                values[key] = None
        # A 0 here can be real, but not from a monitor that never saw the club or the spin.
        if "club_speed" in self.found:
            club_seen = values["club_speed"] is not None
        else:
            club_seen = bool(values["club_path"] or values["attack_angle"]) or not (
                "club_path" in self.found and "attack_angle" in self.found
            )
        spin_seen = values["spin"] is not None or "spin" not in self.found
        for key, seen in (
            ("club_path", club_seen),
            ("attack_angle", club_seen),
            ("spin_axis", spin_seen),
        ):
            if values[key] == 0 and not seen:
                values[key] = None
        number = ct._to_int(self.text(row, "shot_number"))  # pylint: disable=protected-access
        shot = ct.Shot("tm", number, None, club_name(self.text(row, "club"), self.renames))
        present = {key: value for key, value in values.items() if value is not None}
        estimated = {"carry"} & set(present)
        if self.text(row, "spin_type").lower() not in ("", "measured"):
            estimated |= {"spin", "spin_axis"} & set(present)
        return MonitorShot(shot, present, estimated)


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
