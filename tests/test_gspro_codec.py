"""Tests for gspro.codec — OpenConnectV1 wire serialization + inbound parsing."""
import json

from openflight.clubs import ClubType
from openflight.gspro.codec import GSProCodec
from openflight.sim.types import PlayerUpdate, ResolvedShot, ShotAck, SimError


def _resolved(**kw) -> ResolvedShot:
    base = dict(
        shot_number=1, ball_speed_mph=140.0, vla=12.0, hla=1.5,
        total_spin_rpm=2500.0, spin_axis_deg=-3.0, back_spin_rpm=2496.6,
        side_spin_rpm=-130.8, carry_yards=255.0, club_path_deg=0.5,
        club=ClubType.DRIVER, club_speed_mph=110.0,
        provenance={},
    )
    base.update(kw)
    return ResolvedShot(**base)


def _build(codec, resolved) -> dict:
    return json.loads(codec.build_shot(resolved).decode("utf-8"))


def test_build_shot_full_payload():
    p = _build(GSProCodec(), _resolved())
    assert p["DeviceID"] == "OpenFlight"
    assert p["Units"] == "Yards"
    assert p["ShotNumber"] == 1
    assert p["APIversion"] == "1" and isinstance(p["APIversion"], str)
    assert p["BallData"]["Speed"] == 140.0
    assert p["BallData"]["VLA"] == 12.0
    assert p["BallData"]["HLA"] == 1.5
    assert p["BallData"]["TotalSpin"] == 2500.0
    assert p["BallData"]["SpinAxis"] == -3.0
    assert p["BallData"]["CarryDistance"] == 255.0
    assert p["ClubData"]["Speed"] == 110.0
    assert p["ClubData"]["Path"] == 0.5
    assert p["ShotDataOptions"]["ContainsClubData"] is True


def test_build_shot_no_club_speed_drops_club_flag():
    p = _build(GSProCodec(), _resolved(club_speed_mph=None))
    assert p["ClubData"]["Speed"] == 0.0
    assert p["ShotDataOptions"]["ContainsClubData"] is False


def test_build_shot_sends_attack_angle_when_resolved():
    p = _build(GSProCodec(), _resolved(attack_angle_deg=-2.94))
    assert p["ClubData"]["AngleOfAttack"] == -2.9
    assert p["ShotDataOptions"]["ContainsClubData"] is True
    # an attack angle alone (no club speed) still carries club data
    p = _build(GSProCodec(), _resolved(club_speed_mph=None, attack_angle_deg=1.2))
    assert p["ClubData"]["AngleOfAttack"] == 1.2
    assert p["ShotDataOptions"]["ContainsClubData"] is True


def test_build_shot_sends_face_angle_and_loft_when_resolved():
    p = _build(GSProCodec(), _resolved(face_angle_deg=1.84, dynamic_loft_deg=13.36))
    assert p["ClubData"]["FaceToTarget"] == 1.8
    assert p["ClubData"]["Loft"] == 13.4
    # face or loft alone (no club speed) still carries club data
    p = _build(GSProCodec(), _resolved(club_speed_mph=None, face_angle_deg=-0.6))
    assert p["ClubData"]["FaceToTarget"] == -0.6
    assert p["ShotDataOptions"]["ContainsClubData"] is True
    p = _build(GSProCodec(), _resolved(club_speed_mph=None, dynamic_loft_deg=21.0))
    assert p["ShotDataOptions"]["ContainsClubData"] is True


def test_build_shot_without_face_angle_or_loft_leaves_them_out():
    """Unmeasured face and loft are left out, not sent as 0.0 (GSPro shows zeros as readings)."""
    p = _build(GSProCodec(), _resolved())
    assert "FaceToTarget" not in p["ClubData"]
    assert "Loft" not in p["ClubData"]


def test_build_shot_without_attack_angle_leaves_it_out():
    p = _build(GSProCodec(), _resolved())
    assert "AngleOfAttack" not in p["ClubData"]


def test_build_shot_sends_every_measured_club_field_and_only_those():
    p = _build(
        GSProCodec(),
        _resolved(attack_angle_deg=-2.94, face_angle_deg=1.84, dynamic_loft_deg=13.36,
                  provenance={"club_path": "measured"}),
    )
    assert p["ClubData"] == {
        "Speed": 110.0, "Path": 0.5, "AngleOfAttack": -2.9, "FaceToTarget": 1.8, "Loft": 13.4,
    }


def test_build_shot_options_flags():
    opts = _build(GSProCodec(), _resolved())["ShotDataOptions"]
    assert opts["ContainsBallData"] is True
    assert opts["LaunchMonitorIsReady"] is True
    assert opts["LaunchMonitorBallDetected"] is True
    assert opts["IsHeartBeat"] is False


def test_device_id_and_units_configurable():
    p = _build(GSProCodec(device_id="Bay7", units="Meters"), _resolved())
    assert p["DeviceID"] == "Bay7"
    assert p["Units"] == "Meters"


def test_heartbeat_bytes_shape():
    obj = json.loads(GSProCodec().heartbeat_bytes().decode("utf-8"))
    assert obj["ShotDataOptions"]["IsHeartBeat"] is True
    assert obj["ShotDataOptions"]["LaunchMonitorIsReady"] is True
    assert obj["ShotDataOptions"]["LaunchMonitorBallDetected"] is False


def test_on_connect_bytes_none():
    assert GSProCodec().on_connect_bytes() is None


def test_parse_player_update_code_201():
    raw = json.dumps({"Code": 201, "Player": {"Handed": "LH", "Club": "I7"}}).encode()
    events = GSProCodec().parse_inbound(raw)
    assert len(events) == 1
    evt = events[0]
    assert isinstance(evt, PlayerUpdate)
    assert evt.handed == "LH"
    assert evt.club is ClubType.IRON_7


def test_parse_player_update_putter():
    raw = json.dumps({"Code": 201, "Player": {"Handed": "RH", "Club": "PT"}}).encode()
    (evt,) = GSProCodec().parse_inbound(raw)
    assert isinstance(evt, PlayerUpdate)
    assert evt.club is ClubType.PUTTER


def test_parse_shot_ack_code_200():
    events = GSProCodec().parse_inbound(json.dumps({"Code": 200, "Message": "OK"}).encode())
    assert isinstance(events[0], ShotAck)
    assert events[0].ok is True


def test_parse_error_code_5xx():
    events = GSProCodec().parse_inbound(json.dumps({"Code": 501, "Message": "bad"}).encode())
    assert isinstance(events[0], SimError)
    assert events[0].message == "bad"


def test_parse_unknown_code_yields_nothing():
    assert GSProCodec().parse_inbound(json.dumps({"Code": 0}).encode()) == []


def test_fields_for_target_lists_logical_fields():
    fields = GSProCodec().fields_for_target()
    assert "ball_speed" in fields and "carry" in fields and "club_path" in fields
    assert "attack_angle" in fields


def test_name_defaults_to_gspro_and_is_configurable():
    assert GSProCodec().name == "gspro"
    # OGS reaches this same OpenConnect codec under its own target name.
    assert GSProCodec(name="opengolfsim").name == "opengolfsim"


def test_parse_inbound_reports_a_named_peer_before_the_event():
    from openflight.sim.types import PeerInfo

    events = GSProCodec().parse_inbound(
        json.dumps({"Code": 200, "Message": "Shot received successfully", "Simulator": "Open-Birdie"}).encode()
    )
    assert isinstance(events[0], PeerInfo) and events[0].name == "Open-Birdie"
    assert isinstance(events[1], ShotAck)
    player = GSProCodec().parse_inbound(
        json.dumps({"Code": 201, "Message": "GSPro Player Information", "Player": {"Club": "DR"}, "Simulator": "Open-Birdie"}).encode()
    )
    assert [type(e).__name__ for e in player] == ["PeerInfo", "PlayerUpdate"]
    plain = GSProCodec().parse_inbound(json.dumps({"Code": 200, "Message": "ok"}).encode())
    assert not any(isinstance(e, PeerInfo) for e in plain), "real GSPro: no peer name"


def _named_peer_codec(name="Open-Birdie"):
    codec = GSProCodec()
    codec.parse_inbound(json.dumps({"Code": 200, "Message": "ok", "Simulator": name}).encode())
    return codec


def test_shot_names_its_club_only_to_a_sim_that_named_itself():
    """Open-Birdie reads ClubName; GSPro's own messages never name a simulator,
    so GSPro keeps receiving exactly the spec payload."""
    assert "ClubName" not in _build(GSProCodec(), _resolved(club=ClubType.IRON_5))
    named = _build(_named_peer_codec(), _resolved(club=ClubType.IRON_5))
    assert named["ClubName"] == "I5"
    unknown = _build(_named_peer_codec(), _resolved(club=ClubType.UNKNOWN))
    assert "ClubName" not in unknown


def test_heartbeat_carries_the_shared_club_to_a_named_sim():
    codec = GSProCodec()
    codec.share_club(ClubType.IRON_8)
    assert "ClubName" not in json.loads(codec.heartbeat_bytes())
    named = _named_peer_codec()
    named.share_club(ClubType.IRON_8)
    beat = json.loads(named.heartbeat_bytes())
    assert beat["ClubName"] == "I8"
    assert beat["ShotDataOptions"]["IsHeartBeat"] is True
    named.share_club(ClubType.UNKNOWN)
    assert "ClubName" not in json.loads(named.heartbeat_bytes())


def test_every_club_with_a_gspro_code_round_trips():
    from openflight.gspro.state import club_to_gspro_code, gspro_code_to_club

    for code in ("DR", "W3", "H3", "I5", "I9", "PW", "SW", "PT"):
        assert club_to_gspro_code(gspro_code_to_club(code)) == code
    assert club_to_gspro_code(ClubType.UNKNOWN) is None


# --- the club is picked on the monitor, not by the game (garage 2026-12-01) ------------
#
# The player hit a 6-iron all session. Open-Birdie's auto club picked a club for
# the distance at each new lie and sent it as a 201: the kiosk went to driver at
# 19:08:43 and to 5-iron at 19:09:32, and 16 of 17 shots were tagged with the wrong club.
# A sim that names itself (Open-Birdie) now changes the club only for a club its
# player picked there by hand (Player.ClubPickedBy "player"). GSPro is unchanged.

OPEN_BIRDIE_DRIVER_GREETING = {
    "Code": 201,
    "Message": "GSPro Player Information",
    "Player": {"Handed": "RH", "Club": "DR", "DistanceToTarget": 0},
    "Simulator": "Open-Birdie",
}


def _talking_to_open_birdie():
    codec = GSProCodec()
    codec.parse_inbound(json.dumps(OPEN_BIRDIE_DRIVER_GREETING).encode())
    codec.parse_inbound(
        json.dumps({"Code": 200, "Message": "Heartbeat OK", "Simulator": "Open-Birdie"}).encode()
    )
    return codec


def _player_update(codec, player):
    frame = {"Code": 201, "Message": "GSPro Player Information", "Player": player}
    frame["Simulator"] = "Open-Birdie"
    events = codec.parse_inbound(json.dumps(frame).encode())
    (update,) = [e for e in events if isinstance(e, PlayerUpdate)]
    return update


def test_the_games_own_club_pick_does_not_change_the_club():
    update = _player_update(_talking_to_open_birdie(), {"Club": "I5"})

    assert update.club is None
    assert update.ignored_club is ClubType.IRON_5


def test_a_club_the_player_picked_in_the_game_changes_the_club():
    update = _player_update(_talking_to_open_birdie(), {"Club": "I7", "ClubPickedBy": "player"})

    assert update.club is ClubType.IRON_7
    assert update.ignored_club is None


def test_the_pick_marker_is_read_without_regard_to_case_or_spaces():
    update = _player_update(_talking_to_open_birdie(), {"Club": "PW", "ClubPickedBy": " Player "})

    assert update.club is ClubType.PW


def test_any_other_marker_is_not_the_player():
    update = _player_update(_talking_to_open_birdie(), {"Club": "DR", "ClubPickedBy": "auto"})

    assert update.club is None
    assert update.ignored_club is ClubType.DRIVER


def test_the_games_greeting_still_names_no_club():
    codec = GSProCodec()
    events = codec.parse_inbound(json.dumps(OPEN_BIRDIE_DRIVER_GREETING).encode())

    (update,) = [e for e in events if isinstance(e, PlayerUpdate)]
    assert update.club is None and update.ignored_club is None


def test_gspro_still_hands_the_monitor_its_club():
    """GSPro never names itself; its auto club is what its players expect to follow."""
    codec = GSProCodec()
    codec.parse_inbound(json.dumps({"Code": 200, "Message": "ok"}).encode())

    (update,) = codec.parse_inbound(json.dumps({"Code": 201, "Player": {"Club": "I5"}}).encode())

    assert update.club is ClubType.IRON_5
    assert update.ignored_club is None


def test_build_shot_sends_only_measured_club_fields():
    """Unmeasured club fields are left out instead of sent as 0.0 (GSPro shows
    zeros as real readings); an estimated path is dropped too."""
    p = _build(GSProCodec(), _resolved(provenance={"club_path": "estimated"}))
    assert p["ClubData"] == {"Speed": 110.0}
    p = _build(GSProCodec(), _resolved(provenance={"club_path": "measured"}))
    assert p["ClubData"] == {"Speed": 110.0, "Path": 0.5}


def test_build_shot_wire_holds_only_measured_club_fields_compactly():
    """The trimmed ClubData goes out through the one compact serializer (no re-encode)."""
    wire = GSProCodec().build_shot(_resolved(provenance={"club_path": "measured"}))
    assert b'"ClubData":{"Speed":110.0,"Path":0.5},' in wire
    assert b" " not in wire
    wire = GSProCodec().build_shot(
        _resolved(club_speed_mph=None, provenance={"club_path": "estimated"})
    )
    assert b'"ClubData":{"Speed":0.0},' in wire
    assert b'"ContainsClubData":false' in wire


def test_club_data_without_a_club_speed_leaves_the_speed_out():
    """A path or attack angle read without a club speed must not tell GSPro the club
    moved at 0 mph: ContainsClubData is true for that shot, so 0.0 would be shown."""
    path_only = _build(
        GSProCodec(), _resolved(club_speed_mph=None, provenance={"club_path": "measured"})
    )
    assert path_only["ShotDataOptions"]["ContainsClubData"] is True
    assert path_only["ClubData"] == {"Path": 0.5}

    attack_only = _build(
        GSProCodec(),
        _resolved(club_speed_mph=None, attack_angle_deg=-3.04, provenance={"club_path": "estimated"}),
    )
    assert attack_only["ShotDataOptions"]["ContainsClubData"] is True
    assert attack_only["ClubData"] == {"AngleOfAttack": -3.0}


def test_no_club_data_at_all_keeps_the_placeholder_speed_behind_a_false_flag():
    p = _build(GSProCodec(), _resolved(club_speed_mph=None, provenance={"club_path": "estimated"}))
    assert p["ShotDataOptions"]["ContainsClubData"] is False
    assert p["ClubData"] == {"Speed": 0.0}
