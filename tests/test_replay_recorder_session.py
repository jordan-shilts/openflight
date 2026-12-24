"""Tests for the recorder session replay: its OPS243 dumps are read as they are live."""

import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts" / "analysis"))

import replay_recorder_session as replay  # noqa: E402  pylint: disable=wrong-import-position

from openflight.rolling_buffer.processor import RollingBufferProcessor  # noqa: E402

SAMPLES = 4096


def chip_dump(rate, mph=33.0, start_ms=215.0):
    """I and Q samples of a ball leaving at ``mph`` just after the trigger."""
    hz = 2 * mph * 0.44704 / RollingBufferProcessor.WAVELENGTH_M
    i_samples, q_samples = [], []
    for n in range(SAMPLES):
        level = 400.0 if n / rate * 1000.0 >= start_ms else 0.0
        phase = 2 * math.pi * hz * n / rate
        i_samples.append(int(2048 + level * math.cos(phase)))
        q_samples.append(int(2048 + level * math.sin(phase)))
    return i_samples, q_samples


def session_with(tmp_path, **row):
    i_samples, q_samples = chip_dump(10000)
    entry = {"trigger_timestamp": 100.0, "i_samples": i_samples, "q_samples": q_samples, **row}
    (tmp_path / "ops243.jsonl").write_text(json.dumps(entry) + "\n", encoding="utf-8")
    return replay.load_ops(tmp_path).near(100.0)


@pytest.mark.parametrize(
    "row",
    [
        {"status": "wrong_rate"},  # sessions from before the recorder read these dumps
        {"status": "ok", "sample_rate_hz": 10000},
    ],
)
def test_a_dump_sampled_at_10_ksps_is_replayed_at_10_ksps(tmp_path, row):
    """2026-12-23 seq 85: a 33 mph chip, saved "wrong_rate", replayed as 59 mph."""
    capture = session_with(tmp_path, trigger_offset_ms=205.0, **row)

    assert capture.status == "ok"
    assert capture.sample_rate_hz == 10000
    assert capture.ball_speed_mph == pytest.approx(33.0, abs=0.5)
    assert capture.folds_above_mph == pytest.approx(69.5, abs=0.5)


def test_a_dump_that_fits_no_known_setting_stays_unread(tmp_path):
    capture = session_with(tmp_path, trigger_offset_ms=140.0, status="wrong_rate")

    assert capture.status == "wrong_rate"
    assert capture.ball_speed_mph is None
