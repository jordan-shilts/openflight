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
3. after ``ask_reset_after`` failed tries, ask for RESET on the kiosk. Meanwhile
   the CLI is probed every ``poll_s`` (``help``, nothing else): the moment a
   TI that was silent answers, the kiosk shows TI_STARTING ("don't press RESET
   again") and the full config goes out. A full soft start is still tried
   every ``max_backoff_s`` for a TI that answers ``help`` but will not start.

On a Raspberry Pi 5 step 2 is off by default: its four USB-A ports share one
VBUS switch (``GANGED_VBUS_BOARDS``), so switching the TI's port alone never
cuts the TI's power, and cutting VBUS means cutting every port, the touch
panel's too. ``auto`` therefore means no power cycle there.

Any port this process disabled is written to a small state file under the
runtime directory (``/run/openflight-recorder``) before the write, and cleared
once the port is on again; ``UsbPortPower.restore`` (on start and exit) and the
unit's ExecStartPre/ExecStopPost (``scripts/power/openflight-usb-restore``)
switch back on whatever a killed recorder left off.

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
A TI that stops answering mid-session hands them back until it is running
again, so no swing waits out a dump that is not coming.
"""

from __future__ import annotations

import dataclasses
import glob
import logging
import os
import re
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
# The TI answered (after a RESET, or on its own) and is being configured: the
# kiosk stops asking for RESET at once, and says not to press it again.
TI_STARTING = "starting"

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


# Boards whose onboard USB ports share one VBUS switch, although each root hub
# advertises per-port power switching (the xHCI's PPC bit: on the Pi 5,
# ``hcc params 0x0240fe6d`` in dmesg, bit 3 set). uhubctl's README: VBUS goes
# down only when every port on every onboard hub is off. Read from the Pi
# (2026-12-23, read-only): the TI's CP2105 is usb3-port1 and the touch panel
# (0484:5750) usb3-port2, on the same root hub.
GANGED_VBUS_BOARDS = ("Raspberry Pi 5",)


def board_model(path: str = "/proc/device-tree/model") -> str:
    try:
        with open(path, encoding="ascii", errors="replace") as handle:
            return handle.read().strip("\x00 \n")
    except OSError:
        return ""


def default_state_path() -> str | None:
    """Where a disabled port is recorded: systemd's RuntimeDirectory (under
    /run), else the user's runtime dir; None when neither is there."""
    for base, sub in (
        (os.environ.get("RUNTIME_DIRECTORY"), ""),
        (os.environ.get("XDG_RUNTIME_DIR"), "openflight"),
    ):
        if base:
            first = base.split(":")[0]
            return (
                os.path.join(first, sub, "ti-usb-port-off")
                if sub
                else os.path.join(first, "ti-usb-port-off")
            )
    return None


_SYSFS_DISABLE = re.compile(
    r"^/sys/bus/usb/devices/[0-9]+(-[0-9]+(\.[0-9]+)*)?(-0)?:1\.0/"
    r"(usb[0-9]+|[0-9]+-[0-9]+(\.[0-9]+)*)-port[0-9]+/disable$"
)


class UsbPortPower:
    """Power-cycle the USB port the TI hangs off.

    ``method``: ``uhubctl`` (needs uhubctl on PATH), ``sysfs`` (the kernel's
    ``usbN-portM/disable``, which switches VBUS only on hubs that support it),
    ``auto`` (uhubctl if installed, else sysfs) or ``off``. Both need root, so
    the commands run under ``sudo -n``: a sudo that would ask for a password
    fails at once instead of hanging the recorder.

    On a Pi 5 the TI sits on root-hub port usb3-port1 and the touch panel on
    usb3-port2; all four USB-A ports share one VBUS switch
    (``GANGED_VBUS_BOARDS``). Switching one port there only disconnects and
    re-enumerates the CP2105; it never cuts the TI's power, so ``auto`` is
    ``off`` on such a board. An explicit ``uhubctl``/``sysfs`` still runs, and
    says it only re-enumerated. Camera (CSI), OPS243 (GPIO UART) and Wi-Fi
    (SDIO) are not on USB.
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
        model: Callable[[], str] = board_model,
        state_path: str | None = "",
    ):
        if method not in ("auto", "uhubctl", "sysfs", "off"):
            raise ValueError(f"unknown power-cycle method {method!r}")
        board = model() or ""
        self.ganged = any(name in board for name in GANGED_VBUS_BOARDS)
        if method == "auto":
            if self.ganged:
                method = "off"  # no port of this board can cut the TI's power alone
            else:
                method = "uhubctl" if which("uhubctl") else "sysfs"
        self.method = method
        # "" = the default place; None = record nothing (and so cycle nothing)
        self.state_path = default_state_path() if state_path == "" else state_path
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

    # -- the record of a port left off --------------------------------------

    def state_line(self, location: tuple[str, str]) -> str:
        hub, port = location
        if self.method == "uhubctl":
            return f"uhubctl {hub} {port}"
        return f"sysfs {sysfs_port_disable(hub, port)}"

    def _record_off(self, location: tuple[str, str]) -> bool:
        if not self.state_path:
            return False
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="ascii") as handle:
                handle.write(self.state_line(location) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.state_path)
        except OSError:
            logger.warning("TI USB: cannot record the port state in %s", self.state_path)
            return False
        return True

    def _clear_record(self) -> None:
        if self.state_path:
            try:
                os.unlink(self.state_path)
            except FileNotFoundError:
                pass
            except OSError:
                logger.warning("TI USB: cannot clear %s", self.state_path, exc_info=True)

    def restore(self) -> str | None:
        """Switch on a port an earlier (killed) run left off; what was done, or None."""
        if not self.state_path:
            return None
        try:
            with open(self.state_path, encoding="ascii") as handle:
                words = handle.read().split()
        except FileNotFoundError:
            return None
        except OSError as error:
            return f"cannot read {self.state_path}: {error}"
        command = None
        if len(words) == 2 and words[0] == "sysfs" and _SYSFS_DISABLE.match(words[1]):
            command = [*self.sudo, "sh", "-c", f"echo 0 > {words[1]}"]
        elif (
            len(words) == 3
            and words[0] == "uhubctl"
            and re.fullmatch(r"[0-9]+(-[0-9]+(\.[0-9]+)*)?", words[1])
            and words[2].isdigit()
        ):
            command = [*self.sudo, "uhubctl", "-l", words[1], "-p", words[2], "-a", "on"]
        if command is None:
            self._clear_record()
            return f"ignored a malformed {self.state_path}"
        for attempt in range(3):
            failure = self._run_one(command)
            if failure is None:
                self._clear_record()
                return f"switched the TI's USB port back on ({' '.join(words)})"
            if attempt < 2:
                self._sleep(1.0)
        return f"the TI's USB port may still be OFF ({failure}): replug the TI's USB"

    def cycle(self, tty: str | None) -> tuple[bool, str]:
        """One power cycle of the TI's port; (done, what happened)."""
        if not self.available:
            return False, "power cycling is off"
        location = self._locate(tty) or self.last_location
        if location is None:
            return False, "TI's USB port not found (no CP2105 on USB)"
        self.last_location = location
        if not self._record_off(location):
            # Never switch a port off that a kill could leave off unrecorded.
            return False, f"no runtime state file ({self.state_path!r}): port not switched"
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
                if restored:
                    self._clear_record()
                return False, failure + (
                    "" if restored else "; port may still be OFF: replug the TI's USB"
                )
        self._clear_record()
        if self.ganged:
            return True, (
                f"{self.method} re-enumerated hub {location[0]} port {location[1]}"
                " (VBUS stays on: this board's USB power is ganged)"
            )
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
        self._last_edge = 0.0  # the last edge's own stamp (wall time)
        self._last_edge_mono: float | None = None
        self._last_trigger_mono: float | None = None
        self._debounce_s = debounce_s
        self._clock = clock
        self._stopped = False
        self.on_stop: Callable[[], None] | None = None

    @staticmethod
    def _takes_triggers(monitor) -> bool:
        """Whether this monitor's TI can read a swing out. One that went silent
        mid-session (``lost``) or is getting its config again after a RESET
        (``configuring``) cannot: its dump would only time out, or hold frames
        from after the swing."""
        return monitor is not None and not (
            getattr(monitor, "lost", False) or getattr(monitor, "configuring", False)
        )

    @property
    def live(self) -> bool:
        """Whether the TI itself is taking the triggers."""
        return self._takes_triggers(self._monitor)

    @property
    def capture_busy(self) -> bool:
        """Whether the TI is reading out a dump now; never while it is not up."""
        monitor = self._monitor
        return monitor is not None and bool(getattr(monitor, "capture_busy", False))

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
        # A TI still busy with a dump refuses, and ``ReadoutQueue`` keeps the swing.
        if monitor is not None and (self._takes_triggers(monitor) or self.capture_busy):
            accepted = monitor.notify_trigger(timestamp)
            if accepted:
                self._last_trigger_mono = self._clock()
            return accepted
        now = self._clock()
        edge = time.time() if timestamp is None else float(timestamp)
        with self._lock:
            # An echo is close on the monotonic clock and on the edges' own
            # stamps. Never the wall alone: a clock stepped back would refuse
            # every strike until it caught up.
            if self._stopped or (
                self._last_edge_mono is not None
                and now - self._last_edge_mono < self._debounce_s
                and 0.0 <= edge - self._last_edge < self._debounce_s
            ):
                return False
            self._last_edge_mono = now
            self._last_edge = edge
            self._last_trigger_mono = now
            self._sequence += 1
            if self._monitor is not None:
                self._offset += 1  # the TI's own count does not know this swing
            capture = IWR6843Capture(
                sequence=self._sequence,
                trigger_timestamp=edge,
                completed_timestamp=edge + self.hold_s,
                dump_duration_s=0.0,
                raw=None,
                path=None,
                error=TI_OFFLINE_ERROR,
                trigger_monotonic=now,
            )
            self._standin.append((now + self.hold_s, capture))
            self._lock.notify_all()
        return True

    def clock_moved(self) -> None:
        """The wall clock was stepped: forget the last edge, here and in the TI."""
        with self._lock:
            self._last_edge_mono = None
            monitor = self._monitor
        if monitor is not None and hasattr(monitor, "clock_moved"):
            monitor.clock_moved()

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
        probe: Callable[[str | None], str | None] | None = None,
        poll_s: float = 0.25,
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
        # While RESET is asked for: is the CLI answering now? (``help`` only)
        self.probe = probe or (lambda _hint: self.detect())
        self.poll_s = max(0.05, poll_s)
        self._last_silent = False
        self._soft_in_round = 0
        self._ladder_started = 0.0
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
        if self._state == TI_OK:
            if getattr(self.monitor, "configuring", False):
                return TI_STARTING
            if getattr(self.monitor, "lost", False):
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
        try:
            port = self.fixed_port or self.detect()
        except Exception as error:  # pylint: disable=broad-exception-caught
            # A USB dropout mid-probe (the port vanishes under pyserial) is one
            # failed try, never the end of the ladder.
            self._last_silent = True
            return False, f"probing for the CLI failed: {error!r}"
        self._last_silent = not port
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

    def _wait_for_answer(self, wait_s: float) -> bool:
        """While RESET is asked for: probe the CLI every ``poll_s`` for up to
        ``wait_s``; True (state TI_STARTING) once a TI that was silent answers.

        A TI that answered ``help`` all along (it would not start) gives no such
        edge; it gets the full soft start when ``wait_s`` is up, as before.
        """
        deadline = self._clock() + wait_s
        silent_seen = self._last_silent
        while not self.stop_event.is_set() and self._clock() < deadline:
            try:
                port = self.probe(self.fixed_port or self.last_port)
            except Exception:  # pylint: disable=broad-exception-caught
                port = None
            if not port:
                silent_seen = True
            elif silent_seen:
                self.log(f"TI radar answers on {port} again: sending the config")
                self._report(TI_STARTING)
                return True
            self._sleep(self.poll_s)
        return False

    def backoff_s(self, failures: int) -> float:
        """3, 6, 12, 24, 30, 30 ... seconds after the 1st, 2nd ... failure."""
        return min(self.max_backoff_s, self.base_backoff_s * 2 ** max(0, failures - 1))

    def run(self) -> None:
        self._ladder_started = self._clock()
        self._soft_in_round = 0
        while not self.stop_event.is_set():
            try:
                if self._step():
                    return
            except Exception as error:  # pylint: disable=broad-exception-caught
                # Nothing may end this thread before the TI is up: the kiosk
                # would show its last state for the rest of the session.
                self.log(f"TI radar start {self.tries}: unexpected error {error!r}; trying on")
                logger.warning("TI start step failed", exc_info=True)
                self._sleep(self.backoff_s(self.tries))

    def _step(self) -> bool:
        """One rung of the ladder; True when done (started, or stopping)."""
        self.tries += 1
        ok, detail = self.try_start()
        if ok:
            took = self._clock() - self._ladder_started
            if self.tries > 1:
                self.log(
                    f"TI radar answered on {detail} after {took:.0f} s "
                    f"({self.tries} tries, {self.cycles_done} power cycles); config sent"
                )
            self._report(TI_OK)
            return True
        if self.stop_event.is_set():
            return True
        self._soft_in_round += 1
        self.log(f"TI radar start {self.tries} failed: {detail}")
        can_cycle = (
            self.power is not None and self.power.available and self.cycles_done < self.power_cycles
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
        if self._soft_in_round >= self.soft_tries and can_cycle:
            self._soft_in_round = 0
            self._power_cycle()
            return False
        if self._state == TI_NEEDS_RESET:
            # Poll fast, so the ask is gone within a second or two of a RESET.
            self._wait_for_answer(self.backoff_s(self.tries))
            return False
        self._sleep(self.backoff_s(self.tries))
        return False


__all__ = [
    "SwitchingMonitor",
    "TI_NEEDS_RESET",
    "TI_OK",
    "TI_OFFLINE_ERROR",
    "TI_RESTARTING",
    "TI_STARTING",
    "TiStartSupervisor",
    "UsbPortPower",
    "board_model",
    "find_usb_device",
    "split_usb_device",
    "sysfs_port_disable",
    "usb_location_of",
]
