"""A shot counts only when the camera and a radar both saw it, and either may start one.

Round of 2026-12-24: clean hits started no recording, because the camera was the only
thing that could. The speed radar can start one too now, and every practice swing it
sees starts one, so a shot needs both: seen by one alone it is unsure (on the screen,
never sent to a simulator), and a practice swing shows nothing at all.
"""

# pylint: disable=protected-access

import json
from types import SimpleNamespace

import numpy as np
import pytest

from openflight.camera.ball_leaves_trigger import HELD_MOVING, NearMiss
from openflight.iwr6843.readout_queue import RADAR_START_ERROR
from openflight.ops243_club_speed import SELF_TRIGGER_MAGNITUDE, OPSCapture, SwingEvidence
from tests.test_camera_motion_capture_ops243 import logged, recorder, swing_capture
from tests.test_camera_motion_capture_strikes import (
    FULL_SWING_NO_BALL,
    FULL_SWING_WITH_BALL,
    NO_SWING,
    FakeSwingOps,
    FollowingCamera,
    measure,
    measurement,
    worker_for,
)
from tests.test_camera_motion_capture_unsure import BallNotSeen, sizes_with


class HeardOps(FakeSwingOps):
    """The speed radar's dump for this swing, with what it is worth."""

    def __init__(self, evidence, status):
        super().__init__(evidence)
        self.status = status

    def near(self, timestamp):
        return OPSCapture(timestamp, self.status)


def radar_started(timestamp=1795149156.926):
    capture = swing_capture(timestamp)
    capture.valid, capture.raw, capture.error = False, None, RADAR_START_ERROR
    capture.completed_timestamp, capture.dump_duration_s = timestamp, 0.0
    return capture


# --- the last word on every shot ------------------------------------------------


def test_a_ball_only_the_radars_saw_is_unsure(tmp_path, monkeypatch, capsys):
    shot = measurement(corrected=101.0)
    worker, posted = worker_for(
        tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_WITH_BALL), shot=shot, camera=BallNotSeen()
    )
    worker.ball_sizes = sizes_with("unknown")
    record = {"ball_found": True}

    worker.post(swing_capture(), {"ball_speed_mph": 101.0}, "7-iron", record, 0.0)

    assert posted == [{"ball_speed_mph": 101.0, "ball_speed_source": "unsure"}]
    assert record["unsure_hit"]["code"] == "unsure_strike_unclear"
    assert "only a radar saw it" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("status", "source"), [("ok", "camera"), ("no_ball", "unsure"), ("refused", "unsure")]
)
def test_a_ball_the_camera_timed_needs_the_speed_radar_too(tmp_path, monkeypatch, status, source):
    """2026-12-12 10:18:02, a soft chip under both radars' floor: still shown."""
    worker, posted = worker_for(tmp_path, monkeypatch, HeardOps(NO_SWING, status))
    record = {}

    payload = {"ball_speed_mph": 14.2, "ball_speed_source": "camera"}
    worker.post(swing_capture(), payload, "lw", record, 0.0)

    assert posted == [{"ball_speed_mph": 14.2, "ball_speed_source": source}]  # never changed
    assert record.get("status_reason_code") == (
        "unsure_camera_only" if source == "unsure" else None
    )


def test_a_ball_both_saw_is_an_ordinary_shot(tmp_path, monkeypatch):
    worker, posted = worker_for(
        tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_WITH_BALL), shot=measurement(corrected=101.0)
    )

    worker.post(swing_capture(), {"ball_speed_mph": 101.0}, "7-iron", {}, 0.0)

    assert posted == [{"ball_speed_mph": 101.0}]


@pytest.mark.parametrize("without", ["camera", "switch"])
def test_a_rig_with_no_camera_to_ask_posts_as_before(tmp_path, monkeypatch, without):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(NO_SWING), camera_left=False)
    if without == "camera":
        worker.ball_sizes = None
    else:
        worker.args.no_camera_confirm = True

    worker.post(swing_capture(), {"ball_speed_mph": 101.0}, "7-iron", {}, 0.0)

    assert posted == [{"ball_speed_mph": 101.0}]


# --- a swing the speed radar started ---------------------------------------------


def test_a_hit_the_camera_missed_the_start_of_is_an_ordinary_shot(tmp_path, monkeypatch):
    worker, posted = worker_for(
        tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_WITH_BALL), camera=FollowingCamera()
    )
    worker.ball_sizes = sizes_with("left", left=True)

    assert measure(worker, monkeypatch, capture=radar_started()) == "shot"

    assert posted[0]["ball_speed_mph"] == 102.3
    assert posted[0]["ball_speed_source"] == "ops243"
    assert logged(tmp_path)["started_by"] == "speed_radar"


@pytest.mark.parametrize(("ball", "source"), [(74.4, "unsure"), (91.0, "ops243")])
def test_a_ball_no_faster_than_the_club_is_unsure_without_the_ti(
    tmp_path, monkeypatch, ball, source
):
    """2026-12-24 11:36: the speed radar took the club (71 mph) for the ball (91)."""
    worker, _posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_WITH_BALL))
    record = {"ops243_strike": {"club_speed_mph": 71.4}}

    payload = {"ball_speed_mph": ball, "ball_speed_source": "ops243"}
    out = worker.doubt_a_club_speed(radar_started(), payload, record)

    assert out == {"ball_speed_mph": ball, "ball_speed_source": source}


@pytest.mark.parametrize("evidence", [FULL_SWING_NO_BALL, FULL_SWING_WITH_BALL, NO_SWING])
@pytest.mark.parametrize("verdict", ["stayed", "unknown"])
def test_a_practice_swing_shows_nothing(tmp_path, monkeypatch, verdict, evidence):
    """Even one whose club the speed radar took for a ball: the camera watched."""
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(evidence), camera=BallNotSeen())
    worker.ball_sizes = sizes_with(verdict)
    worker.ball_sizes.clip_near(0.0).check["watched"] = True
    told = []
    worker.kiosk_status = SimpleNamespace(ready=lambda *a, **k: told.append(a))

    worker.handle(radar_started())

    assert posted == [] and told == []
    assert logged(tmp_path)["started_by"] == "speed_radar"  # kept in the log


@pytest.mark.parametrize(
    ("evidence", "shown"),
    [
        (FULL_SWING_WITH_BALL, True),
        (FULL_SWING_NO_BALL, False),
        (SwingEvidence(0, None, None, chip_ball_mph=31.0), True),
        # a dark room on 2026-12-24: a lamp's pulse, read as a slow ball with no club
        (SwingEvidence(0, None, None, short_ball_mph=18.2), False),
        (SwingEvidence(0, None, None), False),
    ],
)
def test_with_no_view_of_the_ball_only_a_club_and_its_ball_show(
    tmp_path, monkeypatch, evidence, shown
):
    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(evidence), camera=BallNotSeen())
    worker.ball_sizes = sizes_with("unknown")
    worker.ball_sizes.clip_near(0.0).check["watched"] = False

    measure(worker, monkeypatch, capture=radar_started())

    assert [p["ball_speed_source"] for p in posted] == (["unsure"] if shown else [])


# --- one swing, one recording -------------------------------------------------------


class Runtime:
    def __init__(self):
        self.calls = []
        self.accept = True

    def notify_trigger(self, stamp, *, age_s=0.0):
        self.calls.append((stamp, age_s))
        return self.accept


def trigger_worker(tmp_path):
    runtime = Runtime()
    trigger = SimpleNamespace(
        settings=SimpleNamespace(min_fraction=0.008, cooldown_s=2.0), last_reason="", grain=0.0018
    )
    worker = recorder.TriggerWorker(
        runtime, trigger, roi=(0.2, 0.45, 0.6, 0.45), outdir=tmp_path, calibrate=False
    )
    now = [100.0]
    worker._clock = lambda: now[0]
    worker._level_since = now[0]
    return worker, runtime, now


def fired():
    return SimpleNamespace(triggered=True, fraction=0.2)


def test_the_speed_radar_saves_the_clip_around_its_swing(tmp_path):
    worker, runtime, _now = trigger_worker(tmp_path)
    started = []
    worker.on_radar_start = started.append

    assert worker.radar_start(1000.0, 0.047) == 1000.0
    assert runtime.calls == [(1000.0, 0.047)] and started == [1000.0]


def test_the_camera_and_the_radar_on_one_swing_are_one_recording(tmp_path):
    worker, runtime, now = trigger_worker(tmp_path)
    started = []
    worker.on_radar_start = started.append
    worker.handle_sample(fired())
    stamp = runtime.calls[0][0]
    now[0] += 0.05

    assert worker.radar_start(1000.0, 0.047) == stamp  # the camera's stamp, not a new one
    assert len(runtime.calls) == 1 and started == []


def test_a_camera_trigger_just_after_the_radars_start_is_the_same_swing(tmp_path):
    worker, runtime, now = trigger_worker(tmp_path)
    frozen = []
    worker.on_trigger = frozen.append
    worker.radar_start(1000.0, 0.047)
    now[0] += 0.02
    worker.handle_sample(fired())
    assert len(runtime.calls) == 1 and frozen == []

    now[0] += 3.0  # the next swing is its own
    worker.handle_sample(fired())
    assert len(runtime.calls) == 2 and len(frozen) == 1


def test_a_radar_start_the_camera_cannot_take_starts_nothing(tmp_path):
    worker, runtime, _now = trigger_worker(tmp_path)
    runtime.accept = False
    worker.on_radar_start = lambda _stamp: pytest.fail("no clip, no swing")

    assert worker.radar_start(1000.0, 0.047) is None


# --- near misses ----------------------------------------------------------------------


def test_a_near_miss_is_logged_with_its_picture(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(recorder, "save_with_zone", lambda path, *_a: path.write_bytes(b"jpg"))
    worker, _runtime, now = trigger_worker(tmp_path)
    miss = NearMiss(
        99.5, 0.031, HELD_MOVING, 0.0031, 0.0024, 0.0018, 7, np.zeros((40, 64), np.uint8)
    )
    held = [miss]
    worker.trigger.take_near_miss = lambda: held.pop() if held else None

    worker.log_near_misses(SimpleNamespace(fraction=0.001))
    worker.log_near_misses(SimpleNamespace(fraction=0.002))
    now[0] += 61.0
    worker.log_near_misses(SimpleNamespace(fraction=0.001))

    rows = [json.loads(line) for line in (tmp_path / "near_misses.jsonl").read_text().splitlines()]
    assert [row["type"] for row in rows] == ["near_miss", "level"]
    assert rows[0]["held_by"] == HELD_MOVING and rows[0]["changed_pct"] == 3.1
    assert (tmp_path / rows[0]["picture"]).exists()
    assert (rows[1]["grain_pct"], rows[1]["peak_pct"]) == (0.18, 0.2)
    assert "NEAR MISS: 3.1%" in capsys.readouterr().out


# --- options -----------------------------------------------------------------------------


def test_the_speed_radar_starts_nothing_unless_asked():
    args = recorder.parse_args(["--iwr6843", "--ops243-club-speed"])
    assert args.ops243_self_trigger is False and args.ops243_self_trigger_mph == 25.0
    # the level found quiet on the bench: it still said 25 here on 2026-12-24
    assert args.ops243_self_trigger_magnitude == SELF_TRIGGER_MAGNITUDE == 100
    with pytest.raises(SystemExit):
        recorder.parse_args(["--iwr6843", "--ops243-self-trigger"])  # needs the speed radar
