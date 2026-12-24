"""The bench test for the speed radar's own start, against a board made of a script."""

import importlib.util
import time
from pathlib import Path

import pytest

from tests.test_ops243_club_speed import synthetic_dump

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "hardware-test"
    / "test_ops243_self_trigger.py"
)
SPEC = importlib.util.spec_from_file_location("bench_ops243_self_trigger", SCRIPT)
bench = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bench)

DUMP = b'{"I":[' + b"1," * 20000 + b'1]}{"Q":[1]}'


class Port:
    """Answers each ``S!`` with a dump, or only the first of two."""

    def __init__(self, dumps_per_pair):
        self.dumps_per_pair = dumps_per_pair
        self.asked = 0
        self.waiting = b""

    @property
    def in_waiting(self):
        return len(self.waiting)

    def write(self, data):
        self.asked += data == b"S!\r"
        if self.asked <= self.dumps_per_pair:
            self.waiting += DUMP

    def read(self, size):
        out, self.waiting = self.waiting[:size], self.waiting[size:]
        return out

    def flush(self):
        pass

    def reset_input_buffer(self):
        self.waiting = b""


class Board:
    BROKEN_REPLY_BYTES = 1000
    last_software_trigger_timestamp = 10.0
    last_software_trigger_first_byte_timestamp = 10.07

    def __init__(self, dumps_per_pair=1, answer=DUMP):
        self.serial = Port(dumps_per_pair)
        self.answer = answer

    def trigger_capture(self, timeout, quiet_s=None):  # pylint: disable=unused-argument
        return self.answer.decode()

    def rearm_internal_speed_trigger(self):
        return True


@pytest.fixture(name="notes")
def _notes(monkeypatch):
    monkeypatch.setattr(bench, "QUIET_AFTER_DUMP_S", 0.02)
    listen = bench.listen
    monkeypatch.setattr(bench, "listen", lambda radar, seconds: listen(radar, min(seconds, 0.05)))
    return []


@pytest.mark.parametrize(("dumps", "passes"), [(1, True), (2, False), (0, False)])
def test_two_triggers_on_one_swing_must_give_one_dump(notes, dumps, passes):
    result = bench.double(Board(dumps), lambda stage, **row: notes.append((stage, row)), 0.0)
    assert result is passes
    assert notes[0][0] == "double"


def test_asking_reports_when_the_first_byte_came(notes):
    assert bench.ask(Board(), lambda _stage, **row: notes.append(row), 2)
    assert [row["first_byte_ms"] for row in notes] == [70.0, 70.0]
    assert not bench.ask(Board(answer=b"{}"), lambda _stage, **row: None, 1)


def test_a_board_that_starts_on_nothing_fails_the_still_stage(notes):
    board = Board()
    dumps = [synthetic_dump(85.0, 120.0)]

    def wait(timeout, discard_pending_input):  # pylint: disable=unused-argument
        board.last_hardware_trigger_first_byte_timestamp = time.time()
        return dumps.pop() if dumps else ""

    board.wait_for_hardware_trigger = wait

    assert not bench.still(board, lambda stage, **row: notes.append((stage, row)), 5.0, 25)
    assert bench.still(board, lambda stage, **row: notes.append((stage, row)), 5.0, 50)

    start, first, second = notes
    assert start[0] == "start" and start[1]["raw"].startswith("{")  # kept to be looked at
    assert start[1]["fastest"]["mph"] == pytest.approx(120.0, abs=3.0)
    assert (first[1]["starts"], second[1]["starts"]) == (1, 0)


@pytest.mark.parametrize(("second", "same"), [("10.000", True), ("10.700", False)])
def test_a_broken_reply_is_kept_and_asked_for_again(notes, second, same):
    board = Board()
    replies = ['{"sample_time":"10.000"}', '{"sample_time":"%s"}' % second + DUMP.decode()]
    board.trigger_capture = lambda **_: replies.pop(0)

    assert not bench.ask(board, lambda stage, **row: notes.append((stage, row)), 1)

    stage, row = notes[0]
    assert stage == "broken" and row["same_moment"] is same
    assert row["text"] == '{"sample_time":"10.000"}'
