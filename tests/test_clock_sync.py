"""Taking the time from the Mac or a browser, and re-dating what was named before."""

from __future__ import annotations

import json
import math
import os
import time
from datetime import datetime
from pathlib import Path

import pytest

from openflight import clock_sync
from openflight.clock_sync import (
    ClockGuard,
    ClockService,
    Jump,
    decide_client_time,
    entry_before_jump,
    floor_time,
    jump_before,
    restamp_recorder_dir,
    restamp_session_file,
    shift_entry,
)

NOW = 1797785730.0  # Pi clock at boot today: 2026-12-20 10:55:30 CST
REAL = NOW + 258989.5  # what the Mac and phones said
DAY = 86400.0


def decide(client, **kw):
    args = dict(now_s=NOW, ntp_synced=False, floor_s=NOW - 60, busy=False)
    args.update(kw)
    return decide_client_time(client, **args)


class TestDecideClientTime:
    def test_applies_a_plausible_time_days_ahead(self):
        d = decide(REAL)
        assert d.action == "apply"
        assert d.offset_s == pytest.approx(258989.5)

    def test_never_with_internet_time(self):
        assert decide(REAL, ntp_synced=True).action == "ignore"

    @pytest.mark.parametrize("off", [0.0, 5.0, -119.0, 120.0])
    def test_leaves_a_close_clock_alone(self, off):
        assert decide(NOW + off).action == "ignore"

    def test_just_over_two_minutes_counts(self):
        assert decide(NOW + 121).action == "apply"
        assert decide(NOW - 121, floor_s=NOW - 3600).action == "apply"

    def test_refuses_a_time_before_what_the_pi_has_seen(self):
        # A phone set to last week cannot drag the clock back past the saved clock or newest file.
        d = decide(NOW - 7 * DAY, floor_s=NOW - 60)
        assert d.action == "reject" and "earlier" in d.reason

    def test_refuses_a_time_far_in_the_future(self):
        d = decide(NOW + 400 * DAY)
        assert d.action == "reject" and "too far" in d.reason
        assert decide(NOW + 100 * DAY).action == "apply"

    def test_waits_while_a_swing_is_measured(self):
        d = decide(REAL, busy=True)
        assert d.action == "defer"

    @pytest.mark.parametrize("bad", [None, "1798044744", True, math.nan, math.inf, -5, 0])
    def test_refuses_what_is_not_a_time(self, bad):
        assert decide(bad).action == "reject"

    def test_second_correction_needs_a_gross_error(self):
        assert decide(NOW + 600, corrected_already=True).action == "ignore"
        assert decide(NOW + 2 * 3600, corrected_already=True).action == "apply"

    def test_busy_check_comes_after_the_bounds(self):
        # A bad time is turned down at once rather than kept until idle.
        assert decide(NOW - 30 * DAY, busy=True).action == "reject"


class TestFloorTime:
    def test_newest_of_saved_clock_and_files(self, tmp_path):
        clock = tmp_path / "clock"
        clock.write_text("")
        os.utime(clock, (100.0, 100.0))
        sessions = tmp_path / "sessions"
        sessions.mkdir()
        newest = sessions / "session_x.jsonl"
        newest.write_text("{}")
        os.utime(newest, (500.0, 500.0))
        os.utime(sessions, (200.0, 200.0))
        assert floor_time([sessions], clock_file=clock) == 500.0

    def test_missing_paths_count_as_nothing(self, tmp_path):
        assert floor_time([tmp_path / "nope"], clock_file=tmp_path / "none") == 0.0


class FakeClock:
    def __init__(self, wall=NOW, mono=40.0):
        self.w = wall
        self.m = mono

    def wall(self):
        return self.w

    def mono(self):
        return self.m

    def advance(self, s):
        self.w += s
        self.m += s

    def jump(self, s):
        self.w += s


class TestClockGuard:
    def test_notices_a_jump_and_not_slow_drift(self):
        c = FakeClock()
        g = ClockGuard(wall=c.wall, mono=c.mono)
        assert g.check() is None
        c.advance(1)
        c.w += 0.2  # NTP-style slew
        assert g.check() is None
        c.jump(258989.5)
        j = g.check()
        assert j is not None and j.offset_s == pytest.approx(258989.5)
        c.advance(1)
        assert g.check() is None  # once

    def test_backwards_jump(self):
        c = FakeClock()
        g = ClockGuard(wall=c.wall, mono=c.mono)
        g.check()
        c.jump(-600)
        assert g.check().offset_s == pytest.approx(-600)

    def test_jump_tells_old_from_new_stamps(self):
        j = Jump(offset_s=1000.0, mono=50.0, delta_before=NOW - 40.0, delta_after=NOW - 40.0 + 1000.0)
        # Stamped at mono 45 with the old clock, and at mono 49.9 just after the jump.
        assert j.before(NOW + 5.0, 45.0)
        assert not j.before(NOW + 9.9 + 1000.0, 49.9)


def make_service(c, *, busy=lambda: False, synced=lambda: False, set_ok=True, tmp_path=None):
    applied, jumps = [], []

    def set_time(epoch):
        if not set_ok:
            raise RuntimeError("sudo: a password is required")
        applied.append(epoch)
        c.w = epoch  # the system clock moves

    clock_file = (tmp_path / "clock") if tmp_path else Path("/nonexistent/clock")
    service = ClockService(
        is_busy=busy,
        on_jump=lambda j, s: jumps.append((j, s)),
        set_time=set_time,
        synced=synced,
        wall=c.wall,
        mono=c.mono,
        clock_file=clock_file,
        source_hint=Path("/nonexistent/hint"),
    )
    return service, applied, jumps


class TestClockService:
    def test_applies_and_names_the_device_once(self):
        c = FakeClock()
        service, applied, jumps = make_service(c)
        service.tick()  # baseline
        d = service.offer(REAL, "iPhone")
        assert d.action == "apply" and applied == [REAL]
        c.advance(1)
        service.tick()
        assert len(jumps) == 1 and jumps[0][1] == "iPhone"
        assert jumps[0][0].offset_s == pytest.approx(258989.5 - 0.0, abs=1.01)
        assert service.recent_notice() == {"source": "iPhone", "offset_s": pytest.approx(258989.5, abs=1)}
        c.advance(1)
        service.tick()
        assert len(jumps) == 1

    def test_after_one_correction_another_close_client_is_ignored(self):
        c = FakeClock()
        service, applied, _ = make_service(c)
        service.tick()
        service.offer(REAL, "iPhone")
        assert service.offer(c.w + 300, "iPad").action == "ignore"
        assert applied == [REAL]

    def test_waits_for_idle_then_uses_the_clients_time_moved_on(self):
        c = FakeClock()
        state = {"busy": True}
        service, applied, jumps = make_service(c, busy=lambda: state["busy"])
        service.tick()
        assert service.offer(REAL, "Mac").action == "defer"
        assert service.status()["pending"]
        c.advance(5)
        service.tick()
        assert applied == []  # still measuring
        state["busy"] = False
        c.advance(10)
        service.tick()
        assert applied == [pytest.approx(REAL + 15)]
        c.advance(1)
        service.tick()
        assert jumps and jumps[0][1] == "Mac"
        assert not service.status()["pending"]

    def test_a_pending_time_is_dropped_once_ntp_syncs(self):
        c = FakeClock()
        state = {"busy": True, "synced": False}
        service, applied, _ = make_service(
            c, busy=lambda: state["busy"], synced=lambda: state["synced"]
        )
        service.offer(REAL, "Mac")
        state.update(busy=False, synced=True)
        service.tick()
        service.tick()
        assert applied == [] and not service.status()["pending"]

    def test_failed_set_is_reported_and_not_counted(self):
        c = FakeClock()
        service, applied, _ = make_service(c, set_ok=False)
        d = service.offer(REAL, "Mac")
        assert d.action == "reject" and "password" in d.reason
        assert applied == []

    def test_jump_by_someone_else_is_named_by_ntp_or_another_device(self):
        c = FakeClock()
        synced = {"v": False}
        service, _, jumps = make_service(c, synced=lambda: synced["v"])
        service.tick()
        c.jump(600)
        service.tick()
        assert jumps[-1][1] == "another device"
        synced["v"] = True
        c.jump(30)
        service.tick()
        assert jumps[-1][1] == "the internet (NTP)"

    def test_source_hint_from_the_macs_ssh_fallback(self, tmp_path):
        hint = tmp_path / "hint.json"
        hint.write_text(json.dumps({"source": "Mac (ssh)", "uptime": time.monotonic()}))
        assert clock_sync.read_source_hint(hint) == "Mac (ssh)"
        hint.write_text(json.dumps({"source": "Mac (ssh)", "uptime": time.monotonic() - 300}))
        assert clock_sync.read_source_hint(hint) is None

    def test_floor_from_saved_clock_rejects_a_stale_phone(self, tmp_path):
        c = FakeClock()
        service, applied, _ = make_service(c, tmp_path=tmp_path)
        (tmp_path / "clock").write_text("")
        os.utime(tmp_path / "clock", (NOW - 10, NOW - 10))
        assert service.offer(NOW - 5 * DAY, "old phone").action == "reject"
        assert applied == []


class TestShiftEntries:
    def test_shift_keeps_originals(self):
        e = {"ts": "2026-12-20T10:55:30.196312", "type": "shot_detected",
             "timestamp": "2026-12-20T10:56:00", "impact_timestamp": 1797785760.0, "x": 1}
        out = shift_entry(e, 3600)
        assert out["ts"] == "2026-12-20T11:55:30.196312"
        assert out["ts_uncorrected"] == e["ts"]
        assert out["timestamp"] == "2026-12-20T11:56:00"
        assert out["impact_timestamp"] == 1797785760.0 + 3600
        assert out["impact_timestamp_uncorrected"] == 1797785760.0
        assert out["x"] == 1

    def test_mono_decides_entries_around_the_jump(self):
        base = datetime(2026, 12, 20, 10, 55, 30).timestamp()
        j = Jump(offset_s=258989.5, mono=100.0, delta_before=base - 60.0, delta_after=base - 60.0 + 258989.5)
        old = {"ts": datetime.fromtimestamp(base + 39.0).isoformat(), "mono": 99.0}
        new = {"ts": datetime.fromtimestamp(base + 39.5 + 258989.5).isoformat(), "mono": 99.5}
        assert entry_before_jump(old, j)
        assert not entry_before_jump(new, j)
        # never twice for the same jump: a re-dated entry is on the new timeline
        assert not entry_before_jump(shift_entry(old, j.offset_s), j)
        # without mono an entry already re-dated is left alone
        assert not entry_before_jump({"ts": old["ts"], "ts_uncorrected": "x"}, j)

    def test_without_mono_a_forward_jump_cuts_at_the_midpoint(self):
        j = jump_before("2026-12-20T10:55:54.714", 258989.5)
        assert entry_before_jump({"ts": "2026-12-20T10:55:40"}, j)
        assert not entry_before_jump({"ts": "2026-12-23T11:11:04.33"}, j)


def todays_log(path: Path) -> Path:
    """The shape of today's kiosk log: started on the stale clock, shots after the Mac set it."""
    lines = [
        {"ts": "2026-12-20T10:55:30.196312", "type": "session_start", "session_id": "20261220_105530",
         "start_time": "2026-12-20T10:55:30.183371", "session_uuid": "fc22e77e-7cf1-47b5-98fb-477873efe7ed",
         "mode": "mock"},
        {"ts": "2026-12-20T10:55:35.278824", "type": "sim_status", "state": "connecting"},
        {"ts": "2026-12-23T11:11:04.375315", "type": "shot_detected", "shot_number": 1,
         "timestamp": "2026-12-23T11:11:04.330786", "angle_source": "camera"},
    ]
    path.write_text("".join(json.dumps(x) + "\n" for x in lines) + '{"ts": "2026-12-23T12:2')
    return path


class TestRestampFiles:
    def test_todays_kiosk_log(self, tmp_path):
        log = todays_log(tmp_path / "session_20261220_105530_range.jsonl")
        original = log.read_bytes()
        j = jump_before("2026-12-20T10:55:54.714", 258989.5)
        plan = restamp_session_file(log, j, write=False)
        assert plan["new_file"].endswith("session_20261223_105159_range.jsonl")
        assert plan["entries_shifted"] == 2 and plan["shots_shifted"] == 0
        assert log.read_bytes() == original  # dry run

        restamp_session_file(log, j, write=True)
        new = tmp_path / "session_20261223_105159_range.jsonl"
        assert not log.exists()
        assert (tmp_path / (log.name + ".before-clock-fix")).read_bytes() == original
        rows = [json.loads(x) for x in new.read_text().splitlines() if x.startswith('{"ts"') and x.endswith("}")]
        start = rows[0]
        assert start["start_time"] == "2026-12-23T10:51:59.683371"
        assert start["start_time_uncorrected"] == "2026-12-20T10:55:30.183371"
        assert start["session_id"] == "20261223_105159"
        assert start["session_uuid"] == "fc22e77e-7cf1-47b5-98fb-477873efe7ed"  # cloud identity stays
        shot = next(r for r in rows if r["type"] == "shot_detected")
        assert shot["timestamp"] == "2026-12-23T11:11:04.330786" and "timestamp_uncorrected" not in shot
        assert '{"ts": "2026-12-23T12:2' in new.read_text()  # a torn line stays as it was
        again = restamp_session_file(new, j, write=True)  # run twice: nothing moves again
        assert again["entries_shifted"] == 0 and again["new_file"] == str(new)

    def test_recorder_folder(self, tmp_path):
        d = tmp_path / "20261220_105540"
        d.mkdir()
        (d / "iwr6843").mkdir()
        (d / "radar.jsonl").write_text(
            json.dumps({"sequence": 1, "trigger_timestamp": datetime(2026, 12, 20, 10, 55, 50).timestamp()}) + "\n"
        )
        j = jump_before("2026-12-20T10:55:54.714", 258989.5)
        plan = restamp_recorder_dir(d, j, write=True)
        new = tmp_path / "20261223_105209"
        assert plan["new_dir"] == str(new) and new.is_dir() and not d.exists()
        row = json.loads((new / "radar.jsonl").read_text())
        assert row["trigger_timestamp"] - row["trigger_timestamp_uncorrected"] == pytest.approx(258989.5)
        assert (new / "radar.jsonl.before-clock-fix").exists()
        assert json.loads((new / "clock.jsonl").read_text())["renamed_from"] == "20261220_105540"

    def test_recorder_folder_named_after_the_jump_stays(self, tmp_path):
        d = tmp_path / "20261223_111017"
        d.mkdir()
        j = jump_before("2026-12-20T10:55:54.714", 258989.5)
        plan = restamp_recorder_dir(d, j, write=True)
        assert plan["new_dir"] == str(d) and d.exists()


class TestRecorderClockNotes:
    def test_notes_a_jump_and_redates_at_exit(self, tmp_path, monkeypatch):
        monkeypatch.setattr(clock_sync, "ntp_synced", lambda: False)
        c = FakeClock(wall=datetime(2026, 12, 20, 10, 55, 41).timestamp())
        d = tmp_path / "20261220_105540"
        d.mkdir()
        notes = clock_sync.RecorderClockNotes(d, guard=ClockGuard(wall=c.wall, mono=c.mono))
        notes.check()
        c.advance(1)
        c.jump(258989.5)
        assert notes.check() is not None
        assert json.loads((d / "clock.jsonl").read_text())["offset_s"] == pytest.approx(258989.5)
        plan = notes.finish()
        assert plan["new_dir"].endswith("20261223_105209")


# --- the kiosk's session log and cloud rows after a jump --------------------------

from openflight.cloud_shots import SESSIONS, SHOTS, CloudConfig, CloudShots, Outbox, post_rows  # noqa: E402
from openflight.launch_monitor import ClubType, Shot  # noqa: E402
from openflight.session_logger import SessionLogger  # noqa: E402

CONFIG = CloudConfig(
    url="https://example.supabase.co",
    key="sb_publishable_test",
    device_id="11111111-2222-3333-4444-555555555555",
    device_token="t" * 43,
)


class Posts:
    def __init__(self):
        self.calls = []

    def __call__(self, config, table, rows, **kw):
        self.calls.append((table, [r["id"] for r in rows], [dict(r) for r in rows], kw.get("merge", False)))


def jump_now(offset_s: float) -> Jump:
    """A jump of ``offset_s`` happening right now (the test machine's clock is left alone)."""
    delta = time.time() - time.monotonic()
    return Jump(offset_s=offset_s, mono=time.monotonic(), delta_before=delta, delta_after=delta + offset_s)


def a_shot(number: int) -> Shot:
    return Shot(ball_speed_mph=120.0, timestamp=datetime.now(), club=ClubType.IRON_7, shot_number=number)


class TestSessionLoggerRestamp:
    def test_renames_redates_and_keeps_logging(self, tmp_path):
        log = SessionLogger(log_dir=tmp_path, enabled=True)
        old_id = log.start_session(mode="mock")
        log.log_shot(a_shot(1))
        heard = []
        log.add_listener(heard.append)
        entry = log.restamp(jump_now(258989.5), "iPhone")
        assert entry["entries_shifted"] == 2 and entry["shots_shifted"] == 1
        assert entry["renamed_from"] == old_id and entry["source"] == "iPhone"
        new_files = sorted(p.name for p in tmp_path.glob("session_*_range.jsonl"))
        assert new_files == [f"session_{log._session_id}_range.jsonl"]
        assert log._session_id != old_id
        assert (tmp_path / f"session_{old_id}_range.jsonl.before-clock-fix").exists()
        assert (tmp_path / f"radar_raw_{log._session_id}.log").exists()
        assert heard and heard[0]["type"] == "clock_jump" and len(heard[0]["corrected"]) == 2
        log.log_error("test", "after the jump")  # goes to the renamed file
        log.end_session()
        rows = [json.loads(x) for x in (tmp_path / new_files[0]).read_text().splitlines()]
        kinds = [r["type"] for r in rows]
        assert kinds == ["session_start", "shot_detected", "clock_jump", "error", "session_end"]
        start = rows[0]
        moved = datetime.fromisoformat(start["start_time"]) - datetime.fromisoformat(start["start_time_uncorrected"])
        assert moved.total_seconds() == pytest.approx(258989.5)
        assert start["session_id"] == log._session_id
        assert "ts_uncorrected" in rows[1] and "timestamp_uncorrected" in rows[1]
        assert "ts_uncorrected" not in rows[3]  # written after: already right
        assert "corrected" not in rows[2]  # listeners only

    def test_a_jump_with_no_session_is_nothing(self, tmp_path):
        assert SessionLogger(log_dir=tmp_path, enabled=True).restamp(jump_now(600), "x") is None


class TestCloudRestamp:
    def _logged(self, tmp_path, posts, *, send_first: bool):
        log = SessionLogger(log_dir=tmp_path / "s", enabled=True)
        cloud = CloudShots(CONFIG, Outbox(tmp_path / "outbox.jsonl"), post=posts)
        log.add_listener(cloud.observe)
        log.start_session(mode="mock")
        log.log_shot(a_shot(1))
        if send_first:
            cloud.flush()
        log.restamp(jump_now(258989.5), "Mac")
        return cloud

    def test_offline_rows_are_fixed_before_they_go(self, tmp_path):
        posts = Posts()
        cloud = self._logged(tmp_path, posts, send_first=False)
        cloud.flush()
        assert [(c[0], c[3]) for c in posts.calls] == [(SESSIONS, False), (SHOTS, False)]
        session = posts.calls[0][2][0]
        shot = posts.calls[1][2][0]
        assert datetime.fromisoformat(session["started_at"]).year == 2026
        moved = datetime.fromisoformat(shot["shot_at"]).replace(tzinfo=None) - datetime.fromisoformat(
            shot["data"]["timestamp_uncorrected"]
        )
        assert moved.total_seconds() == pytest.approx(258989.5)

    def test_sent_rows_are_updated_in_place_with_the_same_ids(self, tmp_path):
        posts = Posts()
        cloud = self._logged(tmp_path, posts, send_first=True)
        first_ids = [c[1] for c in posts.calls]
        cloud.flush()
        updates = posts.calls[2:]
        assert [(c[0], c[3]) for c in updates] == [(SESSIONS, True), (SHOTS, True)]
        assert [c[1] for c in updates] == first_ids  # same row ids: no duplicates
        assert cloud.outbox.pending() == []

    def test_merge_asks_supabase_to_overwrite(self):
        seen = {}

        class Reply:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b""

        def opener(request, timeout):
            seen["prefer"] = request.get_header("Prefer")
            return Reply()

        post_rows(CONFIG, SHOTS, [{"id": "x"}], opener=opener, merge=True)
        assert seen["prefer"].startswith("resolution=merge-duplicates")
        post_rows(CONFIG, SHOTS, [{"id": "x"}], opener=opener)
        assert seen["prefer"].startswith("resolution=ignore-duplicates")

    def test_a_row_revised_while_sending_is_sent_again(self, tmp_path):
        outbox = Outbox(tmp_path / "outbox.jsonl")
        outbox.add(SHOTS, {"id": "a", "shot_at": "old"})
        sent = outbox.pending()
        outbox.revise(SHOTS, {"id": "a", "shot_at": "new"})
        outbox.remove(sent)
        left = outbox.pending()
        assert left == [{"table": SHOTS, "row": {"id": "a", "shot_at": "new"}, "upsert": True}]


# --- the server's endpoints ---------------------------------------------------------


@pytest.fixture
def clock_server(monkeypatch):
    from openflight import server

    c = FakeClock()
    applied = []

    def set_time(epoch):
        applied.append(epoch)
        c.w = epoch

    service = ClockService(
        is_busy=server._clock_busy,
        on_jump=lambda j, s: None,
        set_time=set_time,
        synced=lambda: False,
        wall=c.wall,
        mono=c.mono,
        clock_file=Path("/nonexistent/clock"),
        source_hint=Path("/nonexistent/hint"),
    )
    monkeypatch.setattr(server, "clock_service", service)
    monkeypatch.setattr(server, "_swing_activity_mono", -1e9)
    return server, applied


class TestClockEndpoints:
    def test_get_text_for_the_macs_watcher(self, clock_server):
        server, _ = clock_server
        reply = server.app.test_client().get("/api/clock?text=1")
        epoch, ntp, _boot = reply.get_data(as_text=True).split()
        assert float(epoch) == pytest.approx(NOW) and ntp == "no"

    def test_post_applies_a_browsers_time(self, clock_server):
        server, applied = clock_server
        reply = server.app.test_client().post("/api/clock", json={"epoch_ms": REAL * 1000, "device": "iPhone"})
        assert reply.status_code == 200 and reply.get_json()["action"] == "apply"
        assert applied == [pytest.approx(REAL)]

    def test_post_waits_while_the_recorder_measures(self, clock_server, monkeypatch):
        server, applied = clock_server
        monkeypatch.setattr(server.measuring_status, "snapshot", lambda: {"state": "measuring"})
        reply = server.app.test_client().post("/api/clock", json={"epoch_ms": REAL * 1000, "device": "Mac"})
        assert reply.get_json()["action"] == "defer" and applied == []

    def test_a_shot_just_posted_counts_as_busy(self, clock_server):
        server, _ = clock_server
        server._mark_swing_activity()
        assert server._clock_busy()

    @pytest.mark.parametrize("body", [{"epoch_ms": "soon"}, {"device": "x"}, [1]])
    def test_post_refuses_junk(self, clock_server, body):
        server, applied = clock_server
        reply = server.app.test_client().post("/api/clock", json=body)
        assert reply.status_code == 400 and applied == []
