"""Get finished files onto the card right away.

Linux keeps a written file in memory for up to half a minute before it reaches
the card, and the monitor can lose power at any moment: garage round 2026-12-19,
the plug was pulled 15 s after a swing and that swing's clip came back as an
empty file. ``sync_soon`` pushes what was just written out, on one background
thread, so the shot on screen never waits for the card.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

logger = logging.getLogger("openflight.durable")


def sync_now(path: Path | str) -> bool:
    """Force a file, or a folder and the files directly in it, onto the card.

    The folder holding it is synced too, so a new file's name survives as well
    as its contents. False when anything could not be synced; never raises.
    """
    path = Path(path)
    try:
        targets = [*(p for p in path.iterdir() if p.is_file()), path] if path.is_dir() else [path]
        for target in (*targets, path.parent):
            descriptor = os.open(target, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    except OSError as error:
        logger.warning("Could not sync %s: %s", path, error)
        return False
    return True


class BackgroundSync:
    """Syncs paths in the order they were given; one given again while it waits
    is synced once."""

    def __init__(self, sync=sync_now):
        self._sync = sync
        self._waiting: dict[Path, None] = {}
        self._busy = False
        self._condition = threading.Condition()
        self._thread: threading.Thread | None = None

    def add(self, path: Path | str) -> None:
        """Queue one path; returns at once."""
        with self._condition:
            self._waiting[Path(path)] = None
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="card-sync", daemon=True)
                self._thread.start()
            self._condition.notify_all()

    def wait(self, timeout_s: float) -> bool:
        """Wait until everything queued is on the card (at shutdown, and in tests)."""
        with self._condition:
            return self._condition.wait_for(
                lambda: not self._waiting and not self._busy, timeout=timeout_s
            )

    def _run(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._waiting)
                path = next(iter(self._waiting))
                del self._waiting[path]
                self._busy = True
            try:
                self._sync(path)
            except Exception:  # pylint: disable=broad-exception-caught
                logger.warning("Sync of %s failed", path, exc_info=True)
            finally:
                with self._condition:
                    self._busy = False
                    self._condition.notify_all()


_background = BackgroundSync()
sync_soon = _background.add
wait_for_sync = _background.wait

# One process writes these files; requests come in on several threads.
_append_lock = threading.Lock()


class FileFull(OSError):
    """The file has reached the size its owner allows."""


def read_lines(path: Path) -> list[str]:
    """Every line ``append_line`` wrote, or none before the first. Never half of one being written."""
    with _append_lock:
        try:
            return path.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            return []


def append_line(path: Path, line: str, max_bytes: int | None = None) -> None:
    """Add one line to a file, on a line of its own even after a power cut left half a one."""
    data = line.encode() + b"\n"
    with _append_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+b") as handle:
            size = handle.seek(0, os.SEEK_END)
            if max_bytes is not None and size + len(data) > max_bytes:
                raise FileFull(f"{path.name} is full")
            if size:
                handle.seek(size - 1)
                if handle.read(1) != b"\n":
                    handle.write(b"\n")
            handle.write(data)
    sync_soon(path)
