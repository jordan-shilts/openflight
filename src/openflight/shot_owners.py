"""Stored shots that belong to another player than the one picked when they were hit.

A stored shot is never changed: its copy in this device's session log keeps the
player it was hit under. This keeps a list of corrections beside the profile
roster, by shot id, and the shot history applies them. The last line for a shot
counts, and one without a player gives the shot back.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .durable import append_line, read_lines

logger = logging.getLogger(__name__)


def shot_owners_path(profiles_path: Path) -> Path:
    """Beside the roster, so a test's roster gets its own file."""
    return profiles_path.with_name(f"{profiles_path.stem}-shot-owners.jsonl")


class ShotOwners:
    """Remembers which player a stored shot was moved to."""

    def __init__(self, path: Path):
        self._path = Path(path)

    def move(self, shot_id: str, profile_id: str, profile_name: str) -> None:
        """Count one shot for this player from now on. Raises OSError when the disk fails."""
        self._append(shot_id, {"profile_id": profile_id, "profile_name": profile_name})

    def give_back(self, shot_id: str) -> None:
        """Undo ``move``: the shot counts for the player it was hit under."""
        self._append(shot_id, None)

    def _append(self, shot_id: str, player: dict | None) -> None:
        moved_at = datetime.now(timezone.utc).isoformat()
        append_line(
            self._path, json.dumps({"shot_id": shot_id, "player": player, "moved_at": moved_at})
        )

    def _players(self) -> dict[str, dict]:
        try:
            lines = read_lines(self._path)
        except OSError as error:
            logger.warning("[HISTORY] could not read the moved shots: %s", error)
            return {}
        players = {}
        for line in lines:
            try:
                entry = json.loads(line)
                shot_id, player = entry["shot_id"], entry["player"]
                players[shot_id] = player and {
                    "profile_id": player["profile_id"],
                    "profile_name": player["profile_name"],
                }
            except (ValueError, KeyError, TypeError):
                logger.warning("[HISTORY] Skipping a damaged line in %s", self._path.name)
        return {shot_id: player for shot_id, player in players.items() if player}

    def apply(self, shots: Iterable[dict]) -> list[dict]:
        """Copies of the history's shots, moved ones under their new player."""
        players = self._players()
        return [{**shot, **players.get(shot["id"], {})} for shot in shots]
