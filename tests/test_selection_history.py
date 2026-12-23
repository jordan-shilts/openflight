"""What was selected when the ball was hit, seconds before the shot arrives."""

from openflight.profiles import ProfileStore
from openflight.selection_history import MAX_SWING_AGE_S, SelectionHistory


def _history(initial="driver"):
    now = {"t": 1000.0}
    return SelectionHistory(initial, clock=lambda: now["t"]), now


def test_a_pick_made_after_the_swing_does_not_count():
    history, now = _history()
    now["t"] += 10
    history.record("7-iron")
    now["t"] += 3

    assert history.at(0) == "7-iron"
    assert history.at(2.9) == "7-iron"
    assert history.at(7) == "driver"


def test_before_the_first_pick_the_oldest_known_one_stands():
    history, _now = _history()

    assert history.at(60) == "driver"


def test_old_picks_are_forgotten_but_the_one_still_in_play_is_kept():
    history, now = _history()
    for n in range(500):
        now["t"] += 1
        history.record(n)

    assert history.at(MAX_SWING_AGE_S) == 499 - MAX_SWING_AGE_S
    assert len(history._picks) <= MAX_SWING_AGE_S + 2  # pylint: disable=protected-access


def test_the_player_at_the_swing(tmp_path, monkeypatch):
    now = {"t": 1000.0}
    store = ProfileStore(tmp_path / "profiles.json")
    first = store.get_active()
    history = SelectionHistory(first.id, clock=lambda: now["t"])
    monkeypatch.setattr(store, "_active_history", history)
    now["t"] += 10
    second = store.add("Morgan")
    now["t"] += 3

    assert store.active_at(0) == second
    assert store.active_at(7) == first
    store.remove(first.id)
    assert store.active_at(7) == second  # gone since: the active one
