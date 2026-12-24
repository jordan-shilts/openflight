"""Attacks on the Pi clock fix (review, 2026-12-23): each failed before the fix."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from test_clock_sync import DAY, NOW, REAL, FakeClock, a_shot, make_service

from openflight import clock_sync
from openflight.clock_sync import ClockService, Jump, floor_time
from openflight.session_logger import SessionLogger


def _service_with_floor_files(c, tmp_path):
    """A service whose floor is a saved clock and a sessions folder, as on the Pi."""
    applied = []
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    clock = tmp_path / "clock"
    clock.write_text("")
    os.utime(clock, (NOW - 60, NOW - 60))

    def set_time(epoch):
        applied.append(epoch)
        c.w = epoch
        # what happens next on the Pi: the wrapper (before the fix) touched the
        # saved clock, and the kiosk keeps writing its session file
        os.utime(clock, (epoch, epoch))
        f = sessions / "session_x.jsonl"
        f.write_text("{}")
        os.utime(f, (epoch, epoch))

    service = ClockService(
        is_busy=lambda: False,
        on_jump=lambda j, s: None,
        floor_paths=[sessions],
        set_time=set_time,
        synced=lambda: False,
        wall=c.wall,
        mono=c.mono,
        clock_file=clock,
        source_hint=Path("/nonexistent/hint"),
    )
    return service, applied, sessions


def test_a_hostile_client_cannot_walk_the_clock_ahead_120_days_at_a_time(tmp_path):
    c = FakeClock()
    service, applied, _ = _service_with_floor_files(c, tmp_path)
    service.tick()
    target = NOW
    for _ in range(5):
        target += 110 * DAY
        service.offer(target, "attacker")
    # before the fix: 5 applies, the clock 550 days ahead
    assert len(applied) <= clock_sync.MAX_CLIENT_CORRECTIONS
    assert c.w <= NOW + clock_sync.MAX_AHEAD_OF_FLOOR_S + 1


def test_after_a_wrong_future_time_the_right_time_is_still_accepted(tmp_path):
    c = FakeClock()
    service, applied, _ = _service_with_floor_files(c, tmp_path)
    service.tick()
    assert service.offer(NOW + 100 * DAY, "phone with a wrong clock").action == "apply"
    # the Mac then sends the real time (3 days after the stale boot clock)
    assert service.offer(REAL, "Mac").action == "apply"
    assert c.w == pytest.approx(REAL)


def test_files_dated_in_the_future_do_not_poison_the_next_boot(tmp_path):
    clock = tmp_path / "clock"
    clock.write_text("")
    os.utime(clock, (NOW - 60, NOW - 60))
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    poisoned = sessions / "session_future.jsonl"
    poisoned.write_text("{}")
    os.utime(poisoned, (NOW + 90 * DAY, NOW + 90 * DAY))
    # before the fix the floor was the poisoned file: every right time "too early"
    assert floor_time([sessions], clock_file=clock, now_s=NOW) == pytest.approx(NOW - 60)


def test_two_devices_hours_apart_cannot_flip_the_clock_on_every_reconnect():
    c = FakeClock()
    service, applied, _ = make_service(c)
    service.tick()
    for _ in range(4):
        service.offer(REAL, "iPhone")
        service.offer(REAL + 2 * 3600, "laptop two hours ahead")
    assert len(applied) <= clock_sync.MAX_CLIENT_CORRECTIONS


def test_the_pis_own_kiosk_sending_its_time_changes_nothing():
    c = FakeClock()
    service, applied, jumps = make_service(c)
    service.tick()
    assert service.offer(c.w, "Linux").action == "ignore"
    service.tick()
    assert applied == [] and jumps == []


def _jump_now(offset_s: float) -> Jump:
    delta = time.time() - time.monotonic()
    return Jump(offset_s=offset_s, mono=time.monotonic(), delta_before=delta, delta_after=delta + offset_s)


def test_a_second_jump_moves_entries_the_first_already_re_dated(tmp_path):
    # a phone sets +3 days, then home NTP steps the clock back 10 minutes:
    # the session start must carry both moves
    log = SessionLogger(log_dir=tmp_path, enabled=True)
    log.start_session(mode="mock")
    log.log_shot(a_shot(1))
    first = _jump_now(258989.5)
    log.restamp(first, "iPhone")
    second = Jump(
        offset_s=-600.0,
        mono=time.monotonic(),
        delta_before=first.delta_after,
        delta_after=first.delta_after - 600.0,
    )
    log.restamp(second, "the internet (NTP)")
    log.end_session()
    path = next(tmp_path.glob("session_*_range.jsonl"))
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    start = rows[0]
    from datetime import datetime

    moved = datetime.fromisoformat(start["start_time"]) - datetime.fromisoformat(
        start["start_time_uncorrected"]
    )
    # before the fix: 258989.5 (the NTP step was lost for the start and the shot)
    assert moved.total_seconds() == pytest.approx(258989.5 - 600.0)


def test_a_power_cut_mid_restamp_never_leaves_only_the_backup(tmp_path, monkeypatch):
    log = SessionLogger(log_dir=tmp_path, enabled=True)
    log.start_session(mode="mock")
    log.log_shot(a_shot(1))

    def cut(path, text):
        raise OSError("power cut")

    monkeypatch.setattr(clock_sync, "write_atomic", cut)
    with pytest.raises(OSError):
        log.restamp(_jump_now(258989.5), "Mac")
    # the session is still there, whole, under a name the session list shows
    # (before the fix: an empty new file with the old name, the log only in
    # the .before-clock-fix copy)
    files = list(tmp_path.glob("session_*_range.jsonl"))
    assert files
    kinds = [json.loads(x)["type"] for f in files for x in f.read_text().splitlines()]
    assert "session_start" in kinds and "shot_detected" in kinds


def test_a_web_page_on_another_device_cannot_set_the_clock(monkeypatch):
    from test_clock_sync import REAL as real

    from openflight import server

    c = FakeClock()
    applied = []

    def set_time(epoch):
        applied.append(epoch)
        c.w = epoch

    service = ClockService(
        is_busy=lambda: False,
        on_jump=lambda j, s: None,
        set_time=set_time,
        synced=lambda: False,
        wall=c.wall,
        mono=c.mono,
        clock_file=Path("/nonexistent/clock"),
        source_hint=Path("/nonexistent/hint"),
    )
    monkeypatch.setattr(server, "clock_service", service)
    monkeypatch.setattr(
        "openflight.local_origin.own_hosts",
        lambda lan=None: {"localhost", "127.0.0.1", "::1", "192.0.2.10"},
    )
    client = server.app.test_client()
    body = {"epoch_ms": real * 1000, "device": "iPhone"}
    reply = client.post(
        "/api/clock", json=body, headers={"Origin": "http://evil.example", "Host": "192.0.2.10:8080"}
    )
    assert reply.status_code == 403 and applied == []
    # the Mac's curl (no Origin) and the phone page (same origin) still work
    reply = client.post(
        "/api/clock", json=body, headers={"Origin": "http://192.0.2.10:8080", "Host": "192.0.2.10:8080"}
    )
    assert reply.get_json()["action"] == "apply"
