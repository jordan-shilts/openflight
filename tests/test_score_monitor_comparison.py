"""Pairing and scoring OpenFlight against another launch monitor's export."""

from __future__ import annotations

import csv
import json
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO_ROOT / "scripts" / "analysis"))

import compare_trackman as ct  # noqa: E402  pylint: disable=wrong-import-position
import reference_export as rx  # noqa: E402  pylint: disable=wrong-import-position
import score_monitor_comparison as smc  # noqa: E402  pylint: disable=wrong-import-position

SESSION_LOG = _REPO_ROOT / "session_logs" / "session_20260506_152406_range.jsonl"
TRACKMAN_CSV = _REPO_ROOT / "session_logs" / "OpenFlight-Test.Normalized.csv"

START = datetime(2026, 1, 1, 10, 0, 0)
# Uneven, as real swings are: an even rhythm fits a shifted clock just as well.
GAPS_S = (0, 41, 63, 42, 26, 95, 23, 84, 45, 134, 33, 52)
SPEEDS = (118.0, 121.0, 109.0, 117.0, 119.5, 116.0, 122.0, 114.0, 118.5, 120.0, 113.0, 117.5)
METRIC = {metric.key: metric for metric in smc.METRICS}


def times(count=len(GAPS_S), ahead_s=0.0):
    moment = START + timedelta(seconds=ahead_s)
    found = []
    for gap in GAPS_S[:count]:
        moment += timedelta(seconds=gap)
        found.append(moment)
    return found


def swing(speed, number=1, club="7-iron", when=None, estimated=(), **values):
    shot = ct.Shot("of", number, when, club, ball_speed_mph=speed)
    known = {} if speed is None else {"ball_speed": speed}
    return rx.MonitorShot(shot, {**known, **values}, set(estimated))


def swings(speeds=SPEEDS, clocks=None, **kwargs):
    clocks = clocks or [None] * len(speeds)
    return [swing(s, i + 1, when=t, **kwargs) for i, (s, t) in enumerate(zip(speeds, clocks))]


def numbers(pairing):
    return [
        (p.of.shot.shot_number if p.of else None, p.ref.shot.shot_number if p.ref else None)
        for p in pairing.pairs
    ]


def write_log(path, shots):
    lines = [json.dumps({"ts": t.isoformat(), "type": "shot_detected", **s}) for t, s in shots]
    path.write_text("\n".join([json.dumps({"type": "session_start"}), *lines]), encoding="utf-8")
    return path


def write_csv(path, text):
    path.write_text(text, encoding="utf-8")
    return path


class TestClubName:
    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("7 Iron", "7-iron"),
            ("7Iron", "7-iron"),
            ("Iron 7", "7-iron"),
            ("Driver", "driver"),
            ("52 Wedge", "gw"),
            ("56°", "sw"),
            ("60 deg", "lw"),
            ("46 wedge", "pw"),
            ("SandWedge", "sw"),
            ("Approach Wedge", "gw"),
            ("gw", "gw"),
            ("", ""),
            (None, ""),
            ("Mystery", "mystery"),
        ],
    )
    def test_names_from_other_monitors(self, raw, expected):
        assert rx.club_name(raw) == expected

    def test_rename_wins(self):
        assert rx.club_name("52 Wedge", {"52 wedge": "pw"}) == "pw"


class TestParsing:
    @pytest.mark.parametrize(
        "cell, expected",
        [
            ("3.2 L", -3.2),
            ("L3.2", -3.2),
            ("3.2R", 3.2),
            ("3.2° L", -3.2),
            ("Left 1", -1.0),
            ("-2.5", -2.5),
            ("\u22122.5", -2.5),
            ("1.5°", 1.5),
            ("", None),
            ("--", None),
        ],
    )
    def test_sideways(self, cell, expected):
        assert rx.parse_cell(cell, rx.SIDEWAYS) == (expected, None)

    @pytest.mark.parametrize("cell, expected", [("3.2 D", -3.2), ("Up 2", 2.0), ("-1", -1.0)])
    def test_up_and_down(self, cell, expected):
        assert rx.parse_cell(cell, rx.UP_DOWN)[0] == expected

    @pytest.mark.parametrize(
        "cell, comma, expected",
        [
            ("5,491.6", False, 5491.6),
            ("5,491", False, 5491.0),
            ("5\u202f491", False, 5491.0),
            ("5'491", False, 5491.0),
            ("5.491,6", True, 5491.6),
            ("5.491", True, 5491.0),
            ("101,5", True, 101.5),
            (".5", False, 0.5),
        ],
    )
    def test_separators(self, cell, comma, expected):
        assert rx.parse_cell(cell, decimal_comma=comma)[0] == expected

    @pytest.mark.parametrize(
        "cell, expected",
        [("118 mph", "mph"), ("53.6 m/s", "m/s"), ("150yds", "yd"), ("9 rpm", None)],
    )
    def test_unit_in_the_cell(self, cell, expected):
        assert rx.parse_cell(cell)[1] == expected

    @pytest.mark.parametrize(
        "cell, signs",
        [("straight", rx.SIDEWAYS), ("3.2 D", rx.SIDEWAYS), ("3 L", None), ("101,5", None)],
    )
    def test_refuses_what_it_does_not_understand(self, cell, signs):
        with pytest.raises(ValueError):
            rx.parse_cell(cell, signs)


class TestLoadReference:
    def test_preamble_units_row_and_summary_rows(self, tmp_path):
        path = write_csv(
            tmp_path / "a.csv",
            "Session,Morning\n\n"
            "Shot,Club,Ball Speed,Carry,Launch Direction\n"
            ",,[km/h],[m],[deg]\n"
            "1,7 Iron,160.9344,100,2.0 L\n"
            "2,7 Iron,193.1213,110,1.0 R\n"
            "Average,,177,105,0.5 L\n",
        )
        log = rx.load_reference(path)
        assert [shot.shot.shot_number for shot in log.shots] == [1, 2]
        assert log.shots[0].values["ball_speed"] == pytest.approx(100.0)
        assert log.shots[0].values["carry"] == pytest.approx(109.3613)
        assert [shot.values["launch_h"] for shot in log.shots] == [-2.0, 1.0]
        assert log.notes == ["1 summary row(s), such as averages, were not counted as shots."]

    @pytest.mark.parametrize(
        "label",
        ["Session Average", "Min", "Max", "St Dev", "Std. Dev.", "7 Iron Average", "7 Iron Max"]
        + ["Driver Min", "Driver Max", "Avg.", "SD", "Total", "Overall Minimum"]
        + ["StdDev", "Std_Dev", "Variance", "Spread", "Consistency", "7 Iron StdDev", "CV"]
        + ["Average of 7 Iron", "Average (10 shots)", "Standard Deviation", "Morgan Average"],
    )
    @pytest.mark.parametrize("place", ["shot", "club"])
    def test_summary_rows_are_not_shots(self, tmp_path, label, place):
        cells = f"{label}," if place == "shot" else f",{label}"
        path = write_csv(
            tmp_path / "a.csv", f"Shot,Club,Ball Speed (mph)\n1,7 Iron,118\n{cells},118\n"
        )
        assert len(rx.load_reference(path).shots) == 1

    @pytest.mark.parametrize("player, club", [("Max", "7 Iron"), ("Morgan", "Driver Max")])
    def test_names_that_sound_like_summaries_are_still_shots(self, tmp_path, player, club):
        path = write_csv(
            tmp_path / "a.csv", f"Player,Shot,Club,Ball Speed (mph)\n{player},1,{club},118\n"
        )
        assert len(rx.load_reference(path).shots) == 1

    @pytest.mark.parametrize("session", ["Consistency drill", "Average day", "Above average"])
    def test_a_session_name_never_drops_real_shots(self, tmp_path, session):
        path = write_csv(
            tmp_path / "a.csv",
            f"Session,Shot,Club,Ball Speed (mph)\n{session},1,7 Iron,118\n{session},2,PW,99\n",
        )
        assert len(rx.load_reference(path).shots) == 2

    def test_average_row_with_a_shot_count_is_not_a_shot(self, tmp_path):
        path = write_csv(
            tmp_path / "a.csv", "Shot,Club,Ball Speed (mph)\n1,PW,99\n10,7 Iron Average,118\n"
        )
        assert len(rx.load_reference(path).shots) == 1

    def test_unit_written_in_the_cell_wins(self, tmp_path):
        path = write_csv(
            tmp_path / "a.csv", "Ball Speed,Carry,Attack Angle\n53.6 m/s,150 yd,3.2 D\n"
        )
        log = rx.load_reference(path)
        assert log.shots[0].values["ball_speed"] == pytest.approx(119.9, abs=0.01)
        assert log.shots[0].values["attack_angle"] == -3.2
        assert not log.notes

    def test_wrong_kind_of_unit_is_not_read(self, tmp_path):
        path = write_csv(tmp_path / "a.csv", "Ball Speed (mph),Carry\n118,150 mph\n")
        log = rx.load_reference(path)
        assert "carry" not in log.shots[0].values
        assert any("Carry" in note for note in log.notes)

    @pytest.mark.parametrize("club_speed, kept", [("0", False), ("", False), ("85", True)])
    def test_zero_club_data_counts_only_when_the_club_was_seen(self, tmp_path, club_speed, kept):
        path = write_csv(
            tmp_path / "a.csv",
            "Ball Speed (mph),Club Speed (mph),Club Path,Attack Angle,Spin Rate,Spin Axis\n"
            f"118,{club_speed},0,0,0,0\n",
        )
        values = rx.load_reference(path).shots[0].values
        assert (values.get("club_path") == 0.0, values.get("attack_angle") == 0.0) == (kept, kept)
        assert "spin_axis" not in values

    def test_zero_path_is_kept_when_the_export_has_no_club_speed(self, tmp_path):
        path = write_csv(
            tmp_path / "a.csv", "Ball Speed (mph),Club Path,Attack Angle\n118,0.0,-3\n118,0,0\n"
        )
        read, unread = (shot.values for shot in rx.load_reference(path).shots)
        assert (read["club_path"], read["attack_angle"]) == (0.0, -3.0)
        assert not {"club_path", "attack_angle"} & set(unread)

    @pytest.mark.parametrize("cell", ["120.512", "120,512"])
    def test_a_ball_speed_is_never_in_the_thousands(self, tmp_path, cell):
        path = write_csv(tmp_path / "a.csv", f"Club;Ball Speed (mph)\nPW;{cell}\n")
        assert rx.load_reference(path).shots[0].values["ball_speed"] == 120.512

    @pytest.mark.parametrize(
        "encoding", ["utf-16", "utf-16-le", "utf-16-be", "cp1252", "utf-8-sig"]
    )
    def test_encodings(self, tmp_path, encoding):
        path = tmp_path / "a.csv"
        path.write_bytes("Ball Speed (mph),Launch Direction\n118,2.0° L\n".encode(encoding))
        assert rx.load_reference(path).shots[0].values["launch_h"] == -2.0

    def test_back_and_side_spin_become_total_and_axis(self, tmp_path):
        path = write_csv(
            tmp_path / "a.csv", "Ball Speed (mph),Back Spin,Side Spin\n100,3000,400 L\n"
        )
        values = rx.load_reference(path).shots[0].values
        assert values["spin"] == pytest.approx(3026.5, abs=0.1)
        assert values["spin_axis"] == pytest.approx(-7.6, abs=0.01)

    def test_semicolons_mean_decimal_commas(self, tmp_path):
        path = write_csv(tmp_path / "a.csv", "Club;Ball Speed (mph);Spin Rate\nPW;101,5;8421,9\n")
        values = rx.load_reference(path).shots[0].values
        assert (values["ball_speed"], values["spin"]) == (101.5, 8421.9)

    def test_semicolons_with_decimal_points(self, tmp_path):
        path = write_csv(
            tmp_path / "a.csv", "Ball Speed (mph);Spin Rate\n101.456;8,421\n99.5;8,300\n"
        )
        assert rx.load_reference(path).shots[0].values == {"ball_speed": 101.456, "spin": 8421.0}

    def test_european_thousands(self, tmp_path):
        path = write_csv(tmp_path / "a.csv", 'Ball Speed (mph),Spin Rate\n"101,5","8.421"\n')
        assert rx.load_reference(path).shots[0].values == {"ball_speed": 101.5, "spin": 8421.0}

    def test_zero_is_no_reading_but_a_straight_shot_is(self, tmp_path):
        path = write_csv(
            tmp_path / "a.csv", "Ball Speed (mph),Club Speed (mph),Spin Rate,Azimuth\n100,0,0,0\n"
        )
        assert rx.load_reference(path).shots[0].values == {"ball_speed": 100.0, "launch_h": 0.0}

    def test_guessed_spin_is_not_the_truth(self, tmp_path):
        path = write_csv(
            tmp_path / "a.csv",
            "Ball Speed (mph),Spin Rate,Spin Rate Type\n150,2500,Estimated\n150,2600,Measured\n",
        )
        log = rx.load_reference(path)
        assert [shot.shot.spin_rpm for shot in log.shots] == [None, 2600.0]
        assert any("estimated spin on 1" in note for note in log.notes)

    def test_says_what_it_could_not_read_or_assumed(self, tmp_path):
        path = write_csv(tmp_path / "a.csv", "Ball Speed,Launch Angle\n100,soon\n")
        log = rx.load_reference(path)
        assert "launch_v" not in log.shots[0].values
        assert any("Launch Angle" in note for note in log.notes)
        assert any("mph was assumed" in note for note in log.notes)

    def test_flip_direction_turns_every_sideways_value(self, tmp_path):
        path = write_csv(
            tmp_path / "a.csv",
            "Ball Speed (mph),Launch Direction,Spin Axis,Club Path,Launch Angle\n100,2,3,4,20\n",
        )
        values = rx.load_reference(path, flip_direction=True).shots[0].values
        assert (values["launch_h"], values["spin_axis"], values["club_path"]) == (-2, -3, -4)
        assert values["launch_v"] == 20

    def test_named_column(self, tmp_path):
        path = write_csv(tmp_path / "a.csv", "Ball Speed (mph),Spin XYZ\n100,7000\n")
        log = rx.load_reference(path, columns={"spin": "Spin XYZ"})
        assert log.shots[0].values["spin"] == 7000
        with pytest.raises(ValueError, match="No column called"):
            rx.load_reference(path, columns={"spin": "Nope"})

    def test_no_ball_speed_column_is_an_error(self, tmp_path):
        with pytest.raises(ValueError, match="No ball speed column"):
            rx.load_reference(write_csv(tmp_path / "a.csv", "Club,Carry\n7i,150\n"))

    @pytest.mark.parametrize(
        "text, options",
        [
            ("Shot,Ball Speed (mph)\n2,120\n1,100\n", {}),
            ("Date,Ball Speed (mph)\n2026-01-01 10:01:00,120\n2026-01-01 10:00:00,100\n", {}),
            ("Club,Ball Speed (mph)\nPW,120\nPW,100\n", {"newest_first": True}),
        ],
        ids=["shot-number", "time", "told"],
    )
    def test_newest_first_exports_are_turned_around(self, tmp_path, text, options):
        log = rx.load_reference(write_csv(tmp_path / "a.csv", text), **options)
        assert [shot.values["ball_speed"] for shot in log.shots] == [100, 120]

    def speeds(self, tmp_path, stamps, header="Date"):
        """The speeds in the order read, from rows numbered down the file, and the notes."""
        rows = [f'"{stamp}",{100 + i}' for i, stamp in enumerate(stamps)]
        path = write_csv(tmp_path / "a.csv", "\n".join([f"{header},Ball Speed (mph)", *rows]))
        log = rx.load_reference(path)
        return [shot.values["ball_speed"] - 100 for shot in log.shots], log

    def test_minute_only_times_listed_newest_first(self, tmp_path):
        stamps = ["2026-01-01 10:02", "2026-01-01 10:01", "2026-01-01 10:01", "2026-01-01 10:00"]
        order, log = self.speeds(tmp_path, stamps)
        assert order == [3, 2, 1, 0]
        assert any("only to the minute" in note for note in log.notes)
        assert all(shot.shot.timestamp is None for shot in log.shots)

    @pytest.mark.parametrize("newest_first", [False, True])
    def test_session_across_midnight(self, tmp_path, newest_first):
        stamps = ["23:58:10", "23:59:20", "00:00:15", "00:01:40"]
        wanted = [0, 1, 2, 3]
        if newest_first:
            stamps, wanted = stamps[::-1], wanted[::-1]
        order, log = self.speeds(tmp_path, stamps, "Time")
        assert order == wanted
        times_read = [shot.shot.timestamp for shot in log.shots]
        assert (times_read[-1] - times_read[0]).total_seconds() == 210

    @pytest.mark.parametrize("newest_first", [False, True])
    @pytest.mark.parametrize("day", ["", "12/23/2026 "])
    @pytest.mark.parametrize(
        "clocks",
        [
            ["12:57:10", "12:58:20", "1:02:15", "1:03:40"],
            ["11:58:10", "12:05:20", "12:59:30", "1:02:15"],
        ],
    )
    def test_twelve_hour_clock_without_am_or_pm(self, tmp_path, clocks, day, newest_first):
        stamps, wanted = [day + clock for clock in clocks], [0, 1, 2, 3]
        if newest_first:
            stamps, wanted = stamps[::-1], wanted[::-1]
        order, log = self.speeds(tmp_path, stamps, "Time")
        assert order == wanted
        assert log.shots[-1].shot.timestamp - log.shots[0].shot.timestamp < timedelta(hours=2)
        assert not log.notes

    def test_a_long_morning_is_left_as_written(self, tmp_path):
        order, log = self.speeds(tmp_path, ["2:00:10", "2:01:20", "9:30:15"], "Time")
        assert order == [0, 1, 2]
        gap = log.shots[2].shot.timestamp - log.shots[0].shot.timestamp
        assert gap == timedelta(hours=7, minutes=30, seconds=5)

    @pytest.mark.parametrize(
        "newer, older",
        [
            ("23.12.2026 19:05:01", "23.12.2026 19:04:01"),
            ("Dec 23, 2026 7:05:01 PM", "Dec 23, 2026 7:04:01 PM"),
            ("23/12/2026 19:05:01", "23/12/2026 19:04:01"),
            ("12/23/26, 1:00:01 PM", "12/23/26, 12:59:01 PM"),
            ("2026-12-23T19:05:01Z", "2026-12-23T19:04:01Z"),
            ("13/12/2026 00:01:01", "12/12/2026 23:59:01"),
        ],
    )
    def test_date_formats(self, tmp_path, newer, older):
        order, log = self.speeds(tmp_path, [newer, older])
        assert order == [1, 0]
        assert log.shots[1].shot.timestamp - log.shots[0].shot.timestamp <= timedelta(minutes=2)
        assert not log.notes

    def test_unread_times_are_reported(self, tmp_path):
        order, log = self.speeds(tmp_path, ["10:00:99", "10:01:99"], "Time")
        assert order == [0, 1]
        assert any("could not be read on 2 of 2" in note for note in log.notes)
        assert any("--newest-first" in note for note in log.notes)

    def test_shot_numbers_that_restart_with_each_club(self, tmp_path):
        path = write_csv(
            tmp_path / "a.csv", "Shot,Ball Speed (mph)\n3,105\n2,104\n1,103\n2,102\n1,101\n"
        )
        speeds = [shot.values["ball_speed"] for shot in rx.load_reference(path).shots]
        assert speeds == [101, 102, 103, 104, 105]

    def test_separate_date_and_time_columns(self, tmp_path):
        path = write_csv(
            tmp_path / "a.csv", "Date,Time,Ball Speed (mph)\n01/02/2026,3:04:05 PM,100\n"
        )
        stamp = rx.load_reference(path).shots[0].shot.timestamp
        assert stamp == datetime(2026, 1, 2, 15, 4, 5)


class TestOpenflightShot:
    def shot(self, tmp_path, **data):
        entry = {"shot_number": 1, "club": "7-iron", "ball_speed_mph": 118.0, **data}
        shots = smc.load_openflight([write_log(tmp_path / "s.jsonl", [(START, entry)])])
        return shots[0] if shots else None

    def test_neutral_direction_is_no_direction(self, tmp_path):
        shot = self.shot(
            tmp_path, launch_angle_horizontal=0.0, launch_angle_horizontal_source="estimated"
        )
        assert "launch_h" not in shot.values

    def test_measured_straight_is_kept(self, tmp_path):
        shot = self.shot(
            tmp_path, launch_angle_horizontal=0.0, launch_angle_horizontal_source="camera"
        )
        assert shot.values["launch_h"] == 0.0
        assert "launch_h" not in shot.estimated

    def test_calculated_spin_and_table_launch_are_estimates(self, tmp_path):
        shot = self.shot(
            tmp_path,
            spin_rpm=6000,
            spin_source="calculated",
            launch_angle_vertical=17.0,
            launch_angle_vertical_source="estimated",
        )
        assert {"spin", "launch_v"} <= shot.estimated

    @pytest.mark.parametrize("source", ["unsure", "estimated"])
    def test_speed_nothing_confirmed_does_not_steer_pairing(self, tmp_path, source):
        shot = self.shot(tmp_path, ball_speed_source=source)
        assert shot.ball_speed is None
        assert shot.values["ball_speed"] == 118.0

    def test_test_button_shots_are_left_out(self, tmp_path):
        assert self.shot(tmp_path, angle_source="mock") is None

    @pytest.mark.parametrize("tier, estimated", [("low", True), ("medium", False), ("high", False)])
    def test_low_confidence_club_delivery_is_not_a_measurement(self, tmp_path, tier, estimated):
        shot = self.shot(
            tmp_path,
            experimental_fused_club_path_deg=2.0,
            experimental_fused_club_path_confidence=tier,
            experimental_fused_attack_angle_deg=-3.0,
            experimental_fused_attack_angle_confidence=tier,
        )
        assert (shot.values["club_path"], shot.values["attack_angle"]) == (2.0, -3.0)
        assert ({"club_path", "attack_angle"} <= shot.estimated) is estimated


class TestPairing:
    def test_a_missed_shot_does_not_shift_the_rest(self):
        mine, theirs = swings(), swings([s + 1 for s in SPEEDS])
        del mine[4]
        pairing = smc.pair_swings(mine, theirs)
        assert pairing.clock_offset is None
        assert [p.ref.shot.shot_number for p in pairing.missed] == [5]
        assert all(a == b for a, b in numbers(pairing) if a is not None)

    def test_clocks_hours_apart_find_the_missed_shot_at_equal_speeds(self):
        """Order alone cannot tell which of several equal shots is missing."""
        same = [118.0] * len(GAPS_S)
        mine = swings(same, times())
        theirs = swings(same, times(ahead_s=12776))
        del mine[6]
        pairing = smc.pair_swings(mine, theirs)
        assert pairing.clock_offset.total_seconds() == pytest.approx(12776)
        assert [p.ref.shot.shot_number for p in pairing.missed] == [7]
        assert not pairing.extra

    def test_miss_beside_an_extra_is_not_paired_when_clocks_agree(self):
        mine, theirs = swings(clocks=times()), swings(clocks=times())
        del mine[3], theirs[4]
        pairing = smc.pair_swings(mine, theirs)
        assert (None, 4) in numbers(pairing) and (5, None) in numbers(pairing)

    def test_quick_balls_pair_with_the_nearer_time(self):
        """Balls 12 s apart with equal speeds: the clocks allow a neighbour, but not as well."""
        same, clocks = [118.0] * 13, [*times(), times()[-1] + timedelta(seconds=12)]
        mine, theirs = swings(same, clocks), swings(same, clocks)
        mine[11].shot.timestamp += timedelta(seconds=3)
        del mine[12]
        pairing = smc.pair_swings(mine, theirs)
        assert [p.ref.shot.shot_number for p in pairing.missed] == [13]

    @pytest.mark.parametrize("seed", range(20))
    def test_quick_balls_matched_to_a_neighbour_are_always_doubted(self, seed):
        """12-20 s apart, both monitors missing some: a neighbour also fits within 10 s."""
        rng = random.Random(seed)
        clock, mine, theirs = datetime(2026, 1, 1, 10, 0), [], []
        for ball in range(20):
            clock += timedelta(seconds=rng.uniform(12, 20))
            for side, ahead in ((mine, 0), (theirs, 10800)):
                if rng.random() > 0.12:
                    seen = clock + timedelta(seconds=ahead + rng.gauss(0, 0.5))
                    side.append(swing(118.0 + rng.gauss(0, 2), ball, when=seen))
        pairing = smc.pair_swings(mine, theirs)
        same = [p.of.shot.shot_number == p.ref.shot.shot_number for p in pairing.both]
        assert all(right or p.doubt for right, p in zip(same, pairing.both))
        assert all(same) or pairing.clock_offset is None

    def test_times_that_settle_nothing_leave_every_pair_in_doubt(self):
        """An even rhythm, and one ball missed by each: no difference stands out."""
        clocks = [datetime(2026, 1, 1, 10, 0) + timedelta(seconds=15 * i) for i in range(12)]
        mine = swings([118.0] * 11, clocks[1:])
        theirs = swings([118.0] * 11, clocks[:-1])
        pairing = smc.pair_swings(mine, theirs)
        assert pairing.clock_offset is None
        assert pairing.both and all(p.doubt for p in pairing.both)

    def test_times_that_barely_fit_are_doubted(self):
        mine, theirs = swings(clocks=times()), swings(clocks=times())
        mine[5].shot.timestamp += timedelta(seconds=8)
        pairing = smc.pair_swings(mine, theirs)
        assert [bool(p.doubt) for p in pairing.pairs] == [i == 5 for i in range(12)]
        assert [p.match_quality for p in smc.shared_pairs(pairing)].count("unsure_pair") == 1
        assert "1 pair(s) may still be two different swings" in smc.build_report(pairing)

    def test_by_order_a_missing_shot_puts_its_club_in_doubt(self):
        mine = [swing(s, i, club=c) for i, (s, c) in enumerate([(100, "pw"), (150, "driver")])]
        theirs = [
            swing(s, i, club=c)
            for i, (s, c) in enumerate([(100, "pw"), (100, "pw"), (150, "driver")])
        ]
        quality = [p.match_quality for p in smc.shared_pairs(smc.pair_swings(mine, theirs))]
        assert sorted(quality) == ["unmatched_trackman", "unsure_pair", "unsure_pair"]

    def test_a_ball_missed_by_each_monitor_is_never_hidden_as_certain(self):
        """Without times the lists line up perfectly, one ball apart."""
        mine, theirs = swings([118.0] * 10), swings([118.0] * 10)
        del mine[2], theirs[7]
        pairing = smc.pair_swings(mine, theirs)
        assert not pairing.missed and not pairing.extra
        assert {p.match_quality for p in smc.shared_pairs(pairing)} == {"unsure_pair"}
        report = smc.build_report(pairing)
        assert "caught at most 9 of the 9 shots" in report
        assert "misses may be hidden" in report

    def test_three_agreeing_times_are_not_enough(self):
        assert smc.find_clock_offset(swings(clocks=times())[:3], swings(clocks=times())[:3]) is None
        assert smc.find_clock_offset(swings(clocks=times())[:4], swings(clocks=times())[:4]) == 0

    def test_even_rhythm_without_distinct_speeds_does_not_trust_the_clocks(self):
        clocks = [START + timedelta(seconds=30 * i) for i in range(8)]
        assert (
            smc.find_clock_offset(swings([118.0] * 8, clocks), swings([118.0] * 8, clocks)) is None
        )

    def test_unrelated_clocks_are_not_trusted(self):
        backwards = list(reversed(GAPS_S))
        clocks = [START + timedelta(seconds=sum(backwards[: i + 1]) * 3) for i in range(12)]
        assert smc.find_clock_offset(swings(clocks=times()), swings(clocks=clocks)) is None

    def test_a_badly_read_shot_stays_paired_and_counts(self):
        mine, theirs = swings(), swings()
        mine[5] = swing(40.0, 6)
        pairing = smc.pair_swings(mine, theirs)
        assert len(pairing.both) == len(SPEEDS)
        result = smc.score(pairing.both, METRIC["ball_speed"])
        assert result.worst == pytest.approx(-76.0)
        assert result.count == len(SPEEDS)

    def test_clubs_keep_the_order_straight(self):
        speeds, clubs = [100.0] * 4, ["pw", "pw", "gw", "gw"]
        theirs = [swing(s, i + 1, club=c) for i, (s, c) in enumerate(zip(speeds, clubs))]
        mine = [theirs[0], theirs[2], theirs[3]]
        assert [p.club for p in smc.pair_swings(mine, theirs).missed] == ["pw"]

    def test_wrong_club_on_one_screen_still_pairs(self):
        pairing = smc.pair_swings([swing(100.0, club="pw")], [swing(100.0, club="gw")])
        assert len(pairing.both) == 1
        assert pairing.both[0].clubs_differ and pairing.both[0].club == "pw"

    def test_reference_without_clubs_takes_openflights(self):
        pairing = smc.pair_swings([swing(100.0, club="pw")], [swing(100.0, club="")])
        assert pairing.pairs[0].club == "pw" and not pairing.pairs[0].clubs_differ


class TestScore:
    def pairs(self, mine, theirs, key="launch_h", estimated=()):
        return [
            smc.ScoredPair(
                swing(100.0, **({} if a is None else {key: a})),
                swing(100.0, estimated=estimated, **{key: b}),
            )
            for a, b in zip(mine, theirs)
        ]

    def test_constant_offset_is_separated_from_scatter(self):
        result = smc.score(self.pairs([3.0, 4.0, 5.5], [1.0, 2.0, 3.0]), METRIC["launch_h"])
        assert (result.bias, result.typical, result.scatter) == (2.0, 2.0, 0.0)
        assert (result.worst, result.within) == (2.5, 0)

    def test_missing_reading_shows_in_the_count(self):
        result = smc.score(self.pairs([1.0, None], [1.0, 1.0]), METRIC["launch_h"])
        assert (result.count, result.possible) == (1, 2)

    def test_spin_is_a_percentage(self):
        result = smc.score(self.pairs([6600], [6000], "spin"), METRIC["spin"])
        assert result.bias == pytest.approx(10.0)

    def test_reference_that_only_calculates_cannot_judge(self):
        assert (
            smc.score(self.pairs([1.0], [1.0], estimated={"launch_h"}), METRIC["launch_h"]) is None
        )

    def test_estimates_are_scored_apart(self):
        pair = smc.ScoredPair(swing(100.0, spin=6000, estimated={"spin"}), swing(100.0, spin=6000))
        assert smc.score([pair], METRIC["spin"]) is None
        assert smc.score([pair], METRIC["spin"], estimates=True).count == 1

    def test_reversed_direction_is_noticed(self):
        left = [-3.0, -1.0, 0.5, 2.0, 4.0]
        assert smc.direction_looks_reversed(self.pairs(left, [-x for x in left]))
        assert not smc.direction_looks_reversed(self.pairs(left, left))


class TestRecorder:
    def folder(self, tmp_path, posted):
        """Recorder files whose dump numbers trail the swing numbers by one."""
        radar, dumps = [], []
        for index, (moment, shot) in enumerate(zip(times(), posted)):
            trigger = 1_800_000_000 + (moment - START).total_seconds()
            kiosk = None if shot is None else f"on screen as shot {shot}"
            radar.append({"sequence": index + 2, "trigger_timestamp": trigger, "kiosk": kiosk})
            dumps.append({"shot_number": index + 1, "trigger_timestamp": trigger + 0.1})
        for name, rows in (("radar", radar), ("ops243", dumps)):
            text = "\n".join(json.dumps(row) for row in rows) + '\n{"cut sho'
            (tmp_path / f"{name}.jsonl").write_text(text, encoding="utf-8")
        return tmp_path

    def pairing(self):
        clocks = [moment + timedelta(seconds=4) for moment in times()]
        mine = swings(clocks=clocks)
        theirs = swings(clocks=times(ahead_s=900))
        for shot in theirs:
            shot.shot.spin_rpm = 6000.0 + shot.shot.shot_number
        del mine[4]
        for number, shot in enumerate(mine, 1):
            shot.shot.shot_number = number
        return smc.pair_swings(mine, theirs)

    def test_missed_shot_is_found_in_the_recording(self, tmp_path):
        posted = [1, 2, 3, 4, None, 5, 6, 7, 8, 9, 10, 11]
        pairing = self.pairing()
        found = smc.match_recorder(pairing, smc.load_recorder(self.folder(tmp_path, posted)))
        assert [found[i].sequence for i in range(12)] == list(range(2, 14))
        truth = smc.spin_truth_pairs(pairing, found)
        assert [(p.of.shot_number, p.tm.spin_rpm) for p in truth] == [
            (n, 6000.0 + n) for n in range(1, 13)
        ]
        report = smc.build_report(pairing, recorded=found)
        assert "Recorded as swing 6 but never shown" in report

    def test_doubtful_pairs_are_not_spin_truth(self, tmp_path):
        posted = [1, 2, 3, 4, None, 5, 6, 7, 8, 9, 10, 11]
        pairing = self.pairing()
        pairing.pairs[2].of.values["ball_speed"] += 40
        pairing.pairs[7].doubt = "times 8 s off the usual difference"
        found = smc.match_recorder(pairing, smc.load_recorder(self.folder(tmp_path, posted)))
        truth = {p.of.shot_number: p.match_quality for p in smc.spin_truth_pairs(pairing, found)}
        assert truth.pop(3) == "ball_speed_mismatch"
        assert truth.pop(8) == "unsure_pair"
        assert set(truth.values()) == {"good"}

    def test_one_radar_dump_is_one_ball(self, tmp_path):
        """Two missed shots near one unshown swing: only the nearer gets it."""
        posted = [1, 2, 3, 4, None, 5, 6, 7, 8, 9, 10, 11]
        pairing = self.pairing()
        missed = pairing.missed[0].ref
        twin = swing(118.0, 99, when=missed.shot.timestamp + timedelta(seconds=3))
        twin.shot.spin_rpm = 9999.0
        pairing.pairs.append(smc.ScoredPair(None, twin))
        found = smc.match_recorder(pairing, smc.load_recorder(self.folder(tmp_path, posted)))
        dumps = [p.of.shot_number for p in smc.spin_truth_pairs(pairing, found)]
        assert len(dumps) == len(set(dumps)) == 12
        assert 12 not in found

    def test_reused_shot_number_from_before_a_restart_is_not_matched(self, tmp_path):
        posted = [11, 2, 3, 4, None, 5, 6, 7, 8, 9, 10, 11]
        pairing = self.pairing()
        found = smc.match_recorder(pairing, smc.load_recorder(self.folder(tmp_path, posted)))
        assert 0 not in found
        assert found[11].sequence == 13


@pytest.fixture(name="sides", scope="module")
def fixture_sides():
    return smc.load_openflight([SESSION_LOG]), rx.load_reference(TRACKMAN_CSV).shots


class TestTrackmanSession:
    """The committed side-by-side session, whose clocks were 3 h 33 min apart."""

    def test_every_shot_pairs_by_time(self, sides):
        pairing = smc.pair_swings(*sides)
        assert pairing.clock_offset is not None
        assert [p.of.shot.shot_number for p in pairing.both] == list(range(1, 25))
        assert not pairing.missed and not pairing.extra

    @pytest.mark.parametrize("gone", range(24))
    def test_dropping_any_one_shot_reports_exactly_that_shot(self, sides, gone):
        mine, theirs = sides
        pairing = smc.pair_swings(mine[:gone] + mine[gone + 1 :], theirs)
        assert [p.ref for p in pairing.missed] == [theirs[gone]]
        assert not pairing.extra

    def test_known_radar_speed_bias(self, sides):
        result = smc.score(smc.pair_swings(*sides).both, METRIC["ball_speed"])
        assert result.count == 24
        assert result.bias == pytest.approx(-2.7, abs=0.1)
        assert result.scatter == pytest.approx(0.3, abs=0.1)

    def test_command_writes_files_the_other_scripts_read(self, tmp_path, capsys):
        args = ["--openflight", str(SESSION_LOG), "--reference", str(TRACKMAN_CSV)]
        args += ["--reference-name", "TrackMan", "--output-dir", str(tmp_path)]
        args += ["--hit", "driver=9", "--target", "ball_speed=4"]
        assert smc.main(args) == 0
        report = (tmp_path / "report.md").read_text(encoding="utf-8")
        assert report.strip() == capsys.readouterr().out.strip()
        assert "caught 24 of the 24" in report
        assert "| driver | 9 | 8 | 8 | 6 | 0 |" in report
        assert "within 4 mph" in report
        with (tmp_path / "comparison.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert len(rows) == 24
        assert sum(row["match_quality"] == "good" for row in rows) == 22


def test_every_scored_metric_can_be_read_from_an_export():
    assert tuple(metric.key for metric in smc.METRICS) == rx.METRIC_KEYS
    assert set(rx.METRIC_KEYS) <= set(rx.REFERENCE_COLUMNS)


def test_results_never_replace_an_input_or_an_earlier_report(tmp_path, capsys):
    export = tmp_path / "comparison.csv"
    export.write_bytes(TRACKMAN_CSV.read_bytes())
    args = ["--openflight", str(SESSION_LOG), "--reference", str(export), "--output-dir"]
    assert smc.main([*args, str(tmp_path), "--overwrite"]) == 2
    assert "one of the inputs" in capsys.readouterr().err
    assert export.read_bytes() == TRACKMAN_CSV.read_bytes()
    assert smc.main([*args, str(tmp_path / "out")]) == 0
    assert smc.main([*args, str(tmp_path / "out")]) == 2
    assert "--overwrite" in capsys.readouterr().err
    assert smc.main([*args, str(tmp_path / "out"), "--overwrite"]) == 0


@pytest.mark.parametrize(
    "extra, message",
    [
        (["--target", "sping=5"], "unknown sping"),
        (["--hit", "driver"], "NAME=VALUE"),
        (["--not-measured", "hook"], "unknown hook"),
        (["--column", "spin=Nope"], "No column called"),
    ],
)
def test_bad_options_are_explained(tmp_path, capsys, extra, message):
    args = ["--openflight", str(SESSION_LOG), "--reference", str(TRACKMAN_CSV)]
    assert smc.main([*args, "--output-dir", str(tmp_path), *extra]) == 2
    assert message in capsys.readouterr().err
