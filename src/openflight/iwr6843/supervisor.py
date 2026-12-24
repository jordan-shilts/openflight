"""Bring the TI radar up after a boot without anyone pressing its RESET.

After some power-ons the IWR6843 answers ``help`` but never acknowledges
``sensorStart``, or does not answer at all (live-service.log: waits of 18,
55, 212 and 1068 s; on 2026-12-23 nothing was recorded from 10:52 to 11:10).
The recorder used to exit, then wait for a person to press RESET, with the
camera and the OPS243 idle the whole time.

``TiStartSupervisor`` runs the start on its own thread and climbs a ladder:

1. re-open the serial port and send the full config again (``soft_tries``
   times, with backoff);
2. power-cycle the TI's USB port (the IWR6843LEVM is powered by that cable),
   wait for it to enumerate, and send the full config again;
3. after ``ask_reset_after`` failed tries, ask for RESET on the kiosk, and keep
   trying the soft start every ``max_backoff_s`` so a RESET press is picked up.

Every success goes through ``IWR6843CaptureMonitor.start``, which sends
sensorStop, flushCfg, the whole profile and sensorStart and checks ``stats``
for ``active=1``: a reset or power cycle always ends in a full config.

The supervisor only acts before the TI's first successful start. Once the
monitor is running nothing here resets, power-cycles or reconfigures it, so
a recording or a swing is never cut. A power cycle also waits until no
camera swing has been seen for ``quiet_s``.

``SwitchingMonitor`` stands in for the monitor meanwhile: each camera
trigger becomes an invalid capture (``raw=None``) at once, which
``RadarWorker.measure`` already turns into a camera + OPS243 shot
(``camera_strike``). When the TI comes up it takes over the next trigger.
"""

from __future__ import annotations

import dataclasses
import glob
import logging
import os
import shutil
import subprocess
import threading
import time
from collections import deque
from typing import Callable, Sequence

from openflight.iwr6843.monitor import IWR6843Capture

logger = logging.getLogger(__name__)

# What the kiosk is told about the TI (``KioskStatus`` sends it as ``ti_radar``).
TI_OK = "ok"
TI_RESTARTING = "restarting"
TI_NEEDS_RESET = "needs_reset"

# The CP2105 bridge on the IWR6843LEVM.
CP2105_ID = ("10c4", "ea70")
TI_OFFLINE_ERROR = "TI radar not started"


def usb_location_of(tty: str, sys_root: str = "/sys") -> tuple[str, str] | None:
    """(hub, port) of the USB device behind ``/dev/ttyUSBn``, for uhubctl/sysfs.

    ``/sys/class/tty/ttyUSB0/device`` resolves to ``.../usb3/3-1/3-1:1.0/ttyUSB0``:
    the device is ``3-1``, i.e. hub ``3`` (the root hub of bus 3), port ``1``.
    Behind a hub, ``3-1.4`` is hub ``3-1``, port ``4``.
    """
    name = os.path.basename(tty)
    try:
        path = os.path.realpath(os.path.join(sys_root, "class", "tty", name, "device"))
    except OSError:
        return None
    for part in reversed(path.split(os.sep)):
        if ":" in part or not part or not part[0].isdigit() or "-" not in part:
            continue
        return split_usb_device(part)
    return None


def split_usb_device(device: str) -> tuple[str, str] | None:
    """``3-1`` -> (``3``, ``1``); ``3-1.4`` -> (``3-1``, ``4``)."""
    bus, _, chain = device.partition("-")
    if not bus.isdigit() or not chain:
        return None
    if "." in chain:
        upstream, _, port = chain.rpartition(".")
        return f"{bus}-{upstream}", port
    return bus, chain


def find_usb_device(vendor_product: tuple[str, str] = CP2105_ID, sys_root: str = "/sys"):
    """(hub, port) of the first USB device with this vendor:product, or None."""
    for device_dir in sorted(glob.glob(os.path.join(sys_root, "bus", "usb", "devices", "*"))):
        name = os.path.basename(device_dir)
        if ":" in name or name.startswith("usb"):
            continue
        try:
            with open(os.path.join(device_dir, "idVendor"), encoding="ascii") as handle:
                vendor = handle.read().strip()
            with open(os.path.join(device_dir, "idProduct"), encoding="ascii") as handle:
                product = handle.read().strip()
        except OSError:
            continue
        if (vendor, product) == vendor_product:
            return split_usb_device(name)
    return None


def sysfs_port_disable(hub: str, port: str) -> str:
    """The kernel's per-port ``disable`` file: root hub ``3`` port 1 is
    ``3-0:1.0/usb3-port1``; hub ``3-1`` port 4 is ``3-1:1.0/3-1-port4``."""
    if "-" in hub:
        return f"/sys/bus/usb/devices/{hub}:1.0/{hub}-port{port}/disable"
    return f"/sys/bus/usb/devices/{hub}-0:1.0/usb{hub}-port{port}/disable"


class UsbPortPower:
    """Power-cycle the USB port the TI hangs off.

    ``method``: ``uhubctl`` (needs uhubctl on PATH), ``sysfs`` (the kernel's
    ``usbN-portM/disable``, which switches VBUS only on hubs that support it),
    ``auto`` (uhubctl if installed, else sysfs) or ``off``. Both need root, so
    the commands run under ``sudo -n``: a sudo that would ask for a password
    fails at once instead of hanging the recorder.

    On a Pi 5 the TI sits on a root-hub port; whether that port's power is
    switched alone or together with the other USB-A ports is a fact of the
    board to be read with ``uhubctl`` on the Pi. Camera (CSI), OPS243 (GPIO
    UART) and Wi-Fi (SDIO) are not on USB; the touch panel's USB is.
    """

    def __init__(
        self,
        method: str = "auto",
        *,
        off_s: float = 3.0,
        sudo: Sequence[str] = ("sudo", "-n"),
        run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
        which: Callable[[str], str | None] = shutil.which,
        locate: Callable[[str | None], tuple[str, str] | None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if method not in ("auto", "uhubctl", "sysfs", "off"):
            raise ValueError(f"unknown power-cycle method {method!r}")
        if method == "auto":
            method = "uhubctl" if which("uhubctl") else "sysfs"
        self.method = method
        self.off_s = off_s
        self.sudo = list(sudo)
        self._run = run
        self._sleep = sleep
        self._locate = locate or self._default_locate
        self.last_location: tuple[str, str] | None = None

    @staticmethod
    def _default_locate(tty: str | None) -> tuple[str, str] | None:
        found = usb_location_of(tty) if tty else None
        return found or find_usb_device()

    @property
    def available(self) -> bool:
        """Whether this rig is set up to power-cycle at all."""
        return self.method != "off"

    def commands(self, location: tuple[str, str]) -> list[list[str]]:
        """The commands one power cycle runs, in order (also for logging)."""
        hub, port = location
        if self.method == "uhubctl":
            cycle = ["-a", "cycle", "-d", f"{self.off_s:g}"]
            return [[*self.sudo, "uhubctl", "-l", hub, "-p", port, *cycle]]
        disable = sysfs_port_disable(hub, port)
        return [
            [*self.sudo, "sh", "-c", f"echo 1 > {disable}"],
            ["sleep", f"{self.off_s:g}"],
            [*self.sudo, "sh", "-c", f"echo 0 > {disable}"],
        ]

    def cycle(self, tty: str | None) -> tuple[bool, str]:
        """One power cycle of the TI's port; (done, what happened)."""
        if not self.available:
            return False, "power cycling is off"
        location = self._locate(tty) or self.last_location
        if location is None:
            return False, "TI's USB port not found (no CP2105 on USB)"
        self.last_location = location
        for command in self.commands(location):
            if command[0] == "sleep":
                self._sleep(self.off_s)
                continue
            failure = self._run_one(command)
            if failure is not None:
                # The port may be left off (sysfs disable done, enable failed;
                # uhubctl killed mid-cycle): no RESET can help a TI without
                # power, so always try to switch it back on.
                restored = self._power_on(location)
                return False, failure + ("" if restored else "; port may still be OFF: replug the TI's USB")
        return True, f"{self.method} cycled hub {location[0]} port {location[1]}"

    def _run_one(self, command: list[str]) -> str | None:
        try:
            result = self._run(command, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as error:
            return f"{' '.join(command)}: {error}"
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip().splitlines()
            return f"{' '.join(command)}: exit {result.returncode} {detail[-1:]}"
        return None

    def power_on_commands(self, location: tuple[str, str]) -> list[str]:
        hub, port = location
        if self.method == "uhubctl":
            return [*self.sudo, "uhubctl", "-l", hub, "-p", port, "-a", "on"]
        return [*self.sudo, "sh", "-c", f"echo 0 > {sysfs_port_disable(hub, port)}"]

    def _power_on(self, location: tuple[str, str], tries: int = 3) -> bool:
        for attempt in range(tries):
            if self._run_one(self.power_on_commands(location)) is None:
                return True
            if attempt + 1 < tries:
                self._sleep(1.0)
        return False


class SwitchingMonitor:
    """The TI capture monitor, or a stand-in until the TI is up.

    Has the parts of ``IWR6843CaptureMonitor`` the recorder uses:
    ``notify_trigger``, ``capture_for_shot``, ``port``, ``trigger_input_active``
    and ``stop``. Sequence numbers keep counting across the hand-over.

    A capture without the TI is handed out ``hold_s`` after its trigger, about
    when the TI's dump would have finished: the radar worker then waits for the
    clip check (1.5 s) and the OPS243's dump (1.8 s) as it does with the TI,
    instead of giving up on the OPS before its dump has arrived.
    """

    def __init__(
        self,
        *,
        debounce_s: float = 0.1,
        hold_s: float = 2.5,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._lock = threading.Condition()
        self._monitor = None
        # (due on the monotonic clock, capture)
        self._standin: deque[tuple[float, IWR6843Capture]] = deque()
        self.hold_s = hold_s
        self._sequence = 0
        self._offset = 0
        self._last_edge = 0.0
        self._last_trigger_mono: float | None = None
        self._debounce_s = debounce_s
        self._clock = clock
        self._stopped = False
        self.on_stop: Callable[[], None] | None = None

    @property
    def live(self) -> bool:
        """Whether the TI itself is taking the triggers."""
        return self._monitor is not None

    @property
    def port(self) -> str:
        """The TI's port, or what stands in for it."""
        monitor = self._monitor
        return monitor.port if monitor is not None else "(TI not started)"

    @property
    def trigger_input_active(self) -> bool | None:
        monitor = self._monitor
        return None if monitor is None else monitor.trigger_input_active

    def seconds_since_trigger(self) -> float | None:
        """How long ago the last swing came, or None before the first."""
        last = self._last_trigger_mono
        return None if last is None else self._clock() - last

    def attach(self, monitor) -> bool:
        """Hand the triggers to a started TI monitor; False once stopped."""
        with self._lock:
            if self._stopped:
                return False
            self._offset = self._sequence
            self._monitor = monitor
            self._lock.notify_all()
        return True

    def notify_trigger(self, timestamp: float | None = None) -> bool:
        """A camera trigger: to the TI when it is up, else a capture without it."""
        monitor = self._monitor
        if monitor is not None:
            accepted = monitor.notify_trigger(timestamp)
            if accepted:
                self._last_trigger_mono = self._clock()
            return accepted
        edge = time.time() if timestamp is None else float(timestamp)
        with self._lock:
            if self._stopped or edge - self._last_edge < self._debounce_s:
                return False
            self._last_edge = edge
            self._last_trigger_mono = now = self._clock()
            self._sequence += 1
            capture = IWR6843Capture(
                sequence=self._sequence,
                trigger_timestamp=edge,
                completed_timestamp=edge + self.hold_s,
                dump_duration_s=0.0,
                raw=None,
                path=None,
                error=TI_OFFLINE_ERROR,
            )
            self._standin.append((now + self.hold_s, capture))
            self._lock.notify_all()
        return True

    def capture_for_shot(self, impact_timestamp: float | None, *, timeout_s: float = 12.0):
        """Next capture: stand-in ones first, then the TI's (renumbered)."""
        deadline = self._clock() + timeout_s
        with self._lock:
            while True:
                now = self._clock()
                if self._standin and (self._standin[0][0] <= now or self._stopped):
                    return self._standin.popleft()[1]
                if not self._standin and (self._monitor is not None or self._stopped):
                    break
                due = self._standin[0][0] if self._standin else deadline
                remaining = min(deadline, due) - now
                if deadline - now <= 0:
                    return None
                self._lock.wait(max(0.01, remaining))
            monitor, offset = self._monitor, self._offset
        if monitor is None:
            return None
        capture = monitor.capture_for_shot(
            impact_timestamp, timeout_s=max(0.0, deadline - self._clock())
        )
        if capture is None or not offset:
            return capture
        sequence = capture.sequence + offset
        with self._lock:
            self._sequence = max(self._sequence, sequence)
        return dataclasses.replace(capture, sequence=sequence)

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            monitor = self._monitor
            self._lock.notify_all()
        if self.on_stop is not None:
            self.on_stop()
        if monitor is not None:
            monitor.stop()


class TiStartSupervisor(threading.Thread):
    """Starts the TI with the recovery ladder, then hands it to ``SwitchingMonitor``.

    ``detect`` finds the CLI port (None while the TI is silent); ``make_monitor``
    builds and starts (``monitor.start(armed=True)``) a capture monitor on a
    port and raises when the TI does not take the config. ``on_state`` hears
    TI_RESTARTING / TI_NEEDS_RESET / TI_OK.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        switch: SwitchingMonitor,
        *,
        detect: Callable[[], str | None],
        make_monitor: Callable[[str], object],
        power: UsbPortPower | None = None,
        on_state: Callable[[str], None] | None = None,
        log: Callable[[str], None] = print,
        soft_tries: int = 2,
        power_cycles: int = 2,
        ask_reset_after: int = 6,
        base_backoff_s: float = 3.0,
        max_backoff_s: float = 30.0,
        enumerate_s: float = 15.0,
        boot_s: float = 2.0,
        quiet_s: float = 4.0,
        fixed_port: str | None = None,
        sleep: Callable[[float], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        port_exists: Callable[[str], bool] = os.path.exists,
    ):
        super().__init__(name="ti-start", daemon=True)
        self.switch = switch
        self.detect = detect
        self.make_monitor = make_monitor
        self.power = power
        self.on_state = on_state
        self.log = log
        self.soft_tries = max(1, soft_tries)
        self.power_cycles = max(0, power_cycles)
        self.ask_reset_after = max(1, ask_reset_after)
        self.base_backoff_s = max(0.5, base_backoff_s)
        self.max_backoff_s = max(self.base_backoff_s, max_backoff_s)
        self.enumerate_s = enumerate_s
        self.boot_s = boot_s
        self.quiet_s = quiet_s
        self.fixed_port = fixed_port
        self.stop_event = threading.Event()
        self._sleep = sleep or self.stop_event.wait
        self._clock = clock
        self._port_exists = port_exists
        # What the kiosk shows meanwhile (asked on every report); the callback
        # hears each change once.
        self._state = TI_RESTARTING
        self._reported: str | None = None
        self.tries = 0
        self.cycles_done = 0
        self.last_port: str | None = fixed_port
        self.monitor = None
        switch.on_stop = self.stop_event.set

    # -- the ladder -------------------------------------------------------

    @property
    def state(self) -> str:
        """What the kiosk shows; a started TI that stopped answering asks for RESET.

        After a RESET the monitor finds ``active=0`` on the next failed swing
        and sends the whole config again (``IWR6843CaptureMonitor``).
        """
        if self._state == TI_OK and getattr(self.monitor, "lost", False):
            return TI_NEEDS_RESET
        return self._state

    def _report(self, state: str) -> None:
        self._state = state
        if state == self._reported:
            return
        self._reported = state
        if self.on_state is not None:
            try:
                self.on_state(state)
            except Exception:  # pylint: disable=broad-exception-caught
                logger.warning("TI state callback failed", exc_info=True)

    def try_start(self) -> tuple[bool, str]:
        """One soft start: find the CLI, open it, send the whole config."""
        port = self.fixed_port or self.detect()
        if not port:
            return False, "no CLI answers help on /dev/ttyUSB*"
        self.last_port = port
        try:
            monitor = self.make_monitor(port)
        except Exception as error:  # pylint: disable=broad-exception-caught
            return False, f"config on {port} failed: {error}"
        if self.stop_event.is_set() or not self.switch.attach(monitor):
            monitor.stop()
            return False, "recorder stopping"
        self.monitor = monitor
        return True, port

    def _wait_quiet(self) -> bool:
        """Hold a power cycle until no swing has come for quiet_s; False if stopping."""
        while not self.stop_event.is_set():
            since = self.switch.seconds_since_trigger()
            if since is None or since >= self.quiet_s:
                return True
            self._sleep(self.quiet_s - since)
        return False

    def _power_cycle(self) -> None:
        if not self._wait_quiet():
            return
        done, detail = self.power.cycle(self.last_port)
        self.cycles_done += 1
        self.log(f"TI radar: USB power cycle {self.cycles_done}/{self.power_cycles}: {detail}")
        if not done:
            return
        deadline = self._clock() + self.enumerate_s
        port = self.last_port
        self._sleep(self.boot_s)
        while port and not self._port_exists(port) and self._clock() < deadline:
            if self.stop_event.is_set():
                return
            self._sleep(0.5)

    def backoff_s(self, failures: int) -> float:
        """3, 6, 12, 24, 30, 30 ... seconds after the 1st, 2nd ... failure."""
        return min(self.max_backoff_s, self.base_backoff_s * 2 ** max(0, failures - 1))

    def run(self) -> None:
        started = self._clock()
        soft_in_round = 0
        while not self.stop_event.is_set():
            self.tries += 1
            ok, detail = self.try_start()
            if ok:
                took = self._clock() - started
                if self.tries > 1:
                    self.log(
                        f"TI radar answered on {detail} after {took:.0f} s "
                        f"({self.tries} tries, {self.cycles_done} power cycles); config sent"
                    )
                self._report(TI_OK)
                return
            if self.stop_event.is_set():
                return
            soft_in_round += 1
            self.log(f"TI radar start {self.tries} failed: {detail}")
            can_cycle = (
                self.power is not None
                and self.power.available
                and self.cycles_done < self.power_cycles
            )
            # RESET is asked for only once the automatic ladder is used up: the
            # TI has never started (so it is not capturing), every power cycle
            # has been tried, and ask_reset_after starts have failed. A RESET
            # while the TI records wipes its setup, so it is never asked later.
            if self.tries >= self.ask_reset_after and not can_cycle:
                if self.state != TI_NEEDS_RESET:
                    self.log(
                        "TI radar still not started: press RESET on the red radar board "
                        "(keep the case still). Camera and OPS243 swings still record."
                    )
                self._report(TI_NEEDS_RESET)
            else:
                self._report(TI_RESTARTING)
            if soft_in_round >= self.soft_tries and can_cycle:
                soft_in_round = 0
                self._power_cycle()
                continue
            self._sleep(self.backoff_s(self.tries))


__all__ = [
    "SwitchingMonitor",
    "TI_NEEDS_RESET",
    "TI_OK",
    "TI_OFFLINE_ERROR",
    "TI_RESTARTING",
    "TiStartSupervisor",
    "UsbPortPower",
    "find_usb_device",
    "split_usb_device",
    "sysfs_port_disable",
    "usb_location_of",
]
