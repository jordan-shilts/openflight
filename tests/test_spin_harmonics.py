"""Spin from Doppler harmonics: made-up echoes, noise, and the TrackMan session.

The TrackMan shots are the ones the method was developed on, so those tests
guard against losing ground. They are not proof on new shots.
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

import numpy as np
import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_ANALYSIS = _REPO_ROOT / "scripts" / "analysis"
if str(_ANALYSIS) not in sys.path:
    sys.path.insert(0, str(_ANALYSIS))

from experiment_spin_windows import _load_trackman_by_shot  # noqa: E402
from replay_spin_harmonics import FEET_TO_M, replay  # noqa: E402

from openflight.clubs import ClubType  # noqa: E402
from openflight.rolling_buffer import spin_harmonics as sh  # noqa: E402

SESSION = _REPO_ROOT / "session_logs" / "session_20260506_152406_range.jsonl"
COMPARISON = _REPO_ROOT / "session_logs" / "comparison_20260506.csv"
ONSET = 600
SPEED_MPH = 90.0


def _echo(
    spin_rpm: float | None,
    *,
    times_a_turn: int = 1,
    duration_ms: float = 60.0,
    depth: float = 0.15,
    noise: float = 0.1,
    seed: int = 1,
) -> np.ndarray:
    """A slowing ball in noise, rippling in strength and phase if it spins."""
    rng = np.random.default_rng(seed)
    n = int(duration_ms * sh.SAMPLE_RATE_HZ / 1000)
    t = np.arange(n) / sh.SAMPLE_RATE_HZ
    carrier = 2 * SPEED_MPH / sh.MPS_TO_MPH / sh.WAVELENGTH_M
    phase = 2 * np.pi * (carrier * t - 1500 * t**2)
    strength = np.ones(n)
    if spin_rpm is not None:
        turn = 2 * np.pi * times_a_turn * spin_rpm / 60 * t
        strength += depth * np.cos(turn) + depth / 2 * np.cos(2 * turn + 1)
        phase = phase + depth * np.sin(turn + 0.5)
    iq = np.zeros(ONSET + n, dtype=complex)
    iq[ONSET:] = strength * np.exp(1j * phase)
    return iq + noise * (rng.normal(size=len(iq)) + 1j * rng.normal(size=len(iq)))


@pytest.mark.parametrize(
    ("spin_rpm", "times_a_turn"),
    [(5600.0, 2), (7400.0, 1), (7400.0, 2), (8900.0, 1), (8900.0, 2), (10400.0, 1)],
)
def test_reads_a_known_spin(spin_rpm, times_a_turn):
    reading = sh.measure_spin(
        _echo(spin_rpm, times_a_turn=times_a_turn, depth=0.25),
        SPEED_MPH,
        ONSET,
        expected_rpm=spin_rpm * 1.1,
    )
    assert reading.status == "measured"
    assert reading.rpm == pytest.approx(spin_rpm, rel=0.02)


def test_slow_spin_marked_once_a_turn_is_refused_not_guessed():
    """5,600 rpm is 5-6 turns in 60 ms: too few ripples to stand clear."""
    reading = sh.measure_spin(_echo(5600.0, depth=0.25), SPEED_MPH, ONSET, 6200.0)
    assert (reading.status, reading.rpm) == ("weak_peak", None)


def test_the_club_settles_only_the_factor_of_two():
    """Moving the club's typical spin about must not move the reading."""
    iq = _echo(8000.0)
    readings = {sh.measure_spin(iq, SPEED_MPH, ONSET, e).rpm for e in (7000.0, 8000.0, 9000.0)}
    assert len(readings) == 1


def test_a_ball_that_shows_no_ripple_is_rarely_given_a_spin():
    readings = [sh.measure_spin(_echo(None, seed=s), SPEED_MPH, ONSET, 8500.0) for s in range(100)]
    assert sum(r.rpm is not None for r in readings) <= 5


@pytest.mark.parametrize(
    ("candidate", "expected", "rpm"),
    [
        (8400.0, 9000.0, 8400.0),
        (11600.0, 6500.0, 5800.0),
        (4200.0, 9000.0, 8400.0),
        (9000.0, 9000.0 / 2**0.5, None),  # midway between one and half: a coin toss
        (2600.0, 12000.0, None),  # even doubled, far from the club
    ],
)
def test_factor_pick(candidate, expected, rpm):
    assert sh._pick_factor(candidate, expected) == rpm


def test_reasons_when_there_is_nothing_to_read():
    noise = _echo(None, noise=0.1)[:ONSET]
    assert sh.measure_spin(noise, SPEED_MPH, ONSET, 8500.0).status == "no_carrier"
    assert sh.measure_spin(noise, 0.0, 0, 8500.0).status == "bad_input"
    assert sh.measure_spin(np.zeros(4096, complex), SPEED_MPH, 0, 8500.0).status == "no_carrier"
    short = _echo(8000.0, duration_ms=22.0)
    assert sh.measure_spin(short, SPEED_MPH, ONSET, 8500.0).status == "too_short"


def test_never_reads_past_the_screen():
    reading = sh.measure_spin(_echo(8000.0), SPEED_MPH, ONSET, 8500.0, flight_m=1.6)
    assert reading.usable_ms <= 1.6 / (SPEED_MPH / sh.MPS_TO_MPH) * 1000


@pytest.mark.parametrize(
    ("flight_ft", "least_measured"),
    [(None, 9), (8.5, 9), (6.75, 6)],  # open flight, back net, impact screen
)
def test_trackman_session(flight_ft, least_measured):
    """Every accepted spin is right; what cannot be read is left out."""
    truth = _load_trackman_by_shot(COMPARISON)
    flight_m = flight_ft * FEET_TO_M if flight_ft else None
    errors = []
    for shot in replay(SESSION, flight_m=flight_m):
        if shot.club is ClubType.DRIVER:
            assert shot.reading.rpm is None
        row = truth.get(shot.number, {})
        if shot.reading.rpm and row.get("match_quality") == "good":
            errors.append(abs(shot.reading.rpm / row["spin_tm"] - 1) * 100)
    assert len(errors) >= least_measured
    assert statistics.median(errors) < 1.0
    assert max(errors) < 2.0


def test_recorder_log_takes_its_club_from_the_swing_at_the_same_time(tmp_path):
    """ops243.jsonl names no club, and counts swings differently from radar.jsonl."""
    iq = _echo(8000.0, duration_ms=100.0)
    dump = {
        "type": "rolling_buffer_capture",
        "shot_number": 1,
        "sample_time": 0.0,
        "trigger_time": 0.068,
        "i_samples": [round(v) for v in 2048 + 800 * iq.real],
        "q_samples": [round(v) for v in 2048 + 800 * iq.imag],
    }
    lines = [{**dump, "trigger_timestamp": when} for when in (100.0, 200.0)]
    log = tmp_path / "ops243.jsonl"
    log.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")
    (tmp_path / "radar.jsonl").write_text(
        '{"trigger_timestamp": 100.1, "club": "pw"}\n{"trigger_timest', encoding="utf-8"
    )
    assert [shot.club for shot in replay(log)] == [ClubType.PW, ClubType.UNKNOWN]
    assert [shot.club for shot in replay(log, default_club=ClubType.SW)] == [
        ClubType.PW,
        ClubType.SW,
    ]
