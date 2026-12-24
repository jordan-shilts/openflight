"""A swing made while the radars still read out the last one is never lost.

The camera re-arms 2.0 s after a trigger; the TI refuses one until its dump
is over (2.41 s, 3.6 s when a dump runs long). Rounds of 2026-12-06 to
2026-12-19 left five camera clips 2.05-2.31 s after a trigger with no radar
row and nothing on the screen. ``ReadoutQueue`` turns such a trigger into a
swing without the TI; the recorder measures it with the camera and the
OPS243, or tells the screen it was missed and why. Ready also comes once the
radars have re-armed instead of after the last swing's analysis.
"""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import pytest

from openflight.iwr6843.monitor import IWR6843Capture, IWR6843CaptureMonitor
from openflight.iwr6843.readout_queue import (
    RADAR_START_ERROR,
    TI_BUSY_ERROR,
    ReadoutQueue,
)
from openflight.measuring_status import MeasuringStatus, parse_report
from openflight.ops243_club_speed import OPSCapture
from tests.test_camera_motion_capture_ops243 import FakeOps, radar_worker, recorder
from tests.test_camera_motion_capture_strikes import NO_SWING, FakeSwingOps


class FakeClock:
    """Both clocks at once: edges are epoch seconds near 1000 in these tests."""

    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class FakeTi:
    """The TI monitor: takes a trigger when idle, then reads out until ``finish``."""

    port = "/dev/ttyUSB0"
    trigger_input_active = None

    def __init__(self):
        self.busy = False
        self.sequence = 0
        self.edges = []
        self.done: list[IWR6843Capture] = []
        self.armed = True
        self.stopped = False

    @property
    def capture_busy(self):
        return self.busy

    def notify_trigger(self, timestamp):
        if not self.armed or self.busy:
            return False
        self.busy = True
        self.edges.append(timestamp)
        return True

    def finish(self, raw=b"dump"):
        self.sequence += 1
        edge = self.edges[-1]
        self.done.append(IWR6843Capture(self.sequence, edge, edge + 2.41, 2.41, raw, None))
        self.busy = False

    def capture_for_shot(self, impact_timestamp, *, timeout_s=12.0):
        return self.done.pop(0) if self.done else None

    def stop(self):
        self.stopped = True


def queue_for(ti, clock, **kwargs):
    lines = []
    readout = ReadoutQueue(ti, clock=clock, wall_clock=clock, log=lines.append, **kwargs)
    return readout, lines


# -- the queue --------------------------------------------------------------


def test_a_swing_the_ti_takes_goes_through_as_before():
    ti, clock = FakeTi(), FakeClock()
    readout, lines = queue_for(ti, clock)

    assert readout.notify_trigger(1000.0)
    ti.finish()

    capture = readout.capture_for_shot(None, timeout_s=0)
    assert capture.valid and capture.sequence == 1 and capture.trigger_timestamp == 1000.0
    assert readout.busy_swings == 0 and lines == []


def test_a_swing_during_the_readout_becomes_one_without_the_ti():
    """2026-12-19 17:49:35.918 then 17:49:37.967: the second clip got nothing."""
    ti, clock = FakeTi(), FakeClock()
    readout, lines = queue_for(ti, clock)

    assert readout.notify_trigger(1000.0)
    clock.now += 2.05
    assert readout.notify_trigger(1002.05)  # the TI is still reading out

    assert readout.busy_swings == 1
    assert "still reading the last swing" in lines[0]
    assert readout.capture_for_shot(None, timeout_s=0) is None  # neither is ready yet

    ti.finish()
    first = readout.capture_for_shot(None, timeout_s=0)
    assert (first.sequence, first.valid) == (1, True)
    # held until the speed radar's own dump would be in
    assert readout.capture_for_shot(None, timeout_s=0) is None
    clock.now += readout.hold_s
    second = readout.capture_for_shot(None, timeout_s=0)
    assert second.sequence == 2 and not second.valid
    assert second.error == TI_BUSY_ERROR and second.raw is None
    assert second.trigger_timestamp == 1002.05


def test_swings_come_out_in_the_order_they_were_hit():
    ti, clock = FakeTi(), FakeClock()
    readout, _lines = queue_for(ti, clock)

    readout.notify_trigger(1000.0)
    readout.notify_trigger(1002.1)  # in the readout
    ti.finish()
    readout.notify_trigger(1002.6)  # the TI takes this one
    ti.finish()

    out = [readout.capture_for_shot(None, timeout_s=0)]
    out.append(readout.capture_for_shot(None, timeout_s=0))  # the stand-in is not due yet
    clock.now += readout.hold_s
    out += [readout.capture_for_shot(None, timeout_s=0) for _ in range(2)]

    assert out[1] is None
    taken = [capture for capture in out if capture is not None]
    assert [c.trigger_timestamp for c in taken] == [1000.0, 1002.1, 1002.6]
    assert [c.sequence for c in taken] == [1, 2, 3]
    assert [c.valid for c in taken] == [True, False, True]


def test_a_swing_just_as_the_dump_ends_goes_to_the_ti():
    """Refused as busy, and the dump is over before the queue asks why."""
    ti, clock = FakeTi(), FakeClock()
    readout, _lines = queue_for(ti, clock)
    readout.notify_trigger(1000.0)
    take = ti.notify_trigger

    def ends_meanwhile(edge):
        taken = take(edge)
        if not taken:
            ti.finish()
        return taken

    ti.notify_trigger = ends_meanwhile
    assert readout.notify_trigger(1002.41)
    ti.finish()

    out = [readout.capture_for_shot(None, timeout_s=0) for _ in range(3)]
    assert [c and c.trigger_timestamp for c in out] == [1000.0, 1002.41, None]
    assert readout.busy_swings == 0


def test_an_echo_of_a_swing_in_the_readout_is_not_a_second_swing():
    """The TI goes idle between the swing it refused and that swing's echo."""
    ti, clock = FakeTi(), FakeClock()
    readout, _lines = queue_for(ti, clock)
    readout.notify_trigger(1000.0)
    assert readout.notify_trigger(1002.38)
    ti.finish()

    assert not readout.notify_trigger(1002.43)
    assert ti.edges == [1000.0]


def test_a_dump_that_fails_at_once_does_not_hold_later_swings_back():
    ti, clock = FakeTi(), FakeClock()
    readout, _lines = queue_for(ti, clock)
    take = ti.notify_trigger
    out = []

    def fails_at_once(edge):
        taken = take(edge)
        ti.finish(raw=None)
        out.append(readout.capture_for_shot(None, timeout_s=0))
        return taken

    ti.notify_trigger = fails_at_once
    readout.notify_trigger(1000.0)
    ti.notify_trigger = take
    ti.busy = True
    readout.notify_trigger(1002.1)
    clock.now += 2.1 + readout.hold_s

    out.append(readout.capture_for_shot(None, timeout_s=0))
    assert [c and c.trigger_timestamp for c in out] == [1000.0, 1002.1]


def test_a_stand_in_waits_for_the_older_ti_dump_still_being_read():
    ti, clock = FakeTi(), FakeClock()
    readout, _lines = queue_for(ti, clock)
    readout.notify_trigger(1000.0)
    readout.notify_trigger(1003.6)  # a dump that runs long (3.6 s)
    clock.now += 10.0

    assert readout.capture_for_shot(None, timeout_s=0) is None
    ti.finish()
    assert readout.capture_for_shot(None, timeout_s=0).trigger_timestamp == 1000.0
    assert readout.capture_for_shot(None, timeout_s=0).trigger_timestamp == 1003.6


def test_a_swing_the_speed_radar_started_leaves_the_ti_free():
    ti, clock = FakeTi(), FakeClock()
    readout, _lines = queue_for(ti, clock)

    assert readout.radar_started(1000.0)
    assert not ti.busy and readout.busy_swings == 0
    assert readout.notify_trigger(1003.0)  # the TI takes the next one
    clock.now += readout.hold_s
    first = readout.capture_for_shot(None, timeout_s=0)
    assert (first.trigger_timestamp, first.error) == (1000.0, RADAR_START_ERROR)
    ti.finish()
    assert readout.capture_for_shot(None, timeout_s=0).valid


def test_an_echo_of_the_swing_just_kept_is_not_a_second_swing():
    ti, clock = FakeTi(), FakeClock()
    readout, _lines = queue_for(ti, clock)
    readout.notify_trigger(1000.0)

    assert readout.notify_trigger(1002.1)
    assert not readout.notify_trigger(1002.15)
    assert readout.busy_swings == 1


def test_a_trigger_the_ti_refuses_for_another_reason_changes_nothing():
    """Not armed (starting or stopping) is not a readout: nothing is made up."""
    ti, clock = FakeTi(), FakeClock()
    ti.armed = False
    readout, lines = queue_for(ti, clock)

    assert not readout.notify_trigger(1000.0)
    assert readout.capture_for_shot(None, timeout_s=0) is None
    assert readout.busy_swings == 0 and lines == []


def test_after_stop_the_swings_kept_still_come_out():
    ti, clock = FakeTi(), FakeClock()
    readout, _lines = queue_for(ti, clock)
    readout.notify_trigger(1000.0)
    readout.notify_trigger(1002.1)

    readout.stop()

    assert ti.stopped
    assert readout.capture_for_shot(None, timeout_s=0).trigger_timestamp == 1002.1
    assert readout.capture_for_shot(None, timeout_s=0) is None


def test_a_ti_edge_that_never_gets_a_capture_does_not_hold_the_swings_after_it():
    ti, clock = FakeTi(), FakeClock()
    readout, _lines = queue_for(ti, clock)
    readout.notify_trigger(1000.0)  # its dump never comes back
    readout.notify_trigger(1002.1)

    clock.now += 31.0

    assert readout.capture_for_shot(None, timeout_s=0).trigger_timestamp == 1002.1


def test_capture_for_shot_waits_for_a_stand_in_to_fall_due():
    ti = FakeTi()
    readout = ReadoutQueue(ti, hold_s=0.15, log=lambda _line: None)
    readout.notify_trigger(time.time())
    readout.notify_trigger(time.time() + 2.1)
    ti.finish()

    assert readout.capture_for_shot(None, timeout_s=1.0).valid
    started = time.monotonic()
    capture = readout.capture_for_shot(None, timeout_s=1.0)

    assert capture is not None and capture.error == TI_BUSY_ERROR
    assert 0.05 <= time.monotonic() - started < 0.9


def test_the_ti_monitor_says_when_it_is_reading_out(tmp_path):
    config = tmp_path / "ti.cfg"
    config.write_text("chirpCfg 0 0 0 0 0 0 0 1\nchirpCfg 1 1 0 0 0 0 0 4\n")
    monitor = IWR6843CaptureMonitor(
        config_path=config, output_dir=tmp_path, radar=SimpleNamespace(port="x")
    )
    assert not monitor.capture_busy

    monitor._capture_active = True  # pylint: disable=protected-access
    assert monitor.capture_busy
    monitor._capture_active = False  # pylint: disable=protected-access
    monitor._events.put_nowait(12.0)  # pylint: disable=protected-access
    assert monitor.capture_busy


# -- the trigger path -------------------------------------------------------


def test_a_swing_in_the_readout_still_asks_the_speed_radar_and_shows_the_wait():
    ti, clock = FakeTi(), FakeClock()
    readout, _lines = queue_for(ti, clock)
    ops = FakeOps()
    status = SimpleNamespace(calls=[], measuring=lambda: status.calls.append("measuring"))
    on_trigger = recorder.radar_trigger(readout, status, ops)

    assert on_trigger(1000.0)
    assert on_trigger(1002.1)

    assert ops.triggers == [1000.0, 1002.1]
    assert status.calls == ["measuring", "measuring"]


# -- measuring a swing without the TI -----------------------------------------


def busy_capture(timestamp=1795149156.926):
    return SimpleNamespace(
        sequence=7,
        trigger_timestamp=timestamp,
        completed_timestamp=timestamp,
        dump_duration_s=0.0,
        path=None,
        valid=False,
        raw=None,
        error=TI_BUSY_ERROR,
    )


class TimingCamera:
    """The camera timed the ball itself (``camera_ball``)."""

    def __init__(self, speed=None):
        self.speed = speed

    def camera_ball(self, capture, rig, record, **kw):
        if self.speed is None:
            return None
        return {"ball_speed_mph": self.speed, "ball_speed_source": "camera"}

    def log_club(self, capture, record):
        pass


class RefusedOps(FakeSwingOps):
    """The speed radar was still re-arming: it kept a "refused" note, no evidence."""

    def __init__(self):
        super().__init__(None)

    def evidence_for(self, timestamp, *, wait_s=1.0):
        return None

    def near(self, timestamp):
        return OPSCapture(timestamp, "refused", detail="the last dump is still in flight")


def busy_worker(tmp_path, monkeypatch, ops, *, camera, left):
    worker, posted = radar_worker(tmp_path, monkeypatch, ops)
    worker.ball_sizes = SimpleNamespace(left_near=lambda _t: left)
    worker.camera_launch = camera
    monkeypatch.setattr(recorder, "CAMERA_CONFIRM_WAIT_S", 0.0)
    return worker, posted


def logged(tmp_path):
    return json.loads((tmp_path / "radar.jsonl").read_text())


def test_a_swing_in_the_readout_only_the_camera_timed_is_unsure(tmp_path, monkeypatch, capsys):
    worker, posted = busy_worker(
        tmp_path, monkeypatch, RefusedOps(), camera=TimingCamera(31.4), left=True
    )

    assert worker.measure(busy_capture()) == "shot"

    # no radar was free to see it: on the screen, never sent to a simulator
    assert posted == [{"ball_speed_mph": 31.4, "ball_speed_source": "unsure"}]
    record = logged(tmp_path)
    assert record["status_reason_code"] == "unsure_camera_only"
    assert record["readout_busy"] is True and record["error"] == TI_BUSY_ERROR
    assert "still reading the last swing" in capsys.readouterr().out


def test_a_swing_in_the_readout_the_speed_radar_read_is_posted(tmp_path, monkeypatch):
    from tests.test_camera_motion_capture_strikes import FULL_SWING_WITH_BALL

    worker, posted = busy_worker(
        tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_WITH_BALL), camera=None, left=True
    )

    assert worker.measure(busy_capture()) == "shot"
    assert posted == [{"ball_speed_mph": 102.3, "ball_speed_source": "ops243"}]


def test_a_swing_in_the_readout_the_camera_saw_stay_is_no_ball(tmp_path, monkeypatch):
    """The five clips of 2026-12-06 to 12-19: hands and feet, no ball leaving."""
    worker, posted = busy_worker(
        tmp_path, monkeypatch, RefusedOps(), camera=TimingCamera(None), left=False
    )

    assert worker.measure(busy_capture()) == "no_ball"
    assert posted == []
    assert "missed" not in logged(tmp_path)


@pytest.mark.parametrize("left", [True, None])  # a ball left but was not timed; no clip
def test_a_swing_in_the_readout_nothing_could_measure_is_called_missed(
    tmp_path, monkeypatch, capsys, left
):
    worker, posted = busy_worker(
        tmp_path, monkeypatch, RefusedOps(), camera=TimingCamera(None), left=left
    )

    assert worker.measure(busy_capture()) == "missed"

    assert posted == []
    reason = logged(tmp_path)["missed"]
    assert "TI radar was still reading the last swing" in reason
    assert "speed radar was still re-arming" in reason
    assert "SWING MISSED" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("watched", "extra", "result"),
    [
        (True, {}, "no_ball"),
        (True, {"covered": True, "unclear": [[337, 222, "covered"]]}, "no_ball"),
        (False, {}, "missed"),  # too dark, or a damaged clip: the camera has no word
        # something ball-shaped went from the spot it doubts
        (True, {"unclear": [[300, 234, "slowly"]], "found": [301.0, 235.0, 12.0]}, "missed"),
    ],
)
def test_movement_in_the_readout_with_no_ball_seen_leaving_is_no_missed_swing(
    tmp_path, monkeypatch, watched, extra, result
):
    """2026-12-24: people moving by the monitor, and moving it, came up as missed swings."""
    worker, posted = busy_worker(tmp_path, monkeypatch, RefusedOps(), camera=None, left=None)
    check = {"left": False, "verdict": "unknown", "watched": watched, **extra}
    clip = SimpleNamespace(check=check, clip_path=None)
    worker.ball_sizes = SimpleNamespace(left_near=lambda _t: None, clip_near=lambda _t: clip)

    assert worker.measure(busy_capture()) == result

    assert posted == []
    assert ("missed" in logged(tmp_path)) is (result == "missed")


def test_a_missed_swing_tells_the_screen_why(tmp_path, monkeypatch):
    worker, _posted = busy_worker(
        tmp_path, monkeypatch, RefusedOps(), camera=TimingCamera(None), left=True
    )
    calls = []
    worker.kiosk_status = SimpleNamespace(
        ready=lambda *a: calls.append(a), learn_wait=lambda *a: calls.append(("learn",) + a)
    )

    worker.handle(busy_capture())

    assert len(calls) == 1 and calls[0][0] == "missed"
    assert "still reading the last swing" in calls[0][1]


def test_without_a_speed_radar_the_reason_says_so(tmp_path, monkeypatch):
    worker, _posted = busy_worker(tmp_path, monkeypatch, None, camera=None, left=None)

    assert worker.measure(busy_capture()) == "missed"
    assert "there is no speed radar" in logged(tmp_path)["missed"]


def test_a_speed_radar_that_read_no_swing_is_said_too(tmp_path, monkeypatch):
    ops = FakeSwingOps(NO_SWING)
    ops.near = lambda timestamp: OPSCapture(timestamp, "no_ball")
    worker, _posted = busy_worker(tmp_path, monkeypatch, ops, camera=None, left=True)

    assert worker.measure(busy_capture()) == "missed"
    assert "the speed radar saw no strike (no_ball)" in logged(tmp_path)["missed"]


# -- Ready on the screen ------------------------------------------------------


def reporter_with(sent, **kwargs):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    def opener_ctx(request, timeout):
        sent.append(json.loads(request.data))
        return Response()

    return recorder.KioskStatus("http://127.0.0.1:8080/x", opener=opener_ctx, **kwargs)


def run_reporter(reporter, sent, count, timeout_s=3.0):
    reporter.start()
    deadline = time.monotonic() + timeout_s
    while len(sent) < count and time.monotonic() < deadline:
        time.sleep(0.005)
    reporter.stop_event.set()
    reporter.join(timeout=3.0)


class Rig:
    """The three things that must take the next swing, each armed at its own time.

    ``camera_at``/``ti_at``/``ops_at`` are monotonic times from which each is
    armed (None: never, for now); ``ops_answers`` False is an OPS243 that
    does not answer at all.
    """

    def __init__(self, *, camera_at=0.0, ti_at=0.0, ops_at=0.0, ops_answers=True):
        self.start = time.monotonic()
        self.camera_at, self.ti_at, self.ops_at = camera_at, ti_at, ops_at
        self.ops_answers = ops_answers
        self.ready_seen: list[dict] = []

    def _armed(self, at):
        return at is not None and time.monotonic() - self.start >= at

    def camera(self):
        return self._armed(self.camera_at)

    def ti_busy(self):
        return not self._armed(self.ti_at)

    def ops(self):
        return self._armed(self.ops_at)

    def wire(self, reporter):
        reporter.camera_armed = self.camera
        reporter.radar_busy = self.ti_busy
        reporter.speed_radar_armed = self.ops
        reporter.speed_radar_ok = lambda: self.ops_answers
        return reporter

    def all_armed(self):
        return self.camera() and not self.ti_busy() and (self.ops() or not self.ops_answers)


def recording_reporter(rig, sent, **kwargs):
    """A reporter that also notes, as each Ready goes out, what was armed."""
    reporter = rig.wire(reporter_with(sent, **kwargs))
    post = reporter.post

    def checked(report):
        if report.get("state") == "ready":
            rig.ready_seen.append(
                {"camera": rig.camera(), "ti": not rig.ti_busy(), "ops": rig.ops()}
            )
        return post(report)

    reporter.post = checked
    return reporter


def wait_for(sent, count, timeout_s=3.0):
    deadline = time.monotonic() + timeout_s
    while len(sent) < count and time.monotonic() < deadline:
        time.sleep(0.005)


def stop(reporter):
    reporter.stop_event.set()
    reporter.join(timeout=3.0)


@pytest.mark.parametrize(
    "rig_kwargs",
    [
        {"camera_at": 0.2},  # the motion trigger still in its cooldown
        {"ops_at": 0.2},  # the OPS243 still re-arming after its dump
        {"camera_at": 0.1, "ops_at": 0.25},  # both, one after the other
        {"camera_at": 0.25, "ops_at": 0.1},
    ],
)
def test_ready_waits_until_the_camera_and_the_speed_radar_can_take_a_swing(rig_kwargs):
    rig = Rig(**rig_kwargs)
    sent = []
    reporter = recording_reporter(rig, sent)
    reporter.measuring()
    reporter.rearmed(time.time())  # the TI's readout is over
    reporter.start()

    wait_for(sent, 2)
    stop(reporter)

    assert [item["state"] for item in sent] == ["measuring", "ready"]
    assert sent[1]["pending"] is True and sent[1]["speed_radar_ready"] is True
    assert rig.ready_seen == [{"camera": True, "ti": True, "ops": True}]


def test_no_ready_goes_out_while_the_ti_is_still_reading_out():
    """The last swing's result lands during the next swing's dump: the screen
    stays on that wait, and the result goes out with the next one's."""
    rig = Rig(ti_at=None)
    sent = []
    reporter = recording_reporter(rig, sent)
    reporter.measuring()
    reporter.ready("missed", "the TI radar was still reading the last swing")
    reporter.ready()  # a bare Ready is dropped too
    reporter.start()
    wait_for(sent, 1)
    time.sleep(0.15)
    assert [item["state"] for item in sent] == ["measuring"]

    rig.ti_at = 0.0  # the dump is read
    reporter.rearmed(time.time())
    reporter.ready("no_ball")
    wait_for(sent, 3)
    stop(reporter)

    assert all(seen == {"camera": True, "ti": True, "ops": True} for seen in rig.ready_seen)
    results = [item.get("result") for item in sent[1:]]
    assert "missed" in results  # the held miss outranks the next swing's no-ball
    missed = next(item for item in sent if item.get("result") == "missed")
    assert missed["reason"] == "the TI radar was still reading the last swing"


def test_past_the_cap_ready_says_the_speed_radar_is_not_ready(monkeypatch):
    """The OPS243 is waited for at most REARM_WAIT_S. A Ready after that says a
    swing now gets no club speed, and a plain Ready follows once it re-arms."""
    monkeypatch.setattr(recorder, "REARM_WAIT_S", 0.1)
    rig = Rig(ops_at=None)
    sent = []
    reporter = recording_reporter(rig, sent)
    reporter.measuring()
    reporter.rearmed(time.time())
    reporter.start()
    wait_for(sent, 2)
    time.sleep(0.1)
    assert len(sent) == 2
    assert sent[1] == {
        "state": "ready",
        "pending": True,
        "speed_radar_ok": True,
        "speed_radar_ready": False,
    }

    rig.ops_at = 0.0
    wait_for(sent, 3)
    stop(reporter)

    assert sent[2] == {"state": "ready", "speed_radar_ok": True, "speed_radar_ready": True}
    assert rig.ready_seen[0] == {"camera": True, "ti": True, "ops": False}
    assert rig.ready_seen[1] == {"camera": True, "ti": True, "ops": True}


def test_a_speed_radar_that_does_not_answer_is_not_waited_for():
    rig = Rig(ops_at=None, ops_answers=False)
    sent = []
    reporter = recording_reporter(rig, sent)
    reporter.rearmed(time.time())
    started = time.monotonic()
    reporter.start()

    wait_for(sent, 1)
    stop(reporter)

    assert time.monotonic() - started < 1.0
    # Shown as the speed radar not answering, never as a plain Ready.
    assert sent[0]["speed_radar_ok"] is False


def test_a_ready_at_start_is_not_pending():
    rig = Rig()
    sent = []
    reporter = recording_reporter(rig, sent)
    reporter.rearmed(None)  # the TI armed at start: no wait is ending
    reporter.start()

    wait_for(sent, 1)
    stop(reporter)

    assert "pending" not in sent[0]


def test_the_camera_is_armed_again_only_after_its_cooldown():
    worker = object.__new__(recorder.TriggerWorker)
    worker.motion_triggers = True
    worker.on_trigger = None
    worker.triggers = 0
    worker.runtime = SimpleNamespace(notify_trigger=lambda _stamp: True)
    worker.trigger = SimpleNamespace(settings=SimpleNamespace(cooldown_s=2.0), last_reason="")
    now = [100.0]
    worker._clock = lambda: now[0]  # pylint: disable=protected-access
    worker._armed_after = float("-inf")  # pylint: disable=protected-access
    worker._start_lock = threading.Lock()  # pylint: disable=protected-access
    worker._last_start = None  # pylint: disable=protected-access
    assert worker.camera_armed

    worker.handle_sample(SimpleNamespace(triggered=True, fraction=0.2))
    assert not worker.camera_armed
    now[0] += 1.99
    assert not worker.camera_armed
    now[0] += 0.01
    assert worker.camera_armed


def test_a_held_miss_outranks_the_next_swings_shot():
    sent = []
    reporter = reporter_with(sent)
    reading_out = [True]
    reporter.radar_busy = lambda: reading_out[0]
    reporter.ready("missed", "why")
    reporter.start()
    time.sleep(0.05)
    reading_out[0] = False
    reporter.ready("shot")

    wait_for(sent, 1)
    stop(reporter)

    assert sent[0]["result"] == "missed" and sent[0]["reason"] == "why"


@pytest.mark.parametrize("miss", ["failed", "no_ball", "missed"])
def test_a_miss_after_a_held_shot_comes_after_that_shots_result(miss):
    """The held shot reached the screen during this wait: alone, the miss would
    be taken for that shot's own and dropped."""
    sent = []
    reporter = reporter_with(sent)
    reading_out = [True]
    reporter.radar_busy = lambda: reading_out[0]
    reporter.ready("shot")
    reporter.start()
    time.sleep(0.05)
    reading_out[0] = False
    reporter.ready(miss)

    wait_for(sent, 2)
    stop(reporter)

    assert [item["result"] for item in sent] == ["shot", miss]


def test_a_ready_a_new_swing_overtakes_is_dropped():
    sent = []
    reporter = reporter_with(sent)
    reporter.speed_radar_armed = lambda: False
    reporter.rearmed(time.time())
    reporter.measuring()

    run_reporter(reporter, sent, 1)

    assert [item["state"] for item in sent] == ["measuring"]


def test_the_countdown_learns_the_rearm_after_the_readout():
    sent = []
    clock = [1000.0]
    reporter = reporter_with(sent, clock=lambda: clock[0])
    for completed in (999.6, 999.7, 999.5):
        reporter.rearmed(completed)
    run_reporter(reporter, sent, 3)

    assert reporter.after_readout_s() == pytest.approx(0.4)
    reporter.learn_wait(2.41)
    assert reporter.expected_s == pytest.approx(2.81)


def test_the_monitor_status_callback_starts_the_ready():
    calls = []
    status = SimpleNamespace(rearmed=lambda completed: calls.append(completed))
    on_status = recorder.rearm_notice(status)

    on_status("ready")  # armed at start: the camera is not running yet, main says Ready
    assert calls == []
    on_status("measuring")
    on_status("offline")
    on_status("measuring")
    on_status("ready")  # a readout is over

    assert len(calls) == 1
    assert abs(calls[0] - time.time()) < 5.0


# -- the kiosk side -------------------------------------------------------------


def test_the_kiosk_takes_a_missed_swing_with_its_reason():
    report = parse_report(
        {"state": "ready", "result": "missed", "reason": "  the TI radar was busy  "}
    )
    assert report["result"] == "missed" and report["reason"] == "the TI radar was busy"

    seen = []
    status = MeasuringStatus(
        seen.append,
        timer_factory=lambda *a: SimpleNamespace(
            daemon=True, start=lambda: None, cancel=lambda: None
        ),
    )
    status.report("ready", result="missed", reason="the TI radar was busy")
    assert seen[-1] == {"state": "ready", "result": "missed", "reason": "the TI radar was busy"}


@pytest.mark.parametrize(
    "payload",
    [
        {"state": "ready", "reason": "no result"},
        {"state": "ready", "result": "missed", "reason": 12},
    ],
)
def test_a_reason_needs_a_result_and_must_be_text(payload):
    with pytest.raises(ValueError):
        parse_report(payload)
