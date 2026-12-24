"""The readout queue, the TI supervisor and the Ready light working as one.

Swings in the TI's readout are kept by ``ReadoutQueue``; swings while the TI
restarts are kept by ``SwitchingMonitor``. In the recorder the first stands in
front of the second, and Ready must come in every state of the TI.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from openflight.iwr6843.readout_queue import TI_BUSY_ERROR, ReadoutQueue
from openflight.iwr6843.supervisor import TI_OFFLINE_ERROR, SwitchingMonitor
from openflight.measuring_status import MEASURING, READY
from tests.test_camera_motion_capture_ops243 import FakeOps, recorder
from tests.test_readout_window import FakeClock, FakeTi, reporter_with, stop, wait_for
from tests.test_ti_restart_review import NearOps, RigCamera, _worker, ti_offline_capture


class SupervisedTi(FakeTi):
    """The fake TI, telling its status callback as the real monitor does."""

    def __init__(self, on_status=lambda _state: None):
        super().__init__()
        self.on_status = on_status
        self.lost = False
        self.configuring = False

    def notify_trigger(self, timestamp):
        taken = super().notify_trigger(timestamp)
        if taken:
            self.on_status(MEASURING)
        return taken

    def finish(self, raw=b"dump"):
        super().finish(raw)
        self.on_status(READY)


@pytest.fixture
def rig():
    clock = FakeClock()
    switch = SwitchingMonitor(hold_s=2.4, clock=clock)
    readout = ReadoutQueue(switch, clock=clock, wall_clock=clock, log=lambda _line: None)
    return SimpleNamespace(clock=clock, switch=switch, readout=readout)


def drain(readout):
    out = []
    while (capture := readout.capture_for_shot(None, timeout_s=0)) is not None:
        out.append(capture)
    return out


# -- swings through both ------------------------------------------------------


def test_a_swing_in_the_readout_of_a_supervised_ti_is_kept(rig):
    """Without ``capture_busy`` on the switch the queue took the TI for idle
    and the swing vanished."""
    ti = SupervisedTi()
    rig.switch.attach(ti)

    assert rig.readout.notify_trigger(1000.0)
    assert rig.readout.capture_busy
    rig.clock.now += 2.05
    assert rig.readout.notify_trigger(1002.05)
    ti.finish()
    assert not rig.readout.capture_busy
    rig.clock.now += 2.0

    first, second = drain(rig.readout)
    assert (first.sequence, first.valid) == (1, True)
    assert (second.sequence, second.trigger_timestamp) == (2, 1002.05)
    assert second.error == TI_BUSY_ERROR


def test_swings_before_and_after_the_ti_comes_up_come_out_in_order(rig):
    ti = SupervisedTi()

    assert rig.readout.notify_trigger(1000.0)  # the TI is still restarting
    assert not rig.readout.capture_busy
    rig.clock.now += 2.1
    rig.switch.attach(ti)  # the supervisor hands over
    assert rig.readout.notify_trigger(1002.1)
    rig.clock.now += 2.1
    assert rig.readout.notify_trigger(1004.2)  # in the TI's first readout
    ti.finish()
    rig.clock.now += 2.0

    out = drain(rig.readout)
    assert [c.trigger_timestamp for c in out] == [1000.0, 1002.1, 1004.2]
    assert [c.sequence for c in out] == [1, 2, 3]
    assert [c.error for c in out] == [TI_OFFLINE_ERROR, None, TI_BUSY_ERROR]


@pytest.mark.parametrize("state", ["lost", "configuring"])
def test_a_ti_that_went_silent_or_is_being_configured_gets_no_swing(rig, state):
    """Its dump would time out, or hold frames from after the swing."""
    ti = SupervisedTi()
    rig.switch.attach(ti)
    rig.readout.notify_trigger(1000.0)
    ti.finish()
    assert [c.sequence for c in drain(rig.readout)] == [1]
    setattr(ti, state, True)

    assert not rig.switch.live
    assert rig.readout.notify_trigger(1010.0)
    assert not rig.readout.capture_busy and ti.edges == [1000.0]

    setattr(ti, state, False)  # running again
    assert rig.readout.notify_trigger(1020.0) and ti.edges == [1000.0, 1020.0]
    ti.finish()
    rig.clock.now += 2.4
    kept, after = drain(rig.readout)
    assert (kept.sequence, kept.error) == (2, TI_OFFLINE_ERROR)
    assert (after.sequence, after.valid) == (3, True)


def test_the_supervised_monitor_tells_the_kiosk_when_its_readout_ends(tmp_path, monkeypatch):
    """The status callback has to go in with each monitor the supervisor builds."""
    built = []

    def start_radar(args, session_dir, *, port, status_callback):
        built.append((port, status_callback))
        return SupervisedTi(status_callback), None

    monkeypatch.setattr(recorder, "start_radar", start_radar)
    calls = []
    status = SimpleNamespace(
        refresh=lambda: calls.append("refresh"), rearmed=lambda at: calls.append("rearmed")
    )
    args = recorder.parse_args(["--iwr6843", "--ti-power-cycle", "off"])
    switch, _calibration, supervisor = recorder.supervise_radar(
        args, tmp_path, status, detect=lambda: "/dev/ttyUSB0"
    )
    supervisor.run()

    assert switch.live and built[0][0] == "/dev/ttyUSB0"
    assert calls == ["refresh"]  # coming up is not the end of a swing
    switch.notify_trigger(1000.0)
    supervisor.monitor.finish()
    assert calls == ["refresh", "rearmed"]


# -- Ready in every state of the TI --------------------------------------------


def kiosk(rig, sent, *, ti_state):
    status = reporter_with(sent)
    status.radar_busy = lambda: rig.readout.capture_busy
    status.ti_radar_state = lambda: ti_state["ti"]
    return status


def test_ready_comes_back_after_a_swing_while_the_ti_needs_its_reset(rig):
    """No readout will ever end, so nothing but the trigger can ask for Ready."""
    sent, ops = [], FakeOps()
    status = kiosk(rig, sent, ti_state={"ti": "needs_reset"})
    on_trigger = recorder.radar_trigger(rig.readout, status, ops)
    status.ready()
    status.start()
    wait_for(sent, 1)

    assert on_trigger(1000.0)
    wait_for(sent, 3)
    status.ready("shot")
    wait_for(sent, 4)
    stop(status)

    assert ops.triggers == [1000.0]
    assert [(m["state"], m.get("pending"), m.get("result")) for m in sent] == [
        ("ready", None, None),
        ("measuring", None, None),
        ("ready", True, None),
        ("ready", None, "shot"),
    ]
    assert {m["ti_radar"] for m in sent} == {"needs_reset"}
    # what the trigger to Ready took is not the re-arm after a TI readout
    assert status.after_readout_s() == recorder.AFTER_READOUT_S


def test_without_the_ti_ready_still_waits_for_the_camera_and_the_speed_radar(rig, monkeypatch):
    """The speed radar's grace starts when the camera is ready, not at the trigger."""
    monkeypatch.setattr(recorder, "REARM_WAIT_S", 0.3)
    sent = []
    status = kiosk(rig, sent, ti_state={"ti": "restarting"})
    start = time.monotonic()
    status.camera_armed = lambda: time.monotonic() - start >= 0.3
    status.speed_radar_armed = lambda: time.monotonic() - start >= 0.45
    on_trigger = recorder.radar_trigger(rig.readout, status)

    on_trigger(1000.0)
    status.start()
    wait_for(sent, 2)
    took = time.monotonic() - start
    stop(status)

    assert took >= 0.44
    assert sent[1]["state"] == "ready" and sent[1]["speed_radar_ready"] is True


def test_with_the_ti_reading_out_the_trigger_leaves_ready_to_its_end(rig):
    rig.switch.attach(SupervisedTi())
    calls = []
    status = SimpleNamespace(
        measuring=lambda: calls.append("measuring"), rearmed=lambda **kw: calls.append(kw)
    )
    on_trigger = recorder.radar_trigger(rig.readout, status)

    on_trigger(1000.0)
    on_trigger(1002.1)  # in the readout

    assert calls == ["measuring", "measuring"]


# -- a refresh, which names no state --------------------------------------------


def test_a_refresh_during_a_held_result_drops_nothing():
    """The TI came back while a missed swing waits for a readout to end."""
    sent = []
    status = reporter_with(sent)
    ti, busy = {"ti": "restarting"}, [False]
    status.ti_radar_state = lambda: ti["ti"]
    status.radar_busy = lambda: busy[0]
    status.ready()
    status.start()
    wait_for(sent, 1)
    status.measuring()
    wait_for(sent, 2)
    busy[0] = True
    status.ready("missed", "why")
    time.sleep(0.1)  # settled while the TI reads out: held

    ti["ti"] = "ok"
    status.refresh()
    wait_for(sent, 3)
    assert sent[2] == {"state": "measuring", "ti_radar": "ok"}

    busy[0] = False
    status.ready("shot")
    wait_for(sent, 4)
    stop(status)
    assert (sent[3]["result"], sent[3]["reason"]) == ("missed", "why")


def test_a_refresh_does_not_overtake_a_ready_still_waiting_for_the_radars():
    """Queued as a report, it made the only Ready look superseded: a recorder
    whose TI came up during start-up never said Ready at all."""
    sent, armed = [], [False]
    status = reporter_with(sent)
    status.camera_armed = lambda: armed[0]
    status.start()
    status.ready()
    time.sleep(0.05)
    status.refresh()
    time.sleep(0.05)
    armed[0] = True
    wait_for(sent, 1)
    stop(status)

    assert status.is_alive() is False
    assert sent and sent[0]["state"] == "ready"


def test_a_refresh_before_anything_was_said_is_harmless():
    sent = []
    status = reporter_with(sent)
    status.refresh()
    status.start()
    time.sleep(0.05)
    assert sent == [] and status.is_alive()
    status.ready("shot")
    wait_for(sent, 1)
    stop(status)
    assert sent[0]["result"] == "shot"


def test_both_kinds_of_notice_go_out_and_unset_fields_do_not():
    sent = []
    status = reporter_with(sent)
    status.radar_notice = lambda: "Net too short"
    status.ti_radar_state = lambda: "restarting"
    status.speed_radar_ok = lambda: True
    status.speed_radar_armed = lambda: True

    status.post({"state": "ready", "result": None, "pending": True, "_completed": 1.0})
    status.radar_notice = lambda: None
    status.post({"state": "measuring", "expected_s": 2.9})

    assert sent == [
        {
            "state": "ready",
            "pending": True,
            "speed_radar_ok": True,
            "speed_radar_ready": True,
            "radar_notice": "Net too short",
            "ti_radar": "restarting",
        },
        {
            "state": "measuring",
            "expected_s": 2.9,
            "speed_radar_ok": True,
            "ti_radar": "restarting",
        },
    ]


# -- measuring --------------------------------------------------------------------


def busy_capture():
    capture = ti_offline_capture()
    capture.error = TI_BUSY_ERROR
    return capture


def test_a_swing_in_the_readout_uses_setups_distances_and_the_case_tilt(tmp_path, monkeypatch):
    """And a hit the clip check missed is kept as unsure, as without the TI."""
    camera = RigCamera()
    worker, posted = _worker(tmp_path, monkeypatch, NearOps(61.4), camera, left=False)

    assert worker.measure(busy_capture()) == "shot"

    assert posted[0]["ball_speed_source"] == "unsure" and posted[0]["ball_speed_mph"] == 61.4
    assert camera.applied[0]["rig"]["tee_range_m"] == 2.6
    assert camera.applied[0]["case_pitch_deg"] == 3.25
    assert camera.applied[0]["case_roll_deg"] == -0.5


@pytest.mark.parametrize(
    ("capture", "result"), [(busy_capture(), "missed"), (ti_offline_capture(), "failed")]
)
def test_only_a_swing_in_the_readout_is_called_missed(tmp_path, monkeypatch, capture, result):
    ops = NearOps(None)
    ops.heard.status = "no_ball"
    worker, posted = _worker(tmp_path, monkeypatch, ops, RigCamera(followed=False), left=None)

    assert worker.measure(capture) == result
    assert posted == []


def test_a_low_rate_dump_next_to_a_ti_ball_gives_way_and_never_crashes(tmp_path, monkeypatch):
    """It once crashed here, losing the swing. A low-rate read may have folded, so
    the TI's own ball stands in for it; with no TI ball it is still a hit heard."""
    worker, _posted = _worker(tmp_path, monkeypatch, NearOps(33.0), None, left=True)
    worker.ops_club_speed.evidence = SimpleNamespace(folds_above_mph=69.5, ball_mph=33.2)

    assert worker.ops_ball_heard(ti_offline_capture(), 34.0) is None
    assert worker.ops_ball_heard(ti_offline_capture(), 110.0) is None
    assert worker.ops_ball_heard(ti_offline_capture(), None) == 33.2


# -- the recorder's own wiring -------------------------------------------------


def test_the_recorder_puts_the_readout_queue_in_front_of_the_supervised_ti(tmp_path, monkeypatch):
    """``main`` run to its end with a TI that never answers and no camera."""
    made = {"sent": []}
    opener = reporter_with(made["sent"]).opener
    supervise, status_class = recorder.supervise_radar, recorder.KioskStatus

    class NoCamera:
        def __init__(self, **kwargs):
            self.settings = kwargs["settings"]
            self.full_frame_reason = None
            self.capture_busy = False

        def start(self):
            pass

        def stop(self):
            pass

        def auto_exposure_status(self):
            return {}

        def capture_for_shot(self, _impact, *, timeout_s):
            status, sent = made["status"], made["sent"]
            wait_for(sent, 1)
            assert made["worker"].on_trigger(time.time()) is True
            wait_for(sent, 3)
            made["wired"] = (
                type(made["monitor"]).__name__,
                status.radar_busy(),
                status.camera_armed(),
            )
            raise KeyboardInterrupt

    class Radar(recorder.RadarWorker):
        def __init__(self, monitor, *args, **kwargs):
            super().__init__(monitor, *args, **kwargs)
            made["monitor"] = monitor

        def run(self):
            """Measures nothing here: this is about the wiring."""
            self.stop_event.wait(30.0)

    class Worker(recorder.TriggerWorker):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made["worker"] = self

    def kiosk_status(url, **kwargs):
        made["status"] = status_class(url, opener=opener, **kwargs)
        return made["status"]

    monkeypatch.setattr(recorder, "CameraCaptureRuntime", NoCamera)
    monkeypatch.setattr(recorder, "RadarWorker", Radar)
    monkeypatch.setattr(recorder, "TriggerWorker", Worker)
    monkeypatch.setattr(recorder, "KioskStatus", kiosk_status)
    monkeypatch.setattr(recorder, "supervise_radar", lambda *a: supervise(*a, detect=lambda: None))

    argv = ["--iwr6843", "--trigger", "ball", "--outdir", str(tmp_path), "--preview-port", "0"]
    argv += ["--ti-power-cycle", "off", "--status-to", "http://127.0.0.1:1/x"]
    assert recorder.main([*argv, "--no-camera-launch"]) == 0

    assert made["wired"] == ("ReadoutQueue", False, True)
    states = [(m["state"], m.get("pending"), m.get("ti_radar")) for m in made["sent"][:3]]
    assert states == [
        ("ready", None, "restarting"),
        ("measuring", None, "restarting"),
        ("ready", True, "restarting"),
    ]
    assert made["sent"][-1] == {"state": "offline"}


def test_a_clock_step_reaches_the_radar_behind_the_readout_queue():
    """The recorder tells its monitor that the clock moved; the queue must pass it on."""
    moved = []
    ti = SimpleNamespace(capture_busy=False, clock_moved=lambda: moved.append(True))

    ReadoutQueue(ti).clock_moved()

    assert moved == [True]
