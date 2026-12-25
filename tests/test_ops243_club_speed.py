"""OPS243 club speed on the camera trigger (openflight.ops243_club_speed).

The worker owns the OPS243 serial port in rolling-buffer mode, sends ``S!`` on
each camera trigger, processes the dump with the production processor and
keeps the result by trigger time. These tests drive it three ways: the gates
on their own, the worker against a fake radar object (fast), and the real
OPS243 driver against a fake J3 UART that answers like the board, replaying a
committed TrackMan-paired rolling-buffer capture.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest
import serial

import openflight.ops243  # noqa: F401  (before replay_club_speed, which stubs it when absent)
from openflight.clubs import ClubType
from openflight.measured_shot import CLUB_SPEED_SOURCES, parse_measured_shot
from openflight.ops243 import OPS243Radar
from openflight.ops243_club_speed import (
    CLUB_SPEED_SOURCE,
    MAX_CONSECUTIVE_FAILURES,
    ClubSpeedVerdict,
    OPS243ClubSpeed,
    OPSCapture,
    club_type_of,
    folding_speed_mph,
    judge_club_speed,
    only_mains_pulse,
    overload_pct,
    settings_from_split,
    split_ms,
    unseen_ti_ball,
)
from openflight.rolling_buffer.processor import RollingBufferProcessor
from openflight.rolling_buffer.types import IQCapture

REPO = Path(__file__).resolve().parents[1]
SESSION = REPO / "session_logs" / "session_20260506_152406_range.jsonl"
TRACKMAN = REPO / "session_logs" / "OpenFlight-Test.Normalized.csv"

WAVELENGTH_M = 0.01243
MPS_TO_MPH = 2.23694


# -- dumps -------------------------------------------------------------------


def dump_text(i_samples, q_samples, *, sample_time=10.0, trigger_time=10.068) -> str:
    """A rolling-buffer dump as the board sends it: four JSON lines."""
    lines = [
        json.dumps({"sample_time": f"{sample_time:.3f}"}),
        json.dumps({"trigger_time": f"{trigger_time:.3f}"}),
        json.dumps({"I": [int(v) for v in i_samples]}, separators=(",", ":")),
        json.dumps({"Q": [int(v) for v in q_samples]}, separators=(",", ":")),
    ]
    return "\r\n".join(lines) + "\r\n"


def synthetic_dump(club_mph: float, ball_mph: float, *, impact_ms: float = 60.0) -> str:
    """Club approach for 35 ms, then a ball echo that fades as it flies off."""
    rng = np.random.default_rng(0)
    t_ms = np.arange(4096) / 30.0

    def tone(mph):
        return np.exp(2j * np.pi * (2 * mph / MPS_TO_MPH / WAVELENGTH_M) * t_ms / 1000.0)

    club = (t_ms >= impact_ms - 35.0) & (t_ms < impact_ms)
    ball = (t_ms >= impact_ms) & (t_ms < impact_ms + 60.0)
    signal = 400 * tone(club_mph) * club
    signal = signal + 600 * np.exp(-(t_ms - impact_ms) / 20.0) * tone(ball_mph) * ball
    i_samples = np.round(2048 + signal.real + rng.normal(0, 2, t_ms.size))
    q_samples = np.round(2048 + signal.imag + rng.normal(0, 2, t_ms.size))
    return dump_text(i_samples, q_samples)


def recorded_capture(shot_number: int) -> dict:
    """One rolling_buffer_capture from the committed TrackMan session."""
    if not SESSION.exists():
        pytest.skip(f"reference session missing: {SESSION}")
    with SESSION.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                entry = json.loads(line.strip().strip("\x00"))
            except json.JSONDecodeError:
                continue
            if (
                entry.get("type") == "rolling_buffer_capture"
                and entry.get("shot_number") == shot_number
            ):
                return entry
    pytest.fail(f"shot {shot_number} not in {SESSION.name}")
    return {}


def recorded_dump(shot_number: int) -> str:
    entry = recorded_capture(shot_number)
    return dump_text(
        entry["i_samples"],
        entry["q_samples"],
        sample_time=entry["sample_time"],
        trigger_time=entry["trigger_time"],
    )


def wait_until(condition, timeout_s: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.005)
    return condition()


# -- where the swing lands in the buffer --------------------------------------


def test_s16_keeps_half_the_136ms_buffer_on_each_side_of_the_trigger():
    pre, post = split_ms(16)

    assert pre == pytest.approx(68.27, abs=0.01)
    assert post == pytest.approx(68.27, abs=0.01)


def test_each_segment_is_128_samples_at_30_ksps():
    pre, post = split_ms(8)  # AN-027's default split: a quarter before

    assert pre == pytest.approx(34.13, abs=0.01)
    assert pre + post == pytest.approx(4096 / 30.0, abs=0.01)


def test_a_split_without_pre_trigger_history_is_refused():
    with pytest.raises(ValueError):
        OPS243ClubSpeed(pre_trigger_segments=0)


# -- the gates ------------------------------------------------------------------


def ops_capture(ball=118.0, club=85.04, status="ok", **kwargs) -> OPSCapture:
    return OPSCapture(
        100.0, status, ball_speed_mph=ball, club_speed_mph=club, trigger_offset_ms=68.0, **kwargs
    )


def test_an_agreeing_ball_and_a_physical_smash_give_the_club_speed():
    verdict = judge_club_speed(ops_capture(), 120.0)

    assert verdict.club_speed_mph == 85.0
    assert verdict.reason == "ok"
    assert verdict.smash == pytest.approx(120.0 / 85.04)
    assert verdict.capture["ball_speed_mph"] == 118.0


@pytest.mark.parametrize(
    ("ti", "ops", "agrees"),
    [
        (60.0, 63.9, True),  # 4 mph floor for slow balls
        (60.0, 64.1, False),
        (150.0, 157.4, True),  # 5% above 80 mph
        (150.0, 157.6, False),
        (150.0, 142.6, True),
        (150.0, 142.4, False),
    ],
)
def test_the_ops_ball_must_be_within_4_mph_or_5_percent_of_the_ti_ball(ti, ops, agrees):
    verdict = judge_club_speed(ops_capture(ball=ops, club=ti / 1.3), ti)

    assert (verdict.club_speed_mph is not None) is agrees
    if not agrees:
        assert "ball speeds disagree" in verdict.reason


def test_an_ops_that_only_saw_the_club_gives_no_club_speed():
    """2026-11-19: on 2 of 5 swings the OPS reported only the club (75-81 mph)."""
    verdict = judge_club_speed(ops_capture(ball=80.9, club=62.0), 115.0)

    assert verdict.club_speed_mph is None
    assert "OPS 80.9 vs TI 115.0" in verdict.reason


@pytest.mark.parametrize(
    ("club", "shown"),
    [(74.0, False), (75.5, True), (119.0, True), (121.0, False)],
)
def test_the_smash_factor_must_be_between_1_0_and_1_6(club, shown):
    verdict = judge_club_speed(ops_capture(ball=120.0, club=club), 120.0)

    assert (verdict.club_speed_mph is not None) is shown
    if not shown:
        assert verdict.reason.startswith("smash ")
        assert verdict.smash == pytest.approx(120.0 / club)


@pytest.mark.parametrize(
    ("capture", "ti", "reason"),
    [
        (None, 120.0, "no OPS capture for this swing"),
        (ops_capture(status="no_ball", ball=None, club=None), 120.0, "OPS capture no_ball"),
        (
            ops_capture(status="refused", detail="the last dump is still in flight"),
            120.0,
            "OPS capture refused: the last dump is still in flight",
        ),
        (ops_capture(), None, "no TI ball speed to check the OPS against"),
        (ops_capture(ball=None), 120.0, "OPS saw no ball"),
        (ops_capture(club=None), 120.0, "OPS found no club"),
    ],
)
def test_without_everything_the_gates_need_there_is_no_club_speed(capture, ti, reason):
    verdict = judge_club_speed(capture, ti)

    assert verdict.club_speed_mph is None
    assert verdict.reason == reason


def test_a_club_speed_the_kiosk_would_refuse_is_not_sent():
    verdict = judge_club_speed(ops_capture(ball=6.0, club=4.5), 6.0)

    assert verdict.club_speed_mph is None
    assert "outside what the kiosk takes" in verdict.reason


def test_the_payload_gets_both_club_fields_and_the_kiosk_takes_them():
    payload = judge_club_speed(ops_capture(), 120.0).add_to({"ball_speed_mph": 120.0})

    assert payload == {
        "ball_speed_mph": 120.0,
        "club_speed_mph": 85.0,
        "club_speed_source": "ops243",
    }
    swing = parse_measured_shot(payload)
    assert swing.club_speed_mph == 85.0
    assert swing.club_speed_source == "ops243"


def test_a_refused_club_speed_leaves_the_payload_alone():
    payload = {"ball_speed_mph": 120.0}

    assert judge_club_speed(ops_capture(ball=90.0), 120.0).add_to(payload) is payload


def test_the_source_label_is_one_the_kiosk_takes():
    assert CLUB_SPEED_SOURCE in CLUB_SPEED_SOURCES


def test_the_verdict_record_and_line_say_what_happened():
    verdict = judge_club_speed(ops_capture(), 120.0)

    record = verdict.to_record()
    assert record["club_speed_mph"] == 85.0
    assert record["smash"] == pytest.approx(1.411, abs=0.001)
    json.dumps(record)  # radar.jsonl-ready
    assert verdict.line() == "club 85.0 mph (OPS ball 118.0 vs TI 120.0 mph, smash 1.41)"
    assert ClubSpeedVerdict(None, "OPS saw no ball").line() == "no club speed (OPS saw no ball)"


def test_the_capture_summary_keeps_the_trigger_time_exact():
    summary = OPSCapture(1795149156.926083, "late", send_delay_ms=80.123456).to_dict()

    assert summary["trigger_timestamp"] == 1795149156.926083
    assert summary["send_delay_ms"] == 80.12
    assert "processed" not in summary


def test_club_names_map_to_club_types():
    assert club_type_of("7-iron") is ClubType.IRON_7
    assert club_type_of(" SW ") is ClubType.SW
    assert club_type_of("7i") is ClubType.UNKNOWN
    assert club_type_of(None) is ClubType.UNKNOWN


def test_a_wedge_repicks_its_club_from_the_stored_timeline():
    processor = RollingBufferProcessor()
    entry = recorded_capture(18)  # PW
    processed = processor.process_capture(
        IQCapture(
            sample_time=entry["sample_time"],
            trigger_time=entry["trigger_time"],
            i_samples=entry["i_samples"],
            q_samples=entry["q_samples"],
        )
    )
    capture = OPSCapture(
        1.0,
        "ok",
        ball_speed_mph=processed.ball_speed_mph,
        club_speed_mph=processed.club_speed_mph,
        processed=processed,
    )
    seen = []
    real = processor.find_club_speed

    def spy(*args, **kwargs):
        seen.append(kwargs["club_type"])
        return real(*args, **kwargs)

    processor.find_club_speed = spy

    assert capture.club_speed_for(None, processor) == processed.club_speed_mph
    capture.club_speed_for("sw", processor)
    assert seen == [ClubType.SW]


def _median_club_picker():
    """replay_club_speed.median_club_speed, loaded without its sys.modules stubs
    leaking into the rest of the test run."""
    keys = (
        "openflight",
        "openflight.rolling_buffer",
        "openflight.ops243",
        "openflight.rolling_buffer.processor",
    )
    saved = {key: sys.modules.get(key) for key in keys}
    spec = importlib.util.spec_from_file_location(
        "replay_club_speed_under_test", REPO / "scripts" / "analysis" / "replay_club_speed.py"
    )
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    finally:
        for key, value in saved.items():
            if value is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = value
    return module.median_club_speed


def test_the_production_club_pick_beats_the_median_pick_behind_the_ball():
    """Why the club speed is the processor's own pick, not replay_club_speed's
    median: on the committed TrackMan session (OPS behind the ball) the median
    only beats the old magnitude pick it was written against."""
    analysis = str(REPO / "scripts" / "analysis")
    if analysis not in sys.path:
        sys.path.insert(0, analysis)
    if not TRACKMAN.exists():
        pytest.skip("TrackMan export missing")
    from compare_trackman import (  # pylint: disable=import-outside-toplevel
        load_openflight,
        load_trackman,
        pair_shots,
    )

    median_club_speed = _median_club_picker()
    processor = RollingBufferProcessor()
    shots = load_openflight(SESSION)
    medians = {}
    for shot in shots:
        entry = recorded_capture(shot.shot_number)
        processed = processor.process_capture(
            IQCapture(
                sample_time=entry["sample_time"],
                trigger_time=entry["trigger_time"],
                i_samples=entry["i_samples"],
                q_samples=entry["q_samples"],
            ),
            club_type=ClubType(shot.club),
        )
        shot.ball_speed_mph = processed.ball_speed_mph
        shot.club_speed_mph = processed.club_speed_mph
        medians[shot.shot_number], _ = median_club_speed(
            processed.timeline, processed.ball_speed_mph, processed.ball_timestamp_ms
        )
    pairs = [
        pair
        for pair in pair_shots(shots, load_trackman(TRACKMAN))
        if pair.match_quality == "good" and pair.of.ball_speed_mph is not None
    ]

    def rmse(picks):
        errors = [pick - pair.tm.club_speed_mph for pair, pick in zip(pairs, picks)]
        return float(np.sqrt(np.mean(np.square(errors))))

    production = rmse([pair.of.club_speed_mph for pair in pairs])
    median = rmse([medians[pair.of.shot_number] for pair in pairs])
    assert len(pairs) == 22
    assert production == pytest.approx(5.47, abs=0.05)
    assert median == pytest.approx(5.81, abs=0.05)
    assert production < median


# -- the worker, against a fake radar ------------------------------------------


class FakeRadar:
    """What the worker uses of OPS243Radar, without a serial port."""

    DUMP_BYTES = 45000
    BROKEN_REPLY_BYTES = 1000

    def __init__(self, dumps=(), *, baud=230400, connect_error=None):
        self.baud = baud
        self.bytes_per_second = baud / 10.0
        self.dumps = list(dumps)
        self.connect_error = connect_error
        self.serial = SimpleNamespace(in_waiting=0)
        self.calls = []
        self.rearm_results = []
        self.hold = None  # an Event to hold S! replies on
        self.last_software_trigger_timestamp = None
        self.last_software_trigger_first_byte_timestamp = None

    def connect(self, idle_first=False):
        self.calls.append(("connect", idle_first))
        if self.connect_error is not None:
            raise self.connect_error

    def configure_for_rolling_buffer(self, **kwargs):
        self.calls.append(("configure", kwargs))

    def trigger_capture(self, timeout=None, quiet_s=None):
        self.calls.append("S!")
        self.last_software_trigger_timestamp = time.time()
        if self.hold is not None:
            self.hold.wait(5.0)
        response = self.dumps.pop(0) if self.dumps else ""
        if isinstance(response, Exception):
            raise response
        self.last_software_trigger_first_byte_timestamp = time.time()
        return response

    def rearm_rolling_buffer(self, pre_trigger_segments=16):
        self.calls.append(("rearm", pre_trigger_segments))
        self.serial.in_waiting = 0
        return self.rearm_results.pop(0) if self.rearm_results else True

    def disconnect(self):
        self.calls.append("disconnect")


def started(radar, **kwargs):
    logs = []
    worker = OPS243ClubSpeed(
        "/dev/fake-ops", radar_factory=lambda port: radar, log=logs.append, **kwargs
    )
    worker.start()
    assert wait_until(lambda: worker.armed or not worker.enabled)
    return worker, logs


@pytest.fixture
def stop_workers():
    workers = []
    yield workers.append
    for worker in workers:
        worker.stop(timeout_s=2.0)


def test_a_camera_trigger_dumps_the_ops_and_yields_its_club_speed(stop_workers, tmp_path):
    radar = FakeRadar([synthetic_dump(85.0, 120.0)])
    worker, logs = started(radar, save_path=tmp_path / "ops243.jsonl")
    stop_workers(worker)
    swing = time.time()

    assert worker.trigger(swing) is True
    verdict = worker.verdict_for(swing, 121.0, club="7-iron")

    assert verdict.club_speed_mph == pytest.approx(85.0, abs=0.2)
    assert verdict.ops_ball_mph == pytest.approx(120.0, abs=0.3)
    capture = verdict.capture
    assert capture["status"] == "ok"
    assert capture["trigger_offset_ms"] == pytest.approx(68.0)
    assert capture["impact_before_trigger_ms"] == pytest.approx(8.3, abs=1.0)
    assert 0.0 <= capture["send_delay_ms"] < 100.0
    assert radar.calls[:3] == [
        ("connect", True),
        ("configure", {"pre_trigger_segments": 16, "sample_rate_ksps": 30, "transmit_power": 3}),
        "S!",
    ]
    assert wait_until(lambda: ("rearm", 16) in radar.calls)
    assert "keeps 68 ms before each camera trigger and 68 ms after" in logs[0]
    saved = json.loads((tmp_path / "ops243.jsonl").read_text())
    assert saved["type"] == "rolling_buffer_capture"
    assert len(saved["i_samples"]) == 4096
    assert saved["club_speed_mph"] == pytest.approx(85.0, abs=0.2)
    assert saved["sample_rate_hz"] == 30000  # replays read the dump at its own rate


def test_a_ball_speed_mismatch_gives_no_club_speed(stop_workers):
    worker, _logs = started(FakeRadar([synthetic_dump(85.0, 120.0)]))
    stop_workers(worker)
    swing = time.time()
    worker.trigger(swing)

    verdict = worker.verdict_for(swing, 95.0)

    assert verdict.club_speed_mph is None
    assert "ball speeds disagree" in verdict.reason


def test_a_club_pick_with_an_unphysical_smash_gives_no_club_speed(stop_workers):
    """A slow branch before a fast ball (70 against 120 mph, smash 1.7)."""
    worker, _logs = started(FakeRadar([synthetic_dump(70.0, 120.0)]))
    stop_workers(worker)
    swing = time.time()
    worker.trigger(swing)

    verdict = worker.verdict_for(swing, 120.0)

    assert verdict.club_speed_mph is None
    assert verdict.reason.startswith("smash 1.7")
    assert "outside 1.00-1.60 (club 70.0 mph)" in verdict.reason


def test_the_split_and_power_options_reach_the_radar(stop_workers):
    radar = FakeRadar()
    worker, logs = started(radar, pre_trigger_segments=20, transmit_power=1)
    stop_workers(worker)

    assert radar.calls[1] == (
        "configure",
        {"pre_trigger_segments": 20, "sample_rate_ksps": 30, "transmit_power": 1},
    )
    assert "keeps 85 ms before each camera trigger and 51 ms after" in logs[0]


def test_a_trigger_while_a_dump_is_in_flight_is_refused_without_waiting(stop_workers):
    radar = FakeRadar([synthetic_dump(85.0, 120.0)])
    radar.hold = threading.Event()
    worker, _logs = started(radar)
    stop_workers(worker)
    first = time.time()
    assert worker.trigger(first) is True
    assert wait_until(lambda: "S!" in radar.calls)

    began = time.monotonic()
    assert worker.trigger(first + 1.0) is False
    assert time.monotonic() - began < 0.05

    radar.hold.set()
    assert worker.verdict_for(first, 120.0).club_speed_mph is not None
    refused = worker.verdict_for(first + 1.0, 120.0)
    assert refused.reason == "OPS capture refused: the last dump is still in flight"
    assert worker.refused == 1


def test_a_trigger_before_the_ops_is_up_is_refused_and_said_so():
    worker = OPS243ClubSpeed("/dev/fake-ops", radar_factory=lambda port: FakeRadar())

    assert worker.trigger(50.0) is False
    assert worker.verdict_for(50.0, 120.0).reason == (
        "OPS capture refused: the OPS243 is still starting"
    )


def test_a_trigger_that_arrives_after_the_impact_left_the_buffer_sends_no_s(stop_workers):
    radar = FakeRadar([synthetic_dump(85.0, 120.0)])
    worker, _logs = started(radar)
    stop_workers(worker)
    stale = time.time() - 0.2  # the buffer holds 68 ms before S!

    assert worker.trigger(stale) is True
    verdict = worker.verdict_for(stale, 120.0)

    assert verdict.reason.startswith("OPS capture late: S! would go")
    assert "S!" not in radar.calls
    assert worker.armed


def test_three_empty_dumps_in_a_row_turn_club_speed_off_with_one_warning(stop_workers):
    worker, logs = started(FakeRadar(["", "", "", ""]))
    stop_workers(worker)
    for n in range(3):
        swing = time.time()
        assert wait_until(lambda: worker.armed or not worker.enabled)
        assert worker.trigger(swing) is True
        assert worker.verdict_for(swing, 120.0).reason.startswith("OPS capture no_dump")

    assert wait_until(lambda: not worker.is_alive())
    assert not worker.enabled
    assert worker.trigger(time.time()) is False
    assert [line for line in logs if line.startswith("WARNING")] == [
        "WARNING: OPS243 club speed off: 3 triggers in a row got no readable dump "
        "(0 bytes back from S!: ''; asked again: 0 bytes: ''). Swings go on without club speed."
    ]
    later = time.time() + 10.0  # a later swing; the failed ones keep their own reasons
    assert worker.verdict_for(later, 120.0).reason.startswith("OPS243 off: 3 triggers")


def test_one_good_dump_resets_the_failure_count(stop_workers):
    good = synthetic_dump(85.0, 120.0)
    worker, _logs = started(
        FakeRadar(["", "", "", "", good, "", "", "", ""])
    )  # each is asked twice
    stop_workers(worker)
    for _ in range(5):
        assert wait_until(lambda: worker.armed)
        swing = time.time()
        worker.trigger(swing)
        worker.verdict_for(swing, 120.0)

    assert wait_until(lambda: worker.armed)
    assert worker.enabled


# A reply that broke off: the board's first line and nothing after it, as on
# 2026-12-11 and 23 (28 bytes) and once in the round of 2026-12-24.
BROKEN = '{"sample_time":"10.000"}\r\n'


def test_a_dump_that_broke_off_is_asked_for_again_when_the_board_kept_it(stop_workers, tmp_path):
    radar = FakeRadar([BROKEN, synthetic_dump(85.0, 120.0)])  # the same sample time
    worker, logs = started(radar, save_path=tmp_path / "ops243.jsonl")
    stop_workers(worker)
    swing = time.time()
    worker.trigger(swing)

    verdict = worker.verdict_for(swing, 120.0)

    assert verdict.club_speed_mph == pytest.approx(85.0, abs=0.2)
    assert "asked twice" in verdict.capture["detail"]
    assert radar.calls.count("S!") == 2
    assert wait_until(lambda: (tmp_path / "ops243_rearm.jsonl").exists())
    assert wait_until(lambda: "sample_time" in (tmp_path / "ops243_rearm.jsonl").read_text())
    assert any("broke off" in line for line in logs)


def test_a_later_moment_is_never_taken_for_the_swing(stop_workers):
    """The second dump holds what came after the ball had gone: its "no ball", or
    somebody's next waggle, says nothing about this swing."""
    later = synthetic_dump(85.0, 120.0).replace('"10.000"', '"10.600"')
    worker, _logs = started(FakeRadar([BROKEN, later]))
    stop_workers(worker)
    swing = time.time()
    worker.trigger(swing)

    verdict = worker.verdict_for(swing, 120.0)

    assert verdict.club_speed_mph is None
    assert verdict.reason.startswith("OPS capture no_dump: ")
    assert "a later moment" in verdict.reason
    assert wait_until(lambda: worker.armed)


@pytest.mark.parametrize("first_byte_ms", [5.0, 56.0, 70.0])
def test_without_a_sample_time_a_second_dump_is_never_this_swings(first_byte_ms):
    """How soon it begins proves nothing: on the bench of 2026-12-24 ordinary dumps began
    51 to 60 ms after S!, sooner than the 68 ms the part after a trigger lasts."""
    worker = OPS243ClubSpeed("/dev/fake-ops", radar_factory=lambda port: FakeRadar())
    dump = synthetic_dump(85.0, 120.0)
    radar = worker.radar = FakeRadar([dump])
    radar.trigger_capture()
    radar.last_software_trigger_first_byte_timestamp = (
        radar.last_software_trigger_timestamp + first_byte_ms / 1000.0
    )
    held = worker._held_its_buffer  # pylint: disable=protected-access

    assert not held("", dump)
    assert held(dump[:30], dump)  # the same sample time does


@pytest.mark.parametrize(("first_byte_ms", "own"), [(32.0, True), (47.0, True), (50.8, False)])
def test_an_ordinary_answer_is_not_the_boards_own_dump(first_byte_ms, own):
    """Of 374 saved dumps the earliest began 53.4 ms after S!, and of 300 on the bench 50.8."""
    worker = OPS243ClubSpeed("/dev/fake-ops", radar_factory=lambda port: FakeRadar())
    worker.self_trigger_on = True
    radar = worker.radar = FakeRadar()
    radar.last_software_trigger_timestamp = 100.0
    radar.last_software_trigger_first_byte_timestamp = 100.0 + first_byte_ms / 1000.0

    assert worker._answered_too_soon() is own  # pylint: disable=protected-access


def test_a_serial_error_mid_session_turns_club_speed_off_once(stop_workers):
    radar = FakeRadar([serial.SerialException("device reports readiness but returned no data")])
    worker, logs = started(radar)
    stop_workers(worker)
    radar.rearm_rolling_buffer = lambda **_kw: (_ for _ in ()).throw(serial.SerialException("gone"))
    swing = time.time()
    worker.trigger(swing)

    verdict = worker.verdict_for(swing, 120.0)

    assert verdict.reason.startswith("OPS capture no_dump: SerialException")
    assert wait_until(lambda: not worker.enabled)
    assert sum(line.startswith("WARNING") for line in logs) == 1


def test_a_dump_nobody_asked_for_is_cleared_and_the_ops_rearmed(stop_workers):
    radar = FakeRadar()
    worker, logs = started(radar)
    stop_workers(worker)

    radar.serial.in_waiting = 512  # HOST_INT fired on its own

    assert wait_until(lambda: ("rearm", 16) in radar.calls)
    assert worker.unsolicited == 1
    assert worker.armed
    assert any("dump nobody asked for" in line for line in logs)


def test_a_failed_rearm_is_retried_until_the_ops_takes_it(stop_workers):
    radar = FakeRadar([synthetic_dump(85.0, 120.0)])
    radar.rearm_results = [False, False, True]
    worker, _logs = started(radar)
    stop_workers(worker)
    swing = time.time()
    worker.trigger(swing)
    worker.verdict_for(swing, 120.0)

    assert wait_until(lambda: worker.armed)
    assert radar.calls.count(("rearm", 16)) == 3
    assert worker.enabled


def test_stopping_closes_the_port(stop_workers):
    radar = FakeRadar()
    worker, _logs = started(radar)

    worker.stop(timeout_s=2.0)

    assert not worker.is_alive()
    assert radar.calls[-1] == "disconnect"


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (ConnectionError("No reply from OPS243 on /dev/ttyAMA0"), "No reply from OPS243"),
        (ConnectionError("Failed to connect to /dev/ttyAMA0"), "Failed to connect"),
    ],
)
def test_a_missing_ops_prints_one_warning_and_turns_the_feature_off(error, said):
    logs = []
    radar = FakeRadar(connect_error=error)
    worker = OPS243ClubSpeed("/dev/ttyAMA0", radar_factory=lambda port: radar, log=logs.append)

    worker.run()  # what the thread does; returns once it gives up

    assert not worker.enabled
    assert len(logs) == 1
    assert logs[0].startswith("WARNING: OPS243 club speed off: no OPS243 on /dev/ttyAMA0")
    assert said in logs[0]
    assert radar.calls[-1] == "disconnect"
    assert worker.trigger(time.time()) is False
    assert worker.verdict_for(time.time(), 120.0).reason.startswith("OPS243 off: no OPS243")


def test_a_silent_ops_is_tried_again_until_it_answers(stop_workers):
    """Round of 2026-12-19: silent after a power blip, it was never asked again."""
    silent = FakeRadar(connect_error=ConnectionError("No reply from OPS243"))
    radars = [silent, silent, FakeRadar()]
    logs = []
    worker = OPS243ClubSpeed(
        "/dev/ttyAMA0",
        radar_factory=lambda port: radars.pop(0),
        log=logs.append,
        retry_s=0.01,
    )
    stop_workers(worker)
    worker.start()

    assert wait_until(lambda: worker.armed)
    assert worker.enabled
    assert worker.off_reason is None
    assert [line.startswith("WARNING") for line in logs] == [True, False]


def test_an_ops_lost_mid_session_comes_back(stop_workers):
    broken = FakeRadar([serial.SerialException("device disconnected")] * 3)
    radars = [broken, FakeRadar()]
    worker = OPS243ClubSpeed(
        "/dev/ttyAMA0", radar_factory=lambda port: radars.pop(0), log=lambda _l: None, retry_s=0.01
    )
    stop_workers(worker)
    worker.start()
    assert wait_until(lambda: worker.armed)

    for _ in range(3):
        assert wait_until(lambda: worker.armed)
        worker.trigger(time.time())
        assert wait_until(lambda: worker.armed or not radars)

    assert wait_until(lambda: not radars and worker.armed)
    assert worker.enabled


def test_stopping_ends_the_retries():
    silent = FakeRadar(connect_error=ConnectionError("No reply from OPS243"))
    worker = OPS243ClubSpeed(
        "/dev/ttyAMA0", radar_factory=lambda port: silent, log=lambda _l: None, retry_s=60.0
    )
    worker.start()
    assert wait_until(lambda: not worker.enabled)

    worker.stop(timeout_s=2.0)

    assert not worker.is_alive()


def test_an_ops_stuck_at_a_slow_baud_is_turned_off():
    logs = []
    radar = FakeRadar(baud=19200)
    worker = OPS243ClubSpeed("/dev/ttyAMA0", radar_factory=lambda port: radar, log=logs.append)

    worker.run()

    assert not worker.enabled
    assert "only reached 19200 baud, 23 s per dump" in logs[0]


# -- results by trigger time ------------------------------------------------------


def test_results_are_matched_to_the_swing_by_trigger_time(stop_workers):
    now = [100.0]
    radar = FakeRadar([synthetic_dump(85.0, 120.0), synthetic_dump(90.0, 125.0)])
    logs = []
    worker = OPS243ClubSpeed(
        "/dev/fake-ops", radar_factory=lambda port: radar, log=logs.append, clock=lambda: now[0]
    )
    worker.start()
    stop_workers(worker)
    for swing in (100.0, 112.0):
        now[0] = swing + 0.004
        assert wait_until(lambda: worker.armed)
        assert worker.trigger(swing)
        assert worker.wait_near(swing) is not None

    assert worker.near(100.2).trigger_timestamp == 100.0
    assert worker.near(111.7).trigger_timestamp == 112.0
    assert worker.near(106.0) is None
    assert worker.near(100.6) is None  # 0.5 s tolerance
    assert worker.near(100.6, tolerance_s=1.0).trigger_timestamp == 100.0
    assert worker.near(112.0).ball_speed_mph == pytest.approx(125.0, abs=0.3)


def test_a_swing_waits_while_its_own_dump_is_in_flight(stop_workers):
    radar = FakeRadar([synthetic_dump(85.0, 120.0)])
    radar.hold = threading.Event()
    worker, _logs = started(radar)
    stop_workers(worker)
    swing = time.time()
    worker.trigger(swing)
    threading.Timer(0.15, radar.hold.set).start()

    began = time.monotonic()
    found = worker.wait_near(swing, timeout_s=2.0)

    assert found is not None and found.status == "ok"
    assert 0.1 < time.monotonic() - began < 1.5


def test_a_swing_the_ops_never_took_does_not_wait(stop_workers):
    radar = FakeRadar([synthetic_dump(85.0, 120.0)])
    radar.hold = threading.Event()
    worker, _logs = started(radar)
    stop_workers(worker)
    swing = time.time()
    worker.trigger(swing)

    began = time.monotonic()
    assert worker.wait_near(swing + 30.0, timeout_s=2.0) is None
    assert time.monotonic() - began < 0.05
    radar.hold.set()


def test_a_dump_slower_than_the_wait_costs_only_the_club_speed(stop_workers):
    radar = FakeRadar([synthetic_dump(85.0, 120.0)])
    radar.hold = threading.Event()
    worker, _logs = started(radar)
    stop_workers(worker)
    swing = time.time()
    worker.trigger(swing)

    began = time.monotonic()
    verdict = worker.verdict_for(swing, 120.0, wait_s=0.1)

    assert verdict.club_speed_mph is None
    assert verdict.reason == "OPS dump still in flight (waited too long)"
    assert time.monotonic() - began < 0.5
    radar.hold.set()


# -- the real driver over a fake J3 UART ---------------------------------------------


class FakeOPSPort:
    """The OPS243-A on the Pi's J3 UART, as far as the club-speed worker uses it.

    Answers ?V only at 230,400 baud, takes mode commands silently, answers S!
    with a dump, and (``streaming``) behaves like a factory-CW board that sends
    a speed line on any motion until it is told PI.
    """

    def __init__(self, baudrate, *, dump="", answers=True, streaming=False):
        self.baudrate = baudrate
        self.dump = dump.encode()
        self.answers = answers
        self.streaming = streaming
        self.is_open = True
        self.timeout = 1.0
        self.writes = []
        self._pending = b""

    @property
    def in_waiting(self):
        return len(self._pending) + (6 if self.streaming else 0)

    def read(self, n=1):
        if not self._pending and self.streaming:
            self._pending = b"0.61\r\n"
        chunk, self._pending = self._pending[:n], self._pending[n:]
        return chunk

    def reset_input_buffer(self):
        self._pending = b""

    def write(self, data):
        data = bytes(data)
        self.writes.append(data)
        if data == b"?V" and self.answers and self.baudrate == 230400:
            self._pending += b'{"Version":"1.3.3"}\r\n'
        elif data == b"PI":
            self.streaming = False
        elif data.startswith(b"S!"):
            self._pending += self.dump
        return len(data)

    def flush(self):
        pass

    def close(self):
        self.is_open = False


def fake_uart(**kwargs):
    opened = []

    def factory(*_args, **kw):
        port = FakeOPSPort(kw["baudrate"], **kwargs)
        opened.append(port)
        return port

    return opened, factory


def test_the_driver_over_the_uart_turns_a_recorded_swing_into_its_club_speed(tmp_path):
    """Driver shot 10 of the committed session: TrackMan 151.8 mph ball, 104.5
    club; the production pick reads 102.1 from this dump."""
    opened, factory = fake_uart(dump=recorded_dump(10))
    logs = []
    worker = OPS243ClubSpeed("/dev/ttyAMA0", log=logs.append, save_path=tmp_path / "ops243.jsonl")
    with patch("openflight.ops243.serial.Serial", side_effect=factory):
        worker.start()
        try:
            assert wait_until(lambda: worker.armed, timeout_s=5.0), logs
            swing = time.time()
            assert worker.trigger(swing)
            verdict = worker.verdict_for(swing, 151.8, club="driver", wait_s=3.0)
            assert wait_until(lambda: worker.armed, timeout_s=3.0)
        finally:
            worker.stop()

    assert verdict.club_speed_mph == pytest.approx(102.1, abs=0.1)
    assert verdict.smash == pytest.approx(151.8 / 102.1, abs=0.01)
    assert verdict.capture["trigger_offset_ms"] == pytest.approx(68.0)
    assert verdict.capture["ops_trigger_lag_ms"] is not None
    port = opened[-1]
    written = b"".join(port.writes)
    assert written.index(b"PI") < written.index(b"GC") < written.index(b"S#16\r")
    assert written.index(b"S#16\r") < written.index(b"S!\r")
    assert written.endswith(b"PAS?")  # re-armed after the dump, and its rate asked for
    analysis = str(REPO / "scripts" / "analysis")
    if analysis not in sys.path:
        sys.path.insert(0, analysis)
    from replay_captures import load_captures  # pylint: disable=import-outside-toplevel

    replayable = load_captures(str(tmp_path / "ops243.jsonl"))
    assert len(replayable) == 1
    assert replayable[0]["i_samples"] == recorded_capture(10)["i_samples"]


def test_a_streaming_factory_board_is_idled_before_the_connect_drain():
    """2026-11-19: factory CW mode streamed speed lines and connect() never quiesced."""
    opened, factory = fake_uart(streaming=True)
    radar = OPS243Radar(port="/dev/ttyAMA0")
    with patch("openflight.ops243.serial.Serial", side_effect=factory):
        began = time.monotonic()
        assert radar.connect(idle_first=True)

    assert time.monotonic() - began < 3.0
    assert b"PI" in opened[-1].writes


def test_a_port_that_cannot_open_turns_club_speed_off():
    logs = []
    worker = OPS243ClubSpeed("/dev/ttyAMA0", log=logs.append)
    with patch(
        "openflight.ops243.serial.Serial",
        side_effect=serial.SerialException("could not open port /dev/ttyAMA0"),
    ):
        worker.run()

    assert not worker.enabled
    assert len(logs) == 1 and "could not open port" in logs[0]


def test_a_radar_that_never_answers_turns_club_speed_off():
    logs = []
    _opened, factory = fake_uart(answers=False)
    worker = OPS243ClubSpeed("/dev/ttyAMA0", log=logs.append)
    with patch("openflight.ops243.serial.Serial", side_effect=factory):
        worker.run()

    assert not worker.enabled
    assert len(logs) == 1 and "No reply from OPS243" in logs[0]


def test_trigger_capture_records_when_s_went_out_and_the_dump_began():
    _opened, factory = fake_uart(dump=synthetic_dump(85.0, 120.0))
    radar = OPS243Radar(port="/dev/ttyAMA0", negotiate_baud=False)
    with patch("openflight.ops243.serial.Serial", side_effect=factory):
        radar._open_serial(230400)  # pylint: disable=protected-access
        before = time.time()
        response = radar.trigger_capture(timeout=2.0)

    assert '"Q"' in response
    assert before <= radar.last_software_trigger_timestamp
    assert radar.last_software_trigger_timestamp <= radar.last_software_trigger_first_byte_timestamp


def test_a_reply_that_broke_off_is_given_up_on_soon_only_when_asked_to():
    _opened, factory = fake_uart(dump=BROKEN)
    radar = OPS243Radar(port="/dev/ttyAMA0", negotiate_baud=False)
    with patch("openflight.ops243.serial.Serial", side_effect=factory):
        radar._open_serial(230400)  # pylint: disable=protected-access
        began = time.monotonic()
        assert radar.trigger_capture(timeout=30.0, quiet_s=0.1) == BROKEN
        assert time.monotonic() - began < 1.0


def test_a_pause_inside_a_dump_that_got_going_is_waited_out():
    """USB can hold a dump up for longer than the quiet that ends a broken reply."""
    dump = synthetic_dump(85.0, 120.0).encode()
    began = time.monotonic()

    class Pausing:
        is_open = True
        parts = [(0.0, dump[:5000]), (0.4, dump[5000:])]

        @property
        def in_waiting(self):
            due = self.parts and time.monotonic() - began >= self.parts[0][0]
            return len(self.parts[0][1]) if due else 0

        def read(self, _size):
            return self.parts.pop(0)[1]

        def write(self, _data):
            pass

        flush = reset_input_buffer = lambda self: None

    radar = OPS243Radar(port="/dev/ttyAMA0", negotiate_baud=False)
    radar.serial = Pausing()

    assert len(radar.trigger_capture(timeout=5.0, quiet_s=0.1)) == len(dump)


def test_the_rolling_buffer_setup_takes_a_transmit_power():
    opened, factory = fake_uart()
    radar = OPS243Radar(port="/dev/ttyAMA0", negotiate_baud=False)
    with patch("openflight.ops243.serial.Serial", side_effect=factory):
        radar._open_serial(230400)  # pylint: disable=protected-access
        radar.configure_for_rolling_buffer(pre_trigger_segments=16, transmit_power=5)

    assert b"P5" in opened[-1].writes
    assert radar.rolling_buffer_armed


def test_a_dump_at_the_wrong_sampling_rate_is_read_at_its_rate_and_the_ops_is_set_up_again(
    stop_workers,
):
    """Garage 2026-12-12 17:05-17:10: the board sampled at its 10 ksps default,
    so its trigger sat 205 ms into the buffer (16 segments of 12.8 ms), not 68.
    Read at 30 ksps that dump gave 25-65 mph "balls" and a 90 mph "club" that
    sent a ~93 mph punch to the screen at 120 mph. 2026-12-23 lost a real chip
    (seq 85, 33.2 mph) to such a dump left unread, so it is now read at the rate
    its split names. At 10 ksps any speed above ~70 mph folds back into the
    readings, so the read says so (``folds_above_mph``): it never overrules a
    faster TI ball, and never gives a club speed against one. The board is
    configured again for the next swing."""
    wrong = synthetic_dump(85.0, 120.0).replace('"10.068"', '"10.205"')
    radar = FakeRadar([wrong, synthetic_dump(85.0, 120.0)])
    worker, logs = started(radar)
    stop_workers(worker)
    swing = time.time()
    worker.trigger(swing)

    verdict = worker.verdict_for(swing, 121.0, club="9-iron")

    assert verdict.club_speed_mph is None
    assert verdict.capture["status"] == "ok"
    assert "read as S#16 at 10 ksps" in verdict.capture["detail"]
    assert verdict.capture["folds_above_mph"] == pytest.approx(69.5, abs=0.5)
    assert verdict.capture["sample_rate_hz"] == 10000
    evidence = worker.evidence_for(swing)
    assert evidence is not None and evidence.folds_above_mph == pytest.approx(69.5, abs=0.5)
    assert unseen_ti_ball(worker.near(swing), 121.0) is None
    assert wait_until(lambda: sum(1 for c in radar.calls if c[0] == "configure") == 2)
    assert ("rearm", 16) not in radar.calls
    assert any("not sampling at 30 ksps" in line for line in logs)

    assert wait_until(lambda: worker.armed)
    later = time.time() + 1.0
    worker.trigger(later)
    assert worker.verdict_for(later, 121.0, club="9-iron").club_speed_mph == pytest.approx(
        85.0, abs=0.2
    )


@pytest.mark.parametrize(
    ("offset_ms", "settings"),
    [
        (26.0, (30000, 6)),
        (205.0, (10000, 16)),
        (150.0, None),
        # a 10 ksps dump at S#6 sits where 30 ksps S#18 would: never seen, so unread
        (76.8, None),
        (12.8, None),  # 10 ksps S#1 = 30 ksps S#3
    ],
)
def test_the_boards_setting_is_read_from_where_its_trigger_sits(offset_ms, settings):
    """2026-12-23: 26 ms is S#6 at 30 ksps (seq 12 read 127.4 against the TI's
    129.5; Dec 11 #34 109.8 against 110.2); 205 ms is S#16 at 10 ksps. Only
    those two fallbacks have been seen; any other split is left unread, since a
    10 ksps dump at S#n looks like 30 ksps at S#3n and would read 3x too fast."""
    assert settings_from_split(offset_ms, 4096) == settings


@pytest.mark.parametrize(
    ("dump_s", "settings"), [(1.89, (30000, 6)), (1.84, (30000, 6)), (2.16, None)]
)
def test_a_dump_slower_than_its_setting_allows_was_sampled_slower(dump_s, settings):
    """25.6 ms is S#6 at 30 ksps (111 ms sampled after the trigger) and also S#2
    at 10 ksps (384 ms). The saved S#6 dumps took 1.89 s for 41075 bytes at
    230400 baud (1.78 s on the wire); one sampled at 10 ksps would take ~2.16 s."""
    transfer = 41075 / 23040.0
    assert settings_from_split(25.6, 4096, dump_s=dump_s, transfer_s=transfer) == settings


def test_a_folded_dump_gives_no_club_speed():
    """At 10 ksps a 9-iron's 80+ mph club folds to a slower reading: a chip's
    ball can match the TI and still carry a wrong club."""
    capture = OPSCapture(0.0, "ok", ball_speed_mph=33.0, club_speed_mph=24.0, folds_above_mph=69.5)

    verdict = judge_club_speed(capture, 33.5)

    assert verdict.club_speed_mph is None
    assert "low rate" in verdict.reason


def test_a_low_rate_dump_folds_fast_speeds():
    assert folding_speed_mph(30000) > 200.0
    assert folding_speed_mph(10000) == pytest.approx(69.5, abs=0.5)


def test_the_rearm_after_each_dump_is_timed_and_saved(stop_workers, tmp_path):
    """The wait before Ready rests on the OPS243's re-arm: measured on the Pi, not guessed."""
    radar = FakeRadar([synthetic_dump(85.0, 120.0)])
    worker, _logs = started(radar, save_path=tmp_path / "ops243.jsonl")
    stop_workers(worker)
    swing = time.time()

    assert worker.trigger(swing) is True
    assert worker.verdict_for(swing, 121.0, club="7-iron").club_speed_mph is not None
    rearm_log = tmp_path / "ops243_rearm.jsonl"
    # written just after the time is kept, so wait for the finished line
    assert wait_until(lambda: rearm_log.exists() and rearm_log.read_text().endswith("\n"))

    assert 0.0 <= worker.rearm_times[0] < 5.0
    [line] = rearm_log.read_text().splitlines()
    entry = json.loads(line)
    assert entry["trigger_timestamp"] == swing
    assert entry["status"] == "ok"
    assert entry["armed_after_s"] == pytest.approx(worker.rearm_times[0], abs=0.001)
    assert "re-armed 1 time(s)" in worker.rearm_summary()


def test_a_failed_rearm_is_not_timed(stop_workers, tmp_path):
    radar = FakeRadar([synthetic_dump(85.0, 120.0)])
    radar.rearm_results = [False, False]
    worker, _logs = started(radar, save_path=tmp_path / "ops243.jsonl")
    stop_workers(worker)
    swing = time.time()

    worker.trigger(swing)
    worker.verdict_for(swing, 121.0, club="7-iron")
    assert wait_until(
        lambda: ("rearm", 16) in radar.calls and radar.calls.count(("rearm", 16)) >= 2
    )

    assert list(worker.rearm_times) == []
    assert not (tmp_path / "ops243_rearm.jsonl").exists()


def test_a_rate_the_board_dropped_while_re_arming_is_set_again_before_the_next_swing(stop_workers):
    """2026-12-23 seq 85: after a normal dump the board fell back to 10 ksps and
    said nothing, and the next swing, a real one, was read too slow to use. The
    rate is asked for after every re-arm, so the swing after it is safe."""
    radar = FakeRadar([synthetic_dump(85.0, 120.0)])
    radar.read_sample_rate = lambda: 10000
    worker, logs = started(radar)
    stop_workers(worker)

    worker.trigger(time.time())

    assert wait_until(lambda: sum(1 for c in radar.calls if c[0] == "configure") == 2)
    assert wait_until(lambda: worker.armed)
    assert any("10000 samples a second after its re-arm" in line for line in logs)


@pytest.mark.parametrize("rate", [30000, None])
def test_a_board_at_its_rate_or_silent_about_it_is_left_armed(stop_workers, rate):
    radar = FakeRadar([synthetic_dump(85.0, 120.0)])
    radar.read_sample_rate = lambda: rate
    worker, _logs = started(radar)
    stop_workers(worker)

    worker.trigger(time.time())

    assert wait_until(lambda: len(worker.rearm_times) == 1)
    assert worker.armed
    assert sum(1 for c in radar.calls if c[0] == "configure") == 1


def test_a_board_that_never_tells_its_rate_is_not_asked_after_every_swing(stop_workers):
    """Each unanswered question keeps the radar from the next swing for its wait."""
    radar = FakeRadar([synthetic_dump(85.0, 120.0)] * 5)
    asked = []
    radar.read_sample_rate = lambda: asked.append(1)
    worker, _logs = started(radar)
    stop_workers(worker)

    for done in range(1, 6):
        assert wait_until(lambda: worker.armed)
        assert worker.trigger(time.time())
        assert wait_until(lambda: len(worker.rearm_times) == done)  # pylint: disable=cell-var-from-loop

    assert len(asked) == MAX_CONSECUTIVE_FAILURES


def test_overload_is_the_share_of_samples_with_either_channel_at_a_rail():
    middle = [2048] * 96

    assert overload_pct([3, 4088, 2048, 2048] + middle, [2048, 4088, 0, 2048] + middle) == 3.0
    assert overload_pct([2048] * 4, [2100] * 4) == 0.0
    assert overload_pct([], []) is None


def test_every_saved_dump_says_how_far_the_ops_was_overloaded(stop_workers, tmp_path):
    """All 75 labelled strikes of 2026-12-23 hit the converter's rails at P3."""
    dump = json.loads("[" + synthetic_dump(85.0, 120.0).strip().replace("\n", ",") + "]")
    i_samples = next(part["I"] for part in dump if "I" in part)
    q_samples = next(part["Q"] for part in dump if "Q" in part)
    i_samples[:41] = [4088] * 41
    radar = FakeRadar([dump_text(i_samples, q_samples)])
    worker, _logs = started(radar, save_path=tmp_path / "ops243.jsonl", transmit_power=5)
    stop_workers(worker)
    swing = time.time()

    worker.trigger(swing)

    assert worker.wait_near(swing).overload_pct == pytest.approx(1.0, abs=0.01)
    saved = json.loads((tmp_path / "ops243.jsonl").read_text())
    assert saved["overload_pct"] == pytest.approx(1.0, abs=0.01)
    assert saved["transmit_power"] == 5
    assert "P5" in worker.overload_summary() and "1.0%" in worker.overload_summary()


# -- the board starting a recording itself (2026-12-24) ------------------------------
#
# Clean hits left no recording: the camera's trigger was the only way to start one.


def self_starting(tmp_path=None, *, dump=None, on_self_start=None, **kwargs):
    """The worker on the real driver, its board allowed to trigger itself."""
    opened, factory = fake_uart(dump=recorded_dump(10) if dump is None else dump)
    logs = []
    worker = OPS243ClubSpeed(
        "/dev/ttyAMA0",
        log=logs.append,
        save_path=None if tmp_path is None else tmp_path / "ops243.jsonl",
        self_trigger_mph=25.0,
        on_self_start=on_self_start,
        **kwargs,
    )
    return worker, opened, factory, logs


def test_a_swing_the_camera_missed_starts_from_the_board(tmp_path):
    starts = []

    def on_self_start(swing, age_s):
        starts.append((swing, age_s, time.time()))

    worker, opened, factory, logs = self_starting(tmp_path, on_self_start=on_self_start)
    with patch("openflight.ops243.serial.Serial", side_effect=factory):
        worker.start()
        try:
            assert wait_until(lambda: worker.armed, timeout_s=8.0), logs
            port = opened[-1]
            # the setup ends by starting the sampling: on the bench of 2026-12-24 the
            # first S! after a setup without it got no answer
            assert b"".join(port.writes).endswith(b"ST-25\rPA")
            fired = time.time()
            port._pending += port.dump  # the board's own dump, no S!
            assert wait_until(lambda: starts, timeout_s=2.0)
            swing, age_s, told = starts[0]
            capture = worker.wait_near(swing, timeout_s=3.0)
            assert wait_until(lambda: worker.armed, timeout_s=5.0)
        finally:
            worker.stop()

    # the board fills 68 ms after its trigger, which the club sets off ~21 ms early
    assert fired - swing == pytest.approx(0.047, abs=0.03)
    assert age_s == pytest.approx(told - swing, abs=0.01)
    assert capture.status == "ok" and capture.self_started
    assert capture.ball_speed_mph == pytest.approx(149.0, abs=5.0)
    written = b"".join(port.writes)
    assert b"S!" not in written
    assert b"S#16\r" in written and b"ST-25\r" in written
    # re-armed with PA alone, then asked for its rate (``_rate_dropped``)
    assert written.endswith(b"PAS?") and not written.endswith(b"S#16\rPAS?")
    saved = json.loads((tmp_path / "ops243.jsonl").read_text().splitlines()[0])
    assert saved["self_started"] is True
    assert worker.self_starts == 1


def test_the_boards_own_dump_serves_the_cameras_trigger_too():
    """Both saw the swing: one dump, kept under the camera's time, and no S! to
    wipe the start of it out of the port."""
    starts = []
    worker, opened, factory, logs = self_starting(on_self_start=lambda *a: starts.append(a))
    with patch("openflight.ops243.serial.Serial", side_effect=factory):
        worker.start()
        try:
            assert wait_until(lambda: worker.armed, timeout_s=8.0), logs
            port = opened[-1]
            swing = time.time()
            with worker._condition:  # both at once: the camera's is queued first
                worker._in_flight = swing
                worker._armed = False
                worker._triggers.put_nowait(swing)
                port._pending += port.dump
            capture = worker.wait_near(swing, timeout_s=3.0)
        finally:
            worker.stop()

    assert capture.status == "ok" and capture.self_started
    assert starts == []
    assert b"S!" not in b"".join(port.writes)


def test_a_self_started_dump_is_kept_under_the_time_the_recorder_gives_it():
    given = time.time() - 0.05
    worker, opened, factory, logs = self_starting(on_self_start=lambda _swing, _age: given)
    with patch("openflight.ops243.serial.Serial", side_effect=factory):
        worker.start()
        try:
            assert wait_until(lambda: worker.armed, timeout_s=8.0), logs
            opened[-1]._pending += opened[-1].dump
            assert wait_until(lambda: worker.near(given, 0.001), timeout_s=3.0)
        finally:
            worker.stop()


def test_a_stray_reply_starts_nothing_and_the_board_stays_armed():
    starts = []
    worker, opened, factory, logs = self_starting(on_self_start=lambda *a: starts.append(a))
    with patch("openflight.ops243.serial.Serial", side_effect=factory):
        worker.start()
        try:
            assert wait_until(lambda: worker.armed, timeout_s=8.0), logs
            port = opened[-1]
            writes = len(port.writes)
            port._pending += b'{"PowerMode":"Active"}\r\n'
            assert wait_until(lambda: not port.in_waiting, timeout_s=1.0)
            time.sleep(0.1)
            assert worker.armed and starts == [] and len(port.writes) == writes
            swing = time.time()
            assert worker.trigger(swing)  # and the camera's trigger works as before
            assert worker.wait_near(swing, timeout_s=3.0).status == "ok"
        finally:
            worker.stop()


def noise_dump() -> str:
    rng = np.random.default_rng(1)
    return dump_text(*(np.round(2048 + rng.normal(0, 2, 4096)) for _ in range(2)))


def lamp_iq(*, zeros: int = 0, flash: float = 230.0, rate: int = 120):
    """A lamp's echo: a burst twice a mains cycle, going both ways, as the board sends it.

    ``zeros`` samples at the start were not taken yet: the board had just been re-armed."""
    rng = np.random.default_rng(2)
    t = np.arange(4096) / 30000.0
    phase = (t * rate) % 1.0
    burst = np.where(phase < 0.12, np.sin(2 * np.pi * phase / 0.12) * flash, 0.0)
    i_samples = np.round(2048 + burst + rng.normal(0, 3, 4096))
    q_samples = np.round(2048 + 0.4 * burst + rng.normal(0, 3, 4096))
    i_samples[:zeros] = q_samples[:zeros] = 0
    return i_samples, q_samples


def iq(i_samples, q_samples) -> IQCapture:
    return IQCapture(10.0, 10.068, list(i_samples), list(q_samples))


@pytest.mark.parametrize("zeros", [0, 250, 1790, 2050])
def test_a_lamps_pulse_is_known_for_what_it_is(zeros):
    """2026-12-24, a dark room: 120 pulses a second, and nothing else moving."""
    assert only_mains_pulse(iq(*lamp_iq(zeros=zeros)))


def test_what_is_not_a_lamp_is_never_called_one():
    parser = RollingBufferProcessor()
    for text in (noise_dump(), recorded_dump(10), synthetic_dump(30.0, 38.0)):
        assert not only_mains_pulse(parser.parse_capture(text))
    assert not only_mains_pulse(iq(*lamp_iq(rate=97)))  # some other beat
    assert not only_mains_pulse(iq(np.zeros(4096), np.zeros(4096)))
    assert not only_mains_pulse(iq(*lamp_iq(zeros=3000)))  # too little to tell


@pytest.mark.parametrize(("club", "ball"), [(30.0, 38.0), (85.0, 118.0)])
def test_a_hit_in_front_of_a_lamp_is_still_a_hit(club, ball):
    shot = RollingBufferProcessor().parse_capture(synthetic_dump(club, ball))
    flash_i, flash_q = lamp_iq()

    both = iq(np.add(shot.i_samples, flash_i - 2048), np.add(shot.q_samples, flash_q - 2048))

    assert not only_mains_pulse(both)


def run_starts(worker, opened, factory, count):
    """The worker after ``count`` dumps its board started; its time is ``clock``'s."""
    with patch("openflight.ops243.serial.Serial", side_effect=factory):
        worker.start()
        assert wait_until(lambda: worker.armed, timeout_s=8.0)
        for number in range(1, count + 1):
            opened[-1]._pending += opened[-1].dump
            assert wait_until(lambda n=number: worker.self_starts == n, timeout_s=3.0)
            assert wait_until(lambda: worker.armed, timeout_s=8.0)


def test_a_lamp_in_view_is_no_ball_and_turns_the_boards_trigger_off_sooner(tmp_path):
    worker, opened, factory, logs = self_starting(tmp_path, dump=dump_text(*lamp_iq()))
    try:
        run_starts(worker, opened, factory, 1)
        assert worker.self_trigger_on  # once may be chance
        opened[-1]._pending += opened[-1].dump
        assert wait_until(lambda: not worker.self_trigger_on and worker.armed, timeout_s=8.0)
    finally:
        worker.stop()

    saved = [json.loads(line) for line in (tmp_path / "ops243.jsonl").read_text().splitlines()]
    assert [row["status"] for row in saved] == ["no_ball", "no_ball"]
    assert all("120 times a second" in row["detail"] and row["i_samples"] for row in saved)
    assert any("a lamp in view" in line and "off for 10 minutes" in line for line in logs)


def test_a_board_that_keeps_firing_on_nothing_loses_its_own_trigger():
    """Each empty dump leaves the radar deaf for 2.5 s: that would cost hits."""
    worker, opened, factory, logs = self_starting(dump=noise_dump())
    with patch("openflight.ops243_club_speed.SELF_FALSE_LIMIT", 2):
        try:
            run_starts(worker, opened, factory, 2)
            assert not worker.self_trigger_on
            assert any("its own trigger fired 2 times" in line for line in logs)
            # Not armed once more first: it fired again into the new settings, and the
            # board neither said its rate nor stayed armed (2026-12-24).
            setup, _mark, since = b"".join(opened[-1].writes).rpartition(b"ST-25\rPA")
            assert setup and since.split(b"US")[0].count(b"PA") == 1  # after the first only
            swing = time.time()
            assert worker.trigger(swing)
            assert worker.wait_near(swing, timeout_s=3.0) is not None
        finally:
            worker.stop()


def test_the_boards_own_trigger_is_tried_again_later():
    worker, opened, factory, logs = self_starting(dump=dump_text(*lamp_iq()))
    with patch("openflight.ops243_club_speed.SELF_PAUSE_S", 1.0):
        try:
            run_starts(worker, opened, factory, 2)
            assert wait_until(lambda: worker.self_trigger_on and worker.armed, timeout_s=8.0)
        finally:
            worker.stop()

    assert any("trying its own trigger again" in line for line in logs)


def test_false_starts_far_apart_do_not_add_up():
    now = [1000.0]
    worker = OPS243ClubSpeed("/dev/null", self_trigger_mph=25.0, clock=lambda: now[0])
    empty = OPSCapture(0.0, "no_ball")

    for _swing in range(20):  # practice swings, one every 15 s
        assert worker._false_start(empty) is None
        now[0] += 15.0
    assert worker._false_start(OPSCapture(0.0, "ok")) is None


def test_older_firmware_keeps_the_cameras_trigger_and_says_so():
    class OldBoard(FakeRadar):
        def configure_for_internal_speed_trigger(self, **_kwargs):
            raise RuntimeError("requires OPS243-A firmware v1.3.2")

    radar = OldBoard()
    worker, logs = started(radar, self_trigger_mph=25.0)
    try:
        assert worker.armed and not worker.self_trigger_on
        assert any(call[0] == "configure" for call in radar.calls if isinstance(call, tuple))
        assert any("can't start a recording itself" in line for line in logs)
    finally:
        worker.stop()
