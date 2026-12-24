"""Stand-in phones for tests: Socket.IO and HTTP clients with an address of their own."""

from pathlib import Path

import pytest

OWN_SCREEN = "127.0.0.1"
PHONE = "192.168.1.50"


class Phone:
    """One browser: what it posts and its live connection share an address and cookies."""

    def __init__(self, server_module, address=PHONE):
        self._server = server_module
        self.http = server_module.app.test_client()
        self.http.environ_base["REMOTE_ADDR"] = address
        self.socket = None

    def connect(self):
        self.socket = self._server.socketio.test_client(
            self._server.app, flask_test_client=self.http
        )
        return self

    def emit(self, *args, **kwargs):
        return self.socket.emit(*args, **kwargs)

    def heard(self, event):
        """Every payload of this event since the last look; other events are dropped."""
        return [got["args"][0] for got in self.socket.get_received() if got["name"] == event]


@pytest.fixture
def phones(monkeypatch, tmp_path):
    """Make phones that connect to the server; Flask-SocketIO's patches are undone after."""
    # Imported here, so conftest does not load the server for every test.
    from openflight import server as server_module  # pylint: disable=import-outside-toplevel

    sio = server_module.socketio.server
    monkeypatch.setattr(sio, "_send_packet", sio._send_packet)  # pylint: disable=protected-access
    monkeypatch.setattr(sio, "_send_eio_packet", sio._send_eio_packet)  # pylint: disable=protected-access
    monkeypatch.setattr(sio, "async_handlers", sio.async_handlers)
    monkeypatch.setattr(sio.eio, "async_handlers", sio.eio.async_handlers)
    # An owner's phone may change settings, so what the server opens on first use is
    # opened in a home of the test's own, never in that of whoever runs the tests.
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(server_module, "rig_setup_store", None)
    monkeypatch.setattr(server_module, "profile_store", None)
    monkeypatch.setattr(server_module, "trusted_phones", None)
    monkeypatch.setattr(server_module, "active_club", server_module.ClubType.DRIVER)
    monkeypatch.setattr(server_module, "active_club_from_sim", False)
    monkeypatch.setattr(server_module, "mock_mode", True)
    monkeypatch.setattr(server_module, "last_sim_player", None)
    made = []

    def make(address=PHONE, connect=True):
        phone = Phone(server_module, address)
        made.append(phone)
        return phone.connect() if connect else phone

    yield make
    for phone in made:
        if phone.socket is not None and phone.socket.is_connected():
            phone.socket.disconnect()
