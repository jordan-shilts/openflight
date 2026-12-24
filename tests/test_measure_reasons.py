"""Every downgrade says why: unsure, estimated, no shot, and each value left out.

The recorder's scenarios are the ones its own tests already drive (strikes,
ball picks, phantoms, camera timing, club speed); here each is run again and
its record and payload must name the expected reason code. Nothing about the
shot itself may change: those tests still pin the measured values.
"""

import json
import queue
import re
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from openflight import measure_reasons as mr
from openflight.launch_monitor import Shot
from openflight.measured_shot import parse_measured_shot
from openflight.measuring_status import MeasuringStatus, parse_report
from openflight.ops243_club_speed import judge_club_speed
from tests import test_camera_motion_capture_ball_pick as picks
from tests import test_camera_motion_capture_camera_speed as camera_speed
from tests import test_camera_motion_capture_ops243 as ops243
from tests import test_camera_motion_capture_phantoms as phantoms
from tests import test_camera_motion_capture_strikes as strikes
from tests.test_measured_shot_sources import kiosk, rig  # noqa: F401 (fixtures)

UI_I18N = Path(__file__).resolve().parents[1] / "ui" / "src" / "i18n"


def record_of(tmp_path):
    lines = (tmp_path / "radar.jsonl").read_text().splitlines()
    return json.loads(lines[-1])


def by_field(items):
    """``missing`` as {field: code}, each field named once."""
    fields = [item["field"] for item in items or []]
    assert len(fields) == len(set(fields)), fields
    return {item["field"]: item["code"] for item in items or []}


# --- the table -------------------------------------------------------------


def test_every_code_is_snake_case_with_short_and_long_plain_texts():
    for code, (short, detail) in mr.REASONS.items():
        assert mr.CODE_PATTERN.match(code), code
        assert short and short[0].isupper() and len(short.split()) <= 4, code
        assert len(short) <= 26, code
        assert detail and detail[0].isupper(), code
        # plain words: no sensor model names on screen
        for text in (short, detail):
            assert not re.search(r"\b(TI|OPS|OPS243|LCMF|IWR)\b", text), code


def test_every_code_has_both_texts_in_each_locale():
    for locale in ("en", "es", "fr", "pt"):
        source = (UI_I18N / f"{locale}.ts").read_text(encoding="utf-8")
        for code in mr.REASONS:
            assert f"'reason.{code}':" in source, (locale, code)
            assert f"'reasonDetail.{code}':" in source, (locale, code)
    english = (UI_I18N / "en.ts").read_text(encoding="utf-8")

    def quoted(text):
        return f'"{text}"' if "'" in text else f"'{text}'"

    for code, (short, detail) in mr.REASONS.items():
        for key, text in ((f"reason.{code}", short), (f"reasonDetail.{code}", detail)):
            # a long text sits on the line under its key
            assert re.search(rf"'{re.escape(key)}':\s+{re.escape(quoted(text))},", english), key


def test_an_entry_has_the_screens_shape():
    assert mr.entry("club_speed", "club_speed_no_club") == {
        "field": "club_speed",
        "code": "club_speed_no_club",
        "text": "Club not seen",
    }
    with pytest.raises(ValueError):
        mr.entry("club_speed_mph", "club_speed_no_club")


@pytest.mark.parametrize(
    ("reason", "code"),
    [
        ("no OPS capture for this swing", "club_speed_no_recording"),
        ("OPS capture no_ball", "club_speed_no_ball"),
        ("OPS capture wrong_rate: its rate", "club_speed_bad_recording"),
        ("read at a low rate: speeds over 70 mph fold", "club_speed_low_rate"),
        ("no TI ball speed to check the OPS against", "club_speed_unchecked"),
        ("OPS saw no ball", "club_speed_no_ball"),
        (
            "ball speeds disagree: OPS 75.0 vs TI 90.0 mph (more than 4.5)",
            "club_speed_balls_disagree",
        ),
        ("OPS found no club", "club_speed_no_club"),
        ("smash 0.87 outside 1.00-1.60 (club 90.0 mph)", "club_speed_smash"),
        ("club 230.0 mph outside what the kiosk takes", "club_speed_out_of_range"),
        ("OPS243 off: no reply", "club_speed_radar_off"),
        ("OPS dump still in flight (waited too long)", "club_speed_late"),
        ("failed: wedged", "club_speed_check_failed"),
        (None, "not_measured"),
    ],
)
def test_each_club_speed_refusal_has_its_code(reason, code):
    assert mr.club_speed_code(reason) == code


def test_the_club_speed_prefixes_are_the_judges_own_words():
    assert mr.club_speed_code(judge_club_speed(None, 100.0).reason) == "club_speed_no_recording"


# --- unsure and estimated shots, end to end in the recorder ----------------


def test_an_estimate_with_no_club_speed_is_a_typical_one(tmp_path, monkeypatch, capsys):
    strikes.test_a_strike_neither_radar_read_is_posted_as_estimated(tmp_path, monkeypatch, capsys)
    record = record_of(tmp_path)
    assert record["camera_strike"]["code"] == "estimated_typical"
    assert record["status_reason_code"] == "estimated_typical"
    assert record["status_reason"] == mr.detail_text("estimated_typical")
    assert by_field(record["missing"])["ball_speed"] == "estimated_typical"


def test_an_estimate_from_the_swings_club_speed_says_so(tmp_path, monkeypatch):
    strikes.test_the_estimate_rests_on_this_swings_own_club_speed(tmp_path, monkeypatch)
    assert record_of(tmp_path)["status_reason_code"] == "estimated_from_club"


def test_an_estimate_from_recent_shots_says_so(tmp_path, monkeypatch):
    strikes.test_the_estimate_is_this_clubs_last_few_measured_shots(tmp_path, monkeypatch)
    assert record_of(tmp_path)["status_reason_code"] == "estimated_from_history"


def test_an_estimate_the_camera_did_not_follow(tmp_path, monkeypatch):
    strikes.test_an_estimate_the_camera_did_not_follow_is_unsure(tmp_path, monkeypatch)
    record = record_of(tmp_path)
    assert record["unsure_hit"]["code"] == "unsure_estimate_not_followed"
    assert record["status_reason_code"] == "unsure_estimate_not_followed"


def test_an_estimate_the_speed_radar_contradicted(tmp_path, monkeypatch):
    picks.test_an_estimate_far_over_the_ops_ball_goes_up_unsure(tmp_path, monkeypatch)
    assert record_of(tmp_path)["status_reason_code"] == "unsure_estimate_contradicted"


def test_a_doubted_estimate_that_found_a_ti_line_has_no_status_reason(tmp_path, monkeypatch):
    picks.test_a_doubted_estimate_takes_a_physical_ti_line(tmp_path, monkeypatch)
    record = record_of(tmp_path)
    assert "status_reason_code" not in record
    assert "ball_speed" not in by_field(record.get("missing"))


def test_a_hit_no_second_sensor_backed(tmp_path, monkeypatch, capsys):
    strikes.test_a_hit_with_the_speed_radar_off_is_kept_as_unsure(tmp_path, monkeypatch, capsys)
    record = record_of(tmp_path)
    assert record["status_reason_code"] == "unsure_speed_unconfirmed"
    # and its club speed: the speed radar is off
    assert by_field(record["missing"])["club_speed"] == "club_speed_radar_off"


def test_a_shot_with_no_resting_ball_seen(tmp_path, monkeypatch):
    strikes.test_a_change_elsewhere_with_no_resting_ball_needs_both_radars(
        tmp_path, monkeypatch, 103.0, "shot"
    )
    assert record_of(tmp_path)["status_reason_code"] == "unsure_no_resting_ball"


def test_a_shot_the_clip_check_could_not_tell(tmp_path, monkeypatch):
    strikes.test_a_clip_the_camera_could_not_watch_still_keeps_one_radars_ball(
        tmp_path, monkeypatch
    )
    assert record_of(tmp_path)["status_reason_code"] == "unsure_strike_unclear"


def test_a_strike_read_only_at_a_low_rate(tmp_path, monkeypatch):
    strikes.test_a_strike_seen_leaving_with_only_an_unconfirmed_10_ksps_read_is_kept_unsure(
        tmp_path, monkeypatch
    )
    assert record_of(tmp_path)["status_reason_code"] == "unsure_low_rate"


def test_the_kiosk_gets_the_same_reasons_as_the_record(tmp_path, monkeypatch):
    worker, _posted = strikes.worker_for(
        tmp_path, monkeypatch, strikes.FakeSwingOps(strikes.FULL_SWING_NO_SPEED)
    )
    sent = []
    monkeypatch.setattr(ops243.recorder, "post_shot", lambda url, payload: sent.append(payload))
    strikes.camera_follows_the_estimate(worker)

    strikes.measure(worker, monkeypatch)

    record = record_of(tmp_path)
    assert sent[0]["status_reason_code"] == record["status_reason_code"] == "estimated_typical"
    assert sent[0]["missing"] == record["missing"]
    assert isinstance(sent[0]["missing"], list)
    # what was measured is exactly as before
    assert mr.without_reasons(sent[0]) == {
        "ball_speed_mph": round(strikes.TYPICAL_7_IRON, 1),
        "ball_speed_source": "estimated",
    }


def test_a_clean_radar_shot_has_no_status_reason(tmp_path, monkeypatch):
    strikes.test_a_clean_radar_shot_is_untouched(tmp_path, monkeypatch)
    record = record_of(tmp_path)
    assert "status_reason_code" not in record
    assert "status_reason" not in record


# --- swings that gave no shot ----------------------------------------------


def test_a_ball_that_stayed(tmp_path, monkeypatch):
    phantoms.test_a_ball_that_stayed_with_no_speed_radar_ball_is_held_back(tmp_path, monkeypatch)
    assert record_of(tmp_path)["status_reason_code"] == "no_ball_stayed"


def test_a_radar_ball_no_ball_was_seen_leaving_for(tmp_path, monkeypatch, capsys):
    phantoms.test_no_ball_seen_and_a_disagreeing_speed_radar_is_held_back(
        tmp_path, monkeypatch, capsys
    )
    assert record_of(tmp_path)["status_reason_code"] == "no_ball_not_seen_leaving"


def test_a_strike_the_camera_could_not_time(tmp_path, monkeypatch, capsys):
    camera_speed.test_a_strike_the_camera_could_not_time_posts_nothing(
        tmp_path, monkeypatch, capsys
    )
    assert record_of(tmp_path)["status_reason_code"] == "no_ball_not_timed"


def test_a_weak_track_nothing_confirmed(tmp_path, monkeypatch):
    phantoms.test_a_weak_track_the_speed_radar_reads_differently_stays_off(tmp_path, monkeypatch)
    assert record_of(tmp_path)["status_reason_code"] == "no_ball_weak_reading"


def test_no_shot_reasons_from_the_record_alone():
    assert mr.explain_no_shot({}, "shot") is None
    assert mr.explain_no_shot({"error": "short dump"}, "failed") == "failed_capture"
    assert mr.explain_no_shot({"error": "analysis: boom"}, "failed") == "failed_analysis"
    assert mr.explain_no_shot({"camera_strike": {"swing": None}}, "no_ball") == "no_ball_not_timed"
    assert mr.explain_no_shot({}, "no_ball", clip_verdict="stayed") == "no_ball_stayed"
    assert mr.explain_no_shot({"held_back": "x"}, "no_ball") == "no_ball_not_seen_leaving"
    assert mr.explain_no_shot({"ball_found": True}, "no_ball") == "no_ball_weak_reading"
    assert mr.explain_no_shot({"ball_found": False}, "no_ball") == "no_ball_nothing"


# --- values left out -------------------------------------------------------


def test_a_refused_club_speed_says_why(tmp_path, monkeypatch):
    ops243.test_a_refused_club_speed_still_posts_the_shot_and_logs_why(tmp_path, monkeypatch)
    record = record_of(tmp_path)
    expected = mr.club_speed_code(record["ops243"]["reason"])
    assert expected != "not_measured"
    club = [item for item in record["missing"] if item["field"] == "club_speed"]
    assert club == [mr.entry("club_speed", expected)]


def test_no_speed_radar_on_the_rig(tmp_path, monkeypatch):
    ops243.test_without_the_ops_nothing_changes(tmp_path, monkeypatch)
    missing = by_field(record_of(tmp_path)["missing"])
    assert missing["club_speed"] == "club_speed_no_speed_radar"


def camera(**fields):
    base = {"accepted": False, "status": "edge_of_search", "aim_status": "set"}
    base.update(fields)
    return base


@pytest.mark.parametrize(
    ("record", "payload", "code"),
    [
        ({}, {"camera_launch": camera()}, "camera_missed"),
        ({}, {"camera_launch": camera(status="ball_not_seen")}, "camera_no_ball"),
        ({}, {"camera_launch": camera(status="ball_stayed")}, "camera_ball_stayed"),
        ({"camera_launch": "no clip"}, {}, "no_clip"),
        ({"camera_launch": "failed: x"}, {}, "camera_failed"),
        ({"ti_ball_overruled": {}, "ball_found": True}, {}, "wrong_ball"),
        ({"ball_found": True, "lcmf": {}}, {}, "radar_none"),
        ({"ball_found": True, "rig": {"tee_range_m": None}}, {}, "no_ball_distance"),
        ({}, {}, "not_measured"),
    ],
)
def test_both_angles_left_out_are_one_launch_entry(record, payload, code):
    out = mr.explain_shot(record, {"ball_speed_mph": 100.0, "club_speed_mph": 80.0, **payload})
    assert out["missing"] == [mr.entry("launch", code)]


def test_the_vertical_alone_is_launch():
    shot = {"ball_speed_mph": 100.0, "club_speed_mph": 80.0, "launch_angle_horizontal": 2.0}
    out = mr.explain_shot({"camera_launch": "no clip"}, shot)
    assert out["missing"] == [mr.entry("launch", "no_clip")]


def test_the_direction_alone_says_why():
    moved = {"camera_launch": camera(accepted=True, status="ok", aim_status="moved")}
    wild = {"camera_launch": camera(accepted=True, status="ok", hla_deg=52.0)}
    radar_unaimed = {"lcmf": {"horizontal_deg": 4.0}, "ball_found": True}
    for record, payload, code in (
        ({}, moved, "monitor_moved"),
        ({}, wild, "direction_implausible"),
        (radar_unaimed, {}, "straight_not_set"),
        ({"lcmf": {"horizontal_deg": 60.0}}, {}, "direction_implausible"),
        ({}, {"camera_launch": camera()}, "camera_missed"),
    ):
        shot = {"ball_speed_mph": 100.0, "club_speed_mph": 80.0, "launch_angle_vertical": 12.0}
        out = mr.explain_shot(record, {**shot, **payload})
        assert out["missing"] == [mr.entry("direction", code)], code


def test_a_direction_on_a_doubtful_line_is_marked():
    shot = {
        "ball_speed_mph": 100.0,
        "launch_angle_vertical": 12.0,
        "launch_angle_horizontal": 1.5,
        "launch_angle_horizontal_source": "camera",
    }
    for record, cam, code in (
        ({"ball_line_refused": {"level": "tilted", "ball": []}}, camera(), "aim_not_level"),
        ({"ball_line_refused": {"level": None, "ball": ["size"]}}, camera(), "aim_no_ball"),
        ({}, camera(aim_confidence="held"), "aim_held"),
        ({}, camera(aim_status="unset"), "aim_unset"),
    ):
        out = mr.explain_shot(record, {**shot, "camera_launch": cam}, speed_radar=False)
        assert out["doubtful"] == [mr.entry("direction", code)]
    out = mr.explain_shot({}, {**shot, "camera_launch": camera(aim_confidence="high")})
    assert "doubtful" not in out


# --- the kiosk keeps them ---------------------------------------------------


def test_the_kiosk_keeps_known_reasons_and_its_own_texts():
    swing = parse_measured_shot(
        {
            "ball_speed_mph": 101.0,
            "ball_speed_source": "unsure",
            "status_reason_code": "unsure_low_rate",
            "status_reason": "anything a sender says",
            "missing": [
                {"field": "ball_speed", "code": "unsure_low_rate", "text": "x"},
                {"field": "club_speed", "code": "club_speed_low_rate", "text": "x"},
                {"field": "spin", "code": "club_speed_low_rate"},  # not a field
                {"field": "launch", "code": "made_up_code"},
                {"field": "club_speed", "code": "club_speed_no_club"},  # named twice
                "direction",
            ],
            "doubtful": [{"field": "direction", "code": "aim_held"}],
        }
    )
    assert swing.reasons == {
        "status_reason_code": "unsure_low_rate",
        "status_reason": mr.detail_text("unsure_low_rate"),
        "missing": [
            mr.entry("ball_speed", "unsure_low_rate"),
            mr.entry("club_speed", "club_speed_low_rate"),
        ],
        "doubtful": [mr.entry("direction", "aim_held")],
    }


def test_an_old_recorder_still_posts():
    assert parse_measured_shot({"ball_speed_mph": 101.0}).reasons is None


def test_the_kiosk_fills_in_what_an_old_recorder_did_not_say():
    shot = Shot(
        ball_speed_mph=90.0,
        timestamp=datetime(2026, 12, 23),
        ball_speed_source="unsure",
        launch_angle_vertical=14.0,
        launch_angle_vertical_source="estimated",
        carry_spin_adjusted=150.0,
    )
    mr.fill_shot_reasons(shot)
    assert shot.status_reason_code == "unsure_speed_unconfirmed"
    assert shot.missing == [
        mr.entry("ball_speed", "unsure_speed_unconfirmed"),
        mr.entry("club_speed", "not_measured"),
        mr.entry("launch", "not_measured"),
        mr.entry("carry", "carry_estimated_launch"),
    ]
    data = shot.to_dict()
    assert data["status_reason"] == mr.detail_text("unsure_speed_unconfirmed")
    assert data["missing"][1] == {
        "field": "club_speed",
        "code": "not_measured",
        "text": "Not measured",
    }


def test_the_kiosk_keeps_the_recorders_own_reason():
    given = [mr.entry("direction", "monitor_moved")]
    shot = Shot(
        ball_speed_mph=90.0,
        timestamp=datetime(2026, 12, 23),
        club_speed_mph=70.0,
        launch_angle_vertical=14.0,
        launch_angle_vertical_source="camera",
        missing=list(given),
    )
    mr.fill_shot_reasons(shot)
    assert shot.missing == given and shot.status_reason_code is None
    measured = Shot(
        ball_speed_mph=90.0,
        timestamp=datetime(2026, 12, 23),
        club_speed_mph=70.0,
        launch_angle_vertical=14.0,
        launch_angle_vertical_source="camera",
        launch_angle_horizontal=1.0,
    )
    mr.fill_shot_reasons(measured)
    assert measured.missing is None and measured.status_reason is None


def test_a_measured_post_reaches_the_session_log_with_its_reasons(kiosk):
    shot = kiosk.swing(
        {
            "ball_speed_mph": 101.0,
            "ball_speed_source": "unsure",
            "launch_angle_vertical": 14.0,
            "launch_angle_vertical_source": "camera",
            "status_reason_code": "unsure_low_rate",
            "missing": [
                mr.entry("ball_speed", "unsure_low_rate"),
                mr.entry("club_speed", "club_speed_low_rate"),
                mr.entry("direction", "camera_missed"),
            ],
        }
    )
    assert shot.status_reason == mr.detail_text("unsure_low_rate")
    logged = kiosk.logged_shots()[-1]
    assert logged["status_reason"] == mr.detail_text("unsure_low_rate")
    assert logged["missing"] == [
        mr.entry("ball_speed", "unsure_low_rate"),
        mr.entry("club_speed", "club_speed_low_rate"),
        mr.entry("direction", "camera_missed"),
    ]
    # an unsure shot still never reaches the simulator
    assert kiosk.sim_shots == []


def test_an_old_recorders_shot_gets_the_kiosks_own_reasons(kiosk):
    kiosk.swing({"ball_speed_mph": 101.0})
    logged = kiosk.logged_shots()[-1]
    assert logged["status_reason"] is None
    assert by_field(logged["missing"]) == {
        "club_speed": "not_measured",
        "launch": "not_measured",
        "carry": "carry_estimated_launch",
    }


def test_a_no_shot_reason_reaches_the_screen():
    seen = []
    timer = SimpleNamespace(daemon=True, start=lambda: None, cancel=lambda: None)
    status = MeasuringStatus(seen.append, timer_factory=lambda *_a: timer)
    report = parse_report(
        {"state": "ready", "result": "no_ball", "result_reason": "no_ball_stayed"}
    )
    status.report(report.pop("state"), **report)
    assert seen[-1]["result_reason"] == "no_ball_stayed"
    assert seen[-1]["result_reason_text"] == mr.short_text("no_ball_stayed")
    # an unknown code from a newer recorder is dropped, never refused
    assert "result_reason" not in parse_report(
        {"state": "ready", "result": "no_ball", "result_reason": "from_the_future"}
    )
    # and a reason only comes with a result that is no shot
    assert "result_reason" not in parse_report(
        {"state": "ready", "result": "shot", "result_reason": "no_ball_stayed"}
    )


def test_the_recorder_sends_the_reason_with_its_ready_report():
    reporter = ops243.recorder.KioskStatus.__new__(ops243.recorder.KioskStatus)
    reporter._reports = queue.Queue()
    reporter.ready("no_ball", "no_ball_nothing")
    reporter.ready("shot", "no_ball_nothing")
    reporter.ready("no_ball")
    assert reporter._reports.get_nowait() == {
        "state": "ready",
        "result": "no_ball",
        "result_reason": "no_ball_nothing",
    }
    assert reporter._reports.get_nowait() == {"state": "ready", "result": "shot"}
    assert reporter._reports.get_nowait() == {"state": "ready", "result": "no_ball"}


def test_an_unsettled_ball_says_the_radars_disagree():
    record: dict = {}
    pick = picks.BallPick(200.0, "unsure", 200.0, 230.0, 90.0, 200.0 / 90.0, 230.0 / 90.0)
    payload = ops243.recorder.RadarWorker.unsettled_ball(
        SimpleNamespace(camera_followed=lambda *_a, **_k: None),
        SimpleNamespace(sequence=1, trigger_timestamp=0.0),
        {"ball_speed_mph": 230.0, "launch_angle_vertical": 9.0},
        200.0,
        pick,
        record,
    )
    assert record["unsure_hit"]["code"] == "unsure_radars_disagree"
    out = mr.explain_shot(record, payload)
    assert out["status_reason_code"] == "unsure_radars_disagree"
    assert out["missing"][0] == mr.entry("ball_speed", "unsure_radars_disagree")


# --- the reasons on the recorder's Ready ----------------------------------------------


def queued_ready(*args):
    reporter = ops243.recorder.KioskStatus("http://kiosk/api/shots/measured")
    reporter.ready(*args)
    return reporter, reporter._reports.get_nowait()


def test_a_code_goes_out_as_the_code_and_a_miss_keeps_its_own_words_too():
    _, no_ball = queued_ready("no_ball", "no_ball_stayed")
    assert no_ball == {"state": "ready", "result": "no_ball", "result_reason": "no_ball_stayed"}

    _, missed = queued_ready("missed", "the radars were busy")
    assert missed["reason"] == "the radars were busy"
    assert missed["result_reason"] == mr.MISSED_CODE

    _, shot = queued_ready("shot", "no_ball_stayed")
    assert shot == {"state": "ready", "result": "shot"}


def test_a_held_result_keeps_its_own_reasons():
    reporter, held = queued_ready("missed", "the radars were busy")
    _, newer = queued_ready("no_ball", "no_ball_stayed")
    reporter._held = held
    merged = reporter._merge_held(newer)
    assert (merged["result"], merged["reason"], merged["result_reason"]) == (
        "missed",
        "the radars were busy",
        mr.MISSED_CODE,
    )

    # the lesser held result takes nothing of its reasons along
    _, held = queued_ready("no_ball", "no_ball_stayed")
    _, newer = queued_ready("failed", "failed_capture")
    reporter._held = held
    merged = reporter._merge_held(newer)
    assert (merged["result"], merged["result_reason"]) == ("failed", "failed_capture")


def test_the_kiosk_sends_a_misses_code_and_words():
    _, report = queued_ready("missed", "the radars were busy")
    parsed = parse_report(report)
    status = MeasuringStatus(lambda _payload: None)
    try:
        payload = status.report(parsed.pop("state"), **parsed)
    finally:
        status.stop()
    assert payload["reason"] == "the radars were busy"
    assert payload["result_reason"] == mr.MISSED_CODE
    assert payload["result_reason_text"] == mr.short_text(mr.MISSED_CODE)


def test_a_missed_swing_is_logged_with_its_code():
    assert mr.explain_no_shot({"error": "busy"}, "missed") == mr.MISSED_CODE
