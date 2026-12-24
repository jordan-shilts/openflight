"""Practice results are saved for good, one player at a time."""

import pytest

from openflight import practice_records, server as server_module
from openflight.practice_records import PracticeRecords, RecordRefused, practice_path
from openflight.profiles import ProfileStore

BALL = {"club": "sw", "swing": "half", "carry_yards": 41.5}


@pytest.fixture
def store(tmp_path):
    return PracticeRecords(tmp_path / "practice.jsonl")


def test_records_come_back_oldest_first_for_their_player_only(store):
    first = store.add("morgan", "wedge_ball", BALL)
    store.add("taylor", "wedge_ball", {"carry_yards": 99})
    second = store.add("morgan", "wedge_reset", {"club": "sw", "swing": "half"})

    assert store.list("morgan") == [first, second]
    assert store.list("parker") == []


def test_a_save_sent_twice_counts_once(store):
    store.add("morgan", "wedge_ball", BALL, "ball-1")
    store.add("morgan", "wedge_ball", BALL, "ball-1")

    assert len(store.list("morgan")) == 1


def test_half_a_line_from_a_power_cut_costs_only_that_line(tmp_path):
    path = tmp_path / "practice.jsonl"
    store = PracticeRecords(path)
    store.add("morgan", "wedge_ball", BALL)
    with path.open("a") as handle:
        handle.write('{"id": "x", "profile_id": "mor')
    store.add("morgan", "wedge_ball", BALL)

    assert len(store.list("morgan")) == 2


@pytest.mark.parametrize(
    "profile_id,kind,data,record_id",
    [
        ("", "wedge_ball", BALL, None),
        (None, "wedge_ball", BALL, None),
        ("morgan", "shopping", BALL, None),
        ("morgan", "wedge_ball", [1], None),
        ("morgan", "wedge_ball", {"carry_yards": float("nan")}, None),
        ("morgan", "wedge_ball", {"note": "x" * practice_records.MAX_DATA_BYTES}, None),
        ("morgan", "wedge_ball", BALL, "x" * 65),
        ("morgan", "wedge_ball", BALL, 7),
    ],
)
def test_what_cannot_be_trusted_is_refused_and_nothing_is_written(
    store, profile_id, kind, data, record_id
):
    with pytest.raises(RecordRefused):
        store.add(profile_id, kind, data, record_id)
    assert store.list("morgan") == []


def test_a_full_file_refuses_more_but_keeps_what_it_has(store, monkeypatch):
    store.add("morgan", "wedge_ball", BALL)
    monkeypatch.setattr(practice_records, "MAX_FILE_BYTES", 10)
    with pytest.raises(RecordRefused, match="full"):
        store.add("morgan", "wedge_ball", BALL)
    assert len(store.list("morgan")) == 1


class TestApi:
    @pytest.fixture
    def player(self, tmp_path, monkeypatch):
        roster = ProfileStore(tmp_path / "profiles.json")
        monkeypatch.setattr(server_module, "profile_store", roster)
        return roster.get_active().id

    def test_saves_beside_the_roster_and_reads_back(self, player, tmp_path):
        client = server_module.app.test_client()
        saved = client.post(f"/api/practice/{player}", json={"kind": "wedge_ball", "data": BALL})

        assert saved.status_code == 201
        assert practice_path(tmp_path / "profiles.json").exists()
        assert client.get(f"/api/practice/{player}").get_json() == {"records": [saved.get_json()]}

    def test_says_why_it_refuses(self, player):
        client = server_module.app.test_client()

        assert client.post("/api/practice/nobody", json={}).status_code == 404
        assert client.post(f"/api/practice/{player}", data="hi").status_code == 400
        refused = client.post(f"/api/practice/{player}", json={"kind": "x", "data": {}})
        assert refused.status_code == 400
        assert "kind" in refused.get_json()["error"]

    def test_a_failing_card_is_an_error_not_a_silent_loss(self, player, monkeypatch):
        def broken(*_args):
            raise OSError("read-only file system")

        monkeypatch.setattr("openflight.practice_records.append_line", broken)
        reply = server_module.app.test_client().post(
            f"/api/practice/{player}", json={"kind": "wedge_ball", "data": BALL}
        )
        assert reply.status_code == 500
