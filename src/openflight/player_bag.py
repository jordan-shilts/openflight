"""The clubs each player carries, kept in their profile's settings.

A bag decides which clubs the Bag screen and the club picker show. A player who
never set one has none, and nothing here changes for them. A stored shot is
never edited: a bag is applied to copies as they are read.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional

from .clubs import ClubType

BAG_KEY = "bag"

_OTHER_FAIRWAY_WOODS = (ClubType.WOOD_5, ClubType.WOOD_7)


def clean_bag(raw: Any) -> Optional[list[str]]:
    """Known clubs, each once, in ``ClubType`` order. None when that leaves nothing."""
    if not isinstance(raw, (list, tuple)):
        return None
    clubs = [club.value for club in ClubType if club is not ClubType.UNKNOWN and club.value in raw]
    return clubs or None


def club_in_bag(club: ClubType, bag: Optional[Iterable[str]]) -> ClubType:
    """The club this really is for a player with this bag.

    GSPro can call the player's only fairway wood "W3" when it is a 5-wood. With
    no 3-wood and exactly one other fairway wood in the bag, a 3-wood is that
    one. Every other club is taken at its word, in the bag or not, because
    there is no telling which club it would be: a 5-wood the player has since
    swapped for a 7-wood really was a 5-wood.
    """
    if bag is None or club is not ClubType.WOOD_3 or club.value in bag:
        return club
    carried = [wood for wood in _OTHER_FAIRWAY_WOODS if wood.value in bag]
    return carried[0] if len(carried) == 1 else club


def apply_bags(shots: Iterable[dict], profiles: Iterable[Mapping]) -> list[dict]:
    """The history's shots, each under the club its player really carries."""
    roster = [(p["id"], p["name"], clean_bag(p["settings"].get(BAG_KEY))) for p in profiles]
    by_id = {profile_id: bag for profile_id, _, bag in roster}
    by_name = {name: bag for _, name, bag in roster}

    def in_bag(shot: dict) -> dict:
        # The same match as the screens': by id, or by name for a shot saved without one.
        profile_id = shot.get("profile_id")
        bag = by_id.get(profile_id) if profile_id else by_name.get(shot.get("profile_name"))
        try:
            club = ClubType(shot.get("club"))
        except ValueError:
            return shot
        carried = club_in_bag(club, bag)
        return shot if carried is club else {**shot, "club": carried.value}

    return [in_bag(shot) for shot in shots]
