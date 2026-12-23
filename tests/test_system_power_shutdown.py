"""Shut down powers the monitor off on the Pi; every subprocess here is mocked."""

import subprocess

from openflight import system_power


class Recorder:
    """A fake subprocess.run: records argv, answers with scripted return codes."""

    def __init__(self, codes=None, raises=None):
        self.calls = []
        self.codes = codes or {}
        self.raises = raises

    def __call__(self, argv, **kwargs):
        self.calls.append((tuple(argv), kwargs))
        if self.raises is not None:
            raise self.raises
        for prefix, code in self.codes.items():
            if tuple(argv[: len(prefix)]) == prefix:
                return subprocess.CompletedProcess(argv, code)
        return subprocess.CompletedProcess(argv, 0)


def test_shutdown_mode_is_system_only_under_systemd_on_linux():
    yes = lambda: True  # noqa: E731
    assert system_power.shutdown_mode({"INVOCATION_ID": "x"}, "linux", yes) == "system"
    assert system_power.shutdown_mode({}, "linux", yes) == "app"
    assert system_power.shutdown_mode({"INVOCATION_ID": "x"}, "darwin", yes) == "app"
    assert system_power.shutdown_mode({"INVOCATION_ID": "x"}, "linux", lambda: False) == "app"


def test_shutdown_mode_env_override_wins():
    env = {"INVOCATION_ID": "x", "OPENFLIGHT_SHUTDOWN_MODE": "app"}
    assert system_power.shutdown_mode(env, "linux", lambda: True) == "app"
    env = {"OPENFLIGHT_SHUTDOWN_MODE": "SYSTEM"}
    assert system_power.shutdown_mode(env, "darwin", lambda: True) == "system"
    env = {"OPENFLIGHT_SHUTDOWN_MODE": "reboot", "INVOCATION_ID": "x"}
    assert system_power.shutdown_mode(env, "linux", lambda: True) == "system"


def test_shutdown_power_off_uses_exact_sudoers_command():
    run = Recorder()
    assert system_power.power_off(run) is True
    assert run.calls[0][0] == ("/usr/bin/sudo", "-n", "/usr/bin/systemctl", "poweroff")


def test_shutdown_power_off_reports_refusal_and_errors():
    assert system_power.power_off(Recorder(codes={("/usr/bin/sudo",): 1})) is False
    assert system_power.power_off(Recorder(raises=FileNotFoundError())) is False
    assert system_power.power_off(Recorder(raises=subprocess.TimeoutExpired("x", 1))) is False


def test_shutdown_can_power_off_checks_without_running():
    run = Recorder()
    assert system_power.can_power_off(run) is True
    assert run.calls[0][0] == ("/usr/bin/sudo", "-n", "-l", "/usr/bin/systemctl", "poweroff")
    assert system_power.can_power_off(Recorder(codes={("/usr/bin/sudo",): 1})) is False


def test_shutdown_stop_recorder_waits_for_systemctl_stop():
    run = Recorder()
    assert system_power.stop_recorder(run) is True
    argvs = [call[0] for call in run.calls]
    assert argvs == [
        ("/usr/bin/systemctl", "is-active", "--quiet", "openflight-swing-recorder.service"),
        (
            "/usr/bin/sudo",
            "-n",
            "/usr/bin/systemctl",
            "stop",
            "openflight-swing-recorder.service",
        ),
    ]
    # Longer than the unit's 10 s TimeoutStopSec, so systemd decides, not us.
    assert run.calls[1][1]["timeout"] > 10


def test_shutdown_stop_recorder_skips_a_stopped_recorder():
    run = Recorder(codes={("/usr/bin/systemctl", "is-active"): 3})
    assert system_power.stop_recorder(run) is True
    assert len(run.calls) == 1


def test_shutdown_stop_recorder_reports_failure():
    run = Recorder(codes={("/usr/bin/sudo",): 1})
    assert system_power.stop_recorder(run) is False
