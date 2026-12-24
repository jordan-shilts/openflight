"""Which club a shot counts for, given the clubs its player carries."""

import pytest

from openflight.clubs import ClubType
from openflight.player_bag import apply_bags, club_in_bag

BAG = ["driver", "5-wood", "3-hybrid", "5-iron", "putter"]


@pytest.mark.parametrize(
    ("sent", "bag", "meant"),
    [
        (ClubType.WOOD_3, BAG, ClubType.WOOD_5),
        (ClubType.WOOD_5, BAG, ClubType.WOOD_5),
        # No telling which: taken at its word.
        (ClubType.WOOD_7, ["3-wood", "5-wood"], ClubType.WOOD_7),
        (ClubType.WOOD_3, ["driver"], ClubType.WOOD_3),
        (ClubType.WOOD_3, ["5-wood", "7-wood"], ClubType.WOOD_3),
        (ClubType.WOOD_3, ["3-wood"], ClubType.WOOD_3),
        # Swapped for a 7-wood since: it was still a 5-wood.
        (ClubType.WOOD_5, ["driver", "7-wood"], ClubType.WOOD_5),
        (ClubType.IRON_4, BAG, ClubType.IRON_4),
        (ClubType.HYBRID_5, BAG, ClubType.HYBRID_5),
        (ClubType.WOOD_3, None, ClubType.WOOD_3),
    ],
)
def test_club_in_bag(sent, bag, meant):
    assert club_in_bag(sent, bag) is meant


def test_stored_shots_are_read_under_the_players_own_club():
    profiles = [
        {"id": "m", "name": "Morgan", "settings": {"bag": BAG}},
        {"id": "t", "name": "Taylor", "settings": {}},
    ]
    shots = [
        {"id": "1", "club": "3-wood", "profile_id": "m", "profile_name": "Old name"},
        {"id": "2", "club": "3-wood", "profile_id": None, "profile_name": "Morgan"},
        {"id": "3", "club": "3-wood", "profile_id": "t", "profile_name": "Morgan"},
        {"id": "4", "club": "4-iron", "profile_id": "m", "profile_name": "Morgan"},
        {"id": "5", "club": None, "profile_id": "m", "profile_name": "Morgan"},
        {"id": "6", "club": "3-wood"},
    ]
    read = apply_bags(shots, profiles)
    assert [shot["club"] for shot in read] == [
        "5-wood",
        "5-wood",
        "3-wood",
        "4-iron",
        None,
        "3-wood",
    ]
    assert shots[0]["club"] == "3-wood"  # the copy handed in is not edited
