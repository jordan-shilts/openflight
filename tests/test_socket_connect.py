"""A screen that opens or reloads is told how things stand, over a real Socket.IO connection."""

import pytest

from openflight import server as server_module
from openflight.measuring_status import NO_RADAR, OFFLINE


@pytest.fixture
def no_radar():
    server_module.measuring_status.report(NO_RADAR)
    yield
    server_module.measuring_status.report(OFFLINE)


def test_a_new_screen_hears_what_was_sent_while_it_connected(no_radar, monkeypatch):
    monkeypatch.setattr(server_module, "monitor", server_module.MockLaunchMonitor())
    monkeypatch.setattr(server_module, "mock_mode", True)

    client = server_module.socketio.test_client(server_module.app)
    received = {message["name"]: message["args"][0] for message in client.get_received()}
    client.disconnect()

    # The recorder only reports changes, so this is the one chance to warn about the radar.
    assert received["measuring_status"] == {"state": "no_radar"}
    assert received["session_state"]["mock_mode"] is True
    assert {"profiles", "club_changed"} <= received.keys()
