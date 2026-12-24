"""GSPro OpenConnectV1 codec — ResolvedShot <-> wire bytes.

Wraps the OpenConnectV1 dataclasses in messages.py and the GSPro club map in
state.py behind the protocol-neutral Codec interface the transport expects.
Spec: https://gsprogolf.com/GSProConnectV1.html
"""

from typing import List, Optional

from openflight.clubs import ClubType
from openflight.gspro.messages import (
    BallData,
    ShotDataOptions,
    ShotPayload,
    build_heartbeat,
    parse_response,
    serialize_payload,
)
from openflight.gspro.state import club_to_gspro_code, gspro_code_to_club
from openflight.sim.types import (
    InboundEvent,
    PeerInfo,
    PlayerUpdate,
    ResolvedShot,
    ShotAck,
    SimError,
)

# Logical fields GSPro actually transmits (drives the UI provenance badges).
_GSPRO_FIELDS = [
    "ball_speed",
    "vla",
    "hla",
    "total_spin",
    "spin_axis",
    "back_spin",
    "side_spin",
    "carry",
    "club_speed",
    "club_path",
    "attack_angle",
]


PLAYER_NAME_MAX = 40  # profiles.MAX_NAME_LENGTH


def _picked_by_player(player: dict) -> bool:
    """Whether a sim's 201 says its player picked this club by hand (Open-Birdie's
    ``Player.ClubPickedBy`` "player"); anything else is the sim's own pick."""
    return str(player.get("ClubPickedBy") or "").strip().lower() == "player"


def _player_name_from(raw) -> Optional[str]:
    """A sim's Player.Name as a usable name, or None."""
    if not isinstance(raw, str):
        return None
    return raw.strip()[:PLAYER_NAME_MAX] or None


class GSProCodec:
    """OpenConnect V1 wire format (used by GSPro and by OpenGolfSim's
    OpenConnect plugin, and by PAR-TEE). ``name`` is the connector/display
    target — "gspro" for GSPro, "opengolfsim" when this codec drives OGS over its
    OpenConnect plugin, "partee" when it drives the PAR-TEE app.
    """

    def __init__(self, device_id: str = "OpenFlight", units: str = "Yards", name: str = "gspro"):
        self.name = name
        self.device_id = device_id
        self.units = units
        # A sim that names itself in its replies (Open-Birdie) also takes the club
        # in play as ClubName, so both sides show the same club. GSPro never
        # names itself and keeps receiving the spec payload.
        self._peer_named = False
        # The monitor is where the club and the player are picked, so it is
        # master when a link starts: what such a sim says of club and player
        # before its first acknowledgement (its greeting, sent before it has
        # heard ours) is not applied. 2026-11-28: a freshly started Open-Birdie
        # greeted with "driver" and overwrote the club picked on the kiosk.
        self._greeted = False
        self._club: Optional[ClubType] = None
        self._player: Optional[str] = None

    def share_club(self, club: Optional[ClubType]) -> None:
        """Remember the club in play for the heartbeat to carry."""
        self._club = club

    def share_player(self, name: Optional[str]) -> None:
        """Remember who is playing (the active profile) for heartbeats and shots."""
        cleaned = name.strip()[:PLAYER_NAME_MAX] if isinstance(name, str) else ""
        self._player = cleaned or None

    def _player_name(self) -> Optional[str]:
        # Like the club: only for a sim that named itself, never for GSPro.
        return self._player if self._peer_named else None

    def _club_name(self, club: Optional[ClubType]) -> Optional[str]:
        if not self._peer_named or club is None:
            return None
        return club_to_gspro_code(club)

    def build_shot(self, resolved: ResolvedShot) -> bytes:
        has_club_speed = resolved.club_speed_mph is not None
        has_attack = resolved.attack_angle_deg is not None
        has_face = resolved.face_angle_deg is not None
        has_loft = resolved.dynamic_loft_deg is not None
        # Path is always a number on the wire (0.0 when not measured), so only a
        # measured one counts; without it a path-only shot's ClubData was dropped
        # by sims that honour ContainsClubData.
        has_path = resolved.provenance.get("club_path") == "measured"
        has_club_data = has_club_speed or has_attack or has_face or has_loft or has_path
        payload = ShotPayload(
            DeviceID=self.device_id,
            Units=self.units,
            ShotNumber=resolved.shot_number,
            APIversion="1",
            BallData=BallData(
                Speed=round(resolved.ball_speed_mph, 1),
                SpinAxis=round(resolved.spin_axis_deg, 1),
                TotalSpin=round(resolved.total_spin_rpm, 0),
                BackSpin=round(resolved.back_spin_rpm, 0),
                SideSpin=round(resolved.side_spin_rpm, 0),
                HLA=round(resolved.hla, 1),
                VLA=round(resolved.vla, 1),
                CarryDistance=round(resolved.carry_yards, 1),
            ),
            ClubData=self._measured_club_fields(resolved, has_club_data),
            ShotDataOptions=ShotDataOptions(
                ContainsBallData=True,
                ContainsClubData=has_club_data,
                LaunchMonitorIsReady=True,
                LaunchMonitorBallDetected=True,
                IsHeartBeat=False,
            ),
            ClubName=self._club_name(resolved.club),
            PlayerName=self._player_name(),
        )
        return serialize_payload(payload)

    @staticmethod
    def _measured_club_fields(resolved: ResolvedShot, has_club_data: bool) -> dict[str, float]:
        """Only the club fields this shot actually has.

        The full ClubData schema defaults AngleOfAttack, FaceToTarget, Lie, Loft,
        Path, etc. to 0.0, and GSPro displays those zeros (and derives face-to-path
        and similar from them) as if they were measured. Send club speed only when
        measured, path only when the resolver did not have to fill it in, and
        attack angle, face and loft only when measured.

        A shot with no club data at all keeps the spec's ``Speed`` 0.0 placeholder
        behind ``ContainsClubData`` false. A shot that has other club data but no
        club speed leaves ``Speed`` out: with the flag true, 0.0 would be shown as
        a 0 mph swing.
        """
        club: dict[str, float] = {}
        speed = resolved.club_speed_mph
        if speed is not None:
            club["Speed"] = round(speed, 1)
        elif not has_club_data:
            club["Speed"] = 0.0
        if resolved.provenance.get("club_path") != "estimated":
            club["Path"] = round(resolved.club_path_deg, 1)
        optional = (
            ("AngleOfAttack", resolved.attack_angle_deg),
            ("FaceToTarget", resolved.face_angle_deg),
            ("Loft", resolved.dynamic_loft_deg),
        )
        for name, value in optional:
            if value is not None:
                club[name] = round(value, 1)
        return club

    def parse_inbound(self, frame: bytes) -> List[InboundEvent]:
        resp = parse_response(frame)  # raises ValueError on malformed JSON
        # a GSPro-compatible sim that names itself (e.g. Open-Birdie)
        events: List[InboundEvent] = (
            [PeerInfo(name=resp.Simulator, place=resp.Place or "")] if resp.Simulator else []
        )
        if resp.Simulator:
            self._peer_named = True
        if resp.Code == 201 and resp.Player:
            greeting = self._peer_named and not self._greeted
            club = ignored = None
            if "Club" in resp.Player and not greeting:
                named = gspro_code_to_club(str(resp.Player["Club"]))
                # A sim that names itself is followed only for a club its player
                # picked there by hand. 2026-12-01: Open-Birdie's auto club picked
                # driver, then 5-iron, for the distance left, and the kiosk took
                # them over the 6-iron in play. GSPro never names itself and
                # keeps setting the club, as its players expect.
                if not self._peer_named or _picked_by_player(resp.Player):
                    club = named
                else:
                    ignored = named
            events.append(
                PlayerUpdate(
                    handed=str(resp.Player["Handed"]) if "Handed" in resp.Player else None,
                    club=club,
                    name=None if greeting else _player_name_from(resp.Player.get("Name")),
                    named=not greeting and "Name" in resp.Player,
                    ignored_club=ignored,
                )
            )
        elif resp.Code >= 500:
            events.append(SimError(message=resp.Message))
        elif resp.Code == 200:
            # It has answered something of ours, so its greeting is behind us
            # (TCP keeps the order): from here its club and player are picks.
            self._greeted = True
            events.append(ShotAck(ok=True, message=resp.Message))
        return events

    def heartbeat_bytes(self) -> Optional[bytes]:
        return build_heartbeat(
            self.device_id,
            self.units,
            shot_number=0,
            club_name=self._club_name(self._club),
            player_name=self._player_name(),
        )

    def on_connect_bytes(self) -> Optional[bytes]:
        # A new connection: whoever answers has yet to name itself and greet.
        self._peer_named = False
        self._greeted = False
        return None

    def fields_for_target(self) -> List[str]:
        return list(_GSPRO_FIELDS)
