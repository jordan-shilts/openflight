"""Clean shot transfer to the simulator: an away sim is tried quietly, held
shots expire, each connector has its own name, the player's name travels with
the club, and the recorder's post survives a kiosk restart."""

import importlib.util
import io
import json
import socket
import threading
import time
import urllib.error
from pathlib import Path

import pytest

from openflight.clubs import ClubType
from openflight.gspro.codec import GSProCodec
from openflight.profiles import ProfileStore
from openflight.sim import transport as transport_mod
from openflight.sim.codec import build_connectors
from openflight.sim.config import ConnectorConfig
from openflight.sim.transport import (
    AWAY_AFTER_ATTEMPTS,
    AWAY_RETRY_S,
    DEFAULT_BACKOFF,
    TcpSimClient,
)
from openflight.sim.types import ConnectionState, PlayerUpdate, ResolvedShot

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "hardware-test" / "camera_motion_capture.py"
)
spec = importlib.util.spec_from_file_location("camera_motion_capture_transfer", SCRIPT)
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)


def resolved(n=7, **overrides) -> ResolvedShot:
    base = {
        "shot_number": n,
        "ball_speed_mph": 140.0,
        "vla": 12.0,
        "hla": 0.0,
        "total_spin_rpm": 2500.0,
        "spin_axis_deg": 0.0,
        "back_spin_rpm": 2500.0,
        "side_spin_rpm": 0.0,
        "carry_yards": 255.0,
        "club_path_deg": 0.0,
        "club": ClubType.DRIVER,
        "club_speed_mph": None,
        "provenance": {},
    }
    base.update(overrides)
    return ResolvedShot(**base)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for(condition, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


# --- an away sim ----------------------------------------------------------


def test_an_away_sim_is_tried_at_the_slow_pace():
    client = TcpSimClient("127.0.0.1", 1, GSProCodec())

    assert [client._backoff_for_attempt(n) for n in range(4)] == list(DEFAULT_BACKOFF)
    assert client._backoff_for_attempt(AWAY_AFTER_ATTEMPTS - 1) == DEFAULT_BACKOFF[-1]
    assert client._backoff_for_attempt(AWAY_AFTER_ATTEMPTS) == AWAY_RETRY_S
    assert client._backoff_for_attempt(500) == AWAY_RETRY_S


def test_a_callers_own_backoff_is_kept_unless_it_asks_for_the_slow_pace():
    quick = TcpSimClient("127.0.0.1", 1, GSProCodec(), backoff_seconds=(0.01, 0.02))
    slow = TcpSimClient("127.0.0.1", 1, GSProCodec(), backoff_seconds=(0.01,), away_retry_s=7.0)

    assert quick._backoff_for_attempt(100) == 0.02
    assert slow._backoff_for_attempt(100) == 7.0


def test_an_away_sim_reports_changes_not_every_attempt(caplog):
    statuses = []
    client = TcpSimClient(
        "127.0.0.1",
        free_port(),  # nothing listens here: every connect is refused
        GSProCodec(),
        on_status=statuses.append,
        backoff_seconds=(0.01,),
    )
    attempts = []
    real_connect = client._try_connect
    client._try_connect = lambda: attempts.append(1) or real_connect()

    with caplog.at_level("INFO", logger="openflight.sim.transport"):
        client.start()
        assert wait_for(lambda: len(attempts) >= AWAY_AFTER_ATTEMPTS + 12)
        client.stop()

    waiting = [s for s in statuses if s.state != ConnectionState.STOPPED]
    # connecting, then one report for the (unchanging) retry wait: not one per try
    assert len(waiting) <= 3, [(s.state, s.attempt) for s in waiting]
    assert all(s.state == ConnectionState.CONNECTING for s in waiting)
    assert caplog.text.count("connect failed") == 1


def test_a_held_shot_expires_and_the_fast_retries_stop(monkeypatch, caplog):
    monkeypatch.setattr(transport_mod, "PENDING_SHOT_TTL_S", 0.15)
    client = TcpSimClient("127.0.0.1", free_port(), GSProCodec(), backoff_seconds=(0.01, 5.0))
    delivered = []
    problems = []
    client.start()
    try:
        assert not client.deliver(
            b"{}", on_delivered=lambda: delivered.append(1), on_problem=problems.append
        )
        assert client.has_pending_shot
        with caplog.at_level("WARNING", logger="openflight.sim.transport"):
            assert wait_for(lambda: not client.has_pending_shot, timeout=3.0)
    finally:
        client.stop()

    assert delivered == []
    assert problems == [transport_mod.SHOT_EXPIRED]
    assert "expired" in caplog.text


def test_a_sim_that_comes_back_is_reconnected_and_gets_the_next_shot():
    port = free_port()
    client = TcpSimClient("127.0.0.1", port, GSProCodec(), backoff_seconds=(0.02,))
    client.start()
    received = []
    try:
        assert wait_for(lambda: client.state == ConnectionState.CONNECTING)
        time.sleep(0.3)  # well past AWAY_AFTER_ATTEMPTS at this pace
        listener = socket.socket()
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen(1)
        listener.settimeout(3.0)

        def serve():
            conn, _ = listener.accept()
            conn.settimeout(3.0)
            received.append(conn.recv(4096))
            conn.close()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        assert wait_for(client.is_connected)
        assert client.deliver(b'{"ShotNumber":1}') is True
        thread.join(timeout=3.0)
        listener.close()
    finally:
        client.stop()

    assert received == [b'{"ShotNumber":1}']


# --- connector names ----------------------------------------------------------


def test_two_sims_on_one_protocol_get_their_own_names():
    cfgs = [
        ConnectorConfig(type="gspro", enabled=True, host="mac.local", port=921),
        ConnectorConfig(type="gspro", enabled=True, host="mac.local", port=930),
        ConnectorConfig(type="partee", enabled=True, host="phone.local", port=921),
        ConnectorConfig(type="gspro", enabled=True, host="127.0.0.1", port=9921),
    ]

    connectors = build_connectors(cfgs)

    assert [c.name for c in connectors] == ["gspro", "gspro-2", "partee", "gspro-3"]
    assert [c.codec.name for c in connectors] == ["gspro", "gspro", "partee", "gspro"]


def test_each_connector_reports_under_its_own_name():
    seen = []
    cfgs = [
        ConnectorConfig(type="gspro", enabled=True, host="127.0.0.1", port=free_port()),
        ConnectorConfig(type="gspro", enabled=True, host="127.0.0.1", port=free_port()),
    ]
    connectors = build_connectors(
        cfgs, on_status=lambda target, event: seen.append(target), backoff_seconds=(0.01,)
    )
    for connector in connectors:
        connector.start()
    try:
        assert wait_for(lambda: {"gspro", "gspro-2"} <= set(seen))
    finally:
        for connector in connectors:
            connector.stop()


# --- the player's name on the wire ----------------------------------------------


def named_codec() -> GSProCodec:
    codec = GSProCodec()
    codec.parse_inbound(b'{"Code":200,"Message":"hello","Simulator":"Open-Birdie"}')
    return codec


def test_the_player_goes_to_a_sim_that_named_itself():
    codec = named_codec()
    codec.share_player("  Taylor  ")

    beat = json.loads(codec.heartbeat_bytes())
    shot = json.loads(codec.build_shot(resolved()))

    assert beat["PlayerName"] == "Taylor"
    assert shot["PlayerName"] == "Taylor"


def test_gspro_keeps_the_spec_payload():
    codec = GSProCodec()  # never named itself: plain GSPro
    codec.share_player("Taylor")
    codec.share_club(ClubType.IRON_7)

    assert "PlayerName" not in json.loads(codec.heartbeat_bytes())
    assert "PlayerName" not in json.loads(codec.build_shot(resolved()))
    assert "ClubName" not in json.loads(codec.build_shot(resolved()))


@pytest.mark.parametrize("name", [None, "", "   ", 7])
def test_no_usable_name_sends_none(name):
    codec = named_codec()
    codec.share_player(name)

    assert "PlayerName" not in json.loads(codec.heartbeat_bytes())


def test_a_long_name_is_capped():
    codec = named_codec()
    codec.share_player("x" * 100)

    assert len(json.loads(codec.heartbeat_bytes())["PlayerName"]) == 40


def test_the_sims_player_name_is_read_from_a_player_update():
    codec = GSProCodec()

    events = codec.parse_inbound(
        b'{"Code":201,"Message":"player","Player":{"Handed":"RH","Club":"I7","Name":" Taylor "}}'
    )
    update = next(e for e in events if isinstance(e, PlayerUpdate))

    assert update.name == "Taylor"
    assert update.club == ClubType.IRON_7


def test_a_distance_only_update_names_nobody():
    codec = GSProCodec()

    events = codec.parse_inbound(
        b'{"Code":201,"Message":"player","Player":{"DistanceToTarget":150}}'
    )
    update = next(e for e in events if isinstance(e, PlayerUpdate))

    assert update.name is None and update.club is None


def test_a_measured_club_path_alone_marks_the_club_data():
    codec = GSProCodec()

    measured = json.loads(
        codec.build_shot(resolved(club_path_deg=2.4, provenance={"club_path": "measured"}))
    )
    estimated = json.loads(codec.build_shot(resolved(provenance={"club_path": "estimated"})))

    assert measured["ShotDataOptions"]["ContainsClubData"] is True
    assert measured["ClubData"]["Path"] == 2.4
    assert estimated["ShotDataOptions"]["ContainsClubData"] is False


# --- the kiosk follows the game's player ----------------------------------------


class FakeConnector:
    def __init__(self):
        self.players = []

    def share_player(self, name):
        self.players.append(name)


@pytest.fixture
def kiosk(monkeypatch, tmp_path):
    import openflight.server as srv

    store = ProfileStore(tmp_path / "profiles.json")
    store.rename(store.get_active().id, "Morgan")
    connector = FakeConnector()
    emitted = []
    monkeypatch.setattr(srv, "profile_store", store)
    monkeypatch.setattr(srv, "sim_connectors", [connector])
    monkeypatch.setattr(srv.socketio, "emit", lambda *a, **k: emitted.append(a))
    monkeypatch.setattr(srv, "get_session_logger", lambda: None)
    monkeypatch.setattr(srv, "_publish_phone_event", lambda *a, **k: None)
    monkeypatch.setattr(srv, "last_sim_player", None)
    return srv, store, connector, emitted


def test_a_name_from_the_game_that_is_a_profile_becomes_the_active_one(kiosk):
    srv, store, connector, emitted = kiosk
    store.add("Taylor")
    store.set_active(store.list()[0].id)

    srv._sim_on_inbound("gspro", PlayerUpdate(name="Taylor", named=True))

    assert store.get_active().name == "Taylor"
    assert [p.name for p in store.list()] == ["Morgan", "Taylor"]
    assert connector.players[-1] == "Taylor"
    assert any(event[0] == "profiles" for event in emitted)


def test_a_known_name_is_matched_without_regard_to_case(kiosk):
    srv, store, _, _ = kiosk
    store.add("Taylor")

    srv._sim_on_inbound("gspro", PlayerUpdate(name="morgan"))

    assert store.get_active().name == "Morgan"
    assert len(store.list()) == 2


def test_the_same_name_changes_nothing_and_sends_nothing(kiosk):
    srv, store, connector, emitted = kiosk

    srv._sim_on_inbound("gspro", PlayerUpdate(name="MORGAN"))

    assert store.get_active().name == "Morgan"
    assert connector.players == []
    assert not any(event[0] == "profiles" for event in emitted)


def test_a_name_less_update_leaves_the_profile_alone(kiosk):
    srv, store, _, _ = kiosk
    store.add("Taylor")

    srv._sim_on_inbound("gspro", PlayerUpdate())  # Open-Birdie's distance-only update

    assert store.get_active().name == "Taylor"


def test_a_profile_picked_on_the_kiosk_is_shared_with_the_sims(kiosk):
    srv, store, connector, _ = kiosk
    taylor = store.add("Taylor")
    morgan = next(p for p in store.list() if p.name == "Morgan")

    srv.apply_active_profile({"profile_id": morgan.id})
    srv.apply_active_profile({"profile_id": taylor.id})

    assert connector.players[-2:] == ["Morgan", "Taylor"]


# --- the recorder's post -----------------------------------------------------------


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_a_refused_post_is_sent_again_until_the_kiosk_is_back():
    calls, sleeps = [], []

    def opener(request, timeout):
        calls.append(1)
        if len(calls) < 4:
            raise urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))
        return Reply(b'{"shot_number": 12}')

    status = recorder.post_shot(
        "http://127.0.0.1:8080/x", {"a": 1}, opener=opener, sleep=sleeps.append
    )

    assert len(calls) == 4
    assert sleeps == [0.5, 0.5, 0.5]
    assert status == "on screen as shot 12 (kiosk was restarting: try 4)"


def test_a_kiosk_that_stays_down_is_given_up_after_the_retry_window():
    now = [0.0]

    def opener(request, timeout):
        raise urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))

    def sleep(seconds):
        now[0] += seconds

    status = recorder.post_shot(
        "http://127.0.0.1:8080/x", {}, opener=opener, sleep=sleep, clock=lambda: now[0], retry_s=2.0
    )

    assert status.startswith("kiosk unreachable after 5 tries")


def test_a_timeout_is_never_sent_again():
    calls = []

    def opener(request, timeout):
        calls.append(1)
        raise urllib.error.URLError(TimeoutError("timed out"))

    status = recorder.post_shot("http://127.0.0.1:8080/x", {}, opener=opener, sleep=lambda s: None)

    assert len(calls) == 1  # the kiosk may already have the shot
    assert status.startswith("kiosk unreachable (")


def test_a_refusal_by_the_kiosk_itself_is_not_retried():
    calls = []

    def opener(request, timeout):
        calls.append(1)
        raise urllib.error.HTTPError(request.full_url, 403, "no", {}, io.BytesIO(b"mock mode only"))

    status = recorder.post_shot("http://127.0.0.1:8080/x", {}, opener=opener, sleep=lambda s: None)

    assert len(calls) == 1
    assert status.startswith("kiosk refused it (403")


def test_a_first_time_post_reads_as_before():
    status = recorder.post_shot(
        "http://127.0.0.1:8080/x", {}, opener=lambda request, timeout: Reply(b'{"shot_number": 3}')
    )

    assert status == "on screen as shot 3"


def test_a_shot_that_is_not_on_the_card_yet_says_so():
    status = recorder.post_shot(
        "http://127.0.0.1:8080/x",
        {},
        opener=lambda request, timeout: Reply(b'{"shot_number": 3, "saved": false}'),
    )

    assert status == "on screen as shot 3 (not saved to the card yet)"


# --- the monitor is master when a link starts ---------------------------------------

GREETING = b'{"Code":201,"Message":"player","Simulator":"Open-Birdie","Player":{"Handed":"RH","Club":"DR","Name":"Taylor"}}'
# A club picked by hand in the game: Open-Birdie marks it ClubPickedBy "player"
# (its auto club's picks carry no mark and are not followed, garage 2026-12-01).
PICK = b'{"Code":201,"Message":"player","Simulator":"Open-Birdie","Player":{"Club":"I7","ClubPickedBy":"player","Name":"Taylor"}}'
ACK = b'{"Code":200,"Message":"Heartbeat OK","Simulator":"Open-Birdie"}'


def player_update(codec, frame):
    return next(e for e in codec.parse_inbound(frame) if isinstance(e, PlayerUpdate))


def test_a_named_sims_greeting_does_not_set_the_club_or_the_player():
    codec = GSProCodec()
    codec.on_connect_bytes()

    update = player_update(codec, GREETING)

    assert update.club is None and update.name is None
    assert update.handed == "RH"


def test_after_its_first_ack_the_sims_picks_are_followed():
    codec = GSProCodec()
    codec.on_connect_bytes()
    player_update(codec, GREETING)
    codec.parse_inbound(ACK)

    update = player_update(codec, PICK)

    assert update.club == ClubType.IRON_7
    assert update.name == "Taylor"


def test_every_new_connection_starts_with_a_greeting_again():
    codec = GSProCodec()
    codec.on_connect_bytes()
    codec.parse_inbound(ACK)
    assert player_update(codec, PICK).club == ClubType.IRON_7

    codec.share_club(ClubType.IRON_6)
    codec.on_connect_bytes()  # the game restarted
    assert "ClubName" not in json.loads(codec.heartbeat_bytes())  # nobody has named itself yet

    assert player_update(codec, GREETING).club is None
    assert "ClubName" in json.loads(
        codec.heartbeat_bytes()
    )  # it named itself again in the greeting


def test_gspro_itself_still_sets_the_club_in_its_first_message():
    codec = GSProCodec()
    codec.on_connect_bytes()

    update = player_update(
        codec,
        b'{"Code":201,"Message":"GSPro Player Information","Player":{"Handed":"RH","Club":"DR"}}',
    )

    assert update.club == ClubType.DRIVER


def test_the_kiosk_keeps_its_club_and_player_through_a_games_greeting(kiosk):
    srv, store, _, _ = kiosk
    codec = GSProCodec()
    codec.on_connect_bytes()
    before = srv.active_club

    srv._sim_on_inbound("gspro", player_update(codec, GREETING))

    assert srv.active_club == before
    assert store.get_active().name == "Morgan"


def test_a_sim_that_names_itself_hears_the_club_and_player_at_once():
    received = []
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(3.0)
    port = listener.getsockname()[1]

    def serve():
        conn, _ = listener.accept()
        conn.settimeout(3.0)
        conn.sendall(GREETING)
        received.append(json.loads(conn.recv(4096)))
        conn.sendall(ACK)
        time.sleep(0.2)
        conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    codec = GSProCodec()
    codec.share_club(ClubType.IRON_6)
    codec.share_player("Morgan")
    seen = []
    # A 60 s heartbeat: only the at-once beat can arrive within the test.
    client = TcpSimClient(
        "127.0.0.1",
        port,
        codec,
        heartbeat_interval_s=60.0,
        on_inbound=seen.append,
        backoff_seconds=(0.05,),
    )
    client.start()
    try:
        thread.join(timeout=3.0)
    finally:
        client.stop()
        listener.close()

    assert received and received[0]["ClubName"] == "I6"
    assert received[0]["PlayerName"] == "Morgan"
    assert received[0]["ShotDataOptions"]["IsHeartBeat"] is True
    greeting = next(e for e in seen if isinstance(e, PlayerUpdate))
    assert greeting.club is None and greeting.name is None


# --- which game is being fed: the sim's place ------------------------------------


def test_a_sim_says_where_it_runs():
    from openflight.sim.types import PeerInfo

    codec = GSProCodec()
    events = codec.parse_inbound(
        b'{"Code":200,"Message":"Heartbeat OK","Simulator":"Open-Birdie","Place":" Mac  (for PC) "}'
    )

    peer = next(e for e in events if isinstance(e, PeerInfo))
    assert peer.name == "Open-Birdie"
    assert peer.place == "Mac (for PC)"


def test_a_sim_that_says_no_place_has_none():
    from openflight.sim.types import PeerInfo

    events = GSProCodec().parse_inbound(b'{"Code":200,"Message":"ok","Simulator":"Open-Birdie"}')

    assert next(e for e in events if isinstance(e, PeerInfo)).place == ""


def test_sim_json_can_label_a_connector(tmp_path):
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
                        "label": "  Mac ",
                    },
                    {"type": "gspro", "enabled": True, "host": "127.0.0.1", "port": 9921},
                ]
            }
        )
    )

    cfgs = load_sim_config(path)

    assert [c.label for c in cfgs] == ["Mac", ""]
    assert [c.label for c in build_connectors(cfgs)] == ["Mac", ""]


def test_a_sim_that_is_off_is_reported_by_its_label_and_as_away():
    seen = []
    cfg = ConnectorConfig(
        type="gspro", enabled=True, host="127.0.0.1", port=free_port(), label="Mac"
    )
    (connector,) = build_connectors(
        [cfg], on_status=lambda target, event: seen.append(event), backoff_seconds=(0.01,)
    )
    connector.start()
    try:
        assert wait_for(lambda: any(e.away for e in seen), timeout=5.0)
    finally:
        connector.stop()

    assert all(e.place == "Mac" for e in seen)
    first_tries = [e for e in seen if e.state == ConnectionState.CONNECTING and not e.away]
    assert first_tries, "the first tries are still 'connecting', not 'off'"


def test_a_connected_sims_own_place_wins_over_the_label():
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(3.0)

    def serve():
        conn, _ = listener.accept()
        conn.sendall(
            b'{"Code":201,"Message":"player","Simulator":"Open-Birdie","Place":"Pi","Player":{"Handed":"RH"}}'
        )
        time.sleep(0.4)
        conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    seen = []
    cfg = ConnectorConfig(
        type="gspro", enabled=True, host="127.0.0.1", port=listener.getsockname()[1], label="Mac"
    )
    (connector,) = build_connectors(
        [cfg], on_status=lambda target, event: seen.append(event), backoff_seconds=(0.05,)
    )
    connector.start()
    try:
        assert wait_for(lambda: any(e.peer == "Open-Birdie" for e in seen))
    finally:
        connector.stop()
        listener.close()

    named = next(e for e in seen if e.peer == "Open-Birdie")
    assert named.place == "Pi" and named.state == ConnectionState.CONNECTED and not named.away


def test_a_screen_that_opens_later_is_told_the_same_names(kiosk):
    srv, _, _, emitted = kiosk
    cfgs = [
        ConnectorConfig(
            type="gspro", enabled=True, host="127.0.0.1", port=free_port(), label="Mac"
        ),
        ConnectorConfig(
            type="gspro",
            enabled=True,
            host="127.0.0.1",
            port=free_port(),
            label="Pi",
            fallback=True,
        ),
    ]
    connectors = build_connectors(cfgs, backoff_seconds=(0.01,))
    srv.sim_connectors[:] = connectors
    connectors[0].start()
    try:
        assert wait_for(lambda: connectors[0].away, timeout=5.0)
        emitted.clear()
        srv._emit_sim_snapshot()
    finally:
        connectors[0].stop()

    snapshot = {event[1]["target"]: event[1] for event in emitted if event[0] == "sim_status"}
    assert snapshot["gspro"]["place"] == "Mac" and snapshot["gspro"]["away"] is True
    assert snapshot["gspro"]["fallback"] is False
    assert snapshot["gspro-2"]["place"] == "Pi" and snapshot["gspro-2"]["fallback"] is True
    assert snapshot["gspro-2"]["away"] is False  # never started: not judged
