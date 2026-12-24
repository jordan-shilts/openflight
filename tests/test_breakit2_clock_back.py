"""breakit2: after the clock is stepped BACK, every swing is refused as an echo.

BUG (real, failing on faa2b03). Both trigger paths reject a trigger whose wall
time is less than 0.1 s after the last one taken (``edge - last_edge < 0.1``):
``SwitchingMonitor.notify_trigger`` (new, swings while the TI is down) and
``IWR6843CaptureMonitor.notify_trigger``. Neither knows the clock can go back.
The branch now sets the clock from clients and allows a second, "gross"
correction (``RECORRECT_MIN_OFFSET_S``, 1 h) in either direction: a phone with
a wrong date sets the Pi 2 days ahead, a swing is taken, then the Mac (or NTP
once Wi-Fi is back) sets it right. From then on ``edge - last_edge`` is about
-2 days for every trigger, so every real strike is refused, silently, until
the wall clock catches up. ``ClockService._on_jump`` re-dates the session log
but does not reset these.

Suggested fix: debounce on ``time.monotonic()`` (keep the wall stamp only as
the swing's label), or treat a negative gap as a new swing
(``not 0 <= edge - last < 0.1``), and have the clock jump handler reset
``_last_edge``.
"""

import time

from openflight.iwr6843.monitor import IWR6843CaptureMonitor
from openflight.iwr6843.supervisor import SwitchingMonitor
from tests.test_camera_motion_capture_sound import FakeGate, FakeRadar, _config

TWO_DAYS_S = 2 * 86400.0


def test_breakit2_stand_in_takes_a_swing_after_the_clock_went_back():
    switch = SwitchingMonitor(hold_s=0.0)
    now = time.time()
    # first swing while the clock was 2 days ahead (a wrong phone set it)
    assert switch.notify_trigger(now + TWO_DAYS_S) is True
    assert switch.capture_for_shot(None, timeout_s=1.0) is not None
    # the Mac set it right; the next real strike, seconds later
    # BUG: refused (edge - last_edge is -2 days < 0.1 s)
    assert switch.notify_trigger(now + 5.0) is True


def test_breakit2_ti_monitor_takes_a_swing_after_the_clock_went_back(tmp_path):
    FakeGate.instances.clear()
    monitor = IWR6843CaptureMonitor(
        config_path=_config(tmp_path),
        output_dir=tmp_path / "dumps",
        radar=FakeRadar(),
        button_factory=FakeGate,
    )
    monitor.start(armed=True)
    try:
        now = time.time()
        assert monitor.notify_trigger(now + TWO_DAYS_S) is True
        assert monitor.capture_for_shot(None, timeout_s=2.0) is not None
        time.sleep(0.2)
        # BUG: refused, and every later strike too, for two days
        assert monitor.notify_trigger(time.time()) is True
    finally:
        monitor.stop()


def test_breakit2_control_the_clock_service_does_step_back_by_days():
    """Passes: shows the backward step above is reachable by design."""
    from openflight.clock_sync import decide_client_time

    true_now = 1_800_000_000.0
    decision = decide_client_time(
        true_now,
        now_s=true_now + TWO_DAYS_S,  # a wrong phone set it ahead earlier
        ntp_synced=False,
        floor_s=true_now - 3600.0,
        busy=False,
        corrected_already=True,
        ahead_from_s=true_now - 3600.0,
    )
    assert decision.action == "apply" and decision.offset_s < -86400
