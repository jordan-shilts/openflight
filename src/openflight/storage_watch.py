"""Warns on the screen well before recordings fill the card."""

from __future__ import annotations

import logging
import shutil
import threading
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

LOW_FREE_BYTES = 20_000_000_000
# Low space ends only above this, so a reading near the limit does not come and go.
ENOUGH_FREE_BYTES = 22_000_000_000
SWING_BYTES = 16_300_000
CHECK_INTERVAL_S = 300.0


def storage_status(free_bytes: int, was_low: bool = False) -> dict:
    """What the screen needs: whether space is low, and what is left."""
    return {
        "low": free_bytes < (ENOUGH_FREE_BYTES if was_low else LOW_FREE_BYTES),
        "free_gb": round(free_bytes / 1e9, 1),
        "swings_left": free_bytes // SWING_BYTES,
    }


class StorageWatch:
    """Checks free space now and then, and publishes when the answer changes."""

    def __init__(
        self,
        path: Path,
        on_status: Callable[[dict], None],
        *,
        free_bytes: Callable[[Path], int] = lambda path: shutil.disk_usage(path).free,
    ):
        self.path = path
        self.on_status = on_status
        self.status: dict | None = None
        self._free_bytes = free_bytes
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def check_once(self) -> None:
        """Publish low space, its changes, and its end; plenty of space stays quiet."""
        previous = self.status
        was_low = bool(previous and previous["low"])
        try:
            status = storage_status(self._free_bytes(self.path), was_low)
        except OSError as error:
            logger.warning("[STORAGE] Could not read free space: %s", error)
            return
        self.status = status
        if status == previous or not (status["low"] or was_low):
            return
        if status["low"] and not was_low:
            logger.warning("[STORAGE] Only %s GB free for recordings", status["free_gb"])
        self.on_status(status)

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.check_once()
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("[STORAGE] Check failed; trying again later")
            self._stop_event.wait(CHECK_INTERVAL_S)

    def start(self) -> None:
        """Start checking in a daemon thread."""
        self._thread = threading.Thread(target=self._run, name="storage-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop checking."""
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)
