"""The recorder must notice when the thread that reads the TI's swings stops.

On 2026-12-19 an error in one swing's club-speed lookup ended the radar
thread. The camera went on arming and the TI went on dumping, so nine more
triggers were saved with no radar result, and nothing on the screen said
so. A failing swing is now caught; these tests cover what is left: an error
outside one swing's measuring, and a swing whose measuring never returns.
The screen must say so, and a fresh worker must read the swings that wait.
"""

import collections
import importlib.util
import threading
import time
from pathlib import Path
from types import SimpleNamespace

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "hardware-test" / "camera_motion_capture.py"
)
spec = importlib.util.spec_from_file_location("camera_motion_capture_radar_watchdog", SCRIPT)
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)


def bare_worker(monitor, handle):
    """A RadarWorker with only what ``run`` needs."""
    worker = recorder.RadarWorker.__new__(recorder.RadarWorker)
    threading.Thread.__init__(worker, name="radar-results", daemon=True)
    worker.monitor = monitor
    worker.stop_event = threading.Event()
    worker.handle = handle
    worker.net_notice = None
    return worker


class Swings:
    """The monitor's queue of finished TI dumps, shared by every worker."""

    def __init__(self, *sequences):
        self.queue = collections.deque(SimpleNamespace(sequence=s) for s in sequences)
        self.lock = threading.Lock()

    def add(self, sequence):
        with self.lock:
            self.queue.append(SimpleNamespace(sequence=sequence))

    def capture_for_shot(self, _shot, timeout_s):
        with self.lock:
            if self.queue:
                return self.queue.popleft()
        time.sleep(min(timeout_s, 0.01))
        return None


class FakeKiosk:
    def __init__(self):
        self.radar_notice = None
        self.refreshed = 0
        self.readied = 0
        self.results = []

    def ready(self, result=None, reason=None):
        self.results.append((result, reason))
        self.readied += 1

    def refresh(self):
        self.refreshed += 1


class FakeWorker:
    def __init__(self, alive=True, busy_since=None, busy_sequence=None):
        self.alive = alive
        self.busy_since = busy_since
        self.busy_sequence = busy_sequence
        self.handled = 0
        self.failure = None
        self.net_notice = None
        self.stop_event = threading.Event()
        self.started = False

    def start(self):
        self.started = True

    def is_alive(self):
        return self.alive

    def join(self, timeout=None):
        pass


def wait_for(condition, timeout_s=3.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


# -- the worker itself ----------------------------------------------------------------


def test_an_error_reading_the_queue_does_not_end_the_worker(capsys):
    calls = []
    handled = []

    def capture_for_shot(_shot, timeout_s):
        calls.append(timeout_s)
        if len(calls) == 1:
            raise OSError("queue went away")
        return SimpleNamespace(sequence=1)

    def handle(capture):
        handled.append(capture.sequence)
        worker.stop_event.set()

    worker = bare_worker(SimpleNamespace(capture_for_shot=capture_for_shot), handle)
    worker.run()

    assert handled == [1]
    assert "RADAR: reading the next swing failed" in capsys.readouterr().out


def test_the_worker_says_which_swing_it_is_measuring():
    seen = []

    def handle(capture):
        worker.stop_event.set()
        seen.append((getattr(worker, "busy_sequence", None), getattr(worker, "busy_since", None)))

    worker = bare_worker(Swings(7), handle)
    worker.run()

    assert seen[0][0] == 7 and seen[0][1] is not None
    assert worker.busy_sequence is None and worker.busy_since is None
    assert worker.handled == 1


def test_a_worker_that_dies_says_why():
    def handle(_capture):
        raise SystemExit("gone")

    worker = bare_worker(Swings(1), handle)
    try:
        worker.run()
    except SystemExit:
        pass

    assert "gone" in worker.failure


# -- the watchdog ------------------------------------------------------------------------


def test_a_healthy_worker_is_left_alone():
    workers = [FakeWorker()]
    kiosk = FakeKiosk()
    dog = recorder.RadarWatchdog(lambda: workers.pop(0), kiosk)
    dog.start()

    dog.check()

    assert dog.restarts == 0
    assert dog.radar_notice() is None


def test_a_dead_worker_is_restarted_and_the_screen_says_so(capsys):
    first, second = FakeWorker(), FakeWorker()
    made = [first, second]
    kiosk = FakeKiosk()
    dog = recorder.RadarWatchdog(lambda: made.pop(0), kiosk, clock=lambda: 100.0)
    dog.start()
    first.alive = False
    first.failure = "AttributeError(\"'NoneType' object has no attribute 'get'\")"

    dog.check()

    assert dog.worker is second and second.started
    assert dog.restarts == 1
    notice = kiosk.radar_notice()
    assert "radar side stopped" in notice and "restarted" in notice
    assert kiosk.refreshed >= 1
    assert kiosk.readied == 0  # the swing that failed already said so
    out = capsys.readouterr().out
    assert "RADAR: the radar side stopped" in out
    assert "NoneType" in out


def test_the_notice_stays_until_the_new_worker_reads_a_swing():
    first, second = FakeWorker(alive=False), FakeWorker()
    made = [first, second]
    kiosk = FakeKiosk()
    dog = recorder.RadarWatchdog(lambda: made.pop(0), kiosk, clock=lambda: 100.0)
    dog.start()
    dog.check()
    dog.check()
    assert kiosk.radar_notice() is not None

    second.handled = 1
    dog.check()

    assert kiosk.radar_notice() is None


def test_a_stuck_swing_gets_a_fresh_worker_for_the_swings_behind_it(capsys):
    now = [100.0]
    first = FakeWorker(busy_since=100.0, busy_sequence=4)
    second = FakeWorker()
    made = [first, second]
    kiosk = FakeKiosk()
    dog = recorder.RadarWatchdog(lambda: made.pop(0), kiosk, stuck_s=60.0, clock=lambda: now[0])
    dog.start()

    now[0] = 159.0
    dog.check()
    assert dog.worker is first

    now[0] = 161.0
    dog.check()

    assert dog.worker is second and second.started
    assert first.stop_event.is_set()  # it leaves once its swing returns
    assert "stuck on swing #4" in kiosk.radar_notice()
    # its Ready had promised a result: without one the swing vanishes unsaid
    assert kiosk.results == [("failed", "failed_stuck")]
    assert "RADAR #4: stuck for 61 s" in capsys.readouterr().out


def test_a_worker_that_keeps_dying_is_not_restarted_in_a_tight_loop():
    now = [100.0]
    made = []

    def make():
        worker = FakeWorker(alive=False)
        made.append(worker)
        return worker

    dog = recorder.RadarWatchdog(make, FakeKiosk(), restart_gap_s=5.0, clock=lambda: now[0])
    dog.start()
    dog.check()
    dog.check()
    now[0] = 103.0
    dog.check()
    assert len(made) == 2

    now[0] = 106.0
    dog.check()
    assert len(made) == 3


def test_a_worker_that_cannot_be_made_again_is_shown(capsys):
    made = [FakeWorker(alive=False)]

    def make():
        if not made:
            raise RuntimeError("no radar")
        return made.pop(0)

    kiosk = FakeKiosk()
    dog = recorder.RadarWatchdog(make, kiosk, clock=lambda: 100.0)
    dog.start()
    dog.check()

    assert "not being measured" in kiosk.radar_notice()
    assert "could not restart" in capsys.readouterr().out


def test_nothing_is_restarted_while_the_recorder_stops():
    first = FakeWorker()
    made = [first]
    dog = recorder.RadarWatchdog(lambda: made.pop(0), FakeKiosk())
    dog.start()
    dog.stop()
    first.alive = False

    dog.check()

    assert dog.restarts == 0


def test_no_swing_is_lost_when_one_hangs():
    """Real workers on one queue: swing 1 hangs, swings 2 and 3 still get read."""
    swings = Swings(1, 2)
    release = threading.Event()
    handled = []

    def make():
        def handle(capture):
            if capture.sequence == 1:
                release.wait(5.0)
            handled.append(capture.sequence)

        return bare_worker(swings, handle)

    dog = recorder.RadarWatchdog(make, FakeKiosk(), stuck_s=0.2, restart_gap_s=0.0)
    dog.start()
    try:
        assert wait_for(lambda: dog.worker.busy_sequence == 1)
        assert wait_for(lambda: (dog.check(), dog.restarts)[1] == 1)
        swings.add(3)
        assert wait_for(lambda: 2 in handled and 3 in handled)
        release.set()
        assert wait_for(lambda: 1 in handled)
    finally:
        release.set()
        dog.stop()

    assert sorted(handled) == [1, 2, 3]


def test_a_swing_in_the_readout_queue_outlives_a_stuck_worker():
    """The real ReadoutQueue: the swing behind a hung one, made while the TI was
    busy, is read once, by the fresh worker, and the old one takes no more."""
    from openflight.iwr6843.monitor import IWR6843Capture
    from openflight.iwr6843.readout_queue import TI_BUSY_ERROR, ReadoutQueue

    class TI:
        port = "ti"
        capture_busy = False

        def __init__(self):
            self.done = []

        def notify_trigger(self, _edge):
            return not self.capture_busy

        def capture_for_shot(self, _impact, *, timeout_s):
            if self.done:
                return self.done.pop(0)
            time.sleep(min(timeout_s, 0.01))
            return None

    ti = TI()
    swings = ReadoutQueue(ti, hold_s=0.05)
    release = threading.Event()
    handled = []

    def make():
        def handle(capture):
            if capture.sequence == 1:
                release.wait(5.0)
            handled.append((capture.sequence, capture.error))

        return bare_worker(swings, handle)

    dog = recorder.RadarWatchdog(make, FakeKiosk(), stuck_s=0.2, restart_gap_s=0.0)
    first = dog.start()
    try:
        edge = time.time() - 3.0
        assert swings.notify_trigger(edge)
        ti.capture_busy = True
        assert swings.notify_trigger(edge + 2.2)  # kept without the TI
        ti.capture_busy = False
        ti.done.append(IWR6843Capture(1, edge, edge + 2.4, 2.4, b"x", None, None))
        assert wait_for(lambda: first.busy_sequence == 1)
        assert wait_for(lambda: (dog.check(), dog.restarts)[1] == 1)
        assert wait_for(lambda: (2, TI_BUSY_ERROR) in handled)
        release.set()
        assert wait_for(lambda: not first.is_alive())
        assert sorted(handled, key=lambda swing: swing[0]) == [(1, None), (2, TI_BUSY_ERROR)]
    finally:
        release.set()
        dog.stop()


def test_the_stuck_time_is_longer_than_the_slowest_swing_that_ends():
    waits = (
        recorder.POST_RETRY_S
        + 3.0  # the last post's own timeout
        + recorder.PREPARE_WAIT_S
        + recorder.CAMERA_CONFIRM_WAIT_S
        + 6 * recorder.OPS_RESULT_WAIT_S
        + 2 * 2.0  # Setup's distances, the club
    )
    assert recorder.RadarWatchdog.STUCK_S >= 2 * waits
