"""Server-side registry wiring: shot fan-out and inbound handling.

Exercises server._forward_shot_to_simulators and server._sim_on_inbound with
fake connectors so no sockets or hardware are needed.
"""

from datetime import datetime

import pytest

from openflight.clubs import ClubType
from openflight.launch_monitor import Shot
from openflight.profiles import ProfileStore
from openflight.sim.types import ConnectionState, PlayerUpdate, ShotAck, SimError


@pytest.fixture
def server(monkeypatch):
    """Import the server module with socketio.emit and session logger stubbed."""
    import openflight.server as srv

    emitted = []
    monkeypatch.setattr(srv.socketio, "emit", lambda *a, **k: emitted.append((a, k)))
    monkeypatch.setattr(srv, "get_session_logger", lambda: None)
    srv._emitted = emitted  # convenience handle for assertions
    monkeypatch.setattr(srv, "active_club_from_sim", False)
    # Reset shared state between tests
    srv.sim_connectors = []
    srv.sim_player_state = srv.SimPlayerState()
    yield srv
    # Don't leak fake connectors / player state into other test modules
    # (server.on_shot_detected reads these globals).
    srv.sim_connectors = []
    srv.sim_player_state = srv.SimPlayerState()


class _FakeConnector:
    def __init__(self, name, connected=True):
        self.name = name
        self.codec = type("C", (), {"fields_for_target": lambda self: ["ball_speed", "vla"]})()
        self._connected = connected
        self.sent = []
        self.held = []
        self.host = "127.0.0.1"
        self.port = 921
        self.state = ConnectionState.CONNECTED if connected else ConnectionState.RECONNECT_BACKOFF

    def is_connected(self):
        return self._connected

    def send_shot(self, resolved):
        self.sent.append(resolved)

    def deliver_shot(self, resolved, on_delivered=None, on_problem=None):
        self.on_problem = on_problem
        if not self._connected:
            self.held.append((resolved, on_delivered))
            return False
        self.send_shot(resolved)
        if on_delivered is not None:
            on_delivered()
        return True


def _shot():
    return Shot(
        ball_speed_mph=140.0,
        timestamp=datetime(2026, 6, 13, 12, 0, 0),
        club=ClubType.DRIVER,
        launch_angle_vertical=12.0,
    )


def test_forward_fans_out_to_connected_only(server):
    a = _FakeConnector("gspro", connected=True)
    b = _FakeConnector("opengolfsim", connected=False)
    server.sim_connectors = [a, b]

    server._forward_shot_to_simulators(_shot())

    assert len(a.sent) == 1
    assert len(b.sent) == 0
    # the disconnected one holds the shot for its reconnect
    assert len(b.held) == 1
    waiting = [a_ for a_, k in server._emitted if a_[0] == "sim_problem"]
    assert [w[1]["target"] for w in waiting] == ["opengolfsim"]
    # sim_shot emitted once for the connected connector
    shots = [a_ for a_, k in server._emitted if a_[0] == "sim_shot"]
    assert len(shots) == 1
    assert shots[0][1]["target"] == "gspro"


def test_held_shot_is_reported_when_it_goes_out(server):
    a = _FakeConnector("gspro", connected=False)
    server.sim_connectors = [a]
    server._forward_shot_to_simulators(_shot())
    assert not any(a_[0] == "sim_shot" for a_, k in server._emitted)

    resolved, on_delivered = a.held[0]
    on_delivered()  # the connector reconnected and sent it

    shots = [a_ for a_, k in server._emitted if a_[0] == "sim_shot"]
    assert len(shots) == 1 and shots[0][1]["shot_number"] == resolved.shot_number == 1


def test_forward_allocates_one_shot_number_across_connectors(server):
    a = _FakeConnector("gspro")
    b = _FakeConnector("opengolfsim")
    server.sim_connectors = [a, b]

    server._forward_shot_to_simulators(_shot())

    assert a.sent[0].shot_number == b.sent[0].shot_number == 1


def test_forward_noop_when_no_connectors(server):
    server.sim_connectors = []
    server._forward_shot_to_simulators(_shot())
    # No shot number consumed with no sim configured.
    assert server.sim_player_state.shot_counter == 0
    assert not any(a_[0] == "sim_shot" for a_, k in server._emitted)


def test_forward_holds_shot_while_disconnected(server):
    conn = _FakeConnector("gspro", connected=False)
    server.sim_connectors = [conn]
    server._forward_shot_to_simulators(_shot())
    assert len(conn.held) == 1 and conn.sent == []
    assert not any(a_[0] == "sim_shot" for a_, k in server._emitted)


def test_forward_drops_shot_without_ball_speed(server):
    server.sim_connectors = [_FakeConnector("gspro")]
    bad = Shot(ball_speed_mph=0.0, timestamp=datetime(2026, 6, 13, 12, 0, 0), club=ClubType.DRIVER)
    server._forward_shot_to_simulators(bad)
    dropped = [a_ for a_, k in server._emitted if a_[0] == "sim_shot_dropped"]
    assert len(dropped) == 1


def test_inbound_player_update_sets_state_and_monitor(server, monkeypatch):
    set_clubs = []
    fake_monitor = type("M", (), {"set_club": lambda self, c: set_clubs.append(c)})()
    monkeypatch.setattr(server, "monitor", fake_monitor)

    server._sim_on_inbound("gspro", PlayerUpdate(handed="LH", club=ClubType.IRON_7))

    assert server.sim_player_state.handed == "LH"
    assert server.sim_player_state.club is ClubType.IRON_7
    assert set_clubs == [ClubType.IRON_7]
    players = [a_ for a_, k in server._emitted if a_[0] == "sim_player"]
    assert players and players[0][1]["club"] == ClubType.IRON_7.value


def test_inbound_putter_from_the_green_switches_the_active_club(server, monkeypatch):
    from openflight.gspro.codec import GSProCodec

    set_clubs = []
    fake_monitor = type("M", (), {"set_club": lambda self, c: set_clubs.append(c)})()
    monkeypatch.setattr(server, "monitor", fake_monitor)
    monkeypatch.setattr(server, "active_club", ClubType.DRIVER)
    frame = (
        b'{"Code":201,"Message":"GSPro Player Information","Player":{"Handed":"RH","Club":"PT"}}'
    )

    for event in GSProCodec().parse_inbound(frame):
        server._sim_on_inbound("gspro", event)

    assert set_clubs == [ClubType.PUTTER]
    assert server.active_club is ClubType.PUTTER
    changes = [a_[1] for a_, k in server._emitted if a_[0] == "club_changed"]
    assert changes == [{"club": "putter", "from_sim": True}]


def test_inbound_update_without_a_club_keeps_the_picked_club(server, monkeypatch):
    """A distance-only player update must not undo the club picked on the Pi.

    2026-11-13: Open-Birdie sends DistanceToTarget alone after every shot. The
    server re-applied the sim's last club (3-hybrid) each time, so an 8-iron or
    5-iron picked on the kiosk snapped back after the next shot.
    """
    from openflight.gspro.codec import GSProCodec

    set_clubs = []
    fake_monitor = type("M", (), {"set_club": lambda self, c: set_clubs.append(c)})()
    monkeypatch.setattr(server, "monitor", fake_monitor)
    greeting = (
        b'{"Code":201,"Message":"GSPro Player Information","Player":{"Handed":"RH","Club":"H3"}}'
    )
    for event in GSProCodec().parse_inbound(greeting):
        server._sim_on_inbound("gspro", event)
    assert server.active_club is ClubType.HYBRID_3

    monkeypatch.setattr(server, "active_club", ClubType.IRON_5)  # picked on the kiosk
    distance_only = b'{"Code":201,"Message":"GSPro Player Information","Player":{"Handed":"RH","DistanceToTarget":180}}'
    for event in GSProCodec().parse_inbound(distance_only):
        server._sim_on_inbound("gspro", event)

    assert server.active_club is ClubType.IRON_5
    assert set_clubs == [ClubType.HYBRID_3]


def test_the_games_own_club_pick_leaves_the_club_picked_on_the_pi(server, monkeypatch, caplog):
    """2026-12-01: Open-Birdie's auto club moved a 6-iron session to driver, then 5-iron."""
    import logging

    from openflight.gspro.codec import GSProCodec

    set_clubs = []
    fake_monitor = type("M", (), {"set_club": lambda self, c: set_clubs.append(c)})()
    monkeypatch.setattr(server, "monitor", fake_monitor)
    monkeypatch.setattr(server, "active_club", ClubType.IRON_6)  # picked on the kiosk
    codec = GSProCodec()
    frames = [
        b'{"Code":201,"Message":"GSPro Player Information","Player":{"Handed":"RH","Club":"DR"},"Simulator":"Open-Birdie"}',
        b'{"Code":200,"Message":"Shot received successfully","Simulator":"Open-Birdie"}',
        b'{"Code":201,"Message":"GSPro Player Information","Player":{"Club":"DR"},"Simulator":"Open-Birdie"}',
        b'{"Code":201,"Message":"GSPro Player Information","Player":{"Club":"I5"},"Simulator":"Open-Birdie"}',
    ]
    with caplog.at_level(logging.INFO, logger="openflight.server"):
        for frame in frames:
            for event in codec.parse_inbound(frame):
                server._sim_on_inbound("gspro", event)

    assert server.active_club is ClubType.IRON_6
    assert set_clubs == []
    assert [a_ for a_, k in server._emitted if a_[0] == "club_changed"] == []
    assert "5-iron ignored" in caplog.text


def test_a_club_picked_by_hand_in_the_game_still_reaches_the_pi(server, monkeypatch):
    from openflight.gspro.codec import GSProCodec

    set_clubs = []
    fake_monitor = type("M", (), {"set_club": lambda self, c: set_clubs.append(c)})()
    monkeypatch.setattr(server, "monitor", fake_monitor)
    monkeypatch.setattr(server, "active_club", ClubType.IRON_6)
    codec = GSProCodec()
    for frame in (
        b'{"Code":200,"Message":"Heartbeat OK","Simulator":"Open-Birdie"}',
        b'{"Code":201,"Player":{"Club":"I7","ClubPickedBy":"player"},"Simulator":"Open-Birdie"}',
    ):
        for event in codec.parse_inbound(frame):
            server._sim_on_inbound("gspro", event)

    assert set_clubs == [ClubType.IRON_7]
    assert server.active_club is ClubType.IRON_7


class _ClubListener:
    def __init__(self):
        self.shared = []

    def share_club(self, club):
        self.shared.append(club)


def test_club_picked_on_the_pi_is_shared_with_simulators(server, monkeypatch):
    listener = _ClubListener()
    server.sim_connectors = [listener]
    fake_monitor = type("M", (), {"set_club": lambda self, c: None})()
    monkeypatch.setattr(server, "monitor", fake_monitor)
    monkeypatch.setattr(server, "save_club", lambda club: None, raising=False)

    server.apply_club_selection({"club": "5-iron"})

    assert listener.shared == [ClubType.IRON_5]


def test_club_from_a_simulator_is_shared_back_with_simulators(server, monkeypatch):
    listener = _ClubListener()
    server.sim_connectors = [listener]
    fake_monitor = type("M", (), {"set_club": lambda self, c: None})()
    monkeypatch.setattr(server, "monitor", fake_monitor)

    server._sim_on_inbound("gspro", PlayerUpdate(club=ClubType.IRON_8))
    server._sim_on_inbound("gspro", PlayerUpdate(handed="RH"))

    assert listener.shared == [ClubType.IRON_8]


def test_a_game_naming_the_only_fairway_wood_wrong_plays_the_players_own(
    server, monkeypatch, tmp_path
):
    store = ProfileStore(tmp_path / "profiles.json")
    store.set_bag(store.get_active().id, ["driver", "5-wood", "putter"])
    monkeypatch.setattr(server, "profile_store", store)
    picked = []
    fake_monitor = type("M", (), {"set_club": lambda self, c: picked.append(c)})()
    monkeypatch.setattr(server, "monitor", fake_monitor)

    server._sim_on_inbound("gspro", PlayerUpdate(club=ClubType.WOOD_3))
    server._sim_on_inbound("gspro", PlayerUpdate(club=ClubType.IRON_4))

    # A club that is not in the bag is still followed.
    assert picked == [ClubType.WOOD_5, ClubType.IRON_4]
    assert server.active_club is ClubType.IRON_4


def test_the_screens_hear_whether_the_simulator_named_the_club(server):
    def told():
        return [a_[1] for a_, k in server._emitted if a_[0] == "club_changed"][-1]

    server._sim_on_inbound("gspro", PlayerUpdate(handed="RH", club=ClubType.IRON_4))
    assert told() == {"club": "4-iron", "from_sim": True}

    server.apply_club_selection({"club": "7-iron"})
    assert told() == {"club": "7-iron"}


def test_inbound_error_emits_status(server):
    server._sim_on_inbound("opengolfsim", SimError(message="boom"))
    errs = [
        a_ for a_, k in server._emitted if a_[0] == "sim_status" and a_[1].get("state") == "error"
    ]
    assert errs and errs[0][1]["message"] == "boom"


def test_inbound_rejected_ack_is_tolerated(server):
    # Should not raise or emit; just informational.
    server._sim_on_inbound("gspro", ShotAck(shot_number=4, ok=False, message="nope"))


def test_send_logged_only_in_debug_mode(server, monkeypatch, caplog):
    server.sim_connectors = [_FakeConnector("gspro")]

    monkeypatch.setattr(server, "debug_mode", False)
    with caplog.at_level("INFO", logger="openflight.server"):
        server._forward_shot_to_simulators(_shot())
    assert "shot #1" not in caplog.text

    caplog.clear()
    monkeypatch.setattr(server, "debug_mode", True)
    with caplog.at_level("INFO", logger="openflight.server"):
        server._forward_shot_to_simulators(_shot())
    assert "gspro shot #2" in caplog.text


def test_player_update_logged_always(server, caplog):
    with caplog.at_level("INFO", logger="openflight.server"):
        server._sim_on_inbound("opengolfsim", PlayerUpdate(club=ClubType.IRON_7))
    assert "player update: club=" in caplog.text


def test_status_connected_logged_always(server, caplog):
    from openflight.sim.types import ConnectionState, StatusEvent

    with caplog.at_level("INFO", logger="openflight.server"):
        server._sim_on_status(
            "gspro",
            StatusEvent(
                state=ConnectionState.CONNECTED, target="gspro", host="127.0.0.1", port=921
            ),
        )
    assert "gspro connected" in caplog.text


def test_status_reconnect_log_includes_disconnect_reason(server, caplog):
    from openflight.sim.types import ConnectionState, StatusEvent

    with caplog.at_level("INFO", logger="openflight.server"):
        server._sim_on_status(
            "gspro",
            StatusEvent(
                state=ConnectionState.RECONNECT_BACKOFF,
                target="gspro",
                host="127.0.0.1",
                port=921,
                attempt=1,
                next_retry_in_s=1.0,
                message="peer closed connection",
            ),
        )

    assert "peer closed connection" in caplog.text


def test_emit_sim_snapshot_sends_status_for_every_connector(server):
    # The UI builds connector buttons from sim_status events, which otherwise
    # only fire on state *changes*. A client that connects after a connector
    # already settled would miss the event and show no button — so the server
    # replays a snapshot on connect. Every enabled connector must get a
    # sim_status carrying its current state, regardless of what that state is.
    a = _FakeConnector("gspro", connected=True)
    b = _FakeConnector("opengolfsim", connected=False)
    b.state = ConnectionState.RECONNECT_BACKOFF
    server.sim_connectors = [a, b]

    server._emit_sim_snapshot()

    by_target = {a_[1]["target"]: a_[1] for a_, _k in server._emitted if a_[0] == "sim_status"}
    assert set(by_target) == {"gspro", "opengolfsim"}
    assert by_target["gspro"]["state"] == "connected"
    assert by_target["opengolfsim"]["state"] == "reconnecting"
    assert by_target["gspro"]["port"] == 921


def test_emit_sim_snapshot_noop_without_connectors(server):
    # No connectors configured (no --sim / none enabled) → no sim_status emitted.
    server.sim_connectors = []
    server._emit_sim_snapshot()
    assert not any(a_[0] == "sim_status" for a_, _k in server._emitted)


def test_forward_swallows_send_failure(server):
    """A connector that drops between is_connected() and send must not raise into
    the shot pipeline — the failure is logged + emitted as sim_send_failed instead
    (PR #115 review #1). send_raw raises ConnectionError on a raced disconnect, and
    the OSError guard catches it.
    """

    def _raise_disconnect(resolved, on_delivered=None):
        raise ConnectionError("send_raw called while not connected")

    boom = _FakeConnector("gspro", connected=True)
    boom.deliver_shot = _raise_disconnect
    other = _FakeConnector("opengolfsim", connected=True)
    server.sim_connectors = [boom, other]

    server._forward_shot_to_simulators(_shot())  # must not raise

    failed = [a_ for a_, k in server._emitted if a_[0] == "sim_send_failed"]
    assert len(failed) == 1 and failed[0][1]["target"] == "gspro"
    # a failed connector must not block delivery to the others
    assert len(other.sent) == 1


# --- a stand-in sim (the launch monitor's own game) plays only when no other is up ---


def _stand_in(name="gspro-3", connected=True):
    connector = _FakeConnector(name, connected=connected)
    connector.fallback = True
    return connector


def test_a_stand_in_is_skipped_while_a_main_sim_is_connected(server):
    mac, pi = _FakeConnector("gspro", connected=True), _stand_in()
    server.sim_connectors = [mac, pi]

    server._forward_shot_to_simulators(_shot())

    assert len(mac.sent) == 1
    assert pi.sent == [] and pi.held == []


def test_a_stand_in_plays_when_the_main_sim_is_off(server):
    mac, pi = _FakeConnector("gspro", connected=False), _stand_in()
    server.sim_connectors = [mac, pi]

    server._forward_shot_to_simulators(_shot())

    assert len(pi.sent) == 1
    assert len(mac.held) == 1  # still held for the Mac, in case it is only reconnecting


def test_a_stand_in_alone_gets_every_shot(server):
    pi = _stand_in()
    server.sim_connectors = [pi]

    server._forward_shot_to_simulators(_shot())

    assert len(pi.sent) == 1


def test_sim_json_marks_a_stand_in(tmp_path):
    import json

    from openflight.sim.codec import build_connectors
    from openflight.sim.config import load_sim_config

    path = tmp_path / "sim.json"
    path.write_text(
        json.dumps(
            {
                "connectors": [
                    {
                        "type": "gspro",
                        "enabled": True,
                        "host": "mac.local",
                        "port": 921,
                        "label": "Mac",
                    },
                    {
                        "type": "gspro",
                        "enabled": True,
                        "host": "127.0.0.1",
                        "port": 9921,
                        "label": "Pi",
                        "fallback": True,
                    },
                    {"type": "gspro", "enabled": True, "host": "x", "port": 1, "fallback": "yes"},
                ]
            }
        )
    )

    connectors = build_connectors(load_sim_config(path))

    assert [c.fallback for c in connectors] == [False, True, False]  # only a real true counts


def _problems(server):
    return [a_[1] for a_, k in server._emitted if a_[0] == "sim_problem"]


def test_a_shot_the_sim_misses_is_shown_and_logged(server, monkeypatch):
    away = _FakeConnector("gspro", connected=False)
    logged = []
    fake_log = type("L", (), {"log_sim_problem": lambda self, **kw: logged.append(kw)})()
    monkeypatch.setattr(server, "sim_connectors", [away])
    monkeypatch.setattr(server, "get_session_logger", lambda: fake_log)

    server._forward_shot_to_simulators(_shot())
    away.on_problem("replaced")

    waiting, missed = _problems(server)
    assert waiting["problem"] == "waiting"
    assert missed == {
        "target": "gspro",
        "shot_number": away.held[0][0].shot_number,
        "club": "driver",
        "ball_speed_mph": 140.0,
        "problem": "replaced",
    }
    assert logged == [
        {"target": "gspro", "shot_number": missed["shot_number"], "problem": "replaced"}
    ]


def test_a_screen_that_connects_late_gets_the_lines_still_showing(server, monkeypatch):
    away = _FakeConnector("gspro", connected=False)
    clock = {"t": 1000.0}
    monkeypatch.setattr(server, "sim_connectors", [away])
    monkeypatch.setattr(server.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(server, "_recent_sim_problems", {})
    for problem in ("expired", None):
        server._forward_shot_to_simulators(_shot())
        if problem:
            away.on_problem(problem)
    away.held[1][1]()  # the second one went out after all

    server._emitted.clear()
    server._send_recent_sim_problems(to="late")
    assert [(a_[1]["problem"], k) for a_, k in server._emitted] == [("expired", {"to": "late"})]

    server._emitted.clear()
    clock["t"] += server.SIM_PROBLEM_SHOWN_S
    server._send_recent_sim_problems(to="later")
    assert server._emitted == []


def test_with_no_game_all_session_nothing_is_said(server, monkeypatch):
    never = _FakeConnector("gspro", connected=False)
    never.was_connected = False
    monkeypatch.setattr(server, "sim_connectors", [never])

    server._forward_shot_to_simulators(_shot())
    never.on_problem("expired")

    assert _problems(server) == []


@pytest.mark.parametrize(
    ("event", "ok"),
    [
        (ShotAck(message="Ball Data received", since_shot_s=0.4), True),
        (SimError(message="Bad format", since_shot_s=0.4), False),
    ],
)
def test_the_sims_reply_and_its_time_are_logged(server, monkeypatch, event, ok):
    logged = []
    fake_log = type("L", (), {"log_sim_reply": lambda self, **kw: logged.append(kw)})()
    monkeypatch.setattr(server, "get_session_logger", lambda: fake_log)

    server._sim_on_inbound("gspro", event)
    server._sim_on_inbound("gspro", ShotAck(message="Heartbeat OK"))

    assert logged == [{"target": "gspro", "ok": ok, "message": event.message, "since_shot_s": 0.4}]
