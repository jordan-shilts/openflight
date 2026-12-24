"""The kiosk's shot history feed: this device's logs, with Supabase as the backup."""

import io
import json
import os
import urllib.error
from urllib.parse import parse_qs, urlsplit

import pytest

from openflight import history, server as server_module
from openflight.cloud_shots import CloudConfig, CloudShots, Outbox, shot_row

CONFIG = CloudConfig(
    "https://example.supabase.co",
    "sb_publishable_x",
    "11111111-2222-3333-4444-555555555555",
    "t" * 43,
)

SESSION = {
    "type": "session_start",
    "ts": "2026-11-19T21:44:00.1",
    "session_id": "20261119_214400",
    "start_time": "2026-11-19T21:44:00",
    "session_uuid": "cac3d015-c696-41d8-999a-2b0d6f9d5496",
}


def shot(number, **extra):
    entry = {
        "type": "shot_detected",
        "ts": f"2026-11-19T21:45:{10 + number:02d}.5",
        "timestamp": f"2026-11-19T21:45:{10 + number:02d}",
        "shot_number": number,
        "club": "6-iron",
        "profile_name": "Morgan",
        "ball_speed_mph": 110.0 + number,
        "launch_angle_vertical": 12.0,
        "launch_angle_horizontal": -1.0,
        "angle_source": "radar",
        "carry_spin_adjusted": 150.0,
        "readings": [1, 2, 3],
    }
    entry.update(extra)
    return entry


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def logs(tmp_path):
    log = tmp_path / "session_20261119_214400_range.jsonl"
    entries = [
        SESSION,
        shot(1),
        shot(2, angle_source="mock"),
        {"type": "sim_status"},
        shot(3, profile_name="Taylor"),
    ]
    log.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
    (tmp_path / "session_20261120_100000_range.jsonl").write_text(
        json.dumps({**SESSION, "session_uuid": None, "session_id": "empty"}) + "\n"
    )
    return tmp_path


def cloud_opener(shots, sessions, seen=None, most=1000):
    """Supabase: answers page by page, never more than ``most`` rows."""

    def opener(request, timeout):
        if seen is not None:
            seen.append((request.full_url, {k.lower(): v for k, v in request.header_items()}))
        query = parse_qs(urlsplit(request.full_url).query)
        offset, limit = int(query["offset"][0]), int(query["limit"][0])
        rows = shots if "golf_shots" in request.full_url else sessions
        return Reply(json.dumps(rows[offset : offset + min(limit, most)]).encode())

    return opener


def offline(request, timeout):
    raise urllib.error.URLError("no route to host")


def test_device_history_reads_measured_shots_from_the_logs(logs):
    result = history.device_history(logs)

    assert [s["shot_number"] for s in result["shots"]] == [1, 3]
    assert [s["profile_name"] for s in result["shots"]] == ["Morgan", "Taylor"]
    # no heavy data: the columns, and the reasons kept in the row's data
    assert set(result["shots"][0]) == set(history.SHOT_COLUMNS)
    assert [s["id"] for s in result["sessions"]] == [
        SESSION["session_uuid"]
    ]  # empty sessions left out
    assert result["shots"][0]["session_id"] == SESSION["session_uuid"]


def test_an_unsure_ball_speed_is_marked_so_it_stays_out_of_the_usual_numbers(tmp_path):
    log = tmp_path / "session_20261119_214400_range.jsonl"
    entries = [
        SESSION,
        shot(1, ball_speed_source="ops243"),
        shot(2, ball_speed_source="unsure"),
        shot(3),
    ]
    log.write_text("".join(json.dumps(entry) + "\n" for entry in entries))

    result = history.load_history(tmp_path)

    # Shots logged before the monitor said where the speed came from read None.
    assert [s["ball_speed_source"] for s in result["shots"]] == ["ops243", "unsure", None]


def test_the_cloud_is_asked_for_the_ball_speed_source_inside_the_stored_entry():
    seen = []
    history.cloud_history(CONFIG, opener=cloud_opener([], [], seen))

    assert "ball_speed_source:data-%3E%3Eball_speed_source" in seen[0][0]


def test_a_direction_nobody_measured_is_marked(tmp_path):
    log = tmp_path / "session_20261119_214400_range.jsonl"
    neutral = shot(1, launch_angle_horizontal=0.0, launch_angle_horizontal_source="estimated")
    log.write_text(json.dumps(SESSION) + "\n" + json.dumps(neutral) + "\n")

    (row,) = history.load_history(tmp_path)["shots"]

    assert row["launch_angle_horizontal_source"] == "estimated"


def test_a_direction_read_before_the_camera_was_aimed_is_marked(tmp_path):
    log = tmp_path / "session_20261119_214400_range.jsonl"
    entries = [
        SESSION,
        shot(1, profile_id="p1", camera_launch={"aim_status": "unset"}),
        shot(2, camera_launch=None),
    ]
    log.write_text("".join(json.dumps(entry) + "\n" for entry in entries))

    rows = history.load_history(tmp_path)["shots"]

    assert [row["camera_aim_status"] for row in rows] == ["unset", None]
    # The player's id, so a renamed player keeps their usual numbers.
    assert [row["profile_id"] for row in rows] == ["p1", None]


def test_the_cloud_is_asked_for_the_aim_inside_the_camera_reading():
    seen = []
    history.cloud_history(CONFIG, opener=cloud_opener([], [], seen))

    assert "camera_aim_status:data-%3Ecamera_launch-%3E%3Eaim_status" in seen[0][0]


def test_a_long_history_keeps_its_newest_shots_oldest_first():
    seen = []
    newest_first = [{"id": "c"}, {"id": "b"}, {"id": "a"}]

    result = history.cloud_history(CONFIG, opener=cloud_opener(newest_first, [], seen))

    assert "order=shot_at.desc" in seen[0][0]
    assert [row["id"] for row in result["shots"]] == ["a", "b", "c"]


def test_supabase_is_read_past_its_own_row_limit():
    newest_first = [{"id": str(number)} for number in range(25, 0, -1)]

    result = history.cloud_history(CONFIG, opener=cloud_opener(newest_first, [], most=10))

    assert [row["id"] for row in result["shots"]] == [str(number) for number in range(1, 26)]


def test_with_no_supabase_linked_the_device_logs_are_shown(logs):
    result = history.load_history(logs)

    assert (result["source"], result["pending"], result["restored"]) == ("device", 0, 0)
    assert len(result["shots"]) == 2
    assert result["generated_at"]


def test_a_log_is_read_again_only_when_it_changed(logs, monkeypatch):
    read = []
    real = history.cloud_shots.read_log
    monkeypatch.setattr(
        history.cloud_shots, "read_log", lambda path: read.append(path.name) or real(path)
    )
    history.device_history(logs)
    history.device_history(logs)
    assert len(read) == 2  # each of the two logs once

    log = logs / "session_20261119_214400_range.jsonl"
    with log.open("a") as handle:
        handle.write(json.dumps(shot(4)) + "\n")

    assert [s["shot_number"] for s in history.device_history(logs)["shots"]] == [1, 3, 4]
    assert read[2:] == [log.name]


def test_an_unreadable_log_does_not_hide_the_others(logs):
    os.symlink(logs / "gone", logs / "session_20261121_100000_range.jsonl")

    assert len(history.device_history(logs)["shots"]) == 2


@pytest.fixture
def copy(tmp_path):
    return history.CloudCopy(tmp_path / "share" / "supabase-copy.json")


def uploaded(entry, **changes):
    row = history._shot_columns(shot_row(entry, SESSION["session_uuid"], CONFIG.device_id))
    return {**row, **changes}


def load(logs, copy, monkeypatch, outbox=None):
    monkeypatch.setattr(copy, "refresh_soon", lambda config: None)
    return history.load_history(logs, config=CONFIG, outbox=outbox, copy=copy)


def test_shots_only_in_supabase_are_added_once_and_in_order(logs, copy, monkeypatch):
    in_cloud = [
        uploaded(shot(3)),  # also in the log, under the same id
        uploaded(shot(1), id="imported"),  # the same swing under another id
        uploaded(shot(2), id="lost"),
        uploaded(shot(4), id="test-button", source="simulated"),
    ]
    copy.refresh(CONFIG, opener=cloud_opener(in_cloud, [{"id": SESSION["session_uuid"]}]))

    result = load(logs, copy, monkeypatch)

    assert [(s["shot_number"], s["profile_name"]) for s in result["shots"]] == [
        (1, "Morgan"),
        (2, "Morgan"),
        (3, "Taylor"),
    ]
    assert result["restored"] == 1
    assert len(result["sessions"]) == 1
    # Reading twice adds nothing to what is remembered of the logs.
    assert len(load(logs, copy, monkeypatch)["shots"]) == 3


def test_the_saved_copy_survives_supabase_being_away_or_forgetting(logs, copy, monkeypatch):
    copy.refresh(CONFIG, opener=cloud_opener([uploaded(shot(2), id="lost")], []))

    with pytest.raises(history.CloudUnavailable):
        copy.refresh(CONFIG, opener=offline)
    copy.refresh(CONFIG, opener=cloud_opener([], []))  # what a token it no longer knows gets

    assert load(logs, copy, monkeypatch)["restored"] == 1


@pytest.mark.parametrize("text", ["{", "[]", '{"device_id": "someone-else", "shots": [{}]}'])
def test_a_damaged_or_foreign_copy_is_ignored(logs, copy, monkeypatch, text):
    copy.path.parent.mkdir()
    copy.path.write_text(text)

    assert len(load(logs, copy, monkeypatch)["shots"]) == 2


def test_supabase_is_read_in_the_background_and_not_on_every_request(copy):
    calls, now = [], [100.0]

    def refresh(opener):
        thread = copy.refresh_soon(CONFIG, opener=opener, clock=lambda: now[0])
        if thread is not None:
            thread.join(5)
        return thread

    answering = cloud_opener([uploaded(shot(2))], [], calls)
    assert refresh(answering) is not None
    asked = len(calls)
    assert refresh(answering) is None and len(calls) == asked
    now[0] += history.CLOUD_REFRESH_S
    assert refresh(offline) is not None
    now[0] += history.CLOUD_RETRY_S  # sooner after a failure
    assert refresh(answering) is not None
    assert len(copy.read(CONFIG.device_id)["shots"]) == 1


def test_a_shot_waiting_to_upload_is_counted_once(logs, copy, monkeypatch, tmp_path):
    outbox = Outbox(tmp_path / "outbox.jsonl")
    uploader = CloudShots(CONFIG, outbox, post=lambda *a, **k: None)
    uploader.observe(SESSION)
    uploader.observe(shot(3, profile_name="Taylor"))  # in the log too
    uploader.observe(shot(9))  # its log is gone

    result = load(logs, copy, monkeypatch, outbox)

    assert result["pending"] == 2
    assert [s["shot_number"] for s in result["shots"]] == [1, 3, 9]


def test_the_kiosk_serves_the_feed_and_the_page(logs, monkeypatch, tmp_path):
    from types import SimpleNamespace

    monkeypatch.setattr(server_module, "get_session_logger", lambda: SimpleNamespace(log_dir=logs))
    monkeypatch.setattr("openflight.cloud_shots.CONFIG_PATH", tmp_path / "no-supabase.json")
    page = tmp_path / "history.html"
    page.write_text("<!doctype html><title>Shot History</title>")
    monkeypatch.setattr(server_module, "HISTORY_PAGE", page)
    client = server_module.app.test_client()

    feed = client.get("/api/history")
    assert feed.status_code == 200
    assert feed.headers["Cache-Control"] == "no-store"
    assert feed.get_json()["source"] == "device"
    assert len(feed.get_json()["shots"]) == 2
    assert (
        client.get("/history/api/history").status_code == 200
    )  # the page's relative URL under /history/

    assert b"Shot History" in client.get("/history").data
    monkeypatch.setattr(server_module, "HISTORY_PAGE", tmp_path / "missing.html")
    assert client.get("/history").status_code == 404


def test_the_kiosk_serves_moved_shots_under_their_new_player(logs, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from openflight.profiles import ProfileStore

    store = ProfileStore(tmp_path / "profiles.json")
    monkeypatch.setattr(server_module, "get_profile_store", lambda: store)
    monkeypatch.setattr(server_module, "get_session_logger", lambda: SimpleNamespace(log_dir=logs))
    monkeypatch.setattr("openflight.cloud_shots.CONFIG_PATH", tmp_path / "no-supabase.json")
    client = server_module.app.test_client()

    def players():
        shots = client.get("/api/history").get_json()["shots"]
        return [(s["profile_name"], s["profile_id"], s["deleted"]) for s in shots], shots

    _, shots = players()
    corrections = server_module._shot_corrections()
    corrections.set_player(shots[1]["id"], "p1", "Morgan")
    assert players()[0] == [("Morgan", None, False), ("Morgan", "p1", False)]
    corrections.undo_player(shots[1]["id"])
    assert players()[0][1] == ("Taylor", None, False)


# --- why a shot is unsure and what it left out (``measure_reasons``) ---------

UNSURE = {
    "ball_speed_source": "unsure",
    "status_reason_code": "unsure_low_rate",
    "status_reason": "Speed unsure: the speed radar read this swing at a low rate",
    "missing": [
        {"field": "ball_speed", "code": "unsure_low_rate", "text": "Speed radar folded"},
        {"field": "club_speed", "code": "club_speed_low_rate", "text": "Speed radar folded"},
    ],
    "doubtful": [{"field": "direction", "code": "aim_held", "text": "Aim line carried over"}],
}


def test_the_cloud_copy_keeps_the_reasons_as_lists(logs, copy, monkeypatch):
    seen = []
    row = uploaded(shot(2, **UNSURE), id="lost")

    copy.refresh(CONFIG, opener=cloud_opener([row], [], seen))

    # the text with ->>, the lists as JSON with ->
    select = parse_qs(urlsplit(seen[0][0]).query)["select"][0].split(",")
    assert "status_reason:data->>status_reason" in select
    assert "missing:data->missing" in select
    assert "doubtful:data->doubtful" in select
    assert "camera_aim_status:data->camera_launch->>aim_status" in select
    restored = [s for s in load(logs, copy, monkeypatch)["shots"] if s["id"] == "lost"][0]
    assert restored["status_reason"] == UNSURE["status_reason"]
    assert restored["missing"] == UNSURE["missing"]
    assert restored["doubtful"] == UNSURE["doubtful"]


def test_a_copy_saved_before_the_reasons_still_loads(logs, copy, monkeypatch):
    old = uploaded(shot(2), id="lost")
    for key in ("status_reason", "missing", "doubtful"):
        del old[key]
    copy.path.parent.mkdir()
    copy.path.write_text(
        json.dumps({"device_id": CONFIG.device_id, "shots": [old], "sessions": []})
    )

    result = load(logs, copy, monkeypatch)

    assert result["restored"] == 1
    assert all(set(s) == set(history.SHOT_COLUMNS) for s in result["shots"])
    assert [s["missing"] for s in result["shots"]] == [None, None, None]


def test_the_device_logs_give_the_same_reasons(tmp_path):
    log = tmp_path / "session_20261119_214400_range.jsonl"
    entries = [SESSION, shot(1, **UNSURE), shot(2)]
    log.write_text("".join(json.dumps(entry) + "\n" for entry in entries))

    result = history.load_history(tmp_path)

    first, second = result["shots"]
    assert first["status_reason"] == UNSURE["status_reason"]
    assert first["missing"] == UNSURE["missing"]
    assert isinstance(first["missing"], list)
    assert second["status_reason"] is None and second["missing"] is None


def test_a_waiting_shot_shows_its_reasons_too(logs, copy, monkeypatch, tmp_path):
    outbox = Outbox(tmp_path / "outbox.jsonl")
    uploader = CloudShots(CONFIG, outbox, post=lambda *a, **k: None)
    uploader.observe(SESSION)
    uploader.observe(shot(9, **UNSURE))

    result = load(logs, copy, monkeypatch, outbox)

    waiting = [s for s in result["shots"] if s.get("shot_number") == 9][0]
    assert waiting["missing"] == UNSURE["missing"]
    assert waiting["status_reason"] == UNSURE["status_reason"]


def test_the_kiosk_feed_has_the_reasons(monkeypatch, tmp_path):
    from types import SimpleNamespace

    log = tmp_path / "session_20261119_214400_range.jsonl"
    log.write_text(json.dumps(SESSION) + "\n" + json.dumps(shot(1, **UNSURE)) + "\n")
    monkeypatch.setattr(
        server_module, "get_session_logger", lambda: SimpleNamespace(log_dir=tmp_path)
    )
    monkeypatch.setattr("openflight.cloud_shots.CONFIG_PATH", tmp_path / "no-supabase.json")

    feed = server_module.app.test_client().get("/api/history").get_json()

    assert feed["shots"][0]["status_reason"] == UNSURE["status_reason"]
    assert feed["shots"][0]["missing"] == UNSURE["missing"]
