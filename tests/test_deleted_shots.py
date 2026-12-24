"""A shot deleted on the monitor stays stored, and stays out of the numbers."""

import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from openflight import deleted_shots as deleted_shots_module, server as server_module
from openflight.clubs import ClubType
from openflight.deleted_shots import DeletedShots, deleted_shots_path
from openflight.launch_monitor import Shot
from openflight.profiles import ProfileStore


@pytest.fixture
def deleted(tmp_path):
    return DeletedShots(tmp_path / "deleted.jsonl")


def test_marks_the_same_moment_however_it_is_written(deleted):
    when = datetime(2026, 12, 20, 10, 0, 0, 120000)
    deleted.add(when.isoformat())
    as_utc = when.astimezone(timezone.utc)
    rows = [
        {"id": "device", "shot_at": when.astimezone().isoformat()},
        # Supabase answers in UTC and drops the fraction's trailing zeros.
        {"id": "cloud", "shot_at": as_utc.strftime("%Y-%m-%dT%H:%M:%S.12+00:00")},
        {"id": "other", "shot_at": as_utc.strftime("%Y-%m-%dT%H:%M:%S.13+00:00")},
        {"id": "undated", "shot_at": None},
    ]

    marked = deleted.mark(rows)

    assert [row["id"] for row in marked if row["deleted"]] == ["device", "cloud"]
    assert "deleted" not in rows[0]  # the cached cloud answer is not touched


def test_survives_a_restart_and_half_a_line(tmp_path):
    path = tmp_path / "deleted.jsonl"
    DeletedShots(path).add("2026-12-20T10:00:00")
    with path.open("a") as handle:
        handle.write('{"shot_at": "2026-')
    DeletedShots(path).add("2026-12-20T11:00:00")

    rows = [{"shot_at": f"2026-12-20T{hour}:00:00"} for hour in (10, 11, 12)]
    assert [row["deleted"] for row in DeletedShots(path).mark(rows)] == [True, True, False]


def test_a_new_time_zone_keeps_the_marks(deleted, monkeypatch):
    def move_to(zone):
        monkeypatch.setenv("TZ", zone)
        time.tzset()

    logged = "2026-12-20T10:00:00.120000"  # the session log's own form, without a zone
    try:
        move_to("America/Chicago")
        deleted.add(logged)
        uploaded = datetime.fromisoformat(logged).astimezone(timezone.utc).isoformat()
        move_to("America/Denver")
        read_again = datetime.fromisoformat(logged).astimezone().isoformat()
        rows = [{"shot_at": uploaded}, {"shot_at": read_again}, {"shot_at": "2026-12-20T10:00:01"}]
        assert [row["deleted"] for row in deleted.mark(rows)] == [True, True, False]
    finally:
        monkeypatch.undo()
        time.tzset()


def test_nothing_deleted_marks_nothing(deleted):
    assert deleted.mark([{"shot_at": "2026-12-20T10:00:00"}])[0]["deleted"] is False


class TestDeletingOnTheMonitor:
    WHEN = datetime(2026, 12, 20, 10, 0, 0, 5)

    @pytest.fixture
    def rig(self, tmp_path, monkeypatch):
        """One shot on screen that is also in this device's session log."""
        shot = Shot(ball_speed_mph=30.0, timestamp=self.WHEN, club=ClubType.DRIVER)
        monitor = server_module.MockLaunchMonitor()
        monitor._shots.append(shot)
        monkeypatch.setattr(server_module, "monitor", monitor)
        monkeypatch.setattr(
            server_module, "profile_store", ProfileStore(tmp_path / "profiles.json")
        )
        entry = {
            "type": "shot_detected",
            "shot_number": 1,
            "timestamp": self.WHEN.isoformat(),
            "ball_speed_mph": 30.0,
        }
        log = tmp_path / "session_20261220_100000_range.jsonl"
        log.write_text(json.dumps(entry) + "\n")
        monkeypatch.setattr(
            server_module, "get_session_logger", lambda: SimpleNamespace(log_dir=tmp_path)
        )
        monkeypatch.setattr("openflight.cloud_shots.CONFIG_PATH", tmp_path / "no-supabase.json")
        return SimpleNamespace(log=log, client=server_module.app.test_client())

    def stored(self, rig):
        return rig.client.get("/api/history").get_json()["shots"]

    def test_the_stored_shot_is_kept_and_marked(self, rig):
        before = rig.log.read_bytes()
        assert [row["deleted"] for row in self.stored(rig)] == [False]

        _, status = server_module.apply_delete_shot({"timestamp": self.WHEN.isoformat()})

        assert status == 200
        rows = self.stored(rig)
        assert [(row["ball_speed_mph"], row["deleted"]) for row in rows] == [(30.0, True)]
        assert rig.log.read_bytes() == before

    def test_screens_hear_of_it_once_the_mark_is_saved(self, rig, monkeypatch):
        marks_when_told = []

        def emit(event, *_args, **_kwargs):
            if event == "shot_deleted":
                marks_when_told.append(self.stored(rig)[0]["deleted"])

        monkeypatch.setattr(server_module.socketio, "emit", emit)
        server_module.apply_delete_shot({"timestamp": self.WHEN.isoformat()})
        assert marks_when_told == [True]

    def test_a_shot_that_is_not_there_marks_nothing(self, rig):
        assert server_module.apply_delete_shot({"timestamp": "2026-01-01T00:00:00"})[1] == 404
        assert [row["deleted"] for row in self.stored(rig)] == [False]
        assert not deleted_shots_path(server_module.get_profile_store().path).exists()

    def test_a_shot_from_an_earlier_session_is_marked_too(self, rig, monkeypatch):
        """Shots off the screen are asked for by the time the history gives them."""
        server_module.monitor._shots.clear()
        changes = []
        monkeypatch.setattr(server_module, "_shots_site_changed", lambda: changes.append(1))
        stored_at = self.stored(rig)[0]["shot_at"]
        before = rig.log.read_bytes()

        assert server_module.apply_delete_shot({"timestamp": stored_at})[1] == 200
        assert [row["deleted"] for row in self.stored(rig)] == [True]
        assert rig.log.read_bytes() == before
        assert server_module._shots_site_content()["shots"] == []

        # A second screen asking for the same shot finds it done.
        marks = deleted_shots_path(server_module.get_profile_store().path)
        once = marks.read_bytes()
        assert server_module.apply_delete_shot({"timestamp": stored_at})[1] == 200
        assert marks.read_bytes() == once
        assert changes == [1]

    def test_a_stored_shot_is_not_said_to_be_deleted_when_the_card_fails(self, rig, monkeypatch):
        def full(*_args, **_kwargs):
            raise OSError("no space")

        server_module.monitor._shots.clear()
        told = []
        monkeypatch.setattr(deleted_shots_module, "append_line", full)
        monkeypatch.setattr(
            server_module.socketio, "emit", lambda event, *_args, **_: told.append(event)
        )
        stored_at = self.stored(rig)[0]["shot_at"]
        assert server_module.apply_delete_shot({"timestamp": stored_at})[1] == 500
        assert told == ["delete_shot_error"]

    @pytest.mark.parametrize("payload", [None, {}, {"timestamp": "stored-9"}, {"timestamp": 5}])
    def test_no_time_deletes_nothing(self, rig, payload):
        assert server_module.apply_delete_shot(payload)[1] == 404
        assert [row["deleted"] for row in self.stored(rig)] == [False]

    def test_a_failing_card_still_deletes_from_the_screen(self, rig, monkeypatch, caplog):
        def full(*_args, **_kwargs):
            raise OSError("no space")

        told = []
        monkeypatch.setattr(deleted_shots_module, "append_line", full)
        monkeypatch.setattr(
            server_module.socketio, "emit", lambda event, *args, **_: told.append((event, *args))
        )
        assert server_module.apply_delete_shot({"timestamp": self.WHEN.isoformat()})[1] == 200
        assert "could not remember" in caplog.text
        assert self.stored(rig)[0]["deleted"] is False
        # The screen has to say so, or the shot would quietly go on counting.
        assert told[-1] == (
            "shot_deleted",
            {"timestamp": self.WHEN.isoformat(), "remembered": False},
        )

    def test_an_unreadable_file_does_not_hide_the_history(self, rig, monkeypatch):
        path = deleted_shots_path(server_module.get_profile_store().path)
        path.mkdir(parents=True)  # reading a folder raises OSError
        assert [row["deleted"] for row in self.stored(rig)] == [False]
