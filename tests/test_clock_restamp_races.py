"""What is logged, or moves, while the clock is being put right (review, 2026-12-24)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_clock_sync import NOW, REAL, FakeClock, a_shot, jump_now

from openflight import clock_sync, server
from openflight.clock_sync import ClockGuard, ClockService, Jump, RecorderClockNotes
from openflight.phone_catch_up import PhoneShotCache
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


# --- a step within the first second ------------------------------------------------------


def _service(c, jumps):
    return ClockService(
        is_busy=lambda: False,
        on_jump=lambda jump, source: jumps.append(jump),
        set_time=lambda epoch: setattr(c, "w", epoch),
        synced=lambda: False,
        wall=c.wall,
        mono=c.mono,
        clock_file=Path("/nonexistent/clock"),
        source_hint=Path("/nonexistent/hint"),
    )


def test_a_step_before_the_first_poll_is_noticed():
    c, jumps = FakeClock(), []
    service = _service(c, jumps)
    service.start(poll_s=60)
    c.jump(3 * DAY)
    service.tick()
    service.stop()
    assert [j.offset_s for j in jumps] == [pytest.approx(3 * DAY)]


def test_a_client_time_applied_before_any_poll_is_noticed():
    c, jumps = FakeClock(), []
    service = _service(c, jumps)
    assert service.offer(REAL, "iPhone").action == "apply"
    service.tick()
    assert [j.offset_s for j in jumps] == [pytest.approx(REAL - NOW)]


def test_the_recorder_notes_a_step_before_its_first_poll(tmp_path, monkeypatch):
    monkeypatch.setattr(clock_sync, "ntp_synced", lambda: False)
    c = FakeClock()
    guard = ClockGuard(wall=c.wall, mono=c.mono)
    notes = RecorderClockNotes(tmp_path, guard=guard, poll_s=60).start()
    c.jump(3 * DAY)
    assert notes.check().offset_s == pytest.approx(3 * DAY)


def test_the_recorder_takes_its_baseline_before_it_names_the_folder():
    source = (
        Path(__file__).resolve().parents[1] / "scripts/hardware-test/camera_motion_capture.py"
    ).read_text()
    named = source.index('session_dir = args.outdir / time.strftime("%Y%m%d_%H%M%S")')
    assert source.index("clock_guard = ClockGuard().prime()") < named
    assert "RecorderClockNotes(session_dir, guard=clock_guard).start()" in source[named:]


# --- phones and the kiosk after the shots were re-dated ----------------------------------


@pytest.fixture
def played(monkeypatch, tmp_path):
    """The server with two shots published to phones, then a 3-day clock jump."""
    log = SessionLogger(log_dir=tmp_path, enabled=True)
    log.start_session(mode="mock")
    monitor = server.MockLaunchMonitor()
    events = []
    monkeypatch.setattr(server, "monitor", monitor)
    monkeypatch.setattr(server, "phone_shot_cache", PhoneShotCache())
    monkeypatch.setattr(server, "get_session_logger", lambda: log)
    monkeypatch.setattr(server.socketio, "emit", lambda *a, **k: None)
    monkeypatch.setattr(server, "_publish_phone_event", events.append)
    for number in (1, 2):
        shot = a_shot(number)
        monitor._shots.append(shot)
        log.log_shot(shot)
        server._publish_phone_shot(server.shot_to_dict(shot), final=True, enrichment=None)
    old = [shot.timestamp.isoformat() for shot in monitor._shots]
    ids = [event_id for event_id, _ in server.phone_catch_up()]
    server._on_clock_jump(jump_now(3 * DAY), "iPhone")
    yield SimpleNamespace(monitor=monitor, events=events, old=old, ids=ids, log=log)
    log.end_session()


def test_a_reconnecting_phone_does_not_get_re_dated_shots_as_new(played):
    assert played.monitor._shots[0].timestamp.isoformat() != played.old[0]
    assert [event_id for event_id, _ in server.phone_catch_up()] == played.ids
    assert [event_id for event_id, _ in server.phone_catch_up(played.ids[-1])] == played.ids[-1:]
    # a second jump keeps the first identity too
    first = played.monitor._shots[0].timestamp
    delta = time.time() - time.monotonic() + 3 * DAY
    server._on_clock_jump(Jump(-600.0, time.monotonic(), delta, delta - 600.0), "NTP")
    assert (played.monitor._shots[0].timestamp - first).total_seconds() == pytest.approx(-600)
    assert [event_id for event_id, _ in server.phone_catch_up()] == played.ids


@pytest.mark.parametrize("holds", ["old", "corrected"])
def test_a_delete_matches_a_client_holding_either_time(played, holds):
    shot = played.monitor._shots[0]
    times = {"old": played.old[0], "corrected": shot.timestamp.isoformat()}
    assert server.apply_delete_shot({"timestamp": times[holds]})[1] == 200
    assert [s.shot_number for s in played.monitor._shots] == [2]
    # phones may hold either time as well, those away now included
    assert {e["timestamp"] for e in played.events} == set(times.values())
    away = {e["timestamp"] for e in server.phone_deletion_catch_up(played.ids[-1])}
    assert away == set(times.values())
