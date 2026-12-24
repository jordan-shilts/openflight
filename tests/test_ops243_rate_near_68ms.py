"""An OPS243 dump sampled at 10 ksps whose trigger sits near 68 ms is never read at 30 ksps.

The board's two seen fallbacks are S#6 (at 30 ksps) and 10 ksps (at S#16).
At 10 ksps, S#5 and S#6 put the trigger at 64.0 and 76.8 ms, inside the old
10 ms band around the configured 68.0 ms, so the dump was read at 30 ksps and
a 33 mph chip came out near 100 mph. The configured setting now has to fit as
tightly as any other (the trigger on its whole segment, the dump no slower
than the setting allows); anything else goes through ``settings_from_split``.
"""

import time

import numpy as np
import pytest

from tests.test_ops243_club_speed import (  # noqa: F401
    stop_workers,
    MPS_TO_MPH,
    WAVELENGTH_M,
    FakeRadar,
    dump_text,
)
from openflight.ops243_club_speed import OPS243ClubSpeed


def chip_at_10ksps(club_mph=30.0, ball_mph=33.0, *, segments=6):
    """A real chip sampled at 10 ksps with the trigger S#``segments`` in."""
    rng = np.random.default_rng(1)
    t_ms = np.arange(4096) / 10.0  # 10 ksps: 409.6 ms of buffer
    trigger_ms = segments * 128 / 10.0  # S#6 -> 76.8 ms
    impact_ms = trigger_ms - 5.0

    def tone(mph):
        return np.exp(2j * np.pi * (2 * mph / MPS_TO_MPH / WAVELENGTH_M) * t_ms / 1000.0)

    club = (t_ms >= impact_ms - 35.0) & (t_ms < impact_ms)
    ball = (t_ms >= impact_ms) & (t_ms < impact_ms + 60.0)
    signal = 400 * tone(club_mph) * club
    signal = signal + 600 * np.exp(-(t_ms - impact_ms) / 20.0) * tone(ball_mph) * ball
    i_samples = np.round(2048 + signal.real + rng.normal(0, 2, t_ms.size))
    q_samples = np.round(2048 + signal.imag + rng.normal(0, 2, t_ms.size))
    return dump_text(i_samples, q_samples, sample_time=10.0, trigger_time=10.0 + trigger_ms / 1000)


class SlowRadar(FakeRadar):
    """Each dump takes as long as the real board's would: transfer plus the
    post-trigger part of the buffer sampled at 10 ksps."""

    def __init__(self, dumps, post_s):
        super().__init__(dumps)
        self.post_s = post_s
        self.extra = 0.0

    def trigger_capture(self, timeout=None, quiet_s=None):
        response = super().trigger_capture(timeout, quiet_s)
        self.extra += len(response) / self.bytes_per_second + self.post_s
        return response


@pytest.mark.parametrize("segments", [5, 6])  # 64.0 ms and 76.8 ms
def test_a_10ksps_dump_near_68ms_is_not_read_3x_too_fast(stop_workers, tmp_path, segments):
    post_s = (4096 - segments * 128) / 10000.0
    radar = SlowRadar([chip_at_10ksps(segments=segments)], post_s)
    worker = OPS243ClubSpeed(
        "/dev/fake-ops",
        radar_factory=lambda port: radar,
        log=lambda _line: None,
        save_path=tmp_path / "ops243.jsonl",
        clock=lambda: time.time() + radar.extra,
    )
    worker.start()
    stop_workers(worker)
    deadline = time.time() + 5
    while not (worker.armed or not worker.enabled) and time.time() < deadline:
        time.sleep(0.01)
    swing = time.time()
    assert worker.trigger(swing) is True
    verdict = worker.verdict_for(swing, None, club="sw")
    capture = verdict.capture or {}
    ball = capture.get("ball_speed_mph")
    # Either unread, or read at its real rate (~33 mph). Never ~100 mph.
    assert ball is None or ball < 50.0, (
        f"10 ksps dump read at 30 ksps: ball {ball} mph, status {capture.get('status')},"
        f" offset {capture.get('trigger_offset_ms')} ms"
    )
