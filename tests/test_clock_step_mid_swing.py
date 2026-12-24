"""A wall-clock step mid-swing never splits or re-dates the swing.

The Pi has no RTC battery: a client time, or NTP once the Pi reaches the
internet, can step the wall clock at any moment, mid-swing included (the
clock-busy file only holds back our own set-clock wrapper, never
systemd-timesyncd). So every echo check, wait and age is timed on
``time.monotonic()``; the swing's wall stamp is read once, at the trigger, and
carried to every part; and the kiosk dates the posted shot from the swing's
monotonic age, so it lands at the strike on the kiosk's clock as it now reads.
"""

import importlib.util
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from openflight.iwr6843.monitor import IWR6843CaptureMonitor
from openflight.measured_shot import parse_measured_shot
from tests.test_camera_motion_capture_sound import FakeGate, FakeRadar, _config
from tests.test_measured_shot_sources import post, recorded, rig  # noqa: F401  (fixtures)

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "hardware-test" / "camera_motion_capture.py"
)
spec = importlib.util.spec_from_file_location("camera_motion_capture_clock_mid_swing", SCRIPT)
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)

ONE_HOUR_S = 3600.0


def _step_wall(monkeypatch, offset_s: float) -> None:
    """Step the wall clock (``time.time``) by ``offset_s``; monotonic is untouched."""
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + offset_s)


@pytest.fixture
def ti_monitor(tmp_path):
    FakeGate.instances.clear()
    monitor = IWR6843CaptureMonitor(
        config_path=_config(tmp_path),
        output_dir=tmp_path / "dumps",
        radar=FakeRadar(),
        button_factory=FakeGate,
    )
    monitor.start(armed=True)
    yield monitor
    monitor.stop()


@pytest.mark.parametrize("step_s", [ONE_HOUR_S, -ONE_HOUR_S])
def test_a_step_between_the_trigger_and_the_post_leaves_one_swing_one_shot(
    monkeypatch, ti_monitor, recorded, step_s  # noqa: F811
):
    stamp = time.time()
    assert ti_monitor.notify_trigger(stamp) is True
    # NTP steps the clock while the dump is on its way
    _step_wall(monkeypatch, step_s)
    capture = ti_monitor.capture_for_shot(stamp, timeout_s=2.0)
    assert capture is not None and capture.valid
    # one swing: every stamp is the trigger's, read once
    assert capture.trigger_timestamp == stamp
    assert 0.0 <= capture.completed_timestamp - capture.trigger_timestamp < 2.0
    assert 0.0 <= capture.dump_duration_s < 2.0
    assert ti_monitor.capture_for_shot(None, timeout_s=0.3) is None
    # the time it sat queued is not the step either
    assert recorder.RadarWorker.Stages(capture).seconds["queued"] < 2.0
    age = recorder.swing_age_s(capture)
    assert age is not None and 0.0 <= age < 2.0
    # one shot, dated at the strike on the kiosk's clock as it reads now
    before = datetime.now()
    response = post({"ball_speed_mph": 120.0, "swing_age_s": age})
    assert response.status_code == 201, response.get_json()
    assert len(recorded) == 1
    struck = recorded[0].timestamp
    assert before - timedelta(seconds=age + 1.0) <= struck <= datetime.now()


def test_the_kiosk_dates_a_posted_swing_at_its_strike(recorded):  # noqa: F811
    before = datetime.now()
    response = post({"ball_speed_mph": 120.0, "swing_age_s": 4.0})
    assert response.status_code == 201, response.get_json()
    struck = recorded[0].timestamp
    assert before - timedelta(seconds=4.5) <= struck <= datetime.now() - timedelta(seconds=3.5)


def test_a_swing_age_out_of_bounds_counts_as_now():
    """The age only dates and files the shot: a bad one never costs a real strike."""
    assert parse_measured_shot({"ball_speed_mph": 120.0, "swing_age_s": -1.0}).swing_age_s == 0.0
    assert parse_measured_shot({"ball_speed_mph": 120.0}).swing_age_s == 0.0


def test_a_camera_trigger_hands_one_stamp_to_the_radar_and_the_clip():
    seen = {}
    worker = SimpleNamespace(
        motion_triggers=True,
        _clock=time.monotonic,
        on_trigger=lambda stamp: seen.setdefault("radar", stamp),
        runtime=SimpleNamespace(notify_trigger=lambda stamp=None: seen.setdefault("clip", stamp)),
        trigger=SimpleNamespace(last_reason=""),
        triggers=0,
        _start_lock=threading.Lock(),
        _last_start=None,
    )
    recorder.TriggerWorker.handle_sample(worker, SimpleNamespace(triggered=True, fraction=0.2))
    assert seen["clip"] is not None and seen["clip"] == seen["radar"]
