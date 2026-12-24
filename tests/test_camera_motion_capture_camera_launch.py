"""The recorder's camera launch: merging the camera's angles into the kiosk payload."""

from __future__ import annotations

import importlib.util
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from openflight.camera import aim as aim_mod
from openflight.camera.aim import AimReading, CameraAim
from openflight.camera.flight_fit import CameraLaunch

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "hardware-test" / "camera_motion_capture.py"
)
spec = importlib.util.spec_from_file_location("camera_motion_capture_cl", SCRIPT)
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)

RADAR_PAYLOAD = {
    "ball_speed_mph": 120.0,
    "horizontal_phase_rad": -0.71,
    "launch_angle_vertical": 19.5,
    "vertical_single_channel": True,
    "vertical_component_std_deg": 4.1,
    "launch_angle_horizontal": -3.2,
    "horizontal_coherence": 0.85,
}


def radar_launch(horizontal=-3.2):
    return SimpleNamespace(horizontal_deg=horizontal)


def camera(accepted=True, hla_axis=2.5, vla=12.3, status="ok"):
    return CameraLaunch(
        accepted=accepted,
        status=status,
        hla_axis_deg=hla_axis,
        vla_deg=vla,
        impact_ms=1.8,
        hits=11,
        moving_frames=12,
        score=120.0,
    )


AIM_SET = AimReading(status="set", target_yaw_deg=1.0, bump_deg=0.4)
AIM_UNSET = AimReading(status="unset")
AIM_MOVED = AimReading(status="moved", bump_deg=7.0)
AIM_LOST = AimReading(status="scene_lost", target_yaw_deg=1.0, bump_deg=0.4)


def merge(cam, aim, *, payload=None, launch=None, offset=None):
    return recorder.merge_camera_launch(
        dict(RADAR_PAYLOAD if payload is None else payload),
        launch=radar_launch() if launch is None else launch,
        camera=cam,
        aim=aim,
        radar_offset_deg=offset,
    )


def test_camera_replaces_both_angles_when_the_line_is_set():
    out = merge(camera(), AIM_SET)
    assert out["launch_angle_vertical"] == 12.3
    assert out["launch_angle_vertical_source"] == "camera"
    assert out["launch_angle_horizontal"] == pytest.approx(1.5)  # 2.5 axis - 1.0 target
    assert out["launch_angle_horizontal_source"] == "camera"
    assert "vertical_single_channel" not in out
    assert "vertical_component_std_deg" not in out
    assert "horizontal_coherence" not in out
    assert out["horizontal_phase_rad"] == -0.71  # still feeds the kiosk's radar zero
    assert out["radar_launch"] == {
        "vla_deg": 19.5,
        "single_channel": True,
        "component_std_deg": 4.1,
        "hla_deg": -3.2,
        "horizontal_coherence": 0.85,
    }
    diag = out["camera_launch"]
    assert diag["accepted"] is True and diag["status"] == "ok"
    assert diag["hla_deg"] == pytest.approx(1.5)
    assert (
        diag["hla_axis_deg"] == 2.5 and diag["aim_yaw_deg"] == 1.0 and diag["bump_yaw_deg"] == 0.4
    )
    assert diag["aim_status"] == "set" and diag["hits"] == 11 and diag["frames"] == 12


def test_a_hidden_scene_uses_the_last_bump_like_set():
    out = merge(camera(), AIM_LOST)
    assert out["launch_angle_horizontal_source"] == "camera"
    assert out["camera_launch"]["aim_status"] == "scene_lost"


def test_unset_line_sends_the_cameras_own_direction():
    """Garage 2026-11-29: with no straight line set, the radar's own zero (the
    median shot of an older session) read 7.3 deg left of the camera on every
    shot. The camera turns with the monitor, so its axis is the better
    straight until the line is set; the kiosk shows it as unaimed."""
    out = merge(camera(), AIM_UNSET)
    assert out["launch_angle_vertical_source"] == "camera"
    assert out["launch_angle_horizontal"] == 2.5  # the camera's axis, no target yaw
    assert out["launch_angle_horizontal_source"] == "camera"
    assert "horizontal_coherence" not in out
    assert out["radar_launch"]["hla_deg"] == -3.2
    assert out["camera_launch"]["hla_deg"] == pytest.approx(2.5)
    assert out["camera_launch"]["aim_status"] == "unset"


def test_unset_line_carries_the_radar_into_the_cameras_frame_when_the_camera_missed():
    out = merge(camera(accepted=False, status="ball_not_seen"), AIM_UNSET, offset=-7.3)
    assert out["launch_angle_horizontal"] == pytest.approx(4.1)  # -3.2 - (-7.3)
    assert out["launch_angle_horizontal_source"] == "radar"
    assert out["horizontal_coherence"] == 0.85


def test_unset_line_with_nothing_learned_keeps_the_radars_own_sideways():
    out = merge(camera(accepted=False, status="ball_not_seen"), AIM_UNSET)
    assert out["launch_angle_horizontal"] == -3.2
    assert "launch_angle_horizontal_source" not in out


def test_moved_monitor_sends_no_sideways_at_all():
    out = merge(camera(), AIM_MOVED)
    assert "launch_angle_horizontal" not in out
    assert "horizontal_coherence" not in out
    assert out["radar_launch"]["hla_deg"] == -3.2
    assert out["launch_angle_vertical_source"] == "camera"


def test_a_camera_start_line_beyond_the_limit_is_dropped():
    out = merge(camera(hla_axis=50.0), AIM_SET)
    assert "launch_angle_horizontal" not in out
    assert out["camera_launch"]["hla_deg"] == pytest.approx(49.0)


def test_a_shank_is_shown_where_it_went():
    """2026-12-19: three shanks beyond 25 deg went up as dead straight."""
    out = merge(camera(hla_axis=-36.0), AIM_SET)
    assert out["launch_angle_horizontal"] == pytest.approx(-37.0)
    assert out["launch_angle_horizontal_source"] == "camera"


def test_rejected_fit_keeps_the_radar_vertical():
    out = merge(camera(accepted=False, status="ball_not_seen"), AIM_UNSET)
    assert out["launch_angle_vertical"] == 19.5
    assert out["vertical_single_channel"] is True
    assert "launch_angle_vertical_source" not in out
    assert out["camera_launch"]["accepted"] is False
    assert out["camera_launch"]["status"] == "ball_not_seen"
    assert "radar_launch" not in out


def test_rejected_fit_points_the_radar_by_its_learned_offset():
    # radar -3.2 in its own frame, offset +2.0 from the camera axis, target 1.0
    out = merge(camera(accepted=False), AIM_SET, offset=2.0)
    assert out["launch_angle_horizontal"] == pytest.approx(-6.2)
    assert out["launch_angle_horizontal_source"] == "radar"
    assert out["horizontal_coherence"] == 0.85


def test_rejected_fit_without_an_offset_sends_no_sideways_once_the_line_is_set():
    out = merge(camera(accepted=False), AIM_SET)
    assert "launch_angle_horizontal" not in out


def test_pointed_radar_still_obeys_the_radar_limit():
    out = merge(camera(accepted=False), AIM_SET, launch=radar_launch(15.0), offset=-2.0)
    assert "launch_angle_horizontal" not in out  # 15 + 2 - 1 = 16, beyond MAX_SIDEWAYS_DEG


def test_camera_sideways_when_the_radar_had_none():
    payload = {"ball_speed_mph": 98.0}
    out = merge(camera(), AIM_SET, payload=payload, launch=radar_launch(None))
    assert out["launch_angle_vertical_source"] == "camera"
    assert out["launch_angle_horizontal"] == pytest.approx(1.5)
    assert "radar_launch" not in out


def test_radar_reading_that_was_gated_out_still_shows_in_radar_launch():
    payload = {"ball_speed_mph": 98.0}
    out = merge(camera(), AIM_SET, payload=payload, launch=radar_launch(-40.0))
    assert out["radar_launch"] == {"hla_deg": -40.0}


def test_camera_line_describes_each_case():
    assert "from the target line" in recorder.camera_line(merge(camera(), AIM_SET))
    unset = recorder.camera_line(merge(camera(), AIM_UNSET))
    assert "monitor's own line" in unset and "camera_aim.py" in unset
    assert "moved" in recorder.camera_line(merge(camera(), AIM_MOVED))
    assert "not read" in recorder.camera_line(
        merge(camera(accepted=False, status="ball_stayed"), AIM_SET)
    )


# --- the reader, end to end on a synthetic clip ------------------------------


def _write_clip(directory: Path) -> Path:
    from tests.test_camera_flight_fit import SPEED_MPS, make_clip  # noqa: PLC0415

    frames, stamps, trig = make_clip(4.0, 15.0)
    directory.mkdir(parents=True)
    np.savez(
        directory / "frames.npz",
        frames=frames,
        sensor_timestamp_ns=stamps,
        pre_trigger_count=trig + 1,
    )
    (directory / "metadata.json").write_text(json.dumps({"trigger_timestamp": 100.0}))
    return directory, SPEED_MPS


def reader_args(tmp_path, **overrides):
    args = recorder.parse_args(["--iwr6843", "--camera-aim", str(tmp_path / "aim.json")])
    for key, value in overrides.items():
        setattr(args, key, value)
    return args


def test_reader_fits_the_swing_clip_and_learns_the_radar_offset(tmp_path):
    clip, speed_mps = _write_clip(tmp_path / "clip")
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=clip, ball_xy=(380.0, 232.0))
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(None, 1.0, "clubs")
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), sizes, aim=aim)
    measurement = SimpleNamespace(
        ball_speed_corrected_mph=speed_mps / 0.44704, ball_speed_mph=speed_mps / 0.44704
    )
    record: dict = {}
    out = reader.apply(
        SimpleNamespace(trigger_timestamp=100.2, sequence=7),
        measurement,
        radar_launch(-1.0),
        dict(RADAR_PAYLOAD),
        {"tee_range_m": 1.549, "horizontal_phase_reference_rad": -0.8},
        record,
    )
    assert out["launch_angle_vertical"] == pytest.approx(15.0, abs=0.4)
    assert out["launch_angle_horizontal"] == pytest.approx(3.0, abs=0.3)  # 4 axis - 1 target
    assert record["camera_launch"]["accepted"] is True
    assert aim.radar_pairs == [pytest.approx(-5.0, abs=0.3)]
    assert aim.radar_zero == -0.8
    assert json.loads((tmp_path / "aim.json").read_text())["radar_pairs"]


def test_reader_without_a_clip_leaves_the_payload_alone(tmp_path):
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), recorder.BallSizes())
    record: dict = {}
    out = reader.apply(
        SimpleNamespace(trigger_timestamp=5.0, sequence=1),
        None,
        None,
        dict(RADAR_PAYLOAD),
        None,
        record,
    )
    assert out == RADAR_PAYLOAD
    assert record["camera_launch"] == "no clip"


def test_reader_failure_never_costs_the_shot(tmp_path, capsys):
    sizes = recorder.BallSizes()
    sizes.add(5.0, 15.0, clip_path=tmp_path / "missing", ball_xy=None)
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), sizes)
    record: dict = {}
    measurement = SimpleNamespace(ball_speed_corrected_mph=100.0, ball_speed_mph=100.0)
    out = reader.apply(
        SimpleNamespace(trigger_timestamp=5.0, sequence=2),
        measurement,
        None,
        dict(RADAR_PAYLOAD),
        None,
        record,
    )
    assert out == RADAR_PAYLOAD
    assert record["camera_launch"].startswith("failed")
    assert "launch fit failed" in capsys.readouterr().out


def test_geometry_follows_the_kiosk_distance_then_the_flag(tmp_path):
    reader = recorder.CameraLaunchReader(
        reader_args(tmp_path, tee_m=1.7, camera_height_above_ball_m=0.09), recorder.BallSizes()
    )
    assert reader.geometry({"tee_range_m": 1.6}).ball_distance_m == 1.6
    assert reader.geometry(None).ball_distance_m == 1.7
    assert reader.geometry(None).height_above_ball_m == 0.09


def test_flags():
    args = recorder.parse_args(["--iwr6843"])
    assert args.no_camera_launch is False
    assert args.camera_height_above_ball_m == 0.08
    with pytest.raises(SystemExit):
        recorder.parse_args(["--camera-focal-px", "0"])


def test_ball_sizes_keep_the_clip_and_answer_by_time(tmp_path):
    sizes = recorder.BallSizes()
    sizes.add(10.0, None, clip_path=tmp_path / "a")
    sizes.add(20.0, 14.0, clip_path=tmp_path / "b", ball_xy=(1.0, 2.0))
    assert sizes.clip_near(19.9).clip_path == tmp_path / "b"
    assert sizes.clip_near(19.9).ball_xy == (1.0, 2.0)
    assert sizes.left_near(10.2) is False
    assert sizes.left_near(20.1) is True
    assert sizes.near(20.1) == 14.0
    assert sizes.clip_near(40.0) is None
    assert sizes.left_near(40.0) is None


def test_club_path_is_logged_only_never_posted(tmp_path, monkeypatch):
    clip, speed_mps = _write_clip(tmp_path / "clip2")
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=clip, ball_xy=(380.0, 232.0))
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), sizes)
    calls = []

    def fake_estimate(*args, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            status="ok",
            path_deg=2.0,
            attack_angle_deg=-4.0,
            confidence="low",
            raw_confidence="high",
            n_pre=3,
            n_post=6,
            rms_px=1.1,
            elapsed_ms=52.0,
        )

    monkeypatch.setattr(recorder, "estimate_club_delivery", fake_estimate)
    measurement = SimpleNamespace(
        ball_speed_corrected_mph=speed_mps / 0.44704, ball_speed_mph=speed_mps / 0.44704
    )
    record: dict = {}
    payload = reader.apply(
        SimpleNamespace(trigger_timestamp=100.0, sequence=4),
        measurement,
        None,
        dict(RADAR_PAYLOAD),
        None,
        record,
    )
    assert not any(key.startswith("club_") for key in payload)
    assert calls == []  # nothing before the shot is posted
    reader.log_club(SimpleNamespace(sequence=4), record)
    assert record["camera_club"]["path_axis_deg"] == 2.0
    assert record["camera_club"]["confidence"] == "low"
    assert calls and calls[0]["ball_hla_deg"] == pytest.approx(4.0, abs=0.3)
    reader.log_club(SimpleNamespace(sequence=4), record := {})
    assert "camera_club" not in record  # once per swing


def _apply_once(reader, speed_mps, record):
    measurement = SimpleNamespace(
        ball_speed_corrected_mph=speed_mps / 0.44704, ball_speed_mph=speed_mps / 0.44704
    )
    return reader.apply(
        SimpleNamespace(trigger_timestamp=100.0, sequence=9),
        measurement,
        radar_launch(-1.0),
        dict(RADAR_PAYLOAD),
        {"tee_range_m": 1.549, "horizontal_phase_reference_rad": -0.8},
        record,
    )


def test_reader_uses_the_clip_prepared_while_the_radar_read_out(tmp_path, monkeypatch):
    clip, speed_mps = _write_clip(tmp_path / "clip4")
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=clip, ball_xy=(380.0, 232.0))
    plain_record: dict = {}
    plain = recorder.CameraLaunchReader(
        reader_args(tmp_path, camera_aim=tmp_path / "aim_a.json"), sizes
    )
    plain_out = _apply_once(plain, speed_mps, plain_record)

    ahead = recorder.CameraLaunchReader(
        reader_args(tmp_path, camera_aim=tmp_path / "aim_b.json"), sizes
    )
    ahead.prepare(clip, (380.0, 232.0))
    ahead._prepared[clip].result(timeout=30)  # the camera loop got there first
    loads = []
    monkeypatch.setattr(recorder, "load_clip", lambda path: loads.append(path))
    ahead_record: dict = {}
    ahead_out = _apply_once(ahead, speed_mps, ahead_record)

    assert loads == []  # the clip was not read again on the radar side
    assert ahead_out == plain_out
    assert ahead_record["camera_launch"] == plain_record["camera_launch"]
    assert ahead_record["camera_launch"]["accepted"] is True
    assert clip not in ahead._prepared  # used once, then let go


def test_reader_redoes_a_preparation_that_failed(tmp_path, monkeypatch, capsys):
    clip, speed_mps = _write_clip(tmp_path / "clip5")
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=clip, ball_xy=(380.0, 232.0))
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), sizes)
    real_load = recorder.load_clip
    calls = []

    def flaky_load(path):
        calls.append(path)
        if len(calls) == 1:
            raise OSError("disk busy")
        return real_load(path)

    monkeypatch.setattr(recorder, "load_clip", flaky_load)
    reader.prepare(clip, (380.0, 232.0))
    with pytest.raises(OSError):
        reader._prepared[clip].result(timeout=30)
    record: dict = {}
    _apply_once(reader, speed_mps, record)
    assert record["camera_launch"]["accepted"] is True
    assert len(calls) == 2
    assert "redoing it" in capsys.readouterr().out


def test_reader_keeps_only_the_newest_prepared_clips(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder.CameraLaunchReader, "_prepare_clip", lambda self, path, xy: path)
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), recorder.BallSizes())
    paths = [tmp_path / f"clip{i}" for i in range(recorder.PREPARED_KEEP + 2)]
    for path in paths:
        reader.prepare(path, None)
    assert list(reader._prepared) == paths[-recorder.PREPARED_KEEP :]


def test_club_log_can_be_turned_off_and_failures_stay_in_the_record(tmp_path, monkeypatch):
    clip, speed_mps = _write_clip(tmp_path / "clip3")
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=clip, ball_xy=(380.0, 232.0))
    measurement = SimpleNamespace(
        ball_speed_corrected_mph=speed_mps / 0.44704, ball_speed_mph=speed_mps / 0.44704
    )
    capture = SimpleNamespace(trigger_timestamp=100.0, sequence=5)

    off = recorder.CameraLaunchReader(reader_args(tmp_path, no_camera_club_log=True), sizes)
    off.apply(capture, measurement, None, dict(RADAR_PAYLOAD), None, {})
    record: dict = {}
    off.log_club(capture, record)
    assert "camera_club" not in record

    def boom(*_args, **_kwargs):
        raise RuntimeError("bad clip")

    monkeypatch.setattr(recorder, "estimate_club_delivery", boom)
    on = recorder.CameraLaunchReader(reader_args(tmp_path), sizes)
    on.apply(capture, measurement, None, dict(RADAR_PAYLOAD), None, {})
    on.log_club(capture, record)
    assert record["camera_club"] == "failed: bad clip"


def test_an_accepted_camera_angle_redoes_the_radars_speed_correction(tmp_path):
    """Garage 2026-12-12 17:10:26: a punch's speed was corrected for the radar's
    37.5 deg tee fit (104.2 -> 111.2 mph); the camera's angle sets it instead."""
    clip, speed_mps = _write_clip(tmp_path / "clip")
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=clip, ball_xy=(380.0, 232.0))
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(None, 1.0, "clubs")
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), sizes, aim=aim)
    radial = speed_mps / 0.44704
    asked = []

    def corrected_speed_at(angle_deg):
        asked.append(angle_deg)
        return radial * 1.001

    measurement = SimpleNamespace(
        ball_speed_corrected_mph=radial * 1.07,
        ball_speed_mph=radial,
        corrected_speed_at=corrected_speed_at,
    )
    payload = dict(RADAR_PAYLOAD, ball_speed_mph=round(radial * 1.07, 1))
    record: dict = {}
    out = reader.apply(
        SimpleNamespace(trigger_timestamp=100.2, sequence=7),
        measurement,
        radar_launch(-1.0),
        payload,
        {"tee_range_m": 1.549, "horizontal_phase_reference_rad": -0.8},
        record,
    )

    assert asked == [pytest.approx(out["launch_angle_vertical"])]
    assert out["ball_speed_mph"] == pytest.approx(round(radial * 1.001, 1))
    assert record["ball_speed_radar_angle_mph"] == pytest.approx(round(radial * 1.07, 1))


def _ball_line_shot(tmp_path):
    clip, speed_mps = _write_clip(tmp_path / "clip")
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=clip, ball_xy=(380.0, 232.0))
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(None, 1.0, "clubs")
    aim.set_ball_line(True)
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), sizes, aim=aim)
    measurement = SimpleNamespace(
        ball_speed_corrected_mph=speed_mps / 0.44704, ball_speed_mph=speed_mps / 0.44704
    )
    record: dict = {}
    out = reader.apply(
        SimpleNamespace(trigger_timestamp=100.2, sequence=7),
        measurement,
        radar_launch(-1.0),
        dict(RADAR_PAYLOAD),
        {"tee_range_m": 1.549, "horizontal_phase_reference_rad": -0.8},
        record,
        case_pitch_deg=0.0,  # standing level (setup_checks)
        case_roll_deg=0.0,
    )
    return out, record


def test_a_ball_off_the_cameras_line_leaves_the_set_line_in_charge(tmp_path):
    out, record = _ball_line_shot(tmp_path)  # the synthetic ball sits ~6.4 deg right
    assert record["ball_bearing_deg"] == pytest.approx(6.4, abs=0.3)
    assert record["camera_launch"]["aim_source"] != "ball_line"
    axis = record["camera_launch"]["hla_axis_deg"]
    assert out["launch_angle_horizontal"] == pytest.approx(axis - 1.0, abs=0.02)


def test_behind_the_ball_the_ball_sets_straight(tmp_path, monkeypatch):
    monkeypatch.setattr(aim_mod, "BALL_LINE_MAX_DEG", 10.0)  # call the synthetic ball "behind"
    out, record = _ball_line_shot(tmp_path)
    assert record["camera_launch"]["aim_source"] == "ball_line"
    axis = record["camera_launch"]["hla_axis_deg"]
    assert out["launch_angle_horizontal"] == pytest.approx(
        axis - record["ball_bearing_deg"], abs=0.02
    )


# --- the last accepted swing's resting ball (previous_ball) -------------------


def _apply(reader, speed_mps, timestamp=100.2):
    measurement = SimpleNamespace(
        ball_speed_corrected_mph=speed_mps / 0.44704, ball_speed_mph=speed_mps / 0.44704
    )
    record: dict = {}
    reader.apply(
        SimpleNamespace(trigger_timestamp=timestamp, sequence=7),
        measurement,
        radar_launch(-1.0),
        dict(RADAR_PAYLOAD),
        {"tee_range_m": 1.549},
        record,
    )
    return record


def test_an_accepted_fit_keeps_its_resting_ball_for_the_next_clip(tmp_path, monkeypatch):
    clip, speed_mps = _write_clip(tmp_path / "clip")
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=clip, ball_xy=None)
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), sizes)
    assert reader.previous_ball is None

    record = _apply(reader, speed_mps)

    assert record["camera_launch"]["accepted"] is True
    ball = reader._prepared_clip(sizes.clip_near(100.0)).ball  # pylint: disable=protected-access
    assert reader.previous_ball == pytest.approx((ball.u, ball.v))

    seen = []
    real = recorder.prepare_launch
    monkeypatch.setattr(
        recorder,
        "prepare_launch",
        lambda *a, **k: seen.append(k.get("previous_ball")) or real(*a, **k),
    )
    reader.prepare(clip, None)
    reader._prepared[Path(clip)].result(timeout=10)  # pylint: disable=protected-access
    assert seen == [reader.previous_ball]


def test_a_fit_that_was_not_accepted_leaves_the_last_ball_alone(tmp_path, monkeypatch):
    clip, speed_mps = _write_clip(tmp_path / "clip")
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=clip, ball_xy=None)
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), sizes)
    reader.previous_ball = (301.0, 233.0)
    monkeypatch.setattr(
        recorder, "finish_launch", lambda *_a, **_k: camera(accepted=False, status="ball_stayed")
    )

    record = _apply(reader, speed_mps)

    assert record["camera_launch"]["accepted"] is False
    assert reader.previous_ball == (301.0, 233.0)


def test_the_clip_check_uses_the_last_ball_and_hints_the_fit(tmp_path, monkeypatch):
    from openflight.camera.ball_size import BallSize  # noqa: PLC0415
    from openflight.camera.strike_check import StrikeCheck  # noqa: PLC0415

    asked = []
    spot = BallSize(x=300.0, y=234.0, diameter_px=12.4, contrast=200.0, found_by="resting_ball")
    found = BallSize(x=300.0, y=264.0, diameter_px=9.4, contrast=23.0, found_by="loose")

    def fake_check(path, previous=None):
        asked.append(previous)
        return StrikeCheck(spot, found, None, True, "the resting ball left")

    monkeypatch.setattr(recorder, "check_strike_in_clip", fake_check)
    sizes = recorder.BallSizes()
    reader = SimpleNamespace(previous_ball=(298.0, 233.0), prepared=[])
    reader.prepare = lambda path, xy, departure=None: reader.prepared.append(xy)

    recorder.check_saved_clip(tmp_path, 50.0, sizes, reader)

    assert asked == [(298.0, 233.0)]
    assert reader.prepared == [(300.0, 234.0)]  # the ball's spot, not the reflection
    clip = sizes.clip_near(50.0)
    assert clip.diameter_px == 12.4
    assert clip.check["rest_left"] is True


def test_the_clip_check_tells_the_fit_where_the_ball_left(tmp_path, monkeypatch):
    """A slow swing's early trigger (stress test): the fit is searched
    around the frame the ball's spot emptied in, not the trigger's."""
    from openflight.camera.ball_size import BallSize  # noqa: PLC0415
    from openflight.camera.strike_check import SpotDeparture, StrikeCheck  # noqa: PLC0415

    spot = BallSize(x=300.0, y=234.0, diameter_px=12.4, contrast=200.0, found_by="resting_ball")
    rest = SpotDeparture(300, 234, 160.0, 44, 2, -0.05, 0.0, 12.4)
    monkeypatch.setattr(
        recorder,
        "check_strike_in_clip",
        lambda path, previous=None: StrikeCheck(spot, None, rest, True, "the resting ball left"),
    )
    reader = SimpleNamespace(previous_ball=None, prepared=[])
    reader.prepare = lambda path, xy, departure=None: reader.prepared.append(departure)

    recorder.check_saved_clip(tmp_path, 50.0, recorder.BallSizes(), reader)

    assert reader.prepared == [43]  # gone at 44, 2 frames to go: leaving from 43
    assert recorder.clip_departure(None) is None
    assert recorder.clip_departure({"left": False, "spot": {"gone_at": 40}}) is None


def test_a_vetoed_clip_tells_the_radar_worker_no_ball_left(tmp_path, monkeypatch):
    from openflight.camera.ball_size import BallSize  # noqa: PLC0415
    from openflight.camera.strike_check import StrikeCheck  # noqa: PLC0415

    legs = BallSize(x=70.0, y=110.0, diameter_px=7.3, contrast=21.6, found_by="candidates")
    monkeypatch.setattr(
        recorder,
        "check_strike_in_clip",
        lambda path, previous=None: StrikeCheck(
            None, legs, None, False, "the resting ball stayed", verdict="stayed"
        ),
    )
    sizes = recorder.BallSizes()

    recorder.check_saved_clip(tmp_path, 60.0, sizes, None)

    assert sizes.left_near(60.0) is False


def test_a_clip_that_could_not_tell_gives_the_radar_worker_no_word(tmp_path, monkeypatch):
    """No resting ball seen (or one whose spot went dark some other way): the
    clip check is "unknown", which is no "no ball left"."""
    from openflight.camera.ball_size import BallSize  # noqa: PLC0415
    from openflight.camera.strike_check import StrikeCheck  # noqa: PLC0415

    legs = BallSize(x=70.0, y=110.0, diameter_px=7.3, contrast=21.6, found_by="candidates")
    monkeypatch.setattr(
        recorder,
        "check_strike_in_clip",
        lambda path, previous=None: StrikeCheck(
            None, legs, None, False, "can't tell", verdict="unknown"
        ),
    )
    sizes = recorder.BallSizes()

    recorder.check_saved_clip(tmp_path, 60.0, sizes, None)

    assert sizes.left_near(60.0) is None
    assert recorder.clip_verdict(sizes.clip_near(60.0).check) == "unknown"
    assert recorder.clip_verdict({"left": True}) == "left"
    assert recorder.clip_verdict({"left": False, "watched": True}) == "unknown"
    assert recorder.clip_verdict(None) is None


def test_a_corrupt_clip_is_checked_as_unknown_and_stops_nothing(tmp_path):
    """Review: a clip damaged on the SD card raised BadZipFile in the clip check
    and the contact sheet, which nothing caught, so the camera loop could stop."""
    (tmp_path / "frames.npz").write_bytes(b"PK\x03\x04 damaged" * 64)
    sizes = recorder.BallSizes()

    check = recorder.check_saved_clip(tmp_path, 70.0, sizes, None)

    assert check.verdict == "unknown"
    assert sizes.left_near(70.0) is None
    assert recorder.save_contact_sheet(tmp_path, None) is None


def test_a_clip_from_another_swing_is_never_paired(tmp_path, capsys):
    """2026-12-19: a trigger the TI did not take left a clip, and from swing 43 on the
    clip numbers ran one ahead of the radar's. Clip and capture share the trigger
    time, so only that pairs them; a clip 0.6 s off belongs to another swing."""
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=tmp_path / "camera_x_044")
    assert sizes.clip_near(100.0001).clip_path.name == "camera_x_044"
    assert sizes.clip_near(100.6) is None
    assert "not paired" in capsys.readouterr().out


# --- the ball followed spot by spot, only for what nothing else read --------------


def _unread_shot(tmp_path, monkeypatch, payload, *, launch=None, source=None):
    """A swing whose flight fit saw no ball, while the spots read 9.2 up, 3.5 right."""
    clip, speed_mps = _write_clip(tmp_path / "clip")
    sizes = recorder.BallSizes()
    sizes.add(100.0, 15.0, clip_path=clip, ball_xy=(380.0, 232.0))
    aim = CameraAim.load(tmp_path / "aim.json")
    aim.set_straight(None, 1.0, "clubs")
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), sizes, aim=aim)
    unread = camera(accepted=False, status="ball_not_seen")
    monkeypatch.setattr(recorder, "finish_launch", lambda *_args: unread)
    asked = []

    def spots(*_args):
        asked.append(True)
        return replace(camera(hla_axis=3.5, vla=9.2), method="spots")

    monkeypatch.setattr(recorder, "follow_unread_launch", spots)
    mph = speed_mps / 0.44704
    measurement = SimpleNamespace(
        ball_speed_corrected_mph=mph,
        ball_speed_mph=mph,
        corrected_speed_at=lambda _angle: pytest.fail("the speed is not the spots' to change"),
    )
    capture, record = SimpleNamespace(trigger_timestamp=100.2, sequence=7), {}
    out = reader.apply(
        capture,
        measurement,
        launch or SimpleNamespace(horizontal_deg=None),
        dict(payload, ball_speed_mph=round(mph, 1)),
        {"tee_range_m": 1.549},
        record,
    )
    assert record["camera_launch"]["status"] == "ball_not_seen"  # until it is posted
    if source is not None:
        out["ball_speed_source"] = source
    out = reader.fill_unread(capture, out, record)
    assert record["camera_launch"] == out["camera_launch"]
    return out, asked, reader, round(mph, 1)


def test_spots_fill_a_launch_no_sensor_read(tmp_path, monkeypatch):
    out, _asked, reader, mph = _unread_shot(tmp_path, monkeypatch, {})
    assert out["ball_speed_mph"] == mph
    assert (out["launch_angle_vertical"], out["launch_angle_vertical_source"]) == (9.2, "camera")
    assert (out["launch_angle_horizontal"], out["launch_angle_horizontal_source"]) == (
        2.5,  # 3.5 on the camera's axis, the target 1.0
        "camera",
    )
    assert out["camera_launch"]["accepted"] and out["camera_launch"]["method"] == "spots"
    assert reader.aim.radar_pairs == []
    assert reader.previous_ball is None


def test_spots_leave_the_radars_angles_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(CameraAim, "radar_offset_deg", lambda *_args: 0.0)
    out, asked, _reader, _mph = _unread_shot(
        tmp_path, monkeypatch, RADAR_PAYLOAD, launch=radar_launch()
    )
    assert not asked
    assert out["launch_angle_vertical"] == 19.5
    assert out["launch_angle_horizontal"] == pytest.approx(-4.2)
    assert out["camera_launch"]["status"] == "ball_not_seen"


def test_spots_fill_only_the_angle_that_is_missing():
    payload = {"ball_speed_mph": 120.0, "launch_angle_vertical": 19.5}
    out = recorder.fill_missing_launch(payload, camera(vla=9.2), AIM_SET)
    assert out["launch_angle_vertical"] == 19.5
    assert "launch_angle_vertical_source" not in out
    assert out["launch_angle_horizontal"] == 1.5


def test_a_moved_monitor_gets_no_sideways_from_the_spots():
    payload = {"ball_speed_mph": 120.0}
    assert recorder.launch_is_missing(payload, AIM_MOVED)
    out = recorder.fill_missing_launch(payload, camera(vla=9.2), AIM_MOVED)
    assert out["launch_angle_vertical"] == 9.2
    assert "launch_angle_horizontal" not in out
    assert not recorder.launch_is_missing(out, AIM_MOVED)


@pytest.mark.parametrize("source", ["unsure", "estimated", "camera"])
def test_spots_say_nothing_of_a_shot_no_radar_confirmed(tmp_path, monkeypatch, source):
    """2026-12-11 #15 and #26: no strike in the clip, but something moved like a ball."""
    out, asked, _reader, _mph = _unread_shot(tmp_path, monkeypatch, {}, source=source)
    assert not asked
    assert "launch_angle_vertical" not in out and "launch_angle_horizontal" not in out


def test_a_failure_in_the_spots_never_costs_the_shot(tmp_path, monkeypatch, capsys):
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), recorder.BallSizes())
    capture = SimpleNamespace(trigger_timestamp=100.2, sequence=7)
    payload = {"ball_speed_mph": 120.0}

    def broken(*_args):
        raise RuntimeError("spots broke")

    monkeypatch.setattr(recorder, "follow_unread_launch", broken)
    reader._unread = (100.2, None, None, AIM_UNSET)
    assert reader.fill_unread(capture, payload, {}) is payload
    assert "spots broke" in capsys.readouterr().out


def test_spots_of_another_swing_are_never_used(tmp_path, monkeypatch):
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), recorder.BallSizes())
    monkeypatch.setattr(recorder, "follow_unread_launch", lambda *_args: pytest.fail("not asked"))
    reader._unread = (90.0, None, None, AIM_UNSET)
    payload = {"ball_speed_mph": 120.0}
    capture = SimpleNamespace(trigger_timestamp=100.2, sequence=7)
    assert reader.fill_unread(capture, payload, {}) is payload


@pytest.mark.parametrize(
    "radar, used",
    [
        ({"launch_angle_vertical": 12.0}, True),
        ({"launch_angle_vertical": 19.5}, False),
        ({"launch_angle_horizontal": 4.0, "launch_angle_horizontal_source": "radar"}, True),
        ({"launch_angle_horizontal": -9.0, "launch_angle_horizontal_source": "radar"}, False),
        # on the radar's own zero, not the camera's frame: nothing to compare
        ({"launch_angle_horizontal": -9.0}, True),
    ],
)
def test_spots_far_from_the_angle_the_radar_read_fill_nothing(tmp_path, monkeypatch, radar, used):
    """The spots read 9.2 up and 2.5 right of the target line."""
    reader = recorder.CameraLaunchReader(reader_args(tmp_path), recorder.BallSizes())
    found = replace(camera(hla_axis=3.5, vla=9.2), method="spots")
    monkeypatch.setattr(recorder, "follow_unread_launch", lambda *_args: found)
    reader._unread = (100.2, None, None, AIM_SET)
    payload, record = {"ball_speed_mph": 120.0, **radar}, {}
    capture = SimpleNamespace(trigger_timestamp=100.2, sequence=7)
    out = reader.fill_unread(capture, payload, record)
    assert (out is not payload) == used
    assert out.items() >= payload.items()
    assert record["camera_spots"]["used"] == used
    assert record["camera_spots"]["elapsed_s"] >= 0
    assert ("camera_launch" in record) == used
