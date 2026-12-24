"""The Pi's own Wi-Fi: read from its file, and told only to the Pi's own screen."""

import re
import socket
from pathlib import Path

import pytest

from openflight import phone_link as phone_link_module, server as server_module
from openflight.hotspot import HOTSPOT_FILE, Hotspot, read_hotspot

SAVED = """OpenFlight hotspot (used when there is no home Wi-Fi)
Network:  OpenFlight
Password: stand:in-pass
Pi:       10.42.0.1
Sim computer: 10.42.0.10 (my-mac)
"""
INSTALLER = Path(__file__).parents[1] / "scripts/setup/network-fallback/install.sh"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / HOTSPOT_FILE).parent.mkdir(parents=True)
    (tmp_path / HOTSPOT_FILE).write_text(SAVED)
    return tmp_path


def on_network(monkeypatch, *addresses):
    monkeypatch.setattr(phone_link_module, "_route_address", lambda: addresses[0])
    monkeypatch.setattr(phone_link_module, "_interface_addresses", lambda: list(addresses))
    monkeypatch.setattr(socket, "gethostname", lambda: "openflight")


def ask(**environ):
    client = server_module.app.test_client()
    return client.get("/api/phone-link", base_url="http://0.0.0.0:8080", **environ)


def test_reads_what_the_installer_wrote(home):
    assert read_hotspot() == Hotspot("OpenFlight", "stand:in-pass", "10.42.0.1")


def test_the_installer_still_writes_the_lines_that_are_read():
    text = INSTALLER.read_text(encoding="utf-8")

    for name in ("Network", "Password", "Pi"):
        assert re.search(rf"^{name}:\s+\$", text, re.MULTILINE), name


def test_never_set_up_or_incomplete_is_none(tmp_path):
    assert read_hotspot(tmp_path / "none.txt") is None
    (tmp_path / "half.txt").write_text("Network: OpenFlight\nPi: 10.42.0.1\n")
    assert read_hotspot(tmp_path / "half.txt") is None


def test_the_password_stays_out_of_logs(home):
    assert "stand:in-pass" not in repr(read_hotspot())


def test_the_monitors_own_screen_learns_how_to_join(home, monkeypatch):
    on_network(monkeypatch, "10.42.0.1")

    response = ask()

    assert response.get_json()["wifi"] == {"ssid": "OpenFlight", "password": "stand:in-pass"}
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize(
    "caller",
    [
        {"environ_overrides": {"REMOTE_ADDR": "10.42.0.55"}},
        {"headers": {"X-Forwarded-For": "100.64.0.5"}},
        {"headers": {"Forwarded": "for=100.64.0.5"}},
    ],
    ids=["a phone", "through a proxy", "through a standard proxy"],
)
def test_nobody_else_is_told_the_password(home, monkeypatch, caller):
    on_network(monkeypatch, "10.42.0.1")

    response = ask(**caller)

    assert response.get_json()["available"] is True
    assert "wifi" not in response.get_json()
    assert "stand:in-pass" not in response.get_data(as_text=True)


def test_on_home_wifi_there_is_nothing_to_join(home, monkeypatch):
    on_network(monkeypatch, "192.168.1.23")

    assert "wifi" not in ask().get_json()


def test_the_hotspots_address_comes_first_when_there_is_a_cable_too(home, monkeypatch):
    on_network(monkeypatch, "192.168.1.23", "10.42.0.1")

    hosts = [url["host"] for url in ask().get_json()["urls"]]

    assert hosts == ["10.42.0.1", "192.168.1.23", "openflight.local"]


@pytest.mark.parametrize(
    "path", ["/api/shots/measured", "/api/shots/measuring", "/api/rig-setup/observation"]
)
def test_a_proxy_on_this_device_cannot_post_as_the_recorder(path):
    client = server_module.app.test_client()

    response = client.post(path, json={}, headers={"X-Forwarded-For": "100.64.0.5"})

    assert response.status_code == 403
