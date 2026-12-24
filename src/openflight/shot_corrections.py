"""Stored shots saved under the wrong player or the wrong club.

A stored shot is never changed: its copy in this device's session log keeps what
was picked when it was hit. This keeps a list of corrections beside the profile
roster, by shot id, and the shot history applies them. Only the player and the
club can be corrected, never anything that was measured.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .durable import append_line, read_lines

logger = logging.getLogger(__name__)

CORRECTABLE = ("profile_id", "profile_name", "club")


def shot_corrections_path(profiles_path: Path) -> Path:
    """Beside the roster, so a test's roster gets its own file."""
    return profiles_path.with_name(f"{profiles_path.stem}-shot-corrections.jsonl")


class ShotCorrections:
    """Remembers what a stored shot should have been saved under."""

    def __init__(self, path: Path):
        self._path = Path(path)

    def set_player(self, shot_id: str, profile_id: str, profile_name: str) -> None:
        """Count one shot for this player from now on. Raises OSError when the disk fails."""
        self._append(shot_id, {"profile_id": profile_id, "profile_name": profile_name})

    def undo_player(self, shot_id: str) -> None:
        """The shot counts for the player it was hit under again."""
        self._append(shot_id, {"profile_id": None, "profile_name": None})

    def set_club(self, shot_id: str, club: str) -> None:
        """Count one shot for this club from now on. Raises OSError when the disk fails."""
        self._append(shot_id, {"club": club})

    def undo_club(self, shot_id: str) -> None:
        """The shot counts for the club it was hit under again."""
        self._append(shot_id, {"club": None})

    def _append(self, shot_id: str, fields: dict) -> None:
        corrected_at = datetime.now(timezone.utc).isoformat()
        append_line(
            self._path,
            json.dumps({"shot_id": shot_id, "fields": fields, "corrected_at": corrected_at}),
        )

    def _corrections(self) -> dict[str, dict]:
        """The last word on each field of each shot; None is an undone one."""
        try:
            lines = read_lines(self._path)
        except OSError as error:
            logger.warning("[HISTORY] could not read the corrected shots: %s", error)
            return {}
        corrections: dict[str, dict] = {}
        for line in lines:
            try:
                entry = json.loads(line)
                known = {key: entry["fields"][key] for key in CORRECTABLE if key in entry["fields"]}
                corrections.setdefault(entry["shot_id"], {}).update(known)
            except (ValueError, KeyError, TypeError):
                logger.warning("[HISTORY] Skipping a damaged line in %s", self._path.name)
        return corrections

    def apply(self, shots: Iterable[dict]) -> list[dict]:
        """Copies of the history's shots, corrected."""
        corrections = self._corrections()

        def fields(shot: dict) -> dict:
            found = corrections.get(shot["id"], {})
            return {key: value for key, value in found.items() if value is not None}

        return [{**shot, **fields(shot)} for shot in shots]
