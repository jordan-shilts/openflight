"""A stored shot saved under the wrong player or club, put right without changing the stored copy."""

from openflight.shot_corrections import ShotCorrections, shot_corrections_path

ROWS = [
    {"id": "a", "profile_id": "guest", "profile_name": "Taylor", "club": "sw", "carry_yards": 90},
    {"id": "b", "profile_id": "guest", "profile_name": "Taylor", "club": "sw", "carry_yards": 91},
]
MORGAN = {"profile_id": "p1", "profile_name": "Morgan"}


def test_moves_only_the_named_shot_and_only_its_player(tmp_path):
    corrections = ShotCorrections(tmp_path / "corrections.jsonl")
    corrections.set_player("a", "p1", "Morgan")

    assert corrections.apply(ROWS) == [{**ROWS[0], **MORGAN}, ROWS[1]]
    assert ROWS[0]["profile_name"] == "Taylor"  # the stored row is untouched


def test_player_and_club_are_corrected_and_undone_apart(tmp_path):
    path = tmp_path / "corrections.jsonl"
    ShotCorrections(path).set_player("a", "p2", "Parker")
    ShotCorrections(path).set_club("a", "gw")
    ShotCorrections(path).set_player("a", "p1", "Morgan")  # the last word counts
    assert ShotCorrections(path).apply(ROWS)[0] == {**ROWS[0], **MORGAN, "club": "gw"}

    ShotCorrections(path).undo_player("a")
    assert ShotCorrections(path).apply(ROWS)[0] == {**ROWS[0], "club": "gw"}
    ShotCorrections(path).undo_club("a")
    assert ShotCorrections(path).apply(ROWS) == ROWS


def test_a_measurement_cannot_be_corrected(tmp_path):
    path = tmp_path / "corrections.jsonl"
    path.write_text('{"shot_id": "a", "fields": {"carry_yards": 300, "club": "gw"}}\n')

    assert ShotCorrections(path).apply(ROWS)[0] == {**ROWS[0], "club": "gw"}


def test_damaged_lines_are_skipped(tmp_path):
    path = tmp_path / "corrections.jsonl"
    path.write_text(
        '[]\n{"shot_id": "a", "fields": "x"}\n{"shot_id": "a", "fields": 3}\n{"shot_id"'
    )
    ShotCorrections(path).set_player("b", "p1", "Morgan")

    assert [row["profile_name"] for row in ShotCorrections(path).apply(ROWS)] == [
        "Taylor",
        "Morgan",
    ]


def test_nothing_corrected_changes_nothing(tmp_path):
    assert ShotCorrections(tmp_path / "none.jsonl").apply(ROWS) == ROWS


def test_kept_beside_the_roster(tmp_path):
    path = shot_corrections_path(tmp_path / "profiles.json")
    assert path == tmp_path / "profiles-shot-corrections.jsonl"
