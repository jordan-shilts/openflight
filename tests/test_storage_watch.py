"""The screen hears about a filling card early, and only when something changed."""

import itertools
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import openflight.server as server_module
from openflight import cloud_shots, storage_watch
from openflight.storage_watch import LOW_FREE_BYTES, StorageWatch, storage_status

GB = 1_000_000_000


def watch_with(readings):
    published = []
    values = iter(readings)
    watch = StorageWatch(Path("."), published.append, free_bytes=lambda _path: next(values))
    for _ in readings:
        watch.check_once()
    return watch, published


def test_warns_with_many_swings_still_to_go():
    status = storage_status(LOW_FREE_BYTES - 1)
    assert status["low"] is True
    assert status["swings_left"] > 1000


def test_plenty_of_space_says_nothing():
    _, published = watch_with([65 * GB, 64 * GB, 63 * GB])
    assert published == []


def test_publishes_low_changes_and_recovery_once_each():
    _, published = watch_with([65 * GB, 19 * GB, 19 * GB, 12 * GB, 60 * GB, 59 * GB])
    assert [(s["low"], s["free_gb"]) for s in published] == [
        (True, 19.0),
        (True, 12.0),
        (False, 60.0),
    ]


def test_unreadable_card_keeps_the_last_answer():
    watch, published = watch_with([19 * GB])

    def fail(_path):
        raise OSError("gone")

    watch._free_bytes = fail
    watch.check_once()
    assert watch.status["low"] is True
    assert len(published) == 1


def test_a_connecting_screen_gets_the_standing_warning(monkeypatch):
    sent = []
    monkeypatch.setattr(
        server_module, "storage_watch", SimpleNamespace(status=storage_status(5 * GB))
    )
    monkeypatch.setattr(server_module.socketio, "emit", lambda *a, **k: sent.append((a, k)))
    server_module._send_storage_status(to="client")
    assert sent == [(("storage_status", storage_status(5 * GB)), {"to": "client"})]


def test_a_reading_near_the_limit_does_not_come_and_go():
    _, published = watch_with([19.9 * GB, 20.1 * GB, 19.9 * GB, 22 * GB, 20.1 * GB])
    assert [s["low"] for s in published] == [True, True, True, False]


def test_a_full_card_has_room_for_no_swings():
    assert storage_status(0) == {"low": True, "free_gb": 0.0, "swings_left": 0}


def test_the_watch_outlives_a_failed_check(monkeypatch):
    monkeypatch.setattr(storage_watch, "CHECK_INTERVAL_S", 0.01)
    published = threading.Event()
    calls = []

    def publish(status):
        calls.append(status)
        if len(calls) == 1:
            raise RuntimeError("no screen")
        published.set()

    free = itertools.count(19 * GB, -GB)
    watch = StorageWatch(Path("."), publish, free_bytes=lambda _path: next(free))
    watch.start()
    try:
        assert published.wait(5)
    finally:
        watch.stop()
    assert not watch._thread.is_alive()


def test_stopping_does_not_wait_for_the_next_check():
    checked = threading.Event()

    def free(_path):
        checked.set()
        return 60 * GB

    watch = StorageWatch(Path("."), lambda _status: None, free_bytes=free)
    watch.start()
    assert checked.wait(5)
    started = time.monotonic()
    watch.stop()
    assert time.monotonic() - started < 1
    assert not watch._thread.is_alive()


@pytest.mark.parametrize("flags, watched", [([], [Path.home()]), (["--no-logging"], [])])
def test_space_is_watched_only_while_something_is_recorded(monkeypatch, flags, watched):
    started = []
    monkeypatch.setattr(sys, "argv", ["openflight-server", "--mock", "--no-air-meter", *flags])
    monkeypatch.setattr(server_module, "start_storage_watch", started.append)
    monkeypatch.setattr(server_module, "start_monitor", lambda **kwargs: None)
    monkeypatch.setattr(server_module, "init_session_logger", lambda **kwargs: None)
    monkeypatch.setattr(cloud_shots, "start_from_config", lambda: None)
    monkeypatch.setattr(server_module, "_cleanup_hardware_for_shutdown", lambda: None)
    monkeypatch.setattr(server_module.socketio, "run", lambda *args, **kwargs: None)
    server_module.main()
    assert started == watched
