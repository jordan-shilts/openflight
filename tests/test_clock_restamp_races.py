"""What is logged, or moves, while the clock is being put right (review, 2026-12-24)."""

from __future__ import annotations

import json
import threading
import time

from test_clock_sync import a_shot, jump_now

from openflight import clock_sync
from openflight.session_logger import SessionLogger

DAY = 86400.0


def _rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


class _HeldRestamp:
    """A restamp stopped inside its file rewrite until :meth:`finish`."""

    def __init__(self, log, monkeypatch):
        self._entered, self._release = threading.Event(), threading.Event()
        real = clock_sync.write_atomic

        def held(path, text):
            self._entered.set()
            assert self._release.wait(5)
            real(path, text)

        monkeypatch.setattr(clock_sync, "write_atomic", held)
        self._thread = threading.Thread(target=log.restamp, args=(jump_now(3 * DAY), "Mac"))
        self._thread.start()
        assert self._entered.wait(5)

    def finish(self, *others):
        self._release.set()
        for thread in (self._thread, *others):
            thread.join(5)
            assert not thread.is_alive()


def test_a_shot_logged_while_the_log_is_re_dated_is_kept_and_heard(tmp_path, monkeypatch):
    log = SessionLogger(log_dir=tmp_path, enabled=True)
    heard = []
    log.add_listener(lambda entry: heard.append((entry["type"], entry.get("shot_number"))))
    log.start_session(mode="mock")
    held = _HeldRestamp(log, monkeypatch)
    shot = threading.Thread(target=log.log_shot, args=(a_shot(7),))
    shot.start()
    time.sleep(0.05)
    held.finish(shot)
    log.end_session()
    shots = [r["shot_number"] for r in _rows(log._session_path) if r["type"] == "shot_detected"]
    assert shots == [7]
    assert ("shot_detected", 7) in heard


def test_a_session_ended_while_the_log_is_re_dated_is_closed(tmp_path, monkeypatch):
    log = SessionLogger(log_dir=tmp_path, enabled=True)
    log.start_session(mode="mock")
    held = _HeldRestamp(log, monkeypatch)
    end = threading.Thread(target=log.end_session)
    end.start()
    time.sleep(0.05)
    held.finish(end)
    assert log._session_file is None
    assert "session_end" in [r["type"] for r in _rows(log._session_path)]


def test_a_listener_that_logs_does_not_deadlock(tmp_path):
    log = SessionLogger(log_dir=tmp_path, enabled=True)

    def listener(entry):
        if entry["type"] in ("shot_detected", "clock_jump"):
            log._write_entry("note", {"about": entry["type"]})

    log.add_listener(listener)
    log.start_session(mode="mock")

    def work():
        log.log_shot(a_shot(1))
        log.restamp(jump_now(3 * DAY), "Mac")

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(5)
    assert not thread.is_alive()
    assert [r["about"] for r in _rows(log._session_path) if r["type"] == "note"] == [
        "shot_detected",
        "clock_jump",
    ]
