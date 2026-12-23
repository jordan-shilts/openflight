"""What a player did in practice: wedge chart balls, target games, proving runs.

One append-only JSON-lines file next to the profile roster. A record is never
edited or removed; starting something over is a new record that says so. That
keeps a half-written line, a power cut or a second screen from losing anything
already saved. The server checks the envelope and stores ``data`` untouched;
the screens own what is inside it.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .durable import sync_soon

logger = logging.getLogger(__name__)

KINDS = ("wedge_ball", "wedge_reset", "target_game", "proving_run")
MAX_ID_LENGTH = 64
MAX_DATA_BYTES = 64 * 1024
MAX_FILE_BYTES = 32 * 1024 * 1024

# One kiosk process writes; requests come in on several threads.
_write_lock = threading.Lock()


class RecordRefused(ValueError):
    """The record cannot be saved; the message says why."""


def practice_path(profiles_path: Path) -> Path:
    """Beside the roster it belongs to, so a test's roster gets its own file."""
    return profiles_path.with_name(f"{profiles_path.stem}-practice.jsonl")


class PracticeRecords:
    """Append and read practice records."""

    def __init__(self, path: Path):
        self._path = Path(path)
        self._lock = _write_lock

    def add(self, profile_id: Any, kind: Any, data: Any, record_id: Any = None) -> dict:
        """Save one record and return it. Raises RecordRefused, or OSError when the disk fails.

        ``record_id`` is the sender's own id for it, so a save sent again after a
        dropped connection still counts once.
        """
        if record_id is None:
            record_id = uuid.uuid4().hex
        elif not isinstance(record_id, str) or not 1 <= len(record_id) <= MAX_ID_LENGTH:
            raise RecordRefused("id must be a short string")
        if not isinstance(profile_id, str) or not profile_id.strip():
            raise RecordRefused("profile_id is required")
        if kind not in KINDS:
            raise RecordRefused(f"kind must be one of: {', '.join(KINDS)}")
        if not isinstance(data, dict):
            raise RecordRefused("data must be an object")
        try:
            size = len(json.dumps(data, allow_nan=False).encode())
        except ValueError as error:
            raise RecordRefused("data must be plain JSON") from error
        if size > MAX_DATA_BYTES:
            raise RecordRefused("data is too large")
        record = {
            "id": record_id,
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "profile_id": profile_id.strip(),
            "kind": kind,
            "data": data,
        }
        with self._lock:
            self._append(json.dumps(record) + "\n")
        return record

    def _append(self, line: str) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a+b") as handle:
            size = handle.seek(0, 2)
            if size + len(line) > MAX_FILE_BYTES:
                raise RecordRefused("the practice file is full")
            if size:
                handle.seek(size - 1)
                if handle.read(1) != b"\n":
                    # A power cut left half a line; start a clean one after it.
                    handle.write(b"\n")
            handle.write(line.encode())
        sync_soon(self._path)

    def list(self, profile_id: str) -> list[dict]:  # pylint: disable=redefined-builtin
        """This player's records, oldest first. A damaged line is skipped, not fatal."""
        with self._lock:
            try:
                lines = self._path.read_text(encoding="utf-8", errors="replace").splitlines()
            except FileNotFoundError:
                return []
        records: dict[str, dict] = {}
        for line in lines:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("[PRACTICE] Skipping a damaged line in %s", self._path.name)
                continue
            if isinstance(record, dict) and record.get("profile_id") == profile_id:
                records.setdefault(str(record.get("id")), record)
        return list(records.values())
