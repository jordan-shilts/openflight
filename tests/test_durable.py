"""Files reach the card right away (openflight.durable)."""

from __future__ import annotations

import json
import threading

from openflight import durable
from openflight.session_logger import SessionLogger


def test_a_folder_syncs_its_files_itself_and_its_parent(tmp_path, monkeypatch):
    clip = tmp_path / "camera_001"
    clip.mkdir()
    (clip / "frames.npz").write_bytes(b"frames")
    (clip / "metadata.json").write_text("{}")
    opened = []
    real_open = durable.os.open

    def spy(path, flags):
        opened.append(str(path))
        return real_open(path, flags)

    monkeypatch.setattr(durable.os, "open", spy)

    assert durable.sync_now(clip)
    assert sorted(opened) == sorted(
        map(str, [clip / "frames.npz", clip / "metadata.json", clip, tmp_path])
    )


def test_a_missing_file_is_reported_not_raised(tmp_path):
    assert durable.sync_now(tmp_path / "gone" / "frames.npz") is False


def test_background_sync_never_holds_the_caller_and_syncs_a_repeat_once():
    release = threading.Event()
    started = threading.Event()
    synced = []

    def slow(path):
        started.set()
        release.wait(5.0)
        synced.append(path.name)

    background = durable.BackgroundSync(slow)
    background.add("a")
    assert started.wait(5.0)
    background.add("log")
    background.add("log")
    assert synced == []

    release.set()
    assert background.wait(5.0)
    assert synced == ["a", "log"]


def test_a_failing_sync_does_not_stop_the_next():
    synced = []

    def sync(path):
        if path.name == "bad":
            raise RuntimeError("card")
        synced.append(path.name)

    background = durable.BackgroundSync(sync)
    background.add("bad")
    background.add("good")

    assert background.wait(5.0)
    assert synced == ["good"]


def test_every_session_log_entry_is_sent_to_the_card(tmp_path, monkeypatch):
    synced = []
    monkeypatch.setattr("openflight.session_logger.sync_soon", synced.append)
    logger = SessionLogger(log_dir=tmp_path)
    logger.start_session()
    path = logger.session_path
    before = len(synced)

    logger._write_entry("note", {"value": 1})

    assert synced[before:] == [path]
    with open(path, encoding="utf-8") as handle:
        assert json.loads(handle.readlines()[-1])["value"] == 1
