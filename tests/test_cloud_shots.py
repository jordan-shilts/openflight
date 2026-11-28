"""Shots into the player's Supabase: rows, the outbox, retries and the log hook."""

import io
import json
import os
import stat
import urllib.error
import uuid

import pytest

from openflight import cloud_shots
from openflight.cloud_shots import (
    SESSIONS,
    SHOTS,
    CloudConfig,
    CloudShots,
    Outbox,
    Refused,
    Unavailable,
    is_simulated,
    post_rows,
    session_row,
    shot_row,
    token_sha256,
)
from openflight.session_logger import SessionLogger

CONFIG = CloudConfig(
    url="https://example.supabase.co",
    key="sb_publishable_test",
    device_id="11111111-2222-3333-4444-555555555555",
    device_token="t" * 43,
)

SESSION = {
    "ts": "2026-11-19T21:44:00.100000",
    "type": "session_start",
    "session_id": "20261119_214400",
    "start_time": "2026-11-19T21:44:00.000000",
    "session_uuid": "cac3d015-c696-41d8-999a-2b0d6f9d5496",
    "mode": "mock",
    "app_version": "1.2.3",
    "config": {"big": "not sent"},
}


def measured_shot(number=1, **extra):
    shot = {
        "ts": "2026-11-19T21:45:10.500000",
        "type": "shot_detected",
        "shot_number": number,
        "timestamp": f"2026-11-19T21:45:{10 + number:02d}.000000",
        "ball_speed_mph": 116.2,
        "club_speed_mph": 85.0,
        "smash_factor": 1.367,
        "club": "6-iron",
        "profile_name": "Jordan",
        "launch_angle_vertical": 10.5,
        "launch_angle_horizontal": -1.1,
        "angle_source": "radar",
        "launch_angle_vertical_source": "radar",
        "spin_rpm": 6100.0,
        "spin_axis_deg": -2.0,
        "carry_spin_adjusted": 158.3,
        "estimated_carry_yards": 160.0,
        "club_angle_deg": -3.5,
        "club_path_deg": 1.2,
        "face_angle_deg": None,
        "dynamic_loft_deg": None,
        "readings": [1, 2, 3],
        "pipeline_ms": {"iwr6843": float("nan")},
    }
    shot.update(extra)
    return shot


def simulated_shot(number=2):
    return measured_shot(number, angle_source="mock", launch_angle_vertical_source="mock")


class FakePost:
    """Records what would go to Supabase; can fail or refuse on demand."""

    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail

    def __call__(self, config, table, rows, **_):
        if self.fail is not None:
            result = self.fail(table, rows)
            if result is not None:
                raise result
        self.calls.append((table, [row["id"] for row in rows]))


@pytest.fixture
def outbox(tmp_path):
    return Outbox(tmp_path / "supabase-outbox.jsonl")


# --- rows ---------------------------------------------------------------------


def test_session_row_keeps_its_uuid_and_only_small_facts():
    row = session_row(SESSION, CONFIG.device_id)

    assert row["id"] == SESSION["session_uuid"]
    assert row["device_id"] == CONFIG.device_id
    assert row["started_at"].startswith("2026-11-19T21:44:00")
    assert row["started_at"][-6] in "+-"  # an offset, from the Pi's own zone
    assert row["info"] == {"session_id": "20261119_214400", "mode": "mock", "app_version": "1.2.3"}


def test_a_session_without_a_uuid_gets_a_stable_one():
    entry = {"session_id": "20261108_160834", "ts": "2026-11-08T16:08:34"}

    assert session_row(entry, "d")["id"] == session_row(dict(entry), "d")["id"]
    assert uuid.UUID(session_row(entry, "d")["id"])


def test_shot_row_maps_the_measurements():
    row = shot_row(measured_shot(), SESSION["session_uuid"], CONFIG.device_id)

    assert row["session_id"] == SESSION["session_uuid"]
    assert row["shot_number"] == 1
    assert row["shot_at"].startswith("2026-11-19T21:45:11")
    assert row["ball_speed_mph"] == 116.2
    assert row["launch_v_deg"] == 10.5
    assert row["launch_h_deg"] == -1.1
    assert row["carry_yards"] == 158.3  # the spin-adjusted carry wins
    assert row["attack_angle_deg"] == -3.5
    assert row["club_path_deg"] == 1.2
    assert row["face_angle_deg"] is None
    assert row["source"] == "measured"
    assert row["launch_source"] == "radar"
    assert "readings" not in row["data"]
    assert row["data"]["pipeline_ms"] == {"iwr6843": None}  # NaN is not JSON
    json.dumps(row, allow_nan=False)


def test_shot_ids_are_stable_so_resends_are_stored_once():
    first = shot_row(measured_shot(), "s", "d")["id"]

    assert shot_row(measured_shot(), "s", "d")["id"] == first
    assert shot_row(measured_shot(2), "s", "d")["id"] != first
    assert shot_row(measured_shot(), "other-session", "d")["id"] != first


def test_bad_numbers_become_null():
    row = shot_row(
        measured_shot(
            ball_speed_mph=float("inf"),
            spin_rpm="fast",
            carry_spin_adjusted=None,
            smash_factor=True,
        ),
        "s",
        "d",
    )

    assert row["ball_speed_mph"] is None
    assert row["spin_rpm"] is None
    assert row["smash_factor"] is None
    assert row["carry_yards"] == 160.0  # falls back to the plain estimate


def test_simulated_shots_are_recognised():
    assert is_simulated(simulated_shot())
    assert not is_simulated(measured_shot())
    assert not is_simulated(
        measured_shot(angle_source="estimated", launch_angle_vertical_source="estimated")
    )


# --- config -------------------------------------------------------------------


def test_config_is_saved_private_and_loads_back(tmp_path):
    path = tmp_path / "supabase.json"
    CONFIG.save(path)

    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert CloudConfig.load(path) == CONFIG


def test_no_config_means_no_uploads(tmp_path):
    assert CloudConfig.load(tmp_path / "missing.json") is None
    assert cloud_shots.start_from_config(tmp_path / "missing.json") is None


def test_a_secret_key_is_refused(tmp_path):
    path = tmp_path / "supabase.json"
    CloudConfig(CONFIG.url, "sb_secret_abc", CONFIG.device_id, CONFIG.device_token).save(path)

    with pytest.raises(ValueError, match="publishable"):
        CloudConfig.load(path)


def test_a_broken_config_leaves_shots_on_the_device(tmp_path, caplog):
    path = tmp_path / "supabase.json"
    path.write_text("{not json")

    assert cloud_shots.start_from_config(path) is None
    assert "not usable" in caplog.text


def test_disabled_config_means_no_uploads(tmp_path):
    path = tmp_path / "supabase.json"
    path.write_text(json.dumps({**CONFIG.__dict__, "enabled": False}))

    assert CloudConfig.load(path) is None


def test_token_hash_matches_the_database_function():
    # golf_request_device(): encode(sha256(convert_to(token, 'UTF8')), 'hex')
    assert token_sha256("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


# --- the uploader -------------------------------------------------------------


def test_a_measured_shot_is_queued_with_its_session_then_sent(outbox):
    post = FakePost()
    cloud = CloudShots(CONFIG, outbox, post=post)

    cloud.observe(SESSION)
    assert outbox.pending() == []  # no shot yet: no session row
    cloud.observe(measured_shot())
    assert [item["table"] for item in outbox.pending()] == [SESSIONS, SHOTS]

    assert cloud.flush() == 0
    assert [table for table, _ in post.calls] == [SESSIONS, SHOTS]
    assert outbox.pending() == []
    assert cloud.sent == 2


def test_simulated_shots_and_empty_sessions_are_not_sent(outbox):
    cloud = CloudShots(CONFIG, outbox, post=FakePost())

    cloud.observe(SESSION)
    cloud.observe(simulated_shot())
    cloud.observe({"type": "sim_status", "ts": "x"})

    assert outbox.pending() == []


def test_the_session_goes_once_for_many_shots(outbox):
    cloud = CloudShots(CONFIG, outbox, post=FakePost())

    cloud.observe(SESSION)
    for number in (1, 2, 3):
        cloud.observe(measured_shot(number))

    assert [item["table"] for item in outbox.pending()] == [SESSIONS, SHOTS, SHOTS, SHOTS]


def test_a_shot_without_a_session_start_gets_one(outbox):
    cloud = CloudShots(CONFIG, outbox, post=FakePost())

    cloud.observe(measured_shot())

    tables = [item["table"] for item in outbox.pending()]
    assert tables == [SESSIONS, SHOTS]
    session, shot = (item["row"] for item in outbox.pending())
    assert shot["session_id"] == session["id"]


def test_offline_rows_wait_on_disk_and_survive_a_restart(outbox):
    offline = FakePost(fail=lambda table, rows: Unavailable("no network"))
    cloud = CloudShots(CONFIG, outbox, post=offline)
    cloud.observe(SESSION)
    cloud.observe(measured_shot())

    with pytest.raises(Unavailable):
        cloud.flush()
    assert len(outbox.pending()) == 2

    online = FakePost()
    restarted = CloudShots(CONFIG, Outbox(outbox.path), post=online)
    assert restarted.flush() == 0
    assert [table for table, _ in online.calls] == [SESSIONS, SHOTS]


def test_one_refused_row_never_blocks_the_rest(outbox):
    bad_id = shot_row(measured_shot(2), SESSION["session_uuid"], CONFIG.device_id)["id"]

    def refuse_bad(table, rows):
        if any(row["id"] == bad_id for row in rows):
            return Refused("check constraint")
        return None

    post = FakePost(fail=refuse_bad)
    cloud = CloudShots(CONFIG, outbox, post=post)
    cloud.observe(SESSION)
    for number in (1, 2, 3):
        cloud.observe(measured_shot(number))

    assert cloud.flush() == 0
    sent_shots = [ids[0] for table, ids in post.calls if table == SHOTS]
    assert bad_id not in sent_shots and len(sent_shots) == 2
    rejected = [json.loads(line) for line in outbox.rejected_path.read_text().splitlines()]
    assert [item["row"]["id"] for item in rejected] == [bad_id]


def test_a_line_cut_short_by_a_power_cut_is_skipped(outbox):
    cloud = CloudShots(CONFIG, outbox, post=FakePost())
    cloud.observe(SESSION)
    cloud.observe(measured_shot())
    with outbox.path.open("a") as handle:
        handle.write('{"table": "golf_shots", "row": {"id"')

    assert len(outbox.pending()) == 2
    assert cloud.flush() == 0


def test_the_background_thread_sends_and_stops(outbox):
    post = FakePost()
    cloud = CloudShots(CONFIG, outbox, post=post)
    cloud.start()
    try:
        cloud.observe(SESSION)
        cloud.observe(measured_shot())
        for _ in range(200):
            if not outbox.pending() and len(post.calls) == 2:
                break
            cloud.stop_event.wait(0.01)
    finally:
        cloud.stop()
        cloud.join(timeout=2)

    assert not cloud.is_alive()
    assert outbox.pending() == []


def test_the_background_thread_retries_after_an_outage(outbox):
    state = {"down": True}
    post = FakePost(fail=lambda table, rows: Unavailable("down") if state["down"] else None)
    cloud = CloudShots(CONFIG, outbox, post=post, retry_s=0.01, max_retry_s=0.02)
    cloud.observe(SESSION)
    cloud.observe(measured_shot())
    cloud.start()
    try:
        for _ in range(100):
            if cloud.last_error:
                break
            cloud.stop_event.wait(0.01)
        state["down"] = False
        for _ in range(300):
            if not outbox.pending():
                break
            cloud.stop_event.wait(0.01)
    finally:
        cloud.stop()
        cloud.join(timeout=2)

    assert outbox.pending() == []
    assert cloud.last_error is None


# --- HTTP ----------------------------------------------------------------------


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_post_rows_sends_the_device_token_and_ignores_duplicates():
    seen = {}

    def opener(request, timeout):
        seen["url"] = request.full_url
        seen["headers"] = {k.lower(): v for k, v in request.header_items()}
        seen["body"] = json.loads(request.data)
        return Reply(b"")

    post_rows(CONFIG, SHOTS, [{"id": "a"}], opener=opener)

    assert seen["url"] == "https://example.supabase.co/rest/v1/golf_shots?on_conflict=id"
    assert seen["headers"]["apikey"] == CONFIG.key
    assert seen["headers"]["x-openflight-device-token"] == CONFIG.device_token
    assert "authorization" not in seen["headers"]  # a publishable key goes on apikey alone
    assert seen["headers"]["prefer"] == "resolution=ignore-duplicates,return=minimal"
    assert seen["body"] == [{"id": "a"}]


@pytest.mark.parametrize(
    "code,kind",
    [
        (400, Refused),
        (409, Refused),
        (422, Refused),
        (401, Unavailable),
        (404, Unavailable),
        (429, Unavailable),
        (503, Unavailable),
    ],
)
def test_http_errors_are_sorted_into_refused_and_try_later(code, kind):
    def opener(request, timeout):
        raise urllib.error.HTTPError(request.full_url, code, "x", {}, io.BytesIO(b"detail"))

    with pytest.raises(kind):
        post_rows(CONFIG, SHOTS, [{"id": "a"}], opener=opener)


def test_no_network_is_try_later():
    def opener(request, timeout):
        raise urllib.error.URLError("no route")

    with pytest.raises(Unavailable):
        post_rows(CONFIG, SHOTS, [{"id": "a"}], opener=opener)


# --- the session log hook -------------------------------------------------------


def test_the_session_logger_hands_entries_to_listeners(tmp_path):
    seen = []
    log = SessionLogger(log_dir=tmp_path)
    log.add_listener(seen.append)
    log.start_session(mode="mock")
    log.end_session()

    assert [entry["type"] for entry in seen][:1] == ["session_start"]
    assert seen[0]["session_uuid"]


def test_a_failing_listener_never_breaks_the_log(tmp_path):
    def broken(entry):
        raise RuntimeError("boom")

    log = SessionLogger(log_dir=tmp_path)
    log.add_listener(broken)
    log.start_session(mode="mock")
    path = log.session_path
    log.end_session()

    assert "session_start" in path.read_text()


# --- backfill --------------------------------------------------------------------


def test_backfill_sends_measured_shots_from_logs(tmp_path, monkeypatch, capsys):
    log = tmp_path / "session_20261119_214400_range.jsonl"
    entries = [
        SESSION,
        measured_shot(1),
        simulated_shot(2),
        {"type": "sim_status"},
        measured_shot(3),
    ]
    log.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
    post = FakePost()
    CONFIG.save(tmp_path / "supabase.json")
    monkeypatch.setattr(cloud_shots, "CONFIG_PATH", tmp_path / "supabase.json")
    monkeypatch.setattr(cloud_shots, "OUTBOX_PATH", tmp_path / "outbox.jsonl")
    monkeypatch.setattr(cloud_shots, "post_rows", post)

    assert cloud_shots.main(["backfill", str(log)]) == 0

    out = capsys.readouterr().out
    assert "Queued 2 measured shot(s)" in out
    assert [table for table, _ in post.calls] == [SESSIONS, SHOTS]
    assert len(post.calls[1][1]) == 2


def test_link_prints_only_the_hash_and_saves_the_token_privately(tmp_path, monkeypatch, capsys):
    path = tmp_path / "supabase.json"
    monkeypatch.setattr(cloud_shots, "CONFIG_PATH", path)

    assert (
        cloud_shots.main(
            [
                "link",
                "--url",
                "https://x.supabase.co/",
                "--key",
                "sb_publishable_k",
                "--name",
                "garage-pi",
            ]
        )
        == 0
    )

    printed = json.loads(capsys.readouterr().out)
    saved = json.loads(path.read_text())
    assert printed["token_sha256"] == token_sha256(saved["device_token"])
    assert saved["device_token"] not in json.dumps(printed)
    assert printed["device_id"] == saved["device_id"]
    assert saved["url"] == "https://x.supabase.co"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    # A second link would orphan the first device: refused.
    assert cloud_shots.main(["link", "--url", "https://x.supabase.co", "--key", "k"]) == 1
