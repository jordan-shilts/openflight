"""The screen hears about a filling card early, and only when something changed."""

from pathlib import Path
from types import SimpleNamespace

import openflight.server as server_module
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
