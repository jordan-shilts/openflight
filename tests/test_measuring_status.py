"""The kiosk's ready/measuring status for the camera-triggered radar recorder."""

import json
from types import SimpleNamespace

import pytest

from openflight import server as server_module
from openflight.measuring_status import MeasuringStatus, parse_report


class FakeTimer:
    """Stands in for threading.Timer: fires only when a test says so."""

    created = []

    def __init__(self, interval, function):
        self.interval = interval
        self.function = function
        self.cancelled = False
        self.started = False
        FakeTimer.created.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


@pytest.fixture
def status():
    FakeTimer.created = []
    changes = []
    now = [100.0]
    tracker = MeasuringStatus(changes.append, clock=lambda: now[0], timer_factory=FakeTimer)
    return tracker, changes, now


def test_nothing_reported_means_offline(status):
    tracker, changes, _now = status

    assert tracker.snapshot() == {"state": "offline"}
    assert changes == []


def test_ready_then_measuring_are_each_announced_once(status):
    tracker, changes, _now = status

    tracker.report("ready")
    tracker.report("measuring", expected_s=7.3)

    assert changes == [
        {"state": "ready"},
        {"state": "measuring", "expected_s": 7.3, "elapsed_s": 0.0},
    ]


def test_a_repeated_state_is_a_heartbeat_not_news(status):
    tracker, changes, now = status
    tracker.report("measuring", expected_s=7.3)

    now[0] += 3.0
    reply = tracker.report("measuring", expected_s=9.9)

    # The countdown on screen keeps its start and its length.
    assert len(changes) == 1
    assert reply == {"state": "measuring", "expected_s": 7.3, "elapsed_s": 3.0}


def test_a_late_client_learns_how_far_into_the_wait_it_is(status):
    tracker, _changes, now = status
    tracker.report("measuring", expected_s=7.3)

    now[0] += 2.5

    assert tracker.snapshot() == {"state": "measuring", "expected_s": 7.3, "elapsed_s": 2.5}


def test_the_result_rides_with_ready_once(status):
    tracker, changes, _now = status
    tracker.report("measuring", expected_s=7.3)

    tracker.report("ready", result="no_ball")
    tracker.report("ready")

    assert changes[1:] == [{"state": "ready", "result": "no_ball"}]
    assert tracker.snapshot() == {"state": "ready"}


def test_a_result_is_news_even_when_already_ready(status):
    tracker, changes, _now = status
    tracker.report("ready")

    tracker.report("ready", result="shot")

    assert changes == [{"state": "ready"}, {"state": "ready", "result": "shot"}]


def test_a_recorder_that_goes_quiet_is_shown_offline(status):
    tracker, changes, _now = status
    tracker.report("ready")
    [timer] = FakeTimer.created
    assert timer.started and timer.interval == pytest.approx(30.0)

    timer.function()

    assert changes == [{"state": "ready"}, {"state": "offline"}]
    assert tracker.snapshot() == {"state": "offline"}


def test_each_heartbeat_pushes_the_deadline_back(status):
    tracker, _changes, _now = status
    tracker.report("ready")
    tracker.report("ready")

    first, second = FakeTimer.created
    assert first.cancelled
    assert second.started and not second.cancelled


def test_a_goodbye_needs_no_deadline(status):
    tracker, changes, _now = status
    tracker.report("ready")

    tracker.report("offline")

    assert changes[-1] == {"state": "offline"}
    assert all(timer.cancelled for timer in FakeTimer.created)
    assert len(FakeTimer.created) == 1


def test_expiry_after_a_goodbye_says_nothing_twice(status):
    tracker, changes, _now = status
    tracker.report("ready")
    [timer] = FakeTimer.created
    tracker.report("offline")

    timer.function()

    assert changes == [{"state": "ready"}, {"state": "offline"}]


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (None, "JSON object"),
        ([], "JSON object"),
        ({}, "state must be"),
        ({"state": "busy"}, "state must be"),
        ({"state": "ready", "result": "great"}, "result must be"),
        ({"state": "measuring", "result": "shot"}, "result only comes with state ready"),
        ({"state": "measuring", "expected_s": "7"}, "expected_s"),
        ({"state": "measuring", "expected_s": True}, "expected_s"),
        ({"state": "measuring", "expected_s": 0}, "expected_s"),
        ({"state": "measuring", "expected_s": 600}, "expected_s"),
        ({"state": "measuring", "expected_s": float("nan")}, "expected_s"),
    ],
)
def test_bad_reports_are_refused_by_field(payload, message):
    with pytest.raises(ValueError, match=message):
        parse_report(payload)


def test_a_good_report_is_normalised():
    assert parse_report({"state": "measuring", "expected_s": 7}) == {
        "state": "measuring",
        "result": None,
        "expected_s": 7.0,
    }


# -- the endpoint ---------------------------------------------------------


@pytest.fixture
def kiosk(monkeypatch):
    """A --mock kiosk with its own status tracker and a record of socket events."""
    FakeTimer.created = []
    events = []
    monkeypatch.setattr(
        server_module.socketio,
        "emit",
        lambda event, payload=None, **_kwargs: events.append((event, payload)),
    )
    tracker = MeasuringStatus(server_module._emit_measuring_status, timer_factory=FakeTimer)
    monkeypatch.setattr(server_module, "measuring_status", tracker)
    monkeypatch.setattr(server_module, "monitor", server_module.MockLaunchMonitor())
    return events


def post(payload, remote_addr="127.0.0.1"):
    return server_module.app.test_client().post(
        "/api/shots/measuring", json=payload, environ_base={"REMOTE_ADDR": remote_addr}
    )


def test_the_recorder_starts_the_wait_on_screen(kiosk):
    response = post({"state": "measuring", "expected_s": 7.3})

    assert response.status_code == 200
    assert response.get_json()["state"] == "measuring"
    [(event, payload)] = kiosk
    assert event == "measuring_status"
    assert payload["state"] == "measuring"
    assert payload["expected_s"] == pytest.approx(7.3)


def test_heartbeats_do_not_reach_the_screen(kiosk):
    post({"state": "ready"})
    post({"state": "ready"})

    assert kiosk == [("measuring_status", {"state": "ready"})]


def test_only_the_pi_itself_may_report(kiosk):
    response = post({"state": "ready"}, remote_addr="192.168.1.50")

    assert response.status_code == 403
    assert kiosk == []


def test_a_real_radar_session_takes_no_recorder_status(kiosk, monkeypatch):
    monkeypatch.setattr(server_module, "monitor", object())

    assert post({"state": "ready"}).status_code == 409
    assert kiosk == []


def test_a_bad_report_is_a_400_that_names_the_field(kiosk):
    response = post({"state": "measuring", "expected_s": -1})

    assert response.status_code == 400
    assert "expected_s" in response.get_json()["error"]
    assert kiosk == []


def test_a_new_screen_is_told_the_current_state(kiosk, monkeypatch):
    post({"state": "ready"})
    kiosk.clear()
    # handle_connect addresses its snapshot to the connecting client's session id
    monkeypatch.setattr(
        server_module,
        "request",
        SimpleNamespace(sid="screen-1", remote_addr="127.0.0.1", headers={}),
    )

    server_module.handle_connect()

    assert ("measuring_status", {"state": "ready"}) in kiosk


# -- radar-only swings and the camera -------------------------------------


def enriched(mode, monkeypatch):
    """One shot through the optional-hardware stage with no camera in the app."""
    from datetime import datetime

    from openflight.clubs import ClubType
    from openflight.launch_monitor import Shot

    monkeypatch.setattr(server_module, "camera_capture_runtime", None)
    monkeypatch.setattr(server_module, "iwr6843_runtime", None)
    monkeypatch.setattr(server_module, "get_session_logger", lambda: None)
    shot = Shot(ball_speed_mph=110.0, timestamp=datetime.now(), club=ClubType.IRON_7, mode=mode)
    server_module._enrich_shot_from_optional_hardware(shot)
    return shot


def test_a_radar_only_swing_carries_no_camera_rejection(monkeypatch):
    shot = enriched(server_module.MEASURED_SHOT_MODE, monkeypatch)

    # The recorder owns the camera, so there was never a clip to fuse.
    assert shot.experimental_fused_status is None
    assert shot.experimental_camera_horizontal_status is None


def test_an_ops_shot_still_reports_its_missing_clip(monkeypatch):
    shot = enriched("rolling-buffer", monkeypatch)

    assert shot.experimental_fused_status == "rejected_no_camera_capture"


def test_the_screen_is_told_a_swing_is_radar_only(monkeypatch):
    from datetime import datetime

    from openflight.clubs import ClubType
    from openflight.launch_monitor import Shot

    def as_sent(mode):
        shot = Shot(ball_speed_mph=110.0, timestamp=datetime.now(), club=ClubType.IRON_7, mode=mode)
        return server_module.shot_to_dict(shot)

    # Live lays a radar-only swing out as five tiles, so it has to know.
    assert as_sent(server_module.MEASURED_SHOT_MODE)["mode"] == "radar-only"
    # For every other shot the mode stays a log-only detail.
    assert "mode" not in as_sent("rolling-buffer")
    assert "mode" not in as_sent("mock")


def test_a_silent_speed_radar_is_announced_once_and_cleared_when_it_answers(status):
    tracker, changes, _now = status
    tracker.report("ready")

    tracker.report("ready", speed_radar_ok=False)
    tracker.report("ready", speed_radar_ok=False)
    tracker.report("ready", speed_radar_ok=True)

    assert changes == [
        {"state": "ready"},
        {"state": "ready", "speed_radar_ok": False},
        {"state": "ready"},
    ]


def test_the_speed_radar_flag_does_not_restart_a_countdown(status):
    tracker, changes, now = status
    tracker.report("measuring", expected_s=7.3)
    now[0] += 2.0

    tracker.report("measuring", expected_s=9.9, speed_radar_ok=False)

    assert changes[-1] == {
        "state": "measuring",
        "speed_radar_ok": False,
        "expected_s": 7.3,
        "elapsed_s": 2.0,
    }


def test_the_speed_radar_flag_must_be_a_boolean():
    assert parse_report({"state": "ready", "speed_radar_ok": False})["speed_radar_ok"] is False
    assert "speed_radar_ok" not in parse_report({"state": "ready"})
    with pytest.raises(ValueError, match="speed_radar_ok"):
        parse_report({"state": "ready", "speed_radar_ok": "no"})


# -- a swing the radars could not measure -----------------------------------


def test_a_missed_swing_reaches_the_screen_and_the_session_log(kiosk, monkeypatch):
    """A swing made while the radars still read out the last one is never
    dropped without a word: the screen says it was missed, the log keeps why."""
    logged = []
    monkeypatch.setattr(
        server_module,
        "get_session_logger",
        lambda: SimpleNamespace(log_swing_missed=logged.append),
    )

    response = post(
        {"state": "ready", "result": "missed", "reason": "the TI radar was still reading"}
    )

    assert response.status_code == 200
    assert kiosk == [
        (
            "measuring_status",
            {"state": "ready", "result": "missed", "reason": "the TI radar was still reading"},
        )
    ]
    assert logged == ["the TI radar was still reading"]


def test_a_missed_swing_without_a_session_log_is_still_shown(kiosk, monkeypatch):
    monkeypatch.setattr(server_module, "get_session_logger", lambda: None)

    assert post({"state": "ready", "result": "missed"}).status_code == 200
    assert kiosk[-1][1]["result"] == "missed"


def test_the_session_log_keeps_a_missed_swing(tmp_path):
    from openflight.session_logger import SessionLogger

    session = SessionLogger(log_dir=tmp_path)
    session.start_session()
    session.log_swing_missed("the TI radar was still reading")
    session.end_session()

    entries = [
        json.loads(line)
        for path in tmp_path.rglob("*.jsonl")
        for line in path.read_text().splitlines()
    ]
    missed = [entry for entry in entries if entry["type"] == "swing_missed"]
    assert missed and missed[0]["reason"] == "the TI radar was still reading"


# -- Ready before the result, and the speed radar still re-arming ---------------


def test_a_ready_before_the_result_says_it_is_pending(status):
    tracker, changes, _now = status
    tracker.report("measuring", expected_s=2.9)
    tracker.report("ready", pending=True)
    tracker.report("ready")  # a heartbeat leaves it pending
    tracker.report("ready", result="no_ball")

    assert changes[1:] == [
        {"state": "ready", "pending": True},
        {"state": "ready", "result": "no_ball"},
    ]
    assert tracker.snapshot() == {"state": "ready"}


def test_ready_says_when_the_speed_radar_has_not_rearmed(status):
    tracker, changes, _now = status
    tracker.report("measuring", expected_s=2.9)
    tracker.report("ready", pending=True, speed_radar_ready=False)
    tracker.report("ready", speed_radar_ready=False)  # no news
    tracker.report("ready", speed_radar_ready=True)

    assert changes[1:] == [
        {"state": "ready", "pending": True, "speed_radar_ready": False},
        {"state": "ready", "pending": True},
    ]


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"state": "ready", "pending": "yes"}, "pending must be true or false"),
        ({"state": "measuring", "pending": True}, "pending only comes with state ready"),
        ({"state": "ready", "pending": True, "result": "shot"}, "still to come"),
        ({"state": "ready", "speed_radar_ready": 1}, "speed_radar_ready must be"),
    ],
)
def test_bad_ready_flags_are_refused(payload, message):
    with pytest.raises(ValueError, match=message):
        parse_report(payload)


def test_the_flags_pass_through_the_endpoint(kiosk):
    post({"state": "measuring", "expected_s": 2.9})
    response = post({"state": "ready", "pending": True, "speed_radar_ready": False})

    assert response.status_code == 200
    assert kiosk[-1] == (
        "measuring_status",
        {"state": "ready", "pending": True, "speed_radar_ready": False},
    )


def test_a_result_that_never_comes_stops_being_pending():
    """The recorder killed between Ready and the result, back before it went stale."""
    now = [100.0]
    status = MeasuringStatus(lambda _payload: None, clock=lambda: now[0], timer_factory=FakeTimer)
    status.report("measuring")
    status.report("ready", pending=True)
    now[0] += 5.0
    status.report("ready")
    assert status.snapshot() == {"state": "ready", "pending": True}

    now[0] += 30.0
    assert status.snapshot() == {"state": "ready"}


def test_every_radar_field_reaches_the_screen_at_once():
    sent = []
    status = MeasuringStatus(sent.append, timer_factory=FakeTimer)
    report = parse_report(
        {
            "state": "ready",
            "result": "missed",
            "reason": "why",
            "ti_radar": "restarting",
            "radar_notice": "Net too short",
            "speed_radar_ready": False,
        }
    )
    status.report(report.pop("state"), **report)

    assert sent == [
        {
            "state": "ready",
            "result": "missed",
            "reason": "why",
            "ti_radar": "restarting",
            "radar_notice": "Net too short",
            "speed_radar_ready": False,
        }
    ]
