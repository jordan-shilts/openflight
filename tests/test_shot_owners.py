"""A stored shot moved to another player, without changing the stored copy."""

from openflight.shot_owners import ShotOwners, shot_owners_path

ROWS = [
    {"id": "a", "profile_id": "guest", "profile_name": "Taylor", "club": "sw"},
    {"id": "b", "profile_id": "guest", "profile_name": "Taylor", "club": "sw"},
]


def test_moves_only_the_named_shot_and_only_its_player(tmp_path):
    owners = ShotOwners(tmp_path / "owners.jsonl")
    owners.move("a", "p1", "Morgan")

    moved, other = owners.apply(ROWS)

    assert moved == {"id": "a", "profile_id": "p1", "profile_name": "Morgan", "club": "sw"}
    assert other == ROWS[1]
    assert ROWS[0]["profile_name"] == "Taylor"  # the stored row is untouched


def test_the_last_word_counts_and_a_shot_can_be_given_back(tmp_path):
    path = tmp_path / "owners.jsonl"
    ShotOwners(path).move("a", "p1", "Morgan")
    ShotOwners(path).move("a", "p2", "Parker")
    assert ShotOwners(path).apply(ROWS)[0]["profile_name"] == "Parker"

    ShotOwners(path).give_back("a")
    assert ShotOwners(path).apply(ROWS) == ROWS


def test_damaged_lines_are_skipped(tmp_path):
    path = tmp_path / "owners.jsonl"
    path.write_text('[]\n{"shot_id": "a", "player": "x"}\n{"shot_id": "b"')
    ShotOwners(path).move("b", "p1", "Morgan")

    assert [row["profile_name"] for row in ShotOwners(path).apply(ROWS)] == ["Taylor", "Morgan"]


def test_nothing_moved_changes_nothing(tmp_path):
    assert ShotOwners(tmp_path / "none.jsonl").apply(ROWS) == ROWS


def test_kept_beside_the_roster(tmp_path):
    assert shot_owners_path(tmp_path / "profiles.json") == tmp_path / "profiles-shot-owners.jsonl"
