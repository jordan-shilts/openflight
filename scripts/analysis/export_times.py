"""Work out when each row of a launch monitor's export was hit, and their order.

Exports disagree on date format, list the newest or the oldest shot first, and
sometimes give only a time of day or only minutes. A whole column is read at
once, because one cell cannot say whether 03/04 is March or April. Anything
that leaves the order in doubt comes back as a note. Used by ``reference_export.py``.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

_DATES = ("%m/%d/%Y", "%d/%m/%Y", "%m/%d/%y", "%d/%m/%y", "%Y/%m/%d", "%Y-%m-%d")
_DATES += ("%m-%d-%Y", "%d-%m-%Y", "%d.%m.%Y", "%d.%m.%y")
_DATES += ("%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y", "%a %b %d %Y")
_CLOCKS = ("%H:%M:%S", "%H:%M:%S.%f", "%I:%M:%S %p", "%I:%M:%S.%f %p", "%H:%M", "%I:%M %p")
_CLOCK_ONLY_YEAR = 1900  # what strptime gives a time with no date
_FORMATS = _CLOCKS + tuple(
    f"{day}{gap}{clock}" for day in _DATES for clock in _CLOCKS for gap in (" ", ", ")
)
_HALF_DAY = timedelta(hours=12)
# On a 12-hour clock a longer step than this between two shots is the clock coming round.
_ROUND_THE_CLOCK = timedelta(hours=8)


def _parse(text: str, pattern: Optional[str]) -> Optional[datetime]:
    try:
        if pattern is not None:
            return datetime.strptime(text, pattern)
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    # Mixed offsets (a clock change) must still order, so compare them in UTC.
    return stamp.astimezone(timezone.utc).replace(tzinfo=None) if stamp.tzinfo else stamp


def read_times(texts: Sequence[str]) -> list[Optional[datetime]]:
    """One naive time per cell, in the single format that reads the most cells.

    When day-first and month-first both read them all, the one that keeps the
    session shortest wins. A cell without a time of day cannot order swings.
    """
    cells = [" ".join(text.split()) if ":" in text else "" for text in texts]
    if not any(cells):
        return [None] * len(cells)

    def fit(pattern: Optional[str]) -> tuple:
        stamps = [_parse(cell, pattern) for cell in cells]
        known = [stamp for stamp in stamps if stamp]
        span = (max(known) - min(known)).total_seconds() if known else 0.0
        return len(known), -span, stamps

    # ``max`` keeps the first of equals, so ISO, then US order, wins a tie.
    return max(map(fit, (None, *_FORMATS)), key=lambda result: result[:2])[2]


def _across_midnight(stamps: list[Optional[datetime]]) -> list[Optional[datetime]]:
    """Times of day given a date, so 00:05 follows 23:55 whichever way they are listed."""
    days, last, dated = 0, None, []
    for stamp in stamps:
        if stamp is not None:
            if last is not None and stamp - last < -_HALF_DAY:
                days += 1
            elif last is not None and stamp - last > _HALF_DAY:
                days -= 1
            last = stamp
            stamp = stamp + timedelta(days=days)
        dated.append(stamp)
    return dated


def _twelve_hour(
    texts: Sequence[str], stamps: list[Optional[datetime]]
) -> list[Optional[datetime]]:
    """Times from a 12-hour clock that leaves out AM and PM, so 1:02 follows 12:58.

    Only used when that makes the session shorter than reading them as written.
    """
    known = [stamp for stamp in stamps if stamp]
    if (
        not known
        or not all(1 <= stamp.hour <= 12 for stamp in known)
        or any(re.search(r"\d ?[ap]\.?m|T\d", text, re.IGNORECASE) for text in texts)
    ):
        return stamps
    last, turns, turned = None, 0, []
    for stamp in stamps:
        if stamp is not None:
            if last is None or last.date() != stamp.date():
                turns = 0
            elif stamp - last < -_ROUND_THE_CLOCK:
                turns += 1
            elif stamp - last > _ROUND_THE_CLOCK:
                turns -= 1
            last = stamp
            stamp = stamp + turns * _HALF_DAY
        turned.append(stamp)
    after = [stamp for stamp in turned if stamp]
    return turned if max(after) - min(after) < max(known) - min(known) else stamps


def _steps(values: Sequence) -> tuple[int, int]:
    """(rises, falls) between neighbours, leaving out blanks."""
    known = [value for value in values if value is not None]
    neighbours = list(zip(known, known[1:]))
    return sum(a < b for a, b in neighbours), sum(a > b for a, b in neighbours)


def order_rows(
    texts: Sequence[str], numbers: Sequence[Optional[int]], *, newest_first: bool = False
) -> tuple[list[int], list[Optional[datetime]], list[str]]:
    """(row positions oldest first, each row's time, notes), times in the given row order.

    Times to the minute put rows in order but are not returned: they are too
    coarse to say which swing is which.
    """
    stamps = read_times(texts)
    known = [stamp for stamp in stamps if stamp]
    notes = []
    unread = sum(bool(text.strip()) and stamp is None for text, stamp in zip(texts, stamps))
    if known and all(stamp.year == _CLOCK_ONLY_YEAR for stamp in known):
        # Room to count back from the first day strptime knows.
        stamps = [stamp and stamp.replace(year=2000) for stamp in stamps]
        turned = _twelve_hour(texts, stamps)
        stamps = _across_midnight(stamps) if turned == stamps else turned
    else:
        stamps = _twelve_hour(texts, stamps)
    rises, falls = _steps(stamps)
    by_time = rises + falls > 0
    if not by_time:
        rises, falls = _steps(numbers)
    order = list(range(len(texts)))
    if falls > rises or (rises == falls == 0 and newest_first):
        order.reverse()

    if unread:
        notes.append(
            f"The time could not be read on {unread} of {len(texts)} shots, so their place comes "
            "from the order of the export."
        )
    if by_time and len(known) == len(texts):
        order.sort(key=lambda row: stamps[row])  # stable: ties keep the listed direction
    if by_time and rises and falls:
        notes.append("The export's times run both ways. Check the order of the shots.")
    elif not by_time and rises + falls == 0 and len(texts) > 1:
        assumed = "last shot first, as you said" if newest_first else "first shot first"
        notes.append(
            f"The export gives no usable times or shot numbers, so it was read as {assumed}. "
            "If that is wrong, every pair is wrong: `--newest-first` turns it around."
        )
    if len(known) >= 3 and not any(stamp.second or stamp.microsecond for stamp in known):
        notes.append("The export's times are only to the minute, too coarse to match shots by.")
        stamps = [None] * len(stamps)
    return order, stamps, notes
