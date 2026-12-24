"""After the wall clock is stepped back, a strike is still taken.

The Pi has no RTC battery: a client time, or NTP once the Pi reaches the
internet, can step the wall clock by days. The echo check is timed on
``time.monotonic()``, a step forgets the last edge, and the clock-busy file
is written at the trigger edge itself, before the kiosk hears of the swing.
"""

import importlib.util
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from openflight import clock_sync
from openflight.iwr6843.monitor import IWR6843CaptureMonitor
from openflight.iwr6843.supervisor import SwitchingMonitor
from tests.test_camera_motion_capture_sound import FakeGate, FakeRadar, _config

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "hardware-test" / "camera_motion_capture.py"
)
spec = importlib.util.spec_from_file_location("camera_motion_capture_clock_back", SCRIPT)
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)

TWO_DAYS_S = 2 * 86400.0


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


def test_a_swing_after_a_two_day_backward_step_is_taken_without_the_ti(monkeypatch):
    switch = SwitchingMonitor(hold_s=0.0)
    # a wrong phone set the clock two days ahead, and a swing was taken
    _step_wall(monkeypatch, TWO_DAYS_S)
    assert switch.notify_trigger() is True
    assert switch.capture_for_shot(None, timeout_s=1.0) is not None
    # then the Mac set it right; the next strike, moments later, counts
    monkeypatch.undo()
    assert switch.notify_trigger() is True
    capture = switch.capture_for_shot(None, timeout_s=1.0)
    assert capture is not None
    assert abs(capture.trigger_timestamp - time.time()) < 5.0


def test_a_swing_after_a_two_day_backward_step_is_taken_by_the_ti(monkeypatch, ti_monitor):
    _step_wall(monkeypatch, TWO_DAYS_S)
    assert ti_monitor.notify_trigger() is True
    assert ti_monitor.capture_for_shot(None, timeout_s=2.0) is not None
    monkeypatch.undo()
    time.sleep(0.2)
    assert ti_monitor.notify_trigger() is True
    capture = ti_monitor.capture_for_shot(None, timeout_s=2.0)
    assert capture is not None and capture.valid


def test_the_echo_check_still_holds_on_the_monotonic_clock():
    switch = SwitchingMonitor(hold_s=0.0)
    assert switch.notify_trigger() is True
    assert switch.notify_trigger() is False  # the same strike ringing
    switch.clock_moved()  # a step forgets the last edge
    assert switch.notify_trigger() is True


def test_the_busy_file_is_written_at_the_trigger_before_the_kiosk_hears(monkeypatch):
    order = []
    monkeypatch.setattr(clock_sync, "write_busy_until", lambda until: order.append("busy"))
    kiosk = SimpleNamespace(measuring=lambda: order.append("measuring"))
    monitor = SimpleNamespace(notify_trigger=lambda stamp: True)
    assert recorder.radar_trigger(monitor, kiosk)(time.time()) is True
    recorder.sound_trigger({}, kiosk)(time.time())
    assert order == ["busy", "measuring", "busy", "measuring"]


def test_a_refused_trigger_writes_no_busy_file(monkeypatch):
    order = []
    monkeypatch.setattr(clock_sync, "write_busy_until", lambda until: order.append("busy"))
    kiosk = SimpleNamespace(measuring=lambda: order.append("measuring"))
    monitor = SimpleNamespace(notify_trigger=lambda stamp: False)
    assert recorder.radar_trigger(monitor, kiosk)(time.time()) is False
    assert not order


def test_the_recorder_hears_each_clock_jump(tmp_path):
    jumps = iter([None, 0.0, 3600.0])
    guard = clock_sync.ClockGuard(wall=lambda: next(jumps) or 0.0, mono=lambda: 0.0)
    notes = clock_sync.RecorderClockNotes(tmp_path, guard=guard)
    heard = []
    notes.on_jump = heard.append
    notes.check()
    notes.check()
    notes.check()
    assert len(heard) == 1 and heard[0].offset_s == 3600.0
