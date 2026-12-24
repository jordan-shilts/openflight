"""The kiosk's shot history feed: cloud first, this device's logs when offline."""

import io
import json
import urllib.error

import pytest

from openflight import history, server as server_module
from openflight.cloud_shots import CloudConfig, CloudShots, Outbox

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


@pytest.fixture(autouse=True)
def fresh_cache():
    history.clear_cache()
    yield
    history.clear_cache()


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


def cloud_opener(shots, sessions, seen=None):
    def opener(request, timeout):
        if seen is not None:
            seen.append((request.full_url, {k.lower(): v for k, v in request.header_items()}))
        return Reply(json.dumps(shots if "golf_shots" in request.full_url else sessions).encode())

    return opener


def offline(request, timeout):
    raise urllib.error.URLError("no route to host")


def test_device_history_reads_measured_shots_from_the_logs(logs):
    result = history.device_history(logs)

    assert [s["shot_number"] for s in result["shots"]] == [1, 3]
    assert [s["profile_name"] for s in result["shots"]] == ["Morgan", "Taylor"]
    # no heavy data: the columns, and the reasons kept in the row's data
    assert set(result["shots"][0]) == set(history.SHOT_COLUMNS + history.DATA_COLUMNS)
    assert [s["id"] for s in result["sessions"]] == [
        SESSION["session_uuid"]
    ]  # empty sessions left out
    assert result["shots"][0]["session_id"] == SESSION["session_uuid"]


def test_with_no_supabase_linked_the_device_logs_are_shown(logs):
    result = history.load_history(logs)

    assert result["source"] == "device"
    assert result["pending"] == 0
    assert len(result["shots"]) == 2
    assert result["generated_at"]


def test_the_cloud_copy_is_shown_when_it_answers(logs):
    seen = []
    cloud = [{"id": "a", "shot_at": "2026-11-19T21:45:11+00:00", "club": "driver"}]

    result = history.load_history(
        logs, config=CONFIG, opener=cloud_opener(cloud, [{"id": "s"}], seen)
    )

    assert result["source"] == "cloud"
    assert result["shots"] == [{**cloud[0], "status_reason": None, "missing": None}]
    assert result["sessions"] == [{"id": "s"}]
    url, headers = seen[0]
    assert "order=shot_at.asc" in url and "select=id,session_id" in url
    assert headers["x-openflight-device-token"] == CONFIG.device_token


def test_offline_falls_back_to_the_device_logs(logs):
    result = history.load_history(logs, config=CONFIG, opener=offline)

    assert result["source"] == "device"
    assert len(result["shots"]) == 2


def test_shots_waiting_to_upload_show_at_once(logs, tmp_path):
    outbox = Outbox(tmp_path / "outbox.jsonl")
    uploader = CloudShots(CONFIG, outbox, post=lambda *a, **k: None)
    uploader.observe(SESSION)
    uploader.observe(shot(9))
    cloud = [{"id": "a", "shot_at": "2026-11-19T21:00:00+00:00"}]

    result = history.load_history(
        logs, config=CONFIG, outbox=outbox, opener=cloud_opener(cloud, [])
    )

    assert result["pending"] == 1
    assert [s.get("shot_number") for s in result["shots"]] == [None, 9]
    assert [s["id"] for s in result["sessions"]] == [SESSION["session_uuid"]]
    # the cache keeps the cloud's answer, not the merged list
    again = history.load_history(
        logs, config=CONFIG, outbox=Outbox(tmp_path / "none.jsonl"), opener=offline
    )
    assert again["source"] == "cloud" and len(again["shots"]) == 1


def test_the_cloud_answer_is_cached_briefly(logs):
    calls = []
    now = [100.0]

    def opener(request, timeout):
        calls.append(request.full_url)
        return Reply(b"[]")

    for _ in range(3):
        history.load_history(logs, config=CONFIG, opener=opener, clock=lambda: now[0])
    assert len(calls) == 2  # shots and sessions, once
    now[0] += history.CLOUD_CACHE_S + 1
    history.load_history(logs, config=CONFIG, opener=opener, clock=lambda: now[0])
    assert len(calls) == 4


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


# --- why a shot is unsure and what it left out (``measure_reasons``) ---------

UNSURE = {
    "ball_speed_source": "unsure",
    "status_reason_code": "unsure_low_rate",
    "status_reason": "Speed unsure: the speed radar read this swing at a low rate",
    "missing": [
        {"field": "ball_speed", "code": "unsure_low_rate", "text": "Speed radar folded"},
        {"field": "club_speed", "code": "club_speed_low_rate", "text": "Speed radar folded"},
    ],
}


def test_the_cloud_select_takes_the_reasons_from_the_rows_data():
    seen = []
    row = {
        "id": "a",
        "shot_at": "2026-11-19T21:45:11+00:00",
        "status_reason": UNSURE["status_reason"],
        "missing": UNSURE["missing"],
    }

    result = history.load_history(None, config=CONFIG, opener=cloud_opener([row], [], seen))

    url = seen[0][0]
    # the text with ->>, the list as JSON with ->
    assert ",status_reason:data->>status_reason," in url
    assert ",missing:data->missing&" in url
    assert result["shots"][0]["status_reason"] == UNSURE["status_reason"]
    assert result["shots"][0]["missing"] == UNSURE["missing"]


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


def test_a_waiting_shot_shows_its_reasons_too(logs, tmp_path):
    outbox = Outbox(tmp_path / "outbox.jsonl")
    uploader = CloudShots(CONFIG, outbox, post=lambda *a, **k: None)
    uploader.observe(SESSION)
    uploader.observe(shot(9, **UNSURE))

    result = history.load_history(logs, config=CONFIG, outbox=outbox, opener=cloud_opener([], []))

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
