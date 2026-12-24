"""Ending the kiosk with SIGTERM, as systemd does, leaves a complete session log."""

import json
import os
import signal
import subprocess
import sys
import time
import urllib.request

import pytest

from tests.test_sim_delivery import _free_port, _until


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM kills outright on Windows")
def test_a_shot_still_waiting_is_in_the_log_after_sigterm(tmp_path):
    (tmp_path / "config").mkdir()
    gspro = {"type": "gspro", "enabled": True, "host": "127.0.0.1", "port": _free_port()}
    (tmp_path / "config" / "sim.json").write_text(json.dumps({"connectors": [gspro]}))
    web_port = _free_port()
    url = f"http://127.0.0.1:{web_port}"

    def call(path, payload=None):
        request = urllib.request.Request(
            url + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read())

    def answers():
        try:
            return call("/api/club")
        except OSError:
            return None

    def entries():
        logs = sorted((tmp_path / "openflight_sessions").glob("*.jsonl"))
        return [json.loads(line) for log in logs for line in log.read_text().splitlines()]

    server = subprocess.Popen(
        [sys.executable, "-m", "openflight.server", "--mock", "--sim", "--web-port", str(web_port)],
        cwd=tmp_path,
        env={**os.environ, "HOME": str(tmp_path)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        assert _until(answers, timeout=30)
        call(
            "/api/shots/measured",
            {
                "ball_speed_mph": 120,
                "launch_angle_vertical": 16,
                "vertical_component_std_deg": 1.0,
                "launch_angle_horizontal": 1,
                "horizontal_coherence": 0.95,
            },
        )
        time.sleep(0.5)  # handed to the connector just after the reply
        server.send_signal(signal.SIGTERM)
        assert server.wait(timeout=10) == 0
    finally:
        server.kill()
        server.wait()

    kinds = [entry["type"] for entry in entries()]
    assert [e["problem"] for e in entries() if e["type"] == "sim_problem"] == ["stopped"]
    assert kinds[-1] == "session_end"
