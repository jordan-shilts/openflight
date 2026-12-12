"""The kiosk's side of "Square & level": /api/camera-aim and Set straight for both sensors.

The kiosk passes Setup's live aim check on to the swing recorder (which owns
the camera and the tilt sensor), and its "Set straight line" button now sets
the radar's zero and the camera's straight line in one tap.
"""

from __future__ import annotations

import importlib.util
import socket
from pathlib import Path

import pytest

from openflight import server as server_module
from openflight.rig_setup import RigSetupStore

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "hardware-test" / "camera_motion_capture.py"
)
spec = importlib.util.spec_from_file_location("camera_motion_capture_aim_api", SCRIPT)
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)

REPORT = {"status": "moved", "verdict": "moved", "bump_deg": -10.17, "level": None}


class FakeAimCheck:
    def __init__(self, answer=(200, {"ok": True, "target_yaw_deg": 2.5, "swings": 3})):
        self.answer = answer
        self.sets = 0

    def report(self):
        return dict(REPORT)

    def set_straight(self):
        self.sets += 1
        return self.answer


class Runtime:
    def latest_frame(self):
        return None


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def store(tmp_path, monkeypatch):
    rig = RigSetupStore(tmp_path / "rig.json")
    monkeypatch.setattr(server_module, "rig_setup_store", rig)
    monkeypatch.setattr(server_module, "iwr6843_runtime", None)
    monkeypatch.setattr(server_module.socketio, "emit", lambda *_args, **_kwargs: None)
    return rig


@pytest.fixture
def client():
    return server_module.app.test_client()


@pytest.fixture
def recorder_with(monkeypatch):
    servers = []

    def start(check):
        server = recorder.PreviewServer(Runtime(), 0, aim_check=check)
        server.start()
        servers.append(server)
        monkeypatch.setattr(server_module, "recorder_camera_url", f"http://127.0.0.1:{server.port}")
        return check

    yield start
    for server in servers:
        server.close()


def ready_for_radar_straight(store):
    for phase in (-0.80, -0.78, -0.82):
        store.observe_horizontal_phase(phase)


# --- GET /api/camera-aim ----------------------------------------------------------------------


def test_the_kiosk_passes_on_the_recorders_aim(client, recorder_with):
    recorder_with(FakeAimCheck())
    response = client.get("/api/camera-aim")
    assert response.status_code == 200
    assert response.get_json() == REPORT
    assert response.headers["Cache-Control"] == "no-store"


def test_the_aim_check_says_when_the_recorder_is_not_running(client, monkeypatch):
    monkeypatch.setattr(server_module, "recorder_camera_url", f"http://127.0.0.1:{free_port()}")
    response = client.get("/api/camera-aim")
    assert response.status_code == 503
    assert response.get_json()["reason"] == "recorder_offline"


def test_the_aim_check_without_a_recorder_url(client, monkeypatch):
    monkeypatch.setattr(server_module, "recorder_camera_url", None)
    response = client.get("/api/camera-aim")
    assert response.status_code == 503
    assert response.get_json()["reason"] == "no_recorder"


def test_a_recorder_without_the_camera_launch_is_passed_on(client, monkeypatch):
    server = recorder.PreviewServer(Runtime(), 0)
    server.start()
    monkeypatch.setattr(server_module, "recorder_camera_url", f"http://127.0.0.1:{server.port}")
    try:
        response = client.get("/api/camera-aim")
    finally:
        server.close()
    assert response.status_code == 503
    assert response.get_json()["reason"] == "camera_launch_off"


# --- Set straight: radar and camera in one tap ------------------------------------------------


def test_set_straight_sets_the_radar_and_the_camera(store, client, recorder_with):
    ready_for_radar_straight(store)
    store.observe_camera_aim("moved")
    check = recorder_with(FakeAimCheck())

    response = client.post("/api/rig-setup", json={"straight_line": "set"})

    assert response.status_code == 200
    body = response.get_json()
    assert body["straight_line"]["set"] is True
    assert check.sets == 1
    assert body["straight_result"]["radar"] == {"ok": True}
    assert body["straight_result"]["camera"]["ok"] is True
    assert body["camera_aim"] == "set"  # the moved banner goes at once


def test_the_radar_is_set_even_when_the_recorder_is_down(store, client, monkeypatch):
    ready_for_radar_straight(store)
    store.observe_camera_aim("moved")
    monkeypatch.setattr(server_module, "recorder_camera_url", f"http://127.0.0.1:{free_port()}")

    response = client.post("/api/rig-setup", json={"straight_line": "set"})

    assert response.status_code == 200
    body = response.get_json()
    assert body["straight_line"]["set"] is True
    assert body["straight_result"]["camera"]["ok"] is False
    assert body["straight_result"]["camera"]["reason"] == "recorder_offline"
    assert body["camera_aim"] is None  # acted on; the next swing says


def test_the_camera_is_set_even_before_the_radar_has_its_shots(store, client, recorder_with):
    recorder_with(FakeAimCheck())

    response = client.post("/api/rig-setup", json={"straight_line": "set"})

    assert response.status_code == 200
    body = response.get_json()
    assert body["straight_line"]["set"] is False
    assert body["straight_result"]["radar"]["ok"] is False
    assert "3 shots" in body["straight_result"]["radar"]["error"]
    assert body["straight_result"]["camera"]["ok"] is True
    assert body["camera_aim"] == "set"


def test_when_neither_can_be_set_both_reasons_come_back(store, client, recorder_with):
    refused = {"ok": False, "reason": "too_few_swings", "needed": 2, "error": "hit 2 more"}
    recorder_with(FakeAimCheck((409, refused)))

    response = client.post("/api/rig-setup", json={"straight_line": "set"})

    assert response.status_code == 400
    body = response.get_json()
    assert "3 shots" in body["error"]
    assert body["straight_result"]["camera"] == refused


def test_clearing_the_straight_line_leaves_the_camera_alone(store, client, recorder_with):
    check = recorder_with(FakeAimCheck())
    response = client.post("/api/rig-setup", json={"straight_line": "clear"})
    assert response.status_code == 200
    assert check.sets == 0
    assert "straight_result" not in response.get_json()


def test_without_a_recorder_set_straight_is_the_radar_alone(store, client, monkeypatch, tmp_path):
    monkeypatch.setattr(server_module, "recorder_camera_url", None)
    ready_for_radar_straight(store)
    response = client.post("/api/rig-setup", json={"straight_line": "set"})
    assert response.status_code == 200
    assert "straight_result" not in response.get_json()
    too_early = RigSetupStore(tmp_path / "other.json")
    monkeypatch.setattr(server_module, "rig_setup_store", too_early)
    assert client.post("/api/rig-setup", json={"straight_line": "set"}).status_code == 400
