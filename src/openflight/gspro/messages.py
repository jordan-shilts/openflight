"""OpenConnectV1 JSON schema (https://gsprogolf.com/GSProConnectV1.html)."""

import json
from dataclasses import asdict, dataclass, field
from typing import Optional, Union


@dataclass
class BallData:
    Speed: float = 0.0
    SpinAxis: float = 0.0
    TotalSpin: float = 0.0
    BackSpin: float = 0.0
    SideSpin: float = 0.0
    HLA: float = 0.0
    VLA: float = 0.0
    CarryDistance: float = 0.0


@dataclass
class ClubData:
    Speed: float = 0.0
    AngleOfAttack: float = 0.0
    FaceToTarget: float = 0.0
    Lie: float = 0.0
    Loft: float = 0.0
    Path: float = 0.0
    SpeedAtImpact: float = 0.0
    VerticalFaceImpact: float = 0.0
    HorizontalFaceImpact: float = 0.0
    ClosureRate: float = 0.0


@dataclass
class ShotDataOptions:
    ContainsBallData: bool = True
    ContainsClubData: bool = False
    LaunchMonitorIsReady: bool = True
    LaunchMonitorBallDetected: bool = True
    IsHeartBeat: bool = False


# A dict sends only the fields it holds: shots leave unmeasured club fields out
# instead of sending the dataclass's 0.0 defaults as if they were measured.
ClubFields = Union[ClubData, dict[str, float]]


@dataclass
class ShotPayload:
    DeviceID: str
    Units: str
    ShotNumber: int
    APIversion: str  # string "1", not int (per spec)
    BallData: BallData = field(default_factory=BallData)
    ClubData: ClubFields = field(default_factory=ClubData)
    ShotDataOptions: ShotDataOptions = field(default_factory=ShotDataOptions)
    # Not part of the GSPro spec: the club in play as a GSPro code ("I7"), sent
    # only to a simulator that names itself (Open-Birdie), never to GSPro.
    ClubName: Optional[str] = None
    # Likewise not in the spec: who is playing (the monitor's active profile).
    PlayerName: Optional[str] = None


@dataclass
class GSProResponse:
    Code: int
    Message: str = ""
    Player: Optional[dict] = None
    # Not part of the GSPro spec: a simulator that speaks the protocol without being
    # GSPro (Open-Birdie, say) can name itself here, so the UI shows what it is
    # actually connected to. GSPro itself never sends it.
    Simulator: Optional[str] = None
    # Likewise: which computer that simulator runs on ("Mac", "Pi").
    Place: Optional[str] = None


def serialize_payload(payload: ShotPayload) -> bytes:
    body = asdict(payload)
    for extra in ("ClubName", "PlayerName"):
        if body.get(extra) is None:
            body.pop(extra, None)  # the spec payload, byte for byte
    return json.dumps(body, separators=(",", ":")).encode("utf-8")


def build_heartbeat(
    device_id: str,
    units: str,
    shot_number: int,
    club_name: Optional[str] = None,
    player_name: Optional[str] = None,
) -> bytes:
    payload = ShotPayload(
        DeviceID=device_id,
        Units=units,
        ShotNumber=shot_number,
        APIversion="1",
        ClubName=club_name,
        PlayerName=player_name,
        ShotDataOptions=ShotDataOptions(
            ContainsBallData=False,
            ContainsClubData=False,
            LaunchMonitorIsReady=True,
            LaunchMonitorBallDetected=False,
            IsHeartBeat=True,
        ),
    )
    return serialize_payload(payload)


def parse_response(raw: bytes) -> GSProResponse:
    """Parse a GSPro reply. Raises ValueError on malformed JSON."""
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ValueError(f"Malformed GSPro response: {e}") from e
    simulator = obj.get("Simulator")
    simulator = simulator.strip()[:40] if isinstance(simulator, str) else ""
    place = obj.get("Place")
    place = " ".join(place.split())[:24] if isinstance(place, str) else ""
    return GSProResponse(
        Code=int(obj.get("Code", 0)),
        Message=str(obj.get("Message", "")),
        Player=obj.get("Player"),
        Simulator=simulator or None,
        Place=place or None,
    )
