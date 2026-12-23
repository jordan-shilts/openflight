"""Shots a player deleted on the monitor, usually misreads.

Deleting takes a shot off the session. Its stored copies, in this device's
session log and in Supabase, are never changed. This keeps a list of what was
deleted beside the profile roster, so the shot history can say so and the
usual numbers can leave those shots out.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .durable import append_line, read_lines

logger = logging.getLogger(__name__)


def deleted_shots_path(profiles_path: Path) -> Path:
    """Beside the roster, so a test's roster gets its own file."""
    return profiles_path.with_name(f"{profiles_path.stem}-deleted-shots.jsonl")


def _moment(text) -> datetime | None:
    """The instant an ISO time names; without an offset it is this device's own time."""
    if not text:
        return None
    # Supabase drops a fraction's trailing zeros, which Python 3.10 cannot read.
    padded = re.sub(r"\.(\d+)", lambda found: f".{found[1][:6]:0<6}", str(text))
    try:
        return datetime.fromisoformat(padded.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


class DeletedShots:
    """Remembers deleted shots by the moment they were hit, which every stored copy has."""

    def __init__(self, path: Path):
        self._path = Path(path)

    def add(self, timestamp: str) -> None:
        """Remember one shot by its session timestamp. Raises OSError when the disk fails."""
        moment = _moment(timestamp)
        if moment is None:
            return
        entry = {
            "shot_at": moment.isoformat(),
            "deleted_at": datetime.now(timezone.utc).isoformat(),
        }
        append_line(self._path, json.dumps(entry))

    def _moments(self) -> set[datetime]:
        try:
            lines = read_lines(self._path)
        except OSError as error:
            logger.warning("[HISTORY] could not read the deleted shots: %s", error)
            return set()
        moments = set()
        for line in lines:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("[HISTORY] Skipping a damaged line in %s", self._path.name)
                continue
            if isinstance(entry, dict):
                moments.add(_moment(entry.get("shot_at")))
        return moments - {None}

    def mark(self, shots: Iterable[dict]) -> list[dict]:
        """Copies of the history's shots, each saying whether it was ``deleted``."""
        moments = self._moments()
        return [
            {**shot, "deleted": bool(moments) and _moment(shot.get("shot_at")) in moments}
            for shot in shots
        ]
