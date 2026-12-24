"""The swing recorder's live camera view for the kiosk, and its wait for a silent radar.

The recorder owns the camera, so the kiosk's Camera tab gets its picture from
the recorder's loopback preview server (``--preview-port``) through
``--recorder-camera-url``. When the TI radar does not answer after a power-on,
the recorder waits (and the kiosk asks for the radar's RESET) instead of
exiting into a systemd restart loop.
"""

import importlib.util
import json
import socket
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from openflight import server as server_module
from openflight.measuring_status import NO_RADAR, READY, MeasuringStatus, parse_report

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "hardware-test" / "camera_motion_capture.py"
)
spec = importlib.util.spec_from_file_location("camera_motion_capture_live_view", SCRIPT)
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)

JPEG = b"\xff\xd8fake-jpeg\xff\xd9"


class FakeRuntime:
    def __init__(self, jpeg=JPEG):
        self.jpeg = jpeg

    def capture_preview_jpeg(self):
        return self.jpeg

    def exposure_quality(self):
        return {"sample_available": True, "status": "good", "median": 110.0}

    def auto_exposure_status(self):
        return {"enabled": True, "status": "ready", "exposure_us": 1000, "gain": 20.0}


class FakeKioskStatus:
    def __init__(self):
        self.reports = []

    def no_radar(self):
        self.reports.append("no_radar")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def preview():
    server = recorder.PreviewServer(FakeRuntime(), 0)
    server.start()
    yield server
    server.close()


# --- waiting for the radar -------------------------------------------------


def wait_args(port=None, retry_s=3.0):
    return SimpleNamespace(iwr6843_port=port, radar_retry_s=retry_s)


def test_a_given_port_is_used_without_detecting():
    detect_calls = []

    port = recorder.wait_for_radar(
        wait_args(port="/dev/ttyUSB0"), None, detect=lambda: detect_calls.append(1)
    )

    assert port == "/dev/ttyUSB0"
    assert detect_calls == []


def test_an_answering_radar_is_used_at_once_and_quietly():
    lines, sleeps, kiosk = [], [], FakeKioskStatus()

    port = recorder.wait_for_radar(
        wait_args(), kiosk, detect=lambda: "/dev/ttyUSB0", sleep=sleeps.append, log=lines.append
    )

    assert port == "/dev/ttyUSB0"
    assert sleeps == [] and lines == [] and kiosk.reports == []


def test_a_silent_radar_is_waited_for_and_the_kiosk_asks_for_reset_once():
    answers = iter([None, None, None, "/dev/ttyUSB0"])
    lines, sleeps, kiosk = [], [], FakeKioskStatus()
    clock = iter([0.0, 9.0])

    port = recorder.wait_for_radar(
        wait_args(retry_s=3.0),
        kiosk,
        detect=lambda: next(answers),
        sleep=sleeps.append,
        clock=lambda: next(clock),
        log=lines.append,
    )

    assert port == "/dev/ttyUSB0"
    assert sleeps == [3.0, 3.0, 3.0]
    assert kiosk.reports == ["no_radar"]  # once; the status thread repeats it as a heartbeat
    assert len(lines) == 2
    assert "press RESET on the red radar board" in lines[0]
    assert lines[1] == "TI radar answered on /dev/ttyUSB0 after 9 s"


def test_the_retry_never_spins_faster_than_half_a_second():
    answers = iter([None, "/dev/ttyUSB1"])
    sleeps = []

    recorder.wait_for_radar(
        wait_args(retry_s=0.0),
        None,
        detect=lambda: next(answers),
        sleep=sleeps.append,
        log=lambda _: None,
    )

    assert sleeps == [0.5]


def test_the_kiosk_status_reporter_sends_no_radar():
    posted = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    def opener(request, timeout):
        posted.append(json.loads(request.data))
        return Response()

    reporter = recorder.KioskStatus("http://127.0.0.1:8080/api/shots/measuring", opener=opener)
    reporter.start()
    reporter.no_radar()
    reporter.close()

    assert posted[0] == {"state": "no_radar"}
    assert posted[-1] == {"state": "offline"}


def test_the_recorder_waits_before_making_its_session_folder(tmp_path, monkeypatch):
    """A recorder stuck waiting leaves no empty session folders behind."""

    class Stop(Exception):
        pass

    def stop_after_wait(args, kiosk_status):
        assert list(tmp_path.iterdir()) == []
        raise Stop

    monkeypatch.setattr(recorder, "wait_for_radar", stop_after_wait)
    with pytest.raises(Stop):
        recorder.main(["--iwr6843", "--trigger", "sound", "--outdir", str(tmp_path)])
    assert list(tmp_path.iterdir()) == []


def test_ctrl_c_while_waiting_exits_cleanly(tmp_path, monkeypatch):
    def interrupted(args, kiosk_status):
        raise KeyboardInterrupt

    monkeypatch.setattr(recorder, "wait_for_radar", interrupted)

    assert recorder.main(["--iwr6843", "--trigger", "sound", "--outdir", str(tmp_path)]) == 0
    assert list(tmp_path.iterdir()) == []


def test_a_camera_triggered_recorder_does_not_wait_for_the_ti(tmp_path, monkeypatch):
    """2026-12-23: 18 minutes of nothing while the TI waited for RESET. The camera
    and the OPS243 now start at once; the TI comes up in the background."""

    def must_not_wait(*_args, **_kwargs):
        raise AssertionError("a camera-triggered recorder must not block on the TI")

    class Started(Exception):
        pass

    seen = {}

    def supervise(args, session_dir, kiosk_status, **_kwargs):
        seen["session_dir"] = session_dir
        raise Started

    monkeypatch.setattr(recorder, "wait_for_radar", must_not_wait)
    monkeypatch.setattr(recorder, "supervise_radar", supervise)
    with pytest.raises(Started):
        recorder.main(["--iwr6843", "--trigger", "ball", "--outdir", str(tmp_path)])
    assert seen["session_dir"].parent == tmp_path


def test_supervise_radar_reports_the_ti_state_to_the_kiosk(tmp_path):
    kiosk = recorder.KioskStatus("http://127.0.0.1:1/api/shots/measuring")
    args = recorder.parse_args(["--iwr6843", "--ti-power-cycle", "off"])

    switch, _calibration, supervisor = recorder.supervise_radar(
        args, tmp_path, kiosk, detect=lambda: None, make_monitor=lambda _port: None
    )

    assert kiosk.ti_radar_state() == "restarting"
    assert supervisor.power.method == "off"
    assert supervisor.ask_reset_after == 6
    assert not switch.live
    switch.stop()


def test_the_kiosk_status_reporter_sends_the_ti_state_and_refreshes():
    posted = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    def opener(request, timeout):
        posted.append(json.loads(request.data))
        return Response()

    state = {"ti": "restarting"}
    reporter = recorder.KioskStatus("http://127.0.0.1:8080/api/shots/measuring", opener=opener)
    reporter.ti_radar_state = lambda: state["ti"]
    reporter.start()
    reporter.ready()
    deadline = time.monotonic() + 2
    while len(posted) < 1 and time.monotonic() < deadline:
        time.sleep(0.01)
    state["ti"] = "ok"
    reporter.refresh()
    reporter.close()

    assert posted[0] == {"state": "ready", "ti_radar": "restarting"}
    assert posted[1] == {"state": "ready", "ti_radar": "ok"}
    assert posted[-1] == {"state": "offline"}


def test_ti_radar_is_parsed_and_reaches_the_screen():
    assert parse_report({"state": "ready", "ti_radar": "needs_reset"})["ti_radar"] == "needs_reset"
    with pytest.raises(ValueError, match="ti_radar"):
        parse_report({"state": "ready", "ti_radar": "on fire"})
    seen = []
    status = MeasuringStatus(seen.append)
    try:
        status.report(READY, ti_radar="restarting")
        status.report(READY, ti_radar="restarting")  # heartbeat
        status.report(READY, ti_radar="needs_reset")
        status.report(READY)
    finally:
        status.stop()

    assert seen == [
        {"state": "ready", "ti_radar": "restarting"},
        {"state": "ready", "ti_radar": "needs_reset"},
        {"state": "ready"},
    ]


# --- the recorder's preview server ----------------------------------------


def fetch(url):
    try:
        with urllib.request.urlopen(url, timeout=3) as reply:
            return reply.status, reply.headers, reply.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def test_preview_server_sends_the_latest_frame(preview):
    status, headers, body = fetch(f"http://127.0.0.1:{preview.port}/preview.jpg?t=123")

    assert status == 200
    assert headers["Content-Type"] == "image/jpeg"
    assert headers["Cache-Control"] == "no-store"
    assert body == JPEG


def test_watching_the_picture_leaves_the_camera_alone_during_a_swing():
    runtime = FakeRuntime()
    runtime.capture_busy = False
    server = recorder.PreviewServer(runtime, 0)
    server.start()
    url = f"http://127.0.0.1:{server.port}/preview.jpg"
    try:
        assert fetch(url)[2] == JPEG
        runtime.jpeg = b"next"
        runtime.capture_busy = True
        assert fetch(url)[2] == JPEG  # the last picture again: nothing encoded
        runtime.capture_busy = False
        assert fetch(url)[2] == b"next"
    finally:
        server.close()


def test_preview_server_sends_exposure_with_auto_exposure(preview):
    status, _, body = fetch(f"http://127.0.0.1:{preview.port}/exposure-quality")

    assert status == 200
    payload = json.loads(body)
    assert payload["status"] == "good"
    assert payload["auto_exposure"]["status"] == "ready"


def test_preview_server_says_503_before_the_first_frame():
    server = recorder.PreviewServer(FakeRuntime(jpeg=None), 0)
    server.start()
    try:
        status, _, _ = fetch(f"http://127.0.0.1:{server.port}/preview.jpg")
    finally:
        server.close()

    assert status == 503


def test_preview_server_knows_only_its_two_paths(preview):
    status, _, _ = fetch(f"http://127.0.0.1:{preview.port}/etc/passwd")

    assert status == 404


def test_preview_server_listens_on_loopback_only(preview):
    assert preview.httpd.server_address[0] == "127.0.0.1"


def test_a_busy_preview_port_does_not_stop_the_recorder(capsys):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]

        server = recorder.start_preview_server(FakeRuntime(), port)

    assert server is None
    assert "Camera preview for the kiosk unavailable" in capsys.readouterr().out


def test_preview_port_zero_turns_it_off():
    assert recorder.start_preview_server(FakeRuntime(), 0) is None


# --- the kiosk passes the Camera tab's requests on --------------------------


@pytest.fixture
def kiosk(monkeypatch):
    status = MeasuringStatus(lambda payload: None)
    monkeypatch.setattr(server_module, "measuring_status", status)
    monkeypatch.setattr(server_module, "camera_capture_runtime", None)
    yield SimpleNamespace(client=server_module.app.test_client(), status=status)
    status.stop()


def test_kiosk_shows_the_recorders_picture(kiosk, preview, monkeypatch):
    monkeypatch.setattr(server_module, "recorder_camera_url", f"http://127.0.0.1:{preview.port}")

    response = kiosk.client.get("/api/camera/preview.jpg?t=1")

    assert response.status_code == 200
    assert response.mimetype == "image/jpeg"
    assert response.headers["X-Camera-Source"] == "recorder"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.data == JPEG


def test_kiosk_passes_on_the_recorders_exposure(kiosk, preview, monkeypatch):
    monkeypatch.setattr(server_module, "recorder_camera_url", f"http://127.0.0.1:{preview.port}/")

    response = kiosk.client.get("/api/camera/exposure-quality")

    assert response.status_code == 200
    assert response.get_json()["auto_exposure"]["status"] == "ready"


def test_kiosk_says_the_recorder_is_not_running(kiosk, monkeypatch):
    monkeypatch.setattr(server_module, "recorder_camera_url", f"http://127.0.0.1:{free_port()}")

    response = kiosk.client.get("/api/camera/preview.jpg")

    assert response.status_code == 503
    assert response.headers["X-Camera-Source"] == "recorder"
    assert response.get_json()["reason"] == "recorder_offline"
    assert "not running" in response.get_json()["error"]


def test_kiosk_asks_for_the_radar_reset_while_the_recorder_waits(kiosk, monkeypatch):
    monkeypatch.setattr(server_module, "recorder_camera_url", f"http://127.0.0.1:{free_port()}")
    kiosk.status.report(NO_RADAR)

    response = kiosk.client.get("/api/camera/preview.jpg")

    assert response.status_code == 503
    payload = response.get_json()
    assert payload["reason"] == "radar_not_answering"
    assert "Press RESET on the red radar board" in payload["error"]


def test_kiosk_says_the_camera_is_starting_before_its_first_frame(kiosk, monkeypatch):
    server = recorder.PreviewServer(FakeRuntime(jpeg=None), 0)
    server.start()
    monkeypatch.setattr(server_module, "recorder_camera_url", f"http://127.0.0.1:{server.port}")
    try:
        response = kiosk.client.get("/api/camera/preview.jpg")
    finally:
        server.close()

    assert response.status_code == 503
    assert response.get_json()["reason"] == "camera_starting"


def test_without_a_recorder_url_the_camera_tab_stays_unavailable(kiosk, monkeypatch):
    monkeypatch.setattr(server_module, "recorder_camera_url", None)

    assert kiosk.client.get("/api/camera/preview.jpg").status_code == 404
    assert kiosk.client.get("/api/camera/exposure-quality").status_code == 404


# --- the no_radar state -----------------------------------------------------


def test_no_radar_is_a_state_the_recorder_may_report():
    assert parse_report({"state": "no_radar"}) == {
        "state": "no_radar",
        "result": None,
        "expected_s": None,
    }


def test_no_radar_reaches_the_screen_and_ready_replaces_it():
    seen = []
    status = MeasuringStatus(seen.append)
    try:
        status.report(NO_RADAR)
        status.report(NO_RADAR)  # a heartbeat: not news
        status.report(READY)
    finally:
        status.stop()

    assert seen == [{"state": "no_radar"}, {"state": "ready"}]
