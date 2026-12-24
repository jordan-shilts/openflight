"""Shots follow the simulator's real player, never a stand-in name.

2026-12-23: GSPro's driving range names its player "Practice". The monitor made
a profile of that name at the first range shot and filed 17 shots under it.
A simulator now only picks an existing profile; it never adds one.
"""

import json
import threading

import pytest

from openflight.gspro.codec import GSProCodec
from openflight.profiles import ORIGIN_MONITOR, ProfileStore, looks_like_stand_in
from openflight.sim.types import PlayerUpdate


def gspro_201(name=None, *, with_name=True, club="I7"):
    player = {"Handed": "RH", "Club": club}
    if with_name:
        player["Name"] = name
    return json.dumps(
        {"Code": 201, "Message": "GSPro Player Information", "Player": player}
    ).encode()


def player_update(codec, frame):
    return next(e for e in codec.parse_inbound(frame) if isinstance(e, PlayerUpdate))


@pytest.fixture
def kiosk(monkeypatch, tmp_path):
    import openflight.server as srv

    store = ProfileStore(tmp_path / "profiles.json")
    store.rename(store.get_active().id, "Morgan")
    emitted = []
    monkeypatch.setattr(srv, "profile_store", store)
    monkeypatch.setattr(srv, "sim_connectors", [])
    monkeypatch.setattr(srv.socketio, "emit", lambda *a, **k: emitted.append(a))
    monkeypatch.setattr(srv, "get_session_logger", lambda: None)
    monkeypatch.setattr(srv, "_publish_phone_event", lambda *a, **k: None)
    monkeypatch.setattr(srv, "last_sim_player", None)
    return srv, store, emitted


def from_gspro(srv, frame, codec=None):
    srv._sim_on_inbound("gspro", player_update(codec or GSProCodec(), frame))


def last_hint(emitted):
    snapshots = [event[1] for event in emitted if event[0] == "profiles"]
    return snapshots[-1]["sim_player"] if snapshots else None


# --- which names are stand-ins ---------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "Practice",
        "practice",
        "Guest",
        "Guest 2",
        "Player",
        "Player 1",
        "player1",
        "Player #3",
        "Golfer",
        "Driving Range",
        "",
        "   ",
        None,
    ],
)
def test_placeholder_names_look_like_stand_ins(name):
    assert looks_like_stand_in(name)


@pytest.mark.parametrize("name", ["Morgan", "Taylor", "Practice Pat", "Player One Fan"])
def test_real_names_do_not(name):
    assert not looks_like_stand_in(name)


# --- the range ---------------------------------------------------------------------


def test_the_range_keeps_the_last_real_player_and_adds_no_profile(kiosk):
    srv, store, emitted = kiosk

    from_gspro(srv, gspro_201("Practice"))

    assert store.get_active().name == "Morgan"
    assert store.active_at(0).name == "Morgan"  # the next shot is saved as Morgan
    assert [p.name for p in store.list()] == ["Morgan"]
    assert last_hint(emitted) == {
        "target": "gspro",
        "name": "Practice",
        "followed": False,
        "reason": "stand_in",
    }


def test_a_practice_profile_a_simulator_made_earlier_is_not_followed(kiosk, tmp_path):
    srv, store, _ = kiosk
    # What the monitor did before this fix: a plain add, with no origin mark.
    store.add("Practice")
    store.set_active(store.list()[0].id)

    from_gspro(srv, gspro_201("Practice"))

    assert store.get_active().name == "Morgan"


def test_a_practice_profile_added_on_the_monitor_is_followed(kiosk):
    srv, store, _ = kiosk
    store.add("Practice", origin=ORIGIN_MONITOR)
    store.set_active(store.list()[0].id)

    from_gspro(srv, gspro_201("practice"))

    assert store.get_active().name == "Practice"


def test_an_empty_name_is_always_a_stand_in(kiosk):
    srv, store, emitted = kiosk
    store.add("Taylor")

    from_gspro(srv, gspro_201(""))

    assert store.get_active().name == "Taylor"
    assert len(store.list()) == 2
    assert last_hint(emitted)["reason"] == "stand_in"


def test_a_missing_name_is_always_a_stand_in(kiosk):
    srv, store, _ = kiosk
    store.add("Taylor")

    from_gspro(srv, gspro_201(None))

    assert store.get_active().name == "Taylor"
    assert len(store.list()) == 2


def test_a_real_player_named_guest_is_followed(kiosk):
    srv, store, _ = kiosk
    store.add("Guest", origin=ORIGIN_MONITOR)
    store.set_active(store.list()[0].id)

    from_gspro(srv, gspro_201("GUEST"))

    assert store.get_active().name == "Guest"


def test_a_real_player_named_player_1_is_followed_even_without_an_origin_mark(kiosk):
    srv, store, _ = kiosk
    store.add("Player 1")
    store.set_active(store.list()[0].id)

    from_gspro(srv, gspro_201("player 1"))

    assert store.get_active().name == "Player 1"


def test_guest_with_no_such_profile_is_a_stand_in(kiosk):
    srv, store, emitted = kiosk

    from_gspro(srv, gspro_201("Guest"))

    assert store.get_active().name == "Morgan"
    assert [p.name for p in store.list()] == ["Morgan"]
    assert last_hint(emitted)["reason"] == "stand_in"


def test_a_name_nobody_has_adds_no_profile_and_says_so(kiosk):
    srv, store, emitted = kiosk

    from_gspro(srv, gspro_201("Riley"))

    assert store.get_active().name == "Morgan"
    assert [p.name for p in store.list()] == ["Morgan"]
    assert last_hint(emitted) == {
        "target": "gspro",
        "name": "Riley",
        "followed": False,
        "reason": "unknown",
    }


# --- a round -------------------------------------------------------------------------


def test_in_a_round_each_shot_goes_to_the_games_current_player(kiosk):
    srv, store, emitted = kiosk
    store.add("Taylor")

    from_gspro(srv, gspro_201("Morgan"))
    assert store.active_at(0).name == "Morgan"
    from_gspro(srv, gspro_201("Taylor"))
    assert store.active_at(0).name == "Taylor"
    from_gspro(srv, gspro_201("Practice"))  # a stray stand-in mid-round
    assert store.active_at(0).name == "Taylor"
    from_gspro(srv, gspro_201("Morgan"))
    assert store.active_at(0).name == "Morgan"
    assert last_hint(emitted) is None  # followed again, so the hint is gone


def test_after_a_reconnect_the_next_201_names_the_player(kiosk):
    srv, store, _ = kiosk
    store.add("Taylor")
    codec = GSProCodec()
    from_gspro(srv, gspro_201("Taylor"), codec)

    codec.on_connect_bytes()  # the relay or GSPro reconnected
    assert store.get_active().name == "Taylor"  # kept until GSPro says otherwise
    from_gspro(srv, gspro_201("Morgan"), codec)

    assert store.get_active().name == "Morgan"


def test_the_followed_player_survives_a_restart_of_the_monitor(kiosk, tmp_path):
    srv, store, _ = kiosk
    store.add("Taylor")
    store.set_active(store.list()[0].id)
    from_gspro(srv, gspro_201("Taylor"))

    restarted = ProfileStore(tmp_path / "profiles.json")

    assert restarted.get_active().name == "Taylor"


def test_a_distance_only_update_changes_nothing_on_screen(kiosk):
    srv, store, emitted = kiosk
    from_gspro(srv, gspro_201("Practice"))
    count = len(emitted)

    from_gspro(srv, gspro_201(with_name=False))

    assert store.get_active().name == "Morgan"
    assert len([e for e in emitted[count:] if e[0] == "profiles"]) == 0


def test_a_profile_added_on_the_monitor_is_marked_as_such(kiosk):
    srv, store, _ = kiosk

    srv.handle_add_profile({"name": "Taylor"})

    taylor = next(p for p in store.list() if p.name == "Taylor")
    assert taylor.settings == {"origin": ORIGIN_MONITOR}


def test_adding_the_games_player_on_the_screen_follows_it(kiosk):
    srv, store, emitted = kiosk
    from_gspro(srv, gspro_201("Riley"))

    srv.handle_add_profile({"name": "Riley"})

    assert store.get_active().name == "Riley"
    assert last_hint(emitted) is None


def test_a_second_tap_on_add_makes_no_namesake(kiosk):
    srv, store, emitted = kiosk
    from_gspro(srv, gspro_201("Riley"))

    # The kiosk handles each tap in its own thread.
    taps = [
        threading.Thread(target=srv.handle_add_profile, args=({"name": "Riley"},)) for _ in range(4)
    ]
    for tap in taps:
        tap.start()
    for tap in taps:
        tap.join()

    assert [p.name for p in store.list()].count("Riley") == 1
    assert store.get_active().name == "Riley"
    assert last_hint(emitted) is None


# --- the codec -----------------------------------------------------------------------


def test_the_codec_says_whether_a_name_field_was_sent():
    codec = GSProCodec()

    assert player_update(codec, gspro_201("")).named is True
    assert player_update(codec, gspro_201("Practice")).named is True
    assert player_update(codec, gspro_201(with_name=False)).named is False
