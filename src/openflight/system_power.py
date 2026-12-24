"""Turn the whole monitor off from the kiosk's Shut down button.

The button used to stop only the OpenFlight server. On the Pi that left the
Pi itself and the separate ``openflight-swing-recorder`` service running, so
the golfer still pulled the plug, mid-write if they were unlucky.

On a Pi started by systemd the button now stops the recorder (its clean
Ctrl-C stop, which flushes the last clip and ``radar.jsonl``), the server's own
hardware, syncs the card and runs ``systemctl poweroff``. Anywhere else (a
laptop running ``openflight-server`` by hand, ``npm run dev``) it still closes
only the app: powering off a developer's computer from a web page would be a
surprise.

The server runs as a system service, outside any login session, so polkit
does not let it power off on its own. It uses ``sudo -n`` for two exact
commands, allowed by ``scripts/power/openflight-poweroff.sudoers``; see
``docs/setup/power-off.md``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, Mapping

SYSTEM = "system"  # stop the recorder, the app, then power off the Pi
APP = "app"  # stop the app only (development machines)
MODES = (SYSTEM, APP)
MODE_ENV = "OPENFLIGHT_SHUTDOWN_MODE"

SUDO = "/usr/bin/sudo"
SYSTEMCTL = "/usr/bin/systemctl"
RECORDER_UNIT = "openflight-swing-recorder.service"

# The commands the sudoers file allows, argument for argument.
STOP_RECORDER_COMMAND = (SYSTEMCTL, "stop", RECORDER_UNIT)
START_RECORDER_COMMAND = (SYSTEMCTL, "start", RECORDER_UNIT)
POWER_OFF_COMMAND = (SYSTEMCTL, "poweroff")

# The recorder's unit gives Ctrl-C 10 s before a hard kill; allow for that.
RECORDER_STOP_TIMEOUT_S = 20.0
COMMAND_TIMEOUT_S = 10.0

Runner = Callable[..., subprocess.CompletedProcess]


def shutdown_mode(
    environ: Mapping[str, str] | None = None,
    platform: str | None = None,
    systemctl_exists: Callable[[], bool] | None = None,
) -> str:
    """``system`` on a Linux box where systemd started us, else ``app``.

    ``OPENFLIGHT_SHUTDOWN_MODE=app|system`` overrides the guess. systemd sets
    ``INVOCATION_ID`` for every process of a unit, so a server started by
    hand from a terminal is never mistaken for the kiosk service.
    """
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    override = environ.get(MODE_ENV, "").strip().lower()
    if override in MODES:
        return override
    if systemctl_exists is None:
        systemctl_exists = Path(SYSTEMCTL).exists
    if platform.startswith("linux") and environ.get("INVOCATION_ID") and systemctl_exists():
        return SYSTEM
    return APP


def _sudo(command: tuple[str, ...]) -> list[str]:
    return [SUDO, "-n", *command]


def can_power_off(run: Runner = subprocess.run) -> bool:
    """Whether ``sudo -n systemctl poweroff`` would run without a password.

    ``sudo -l <command>`` checks the rule without running the command, so
    the screen can say "not set up" before anything has been stopped.
    """
    try:
        result = run(
            [SUDO, "-n", "-l", *POWER_OFF_COMMAND],
            capture_output=True,
            timeout=COMMAND_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def recorder_running(run: Runner = subprocess.run) -> bool:
    """Whether the swing recorder service is up (no privileges needed)."""
    try:
        result = run(
            [SYSTEMCTL, "is-active", "--quiet", RECORDER_UNIT],
            capture_output=True,
            timeout=COMMAND_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def stop_recorder(run: Runner = subprocess.run) -> bool:
    """Stop the recorder and wait for it; True when it is down (or never ran).

    ``systemctl stop`` returns once the unit has stopped: the recorder gets
    SIGINT (its KillSignal), finishes its ``finally`` block, waits for its
    pending fsyncs and exits, or systemd kills it after TimeoutStopSec.
    """
    if not recorder_running(run):
        return True
    try:
        result = run(
            _sudo(STOP_RECORDER_COMMAND),
            capture_output=True,
            timeout=RECORDER_STOP_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def start_recorder(run: Runner = subprocess.run) -> bool:
    """Start the recorder again (a refused power-off must not leave it stopped)."""
    try:
        result = run(
            _sudo(START_RECORDER_COMMAND),
            capture_output=True,
            timeout=COMMAND_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def power_off(run: Runner = subprocess.run) -> bool:
    """Ask systemd to power off; True when the request was accepted."""
    try:
        result = run(
            _sudo(POWER_OFF_COMMAND),
            capture_output=True,
            timeout=COMMAND_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0
