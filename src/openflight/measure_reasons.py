"""Why a shot is unsure, estimated or missing, or a swing gave no shot, in plain words.

The measuring path marks shots unsure, swings as no ball, and leaves values
out (club speed, launch angle, direction) for many reasons. The screen should
always be able to say which. This module holds the one table of reason codes
(stable snake_case) with a short text, about four words to sit under a
number, and a longer sentence for later. The screens translate them as
``reason.<code>`` (short) and ``reasonDetail.<code>`` (long) in
``ui/src/i18n``. The reason is worked out from what the swing recorder
already wrote down for the swing: nothing here changes a value or a decision.

Fields on a shot (payload, session log, cloud row ``data``, /api/history):

* ``status_reason``: why the shot is unsure or its ball speed an estimate,
  the long sentence; null on a fully measured shot. ``status_reason_code``
  is its code.
* ``missing``: a list of ``{"field", "code", "text"}``, one per value left
  out or estimated. ``field`` is one of ``ball_speed``, ``club_speed``,
  ``launch`` (the vertical; both angles when both are out), ``direction``
  (the sideways alone) or ``carry``; ``text`` is the short text.
* ``doubtful``: the same shape, for a value shown but to be read with care
  (a direction measured against a carried-over aim line).

A swing that gave no shot says why with ``result_reason`` (and
``result_reason_text``) on the recorder's "ready" report (``measuring_status``)
and ``status_reason_code`` / ``status_reason`` in its radar.jsonl record.
"""

from __future__ import annotations

import re

# code: (short text under the number, longer sentence)
# Why a shot is unsure (kept in the history, never sent to a simulator), why
# its ball speed is an estimate, or why a swing gave no shot.
STATUS_REASONS: dict[str, tuple[str, str]] = {
    "unsure_speed_unconfirmed": (
        "Speed not confirmed",
        "Speed unsure: the camera saw a hit, but no second sensor confirmed the radar's speed",
    ),
    "unsure_estimate_not_followed": (
        "Estimate, ball not tracked",
        "Speed unsure: it is an estimate from the club speed, and the camera did not"
        " follow the ball in flight",
    ),
    "unsure_estimate_contradicted": (
        "Club estimate disagrees",
        "Speed unsure: the speed radar's ball did not match the estimate from the club speed",
    ),
    "unsure_no_resting_ball": (
        "No ball at address",
        "Shot unsure: the camera saw no ball at address, so it could not confirm a strike",
    ),
    "unsure_strike_unclear": (
        "Strike not confirmed",
        "Shot unsure: the camera could not tell whether the ball left; only a radar read it",
    ),
    "unsure_camera_only": (
        "Seen by camera only",
        "Shot unsure: the camera saw the ball leave, but no radar read it",
    ),
    "unsure_ball_covered": (
        "Ball covered, not hit",
        "Shot unsure: a foot or something large covered the ball or pushed it, so the"
        " camera could not confirm a strike",
    ),
    "unsure_low_rate": (
        "Speed radar folded",
        "Speed unsure: the speed radar read this swing at a low rate, and the camera could"
        " not confirm the speed",
    ),
    "unsure_radars_disagree": (
        "Radars disagree",
        "Speed unsure: the two radars read different balls, and neither fits the club speed",
    ),
    "unsure_ball_in_place": (
        "Ball still in place",
        "Shot unsure: a radar read a strike, but the camera saw a ball still in place",
    ),
    "estimated_from_club": (
        "Estimated from club",
        "Ball speed estimated from the club speed: no radar read the ball",
    ),
    "estimated_from_history": (
        "From recent shots",
        "Ball speed estimated from your recent shots with this club: no radar read the ball"
        " or the club",
    ),
    "estimated_typical": (
        "Typical for this club",
        "Ball speed is a typical one for this club: no radar read the ball or the club",
    ),
    "no_ball_stayed": ("Ball didn't move", "No shot: the camera saw the ball still in place"),
    "no_ball_not_seen_leaving": (
        "No ball seen leaving",
        "No shot: a radar read something, but the camera saw no ball leave",
    ),
    "no_ball_not_timed": (
        "Ball not timed",
        "No shot: the camera saw the ball leave, but no radar read it and the camera"
        " could not time it",
    ),
    "no_ball_weak_reading": (
        "Radar reading too weak",
        "No shot: the ball radar's reading was too weak, and nothing else confirmed a strike",
    ),
    "no_ball_nothing": (
        "No ball seen",
        "No shot: no radar read a ball and the camera saw none leave",
    ),
    "failed_capture": (
        "Radar recording failed",
        "Not measured: the ball radar's recording of this swing failed",
    ),
    "failed_analysis": (
        "Radar recording unreadable",
        "Not measured: the ball radar's recording could not be read",
    ),
    "failed_stuck": (
        "Measuring got stuck",
        "Not measured: working out this swing took far too long",
    ),
    "missed_radar_busy": (
        "Radar still reading",
        "Not measured: the ball radar was still reading the last swing, and nothing else"
        " could measure this one",
    ),
}
# A swing made during the last one's readout that nothing else measured.
MISSED_CODE = "missed_radar_busy"

# Why there is no club speed (``ops243_club_speed.judge_club_speed``'s reasons).
CLUB_SPEED_REASONS: dict[str, tuple[str, str]] = {
    "club_speed_no_speed_radar": ("No speed radar", "There is no speed radar on this setup"),
    "club_speed_radar_off": ("Speed radar off", "The speed radar is off or not answering"),
    "club_speed_late": ("Speed radar too late", "The speed radar's reading came too late"),
    "club_speed_no_recording": (
        "Swing not recorded",
        "The speed radar did not record this swing",
    ),
    "club_speed_bad_recording": (
        "Recording unusable",
        "The speed radar's recording of this swing was unusable",
    ),
    "club_speed_no_ball": (
        "Speed radar missed ball",
        "The speed radar did not see the ball, so its club reading could not be checked",
    ),
    "club_speed_low_rate": (
        "Speed radar folded",
        "The speed radar read this swing at a low rate, where fast speeds can't be told apart",
    ),
    "club_speed_unchecked": (
        "Nothing to check against",
        "No radar ball speed to check the club speed against",
    ),
    "club_speed_balls_disagree": (
        "Radars disagree",
        "The two radars read different ball speeds, so the club speed could not be checked",
    ),
    "club_speed_no_club": ("Club not seen", "The speed radar did not find the club"),
    "club_speed_smash": ("Club and ball mismatch", "The club and ball speeds don't fit together"),
    "club_speed_out_of_range": (
        "Reading out of range",
        "The reading was outside what a club can do",
    ),
    "club_speed_check_failed": ("Check failed", "The club speed check failed"),
}

# Why the camera or the ball radar gave no angle: launch and direction alike.
ANGLE_REASONS: dict[str, tuple[str, str]] = {
    "camera_missed": ("Ball not tracked", "The camera could not follow the ball in flight"),
    "camera_no_ball": ("Ball not seen flying", "The camera did not see the ball fly"),
    "camera_ball_stayed": ("Ball didn't move", "The camera saw the ball stay in place"),
    "no_clip": ("No camera clip", "The camera had no clip of this swing"),
    "camera_failed": ("Camera reading failed", "The camera's reading of this swing failed"),
    "wrong_ball": (
        "Radar read wrong object",
        "The ball radar read something other than the ball, so its angles were dropped",
    ),
    "radar_none": ("Radar read no angle", "The ball radar did not read an angle"),
    "no_ball_distance": ("Set ball distance", "Setup has no ball distance yet"),
    "monitor_moved": (
        "Monitor moved, re-aim",
        "The monitor moved; set the straight line again in Setup",
    ),
    "direction_implausible": (
        "Too far off line",
        "The direction read more than 45 degrees off line, too far to trust",
    ),
    "straight_not_set": (
        "Straight line not set",
        "The straight line is not set in Setup yet",
    ),
    "carry_estimated_launch": (
        "From estimated launch",
        "Carry is approximate: the launch angle was estimated",
    ),
    "not_measured": ("Not measured", "Nothing measured it"),
}

# Values shown but to be read with care.
DOUBT_REASONS: dict[str, tuple[str, str]] = {
    "aim_held": (
        "Aim line carried over",
        "Direction may be off: the aim line was carried over, not seen on this swing",
    ),
    "aim_unset": (
        "Straight line not set",
        "Direction is from the monitor's own line: the straight line is not set in Setup",
    ),
    "aim_not_level": (
        "Monitor not level",
        "Direction may be off: the monitor was not level, so this ball could not set the aim line",
    ),
    "aim_no_ball": (
        "Ball not confirmed",
        "Direction may be off: the camera could not confirm the ball at address, so it"
        " could not set the aim line",
    ),
}

# Every code with its texts: the one table the screens translate.
REASONS: dict[str, tuple[str, str]] = {
    **STATUS_REASONS,
    **CLUB_SPEED_REASONS,
    **ANGLE_REASONS,
    **DOUBT_REASONS,
}

# What a ``missing`` / ``doubtful`` entry can name.
FIELDS = ("ball_speed", "club_speed", "launch", "direction", "carry")
# The keys the reasons add to a shot payload.
PAYLOAD_KEYS = ("status_reason_code", "status_reason", "missing", "doubtful")
CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
# The camera fit's own limit for a start line (the recorder's MAX_CAMERA_SIDEWAYS_DEG).
DIRECTION_LIMIT_DEG = 45.0


def short_text(code: str) -> str:
    """The few words that sit under a number."""
    return REASONS[code][0]


def detail_text(code: str) -> str:
    """The longer sentence."""
    return REASONS[code][1]


def entry(field: str, code: str) -> dict:
    """One ``missing`` / ``doubtful`` entry; KeyError for an unknown code."""
    if field not in FIELDS:
        raise ValueError(f"unknown field {field!r}")
    return {"field": field, "code": code, "text": short_text(code)}


def without_reasons(payload: dict) -> dict:
    """``payload`` without the reason fields: what was measured, nothing else."""
    return {key: value for key, value in payload.items() if key not in PAYLOAD_KEYS}


def status_fields(code: str | None) -> dict:
    """The shot's ``status_reason_code`` and ``status_reason``; empty for None."""
    if code is None:
        return {}
    return {"status_reason_code": code, "status_reason": detail_text(code)}


def club_speed_code(verdict_reason: str | None) -> str:
    """The code for a ``ClubSpeedVerdict.reason`` (its text)."""
    text = (verdict_reason or "").strip()
    rules = (
        ("OPS243 off", "club_speed_radar_off"),
        ("OPS dump still in flight", "club_speed_late"),
        ("no OPS capture", "club_speed_no_recording"),
        ("OPS capture no_ball", "club_speed_no_ball"),
        ("OPS saw no ball", "club_speed_no_ball"),
        ("OPS capture", "club_speed_bad_recording"),
        ("read at a low rate", "club_speed_low_rate"),
        ("no TI ball speed", "club_speed_unchecked"),
        ("ball speeds disagree", "club_speed_balls_disagree"),
        ("OPS found no club", "club_speed_no_club"),
        ("smash", "club_speed_smash"),
        ("club ", "club_speed_out_of_range"),
        ("failed", "club_speed_check_failed"),
    )
    for prefix, code in rules:
        if text.startswith(prefix):
            return code
    return "not_measured"


def _camera(record: dict, payload: dict) -> dict | str | None:
    """The swing's camera reading: diagnostics (dict), "no clip", "failed: ..." or None."""
    camera = payload.get("camera_launch")
    if isinstance(camera, dict):
        return camera
    return record.get("camera_launch")


def _camera_cause(camera) -> str | None:
    """Why the camera gave no angle, or None when it fitted the flight (or is absent)."""
    if camera is None:
        return None
    if isinstance(camera, str):
        return "no_clip" if camera == "no clip" else "camera_failed"
    if camera.get("accepted"):
        return None
    status = camera.get("status")
    if status == "ball_not_seen":
        return "camera_no_ball"
    if status == "ball_stayed":
        return "camera_ball_stayed"
    return "camera_missed"


def _radar_cause(record: dict) -> str:
    """Why the ball radar gave no angle on a swing the camera did not cover."""
    if "ti_ball_overruled" in record:
        return "wrong_ball"
    rig = record.get("rig")
    if isinstance(rig, dict) and rig.get("tee_range_m") is None and "lcmf" not in record:
        return "no_ball_distance"
    if record.get("ball_found") is not None or "lcmf" in record:
        return "radar_none"
    return "not_measured"


def _vertical_code(record: dict, payload: dict) -> str:
    camera = _camera(record, payload)
    cause = _camera_cause(camera)
    if cause is not None:
        return cause
    return _radar_cause(record) if camera is None else "not_measured"


def _horizontal_code(record: dict, payload: dict) -> str:
    camera = _camera(record, payload)
    if isinstance(camera, dict):
        if camera.get("aim_status") == "moved":
            return "monitor_moved"
        hla = camera.get("hla_deg")
        if camera.get("accepted") and hla is not None and abs(hla) > DIRECTION_LIMIT_DEG:
            return "direction_implausible"
    cause = _camera_cause(camera)
    if cause is not None:
        return cause
    if camera is None:
        lcmf = record.get("lcmf")
        radar_hla = lcmf.get("horizontal_deg") if isinstance(lcmf, dict) else None
        if radar_hla is not None and "ti_ball_overruled" not in record:
            return (
                "direction_implausible"
                if abs(radar_hla) > DIRECTION_LIMIT_DEG
                else "straight_not_set"
            )
        return _radar_cause(record)
    return "camera_missed"


def _club_speed_record(record: dict) -> dict | None:
    """The OPS verdict the shot's club speed came from: the strike's own check
    when there was one, else the swing's."""
    for key in ("ops243_strike", "ops243"):
        verdict = record.get(key)
        if isinstance(verdict, dict):
            return verdict
    return None


def _status_code(record: dict, payload: dict) -> str | None:
    source = payload.get("ball_speed_source")
    unsure = record.get("unsure_hit")
    strike = record.get("camera_strike")
    strike_code = strike.get("code") if isinstance(strike, dict) else None
    if source == "unsure":
        if isinstance(unsure, dict) and unsure.get("code") in STATUS_REASONS:
            return unsure["code"]
        if strike_code in STATUS_REASONS and strike_code.startswith("unsure_"):
            return strike_code
        return "unsure_speed_unconfirmed"
    if source == "estimated":
        return strike_code if strike_code in STATUS_REASONS else "estimated_typical"
    return None


def _angle_entries(vertical: str | None, horizontal: str | None) -> list[dict]:
    """``launch`` for the vertical (both angles when both are out), ``direction``
    for the sideways alone."""
    if vertical is not None:
        return [entry("launch", vertical)]
    if horizontal is not None:
        return [entry("direction", horizontal)]
    return []


def explain_shot(record: dict, payload: dict, *, speed_radar: bool = True) -> dict:
    """The reason fields for a shot about to be posted (module docstring).

    ``record`` is the swing's radar.jsonl entry as the recorder built it,
    ``payload`` what goes to the kiosk; ``speed_radar`` whether the rig has an
    OPS243 at all. Read only: nothing in either changes.
    """
    status = _status_code(record, payload)
    out = status_fields(status)
    missing: list[dict] = []
    if status is not None:
        missing.append(entry("ball_speed", status))
    if payload.get("club_speed_mph") is None:
        verdict = _club_speed_record(record)
        if not speed_radar:
            code = "club_speed_no_speed_radar"
        elif verdict is None:
            code = "not_measured"
        else:
            code = club_speed_code(verdict.get("reason"))
        missing.append(entry("club_speed", code))
    vertical = (
        _vertical_code(record, payload) if payload.get("launch_angle_vertical") is None else None
    )
    horizontal = (
        _horizontal_code(record, payload)
        if payload.get("launch_angle_horizontal") is None
        else None
    )
    missing += _angle_entries(vertical, horizontal)
    if missing:
        out["missing"] = missing
    doubt = _doubt(record, payload)
    if doubt is not None:
        out["doubtful"] = [entry("direction", doubt)]
    return out


def _doubt(record: dict, payload: dict) -> str | None:
    if payload.get("launch_angle_horizontal") is None:
        return None
    if payload.get("launch_angle_horizontal_source") != "camera":
        return None
    camera = payload.get("camera_launch")
    if not isinstance(camera, dict):
        return None
    refused = record.get("ball_line_refused")
    if isinstance(refused, dict) and refused.get("level"):
        return "aim_not_level"
    if isinstance(refused, dict) and refused.get("ball"):
        return "aim_no_ball"
    if camera.get("aim_confidence") == "held":
        return "aim_held"
    if camera.get("aim_status") == "unset":
        return "aim_unset"
    return None


def explain_no_shot(record: dict, result: str, *, clip_verdict: str | None = None) -> str | None:
    """Why a swing gave no shot (``result`` "no_ball", "failed" or "missed"); None for a shot.

    ``clip_verdict`` is the swing's clip check ("left", "stayed", "unknown").
    """
    if result == "failed":
        error = str(record.get("error") or "")
        if not error and clip_verdict == "left":
            return "no_ball_not_timed"  # a strike seen, its speed not measured
        return "failed_analysis" if error.startswith("analysis") else "failed_capture"
    if result == "missed":
        return MISSED_CODE
    if result != "no_ball":
        return None
    strike = record.get("camera_strike")
    if isinstance(strike, dict) and "ball_speed_mph" not in strike:
        return "no_ball_not_timed"
    camera = record.get("camera_launch")
    status = camera.get("status") if isinstance(camera, dict) else None
    if clip_verdict == "stayed" or status == "ball_stayed":
        return "no_ball_stayed"
    if (
        record.get("camera") == "no ball left"
        or record.get("held_back")
        or record.get("unconfirmed_reading")
    ):
        return "no_ball_not_seen_leaving"
    if record.get("ball_found"):
        return "no_ball_weak_reading"
    return "no_ball_nothing"


def fill_shot_reasons(shot) -> None:
    """Complete a measured shot's reasons once the kiosk has filled its gaps.

    The recorder names why it left a value out; a recorder too old to say,
    or a value the kiosk estimates on its own, still gets a reason, and a
    carry flown off an estimated launch angle says so. Only the reason fields
    change.
    """
    missing = list(shot.missing or [])
    named = {item["field"] for item in missing}
    if shot.status_reason_code is None:
        if shot.ball_speed_source == "unsure":
            shot.status_reason_code = "unsure_speed_unconfirmed"
        elif shot.ball_speed_source == "estimated":
            shot.status_reason_code = "estimated_typical"
        if shot.status_reason_code is not None:
            shot.status_reason = detail_text(shot.status_reason_code)
    if shot.status_reason_code is not None and "ball_speed" not in named:
        missing.insert(0, entry("ball_speed", shot.status_reason_code))
    if shot.club_speed_mph is None and "club_speed" not in named:
        missing.append(entry("club_speed", "not_measured"))
    vertical_estimated = shot.launch_angle_vertical_source == "estimated"
    if "launch" not in named and "direction" not in named:
        missing += _angle_entries(
            "not_measured" if vertical_estimated else None,
            "not_measured" if shot.launch_angle_horizontal is None else None,
        )
    elif "launch" not in named and vertical_estimated:
        # the recorder named the direction alone, yet the vertical is estimated
        missing.append(entry("launch", "not_measured"))
    if vertical_estimated and shot.carry_spin_adjusted and "carry" not in named:
        missing.append(entry("carry", "carry_estimated_launch"))
    shot.missing = missing or None


def _clean_entries(given) -> list[dict]:
    if not isinstance(given, list):
        return []
    kept, seen = [], set()
    for item in given:
        if not isinstance(item, dict):
            continue
        field, code = item.get("field"), item.get("code")
        if field in FIELDS and field not in seen and isinstance(code, str) and code in REASONS:
            kept.append(entry(field, code))
            seen.add(field)
    return kept


def clean_reasons(payload: dict) -> dict:
    """The reason fields of a posted payload, checked against the table.

    The texts always come from this table, never from the sender. An unknown
    code or field is dropped rather than refusing the shot: a recorder newer
    than the kiosk must never cost a real strike.
    """
    out: dict = {}
    code = payload.get("status_reason_code")
    if isinstance(code, str) and code in STATUS_REASONS:
        out.update(status_fields(code))
    for key in ("missing", "doubtful"):
        kept = _clean_entries(payload.get(key))
        if kept:
            out[key] = kept
    return out
