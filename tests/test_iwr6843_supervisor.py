"""Bringing the TI radar up after a boot without a RESET press, on fake serial ports.

Live-service log: after some boots the TI answered ``help`` but never
acknowledged ``sensorStart`` and then went silent; the recorder waited 18,
55, 212 and on 2026-12-23 1068 s for someone to press RESET, recording
nothing. The fake board below plays that firmware over a fake pyserial port,
so the real driver (detect_port, send_config) and the real capture monitor
run against it.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import openflight.iwr6843.driver as driver_module
from openflight.iwr6843.monitor import IWR6843CaptureMonitor
from openflight.iwr6843.supervisor import (
    TI_NEEDS_RESET,
    TI_OFFLINE_ERROR,
    TI_OK,
    TI_RESTARTING,
    TI_STARTING,
    SwitchingMonitor,
    TiStartSupervisor,
    UsbPortPower,
    split_usb_device,
    sysfs_port_disable,
    usb_location_of,
)

CONFIG = (
    Path(__file__).resolve().parents[1] / "config" / "iwr6843_l3dump_ball_16f3ms_53bin_iq8.cfg"
)
PORT = "/dev/ttyUSB0"


# --- a fake TI board behind a fake serial port ------------------------------


class FakeClock:
    """Virtual time for the driver's read windows, so a silent board costs no real seconds."""

    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(seconds, 0.0)


class FakeBoard:
    """The L3-dump firmware's CLI, as far as starting it goes.

    ``mode``: "ok" answers everything; "silent" answers nothing (the wedged
    board after boot); "no_start" answers until ``sensorStart``, which it
    never acknowledges, and is silent from then on (2026-12-23 10:55:50).
    A power cycle or RESET boots it fresh into ``after_reset``.
    """

    def __init__(self, mode="ok", after_reset="ok"):
        self.mode = mode
        self.after_reset = after_reset
        self.active = False
        self.commands: list[str] = []
        self.resets = 0

    def reset(self):
        self.resets += 1
        self.mode = self.after_reset
        self.active = False
        self.commands.append("<reset>")

    def answer(self, line: str) -> bytes:
        self.commands.append(line)
        if self.mode == "silent":
            return b""
        word = line.split()[0] if line.split() else ""
        if word == "help":
            return b"help\r\nsensorStart sensorStop flushCfg l3dump stats\r\nmmwDemo:/>"
        if word == "sensorStart":
            if self.mode == "no_start":
                self.mode = "silent"
                return b""
            self.active = True
        if word == "sensorStop":
            self.active = False
        if word == "stats":
            return f"frames=12 active={int(self.active)} rf_faults=0\r\nDone\r\n".encode()
        return b"Done\r\nmmwDemo:/>"


class FakeSerial:
    """The pyserial calls the driver makes, wired to a FakeBoard."""

    def __init__(self, board: FakeBoard, clock: FakeClock, timeout=0.3):
        self.board = board
        self.clock = clock
        self.timeout = timeout
        self.pending = b""
        self.is_open = True

    @property
    def in_waiting(self):
        return len(self.pending)

    def reset_input_buffer(self):
        self.pending = b""

    def write(self, data: bytes):
        for line in data.decode().splitlines():
            self.pending += self.board.answer(line.strip())
        return len(data)

    def read(self, size=1):
        if not self.pending:
            self.clock.sleep(self.timeout)
            return b""
        chunk, self.pending = self.pending[:size], self.pending[size:]
        return chunk

    def close(self):
        self.is_open = False


class NoButton:
    def __init__(self, *_args, **_kwargs):
        self.when_pressed = None

    def close(self):
        pass


@pytest.fixture(autouse=True)
def runtime_dir(monkeypatch, tmp_path):
    """Where UsbPortPower records a port it switched off (systemd's RuntimeDirectory)."""
    path = tmp_path / "run"
    path.mkdir()
    monkeypatch.setenv("RUNTIME_DIRECTORY", str(path))
    return path


@pytest.fixture
def rig(monkeypatch, tmp_path):
    """A fake board on /dev/ttyUSB0, the real driver and monitor talking to it."""
    clock = FakeClock()
    board = FakeBoard()
    ports: list[FakeSerial] = []
    present = {"tty": True}

    def open_port(port, baud=driver_module.BAUD, timeout=0.3):
        if port != PORT or not present["tty"]:
            raise OSError(f"no such port {port}")
        ser = FakeSerial(board, clock, timeout)
        ports.append(ser)
        return ser

    monkeypatch.setattr(driver_module, "open_port", open_port)
    monkeypatch.setattr(
        driver_module, "glob", SimpleNamespace(glob=lambda p: [PORT] if "ttyUSB" in p else [])
    )
    monkeypatch.setattr(driver_module, "time", clock)

    def make_monitor(port):
        monitor = IWR6843CaptureMonitor(
            config_path=CONFIG,
            output_dir=tmp_path / "iwr6843",
            port=port,
            button_factory=NoButton,
        )
        monitor.start(armed=True)
        return monitor

    return SimpleNamespace(
        board=board, clock=clock, ports=ports, present=present, make_monitor=make_monitor
    )


class FakeRun:
    """subprocess.run for the power-cycle commands: power-cycles the fake board."""

    def __init__(self, board=None, returncode=0, stderr=""):
        self.board = board
        self.returncode = returncode
        self.stderr = stderr
        self.commands = []

    def __call__(self, command, **_kwargs):
        self.commands.append(command)
        if self.returncode == 0 and self.board is not None and "cycle" in command:
            self.board.reset()
        if self.returncode == 0 and self.board is not None and "echo 0 >" in command[-1]:
            self.board.reset()
        return subprocess.CompletedProcess(command, self.returncode, "", self.stderr)


def supervisor_for(rig, *, power=None, **kwargs):
    switch = SwitchingMonitor()
    lines, sleeps, states = [], [], []
    supervisor = TiStartSupervisor(
        switch,
        detect=driver_module.IWR6843Radar.detect_port,
        make_monitor=rig.make_monitor,
        power=power,
        on_state=states.append,
        log=lines.append,
        sleep=sleeps.append,
        clock=rig.clock.monotonic,
        port_exists=lambda _port: True,
        **kwargs,
    )
    return SimpleNamespace(
        switch=switch, supervisor=supervisor, lines=lines, sleeps=sleeps, states=states
    )


def uhubctl(board, **kwargs):
    return UsbPortPower(
        "uhubctl",
        run=FakeRun(board, **kwargs),
        locate=lambda _tty: ("3", "1"),
        sleep=lambda _s: None,
    )


def config_lines() -> list[str]:
    lines = []
    for raw in CONFIG.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("%") and line not in {"sensorStop", "flushCfg"}:
            lines.append(line)
    return lines


def full_config_after(commands: list[str], start: int) -> bool:
    """sensorStop, flushCfg, then every profile line in order, from ``start`` on."""
    tail = commands[start:]
    try:
        first = tail.index("sensorStop")
    except ValueError:
        return False
    sent = [c for c in tail[first:] if c not in {"help", "stats"}]
    return sent[:2] == ["sensorStop", "flushCfg"] and sent[2 : 2 + len(config_lines())] == (
        config_lines()
    )


# --- the ladder ----------------------------------------------------------------


def test_a_healthy_ti_starts_first_time_with_the_full_config_and_no_reset(rig):
    run = supervisor_for(rig, power=uhubctl(rig.board))

    run.supervisor.run()

    assert run.supervisor.state == TI_OK and run.states == [TI_OK]
    assert run.switch.live and run.switch.port == PORT
    assert full_config_after(rig.board.commands, 0)
    assert rig.board.resets == 0 and run.sleeps == [] and run.lines == []
    run.switch.stop()


def test_todays_wedged_start_is_power_cycled_and_configured_again(rig):
    """2026-12-23: help answered, sensorStart was not acknowledged, then silence."""
    rig.board.mode = "no_start"
    power = uhubctl(rig.board)
    run = supervisor_for(rig, power=power)

    run.supervisor.run()

    assert run.supervisor.state == TI_OK
    assert run.states == [TI_RESTARTING, TI_OK]
    assert power._run.commands == [
        ["sudo", "-n", "uhubctl", "-l", "3", "-p", "1", "-a", "cycle", "-d", "3"]
    ]
    # the whole profile went out again after the power cycle
    assert full_config_after(rig.board.commands, rig.board.commands.index("<reset>"))
    assert run.supervisor.tries == 3  # 2 soft tries, then the cycle, then the start
    assert run.sleeps[0] == 3.0  # the backoff after the first soft try
    assert "after" in run.lines[-1] and "1 power cycles" in run.lines[-1]
    run.switch.stop()


def test_without_power_cycling_the_kiosk_asks_for_reset_and_a_press_is_picked_up(rig):
    rig.board.mode = "silent"
    run = supervisor_for(rig, power=UsbPortPower("off"), ask_reset_after=4)
    pressed = {}
    seen = []

    def sleep(seconds):  # virtual time; RESET pressed 40 s into the ask
        run.sleeps.append(seconds)
        rig.clock.sleep(seconds)
        asked = next((t for state, t in seen if state == TI_NEEDS_RESET), None)
        if asked is not None and not pressed and rig.clock.now - asked > 40:
            rig.board.reset()
            pressed["at"] = rig.clock.now

    run.supervisor._sleep = sleep
    run.supervisor.on_state = lambda state: seen.append((state, rig.clock.now))
    run.supervisor.run()

    assert run.supervisor.state == TI_OK
    states = [state for state, _t in seen]
    assert states == [TI_RESTARTING, TI_NEEDS_RESET, TI_STARTING, TI_OK]  # each said once
    assert run.sleeps[:3] == [3.0, 6.0, 12.0]  # the backoff before the ask
    assert sum("press RESET" in line for line in run.lines) == 1
    assert full_config_after(rig.board.commands, rig.board.commands.index("<reset>"))
    # the ask ends within about a second of the TI answering, not at the next 30 s try
    starting_at = dict(seen)[TI_STARTING]
    assert starting_at - pressed["at"] <= 1.5
    run.switch.stop()


def test_power_cycles_are_bounded_then_only_reset_is_left(rig):
    rig.board.mode = "silent"
    rig.board.after_reset = "silent"  # a power cycle does not help this board
    power = uhubctl(rig.board)
    run = supervisor_for(rig, power=power, power_cycles=2, ask_reset_after=6)
    waits = iter(range(100))

    def stop_after_a_while(seconds):
        run.sleeps.append(seconds)
        if next(waits) > 12:
            run.supervisor.stop_event.set()

    run.supervisor._sleep = stop_after_a_while
    run.supervisor.run()

    assert len(power._run.commands) == 2
    assert run.supervisor.state == TI_NEEDS_RESET
    assert max(run.sleeps) == 30.0
    assert not run.switch.live


def test_a_failing_power_cycle_command_is_logged_and_the_ladder_goes_on(rig):
    rig.board.mode = "silent"
    power = uhubctl(rig.board, returncode=1, stderr="sudo: a password is required")
    run = supervisor_for(rig, power=power, power_cycles=1, ask_reset_after=3)
    waits = iter(range(100))

    def stop_after_a_while(seconds):
        run.sleeps.append(seconds)
        if next(waits) > 4:
            run.supervisor.stop_event.set()

    run.supervisor._sleep = stop_after_a_while
    run.supervisor.run()

    assert any("exit 1" in line and "password" in line for line in run.lines)
    assert run.supervisor.state == TI_NEEDS_RESET


def test_a_power_cycle_waits_until_no_swing_is_in_progress(rig):
    power = uhubctl(rig.board)
    run = supervisor_for(rig, power=power, quiet_s=4.0, boot_s=2.0)
    run.switch._clock = rig.clock.monotonic
    run.switch.notify_trigger(1.0)
    rig.clock.now += 1.0  # the swing came one second ago

    def sleep(seconds):
        run.sleeps.append((seconds, len(power._run.commands)))
        rig.clock.now += seconds

    run.supervisor._sleep = sleep
    run.supervisor._power_cycle()

    # 3 s more of quiet first, with no power command yet; then the cycle; then boot time
    assert run.sleeps == [(3.0, 0), (2.0, 1)]
    run.switch.stop()


def test_nothing_is_reset_or_reconfigured_once_the_ti_is_running(rig):
    rig.board.mode = "no_start"
    run = supervisor_for(rig, power=uhubctl(rig.board))
    run.supervisor.run()
    sent, resets = len(rig.board.commands), rig.board.resets

    assert run.supervisor.state == TI_OK
    assert not run.supervisor.is_alive()  # its work ended with the first good start
    rig.clock.now += 3600.0  # an hour of recording later
    assert rig.board.commands[sent:] == [] and rig.board.resets == resets
    run.switch.stop()
    assert rig.board.commands[sent:] == ["sensorStop", "stats"]  # only the clean stop


def test_stopping_while_starting_leaves_no_monitor_running(rig):
    run = supervisor_for(rig)
    run.switch.stop()  # the recorder stops first

    run.supervisor.run()

    assert not run.switch.live
    assert run.supervisor.monitor is None


def test_a_given_port_skips_detection(rig):
    run = supervisor_for(rig, fixed_port=PORT)

    run.supervisor.run()

    assert "help" not in rig.board.commands
    assert run.supervisor.state == TI_OK
    run.switch.stop()


def test_a_supervisor_thread_is_joined_by_stop(rig):
    rig.board.mode = "silent"
    switch = SwitchingMonitor()
    supervisor = TiStartSupervisor(
        switch,
        detect=lambda: None,
        make_monitor=rig.make_monitor,
        log=lambda _l: None,
        base_backoff_s=0.5,
    )
    supervisor.start()
    switch.stop()
    supervisor.join(timeout=3.0)
    assert not supervisor.is_alive()


# --- swings without the TI -----------------------------------------------------


def test_swings_record_without_the_ti_and_number_on_after_it_comes_up(rig):
    switch = SwitchingMonitor(hold_s=0.0)

    assert switch.notify_trigger(100.0)
    assert not switch.notify_trigger(100.05)  # an echo of the same swing
    assert switch.notify_trigger(110.0)
    first, second = switch.capture_for_shot(None, timeout_s=0), switch.capture_for_shot(None)

    assert (first.sequence, second.sequence) == (1, 2)
    assert not first.valid and first.error == TI_OFFLINE_ERROR and first.raw is None
    assert first.trigger_timestamp == 100.0
    assert switch.capture_for_shot(None, timeout_s=0) is None

    class Monitor:
        port = PORT
        trigger_input_active = None

        def __init__(self):
            self.triggers = []

        def notify_trigger(self, timestamp):
            self.triggers.append(timestamp)
            return True

        def capture_for_shot(self, impact, *, timeout_s):
            return first.__class__(1, 120.0, 127.0, 7.0, b"raw", None)

        def stop(self):
            self.stopped = True

    monitor = Monitor()
    assert switch.attach(monitor)
    assert switch.notify_trigger(120.0) and monitor.triggers == [120.0]
    assert switch.capture_for_shot(None).sequence == 3  # after the two without the TI
    switch.stop()
    assert monitor.stopped


def test_a_swing_without_the_ti_waits_as_long_as_a_ti_dump_would():
    """The OPS243's dump takes 1.8 s; handing the swing over at once would give up on it."""
    clock = FakeClock()
    switch = SwitchingMonitor(hold_s=2.4, clock=clock.monotonic)
    switch.notify_trigger(100.0)

    assert switch.capture_for_shot(None, timeout_s=0) is None  # not due yet
    clock.now += 2.4
    capture = switch.capture_for_shot(None, timeout_s=0)
    assert capture is not None and capture.sequence == 1
    assert capture.completed_timestamp == pytest.approx(102.4)


def test_the_hold_matches_the_profiles_dump_time(tmp_path):
    args = recorder_module().parse_args(["--iwr6843", "--ti-power-cycle", "off"])
    switch, _cal, _sup = recorder_module().supervise_radar(
        args, tmp_path, None, detect=lambda: None, make_monitor=lambda _p: None
    )
    assert switch.hold_s == pytest.approx(
        recorder_module().dump_seconds_from_config(args.iwr6843_config)
    )
    assert 1.8 < switch.hold_s < 4.0  # the fast ball profile, about 2.4 s
    switch.stop()


def recorder_module():
    from tests.test_camera_motion_capture_ops243 import recorder

    return recorder


def test_a_stand_in_capture_becomes_a_camera_and_ops_shot(tmp_path, monkeypatch):
    from tests.test_camera_motion_capture_strikes import (
        FULL_SWING_WITH_BALL,
        FakeSwingOps,
        logged,
        worker_for,
    )

    worker, posted = worker_for(tmp_path, monkeypatch, FakeSwingOps(FULL_SWING_WITH_BALL))
    switch = SwitchingMonitor(hold_s=0.0)
    switch.notify_trigger(1765000000.0)

    assert worker.measure(switch.capture_for_shot(None)) == "shot"
    # dated at its strike by the kiosk (seconds since the trigger, monotonic)
    assert 0.0 <= posted[0].pop("swing_age_s") < 5.0
    assert posted == [{"ball_speed_mph": 102.3, "ball_speed_source": "ops243"}]
    assert logged(tmp_path)["error"] == TI_OFFLINE_ERROR


# --- the USB port ---------------------------------------------------------------


def test_the_tis_usb_port_is_read_from_sysfs(tmp_path):
    device = tmp_path / "devices" / "platform" / "usb3" / "3-1" / "3-1:1.0" / "ttyUSB0"
    device.mkdir(parents=True)
    (tmp_path / "class" / "tty" / "ttyUSB0").mkdir(parents=True)
    os.symlink(device, tmp_path / "class" / "tty" / "ttyUSB0" / "device")

    assert usb_location_of("/dev/ttyUSB0", sys_root=str(tmp_path)) == ("3", "1")


@pytest.mark.parametrize(
    ("device", "location"), [("3-1", ("3", "1")), ("3-1.4", ("3-1", "4")), ("usb3", None)]
)
def test_usb_device_names_split_into_hub_and_port(device, location):
    assert split_usb_device(device) == location


def test_sysfs_power_cycle_writes_the_ports_disable_file():
    power = UsbPortPower(
        "sysfs", run=FakeRun(), locate=lambda _t: ("3", "1"), sleep=lambda _s: None
    )

    done, _detail = power.cycle(PORT)

    assert done
    disable = "/sys/bus/usb/devices/3-0:1.0/usb3-port1/disable"
    assert sysfs_port_disable("3", "1") == disable
    assert power._run.commands == [
        ["sudo", "-n", "sh", "-c", f"echo 1 > {disable}"],
        ["sudo", "-n", "sh", "-c", f"echo 0 > {disable}"],
    ]


def test_auto_prefers_uhubctl_when_installed():
    assert UsbPortPower("auto", which=lambda _n: "/usr/sbin/uhubctl").method == "uhubctl"
    assert UsbPortPower("auto", which=lambda _n: None).method == "sysfs"


def test_no_port_found_means_no_power_cycle():
    power = UsbPortPower("uhubctl", run=FakeRun(), locate=lambda _t: None)

    assert power.cycle(None) == (False, "TI's USB port not found (no CP2105 on USB)")
    assert power._run.commands == []


def test_reset_is_asked_for_only_after_every_power_cycle_failed(rig):
    """Project rule: press RESET only when the screen asks; a RESET while it records
    wipes its setup. So the ask comes once automatic recovery is used up, never sooner."""
    rig.board.mode = "silent"
    rig.board.after_reset = "silent"
    power = uhubctl(rig.board)
    run = supervisor_for(rig, power=power, power_cycles=2, ask_reset_after=1)
    order = []
    run.supervisor.on_state = lambda state: order.append((state, len(power._run.commands)))
    waits = iter(range(100))

    def stop_after_a_while(seconds):
        if next(waits) > 6:
            run.supervisor.stop_event.set()

    run.supervisor._sleep = stop_after_a_while
    run.supervisor.run()

    assert order[0] == (TI_RESTARTING, 0)
    assert (TI_NEEDS_RESET, 2) in order  # asked only with both power cycles spent
    assert all(cycles == 2 for state, cycles in order if state == TI_NEEDS_RESET)
