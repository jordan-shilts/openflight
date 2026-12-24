"""Several phones at once: whatever two people tap, every screen ends up the same."""

import threading
from datetime import datetime

import pytest

from openflight import profiles, server as server_module
from openflight.clubs import ClubType
from openflight.launch_monitor import Shot


@pytest.fixture
def monitor(monkeypatch):
    mock = server_module.MockLaunchMonitor(processing_step_s=0)
    monkeypatch.setattr(server_module, "monitor", mock)
    monkeypatch.setattr(server_module, "get_session_logger", lambda: None)
    mock.start(shot_callback=server_module.on_shot_detected)
    yield mock
    mock.stop()


def together(*actions):
    """Run them side by side, released at the same moment."""
    gate = threading.Barrier(len(actions))

    def run(action):
        gate.wait()
        action()

    threads = [threading.Thread(target=run, args=(action,)) for action in actions]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive()


def add_players(*names):
    store = server_module.get_profile_store()
    return [store.add(name).id for name in names]


def test_two_phones_pick_a_club_at_once_and_all_six_agree(phones, monitor):
    six = [phones(f"192.168.1.{50 + n}") for n in range(6)]

    for _round in range(10):
        together(
            lambda: six[0].emit("set_club", {"club": "7-iron"}),
            lambda: six[1].emit("set_club", {"club": "pw"}),
        )
        last = [phone.heard("club_changed")[-1]["club"] for phone in six]
        assert set(last) == {server_module.active_club.value}
        assert monitor.current_club is server_module.active_club


def test_two_phones_pick_a_player_at_once_and_all_six_agree(phones, monitor):
    morgan, taylor = add_players("Morgan", "Taylor")
    six = [phones(f"192.168.1.{50 + n}") for n in range(6)]

    for _round in range(10):
        together(
            lambda: six[0].emit("set_active_profile", {"profile_id": morgan}),
            lambda: six[1].emit("set_active_profile", {"profile_id": taylor}),
        )
        last = [phone.heard("profiles")[-1]["active_profile_id"] for phone in six]
        assert set(last) == {server_module.get_profile_store().get_active().id}


def test_a_slow_answer_does_not_put_the_player_before_back_on_screen(phones, monitor, monkeypatch):
    """One phone's pick is held up between reading the roster and sending it."""
    morgan, taylor = add_players("Morgan", "Taylor")
    watching = phones()
    held, other_done = threading.Event(), threading.Event()
    hint = server_module._sim_player_hint

    def slow_hint():
        if threading.current_thread().name == "slow" and not held.is_set():
            held.set()
            other_done.wait(0.5)
        return hint()

    monkeypatch.setattr(server_module, "_sim_player_hint", slow_hint)
    slow = threading.Thread(
        name="slow", target=server_module.apply_active_profile, args=({"profile_id": morgan},)
    )
    slow.start()
    assert held.wait(5)
    server_module.apply_active_profile({"profile_id": taylor})
    other_done.set()
    slow.join(5)

    assert server_module.get_profile_store().get_active().id == taylor
    assert watching.heard("profiles")[-1]["active_profile_id"] == taylor


def test_a_club_picked_while_a_phone_catches_up_is_the_one_it_ends_on(phones, monitor, monkeypatch):
    waking = phones()
    waking.heard("session_state")
    read = server_module._current_club_id
    picked = []

    def then_a_friend_picks():
        club = read()
        if not picked:
            picked.append(True)
            server_module.apply_club_selection({"club": "pw"})
        return club

    monkeypatch.setattr(server_module, "_current_club_id", then_a_friend_picks)
    waking.emit("get_session")

    assert waking.heard("session_state")[-1]["club"] == "pw"


def test_a_shot_hit_while_a_phone_catches_up_is_not_lost(phones, monitor, monkeypatch):
    waking = phones()
    waking.heard("session_state")
    read = server_module._session_shots
    hit = []

    def then_a_shot():
        shots = read()
        if not hit:
            hit.append(True)
            monitor.record_measured_shot(
                Shot(ball_speed_mph=120.0, timestamp=datetime.now(), club=ClubType.IRON_7)
            )
        return shots

    monkeypatch.setattr(server_module, "_session_shots", then_a_shot)
    waking.emit("get_session")

    assert len(waking.heard("session_state")[-1]["shots"]) == 1


def test_a_phone_that_catches_up_does_not_reset_the_others(phones, monitor):
    waking, playing = phones(), phones()
    playing.heard("session_state")

    waking.emit("get_session")

    assert waking.heard("session_state")
    assert playing.heard("session_state") == []


def test_one_phone_leaving_does_not_touch_the_others(phones, monitor):
    six = [phones(f"192.168.1.{50 + n}") for n in range(6)]
    six[2].socket.disconnect()
    left = [phone for phone in six if phone is not six[2]]

    left[0].emit("set_club", {"club": "5-iron"})

    assert [phone.heard("club_changed")[-1] for phone in left] == [{"club": "5-iron"}] * 5


def test_a_shot_reaches_every_phone(phones, monitor):
    six = [phones(f"192.168.1.{50 + n}") for n in range(6)]

    shot = Shot(ball_speed_mph=120.0, timestamp=datetime.now(), club=ClubType.IRON_7)
    monitor.record_measured_shot(shot)
    assert server_module._wait_until_saved(shot.shot_number, 5)

    heard = [phone.heard("shot") for phone in six]
    assert [len(shots) for shots in heard] == [1] * 6
    assert {shots[0]["shot"]["ball_speed_mph"] for shots in heard} == {120.0}


def test_the_player_picked_last_is_the_one_saved(monkeypatch):
    """A save held up on the card must not land on top of a newer one."""
    monkeypatch.setattr(server_module, "profile_store", None)
    morgan, taylor = add_players("Morgan", "Taylor")
    store = server_module.get_profile_store()
    held, other_done = threading.Event(), threading.Event()
    replace = profiles.os.replace

    def slow_replace(source, target):
        if threading.current_thread().name == "slow":
            held.set()
            other_done.wait(0.5)
        replace(source, target)

    monkeypatch.setattr(profiles.os, "replace", slow_replace)
    slow = threading.Thread(name="slow", target=store.set_active, args=(morgan,))
    slow.start()
    assert held.wait(5)
    store.set_active(taylor)
    other_done.set()
    slow.join(5)

    assert profiles.ProfileStore(store.path).get_active().id == taylor
