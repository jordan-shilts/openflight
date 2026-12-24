"""What is logged, or moves, while the clock is being put right (review, 2026-12-24)."""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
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


# --- the recorder's folder after several jumps -------------------------------------------


def _record(tmp_path, monkeypatch, offsets, *, with_mono=True, finishes=1):
    """A recorder session with a swing before, between and after ``offsets``.

    Returns (errors in s of each swing's time on the final timeline, the
    folder's error, the finish plan, the rows).
    """
    monkeypatch.setattr(clock_sync, "ntp_synced", lambda: False)
    c = FakeClock(mono=1000.0)
    began = c.mono()
    folder = tmp_path / datetime.fromtimestamp(c.wall()).strftime("%Y%m%d_%H%M%S")
    folder.mkdir()
    notes = RecorderClockNotes(folder, guard=ClockGuard(wall=c.wall, mono=c.mono).prime())
    swings = []

    def swing():
        c.advance(60)
        row = {"trigger_timestamp": c.wall(), "ball_speed_mph": 101.5}
        swings.append(c.mono())
        if with_mono:
            row["mono"] = c.mono()
        with open(folder / "radar.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
        c.advance(60)

    swing()
    for offset in offsets:
        c.jump(offset)
        notes.check()
        swing()
    plan = notes.finish()
    final = Path(plan["new_dir"])
    for _ in range(finishes - 1):
        clock_sync.restamp_recorder_dir(final, notes.jumps, write=True)
    rows = _rows(final / "radar.jsonl")
    delta = c.wall() - c.mono()
    errors = [r["trigger_timestamp"] - (m + delta) for r, m in zip(rows, swings, strict=True)]
    named = datetime.strptime(final.name[:15], "%Y%m%d_%H%M%S").timestamp()
    return errors, named - (began + delta), plan, rows


@pytest.mark.parametrize(
    "offsets",
    [
        [DAY],
        [-3600.0],
        [DAY, 3600.0],
        [10 * DAY, -9 * DAY],
        [2 * DAY, -2 * DAY],
        [600.0, 600.0],
        [-20.0],
    ],
    ids=str,
)
def test_every_swing_lands_on_the_final_timeline(tmp_path, monkeypatch, offsets):
    errors, folder_error, _, rows = _record(tmp_path, monkeypatch, offsets)
    assert errors == pytest.approx([0.0] * len(errors), abs=0.01)
    assert abs(folder_error) <= 1.0
    assert {r["ball_speed_mph"] for r in rows} == {101.5}


def test_re_dating_a_recorder_folder_twice_moves_nothing_again(tmp_path, monkeypatch):
    errors, _, _, _ = _record(tmp_path, monkeypatch, [DAY, 3600.0], finishes=2)
    assert errors == pytest.approx([0.0] * 3, abs=0.01)


def test_rows_without_mono_are_re_dated_as_before(tmp_path, monkeypatch):
    errors, _, plan, _ = _record(tmp_path, monkeypatch, [DAY], with_mono=False)
    assert errors == pytest.approx([0.0, 0.0], abs=0.01)
    assert plan["swings_shifted"] == 1


def test_a_step_just_before_the_recorder_stops_is_still_noted(tmp_path, monkeypatch):
    monkeypatch.setattr(clock_sync, "ntp_synced", lambda: False)
    c = FakeClock()
    folder = tmp_path / datetime.fromtimestamp(c.wall()).strftime("%Y%m%d_%H%M%S")
    folder.mkdir()
    notes = RecorderClockNotes(folder, guard=ClockGuard(wall=c.wall, mono=c.mono), poll_s=60)
    notes.start()
    c.advance(30)
    c.jump(3 * DAY)
    assert notes.finish()["new_dir"] != str(folder)


def test_mono_at_is_the_uptime_a_recent_time_was_read_at():
    c = FakeClock(wall=NOW, mono=500.0)
    assert clock_sync.mono_at(NOW - 4, wall=c.wall, mono=c.mono) == pytest.approx(496.0)
    # a time from before a jump says nothing about its age: the uptime now
    assert clock_sync.mono_at(NOW - 3 * DAY, wall=c.wall, mono=c.mono) == 500.0
    assert clock_sync.mono_at(NOW + 3 * DAY, wall=c.wall, mono=c.mono) == 500.0


def test_the_recorder_writes_mono_with_each_row():
    source = (
        Path(__file__).resolve().parents[1] / "scripts/hardware-test/camera_motion_capture.py"
    ).read_text()
    assert '"mono": mono_at(capture.trigger_timestamp),' in source


# --- across a daylight-saving change ----------------------------------------------------------


@pytest.fixture
def new_york(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("2026-10-30T10:00:00.123456", "2026-11-04T09:00:00.123456"),  # clocks went back
        ("2026-03-06T10:00:00", "2026-03-11T11:00:00"),  # and forward
        ("2026-06-01T10:00:00", "2026-06-06T10:00:00"),
        ("2026-10-30T10:00:00-04:00", "2026-11-04T10:00:00-04:00"),
        ("2026-10-30T14:00:00+00:00", "2026-11-04T14:00:00+00:00"),
    ],
)
def test_five_days_later_across_a_daylight_saving_change(new_york, before, after):
    moved = clock_sync.shift_entry({"ts": before}, 5 * DAY)["ts"]
    assert moved == after
    elapsed = datetime.fromisoformat(moved).timestamp() - datetime.fromisoformat(before).timestamp()
    assert elapsed == pytest.approx(5 * DAY)


def test_the_recorder_folder_name_crosses_daylight_saving(new_york, tmp_path):
    folder = tmp_path / "20261030_100000"
    folder.mkdir()
    wall = datetime(2026, 10, 30, 10).timestamp()
    jump = Jump(5 * DAY, 10.0, wall, wall + 5 * DAY)
    plan = clock_sync.restamp_recorder_dir(folder, jump, write=False)
    assert plan["new_dir"].endswith("20261104_090000")


def test_the_kiosks_shot_moves_as_its_log_row_does(new_york, played):
    rows = {r.get("shot_number"): r for r in _rows(played.log._session_path)}
    for shot in played.monitor._shots:
        assert rows[shot.shot_number]["timestamp"] == shot.timestamp.isoformat()


def test_a_shot_made_before_the_step_and_logged_after_it_is_re_dated():
    wall, mono = datetime(2026, 12, 20, 10).timestamp(), 1000.0
    jump = Jump(3 * DAY, mono + 1, wall - mono, wall - mono + 3 * DAY)
    entry = {
        "ts": datetime.fromtimestamp(wall + 3 * DAY + 0.5).isoformat(),
        "type": "shot_detected",
        "timestamp": datetime.fromtimestamp(wall - 1).isoformat(),
        "ball_speed_mph": 101.5,
        "mono": mono + 0.5,
    }
    lines, corrected = clock_sync.restamp_lines([json.dumps(entry)], jump)
    fixed = json.loads(lines[0])
    assert corrected == [fixed]
    assert fixed["timestamp"] == datetime.fromtimestamp(wall - 1 + 3 * DAY).isoformat()
    assert fixed["timestamp_uncorrected"] == entry["timestamp"]
    assert fixed["ts"] == entry["ts"] and "ts_uncorrected" not in fixed
    assert fixed["ball_speed_mph"] == 101.5
    # once only, and an entry wholly after the step stays
    assert clock_sync.restamp_lines(lines, jump) == (lines, [])
    after = json.dumps({**entry, "timestamp": entry["ts"]})
    assert clock_sync.restamp_lines([after], jump) == ([after], [])
