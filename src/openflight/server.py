"""
WebSocket server for OpenFlight UI.

Provides real-time shot data to the web frontend via Flask-SocketIO.
"""

import json
import logging
import math
import os
import queue
import random
import signal
import statistics
import sys
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, List, Optional

from flask import Flask, Response, jsonify, request, send_file, send_from_directory
from flask_cors import CORS

from . import clock_sync as pi_clock, shots_site, system_power
from .ballistics import (
    display_trajectory,
    is_putt,
    putt_roll_distance_ft,
    resolve_launch,
    simulate,
)
from .ble.protocol import (
    FEATURES as PHONE_FEATURES,
    build_club_event,
    build_power_status_event,
    build_profiles_event,
    build_session_cleared_event,
    build_shot_deleted_event,
    build_shot_processing_event,
    encode_shot_event,
    stable_shot_event_id,
)
from .club_memory import load_saved_club, save_club
from .clubs import ClubType
from .clubs.physics import (
    PUTT_SIMULATION_DEFAULTS,
    SHOT_SIMULATION_DEFAULTS,
    get_club_physics,
    get_club_simulation_profile,
)
from .d_plane import estimate_club_delivery
from .deleted_shots import DeletedShots, deleted_shots_path, shot_moment
from .durable import wait_for_sync
from .history import CloudCopy, load_history
from .hotspot import read_hotspot
from .launch_monitor import SPIN_CONFIDENCE_HIGH, SPIN_CONFIDENCE_RELIABLE, Shot, summarize_shots
from .local_origin import is_local_request
from .measure_reasons import fill_shot_reasons
from .measured_shot import ClubDelivery, parse_measured_shot
from .measuring_status import (
    MEASURING,
    MISSED as MEASURING_MISSED,
    NO_RADAR as MEASURING_NO_RADAR,
    OFFLINE,
    READY,
    MeasuringStatus,
    parse_report as parse_measuring_report,
)
from .ops243 import (
    UART_BAUD_COMMANDS,
    Direction,
    OPS243Radar,
    SpeedReading,
    set_show_raw_readings,
)
from .phone_catch_up import PhoneShotCache, normalize_last_event_id, select_catch_up
from .phone_link import phone_link
from .phone_orientation import (
    PhoneOrientationMeasurement,
    PhoneOrientationValidationError,
    load_phone_orientation_calibration,
    save_phone_orientation_calibration,
)
from .player_bag import apply_bags, club_in_bag
from .power import SUPPORTED_BATTERY_PROVIDERS, PowerMonitor, PowerStatus
from .practice_records import PracticeRecords, RecordRefused, practice_path
from .profiles import ORIGIN_MONITOR, ProfileStore, clean_profile_name, looks_like_stand_in
from .request_origin import is_from_this_device
from .rig_setup import CAMERA_AIMED_STATUSES, RigSetupError, RigSetupStore
from .rolling_buffer.monitor import estimate_carry_with_spin, get_optimal_spin_for_ball_speed
from .selection_history import MAX_SWING_AGE_S, SelectionHistory
from .session_logger import get_session_logger, init_session_logger, log_session_error
from .shot_corrections import ShotCorrections, shot_corrections_path
from .shot_stream import SSE_MIMETYPE, ShotStreamBroker, ShotStreamFull
from .sim import (
    IncompleteShotError,
    PlayerState as SimPlayerState,
    PlayerUpdate,
    ShotAck,
    SimError,
    build_connectors,
    initial_shot_counter,
    load_sim_config,
    resolve_shot,
)
from .sim.transport import SHOT_WAITING
from .speed_correction import correct_ball_speed
from .spin_estimate import calculated_spin_rpm, club_anchored_spin_rpm
from .startup_status import StartupStatusReporter, configured_startup_components
from .status_led import (
    StatusLight,
    check_pin as check_status_led_pin,
    create_status_light,
)
from .storage_watch import StorageWatch
from .swing_speed import SwingSpeedEvent
from .trusted_phones import (
    CODE_LIFETIME_S,
    COOKIE_MAX_AGE_S,
    COOKIE_NAME,
    GuardedSocketIO,
    TrustedPhones,
    guard_http,
    is_owner,
    refusal,
    trusted_phones_path,
)
from .web_delivery import init_web_delivery

# Configure logging
logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIST_DIR = REPO_ROOT / "ui" / "dist"
FRONTEND_SOURCE_DIR = REPO_ROOT / "ui"


app = Flask(__name__, static_folder=str(FRONTEND_DIST_DIR), static_url_path="")
CORS(app)
init_web_delivery(app)
guard_http(app, lambda: get_trusted_phones())  # pylint: disable=unnecessary-lambda
socketio = GuardedSocketIO(
    app,
    cors_allowed_origins="*",
    async_mode="threading",
    phones=lambda: get_trusted_phones(),  # pylint: disable=unnecessary-lambda
)

# Global state
monitor = None
power_monitor: Optional[PowerMonitor] = None
storage_watch: Optional[StorageWatch] = None
battery_provider: str | None = None
mock_mode: bool = False
debug_mode: bool = False
mock_swing_speed_mode: bool = False
debug_log_file = None
debug_log_path: Optional[Path] = None
# Created lazily so importing the server (in tests, in tooling) never writes
# to the real config directory.
profile_store: Optional[ProfileStore] = None


def get_profile_store() -> ProfileStore:
    """The profile roster. Single source of truth for the active selection."""
    global profile_store  # pylint: disable=global-statement
    if profile_store is None:
        profile_store = ProfileStore()
    return profile_store


trusted_phones: TrustedPhones | None = None
_trusted_phones_lock = threading.Lock()


def get_trusted_phones() -> TrustedPhones:
    """The owner's own phones, kept beside the profile roster."""
    global trusted_phones  # pylint: disable=global-statement
    path = trusted_phones_path(get_profile_store().path)
    with _trusted_phones_lock:
        if trusted_phones is None or trusted_phones.path != path:
            trusted_phones = TrustedPhones(path)
        return trusted_phones


rig_setup_store: RigSetupStore | None = None


def get_rig_setup_store() -> RigSetupStore:
    """Saved rig setups. Single source of truth for where the ball is."""
    global rig_setup_store  # pylint: disable=global-statement
    if rig_setup_store is None:
        rig_setup_store = RigSetupStore(Path.home() / ".config" / "openflight" / "rig-setups.json")
    return rig_setup_store


TRAINING_IMPLEMENT_LABELS = {
    "driver": "Driver",
    "superspeed-light": "SuperSpeed Light",
    "superspeed-medium": "SuperSpeed Medium",
    "superspeed-heavy": "SuperSpeed Heavy",
    "speed-stick-light": "SuperSpeed Light",
    "speed-stick-medium": "SuperSpeed Medium",
    "speed-stick-heavy": "SuperSpeed Heavy",
    "stack": "Stack",
    "stack-0g": "Stack 0g",
    "stack-60g": "Stack 60g",
    "stack-100g": "Stack 100g",
    "stack-120g": "Stack 120g",
    "stack-160g": "Stack 160g",
    "stack-180g": "Stack 180g",
    "stack-200g": "Stack 200g",
    "stack-220g": "Stack 220g",
    "stack-240g": "Stack 240g",
    "stack-260g": "Stack 260g",
    "stack-280g": "Stack 280g",
    "stack-300g": "Stack 300g",
    "rypstick": "Rypstick",
    "rypstick-0w": "Rypstick 0 Weights",
    "rypstick-1w": "Rypstick 1 Weight",
    "rypstick-2w": "Rypstick 2 Weights",
    "rypstick-3w": "Rypstick 3 Weights",
    "rypstick-3w-cw": "Rypstick 3 Weights + Counterweight",
    "custom": "Custom",
}

# K-LD7 angle radars (vertical = launch angle, horizontal = club path)
kld7_vertical = None
kld7_horizontal = None

# TI IWR6843 L3 rolling-buffer capture + LCMF-v1 launch angle.
iwr6843_runtime = None
iwr6843_runtime_config: dict = {"enabled": False}
camera_capture_runtime = None
camera_capture_config: dict = {"enabled": False}
# The swing recorder's camera preview (scripts/hardware-test/camera_motion_capture.py
# --preview-port): the recorder owns the camera, so the Camera tab shows its frames.
recorder_camera_url: str | None = None
RECORDER_CAMERA_TIMEOUT_S = 2.0
# Setup's "Square & level" asks the recorder every second (it averages a
# moment of frames); setting the straight line takes it a little longer.
RECORDER_AIM_TIMEOUT_S = 3.0
RECORDER_AIM_SET_TIMEOUT_S = 6.0
camera_replay_manager = None
camera_reference_ball_tracker = None
camera_ball_flight_reference_tracker = None
PHONE_ORIENTATION_CALIBRATION_PATH = (
    Path.home() / ".config" / "openflight" / "iwr6843_phone_orientation.json"
)
_iwr6843_calibration_lock = threading.Lock()

# Optional LIS3DH/LSM6DS3 enclosure orientation used to compensate TI mount tilt.
inclinometer_service = None
inclinometer_runtime_config: dict = {"enabled": False}

# Ballistic model toggle. Shot carry comes from the physics simulator whenever
# a vertical launch angle is available. Operators can explicitly disable it;
# missing launch inputs always fall back to the legacy table estimator.
ballistics_enabled: bool = True

# Simulator connectors (optional). Populated in main() from config/sim.json +
# CLI flags; shots fan out to every connected connector. Player/club state is
# shared across all of them.
sim_connectors: List = []
# Seed the shot counter from the clock so ShotNumber strictly increases across
# server restarts. Some sims (e.g. OpenGolfSim's Developer API) reject any
# ShotNumber <= the highest they've seen, and that counter persists across
# reconnects — a per-run reset to 1 would get every shot dropped. Uses epoch
# *seconds* (see initial_shot_counter): epoch millis overflow GSPro's 32-bit
# ShotNumber field and every shot comes back 501 "Bad format".
sim_player_state = SimPlayerState(shot_counter=initial_shot_counter())

# Optional Bluetooth Low Energy publisher for the iOS app.
ble_publisher = None
air_meter = None  # AirMeter: the latest Govee reading, stamped on every shot

# Optional front-panel status light (--status-led-gpio). None when not asked
# for, or when the GPIO could not be driven. Each source below reports its own
# readiness; the light shows the worst (see status_led.StatusLight).
status_light: Optional[StatusLight] = None
STATUS_SOURCE_MONITOR = "monitor"  # the OPS243 capture loop, mock or swing-speed monitor
STATUS_SOURCE_IWR6843 = "iwr6843"  # the TI dump that follows the same sound edge
STATUS_SOURCE_RECORDER = "recorder"  # the swing recorder feeding a --mock kiosk


def _report_status_light(source: str, state: str) -> None:
    """Tell the status light what ``source`` is doing, when a light is fitted."""
    if status_light is not None:
        status_light.report(source, state)


def on_capture_readiness(state: str) -> None:
    """The OPS243 capture loop is listening, measuring, or not listening."""
    _report_status_light(STATUS_SOURCE_MONITOR, state)


def on_iwr6843_status(state: str) -> None:
    """The IWR6843 is armed, dumping a swing, or not accepting edges."""
    _report_status_light(STATUS_SOURCE_IWR6843, state)


# One Pi-owned selection is shared by the browser UI and every phone/tablet.
# Monitors start on driver until ``_restore_saved_club`` applies the last pick,
# and successful changes update this value atomically before being fanned out
# over all enabled transports.
active_club = ClubType.DRIVER
# True while the club in play is one the simulator named, not a pick made here.
active_club_from_sim = False
club_selection_lock = threading.Lock()

# Network shot delivery for phone apps. Always available: it exposes the same
# shots the browser UI already broadcasts over WebSocket, so it adds no reach
# beyond the existing HTTP server.
shot_stream = ShotStreamBroker()

# The exact bytes last sent per shot, so a reconnecting phone's catch-up
# (BLE and network alike) replays what it would have received live.
phone_shot_cache = PhoneShotCache()

shutdown_lock = threading.Lock()
shutdown_cleanup_started = False
# systemd took the power-off: its SIGTERM is all that is left to wait for.
power_off_accepted = threading.Event()
# A Shut down accepted and on its way (a double tap, or REST and socket at once,
# must not start a second one, nor an "app" exit under a power-off).
shutdown_requested: Optional[str] = None
# How long a power-off waits for a swing that started after the tap.
SWING_FINISH_WAIT_S = 15.0
# How long an accepted power-off may take before it counts as not happening.
POWER_OFF_GRACE_S = 20.0
# One active hardware job plus two waiting shots is enough for normal golf
# cadence without allowing a stuck peripheral to consume memory indefinitely.
_SHOT_ENRICHMENT_QUEUE_CAPACITY = 2
_SHOT_ENRICHMENT_DEADLINE_S = 20.0
# Active hardware work, the two queued jobs, and one overflow result. If more
# shots arrive, fail the oldest optional enrichment closed so OPS finalization
# can keep advancing without retaining an unbounded number of full Shot objects.
_SHOT_FINALIZATION_CAPACITY = _SHOT_ENRICHMENT_QUEUE_CAPACITY + 2
shot_enrichment_queue: queue.Queue[tuple[Shot, str, float | None]] = queue.Queue(
    maxsize=_SHOT_ENRICHMENT_QUEUE_CAPACITY
)
shot_enrichment_task = None
shot_enrichment_task_lock = threading.Lock()
_shot_sequence_number = 0
_shot_sequence_lock = threading.Lock()
_shot_callback_lock = threading.Lock()
_shot_finalization_lock = threading.Lock()
_shot_finalization_condition = threading.Condition(_shot_finalization_lock)
_shot_finalization_order: deque[int] = deque()
_shot_finalization_registered: dict[int, "_RegisteredShotFinalization"] = {}
_shot_finalization_ready: dict[int, "_PendingShotFinalization"] = {}
_shot_finalization_running = False
_shot_finalization_worker: threading.Thread | None = None
# The last shot written to the session log (shots are finalized in order).
_shot_logged_number = 0
# How long a recorder's post waits for its shot to be on the card. Under the
# recorder's own 3 s timeout, so a slow card never reads as a missing kiosk.
SHOT_SAVE_WAIT_S = 2.0


@dataclass(frozen=True)
class _ShotEnrichmentResult:
    """Optional hardware outputs needed by required shot finalization."""

    iwr6843_ms: float | None = None
    kld7_ms: float | None = None
    camera_capture_ms: float | None = None
    camera_analysis_ms: float | None = None
    # Why optional hardware was skipped for this shot (``deadline``,
    # ``capacity``, ``queue_full``, ``worker_unavailable``); None when it ran.
    skipped_reason: str | None = None


@dataclass(frozen=True)
class _PendingShotFinalization:
    """A completed enrichment waiting for its detection-order publication turn."""

    shot: Shot
    emit_event: str
    initial_ui_ms: float | None
    enrichment: _ShotEnrichmentResult


@dataclass(frozen=True)
class _RegisteredShotFinalization:
    """OPS-only fallback retained until optional enrichment reaches its deadline."""

    shot: Shot
    emit_event: str
    initial_ui_ms: float | None
    deadline_monotonic: float | None


def _assign_shot_number(shot: Shot) -> None:
    """Give a shot one stable session identity before any async work starts."""
    global _shot_sequence_number  # pylint: disable=global-statement

    with _shot_sequence_lock:
        if shot.shot_number is None:
            _shot_sequence_number += 1
            shot.shot_number = _shot_sequence_number
        else:
            _shot_sequence_number = max(_shot_sequence_number, shot.shot_number)


def _reset_shot_sequence() -> None:
    """Start shot identities at one for a newly started logging session."""
    global _shot_sequence_number  # pylint: disable=global-statement
    global _shot_finalization_running  # pylint: disable=global-statement
    global _shot_logged_number  # pylint: disable=global-statement

    with _shot_sequence_lock:
        _shot_sequence_number = 0
    with _shot_finalization_condition:
        _shot_logged_number = 0
        _shot_finalization_order.clear()
        _shot_finalization_registered.clear()
        _shot_finalization_ready.clear()
        _shot_finalization_running = False
        _shot_finalization_condition.notify_all()


def _note_shot_logged(shot: Shot) -> None:
    """Let a post waiting in ``_wait_until_saved`` go on."""
    global _shot_logged_number  # pylint: disable=global-statement

    if shot.shot_number is None:
        return
    with _shot_finalization_condition:
        _shot_logged_number = max(_shot_logged_number, shot.shot_number)
        _shot_finalization_condition.notify_all()


def _wait_until_saved(shot_number: int | None, timeout_s: float) -> bool:
    """Wait until a shot is in the session log and the log is on the card."""
    if shot_number is None:  # nothing listens for shots, so nothing logs them
        return True
    give_up_at = time.monotonic() + timeout_s

    def _done() -> bool:
        return _shot_logged_number >= shot_number or not (
            shot_number in _shot_finalization_registered or _shot_finalization_running
        )

    with _shot_finalization_condition:
        _shot_finalization_condition.wait_for(_done, timeout=timeout_s)
        logged = _shot_logged_number >= shot_number
    return logged and wait_for_sync(max(0.0, give_up_at - time.monotonic()))


def _register_shot_for_finalization(
    shot: Shot,
    *,
    emit_event: str = "shot_update",
    initial_ui_ms: float | None = None,
    needs_watchdog: bool = False,
) -> None:
    """Record callback order and the bounded OPS-only fallback for a shot."""
    if shot.shot_number is None:
        raise ValueError("shot must have a stable number before registration")
    with _shot_finalization_condition:
        if shot.shot_number in _shot_finalization_registered:
            raise ValueError(f"shot #{shot.shot_number} is already registered")
        _shot_finalization_order.append(shot.shot_number)
        _shot_finalization_registered[shot.shot_number] = _RegisteredShotFinalization(
            shot=shot,
            emit_event=emit_event,
            initial_ui_ms=initial_ui_ms,
            deadline_monotonic=(
                time.monotonic() + _SHOT_ENRICHMENT_DEADLINE_S if needs_watchdog else None
            ),
        )
        _ensure_shot_finalization_worker_locked()
        _shot_finalization_condition.notify_all()


def _ensure_shot_finalization_worker_locked() -> None:
    """Start the exclusive finalization worker; caller holds the condition lock."""
    global _shot_finalization_worker  # pylint: disable=global-statement

    if _shot_finalization_worker is not None and _shot_finalization_worker.is_alive():
        return
    _shot_finalization_worker = threading.Thread(
        target=_shot_finalization_worker_loop,
        name="shot-finalization",
        daemon=True,
    )
    _shot_finalization_worker.start()


def _shot_finalization_worker_loop() -> None:
    """Exclusively finalize ready, overdue, or capacity-evicted shots in order."""
    global _shot_finalization_running  # pylint: disable=global-statement
    global _shot_finalization_worker  # pylint: disable=global-statement

    current_thread = threading.current_thread()
    try:
        while True:
            with _shot_finalization_condition:
                while True:
                    if not _shot_finalization_order:
                        _shot_finalization_running = False
                        if _shot_finalization_worker is current_thread:
                            _shot_finalization_worker = None
                        _shot_finalization_condition.notify_all()
                        return

                    next_shot_number = _shot_finalization_order[0]
                    registered = _shot_finalization_registered[next_shot_number]
                    pending = _shot_finalization_ready.get(next_shot_number)
                    deadline_expired = (
                        registered.deadline_monotonic is not None
                        and time.monotonic() >= registered.deadline_monotonic
                    )
                    over_capacity = len(_shot_finalization_order) > _SHOT_FINALIZATION_CAPACITY
                    if pending is not None or deadline_expired or over_capacity:
                        _shot_finalization_order.popleft()
                        del _shot_finalization_registered[next_shot_number]
                        _shot_finalization_ready.pop(next_shot_number, None)
                        _shot_finalization_running = True
                        _shot_finalization_condition.notify_all()
                        break

                    _shot_finalization_running = False
                    wait_timeout_s = None
                    if registered.deadline_monotonic is not None:
                        wait_timeout_s = max(
                            0.0,
                            registered.deadline_monotonic - time.monotonic(),
                        )
                    _shot_finalization_condition.wait(timeout=wait_timeout_s)

            if pending is None:
                reason = "deadline" if deadline_expired else "coordinator capacity"
                logger.warning(
                    "[SERVER] Shot #%d optional enrichment exceeded %s; finalizing OPS-only",
                    next_shot_number,
                    reason,
                )
                pending = _PendingShotFinalization(
                    shot=registered.shot,
                    emit_event=registered.emit_event,
                    initial_ui_ms=registered.initial_ui_ms,
                    enrichment=_ShotEnrichmentResult(
                        skipped_reason="deadline" if deadline_expired else "capacity"
                    ),
                )
            elif pending.shot is not registered.shot:
                for shot_field in fields(Shot):
                    setattr(
                        registered.shot,
                        shot_field.name,
                        getattr(pending.shot, shot_field.name),
                    )
                pending = replace(pending, shot=registered.shot)

            try:
                _finalize_shot_detected(
                    pending.shot,
                    emit_event=pending.emit_event,
                    initial_ui_ms=pending.initial_ui_ms,
                    enrichment=pending.enrichment,
                )
            except Exception as error:  # pylint: disable=broad-exception-caught
                logger.error(
                    "[SERVER] Ordered shot finalization failed: %s",
                    error,
                    exc_info=True,
                )
                log_session_error(
                    "Ordered shot finalization failed",
                    component="server",
                    context={
                        "stage": "ordered_finalization",
                        "shot_number": pending.shot.shot_number,
                        "ball_speed_mph": pending.shot.ball_speed_mph,
                    },
                    exc=error,
                )
            finally:
                with _shot_finalization_condition:
                    _shot_finalization_running = False
                    _shot_finalization_condition.notify_all()
    finally:
        with _shot_finalization_condition:
            _shot_finalization_running = False
            if _shot_finalization_worker is current_thread:
                _shot_finalization_worker = None
            _shot_finalization_condition.notify_all()


def _shot_number_for_log(shot: Shot, session_log) -> int:
    """Use detection identity, retaining compatibility for direct helper calls."""
    if shot.shot_number is not None:
        return shot.shot_number
    return session_log.stats.get("shots_detected", 0) + 1


def _run_shutdown_step(name: str, callback) -> None:
    """Run one shutdown step without preventing later hardware cleanup."""
    started = time.monotonic()
    try:
        callback()
    except Exception:
        logger.warning("[SERVER] Shutdown cleanup failed during %s", name, exc_info=True)
    finally:
        elapsed_ms = (time.monotonic() - started) * 1000
        logger.info("[SERVER] Shutdown step %s completed in %.1fms", name, elapsed_ms)


def _cleanup_hardware_for_shutdown() -> bool:
    """Stop hardware resources and report whether this caller owned cleanup."""
    global shutdown_cleanup_started  # pylint: disable=global-statement

    with shutdown_lock:
        if shutdown_cleanup_started:
            logger.info("[SERVER] Shutdown cleanup already started")
            return False
        shutdown_cleanup_started = True

    # First: the golfer must stop swinging as soon as shutdown begins.
    if status_light is not None:
        _run_shutdown_step("status light off", status_light.close)
    if kld7_vertical:
        _run_shutdown_step("K-LD7 vertical stop", kld7_vertical.stop)
    if kld7_horizontal:
        _run_shutdown_step("K-LD7 horizontal stop", kld7_horizontal.stop)
    if inclinometer_service:
        _run_shutdown_step("inclinometer stop", inclinometer_service.stop)
    if iwr6843_runtime:
        _run_shutdown_step("IWR6843 stop", iwr6843_runtime.stop)
    if power_monitor:
        _run_shutdown_step("battery monitor stop", power_monitor.stop)
    if storage_watch:
        _run_shutdown_step("storage watch stop", storage_watch.stop)
    if camera_capture_runtime:
        _run_shutdown_step("camera capture stop", camera_capture_runtime.stop)
    if ble_publisher:
        _run_shutdown_step("BLE publisher stop", ble_publisher.stop)

    # Before the monitor ends the session log: a shot still waiting for a
    # simulator is noted there.
    for connector in sim_connectors:
        _run_shutdown_step(f"simulator connector stop ({connector.name})", connector.stop)

    _run_shutdown_step("launch monitor stop", stop_monitor)

    return True


def _shutdown_process_after_delay(delay_s: float = 0.5) -> None:
    """Give the HTTP/WebSocket response time to flush, then clean up and exit."""
    time.sleep(delay_s)
    if not _cleanup_hardware_for_shutdown():
        return
    logger.info("[SERVER] Goodbye")
    os._exit(0)


def _stop_swing_recorder() -> None:
    if not system_power.stop_recorder():
        logger.warning("[SERVER] Swing recorder did not stop cleanly; powering off anyway")


def _power_off_after_delay(delay_s: float = 0.5) -> None:
    """Turn the whole monitor off: recorder, this server's hardware, sync, poweroff.

    The recorder goes first so its last clip and ``radar.jsonl`` line are on
    the card before anything else stops. A power-off that does not happen
    (cleanup already started elsewhere, systemd refuses it, it fails, or the
    machine is still up POWER_OFF_GRACE_S after systemd accepted it) never
    leaves the monitor dead: the recorder it stopped is started again and
    the Shut down latch is cleared. Once this server's hardware is stopped it
    exits non-zero, and the openflight unit's ``Restart=on-failure`` brings
    the app back instead of leaving a dead screen.
    """
    time.sleep(delay_s)
    with shutdown_lock:
        cleanup_started = shutdown_cleanup_started
    if cleanup_started:
        logger.info("[SERVER] Shutdown cleanup already started; not powering off")
        _recover_from_power_off(recorder_was_running=False, hardware_stopped=False)
        return
    logger.info("[SERVER] Turning the monitor off")
    recorder_was_running = False
    hardware_stopped = False
    try:
        # A swing may have started between the tap and now: let its clip and
        # radar line be written before the recorder gets its stop.
        deadline = time.monotonic() + SWING_FINISH_WAIT_S
        while _swing_in_progress() and time.monotonic() < deadline:
            time.sleep(0.2)
        recorder_was_running = system_power.recorder_running()
        _run_shutdown_step("swing recorder stop", _stop_swing_recorder)
        if not _cleanup_hardware_for_shutdown():
            logger.warning("[SERVER] Shutdown cleanup already started elsewhere; not powering off")
            _recover_from_power_off(recorder_was_running, hardware_stopped=False)
            return
        hardware_stopped = True
        _run_shutdown_step("disk sync", os.sync)
        if system_power.power_off():
            logger.info("[SERVER] Power-off accepted; systemd stops the rest")
            # Its SIGTERM may end this process now (_exit_on_sigterm).
            power_off_accepted.set()
            _wait_for_power_off()
            logger.error(
                "[SERVER] Still running %.0f s after the power-off was accepted",
                POWER_OFF_GRACE_S,
            )
        else:
            logger.error("[SERVER] systemctl poweroff was refused")
    except Exception:  # pylint: disable=broad-except
        logger.exception("[SERVER] Power-off failed")
    _recover_from_power_off(recorder_was_running, hardware_stopped=hardware_stopped)


def _wait_for_power_off() -> None:
    """Wait for systemd to stop this process; returning means it did not."""
    time.sleep(POWER_OFF_GRACE_S)


def _recover_from_power_off(recorder_was_running: bool, *, hardware_stopped: bool) -> None:
    """A power-off that did not happen: recorder back on, latch cleared, app restarted."""
    global shutdown_requested  # pylint: disable=global-statement
    if recorder_was_running and not system_power.start_recorder():
        # systemd restarts this app, but nothing restarts the recorder it stopped
        logger.error("[SERVER] Could not start the swing recorder again")
    with shutdown_lock:
        shutdown_requested = None
    if hardware_stopped:
        logger.error("[SERVER] The monitor did not power off; exiting so the app restarts")
        os._exit(1)


def _swing_in_progress() -> bool:
    """The recorder is still reading or measuring a swing: its "measuring" state,
    and a Ready that came before that swing's result (``pending``)."""
    status = measuring_status.snapshot()
    return status.get("state") == MEASURING or bool(status.get("pending"))


def _shutdown_info() -> dict:
    mode = system_power.shutdown_mode()
    return {"mode": mode, "swing_in_progress": _swing_in_progress()}


def _begin_shutdown(target: str | None, *, force: bool = False) -> tuple[dict, int]:
    """Validate a Shut down request and start it; returns (body, HTTP status).

    ``target`` is ``system`` (power the monitor off) or ``app`` (stop this
    server only); None means what this machine does by default. A swing the
    recorder is still measuring blocks it unless ``force``: its clip and radar
    line are written when the measurement ends.
    """
    mode = system_power.shutdown_mode()
    # Powering the Pi off needs an explicit "system": an old cached UI (or
    # any request) without a target only closes the app.
    target = target or system_power.APP
    if target not in system_power.MODES:
        return {"error": "bad_target", "message": "target must be system or app"}, 400
    if target == system_power.SYSTEM and mode != system_power.SYSTEM:
        return {
            "error": "power_off_unavailable",
            "message": "This computer was not started by the OpenFlight service",
        }, 409
    if _swing_in_progress() and not force:
        return {
            "error": "swing_in_progress",
            "message": "A swing is still being measured",
        }, 409
    if target == system_power.SYSTEM and not system_power.can_power_off():
        return {
            "error": "power_off_not_allowed",
            "message": "sudo does not allow systemctl poweroff; see docs/setup/power-off.md",
        }, 503
    global shutdown_requested  # pylint: disable=global-statement
    with shutdown_lock:
        already = shutdown_requested
        if already is None:
            shutdown_requested = target
    if already is not None:
        status = "powering_off" if already == system_power.SYSTEM else "shutting_down"
        return {"status": status, "target": already, "already": True}, 200
    if target == system_power.SYSTEM:
        threading.Thread(target=_power_off_after_delay, daemon=True).start()
        return {"status": "powering_off", "target": target}, 200
    threading.Thread(target=_shutdown_process_after_delay, daemon=True).start()
    return {"status": "shutting_down", "target": target}, 200


def _shut_down_on_sigterm(_signum, _frame) -> None:
    """Clean up when told to end, as systemd does by signalling every process.

    Python's default is to end on the spot: no session end in the log, and no
    line for a shot still waiting for a simulator. The work runs in a thread
    because the interrupted code may hold a lock that the cleanup needs.
    """
    threading.Thread(target=_exit_on_sigterm, daemon=True).start()


def _exit_on_sigterm() -> None:
    _shutdown_process_after_delay(0)
    # Still here: a shutdown was already under way. It ends the process itself,
    # except after a power-off, which leaves that to this signal.
    power_off_accepted.wait()
    os._exit(0)


# Max smash factor adjustment in degrees (clamped to prevent floor-dependence)
_MAX_SMASH_ADJ_LOW = -3.0  # max degrees to subtract for thin/toe hits
_MAX_SMASH_ADJ_HIGH = 2.0  # max degrees to add for high-face hits

# Degrees of launch angle change per 0.01 smash factor unit
_SMASH_DEG_PER_HUNDREDTH_LOW = 0.4  # below optimal (thin hits penalized more)
_SMASH_DEG_PER_HUNDREDTH_HIGH = 0.2  # above optimal

# Spin rate adjustment: degrees per 500 rpm deviation from optimal
_SPIN_DEG_PER_500RPM = 0.3
# Max spin adjustment in degrees (clamped like smash)
_MAX_SPIN_ADJ = 2.0

# Radar launch sanity guard. These windows are intentionally wide:
# they are meant to catch obvious K-LD7 false positives, not to micromanage
# normal shot-to-shot variation or mishits.
_RADAR_SANITY_LOW_CONF_BONUS_DEG = 5.0


def _react_app_dir() -> Path:
    """Return the best available directory containing the React index file."""
    candidates = [
        Path(app.static_folder) if app.static_folder else FRONTEND_DIST_DIR,
        FRONTEND_DIST_DIR,
        FRONTEND_SOURCE_DIR,
    ]
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    return candidates[0]


def estimate_launch_angle(
    club: ClubType,
    ball_speed_mph: float,
    club_speed_mph: Optional[float] = None,
    spin_rpm: Optional[float] = None,
) -> tuple:
    """
    Estimate launch angle from club type, ball speed, and optional smash/spin data.

    Uses TrackMan averages as baseline, then adjusts for:
    - Ball speed deviation from club average
    - Smash factor deviation from optimal (if club_speed provided)
    - Spin rate deviation from optimal (if spin_rpm provided)

    Returns (vertical_angle, confidence).
    """
    physics = get_club_physics(club)
    if club is ClubType.PUTTER:
        # The full-swing model and its 5 degree floor would turn a putt into a chip.
        return (physics.optimal_launch_deg, 0.2)

    # Slower than average → higher launch, faster → lower launch
    speed_delta = ball_speed_mph - physics.average_ball_speed_mph
    adjustment = -speed_delta * physics.launch_deg_per_mph

    confidence = 0.2

    # Smash factor adjustment: compare actual smash to optimal for this club
    if club_speed_mph is not None and club_speed_mph > 0:
        smash_factor = ball_speed_mph / club_speed_mph
        smash_delta = smash_factor - physics.optimal_smash

        if smash_delta < 0:
            smash_adj = max(_MAX_SMASH_ADJ_LOW, smash_delta * 100 * _SMASH_DEG_PER_HUNDREDTH_LOW)
        else:
            smash_adj = min(_MAX_SMASH_ADJ_HIGH, smash_delta * 100 * _SMASH_DEG_PER_HUNDREDTH_HIGH)
        adjustment += smash_adj

        confidence = 0.35

    # Spin rate adjustment: compare actual spin to optimal for this club/speed
    if spin_rpm is not None and spin_rpm > 0:
        optimal_spin = get_optimal_spin_for_ball_speed(ball_speed_mph, club)
        spin_delta = spin_rpm - optimal_spin
        spin_adj = (spin_delta / 500.0) * _SPIN_DEG_PER_500RPM
        spin_adj = max(-_MAX_SPIN_ADJ, min(_MAX_SPIN_ADJ, spin_adj))
        adjustment += spin_adj

        if confidence >= 0.35:
            confidence = 0.5
        else:
            confidence = 0.35

    launch_angle = max(5.0, round(physics.optimal_launch_deg + adjustment, 1))

    return (launch_angle, confidence)


def _radar_launch_base_delta_deg(club: ClubType) -> float:
    """Return a conservative club-family window for radar launch sanity checks."""
    if club in {ClubType.PW, ClubType.GW, ClubType.SW, ClubType.LW}:
        return 22.0
    if club in {ClubType.IRON_6, ClubType.IRON_7, ClubType.IRON_8, ClubType.IRON_9}:
        return 20.0
    return 18.0


def radar_launch_is_plausible(
    radar_angle_deg: Optional[float],
    club: ClubType,
    ball_speed_mph: float,
    club_speed_mph: Optional[float] = None,
    spin_rpm: Optional[float] = None,
) -> tuple[bool, dict]:
    """Check whether a radar launch angle is plausible for the shot profile.

    This is a wide guardrail meant to reject only obvious radar outliers. When
    the selected club is unknown or the angle is missing, we skip the guard.
    """
    if radar_angle_deg is None or club in {None, ClubType.UNKNOWN} or ball_speed_mph <= 0:
        return True, {
            "skipped": True,
            "expected_launch_deg": None,
            "allowed_delta_deg": None,
            "delta_deg": None,
        }

    expected_launch_deg, estimate_conf = estimate_launch_angle(
        club,
        ball_speed_mph,
        club_speed_mph=club_speed_mph,
        spin_rpm=spin_rpm,
    )
    allowed_delta_deg = (
        _radar_launch_base_delta_deg(club)
        + (1.0 - estimate_conf) * _RADAR_SANITY_LOW_CONF_BONUS_DEG
    )
    delta_deg = abs(radar_angle_deg - expected_launch_deg)
    if radar_angle_deg <= expected_launch_deg:
        plausible = 0.0 <= radar_angle_deg <= 45.0
    else:
        plausible = delta_deg <= allowed_delta_deg

    return plausible, {
        "skipped": False,
        "expected_launch_deg": round(expected_launch_deg, 1),
        "allowed_delta_deg": round(allowed_delta_deg, 1),
        "delta_deg": round(delta_deg, 1),
    }


def _vertical_soft_launch_lane_deg(club: ClubType) -> tuple[float, float]:
    """Return broad club-family lanes for low-confidence vertical radar candidates."""
    if club == ClubType.DRIVER:
        return (4.0, 22.0)
    if club in {ClubType.WOOD_3, ClubType.WOOD_5, ClubType.WOOD_7}:
        return (5.0, 24.0)
    if club in {ClubType.HYBRID_3, ClubType.HYBRID_5, ClubType.HYBRID_7, ClubType.HYBRID_9}:
        return (6.0, 26.0)
    if club in {ClubType.IRON_2, ClubType.IRON_3, ClubType.IRON_4, ClubType.IRON_5}:
        return (5.0, 25.0)
    if club in {ClubType.IRON_6, ClubType.IRON_7, ClubType.IRON_8, ClubType.IRON_9}:
        return (7.0, 28.0)
    if club in {ClubType.PW, ClubType.GW, ClubType.SW, ClubType.LW}:
        return (10.0, 45.0)
    return (5.0, 35.0)


def _select_vertical_radar_launch(kld7_angle, shot: Shot) -> tuple[bool, dict]:
    """Decide whether a vertical K-LD7 candidate should set the shot launch angle.

    High-confidence candidates keep the existing production behavior. Marginal
    candidates get a stricter second pass: they must agree with the launch
    estimator, sit inside a club-family lane, and avoid very long frame spans
    that often indicate clutter rather than the ball transit. Very low
    confidence candidates are still rejected, but near-threshold candidates
    that pass every other guard are allowed through so the UI can show them as
    low-confidence radar measurements instead of silently replacing them with
    the launch estimator.
    """
    details = {
        "accepted": False,
        "selection_reason": "no_candidate",
        "acceptance_path": None,
        "strict_min_confidence": _MIN_VERTICAL_RADAR_CONFIDENCE,
        "soft_min_confidence": _MIN_VERTICAL_SOFT_RADAR_CONFIDENCE,
        "low_confidence_min_confidence": _MIN_VERTICAL_LOW_CONFIDENCE_RADAR_CONFIDENCE,
        "soft_allowed_delta_deg": _VERTICAL_SOFT_ESTIMATE_DELTA_DEG,
        "soft_max_frame_count": _VERTICAL_SOFT_MAX_FRAME_COUNT,
    }
    if not kld7_angle or kld7_angle.vertical_deg is None:
        return False, details

    if _VERTICAL_RADAR_GATE_BYPASS:
        details["accepted"] = True
        details["selection_reason"] = "gate_bypassed"
        details["acceptance_path"] = "bypass"
        return True, details

    radar_angle_deg = kld7_angle.vertical_deg
    plausible, guard_details = radar_launch_is_plausible(
        radar_angle_deg=radar_angle_deg,
        club=shot.club,
        ball_speed_mph=shot.ball_speed_mph,
        club_speed_mph=shot.club_speed_mph,
        spin_rpm=shot.spin_rpm,
    )
    details.update(guard_details)
    if not plausible:
        details["selection_reason"] = "implausible_launch"
        return False, details

    if kld7_angle.confidence >= _MIN_VERTICAL_RADAR_CONFIDENCE:
        details["accepted"] = True
        details["selection_reason"] = "strict_accept"
        details["acceptance_path"] = "strict"
        return True, details

    if kld7_angle.confidence < _MIN_VERTICAL_LOW_CONFIDENCE_RADAR_CONFIDENCE:
        details["selection_reason"] = "low_confidence"
        return False, details

    if guard_details.get("skipped"):
        details["selection_reason"] = "soft_guard_unavailable"
        return False, details

    lane_min, lane_max = _vertical_soft_launch_lane_deg(shot.club)
    details["soft_lane_min_deg"] = lane_min
    details["soft_lane_max_deg"] = lane_max
    if radar_angle_deg < lane_min or radar_angle_deg > lane_max:
        details["accepted"] = True
        details["selection_reason"] = "marginal_accept:outside_soft_lane"
        details["acceptance_path"] = "marginal"
        return True, details

    delta_deg = guard_details.get("delta_deg")
    if delta_deg is None or delta_deg > _VERTICAL_SOFT_ESTIMATE_DELTA_DEG:
        details["accepted"] = True
        details["selection_reason"] = "marginal_accept:estimator_delta_too_large"
        details["acceptance_path"] = "marginal"
        return True, details

    if kld7_angle.num_frames <= 0:
        details["selection_reason"] = "no_candidate_frames"
        return False, details

    if (
        kld7_angle.num_frames > _VERTICAL_SOFT_MAX_FRAME_COUNT
        and delta_deg > _VERTICAL_SOFT_TIGHT_DELTA_FOR_LONG_FRAME_DEG
    ):
        details["accepted"] = True
        details["selection_reason"] = "marginal_accept:suspicious_frame_span"
        details["acceptance_path"] = "marginal"
        return True, details

    details["accepted"] = True
    if kld7_angle.confidence >= _MIN_VERTICAL_SOFT_RADAR_CONFIDENCE:
        details["selection_reason"] = "soft_accept"
        details["acceptance_path"] = "soft"
    else:
        details["selection_reason"] = "low_confidence_accept"
        details["acceptance_path"] = "low_confidence"
    return True, details


def _select_horizontal_radar_launch(kld7_angle, horizontal_limit: float) -> tuple[bool, dict]:
    """Decide whether a horizontal K-LD7 candidate should set the shot angle."""
    soft_limit = min(_HORIZONTAL_SOFT_ANGLE_LIMIT_DEG, max(horizontal_limit, 0.0))
    details = {
        "accepted": False,
        "selection_reason": "no_candidate",
        "acceptance_path": None,
        "horizontal_limit_deg": horizontal_limit,
        "strict_min_confidence": _MIN_HORIZONTAL_RADAR_CONFIDENCE,
        "soft_min_confidence": _MIN_HORIZONTAL_SOFT_RADAR_CONFIDENCE,
        "soft_angle_limit_deg": soft_limit,
        "soft_max_frame_count": _HORIZONTAL_SOFT_MAX_FRAME_COUNT,
        "near_limit_min_confidence": _HORIZONTAL_NEAR_LIMIT_MIN_CONFIDENCE,
        "near_limit_max_frame_count": _HORIZONTAL_NEAR_LIMIT_MAX_FRAMES,
    }
    if not kld7_angle or kld7_angle.horizontal_deg is None:
        return False, details

    abs_angle = abs(kld7_angle.horizontal_deg)
    if abs_angle > horizontal_limit:
        details["selection_reason"] = "outside_horizontal_limit"
        return False, details

    near_limit_angle = horizontal_limit * _HORIZONTAL_NEAR_LIMIT_FRACTION
    if (
        abs_angle >= near_limit_angle
        and kld7_angle.num_frames <= _HORIZONTAL_NEAR_LIMIT_MAX_FRAMES
        and kld7_angle.confidence < _HORIZONTAL_NEAR_LIMIT_MIN_CONFIDENCE
    ):
        details["selection_reason"] = "weak_near_limit"
        details["near_limit_angle_deg"] = round(near_limit_angle, 1)
        return False, details

    if kld7_angle.confidence >= _MIN_HORIZONTAL_RADAR_CONFIDENCE:
        details["accepted"] = True
        details["selection_reason"] = "strict_accept"
        details["acceptance_path"] = "strict"
        return True, details

    if kld7_angle.confidence < _MIN_HORIZONTAL_SOFT_RADAR_CONFIDENCE:
        details["selection_reason"] = "low_confidence"
        return False, details

    if abs_angle > soft_limit:
        details["selection_reason"] = "outside_soft_lane"
        return False, details

    if kld7_angle.num_frames <= 0:
        details["selection_reason"] = "no_candidate_frames"
        return False, details

    if kld7_angle.num_frames > _HORIZONTAL_SOFT_MAX_FRAME_COUNT:
        details["selection_reason"] = "suspicious_frame_span"
        return False, details

    details["accepted"] = True
    details["selection_reason"] = "soft_accept"
    details["acceptance_path"] = "soft"
    return True, details


def _ensure_user_facing_launch_angles(shot: Shot) -> None:
    """Provide a vertical estimate without inventing a horizontal measurement."""
    estimated: tuple[float, float] | None = None

    if shot.launch_angle_vertical is None:
        estimated = estimate_launch_angle(
            shot.club,
            shot.ball_speed_mph,
            club_speed_mph=shot.club_speed_mph,
            spin_rpm=shot.spin_rpm,
        )
        shot.launch_angle_vertical = estimated[0]
        shot.launch_angle_confidence = estimated[1]
        shot.launch_angle_vertical_confidence = estimated[1]
        shot.launch_angle_vertical_source = "estimated"
        shot.angle_source = "estimated"
        logger.info(
            "[SERVER] Angle source: estimated (%.1f°, conf=%.0f%%)",
            estimated[0],
            estimated[1] * 100,
        )

    if shot.launch_angle_horizontal is None:
        camera_capture_enabled = bool(camera_capture_config.get("enabled"))
        # The swing recorder measures direction with its camera: a missing one was
        # not seen, and 0.0 would pass it off as dead straight (2026-12-19, 15 of 41).
        recorder_shot = shot.mode == MEASURED_SHOT_MODE
        if iwr6843_runtime is not None or camera_capture_enabled or recorder_shot:
            logger.info("[SERVER] Horizontal angle unavailable; no measured trajectory")
            return
        # Preserve the legacy neutral estimate for installations that have no
        # horizontal-capable TI/camera pipeline at all.
        shot.launch_angle_horizontal = 0.0
        if shot.launch_angle_horizontal_confidence is None:
            if estimated is None:
                estimated = estimate_launch_angle(
                    shot.club,
                    shot.ball_speed_mph,
                    club_speed_mph=shot.club_speed_mph,
                    spin_rpm=shot.spin_rpm,
                )
            shot.launch_angle_horizontal_confidence = estimated[1]
        shot.launch_angle_horizontal_source = "estimated"
        if shot.angle_source is None:
            shot.angle_source = "estimated"
        logger.info("[SERVER] Horizontal angle source: neutral estimate (0.0°)")


# K-LD7 produces ~34 RADC frames/sec at 3 Mbaud. With buffer_seconds=6
# the steady-state buffer is ~204 frames. If the snapshot at shot time
# is dramatically less than that, the radar's stream rate dropped.
# Surface as WARN so cabling/USB issues are visible without a replay.
_KLD7_FRAME_HZ = 34.0
_KLD7_BUFFER_SECONDS = 6.0
_KLD7_BUFFER_UNDERFILL_FRAC = 0.5
_KLD7_POST_SHOT_CAPTURE_DELAY_S = 0.18
_MIN_VERTICAL_RADAR_CONFIDENCE = 0.80
_MIN_VERTICAL_SOFT_RADAR_CONFIDENCE = 0.68
_MIN_VERTICAL_LOW_CONFIDENCE_RADAR_CONFIDENCE = 0.65
# Test-mode escape hatch (--kld7-vertical-raw): when True,
# _select_vertical_radar_launch accepts ANY vertical radar candidate and skips
# every guard, so the UI shows the radar's launch angle for every shot the
# estimator produces. Default False leaves production behavior unchanged.
_VERTICAL_RADAR_GATE_BYPASS = False
# Display confidence for radar measurements that pass the physics guard but
# trip a soft consistency guard (club lane / estimator delta / frame span):
# shown as radar with a single confidence dot (<0.4) instead of silently
# being replaced by the club estimate.
_VERTICAL_MARGINAL_DISPLAY_CONFIDENCE = 0.38
_VERTICAL_SOFT_ESTIMATE_DELTA_DEG = 4.5
_VERTICAL_SOFT_MAX_FRAME_COUNT = 40
_VERTICAL_SOFT_TIGHT_DELTA_FOR_LONG_FRAME_DEG = 2.0
_MIN_HORIZONTAL_RADAR_CONFIDENCE = 0.40
_MIN_HORIZONTAL_SOFT_RADAR_CONFIDENCE = 0.30
_HORIZONTAL_SOFT_ANGLE_LIMIT_DEG = 5.0
_HORIZONTAL_SOFT_MAX_FRAME_COUNT = 40
_HORIZONTAL_NEAR_LIMIT_FRACTION = 0.80
_HORIZONTAL_NEAR_LIMIT_MAX_FRAMES = 2
_HORIZONTAL_NEAR_LIMIT_MIN_CONFIDENCE = 0.80


def _maybe_wait_for_kld7_post_shot_frames(shot_timestamp: float) -> None:
    """Let the K-LD7 stream collect post-impact RADC frames for extraction.

    TrackMan test logs showed immediate snapshots ending at or just before
    the OPS impact timestamp, leaving the configured post-shot extraction
    window empty. Wait only until the bounded target time; if processing is
    already past that point, this adds no latency.
    """
    target_time = shot_timestamp + _KLD7_POST_SHOT_CAPTURE_DELAY_S
    delay_s = target_time - time.time()
    if delay_s <= 0:
        return
    logger.info(
        "[SERVER] Waiting %.0fms for post-impact K-LD7 RADC frames",
        delay_s * 1000.0,
    )
    time.sleep(delay_s)


def _warn_if_kld7_buffer_underfilled(orientation: str, frame_count: int) -> None:
    """Log a WARNING when the K-LD7 ring-buffer snapshot is far below
    the expected steady-state size at shot time.
    """
    expected = int(_KLD7_FRAME_HZ * _KLD7_BUFFER_SECONDS)
    if expected <= 0 or frame_count <= 0:
        return
    if frame_count < expected * _KLD7_BUFFER_UNDERFILL_FRAC:
        logger.warning(
            "[SERVER] K-LD7 %s buffer underfilled: %d/%d frames (%.0f%%) — "
            "stream rate dropped, check USB cabling and contention.",
            orientation,
            frame_count,
            expected,
            100.0 * frame_count / expected,
        )


def _kld7_angle_log_payload(
    angle,
    axis_field: str,
    selection_details: Optional[dict] = None,
) -> Optional[dict]:
    """Build the compact K-LD7 angle payload used in session logs."""
    if angle is None:
        return None

    payload = {
        axis_field: getattr(angle, axis_field),
        "confidence": angle.confidence,
        "detection_class": angle.detection_class,
        "magnitude": angle.magnitude,
        "num_frames": angle.num_frames,
        "frames_examined": angle.frames_examined,
        "frames_available": angle.frames_available,
        "frames_ignored_stale": angle.frames_ignored_stale,
    }
    radc_selection = getattr(angle, "radc_selection", None)
    if radc_selection:
        payload["radc_selection"] = radc_selection
    if selection_details:
        payload.update(selection_details)
    return payload


def _session_start_config() -> dict:
    """Return hardware configuration recorded at session start."""
    config = radar_config.copy()
    config["iwr6843"] = dict(iwr6843_runtime_config)
    config["camera_capture"] = dict(camera_capture_config)
    config["inclinometer"] = dict(inclinometer_runtime_config)
    config["power"] = {
        "enabled": battery_provider is not None,
        "provider": battery_provider,
    }
    return config


ball_speed_correction_enabled = False
ball_speed_correction_distance_ft = 5.5
ball_speed_correction_ball_above_radar_ft = -4.0 / 12.0
calculated_spin_enabled = False
# Which calculated-spin model --calculated-spin uses: "kinematic" or "club-anchored".
SPIN_MODEL_KINEMATIC = "kinematic"
SPIN_MODEL_CLUB_ANCHORED = "club-anchored"
spin_model = SPIN_MODEL_KINEMATIC
# --max-single-channel-spread: a single-channel vertical launch whose two
# channels disagreed by more than this many degrees is withheld (None = off).
single_channel_max_spread_deg: float | None = None
# Derive a spin axis for drivers, woods and hybrids too. Off by default: an
# off-centre strike on those clubs tilts the axis as much as the D-plane does
# (gear effect), and nothing measures strike location. See openflight.d_plane.
wood_spin_axis_enabled = False


def _has_club_data(shot: Shot) -> bool:
    """Whether anything measured the club: its speed, path or attack angle."""
    return any(
        value is not None
        for value in (
            shot.club_speed_mph,
            shot.club_path_deg,
            shot.club_angle_deg,
            shot.experimental_fused_club_path_deg,
            shot.experimental_fused_attack_angle_deg,
        )
    )


def shot_to_dict(shot: Shot) -> dict:
    """Return the UI shot schema with display-oriented rounding."""
    data = shot.to_dict()
    for log_only_field in ("mode", "readings", "readings_count"):
        data.pop(log_only_field)
    if shot.mode == MEASURED_SHOT_MODE and not _has_club_data(shot):
        # The one mode the UI lays out differently: a measured swing without
        # club data shows on Live as one row of five tiles. With club speed or
        # a camera club delivery it gets the full grid, like an OPS shot.
        data["mode"] = shot.mode
    for field, digits in {
        "ball_speed_mph": 1,
        "ball_speed_raw_mph": 1,
        "club_speed_mph": 1,
        "smash_factor": 2,
        "estimated_carry_yards": None,
        "spin_rpm": None,
        "spin_rpm_measured": None,
        "spin_confidence": 2,
        "spin_multipath_fade_hz": 2,
        "spin_snr": 2,
        "spin_modulation_depth": 4,
        "spin_peak_freq_hz": 2,
        "spin_candidate_rpm": None,
        "spin_seam_cycles": 2,
        "spin_phase_rpm": None,
        "spin_phase_snr": 2,
        "spin_phase_agreement_pct": 1,
        "carry_spin_adjusted": None,
        "roll_distance_ft": 1,
    }.items():
        if data[field] is not None:
            data[field] = round(data[field], digits) if digits is not None else round(data[field])
    data["carry_range"] = [round(value) for value in data["carry_range"]]
    data["trajectory"] = shot.trajectory
    return data


@app.route("/")
def index():
    """Serve the React app."""
    return send_from_directory(_react_app_dir(), "index.html")


@app.route("/display", strict_slashes=False)
def display():
    """Serve the React app for TV display mode."""
    return send_from_directory(_react_app_dir(), "index.html")


@app.route("/api/calibration/iwr6843/orientation", methods=["GET", "POST"])
def api_iwr6843_orientation_calibration():
    """Read or apply a gravity-referenced phone measurement to TI mount tilt."""
    if iwr6843_runtime is None:
        return {"error": "TI IWR6843 radar is not enabled"}, 409

    if request.method == "GET":
        return {
            "status": "ready",
            "configured_iwr_tilt_deg": round(math.degrees(iwr6843_runtime.calibration.tilt_rad), 4),
            "azimuth_offset_deg": round(iwr6843_runtime.azimuth_offset_deg, 4),
            "calibration": iwr6843_runtime_config.get("phone_orientation_calibration"),
        }

    return apply_iwr6843_orientation_calibration(request.get_json(silent=True))


def apply_iwr6843_orientation_calibration(payload):  # pylint: disable=too-many-return-statements
    """Validate, persist, and activate one phone orientation measurement."""
    if iwr6843_runtime is None:
        return {"error": "TI IWR6843 radar is not enabled"}, 409

    try:
        measurement = PhoneOrientationMeasurement.from_payload(payload)
    except PhoneOrientationValidationError as error:
        return {"error": str(error)}, 400

    enclosure_pitch_deg = None
    if inclinometer_service is not None:
        try:
            selection = inclinometer_service.wait_for_stable(timeout_s=2.0)
        except Exception as error:  # pylint: disable=broad-exception-caught
            logger.warning("[SERVER] Enclosure sensor failed during phone calibration: %s", error)
            return {"error": "Could not read the enclosure sensor; try again"}, 409
        if selection.snapshot is None:
            return {
                "error": (
                    "The enclosure sensor is not stable "
                    f"({selection.status}); keep the rig still and try again"
                )
            }, 409
        enclosure_pitch_deg = float(selection.snapshot.calibrated_pitch_deg)

    configured_tilt_deg = measurement.mount_tilt_deg - (enclosure_pitch_deg or 0.0)
    if not -45.0 <= configured_tilt_deg <= 45.0:
        return {"error": "Derived TI-to-enclosure tilt is outside the supported range"}, 400

    record = {
        "schema_version": 1,
        "source": "ios_companion",
        "configured_iwr_tilt_deg": configured_tilt_deg,
        "enclosure_pitch_deg": enclosure_pitch_deg,
        "azimuth_offset_deg": iwr6843_runtime.azimuth_offset_deg,
        "measurement": measurement.to_dict(),
        "applied_at": datetime.now().astimezone().isoformat(),
    }

    try:
        with _iwr6843_calibration_lock:
            save_phone_orientation_calibration(record, PHONE_ORIENTATION_CALIBRATION_PATH)
            calibration_meta = dict(iwr6843_runtime.calibration.meta)
            calibration_meta["phone_orientation_calibration"] = record
            iwr6843_runtime.calibration = replace(
                iwr6843_runtime.calibration,
                tilt_rad=math.radians(configured_tilt_deg),
                meta=calibration_meta,
            )
            iwr6843_runtime_config.update(
                {
                    "tilt_deg": configured_tilt_deg,
                    "tilt_source": "ios_companion",
                    "phone_orientation_calibration": record,
                }
            )
    except OSError as error:
        logger.warning("[SERVER] Failed to persist phone orientation: %s", error, exc_info=True)
        return {"error": "OpenFlight could not save the calibration"}, 500

    session_logger = get_session_logger()
    if session_logger:
        session_logger.log_config_change(
            {"iwr6843": dict(iwr6843_runtime_config)},
            source="ios_companion",
        )
    response = {
        "status": "applied",
        "persistent": True,
        "measured_mount_tilt_deg": measurement.mount_tilt_deg,
        "enclosure_pitch_deg": enclosure_pitch_deg,
        "configured_iwr_tilt_deg": configured_tilt_deg,
        "roll_deg": measurement.roll_deg,
        "azimuth_offset_deg": iwr6843_runtime.azimuth_offset_deg,
    }
    socketio.emit("iwr6843_orientation_calibrated", response)
    logger.info(
        "[SERVER] Applied iOS phone calibration: measured tilt %.3fdeg, "
        "enclosure pitch %s, configured TI tilt %.3fdeg",
        measurement.mount_tilt_deg,
        f"{enclosure_pitch_deg:.3f}deg" if enclosure_pitch_deg is not None else "not enabled",
        configured_tilt_deg,
    )
    return response, 200


def apply_club_selection(payload):
    """Set the club used to tag and process future shots."""
    global active_club, active_club_from_sim  # pylint: disable=global-statement
    if not isinstance(payload, dict):
        return {"error": "Club selection must be a JSON object"}, 400
    club_name = payload.get("club")
    try:
        club = ClubType(club_name)
    except (TypeError, ValueError):
        valid = ", ".join(item.value for item in ClubType if item is not ClubType.UNKNOWN)
        return {"error": f"Unknown club; choose one of: {valid}"}, 400
    if club is ClubType.UNKNOWN:
        return {"error": "Unknown is not a selectable club"}, 400

    with club_selection_lock:
        # Without a monitor (startup, or tests) the selection is still recorded
        # and broadcast, as the Socket.IO handler always did; the monitor picks
        # up later changes once it exists.
        if monitor is not None:
            try:
                monitor.set_club(club)
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("[SERVER] Failed to set club to %s", club.value)
                return {"error": "OpenFlight could not change the club"}, 500
        active_club = club
        active_club_from_sim = False
        response = {"status": "applied", "club": club.value}
        _broadcast_club_selection(club)
        # Only a pick made here is remembered: a simulator moving to the putter
        # on a green should not decide what the next session starts on.
        save_club(club)
    logger.info("[SERVER] Club changed to %s", club.value)
    return response, 200


def _restore_saved_club() -> None:
    """Start on the club picked last time instead of Driver."""
    global active_club  # pylint: disable=global-statement
    saved = load_saved_club()
    if saved is None or monitor is None:
        return
    # Where the monitor keeps a history, the saved club also stands for the time
    # before this start: a swing made just before a restart is posted after it.
    restore = getattr(monitor, "restore_club", monitor.set_club)
    with club_selection_lock:
        try:
            restore(saved)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("[SERVER] Could not restore the saved club %s", saved.value)
            return
        active_club = saved
    _share_club_with_sims(saved)
    logger.info("[SERVER] Restored the saved club: %s", saved.value)


def _club_at_swing(age_s: float) -> ClubType:
    """The club in play ``age_s`` seconds ago, when the ball was hit."""
    club_at = getattr(monitor, "club_at", None)
    if club_at is not None:
        return club_at(age_s)
    with club_selection_lock:
        return active_club


def current_club_selection(_payload=None):
    """Return the Pi-owned club without changing monitor state."""
    with club_selection_lock:
        club_value = active_club.value
    return {"status": "current", "club": club_value}, 200


def _share_player_with_sims() -> None:
    """Pass who is playing (the active profile) to the simulator connectors."""
    try:
        name = get_profile_store().get_active().name
    except Exception:  # pylint: disable=broad-exception-caught
        logger.warning("[SERVER] No active profile to share with simulators", exc_info=True)
        return
    for connector in sim_connectors:
        share = getattr(connector, "share_player", None)
        if share is not None:
            share(name)


# The last player name a simulator gave and what the monitor made of it, for
# the screen: {"target", "name", "followed", "reason"}; reason is "stand_in"
# (Practice, Guest, an empty name) or "unknown" (no profile has that name).
# None until a simulator names someone. Kept for this run only.
last_sim_player: Optional[dict] = None
# Socket events run side by side, so a double tap must not add a player twice.
_add_profile_lock = threading.Lock()
_profiles_emit_lock = threading.Lock()
_training_implement_lock = threading.Lock()


def _sim_player_hint() -> Optional[dict]:
    """The simulator's last player name when it was not followed, else None."""
    if last_sim_player is None or last_sim_player["followed"]:
        return None
    return dict(last_sim_player)


def _follow_sim_player(target: str, name: Optional[str]) -> None:
    """Make the profile the simulator named the active one, when there is one.

    The game and the monitor show the same player, as they do the same club,
    so in a round every shot goes to the game's current player. A simulator
    never adds a profile: a placeholder name (GSPro's range sends "Practice"),
    an empty one, or a name nobody on the roster has keeps the last real
    player, and the screen says so. Names match without regard to case.
    """
    global last_sim_player  # pylint: disable=global-statement
    store = get_profile_store()
    cleaned = (name or "").strip()
    match = store.sim_player_match(cleaned)
    if match is None:
        reason = "stand_in" if looks_like_stand_in(cleaned) else "unknown"
        logger.info(
            "[sim] ← %s player %r not followed (%s); shots stay with %s",
            target,
            cleaned,
            "a stand-in name" if reason == "stand_in" else "no profile by that name",
            store.get_active().name,
        )
        state = {"target": target, "name": cleaned, "followed": False, "reason": reason}
    else:
        state = {"target": target, "name": match.name, "followed": True, "reason": None}
    # The screen only says something when a name was not followed, so a
    # followed name that is already the active player sends nothing.
    hint_before = _sim_player_hint()
    last_sim_player = state
    changed = _sim_player_hint() != hint_before
    if match is not None and store.get_active().id != match.id:
        store.set_active(match.id)
        logger.info("[sim] ← %s player: %s", target, match.name)
        changed = True
    if changed:
        _emit_profiles()


def _share_club_with_sims(club: ClubType) -> None:
    """Pass the club in play to the simulator connectors (see GSProCodec.share_club)."""
    for connector in sim_connectors:
        share = getattr(connector, "share_club", None)
        if share is not None:
            share(club)


def _club_data(club: ClubType) -> dict:
    """The club in play for the screens, and whether the simulator named it."""
    return {"club": club.value, **({"from_sim": True} if active_club_from_sim else {})}


def _broadcast_club_selection(club: ClubType) -> None:
    """Fan one authoritative club update out over every active transport."""
    club_data = _club_data(club)
    _share_club_with_sims(club)
    try:
        socketio.emit("club_changed", club_data)
    except Exception:  # pylint: disable=broad-exception-caught
        logger.warning("[SERVER] Failed to broadcast club over WebSocket", exc_info=True)
    try:
        shot_stream.publish_club(club.value)
    except Exception:  # pylint: disable=broad-exception-caught
        logger.warning("[SERVER] Failed to broadcast club over network stream", exc_info=True)
    if ble_publisher is not None:
        try:
            ble_publisher.publish_club(club.value)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.warning("[SERVER] Failed to broadcast club over BLE", exc_info=True)


def dispatch_phone_control_command(command_type, payload):
    """Route a BLE phone command through the Socket.IO operations.

    Each command calls the same function its Socket.IO counterpart does, so the
    kiosk and every other client see identical broadcasts.

    BLE has no authentication, so it is read-and-select only: profile add,
    rename and remove, ``clear_session`` and ``delete_shot`` stay on
    Socket.IO. Phones still hear about those changes through the
    ``profiles``, ``session_cleared`` and ``shot_deleted`` events.

    The one exception is ``iwr6843_orientation_calibration``: it validates a
    phone measurement and persists the derived TI mount tilt, so a bonded or
    nearby phone can change saved radar configuration.
    """
    handlers = {
        "iwr6843_orientation_calibration": apply_iwr6843_orientation_calibration,
        "set_club": apply_club_selection,
        "get_club": current_club_selection,
        "get_profiles": request_profiles,
        "set_active_profile": apply_active_profile,
        "get_power_status": current_power_status,
    }
    handler = handlers.get(command_type)
    if handler is None:
        return {"error": f"Unsupported phone command: {command_type}"}, 400
    return handler(payload)


def _phone_state_events() -> list[dict]:
    """Current club, profiles and power, as seeded to a new stream client."""
    with club_selection_lock:
        club_value = active_club.value
    events = [build_club_event(club_value)]
    try:
        events.append(build_profiles_event(get_profile_store().snapshot()))
    except Exception:  # pylint: disable=broad-exception-caught
        logger.warning("[SERVER] Could not read profiles for the shot stream", exc_info=True)
    if power_monitor is not None and power_monitor.status is not None:
        events.append(build_power_status_event(power_monitor.status.to_dict()))
    return events


@app.route("/api/club", methods=["GET", "POST"])
def api_club_selection():
    """Read or set the active club over the network (HTTP)."""
    if request.method == "GET":
        if "swing_age_s" not in request.args:
            return current_club_selection()
        # The recorder asks for the club its swing was made with, seconds later.
        age_s = request.args.get("swing_age_s", type=float)
        if age_s is None or not 0 <= age_s <= MAX_SWING_AGE_S:
            return {"error": f"swing_age_s must be between 0 and {MAX_SWING_AGE_S:g}"}, 400
        return {"status": "at_swing", "club": _club_at_swing(age_s).value}, 200
    return apply_club_selection(request.get_json(silent=True))


@app.route("/api/phone-link")
def api_phone_link():
    """Where a phone on the same network can open this UI (the kiosk's QR screen)."""
    bind_host, port = request.server or (None, None)
    # The Pi's own Wi-Fi password goes to its own screen, never over a network.
    hotspot = read_hotspot() if is_from_this_device(request) else None
    return jsonify(phone_link(bind_host, port, hotspot)), 200, {"Cache-Control": "no-store"}


def _my_phones_reply(status: int = 200, **more):
    """How many phones are the owner's; the monitor's own screen shows it."""
    body = {"count": get_trusted_phones().count(), **more}
    return jsonify(body), status, {"Cache-Control": "no-store"}


@app.route("/api/my-phone")
def api_my_phones():
    """How many phones are paired as the owner's."""
    return _my_phones_reply()


@app.route("/api/my-phone/code", methods=["POST"])
def api_my_phone_code():
    """A single-use code that makes the phone it is opened on the owner's."""
    return _my_phones_reply(code=get_trusted_phones().make_code(), expires_in_s=CODE_LIFETIME_S)


@app.route("/api/my-phone", methods=["POST"])
def api_claim_my_phone():
    """Trade the code for a cookie that marks this phone as the owner's."""
    payload = request.get_json(silent=True)
    code = payload.get("code") if isinstance(payload, dict) else None
    try:
        token = get_trusted_phones().claim(code, request.cookies.get(COOKIE_NAME))
    except OSError as error:
        logger.error("[ACCESS] Could not save a paired phone: %s", error)
        return jsonify({"error": "The phone could not be saved"}), 500
    if token is None:
        return jsonify({"error": "That code no longer works", "reason": "bad_code"}), 403
    response = jsonify({"owner": True})
    response.headers["Cache-Control"] = "no-store"
    # Not Secure: the monitor serves plain HTTP.
    response.set_cookie(
        COOKIE_NAME, token, max_age=COOKIE_MAX_AGE_S, httponly=True, samesite="Strict"
    )
    return response


@app.route("/api/my-phone", methods=["DELETE"])
def api_forget_my_phones():
    """Forget every paired phone, those connected now too."""
    try:
        get_trusted_phones().forget_all()
    except OSError as error:
        # Forgotten until the next start, when the old file would bring them back.
        logger.error("[ACCESS] Could not save that the phones were forgotten: %s", error)
        return _my_phones_reply(500, error="The phones may be back after a restart")
    finally:
        _send_access_to_all()
    return _my_phones_reply()


@app.route("/api/my-phone/site", methods=["POST"])
def api_my_phone_site():
    """A link that signs the owner's phone in to the private website of past shots."""
    if site_uploader is None:
        return jsonify({"error": "No shots website is linked", "reason": "no_site"}), 404
    try:
        url = shots_site.sign_in_link(site_uploader.config)
    except (shots_site.NotReached, shots_site.NotTaken) as error:
        logger.warning("[SITE] No sign-in link for a phone: %s", error)
        return jsonify({"error": "The website did not answer", "reason": "unreachable"}), 502
    return jsonify({"url": url}), 200, {"Cache-Control": "no-store"}


@app.route("/<path:path>")
def static_files(path):
    """Serve static files."""
    return send_from_directory(app.static_folder, path)


@app.route("/api/screen/sleep", methods=["POST"])
def api_screen_sleep():
    """Switch off the display without stopping OpenFlight."""
    backlight = Path(
        os.environ.get(
            "OPENFLIGHT_BACKLIGHT_PATH",
            "/sys/class/backlight/panel_backlight@1/brightness",
        )
    )

    try:
        if not backlight.exists():
            return jsonify({"error": "Display backlight not found"}), 404

        backlight.write_text("0\n")
        logger.info("[SERVER] Screen backlight switched off")
        return jsonify({"status": "sleeping"}), 200

    except OSError:
        logger.exception("[SERVER] Unable to switch off screen")
        return jsonify({"error": "Unable to control backlight"}), 500


@app.route("/api/shutdown", methods=["GET"])
def api_shutdown_info():
    """What Shut down does here (``system`` or ``app``) and whether it must wait."""
    return jsonify(_shutdown_info())


@app.route("/api/shutdown", methods=["POST"])
def api_shutdown():
    """Turn the monitor off (or close the app only) via REST API.

    Optional JSON body: ``{"target": "system" | "app", "force": false}``.
    """
    if not is_local_request(request.headers.get("Origin"), request.host):
        logger.warning(
            "[SERVER] Shutdown refused: foreign origin %r (host %r)",
            request.headers.get("Origin"),
            request.host,
        )
        return jsonify(
            {
                "error": "foreign_origin",
                "message": "Shut down only from this monitor's own screen or phone page",
            }
        ), 403
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        payload = {}
    target = payload.get("target")
    logger.info("[SERVER] Shutdown requested via REST API (target=%s)", target or "app")
    body, status = _begin_shutdown(target, force=payload.get("force") is True)
    if status != 200:
        logger.warning("[SERVER] Shutdown refused: %s", body.get("error"))
    return jsonify(body), status


def init_camera_capture(
    *,
    output_dir: str | Path,
    gpio_pin: int,
    width: int,
    height: int,
    fps: float,
    pre_ms: float,
    post_ms: float,
    exposure_us: int,
    gain: float,
    stream: str,
    rotate_180: bool,
    mirror_horizontal: bool,
    roll_correction_deg: float,
    scaler_crop: tuple[int, int, int, int] | None,
    mount_height_m: float,
    lateral_offset_m: float,
    horizontal_offset_deg: float,
    use_gpio_trigger: bool,
    shot_analysis_enabled: bool = False,
) -> bool:
    """Initialize passive high-speed camera capture for offline alignment."""
    global camera_capture_runtime, camera_capture_config  # pylint: disable=global-statement
    global camera_replay_manager  # pylint: disable=global-statement
    global camera_reference_ball_tracker  # pylint: disable=global-statement
    global camera_ball_flight_reference_tracker  # pylint: disable=global-statement
    try:
        from .camera.capture_runtime import CameraCaptureRuntime, CameraCaptureSettings

        settings = CameraCaptureSettings(
            width=width,
            height=height,
            fps=fps,
            pre_ms=pre_ms,
            post_ms=post_ms,
            exposure_us=exposure_us,
            gain=gain,
            stream=stream,
            rotate_180=rotate_180,
            mirror_horizontal=mirror_horizontal,
            roll_correction_deg=roll_correction_deg,
            scaler_crop=scaler_crop,
            gpio_pin=gpio_pin,
            auto_exposure_state_path=(
                Path.home() / ".config" / "openflight" / "camera-exposure.json"
            ),
        )
        camera_capture_runtime = CameraCaptureRuntime(
            output_dir=output_dir,
            settings=settings,
            use_gpio_trigger=use_gpio_trigger,
        )
        camera_capture_runtime.start()
        settings = camera_capture_runtime.settings
        from .camera.replay import CameraReplayManager

        camera_replay_manager = CameraReplayManager(output_dir)
        from openflight.camera.club_delivery import (  # noqa: PLC0415
            ReferenceBallTracker,
        )

        camera_reference_ball_tracker = ReferenceBallTracker()
        camera_ball_flight_reference_tracker = ReferenceBallTracker()
        camera_capture_config = {
            "enabled": True,
            "shot_analysis_enabled": shot_analysis_enabled,
            "output_dir": str(Path(output_dir).expanduser()),
            "gpio_pin_bcm": gpio_pin,
            "trigger_source": "gpio" if use_gpio_trigger else "iwr6843_fanout",
            "width": settings.width,
            "height": settings.height,
            "fps": settings.fps,
            "pre_ms": settings.pre_ms,
            "post_ms": settings.post_ms,
            "pre_frames": settings.pre_frames,
            "post_frames": settings.post_frames,
            "exposure_us": settings.exposure_us,
            "gain": settings.gain,
            "auto_exposure_enabled": settings.auto_exposure,
            "stream": settings.stream,
            "rotate_180": settings.rotate_180,
            "mirror_horizontal": settings.mirror_horizontal,
            "roll_correction_deg": settings.roll_correction_deg,
            "scaler_crop": settings.scaler_crop,
            "mount_height_m": mount_height_m,
            "lateral_offset_m": lateral_offset_m,
            "horizontal_offset_deg": horizontal_offset_deg,
            "alignment_x_pct": 50.0,
            "alignment_y_pct": 50.0,
        }
        logger.info("[SERVER] Camera capture initialized: %s", camera_capture_config)
        return True
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.warning("[SERVER] Camera capture initialization failed: %s", error, exc_info=True)
        log_session_error(
            "Camera capture initialization failed",
            component="camera_capture",
            context={"output_dir": str(output_dir)},
            exc=error,
        )
        camera_capture_runtime = None
        camera_replay_manager = None
        camera_reference_ball_tracker = None
        camera_ball_flight_reference_tracker = None
        camera_capture_config = {"enabled": False, "error": str(error)}
        return False


def _resolve_iwr_mount_tilt(
    calibration_tilt_deg: float,
    *,
    explicit_tilt_deg: float | None,
) -> tuple[float, str, dict | None]:
    """Resolve TI tilt with explicit CLI values taking highest precedence.

    Also returns the saved phone calibration record when it supplied the tilt.
    """
    if explicit_tilt_deg is not None:
        return float(explicit_tilt_deg), "command_line", None
    try:
        saved = load_phone_orientation_calibration(PHONE_ORIENTATION_CALIBRATION_PATH)
    except (OSError, json.JSONDecodeError, PhoneOrientationValidationError) as error:
        logger.warning("[SERVER] Ignoring invalid saved phone calibration: %s", error)
        return float(calibration_tilt_deg), "calibration_file", None
    if saved is not None:
        return float(saved["configured_iwr_tilt_deg"]), "ios_companion", saved
    return float(calibration_tilt_deg), "calibration_file", None


def init_iwr6843(
    *,
    port: str | None,
    config_path: str,
    calibration_path: str,
    output_dir: str | Path,
    trigger_pin: int,
    tee_range_m: float,
    net_range_m: float | None,
    tx_order: str,
    capture_timeout_s: float,
    tilt_deg: float | None = None,
    radar_height_m: float | None = None,
    ball_height_m: float = 0.04,
    azimuth_offset_deg: float = 0.0,
    horizontal_phase_reference_rad: float | None = None,
    save_dumps: bool = False,
) -> bool:
    """Initialize GPIO-triggered TI capture and the frozen LCMF-v1 estimator."""
    global iwr6843_runtime, iwr6843_runtime_config  # pylint: disable=global-statement
    try:
        from .iwr6843 import Calibration
        from .iwr6843.monitor import IWR6843CaptureMonitor, tx_order_from_config
        from .iwr6843.runtime import IWR6843Runtime

        configured_order = tx_order_from_config(config_path)
        resolved_order = configured_order if tx_order == "auto" else tx_order
        if resolved_order != configured_order:
            raise ValueError(
                f"--iwr6843-tx-order {resolved_order} conflicts with "
                f"{Path(config_path).name} ({configured_order})"
            )

        calibration = Calibration.load(calibration_path)
        calibration.tee_range_m = tee_range_m
        calibration.tee_ball_height_m = ball_height_m
        resolved_tilt_deg, tilt_source, phone_calibration = _resolve_iwr_mount_tilt(
            math.degrees(calibration.tilt_rad),
            explicit_tilt_deg=tilt_deg,
        )
        calibration.tilt_rad = math.radians(resolved_tilt_deg)
        if phone_calibration is not None:
            calibration.meta["phone_orientation_calibration"] = phone_calibration
        if radar_height_m is not None:
            calibration.meta["radar_height_m"] = radar_height_m

        capture_monitor = IWR6843CaptureMonitor(
            config_path=config_path,
            output_dir=output_dir,
            port=port,
            gpio_pin=trigger_pin,
            save_dumps=save_dumps,
            trigger_observers=(
                [camera_capture_runtime.notify_trigger]
                if camera_capture_runtime is not None
                else None
            ),
            # A swing during the ~7 s TI dump gets no launch angle, so the
            # status light keeps blinking until the dump completes.
            status_callback=on_iwr6843_status,
        )
        # OPS initialization can pulse the shared sound gate. Configure TI now,
        # but do not accept edges until the OPS trigger path is fully running.
        capture_monitor.start(armed=False)
        iwr6843_runtime = IWR6843Runtime(
            capture_monitor=capture_monitor,
            calibration=calibration,
            net_range_m=net_range_m,
            tx_order=resolved_order,
            capture_timeout_s=capture_timeout_s,
            azimuth_offset_deg=azimuth_offset_deg,
            horizontal_phase_reference_rad=horizontal_phase_reference_rad,
            # The supported normal-TX profiles have a measured positive TDM
            # registration. Auto sign selection can choose the mirror solution
            # in multipath and collapse the eight-element vertical channel.
            tdm_sign_policy="positive",
        )
        iwr6843_runtime_config = {
            "enabled": True,
            "estimator": "lcmf_v1",
            "port": capture_monitor.port,
            "config": str(config_path),
            "calibration": str(calibration_path),
            "trigger_pin_bcm": trigger_pin,
            "tee_slant_range_m": tee_range_m,
            "net_range_m": net_range_m,
            "tx_order": resolved_order,
            "tdm_sign_policy": iwr6843_runtime.tdm_sign_policy,
            "tilt_deg": math.degrees(calibration.tilt_rad),
            "tilt_source": tilt_source,
            "radar_height_m": calibration.radar_height_m,
            "ball_height_m": calibration.tee_ball_height_m,
            "azimuth_offset_deg": azimuth_offset_deg,
            "horizontal_phase_reference_rad": horizontal_phase_reference_rad,
            "capture_timeout_s": capture_timeout_s,
            "freeze_delay_ms": 0.0,
            "raw_dump_saved": save_dumps,
            "output_dir": str(Path(output_dir).expanduser()),
        }
        if phone_calibration is not None:
            iwr6843_runtime_config["phone_orientation_calibration"] = phone_calibration
        logger.info(
            "[SERVER] IWR6843 initialized "
            "(port=%s, BCM%d, estimator=LCMF-v1, firmware boundary freeze)",
            capture_monitor.port,
            trigger_pin,
        )
        return True
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.warning("[SERVER] IWR6843 initialization failed: %s", error, exc_info=True)
        log_session_error(
            "IWR6843 initialization failed",
            component="iwr6843",
            context={"config": config_path, "port": port or "auto"},
            exc=error,
        )
        iwr6843_runtime = None
        iwr6843_runtime_config = {"enabled": False, "error": str(error)}
        return False


def _iwr6843_startup_recovery(error: object) -> str:
    """Translate a known TI initialization failure into operator guidance."""
    normalized_error = str(error or "").casefold()
    if "press reset and retry" in normalized_error or "firmware may be wedged" in normalized_error:
        return "Press RESET on the TI radar, then relaunch OpenFlight."
    return "Check the TI radar USB and power connections, then relaunch OpenFlight."


def init_inclinometer(
    *,
    zero_offset_deg: float,
    pitch_axis: str = "y",
    pitch_reverse: bool = False,
    bus_number: int = 1,
    address: int | None = None,
) -> bool:
    """Start the optional LIS3DH/LSM6DS3 service without risking radar availability.

    With ``address`` left as None, every supported chip address is probed.
    ``pitch_axis``/``pitch_reverse`` name the board axis that reads positive when
    the enclosure tilts backward (Y in the validated installation).
    """
    global inclinometer_service  # pylint: disable=global-statement
    global inclinometer_runtime_config  # pylint: disable=global-statement

    requested_address = "auto" if address is None else f"0x{address:02x}"
    axis_label = f"{'-' if pitch_reverse else '+'}{pitch_axis.upper()}"
    service = None
    sensor = None
    try:
        from .inclinometer import InclinometerService, detect_accelerometer

        sensor = detect_accelerometer(bus_number=bus_number, address=address)
        service = InclinometerService(
            sensor,
            zero_offset_deg=zero_offset_deg,
            pitch_axis=pitch_axis,
            pitch_reverse=pitch_reverse,
        )
        service.start()
        startup = service.wait_for_stable(timeout_s=2.0)
        inclinometer_service = service
        inclinometer_runtime_config = {
            "enabled": True,
            "sensor": sensor.NAME,
            "i2c_bus": bus_number,
            "i2c_address": f"0x{sensor.address:02x}",
            "sample_hz": service.sample_hz,
            "zero_offset_deg": zero_offset_deg,
            "pitch_axis": axis_label,
            "startup": startup.to_dict(),
        }
        sensor_label = sensor.NAME.upper()
        if startup.snapshot is None:
            logger.warning(
                "[SERVER] %s initialized but has no stable startup reading (%s)",
                sensor_label,
                startup.status,
            )
            print(
                f"Inclinometer ({sensor_label}) enabled, "
                f"waiting for a stable reading ({startup.status})"
            )
            return True

        snapshot = startup.snapshot
        print(
            f"Inclinometer ({sensor_label} at 0x{sensor.address:02x}) enabled "
            f"(pitch axis {axis_label}, raw pitch {snapshot.raw_pitch_deg:+.2f}deg, "
            f"calibrated {snapshot.calibrated_pitch_deg:+.2f}deg)"
        )
        if iwr6843_runtime is not None:
            configured_tilt = math.degrees(iwr6843_runtime.calibration.tilt_rad)
            effective_tilt = configured_tilt + snapshot.calibrated_pitch_deg
            print(
                f"IWR6843 tilt: configured {configured_tilt:.2f}deg, "
                f"effective {effective_tilt:.2f}deg"
            )
        return True
    except Exception as error:  # pylint: disable=broad-exception-caught
        try:
            if service is not None:
                service.stop()
            elif sensor is not None:
                sensor.close()
        except Exception:  # pylint: disable=broad-exception-caught
            logger.debug("Failed to close inclinometer after initialization error", exc_info=True)
        logger.warning("[SERVER] Inclinometer initialization failed: %s", error, exc_info=True)
        log_session_error(
            "Inclinometer initialization failed",
            component="inclinometer",
            context={"i2c_bus": bus_number, "i2c_address": requested_address},
            exc=error,
        )
        inclinometer_service = None
        inclinometer_runtime_config = {
            "enabled": False,
            "requested": True,
            "sensor": sensor.NAME if sensor is not None else "auto",
            "i2c_bus": bus_number,
            "i2c_address": (f"0x{sensor.address:02x}" if sensor is not None else requested_address),
            "zero_offset_deg": zero_offset_deg,
            "pitch_axis": axis_label,
            "error": str(error),
        }
        return False


def init_kld7(
    port=None,
    orientation="vertical",
    angle_offset_deg=0.0,
    base_freq=0,
    mount_tilt_deg=18.0,
    ball_distance_ft=5.5,
    vertical_flight_window_net_distance_ft=10.0,
) -> bool:
    """Initialize a single K-LD7 angle radar tracker.

    Returns True if the tracker connected and started successfully.
    Sets the appropriate global (kld7_vertical or kld7_horizontal).
    """
    global kld7_vertical, kld7_horizontal  # pylint: disable=global-statement
    try:
        from openflight.kld7 import KLD7Tracker

        tracker = KLD7Tracker(
            port=port,
            orientation=orientation,
            angle_offset_deg=angle_offset_deg,
            base_freq=base_freq,
            buffer_seconds=6.0,
            vertical_estimator="two_ray" if orientation == "vertical" else "naive",
            mount_tilt_deg=mount_tilt_deg,
            ball_distance_ft=ball_distance_ft,
            vertical_flight_window_net_distance_ft=vertical_flight_window_net_distance_ft,
        )
        if tracker.connect():
            tracker.start()
            logger.info(
                "[SERVER] K-LD7 %s initialized (port=%s, offset=%.1f°, RBFR=%d)",
                orientation,
                port or "auto",
                angle_offset_deg,
                base_freq,
            )
            session_log = get_session_logger()
            if session_log:
                session_log.log_connection(
                    device="kld7_%s" % orientation,
                    port=tracker.port or "auto",
                    baud=3000000,
                    radc_available=True,
                    base_freq=base_freq,
                )
            if orientation == "vertical":
                kld7_vertical = tracker
            else:
                kld7_horizontal = tracker
            return True
        else:
            return False
    except Exception as e:
        logger.warning("[SERVER] K-LD7 %s initialization failed: %s", orientation, e, exc_info=True)
        log_session_error(
            "K-LD7 initialization failed",
            component="kld7",
            context={"orientation": orientation},
            exc=e,
        )
        return False


_cloud_copy = CloudCopy()
# Set in main() when a private shots website is linked.
site_uploader: shots_site.ShotsSite | None = None
HISTORY_PAGE = Path(__file__).resolve().parent / "web" / "history.html"


@app.route("/history")
@app.route("/history/")
def shot_history_page():
    """The shot history web app (every measured shot, by player, club and day)."""
    if not HISTORY_PAGE.exists():
        return "The shot history page is not installed", 404
    return send_file(HISTORY_PAGE, mimetype="text/html", max_age=0)


@app.route("/api/history")
@app.route("/history/api/history")
def shot_history_data():
    """Every measured shot: this device's logs, plus any only Supabase still has."""
    return jsonify(_shot_history()), 200, {"Cache-Control": "no-store"}


def _shot_history() -> dict:
    """The stored shots as every screen reads them, corrected and with deletions marked."""
    from . import cloud_shots  # pylint: disable=import-outside-toplevel

    session_log = get_session_logger()
    log_dir = getattr(session_log, "log_dir", None) or (Path.home() / "openflight_sessions")
    try:
        config = cloud_shots.CloudConfig.load()
    except (KeyError, ValueError):
        config = None
    history = load_history(
        Path(log_dir),
        config=config,
        outbox=cloud_shots.Outbox() if config is not None else None,
        copy=_cloud_copy,
    )
    shots = _deleted_shots().mark(_shot_corrections().apply(history["shots"]))
    history["shots"] = apply_bags(shots, get_profile_store().snapshot()["profiles"])
    return history


def _shots_site_content() -> dict | None:
    """What the player's private website shows (see shots_site)."""
    return shots_site.site_content(
        _shot_history(), get_profile_store().snapshot(), _practice_records().list
    )


def _shots_site_changed() -> None:
    """A stored shot, a player or a practice record is different now."""
    if site_uploader is not None:
        site_uploader.changed()


@app.route("/api/practice/<profile_id>")
def practice_records(profile_id: str):
    """What this player saved in practice, oldest first."""
    try:
        records = _practice_records().list(profile_id)
    except OSError as error:
        logger.error("[PRACTICE] could not read the records: %s", error)
        return jsonify({"error": "The practice records could not be read"}), 500
    return jsonify({"records": records}), 200, {"Cache-Control": "no-store"}


@app.route("/api/practice/<profile_id>", methods=["POST"])
def add_practice_record(profile_id: str):
    """Save one wedge ball, target game or proving run for this player."""
    if all(profile.id != profile_id for profile in get_profile_store().list()):
        return jsonify({"error": "No such player"}), 404
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object"}), 400
    if body.get("kind") == "wedge_reset" and not is_owner(request, get_trusted_phones()):
        # It takes saved balls out of the player's chart.
        return refusal()
    try:
        record = _practice_records().add(
            profile_id, body.get("kind"), body.get("data"), body.get("id")
        )
    except RecordRefused as error:
        return jsonify({"error": str(error)}), 400
    except OSError as error:
        logger.error("[PRACTICE] could not save a record: %s", error)
        return jsonify({"error": "The practice record could not be saved"}), 500
    _shots_site_changed()
    return jsonify(record), 201


def _deleted_shots() -> DeletedShots:
    return DeletedShots(deleted_shots_path(get_profile_store().path))


def _shot_corrections() -> ShotCorrections:
    return ShotCorrections(shot_corrections_path(get_profile_store().path))


def _practice_records() -> PracticeRecords:
    return PracticeRecords(practice_path(get_profile_store().path))


def _recorder_camera(path: str):
    """Pass one Camera-tab request on to the swing recorder's preview server.

    When the recorder does not answer, a 503 says why in words the tab shows:
    it is waiting for the radar's RESET, or it is not running at all.
    """
    import urllib.error  # pylint: disable=import-outside-toplevel
    import urllib.request  # pylint: disable=import-outside-toplevel

    url = f"{recorder_camera_url.rstrip('/')}{path}"
    try:
        with urllib.request.urlopen(url, timeout=RECORDER_CAMERA_TIMEOUT_S) as reply:
            body = reply.read()
            content_type = reply.headers.get("Content-Type", "application/octet-stream")
    except urllib.error.HTTPError as error:
        if error.code == 503:
            return _recorder_camera_unavailable("camera_starting")
        return jsonify({"error": f"Recorder preview answered {error.code}"}), 502
    except (urllib.error.URLError, OSError, TimeoutError):
        reason = (
            "radar_not_answering"
            if measuring_status.snapshot().get("state") == MEASURING_NO_RADAR
            else "recorder_offline"
        )
        return _recorder_camera_unavailable(reason)
    return Response(
        body,
        mimetype=content_type.split(";")[0],
        headers={"Cache-Control": "no-store", "X-Camera-Source": "recorder"},
    )


RECORDER_CAMERA_MESSAGES = {
    "radar_not_answering": (
        "The radar is not answering. Press RESET on the red radar board "
        "(keep the case still); the camera starts once the radar answers."
    ),
    "recorder_offline": "The swing recorder is not running, so there is no camera picture.",
    "camera_starting": "The camera is starting.",
}


def _recorder_camera_unavailable(reason: str):
    return (
        jsonify(
            {"reason": reason, "error": RECORDER_CAMERA_MESSAGES[reason], "source": "recorder"}
        ),
        503,
        {"Cache-Control": "no-store", "X-Camera-Source": "recorder"},
    )


def _recorder_aim(
    path: str, *, method: str = "GET", timeout_s: float, body: dict | None = None
) -> tuple[int, dict]:
    """Ask the swing recorder's aim check (``/aim``, ``/aim/straight``): (status, JSON).

    The recorder's own refusals come back as it sent them; when it does not
    answer, a 503 with ``reason`` "recorder_offline" (or "no_recorder"
    without ``--recorder-camera-url``).
    """
    import urllib.error  # pylint: disable=import-outside-toplevel
    import urllib.request  # pylint: disable=import-outside-toplevel

    if not recorder_camera_url:
        return 503, {
            "ok": False,
            "reason": "no_recorder",
            "error": "No swing recorder is set up (--recorder-camera-url)",
        }
    url = f"{recorder_camera_url.rstrip('/')}{path}"
    data = json.dumps(body or {}).encode() if method == "POST" else None
    request_ = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(request_, timeout=timeout_s) as reply:
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as error:
        try:
            body = json.loads(error.read())
        except ValueError:
            body = {"ok": False, "error": f"Recorder answered {error.code}"}
        if error.code == 404 and "reason" not in body:
            body = {
                "ok": False,
                "reason": "camera_launch_off",
                "error": "Recorder has no aim check",
            }
        # A recorder without the camera launch is unavailable, not a missing page.
        return (503 if error.code == 404 else error.code), body
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        return 503, {
            "ok": False,
            "reason": "recorder_offline",
            "error": RECORDER_CAMERA_MESSAGES["recorder_offline"],
        }


@app.route("/api/camera-aim")
def api_camera_aim():
    """How square and level the monitor stands now (Setup's "Square & level")."""
    status, body = _recorder_aim("/aim", timeout_s=RECORDER_AIM_TIMEOUT_S)
    return jsonify(body), status, {"Cache-Control": "no-store"}


@app.route("/api/camera-aim/ball-line", methods=["POST"])
def api_camera_aim_ball_line():
    """Setup's ball line: straight is the line from the monitor through the ball."""
    payload = request.get_json(silent=True)
    on = payload.get("on") if isinstance(payload, dict) else None
    if not isinstance(on, bool):
        return jsonify({"ok": False, "error": 'Send {"on": true} or {"on": false}'}), 400
    status, body = _recorder_aim(
        "/aim/ball-line", method="POST", timeout_s=RECORDER_AIM_SET_TIMEOUT_S, body={"on": on}
    )
    return jsonify(body), status, {"Cache-Control": "no-store"}


@app.route("/api/camera/preview.jpg")
def camera_capture_preview():
    """Single still from the capture runtime's concurrent main stream.

    Served from the processed YUV stream while the raw rolling buffer keeps
    running, so shots are never missed while the camera tab polls this.
    """
    if camera_capture_runtime is None:
        if recorder_camera_url:
            return _recorder_camera("/preview.jpg")
        return "Camera capture not enabled", 404
    jpeg = camera_capture_runtime.capture_preview_jpeg()
    if jpeg is None:
        return "Camera not running", 503
    return Response(jpeg, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})


@app.route("/api/camera/exposure-quality")
def camera_capture_exposure_quality():
    """Automatic exposure state derived from the latest impact-zone pixels."""
    if camera_capture_runtime is None:
        if recorder_camera_url:
            return _recorder_camera("/exposure-quality")
        return jsonify({"sample_available": False, "status": "unavailable"}), 404
    quality = camera_capture_runtime.exposure_quality()
    quality["auto_exposure"] = camera_capture_runtime.auto_exposure_status()
    return jsonify(quality)


@app.route("/api/camera/replays/<replay_id>/prepare", methods=["GET", "POST"])
def prepare_camera_replay(replay_id: str):
    """Create a cached MP4 only after an explicit replay interaction."""
    from .camera.replay import ReplayNotFoundError, ReplayPreparationError

    if request.method != "POST":
        return jsonify({"error": "Use POST to prepare a camera replay"}), 405
    if camera_replay_manager is None:
        return jsonify({"error": "Camera replay was not found"}), 404
    try:
        prepared = camera_replay_manager.prepare(replay_id)
    except ReplayNotFoundError as error:
        return jsonify({"error": str(error)}), 404
    except ReplayPreparationError as error:
        logger.warning("[CAMERA] Could not prepare replay %s: %s", replay_id, error)
        log_session_error(
            "Camera replay preparation failed",
            component="camera_capture",
            context={"replay_id": replay_id},
            exc=error,
        )
        return jsonify({"error": str(error)}), 503
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.exception("[CAMERA] Unexpected replay preparation failure for %s", replay_id)
        log_session_error(
            "Camera replay preparation failed",
            component="camera_capture",
            context={"replay_id": replay_id},
            exc=error,
        )
        return jsonify({"error": "Camera replay could not be prepared"}), 500

    payload = dict(prepared.payload)
    payload["video_url"] = f"/api/camera/replays/{replay_id}/video"
    return jsonify(payload)


@app.route("/api/camera/replays/<replay_id>/video")
def camera_replay_video(replay_id: str):  # pylint: disable=too-many-return-statements
    """Stream a previously prepared replay with HTTP range support."""
    from .camera.replay import (
        ReplayNotFoundError,
        ReplayNotReadyError,
        ReplayPreparationError,
    )

    if camera_replay_manager is None:
        return jsonify({"error": "Camera replay was not found"}), 404
    try:
        video_path = camera_replay_manager.video_path(replay_id)
    except ReplayNotFoundError as error:
        return jsonify({"error": str(error)}), 404
    except ReplayNotReadyError as error:
        return jsonify({"error": str(error)}), 409
    except ReplayPreparationError as error:
        logger.warning("[CAMERA] Could not read replay %s: %s", replay_id, error)
        return jsonify({"error": str(error)}), 503
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.exception("[CAMERA] Unexpected replay lookup failure for %s", replay_id)
        log_session_error(
            "Camera replay lookup failed",
            component="camera_capture",
            context={"replay_id": replay_id},
            exc=error,
        )
        return jsonify({"error": "Camera replay video is unavailable"}), 500
    try:
        return send_file(video_path, mimetype="video/mp4", conditional=True, etag=True)
    except OSError as error:
        logger.warning("[CAMERA] Could not stream replay %s: %s", replay_id, error)
        return jsonify({"error": "Camera replay video is unavailable"}), 503
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.exception("[CAMERA] Unexpected replay streaming failure for %s", replay_id)
        log_session_error(
            "Camera replay streaming failed",
            component="camera_capture",
            context={"replay_id": replay_id},
            exc=error,
        )
        return jsonify({"error": "Camera replay video is unavailable"}), 500


def _camera_capture_settings_payload() -> dict:
    """Return camera controls and capture state for the Camera tab."""
    payload = dict(camera_capture_config)
    payload["available"] = camera_capture_runtime is not None
    payload.setdefault("alignment_x_pct", 50.0)
    payload.setdefault("alignment_y_pct", 50.0)
    if camera_capture_runtime is not None:
        payload.update(camera_capture_runtime.status())
        payload.update(camera_capture_runtime.vertical_crop_status())
        payload["exposure_us"] = getattr(
            camera_capture_runtime.settings,
            "exposure_us",
            payload.get("exposure_us"),
        )
        payload["gain"] = getattr(
            camera_capture_runtime.settings,
            "gain",
            payload.get("gain"),
        )
        frame_period_us = round(1_000_000 / camera_capture_runtime.settings.fps)
        payload["max_exposure_us"] = frame_period_us - 1
    return payload


@socketio.on("get_camera_capture_settings")
def handle_get_camera_capture_settings():
    """Send current high-speed capture settings to the requesting UI."""
    socketio.emit("camera_capture_settings", _camera_capture_settings_payload())


def _stream_deletion_catch_up(last_event_id) -> list[dict]:
    """Missed deletions for a stream client, or none on failure."""
    try:
        return phone_deletion_catch_up(last_event_id)
    except Exception:  # pylint: disable=broad-exception-caught
        logger.warning("[SERVER] Could not load missed deletions for the stream", exc_info=True)
        return []


def _stream_catch_up(last_event_id) -> list[tuple[str, bytes]] | None:
    """Catch-up for a stream client, or ``None`` (latest-shot replay) on failure."""
    try:
        return phone_catch_up(last_event_id)
    except Exception:  # pylint: disable=broad-exception-caught
        logger.warning("[SERVER] Could not load missed shots for the stream", exc_info=True)
        return None


# The mode of a swing posted by the recorder (see openflight.measured_shot). The
# name predates its camera: such a swing may also carry camera launch, camera
# club delivery and OPS243 club speed.
MEASURED_SHOT_MODE = "radar-only"
# experimental_fused_status of a club delivery the recorder measured with its camera.
RECORDER_CAMERA_DELIVERY_STATUS = "recorder_camera"


def _measured_source_error():
    """Why this request may not feed measured swings to the kiosk, or None.

    Only the Pi itself may post, so a LAN client cannot inject shots, and only
    in mock mode, so a real OPS session never mixes in a second source.
    """
    if not is_from_this_device(request):
        return jsonify({"error": "Measured shots are accepted from this device only"}), 403
    if not isinstance(monitor, MockLaunchMonitor):
        return jsonify({"error": "Measured shots are accepted only in --mock mode"}), 409
    return None


def _emit_measuring_status(payload: dict, to: str | None = None) -> None:
    socketio.emit("measuring_status", payload, to=to)


def _on_measuring_status_change(payload: dict) -> None:
    """The recorder's state changed (or went stale): tell the screen and the light.

    Only changes come here, never a reconnecting client's snapshot. Until the
    recorder first reports, the light follows the mock monitor alone (solid);
    from then on the recorder's ready/measuring/offline counts too.
    """
    _emit_measuring_status(payload)
    _report_status_light(STATUS_SOURCE_RECORDER, payload["state"])


measuring_status = MeasuringStatus(_on_measuring_status_change)

# --- clock (no RTC battery: the Mac or a browser gives the time) -------------

clock_service: Optional[pi_clock.ClockService] = None
_swing_activity_mono = -1e9


def _mark_swing_activity() -> None:
    """A swing is being captured, measured or posted: no clock changes for a while.

    The set-clock wrapper is told too (``clock_sync.BUSY_FILE``), so it refuses
    a step meanwhile from anyone, the Mac's ssh fallback included."""
    global _swing_activity_mono  # pylint: disable=global-statement
    _swing_activity_mono = time.monotonic()
    if clock_service is not None:
        pi_clock.write_busy_until(_swing_activity_mono + pi_clock.IDLE_AFTER_S)


def _clock_busy() -> bool:
    """Whether a swing may be in flight, so its OPS/TI/camera stamps must not straddle a jump."""
    if _swing_in_progress():
        return True
    return time.monotonic() - _swing_activity_mono < pi_clock.IDLE_AFTER_S


def _on_clock_jump(jump: pi_clock.Jump, source: str) -> None:
    """Re-date the session named before the jump and tell every screen once."""
    corrected_shots = {}
    session_log = get_session_logger()
    if session_log is not None:
        entry = session_log.restamp(jump, source)
        for item in (entry or {}).get("corrected", []):
            if item.get("type") == "shot_detected" and item.get("shot_number") is not None:
                corrected_shots[item["shot_number"]] = item
    if monitor is not None and corrected_shots:
        for shot in getattr(monitor, "_shots", []):
            if shot.shot_number in corrected_shots and isinstance(shot.timestamp, datetime):
                if shot.timestamp_uncorrected is None:
                    shot.timestamp_uncorrected = shot.timestamp
                shot.timestamp = pi_clock.shift_time(shot.timestamp, jump.offset_s)
        socketio.emit("session_state", _session_state_payload())
    socketio.emit("clock_set", {"source": source, "offset_s": round(jump.offset_s, 1)})


def start_clock_service(log_dir: Optional[Path]) -> pi_clock.ClockService:
    global clock_service  # pylint: disable=global-statement
    base = Path(log_dir) if log_dir else Path.home() / "openflight_sessions"
    clock_service = pi_clock.ClockService(
        is_busy=_clock_busy,
        on_jump=_on_clock_jump,
        floor_paths=[base, base / "camera_motion"],
    )
    clock_service.start()
    return clock_service


def _client_time_reply(payload) -> tuple[dict, int]:
    if clock_service is None:
        return {"action": "ignore", "reason": "clock service off"}, 503
    if not isinstance(payload, dict):
        return {"action": "reject", "reason": "send a JSON object"}, 400
    epoch_ms = payload.get("epoch_ms")
    epoch_s = (
        epoch_ms / 1000.0
        if isinstance(epoch_ms, (int, float)) and not isinstance(epoch_ms, bool)
        else None
    )
    decision = clock_service.offer(epoch_s, str(payload.get("device") or "a browser"))
    return decision.to_dict(), 400 if decision.reason == "not a time" else 200


@app.route("/api/clock", methods=["GET", "POST"])
def api_clock():
    """GET: the Pi's clock (``?text=1``: "epoch ntp_synced boot_id"), with ``busy``
    while a swing is measured or within ``IDLE_AFTER_S`` of one (the set-clock
    wrapper refuses then; the text form keeps its three fields for the Mac's
    watcher, which hears the refusal as exit 75). POST: a client's time.

    POST {"epoch_ms": Date.now(), "device": "iPhone"}; the answer says whether it
    was applied, will be once no swing is being measured, or why not.
    """
    if request.method == "POST":
        if not is_local_request(request.headers.get("Origin"), request.host):
            # any web page on any device in the house could otherwise set the clock
            return jsonify({"action": "reject", "reason": "foreign origin"}), 403
        reply, code = _client_time_reply(request.get_json(silent=True))
        return jsonify(reply), code
    status = (
        clock_service.status()
        if clock_service is not None
        else {
            "epoch": time.time(),
            "ntp_synced": pi_clock.ntp_synced(),
            "boot_id": pi_clock.boot_id(),
            "busy": _clock_busy(),
        }
    )
    if request.args.get("text"):
        return (
            f"{status['epoch']:.3f} {'yes' if status['ntp_synced'] else 'no'} {status['boot_id'] or '-'}\n",
            200,
            {"Content-Type": "text/plain"},
        )
    return jsonify(status)


@socketio.on("client_time")
def handle_client_time(data):
    """The kiosk page's Date.now(), sent from every browser as it connects."""
    if not is_local_request(request.headers.get("Origin"), request.host):
        socketio.emit(
            "client_time_result", {"action": "reject", "reason": "foreign origin"}, to=request.sid
        )
        return
    reply, _code = _client_time_reply(data)
    socketio.emit("client_time_result", reply, to=request.sid)


@app.route("/api/shots/measuring", methods=["POST"])
def post_measuring_status():
    """Hear from the swing recorder whether it is ready or reading the radar.

    A radar dump takes a few seconds and a swing made meanwhile gets no TI
    reading, so the kiosk shows the wait; one nothing could measure comes as
    result "missed" and goes in the session log. Same callers as measured shots.
    """
    refused = _measured_source_error()
    if refused is not None:
        return refused
    try:
        report = parse_measuring_report(request.get_json(silent=True))
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    state = report.pop("state")
    if state == MEASURING or report.get("result") is not None:
        _mark_swing_activity()
    if report.get("result") == MEASURING_MISSED:
        # A swing nothing could measure: on the screen for a moment, and in the
        # session log for good.
        logger.warning("Swing missed: %s", report.get("reason") or "no reason given")
        session_log = get_session_logger()
        if session_log is not None:
            session_log.log_swing_missed(report.get("reason"))
    return jsonify(measuring_status.report(state, **report))


@app.route("/api/shots/measured", methods=["POST"])
def post_measured_shot():
    """Accept a swing measured outside the OPS path while the kiosk runs --mock.

    The camera-triggered swing recorder measures ball speed with the TI radar,
    launch angles with the radar or its camera's ball-flight fit (each axis
    names its sensor), and optionally club path/attack angle from the camera
    and club speed from the OPS243, then posts each swing here so it shows on
    the kiosk like any shot. Only the Pi itself may post, and only in mock mode
    (see ``_measured_source_error``). Every field is validated before anything
    is recorded; a bad one refuses the whole post with a 400 naming it.
    Anything the payload leaves out (launch angle, club data, spin, carry)
    falls back to the usual estimates, or stays empty where nothing honest can
    stand in (club speed, club path).

    The reply waits (briefly) for the shot to be in the log on the card. Its
    ``saved`` says whether it is, so whether it would survive a power cut now.
    """
    refused = _measured_source_error()
    if refused is not None:
        return refused
    try:
        swing = parse_measured_shot(request.get_json(silent=True))
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    _mark_swing_activity()

    # A club or player picked since the swing is for the next shot.
    player = get_profile_store().active_at(swing.swing_age_s)
    shot = Shot(
        ball_speed_mph=swing.ball_speed_mph,
        timestamp=_struck_at(swing.swing_age_s),
        club=_club_at_swing(swing.swing_age_s),
        profile_id=player.id,
        profile_name=player.name,
        mode=MEASURED_SHOT_MODE,
        club_speed_mph=swing.club_speed_mph,
        club_speed_source=swing.club_speed_source,
        ball_speed_source=swing.ball_speed_source,
        camera_launch=swing.camera_launch,
        radar_launch=swing.radar_launch,
        **(swing.reasons or {}),
    )
    if swing.launch.radar is not None:
        _apply_radar_launch(shot, swing.launch.radar)
    _apply_camera_launch(
        shot,
        swing.launch.camera_vertical_deg,
        swing.launch.camera_horizontal_deg,
        swing.camera_launch,
    )
    if swing.club_delivery is not None:
        _apply_recorder_club_delivery(shot, swing.club_delivery)
    _airborne_putt_as_chip(shot)
    _log_measured_shot_sources(shot)
    monitor.record_measured_shot(shot)
    saved = _wait_until_saved(shot.shot_number, SHOT_SAVE_WAIT_S)
    if not saved:
        logger.warning("[SERVER] Shot #%s was not on the card in time", shot.shot_number)
    rig_changed = False
    if swing.horizontal_phase_rad is not None:
        # The start line before any zero: what Setup's "Set straight" averages.
        # The radar's sideways needs that zero; a camera sideways never does.
        get_rig_setup_store().observe_horizontal_phase(swing.horizontal_phase_rad)
        rig_changed = True
    aim_status = (swing.camera_launch or {}).get("aim_status")
    if aim_status is not None:
        # Setup shows "moved" (the monitor turned: set straight again).
        rig_changed |= get_rig_setup_store().observe_camera_aim(aim_status)
    if rig_changed:
        _publish_rig_setup()
    return jsonify(
        {
            "shot_number": shot.shot_number,
            "ball_speed_mph": shot.ball_speed_mph,
            "saved": saved,
        }
    ), 201


def _struck_at(swing_age_s: float) -> datetime:
    """When a posted swing was struck, on the kiosk's clock as it reads now.

    The recorder times the swing's age on the monotonic clock, so a wall-clock
    step (NTP, a client time) between the strike and the post leaves the shot
    dated at its strike in the same frame as the log the jump re-dated.
    """
    return datetime.now() - timedelta(seconds=swing_age_s)


# A "putt" the camera or radar measured leaving this steeply, this fast, was a
# chip with the putter still selected (round of 2026-12-23, hole 1: 18.7 mph at
# 20.3 deg and 24.1 mph at 29.7 deg; GSPro rolled the first as a putt).
AIRBORNE_PUTT_MIN_VLA_DEG = 8.0
AIRBORNE_PUTT_MIN_MPH = 10.0
AIRBORNE_PUTT_CLUB = ClubType.SW


def _airborne_putt_as_chip(shot: Shot) -> bool:
    """Relabel a measured airborne "putt" as a wedge chip, and say so in the log.

    Only the club label changes (and with it the club-typical estimates, such as
    spin, that the kiosk derives from it); the measured speed and angles stay
    exactly as measured. An estimated vertical never counts as airborne.
    """
    if shot.club is not ClubType.PUTTER:
        return False
    if shot.launch_angle_vertical_source not in ("camera", "radar"):
        return False
    vla = shot.launch_angle_vertical
    if vla is None or vla <= AIRBORNE_PUTT_MIN_VLA_DEG:
        return False
    if shot.ball_speed_mph is None or shot.ball_speed_mph <= AIRBORNE_PUTT_MIN_MPH:
        return False
    shot.club = AIRBORNE_PUTT_CLUB
    logger.warning(
        "[SERVER] Putter selected but the ball left at %.1f deg (%.1f mph): sent as a %s chip."
        " Pick the club you hit on the kiosk and in the simulator.",
        vla,
        shot.ball_speed_mph,
        AIRBORNE_PUTT_CLUB.value,
    )
    return True


def _log_measured_shot_sources(shot: Shot) -> None:
    """Say which sensor each measured value came from, camera and radar side by side."""
    camera = shot.camera_launch or {}
    radar = shot.radar_launch or {}
    logger.info(
        "[SERVER] Measured swing: ball %s mph (%s), vertical %s (%s), horizontal %s (%s); "
        "camera fit %s (accepted %s, %s) vla=%s hla=%s hits=%s/%s aim=%s (%s, %s); "
        "radar read vla=%s hla=%s; "
        "club speed %s (%s); club path %s, attack %s (%s)",
        shot.ball_speed_mph,
        shot.ball_speed_source,
        shot.launch_angle_vertical,
        shot.launch_angle_vertical_source,
        shot.launch_angle_horizontal,
        shot.launch_angle_horizontal_source,
        camera.get("status"),
        camera.get("accepted"),
        camera.get("method"),
        camera.get("vla_deg"),
        camera.get("hla_deg"),
        camera.get("hits"),
        camera.get("frames"),
        camera.get("aim_status"),
        camera.get("aim_source"),
        camera.get("aim_confidence"),
        radar.get("vla_deg"),
        radar.get("hla_deg"),
        shot.club_speed_mph,
        shot.club_speed_source,
        shot.experimental_fused_club_path_deg,
        shot.experimental_fused_attack_angle_deg,
        shot.experimental_fused_club_path_confidence
        or shot.experimental_fused_attack_angle_confidence,
    )


def _apply_rig_setup_to_iwr6843() -> None:
    """Point the live radar path at the active setup.

    Does nothing until a distance exists, so a rig that has never been set up
    keeps the geometry from its command line.
    """
    global ball_speed_correction_distance_ft  # pylint: disable=global-statement
    global ball_speed_correction_ball_above_radar_ft  # pylint: disable=global-statement

    if iwr6843_runtime is None:
        return
    geometry = get_rig_setup_store().geometry()
    if geometry.tee_range_m is None:
        return
    from .iwr6843.calibration_session import (  # pylint: disable=import-outside-toplevel
        clone_calibration,
    )

    iwr6843_runtime.calibration = clone_calibration(
        iwr6843_runtime.calibration,
        tee_range_m=geometry.tee_range_m,
        radar_height_m=geometry.radar_height_m,
        ball_height_m=geometry.ball_height_m,
    )
    iwr6843_runtime.net_range_m = geometry.net_range_m
    ball_speed_correction_distance_ft = geometry.tee_range_m * 3.28084
    ball_speed_correction_ball_above_radar_ft = (
        geometry.ball_height_m - geometry.radar_height_m
    ) * 3.28084


def _publish_rig_setup() -> None:
    """Bring the radar path and every open screen up to date with the store."""
    _apply_rig_setup_to_iwr6843()
    socketio.emit("rig_setup", get_rig_setup_store().snapshot())


def _observe_camera_ball(camera_capture) -> None:
    """Measure the ball in this shot's clip so the next shot uses its distance."""
    if camera_capture is None or not camera_capture.valid or not camera_capture.path:
        return
    from .camera.ball_size import measure_ball_in_clip  # pylint: disable=import-outside-toplevel

    ball = measure_ball_in_clip(camera_capture.path)
    if ball is None:
        return
    get_rig_setup_store().observe(diameter_px=ball.diameter_px)
    _publish_rig_setup()


@app.route("/api/rig-setup", methods=["GET", "POST"])
def api_rig_setup():
    """Read or change the saved setups (the touchscreen's Setup panel)."""
    store = get_rig_setup_store()
    if request.method == "GET":
        return jsonify(store.snapshot())
    payload = request.get_json(silent=True)
    if isinstance(payload, dict) and payload.get("straight_line") == "set" and recorder_camera_url:
        return _set_straight_on_both(store, payload)
    try:
        store.update(payload)
    except RigSetupError as error:
        return jsonify({"error": str(error)}), 400
    _publish_rig_setup()
    return jsonify(store.snapshot())


def _set_straight_on_both(store: RigSetupStore, payload: dict):
    """Setup's "Set straight line": the radar's zero and the camera's line.

    Either may be set without the other (the radar needs its three shots, the
    camera its three full swings and a still picture); a 400 only when
    neither could be. ``straight_result`` says how each went.
    """
    radar: dict = {"ok": True}
    try:
        store.update(payload)
    except RigSetupError as error:
        radar = {"ok": False, "error": str(error)}
    _status, camera = _recorder_aim(
        "/aim/straight", method="POST", timeout_s=RECORDER_AIM_SET_TIMEOUT_S
    )
    camera = {**camera, "ok": camera.get("ok") is True}
    if camera["ok"]:
        # The camera has a line again: "moved" is over before the next swing.
        store.observe_camera_aim("set")
    else:
        logger.warning("[RIG] Camera straight line not set: %s", camera.get("error"))
    result = {"radar": radar, "camera": camera}
    if not radar["ok"] and not camera["ok"]:
        return jsonify({"error": radar["error"], "straight_result": result}), 400
    _publish_rig_setup()
    return jsonify({**store.snapshot(), "straight_result": result})


@app.route("/api/rig-setup/observation", methods=["POST"])
def api_rig_setup_observation():
    """Take a swing's camera and tilt readings; return that swing's geometry.

    Only the Pi itself may post, so a LAN client cannot teach the lens scale.
    """
    if not is_from_this_device(request):
        return jsonify({"error": "Observations are accepted from this device only"}), 403
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Send a JSON object"}), 400
    geometry = get_rig_setup_store().observe(
        diameter_px=payload.get("diameter_px"),
        pitch_deg=payload.get("pitch_deg"),
    )
    _publish_rig_setup()
    return jsonify(asdict(geometry))


@app.route("/api/shots/stream")
def shots_stream():
    """Stream completed shots to phones as Server-Sent Events.

    Speaks schema 2, the only phone schema; ``?schema=2`` is accepted for
    clients that name it. A client resumes with ``Last-Event-ID`` (or
    ``?last_event_id=``) and is seeded with the session shots it missed, as
    BLE ``hello`` does: missed deletions after the state events, then the
    missed shots. ``OpenFlight-Features`` names the same features ``hello``
    returns, so a phone can tell what this Pi supports.
    """
    if request.args.get("schema", "2") != "2":
        return {"error": "Unsupported schema; use 2"}, 400
    last_event_id = request.headers.get("Last-Event-ID") or request.args.get("last_event_id")
    try:
        subscriber = shot_stream.subscribe(
            initial_events=_phone_state_events() + _stream_deletion_catch_up(last_event_id),
            catch_up=_stream_catch_up(last_event_id),
        )
    except ShotStreamFull as exc:
        logger.warning("[SERVER] Refused shot stream client: %s", exc)
        return str(exc), 503

    response = Response(shot_stream.frames(subscriber), mimetype=SSE_MIMETYPE)
    response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Accel-Buffering"] = "no"
    response.headers["OpenFlight-Features"] = ",".join(PHONE_FEATURES)
    # Covers the case where the response is discarded without ever being
    # iterated; unsubscribing twice is a no-op.
    response.call_on_close(lambda: shot_stream.unsubscribe(subscriber))
    return response


@socketio.on("set_camera_capture_settings")
def handle_set_camera_capture_settings(data):
    """Apply live-safe camera controls and alignment-guide position."""
    if camera_capture_runtime is None:
        socketio.emit(
            "camera_capture_settings_error",
            {"error": "High-speed camera capture is not running"},
        )
        return
    if not isinstance(data, dict):
        socketio.emit(
            "camera_capture_settings_error",
            {"error": "Camera settings must be an object"},
        )
        return

    try:
        if "exposure_us" in data or "gain" in data:
            raise ValueError("Camera exposure and gain are managed automatically")
        alignment_x_pct = float(
            data.get("alignment_x_pct", camera_capture_config.get("alignment_x_pct", 50.0))
        )
        alignment_y_pct = float(
            data.get("alignment_y_pct", camera_capture_config.get("alignment_y_pct", 50.0))
        )
        if not 0.0 <= alignment_x_pct <= 100.0:
            raise ValueError("horizontal alignment must be between 0 and 100 percent")
        if not 0.0 <= alignment_y_pct <= 100.0:
            raise ValueError("vertical alignment must be between 0 and 100 percent")

        crop_update = {}
        if "vertical_offset_px" in data:
            crop_update = camera_capture_runtime.update_vertical_crop(
                int(data["vertical_offset_px"])
            )

        camera_capture_config.update(
            {
                **crop_update,
                "alignment_x_pct": alignment_x_pct,
                "alignment_y_pct": alignment_y_pct,
            }
        )
        session_log = get_session_logger()
        if session_log:
            session_log.log_config_change(
                {"camera_capture": dict(camera_capture_config)},
                source="camera_ui",
            )
        socketio.emit("camera_capture_settings", _camera_capture_settings_payload())
    except (KeyError, TypeError, ValueError, RuntimeError) as error:
        logger.warning("[SERVER] Camera settings update rejected: %s", error)
        socketio.emit("camera_capture_settings_error", {"error": str(error)})


def start_debug_logging():
    """Start logging raw readings to a file."""
    global debug_log_file, debug_log_path  # pylint: disable=global-statement

    # Create logs directory
    log_dir = Path.home() / "openflight_logs"
    log_dir.mkdir(exist_ok=True)

    # Create timestamped log file
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    debug_log_path = log_dir / f"debug_{timestamp}.jsonl"
    debug_log_file = open(debug_log_path, "w")  # pylint: disable=consider-using-with

    # Enable radar raw logging
    radar_logger = logging.getLogger("ops243")
    radar_raw_logger = logging.getLogger("ops243.raw")
    radar_logger.setLevel(logging.DEBUG)
    radar_raw_logger.setLevel(logging.DEBUG)

    # Add file handler for raw radar data
    raw_log_path = log_dir / f"radar_raw_{timestamp}.log"
    file_handler = logging.FileHandler(raw_log_path)
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter("%(asctime)s - %(message)s"))
    radar_raw_logger.addHandler(file_handler)
    radar_logger.addHandler(file_handler)

    print(f"Debug logging to: {debug_log_path}")
    print(f"Raw radar logging to: {raw_log_path}")
    return str(debug_log_path)


def stop_debug_logging():
    """Stop logging and close the file."""
    global debug_log_file, debug_log_path  # pylint: disable=global-statement

    if debug_log_file:
        debug_log_file.close()
        debug_log_file = None
        print(f"Debug log saved: {debug_log_path}")


def log_debug_reading(reading: SpeedReading):
    """Log a raw reading to the debug file."""
    if debug_log_file:
        entry = {
            "timestamp": datetime.now().isoformat(),
            "type": "reading",
            "speed": reading.speed,
            "direction": reading.direction.value,
            "magnitude": reading.magnitude,
            "unit": reading.unit,
        }
        debug_log_file.write(json.dumps(entry) + "\n")
        debug_log_file.flush()

        # Also print to console for immediate feedback
        print(
            f"[RADAR] {reading.speed:.1f} mph {reading.direction.value} (mag={reading.magnitude})"
        )


def on_live_reading(reading: SpeedReading):
    """Callback for live radar readings - used in debug mode."""
    # Log ALL readings first (before filtering) so we can debug direction issues
    if debug_mode:
        log_debug_reading(reading)

        # Emit ALL readings to UI debug panel (including inbound)
        socketio.emit(
            "debug_reading",
            {
                "speed": reading.speed,
                "direction": reading.direction.value,
                "magnitude": reading.magnitude,
                "timestamp": datetime.now().isoformat(),
                "filtered": reading.direction != Direction.OUTBOUND,
            },
        )

    # Filter out inbound readings for shot detection
    # Note: shot filtering happens in launch_monitor.py but we also filter here
    # for any UI purposes that need only outbound readings
    if reading.direction != Direction.OUTBOUND:
        return


def _get_trigger_status() -> dict:
    """Build trigger status payload for the UI."""
    from .rolling_buffer import RollingBufferMonitor  # pylint: disable=import-outside-toplevel
    from .swing_speed import SwingSpeedMonitor  # pylint: disable=import-outside-toplevel

    is_rolling_buffer = isinstance(monitor, RollingBufferMonitor)
    is_swing_speed = isinstance(monitor, (SwingSpeedMonitor, MockSwingSpeedMonitor))
    session_logger = get_session_logger()
    stats = session_logger.stats if session_logger else {}

    if is_swing_speed:
        mode = "swing-speed"
    elif mock_mode:
        mode = "mock"
    else:
        mode = "rolling-buffer"
    trigger_type = None
    radar_port = None

    if is_rolling_buffer:
        trigger_type = monitor.trigger_type
    if is_rolling_buffer or is_swing_speed:
        if hasattr(monitor, "radar") and hasattr(monitor.radar, "port"):
            radar_port = monitor.radar.port

    return {
        "mode": mode,
        "trigger_type": trigger_type,
        "radar_connected": monitor is not None and not mock_mode,
        "radar_port": radar_port,
        "triggers_total": stats.get("triggers_total", 0),
        "triggers_accepted": stats.get("triggers_accepted", 0),
        "triggers_rejected": stats.get("triggers_rejected", 0),
    }


def _current_club_id() -> str:
    """Club id the kiosk should restore after a reload."""
    if monitor is None:
        return ClubType.DRIVER.value
    club = getattr(monitor, "_current_club", None)
    if club is None:
        return ClubType.DRIVER.value
    return club.value if hasattr(club, "value") else str(club)


def _session_state_payload(*, include_runtime_meta: bool = False) -> dict:
    """Build the session_state event the UI applies on connect and refresh."""
    payload = {
        "stats": monitor.get_session_stats() if monitor else {},
        "shots": _session_shots(),
        "club": _current_club_id(),
        "club_from_sim": active_club_from_sim,
    }
    if include_runtime_meta:
        payload.update(
            {
                "mock_mode": mock_mode,
                "debug_mode": debug_mode,
            }
        )
    return payload


# A few swings or picks can land while one state is sent; endlessly many cannot.
SESSION_STATE_TRIES = 5


def _send_session_state(to: str | None = None, *, include_runtime_meta: bool = False) -> None:
    """Send one client (or all) the session, again if it changed while it was being read.

    A shot or a club pick sent meanwhile reaches the client before this older
    state does, which would then wipe it off that screen.
    """
    payload = _session_state_payload(include_runtime_meta=include_runtime_meta)
    for _try in range(SESSION_STATE_TRIES):
        socketio.emit("session_state", payload, to=to)
        latest = _session_state_payload(include_runtime_meta=include_runtime_meta)
        if latest == payload:
            return
        payload = latest


def _session_shots() -> list[dict]:
    """Return current session rows in the UI's shot-shaped payload format."""
    from .swing_speed import SwingSpeedMonitor  # pylint: disable=import-outside-toplevel

    if not monitor:
        return []
    if isinstance(monitor, (SwingSpeedMonitor, MockSwingSpeedMonitor)):
        return [swing_speed_to_shot_dict(event) for event in monitor.get_events()]
    return [shot_to_dict(shot) for shot in monitor.get_shots()]


def _unregister_camera_replay(shot: Shot) -> None:
    """Revoke live replay access while preserving the session artifacts."""
    replay = getattr(shot, "camera_replay", None)
    replay_id = replay.get("id") if isinstance(replay, dict) else None
    if not replay_id or camera_replay_manager is None:
        return
    try:
        camera_replay_manager.unregister(replay_id)
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.warning("[CAMERA] Could not unregister replay %s: %s", replay_id, error)


def _shot_timestamps(shot) -> list[str]:
    """The times clients may know a shot by: its own, and the one before a clock jump."""
    first = getattr(shot, "timestamp_uncorrected", None)
    return [stamp.isoformat() for stamp in (shot.timestamp, first) if stamp is not None]


def _known_timestamps(timestamp: str) -> list[str]:
    """Every time the session shot with this timestamp is known by (at least the given one)."""
    for shot in getattr(monitor, "_shots", None) or []:
        if timestamp in (known := _shot_timestamps(shot)):
            return known
    return [timestamp]


def _delete_session_row(timestamp: str) -> bool:
    """Delete one shot or swing-speed rep by UI timestamp."""
    from .swing_speed import SwingSpeedMonitor  # pylint: disable=import-outside-toplevel

    if not monitor or not timestamp:
        return False

    if isinstance(monitor, (SwingSpeedMonitor, MockSwingSpeedMonitor)):
        events = getattr(monitor, "_events", None)
        if events is None:
            return False
        for index, event in enumerate(events):
            if event.timestamp.isoformat() == timestamp:
                del events[index]
                return True
        return False

    shots = getattr(monitor, "_shots", None)
    if shots is None:
        return False
    for index, shot in enumerate(shots):
        if timestamp in _shot_timestamps(shot):
            _unregister_camera_replay(shot)
            del shots[index]
            return True
    return False


def _emit_sim_snapshot(to: str | None = None) -> None:
    """Emit the current status of every configured simulator connector.

    The UI builds its connector buttons from ``sim_status`` events, which
    otherwise only fire on connection-state *changes* (see _sim_on_status). A
    client that connects or refreshes after a connector already reached its
    state would miss those events and show no button — the intermittent
    "sometimes the sim status shows, sometimes it doesn't". Replaying a snapshot
    on connect guarantees a button for every enabled connector (sim_connectors
    holds only the enabled ones) carrying its live state.

    ``to`` is one client's Socket.IO session id; without it every client gets
    the snapshot.
    """
    for connector in sim_connectors:
        socketio.emit(
            "sim_status",
            {
                "target": connector.name,
                "state": connector.state.value,
                "host": connector.host,
                "port": connector.port,
                "peer": getattr(connector, "peer", ""),
                # the same naming as a live status change (_sim_on_status)
                "place": getattr(connector, "place", ""),
                "away": bool(getattr(connector, "away", False)),
                "fallback": bool(getattr(connector, "fallback", False)),
            },
            to=to,
        )


def _on_power_status(status: PowerStatus) -> None:
    """Publish one battery reading to connected UI clients and phones."""
    payload = status.to_dict()
    socketio.emit("power_status", payload)
    _publish_phone_event(build_power_status_event(payload))


def current_power_status(_payload=None):
    """Return the latest battery reading, as ``power_status`` carries it."""
    if power_monitor is None:
        return {"error": "Battery monitoring is not enabled"}, 409
    status = power_monitor.status
    if status is None:
        return {"error": "No battery reading yet"}, 409
    return status.to_dict(), 200


def _log_power_status(status: PowerStatus) -> None:
    """Write throttled battery telemetry into the active session log."""
    session_log = get_session_logger()
    if session_log:
        session_log.log_power_status(status.to_dict())


def start_power_monitor(provider: str) -> None:
    """Start optional battery monitoring without blocking server startup."""
    global power_monitor  # pylint: disable=global-statement
    power_monitor = PowerMonitor(
        provider=provider,
        on_status=_on_power_status,
        on_log=_log_power_status,
    )
    power_monitor.start()
    logger.info("[POWER] Battery monitoring enabled with provider=%s", provider)


def start_storage_watch(path: Path) -> None:
    """Warn on the screen well before recordings fill the card."""
    global storage_watch  # pylint: disable=global-statement
    storage_watch = StorageWatch(path, lambda status: socketio.emit("storage_status", status))
    storage_watch.start()


def _send_storage_status(to: str) -> None:
    if storage_watch and storage_watch.status:
        socketio.emit("storage_status", storage_watch.status, to=to)


def _access_of(caller) -> dict:
    """What a client is told of its role; ``site`` when it can also open the private website."""
    owner = is_owner(caller, get_trusted_phones())
    return {"owner": owner, **({"site": True} if owner and site_uploader else {})}


def _send_access(to: str) -> None:
    """Tell the client this request came from whether it is the owner's."""
    socketio.emit("access", _access_of(request), to=to)


def _send_access_to_all() -> None:
    """Tell every connected client its role again, after the owner's phones changed."""
    server = socketio.server
    for sid, _eio_sid in list(server.manager.get_participants("/", None)):
        environ = server.get_environ(sid, namespace="/")
        if environ:
            socketio.emit("access", _access_of(app.request_class(environ)), to=sid)


@socketio.on("connect")
def handle_connect():
    """Send the connecting client the current state.

    Every event is addressed to that client. A broadcast does not reach a
    client whose connect handler is still running (python-socketio 5.19.1),
    and the clients already connected have this state.
    """
    print("Client connected")
    sid = request.sid
    _send_access(to=sid)
    _emit_sim_snapshot(to=sid)
    _send_recent_sim_problems(to=sid)
    _emit_profiles(to=sid)
    if power_monitor and power_monitor.status:
        socketio.emit("power_status", power_monitor.status.to_dict(), to=sid)
    _send_storage_status(to=sid)
    socketio.emit("club_changed", _club_data(active_club), to=sid)
    _emit_measuring_status(measuring_status.snapshot(), to=sid)
    notice = clock_service.recent_notice() if clock_service is not None else None
    if notice is not None:
        socketio.emit("clock_set", notice, to=sid)
    if monitor:
        _send_session_state(sid, include_runtime_meta=True)
        socketio.emit("trigger_status", _get_trigger_status(), to=sid)


@socketio.on("disconnect")
def handle_disconnect():
    """Handle client disconnection."""
    print("Client disconnected")


@socketio.on("get_trigger_status")
def handle_get_trigger_status():
    """Get current trigger/mode status for debug UI."""
    socketio.emit("trigger_status", _get_trigger_status())


@socketio.on("set_club")
def handle_set_club(data):
    """Handle club selection change."""
    apply_club_selection(data)


def _payload_dict(data) -> dict:
    """Normalize a socket payload to a dict, ignoring anything else."""
    return data if isinstance(data, dict) else {}


def _emit_profiles(to: str | None = None) -> None:
    """Broadcast the authoritative roster + selection.

    Sent after every mutation, including rejected ones, so a stale client
    self-heals on the next round trip instead of needing an error event.

    ``to`` is one client's Socket.IO session id; without it every client gets
    the roster. The phones get it either way.
    """
    # Read and sent as one, or a slower pick would send the player before last.
    with _profiles_emit_lock:
        snapshot = get_profile_store().snapshot()
        socketio.emit("profiles", {**snapshot, "sim_player": _sim_player_hint()}, to=to)
        _publish_phone_event(build_profiles_event(snapshot))
        _share_player_with_sims()
    _shots_site_changed()


def request_profiles(_payload=None):
    """Broadcast the roster, as Socket.IO ``get_profiles`` does."""
    _emit_profiles()
    return {"status": "sent"}, 200


def apply_active_profile(payload=None):
    """Change which profile shots are attributed to, then broadcast the roster.

    The roster goes out even when the id is unknown, so every client converges
    on the unchanged selection.
    """
    store = get_profile_store()
    applied = store.set_active(_payload_dict(payload).get("profile_id"))
    _emit_profiles()
    if not applied:
        return {"error": "Unknown profile"}, 404
    return {"status": "applied", "active_profile_id": store.get_active().id}, 200


@socketio.on("get_profiles")
def handle_get_profiles():
    """Send the roster to a client that asked for it."""
    request_profiles()


@socketio.on("set_active_profile")
def handle_set_active_profile(data=None):
    """Change which profile shots are attributed to."""
    apply_active_profile(data)


@socketio.on("add_profile")
def handle_add_profile(data=None):
    """Add a profile and make it active."""
    global last_sim_player  # pylint: disable=global-statement
    store = get_profile_store()
    name = _payload_dict(data).get("name")
    with _add_profile_lock:
        asked = clean_profile_name(name).casefold()
        from_sim = clean_profile_name(last_sim_player["name"]) if last_sim_player else ""
        is_sims = bool(asked) and asked == from_sim.casefold()
        # A second tap on "Add Riley" picks that player instead of making a namesake.
        match = store.sim_player_match(name) if is_sims else None
        if match is not None:
            store.set_active(match.id)
        else:
            match = store.add(name, origin=ORIGIN_MONITOR)
        if is_sims and match is not None:
            # The game's player is on the roster and active: it is followed now.
            last_sim_player = {
                **last_sim_player,
                "name": match.name,
                "followed": True,
                "reason": None,
            }
    _emit_profiles()


@socketio.on("rename_profile")
def handle_rename_profile(data=None):
    """Rename a profile. Its shots keep their id and stay attached."""
    payload = _payload_dict(data)
    get_profile_store().rename(payload.get("profile_id"), payload.get("name"))
    _emit_profiles()


@socketio.on("set_profile_bag")
def handle_set_profile_bag(data=None):
    """Change which clubs a player carries. Their shots stay as they were saved."""
    payload = _payload_dict(data)
    get_profile_store().set_bag(payload.get("profile_id"), payload.get("clubs"))
    _emit_profiles()


@socketio.on("remove_profile")
def handle_remove_profile(data=None):
    """Delete a profile. Refused for the active, the last, or one with session rows."""
    profile_id = str(_payload_dict(data).get("profile_id") or "").strip()
    if profile_id and _profile_has_session_rows(profile_id):
        _emit_profiles()
        return
    get_profile_store().remove(profile_id)
    _emit_profiles()


@socketio.on("set_training_implement")
def handle_set_training_implement(data):
    """Handle swing speed training implement selection."""
    implement = data.get("implement", "driver") if isinstance(data, dict) else "driver"
    label = TRAINING_IMPLEMENT_LABELS.get(implement)
    if not label:
        socketio.emit("training_implement_error", {"error": "Unknown training implement"})
        return

    with _training_implement_lock:
        if monitor and hasattr(monitor, "set_training_implement"):
            monitor.set_training_implement(implement, label)
        socketio.emit(
            "training_implement_changed",
            {"implement": implement, "label": label},
        )


def _profile_has_session_rows(profile_id: str) -> bool:
    """True when the live session still has rows stamped with this profile."""
    from .swing_speed import SwingSpeedMonitor  # pylint: disable=import-outside-toplevel

    if not monitor or not profile_id:
        return False

    if isinstance(monitor, (SwingSpeedMonitor, MockSwingSpeedMonitor)):
        return any(getattr(event, "profile_id", "") == profile_id for event in monitor.get_events())

    if hasattr(monitor, "get_shots"):
        return any(getattr(shot, "profile_id", "") == profile_id for shot in monitor.get_shots())
    return False


def _clear_profile_rows(profile_id: str) -> None:
    """Remove one profile's shots or swing-speed reps from the active monitor.

    Matching is exact on the id. The old name-keyed code folded case, so two
    profiles whose names differed only in case cleared each other.
    """
    from .swing_speed import SwingSpeedMonitor  # pylint: disable=import-outside-toplevel

    if not monitor or not profile_id:
        return

    if isinstance(monitor, (SwingSpeedMonitor, MockSwingSpeedMonitor)):
        events = getattr(monitor, "_events", None)
        if events is not None:
            events[:] = [
                event for event in events if getattr(event, "profile_id", "") != profile_id
            ]
        return

    shots = getattr(monitor, "_shots", None)
    if shots is not None:
        removed = [shot for shot in shots if getattr(shot, "profile_id", "") == profile_id]
        shots[:] = [shot for shot in shots if getattr(shot, "profile_id", "") != profile_id]
        for shot in removed:
            _unregister_camera_replay(shot)
        return

    if hasattr(monitor, "clear_session"):
        monitor.clear_session()


def apply_clear_session(payload=None):
    """Clear recorded rows for one profile (default: the active one)."""
    raw_id = _payload_dict(payload).get("profile_id")
    profile_id = str(raw_id).strip() if raw_id else get_profile_store().get_active().id
    _clear_profile_rows(profile_id)
    socketio.emit(
        "session_cleared",
        {"profile_id": profile_id, "shots": _session_shots()},
    )
    _publish_phone_event(build_session_cleared_event(profile_id))
    return {"status": "cleared", "profile_id": profile_id}, 200


@socketio.on("clear_session")
def handle_clear_session(data=None):
    """Clear recorded rows for one profile only."""
    apply_clear_session(data)


@socketio.on("upload_cloud")
def handle_upload_cloud():
    """Manually trigger upload of completed session logs."""
    threading.Thread(target=_run_cloud_push_for_ui, daemon=True).start()


@socketio.on("get_session")
def handle_get_session():
    """Send the session to the client that asked; the others have it."""
    if monitor:
        _send_session_state(request.sid)


def _stored_shot(timestamp) -> dict | None:
    """The stored shot hit at this moment, as the history shows it."""
    moment = shot_moment(timestamp)
    if moment is None:
        return None
    shots = _shot_history()["shots"]
    return next((shot for shot in shots if shot_moment(shot.get("shot_at")) == moment), None)


def apply_delete_shot(payload):
    """Delete one recorded shot or swing-speed rep, keyed by its timestamp.

    It can be on screen or only stored, from any day and for any player. Only
    the session forgets it. Stored copies stay as they are and the shot history
    marks them ``deleted``.
    """
    timestamp = payload.get("timestamp") if isinstance(payload, dict) else None
    known_as = _known_timestamps(timestamp)
    in_session = _delete_session_row(timestamp)
    stored = None if in_session else _stored_shot(timestamp)

    if not in_session and stored is None:
        socketio.emit("delete_shot_error", {"error": "Shot not found"})
        return {"error": "Shot not found"}, 404

    remembered = True
    # Two screens can ask for the same shot; the second finds it done.
    if in_session or not stored["deleted"]:
        try:
            _deleted_shots().add(timestamp)
            _shots_site_changed()
        except OSError as error:
            remembered = False
            logger.error("[HISTORY] could not remember a deleted shot: %s", error)
    if not in_session and not remembered:
        # The mark is all there is to deleting a stored shot, so nothing happened.
        socketio.emit("delete_shot_error", {"error": "The deletion could not be saved"})
        return {"error": "The deletion could not be saved"}, 500

    _send_session_state()
    # The stored shots now carry the mark, so a screen can read them again.
    # When the mark could not be saved, the screen says that the shot still counts.
    socketio.emit("shot_deleted", {"timestamp": timestamp, "remembered": remembered})
    # Remembered so a phone that is away now hears of it when it reconnects.
    # A phone may hold a re-dated shot under either of its times: name both.
    for known in known_as:
        phone_shot_cache.remember_deletion(known)
        _publish_phone_event(build_shot_deleted_event(known))
    return {"status": "deleted", "timestamp": timestamp}, 200


@socketio.on("delete_shot")
def handle_delete_shot(data):
    """Delete one recorded shot or swing-speed rep, from this session or an earlier one."""
    apply_delete_shot(data)


@socketio.on("simulate_shot")
def handle_simulate_shot(data=None):
    """Simulate a shot (only works in mock mode).

    ``{"fail": true}`` simulates a capture the radar could not process.
    """
    if isinstance(monitor, MockLaunchMonitor):
        monitor.simulate_shot(fail=bool(_payload_dict(data).get("fail")))
    elif isinstance(monitor, MockSwingSpeedMonitor):
        monitor.simulate_shot()


@socketio.on("toggle_debug")
def handle_toggle_debug():
    """Toggle debug mode on/off."""
    global debug_mode  # pylint: disable=global-statement

    debug_mode = not debug_mode

    if debug_mode:
        log_path = start_debug_logging()
        socketio.emit("debug_toggled", {"enabled": True, "log_path": log_path})
        print("Debug mode ENABLED")
    else:
        stop_debug_logging()
        socketio.emit("debug_toggled", {"enabled": False})
        print("Debug mode DISABLED")


@socketio.on("get_debug_status")
def handle_get_debug_status():
    """Get current debug mode status."""
    socketio.emit(
        "debug_status",
        {
            "enabled": debug_mode,
            "log_path": str(debug_log_path) if debug_log_path else None,
        },
    )


# Radar tuning state
radar_config = {
    "min_speed": 10,
    "max_speed": 220,
    "min_magnitude": 0,
    "transmit_power": 0,
}


# Prevent concurrent recovery requests from issuing overlapping serial commands.
_manual_radar_recovery_lock = threading.Lock()


@socketio.on("reinitialize_radar")
def handle_reinitialize_radar():
    """Operator-requested OPS recovery; sound-trigger mode only, no flash writes."""
    from .rolling_buffer.monitor import RollingBufferMonitor  # pylint: disable=import-outside-toplevel

    if mock_mode or not isinstance(monitor, RollingBufferMonitor):
        return {"ok": False, "message": "Recovery requires a real rolling-buffer radar"}
    if getattr(monitor, "trigger_type", None) != "sound":
        return {"ok": False, "message": "Recovery is available only in sound-trigger mode"}
    if not _manual_radar_recovery_lock.acquire(blocking=False):
        return {"ok": False, "message": "A radar recovery is already running"}
    try:
        logger.warning("[SERVER] Manual OPS radar reinitialisation requested from Debug menu")
        monitor.reinitialize_radar()
        return {
            "ok": True,
            "message": "Radar configuration sent. Test a sound trigger to verify recovery.",
        }
    except Exception as exc:  # pylint: disable=broad-except
        logger.exception("[SERVER] Manual OPS radar reinitialisation failed")
        return {"ok": False, "message": f"Reinitialisation failed: {exc}"}
    finally:
        _manual_radar_recovery_lock.release()


@socketio.on("get_radar_config")
def handle_get_radar_config():
    """Get current radar configuration."""
    socketio.emit("radar_config", radar_config)


@socketio.on("set_radar_config")
def handle_set_radar_config(data):
    """Update radar configuration."""
    global radar_config  # pylint: disable=global-statement

    if not monitor or (mock_mode and not mock_swing_speed_mode):
        log_session_error(
            "Radar config update rejected: radar not connected",
            component="server",
            context={"stage": "set_radar_config", "mock_mode": mock_mode},
        )
        socketio.emit("radar_config_error", {"error": "Radar not connected"})
        return

    try:
        from .swing_speed import SwingSpeedMonitor  # pylint: disable=import-outside-toplevel

        is_swing_speed = isinstance(monitor, (SwingSpeedMonitor, MockSwingSpeedMonitor))

        # Update min speed filter
        if "min_speed" in data:
            new_min = int(data["min_speed"])
            monitor.radar.set_min_speed_filter(new_min)
            if is_swing_speed:
                monitor.trigger_threshold_mph = float(new_min)
            radar_config["min_speed"] = new_min
            print(f"Set min speed filter: {new_min} mph")

        # Update max speed filter. 0 must still be forwarded: AN-010-AD (p10)
        # defines "R<0 resets to no limit", so it is how the UI clears a
        # previously-set ceiling. Swallowing it would leave the old ceiling
        # active on the radar while radar_config claimed no limit.
        if "max_speed" in data:
            new_max = int(data["max_speed"])
            monitor.radar.set_max_speed_filter(new_max)
            if is_swing_speed:
                monitor.max_speed_mph = None if new_max <= 0 else float(new_max)
            radar_config["max_speed"] = new_max
            print(f"Set max speed filter: {new_max} mph")

        # Update magnitude filter
        if "min_magnitude" in data:
            new_mag = int(data["min_magnitude"])
            monitor.radar.set_magnitude_filter(min_mag=new_mag)
            radar_config["min_magnitude"] = new_mag
            print(f"Set min magnitude filter: {new_mag}")

        # Update transmit power (0=max, 7=min)
        if "transmit_power" in data:
            new_power = int(data["transmit_power"])
            if 0 <= new_power <= 7:
                monitor.radar.set_transmit_power(new_power)
                radar_config["transmit_power"] = new_power
                print(f"Set transmit power: {new_power}")

        # Log config change
        session_logger = get_session_logger()
        if session_logger:
            session_logger.log_config_change(radar_config.copy(), source="user")

        # Legacy debug logging
        if debug_mode and debug_log_file:
            entry = {
                "timestamp": datetime.now().isoformat(),
                "type": "config_change",
                "config": radar_config.copy(),
            }
            debug_log_file.write(json.dumps(entry) + "\n")
            debug_log_file.flush()

        socketio.emit("radar_config", radar_config)

    except Exception as e:
        logger.warning("[SERVER] Error setting radar config: %s", e, exc_info=True)
        log_session_error(
            "Radar config update failed",
            component="server",
            context={"stage": "set_radar_config", "requested": data},
            exc=e,
        )
        socketio.emit("radar_config_error", {"error": str(e)})


@socketio.on("shutdown")
def handle_shutdown(data=None):
    """Cleanly shut down the server and all hardware (``{"target": "system"}`` powers off)."""
    if not is_local_request(request.headers.get("Origin"), request.host):
        logger.warning(
            "[SERVER] Shutdown refused (WebSocket): foreign origin %r",
            request.headers.get("Origin"),
        )
        socketio.emit("shutdown_error", {"error": "foreign_origin"}, to=request.sid)
        return
    target = data.get("target") if isinstance(data, dict) else None
    logger.info("[SERVER] Shutdown requested from UI (WebSocket, target=%s)", target or "app")
    body, status = _begin_shutdown(target)
    if status != 200:
        socketio.emit("shutdown_error", body, to=request.sid)
        return
    socketio.emit("shutdown_ack", {"message": "Shutting down...", **body})


def on_shot_processing(state: str) -> None:
    """Forward the rolling-buffer processing lifecycle to the UI."""
    _mark_swing_activity()
    socketio.emit("shot_processing", {"state": state})
    try:
        _publish_phone_event(build_shot_processing_event(state))
    except ValueError:
        logger.warning("[SERVER] Ignoring invalid shot processing state %r", state)


def _forward_shot_to_simulators(shot: Shot) -> None:
    """Resolve a shot once and fan it out to every simulator.

    The shot pipeline is untouched: this is called after the UI emit and never
    raises into it. A connector that is momentarily down (a dropped link, or the
    network switching between home Wi-Fi and the Pi's hotspot) holds the shot
    and sends it as soon as it reconnects, so a swing isn't lost to the switch.
    """
    if not sim_connectors:
        return
    if shot.ball_speed_source == "unsure":
        # A wrong speed would count as a stroke in the round; the golfer hits again.
        logger.info("[sim] shot #%s not sent: its speed is unsure", shot.shot_number)
        socketio.emit(
            "sim_shot_dropped",
            {
                "reason": "ball speed unsure",
                "status_reason_code": shot.status_reason_code,
                "status_reason": shot.status_reason,
            },
        )
        return
    try:
        resolved = resolve_shot(shot, sim_player_state)
    except IncompleteShotError as e:
        logger.warning("[sim] shot not sendable: %s", e)
        socketio.emit("sim_shot_dropped", {"reason": str(e)})
        return

    values = resolved.as_values()

    def _delivered_to(connector) -> Callable[[], None]:
        def _on_delivered() -> None:
            _recent_sim_problems.pop((connector.name, resolved.shot_number), None)
            sl = get_session_logger()
            if sl:
                sl.log_sim_send(
                    target=connector.name,
                    shot_number=resolved.shot_number,
                    provenance=resolved.provenance,
                    values=values,
                )
            socketio.emit(
                "sim_shot",
                {
                    "target": connector.name,
                    "shot_number": resolved.shot_number,
                    "fields": connector.codec.fields_for_target(),
                    "values": values,
                    "provenance": resolved.provenance,
                },
            )
            if debug_mode:
                measured = sum(1 for p in resolved.provenance.values() if p == "measured")
                estimated = len(resolved.provenance) - measured
                logger.info(
                    "[sim] → %s shot #%d: ball=%.1f vla=%.1f hla=%.1f spin=%.0f axis=%.1f "
                    "carry=%.1f (%dM/%dE)",
                    connector.name,
                    resolved.shot_number,
                    resolved.ball_speed_mph,
                    resolved.vla,
                    resolved.hla,
                    resolved.total_spin_rpm,
                    resolved.spin_axis_deg,
                    resolved.carry_yards,
                    measured,
                    estimated,
                )

        return _on_delivered

    def _problem_with(connector) -> Callable[[str], None]:
        def _on_problem(problem: str) -> None:
            sl = get_session_logger()
            if sl:
                sl.log_sim_problem(
                    target=connector.name, shot_number=resolved.shot_number, problem=problem
                )
            _emit_sim_problem(connector, resolved.shot_number, shot, problem)

        return _on_problem

    # A shot plays in one place: a stand-in sim (config/sim.json "fallback", the
    # launch monitor's own copy of the game) is fed only while no other is connected.
    main_sim_up = any(
        getattr(connector, "is_connected", lambda: True)()
        for connector in sim_connectors
        if not getattr(connector, "fallback", False)
    )
    for connector in sim_connectors:
        if main_sim_up and getattr(connector, "fallback", False):
            continue
        # Sends are synchronous on this thread, in connector order. Local sims
        # ack in microseconds; a held shot goes out later on the connector's
        # own thread.
        try:
            sent_now = connector.deliver_shot(
                resolved,
                on_delivered=_delivered_to(connector),
                on_problem=_problem_with(connector),
            )
        except Exception as e:  # pylint: disable=broad-except
            # deliver_shot never raises by contract; a broken connector still
            # must not take the shot pipeline or the other connectors down.
            logger.warning("[sim] %s send failed: %s", connector.name, e)
            socketio.emit("sim_send_failed", {"target": connector.name, "reason": str(e)})
            continue
        if not sent_now:
            logger.info(
                "[sim] %s not connected; holding shot #%d for its reconnect",
                connector.name,
                resolved.shot_number,
            )
            _emit_sim_problem(connector, resolved.shot_number, shot, SHOT_WAITING)


# Problems still worth showing, for a screen that connects late or reloads:
# (target, shot number) -> (when, payload).
SIM_PROBLEM_SHOWN_S = 60.0
_recent_sim_problems: dict[tuple[str, int], tuple[float, dict]] = {}


def _send_recent_sim_problems(to: str) -> None:
    """Give one newly connected screen the lines the others are showing."""
    now = time.monotonic()
    for at, payload in list(_recent_sim_problems.values()):
        if now - at < SIM_PROBLEM_SHOWN_S:
            socketio.emit("sim_problem", payload, to=to)


def _emit_sim_problem(connector, sim_shot_number: int, shot: Shot, problem: str) -> None:
    """Tell the screen a shot is waiting for a simulator, or that it missed it.

    Said only of a sim that has been connected since the kiosk started: with no
    game running at all there is nothing for a shot to miss.
    """
    if not getattr(connector, "was_connected", True):
        return
    payload = {
        "target": connector.name,
        # The number the simulator knows it by, as in "sim_shot".
        "shot_number": sim_shot_number,
        # How the golfer knows it.
        "club": shot.club.value,
        "ball_speed_mph": shot.ball_speed_mph,
        "problem": problem,
    }
    now = time.monotonic()
    for key, (at, _payload) in list(_recent_sim_problems.items()):
        if now - at >= SIM_PROBLEM_SHOWN_S:
            _recent_sim_problems.pop(key, None)
    _recent_sim_problems[(connector.name, sim_shot_number)] = (now, payload)
    socketio.emit("sim_problem", payload)


def _sim_on_status(target: str, event) -> None:
    """Relay a connector status change to the UI and session log."""
    state = event.state.value
    if state == "connected":
        logger.info("[sim] %s connected (%s:%s)", target, event.host, event.port)
    elif state == "reconnecting":
        logger.info(
            "[sim] %s reconnecting — %s; attempt %s, retry in %.0fs",
            target,
            event.message or "disconnect reason unavailable",
            event.attempt,
            event.next_retry_in_s,
        )
    elif state == "error":
        logger.warning("[sim] %s error: %s", target, event.message)
    elif debug_mode:
        logger.info("[sim] %s %s", target, state)
    socketio.emit(
        "sim_status",
        {
            "target": target,
            "state": event.state.value,
            "host": event.host,
            "port": event.port,
            "attempt": event.attempt,
            "next_retry_in_s": event.next_retry_in_s,
            "message": event.message,
            "peer": event.peer,
            "place": event.place,
            "away": event.away,
            "fallback": event.fallback,
        },
    )
    sl = get_session_logger()
    if sl:
        sl.log_sim_status(
            target=target,
            state=event.state.value,
            host=event.host,
            port=event.port,
            message=event.message,
            attempt=event.attempt,
            next_retry_in_s=event.next_retry_in_s,
        )


def _sim_on_inbound(target: str, event) -> None:
    """Apply an inbound simulator event (player/club update, error, ack)."""
    global active_club, active_club_from_sim  # pylint: disable=global-statement
    if isinstance(event, (ShotAck, SimError)) and event.since_shot_s is not None:
        sl = get_session_logger()
        if sl:
            sl.log_sim_reply(
                target=target,
                ok=isinstance(event, ShotAck) and event.ok,
                message=event.message,
                since_shot_s=event.since_shot_s,
            )
    if isinstance(event, PlayerUpdate):
        if event.name is not None or event.named:
            _follow_sim_player(target, event.name)
        sim_player_state.apply(event)
        club_value = sim_player_state.club.value
        if event.ignored_club is not None:
            logger.info(
                "[sim] ← %s player update: club=%s ignored (the game's own pick; "
                "clubs are picked on the monitor or by hand in the game)",
                target,
                event.ignored_club.value,
            )
        elif event.club is None:
            logger.info("[sim] ← %s player update without a club", target)
        else:
            logger.info("[sim] ← %s player update: club=%s", target, club_value)
        socketio.emit(
            "sim_player",
            {"target": target, "handed": sim_player_state.handed, "club": club_value},
        )
        sl = get_session_logger()
        if sl:
            sl.log_sim_player(target=target, handed=sim_player_state.handed, club=club_value)
        if event.club is None:
            # A distance-only update (Open-Birdie after every shot) names no
            # club; re-applying the sim's last one undid a pick made on the Pi.
            return
        # The monitor owns current-club state for shot tagging and carry/spin
        # model selection; keep it in sync with the sim's canonical club, under
        # the name it has in this player's bag.
        club = club_in_bag(sim_player_state.club, get_profile_store().get_active().bag)
        with club_selection_lock:
            monitor_updated = True
            if monitor is not None:
                try:
                    monitor.set_club(club)
                except Exception:  # pylint: disable=broad-except
                    logger.exception("[sim] monitor.set_club failed")
                    monitor_updated = False
            if monitor_updated:
                active_club = club
                active_club_from_sim = True
                _broadcast_club_selection(active_club)
    elif isinstance(event, SimError):
        logger.warning("[sim] ← %s error: %s", target, event.message)
        socketio.emit("sim_status", {"target": target, "state": "error", "message": event.message})
    elif isinstance(event, ShotAck):
        if not event.ok:
            logger.info("[sim] ← %s rejected shot %s: %s", target, event.shot_number, event.message)
        elif debug_mode:
            logger.info("[sim] ← %s ack: shot %s ok", target, event.shot_number)


def _apply_club_delivery(shot: Shot) -> None:
    """Fill face angle, lofts and spin axis from the D-plane (openflight.d_plane).

    Runs once launch angles and club delivery are final, so a camera-fused
    club path counts, and before carry so the trajectory curves with the axis.
    Mock shots keep the direction their generator chose.
    """
    if shot.mode == "mock":
        return
    delivery = estimate_club_delivery(shot, include_gear_effect_clubs=wood_spin_axis_enabled)
    shot.face_angle_deg = _round_or_none(delivery.face_angle_deg)
    shot.face_to_path_deg = _round_or_none(delivery.face_to_path_deg)
    shot.dynamic_loft_deg = _round_or_none(delivery.dynamic_loft_deg)
    shot.spin_loft_deg = _round_or_none(delivery.spin_loft_deg)
    shot.spin_axis_deg = _round_or_none(delivery.spin_axis_deg)
    shot.delivery_club_path_source = delivery.club_path_source
    shot.delivery_attack_angle_source = delivery.attack_angle_source
    if shot.spin_axis_deg is not None:
        logger.info(
            "[SERVER] Spin axis: %+.1f° (face %+.1f°, path %+.1f° from %s, attack from %s)",
            shot.spin_axis_deg,
            delivery.face_angle_deg,
            delivery.face_angle_deg - delivery.face_to_path_deg,
            delivery.club_path_source,
            delivery.attack_angle_source,
        )
    elif delivery.face_angle_deg is not None:
        logger.info(
            "[SERVER] Spin axis withheld: %s (face %+.1f°)",
            delivery.spin_axis_withheld,
            delivery.face_angle_deg,
        )


def _round_or_none(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def _apply_calculated_spin(shot: Shot) -> bool:
    """Replace radar-measured spin with the kinematic estimate.

    The 24 GHz OPS return carries no usable spin line (see
    spin_estimate.py), so when the vertical launch angle was actually
    measured (radar/camera, not the club-table estimate), spin_rpm is
    rewritten with 170*v*sin(LA)^1.2. The displaced measured value is
    kept in spin_rpm_measured for offline scoring. Returns True when
    the shot was rewritten.

    With ``--spin-model club-anchored`` the club's typical spin, adjusted
    for ball speed and (when measured) launch, is used instead; see
    _apply_club_anchored_spin.
    """
    if spin_model == SPIN_MODEL_CLUB_ANCHORED:
        return _apply_club_anchored_spin(shot)
    if shot.launch_angle_vertical is None:
        return False
    if shot.launch_angle_vertical_source not in ("radar", "camera"):
        return False
    spin_calc = calculated_spin_rpm(shot.ball_speed_mph, shot.launch_angle_vertical)
    if spin_calc is None:
        return False
    shot.spin_rpm_measured = shot.spin_rpm
    shot.spin_rpm = spin_calc
    shot.spin_confidence = SPIN_CONFIDENCE_HIGH
    shot.spin_source = "calculated"
    shot.spin_rejection_reason = None
    logger.info(
        "[SERVER] Calculated spin: %.0f rpm (v=%.1f mph, LA=%.1f deg, measured was %s)",
        spin_calc,
        shot.ball_speed_mph,
        shot.launch_angle_vertical,
        "%.0f rpm" % shot.spin_rpm_measured if shot.spin_rpm_measured else "none",
    )
    return True


def _apply_club_anchored_spin(shot: Shot) -> bool:
    """Replace spin with the club-anchored estimate (see spin_estimate.py).

    A measured launch angle (radar or camera) adjusts it; a table estimate
    does not. The displaced value is kept in spin_rpm_measured. The source
    stays "calculated" so phones, BLE and reports keep their labels.
    """
    measured_launch = (
        shot.launch_angle_vertical
        if shot.launch_angle_vertical_source in ("radar", "camera")
        else None
    )
    spin_calc = club_anchored_spin_rpm(shot.club, shot.ball_speed_mph, measured_launch)
    if spin_calc is None:
        return False
    shot.spin_rpm_measured = shot.spin_rpm
    shot.spin_rpm = spin_calc
    shot.spin_confidence = SPIN_CONFIDENCE_HIGH
    shot.spin_source = "calculated"
    shot.spin_rejection_reason = None
    logger.info(
        "[SERVER] Club-anchored spin: %.0f rpm (%s, v=%.1f mph, LA=%s, measured was %s)",
        spin_calc,
        getattr(shot.club, "value", shot.club),
        shot.ball_speed_mph,
        "%.1f deg" % measured_launch if measured_launch is not None else "not measured",
        "%.0f rpm" % shot.spin_rpm_measured if shot.spin_rpm_measured else "none",
    )
    return True


# Confidence floor/ceiling for measured angles. A measured angle always beats
# the table fallback (0.5), but only a corroborated, tightly-agreeing estimate
# earns the top of the range.
ANGLE_CONFIDENCE_FLOOR = 0.55
ANGLE_CONFIDENCE_CEILING = 0.95
VERTICAL_SPREAD_FULL_CONFIDENCE_DEG = 2.0
VERTICAL_SPREAD_ZERO_CONFIDENCE_DEG = 10.0


def vertical_confidence(measurement) -> float:
    """Vertical launch confidence from channel agreement and corroboration.

    ``component_std_deg`` measures cross-channel disagreement, which only
    means something when two channels were actually compared. When
    ``single_channel`` is set, that comparison never happened: the value is
    either ``None`` (no second component existed) or describes a
    disagreement that was already resolved by discarding the bad channel --
    reusing it as a spread penalty would double-count a fault this function
    already derates via SINGLE_CHANNEL_CONFIDENCE_FACTOR, and np.std of the
    one surviving value is spuriously 0.0 ("perfect agreement") in the
    discarded-channel case. So single-channel results never derive their
    agreement score from component_std_deg at all -- both single-channel
    states (no second channel, or one caught and discarded) get the same
    fixed "one channel, no corroboration" score before the derating factor
    is applied, which is the honest answer: in both cases we have exactly
    one channel's word for it.
    """
    single_channel = getattr(measurement, "single_channel", False)
    spread = getattr(measurement, "component_std_deg", None)
    if single_channel or spread is None:
        # The `spread is None` half of this is defensive only: reachable
        # today solely via single_channel (handled above), kept in case a
        # future corroborated estimator omits component_std_deg.
        score = 0.5
    else:
        span = VERTICAL_SPREAD_ZERO_CONFIDENCE_DEG - VERTICAL_SPREAD_FULL_CONFIDENCE_DEG
        score = 1.0 - (float(spread) - VERTICAL_SPREAD_FULL_CONFIDENCE_DEG) / span
        score = min(1.0, max(0.0, score))
    if single_channel:
        from .iwr6843.lcmf import (  # pylint: disable=import-outside-toplevel
            SINGLE_CHANNEL_CONFIDENCE_FACTOR,
        )

        score *= SINGLE_CHANNEL_CONFIDENCE_FACTOR
    span = ANGLE_CONFIDENCE_CEILING - ANGLE_CONFIDENCE_FLOOR
    return round(ANGLE_CONFIDENCE_FLOOR + span * score, 3)


def horizontal_confidence_from(coherence: float | None) -> float:
    """Horizontal launch confidence from HLCMF-v0 coherence."""
    if coherence is None:
        return 0.0
    return round(min(ANGLE_CONFIDENCE_CEILING, max(0.0, float(coherence))), 3)


def _apply_radar_launch(shot: Shot, measurement) -> None:
    """Write an accepted LCMF-v1 measurement's launch angles onto the shot.

    ``measurement`` needs ``angle_deg`` plus the evidence ``vertical_confidence``
    reads, and optionally ``horizontal_deg``/``horizontal_confidence``. Shared by
    the live IWR6843 path and radar-only measured shots so both carry the same
    sources and confidences.

    With --max-single-channel-spread set, a single-channel vertical whose
    channels disagreed by more than that is left off the shot, so the club
    and speed estimate stands in; the horizontal is still applied.
    """
    if getattr(measurement, "angle_deg", None) is None:
        pass  # sideways only: the estimate fills the vertical later
    elif _single_channel_launch_withheld(measurement):
        logger.info(
            "[SERVER] Launch %.1f deg withheld: one channel's word, channels "
            "%.1f deg apart (limit %.1f); the estimate stands in",
            measurement.angle_deg,
            measurement.component_std_deg,
            single_channel_max_spread_deg,
        )
    else:
        shot.launch_angle_vertical = measurement.angle_deg
        # Device-level provenance is retained in iwr6843_capture. The
        # public Shot contract uses "radar" for all measured radar angles.
        shot.launch_angle_vertical_source = "radar"
        shot.launch_angle_vertical_confidence = vertical_confidence(measurement)
        shot.launch_angle_confidence = shot.launch_angle_vertical_confidence
        shot.angle_source = "radar"
    horizontal_deg = getattr(measurement, "horizontal_deg", None)
    if horizontal_deg is not None:
        shot.iwr6843_horizontal_deg = horizontal_deg
        shot.iwr6843_horizontal_confidence = horizontal_confidence_from(
            getattr(measurement, "horizontal_confidence", None)
        )
        shot.launch_angle_horizontal = horizontal_deg
        shot.launch_angle_horizontal_confidence = shot.iwr6843_horizontal_confidence
        shot.launch_angle_horizontal_source = "radar"


def _single_channel_launch_withheld(measurement) -> bool:
    """Whether --max-single-channel-spread withholds this vertical launch.

    Garage, 2026-11-19: every 6-iron launch read at 21-31 deg was a
    single-channel result whose two channels had disagreed by 4-12 deg of
    spread (readings 9-25 deg apart); every two-channel result stayed at
    5-18 deg. Only a measured disagreement counts: a single channel with no
    second component (spread None) is kept.
    """
    if single_channel_max_spread_deg is None:
        return False
    if not getattr(measurement, "single_channel", False):
        return False
    spread = getattr(measurement, "component_std_deg", None)
    return spread is not None and spread > single_channel_max_spread_deg


# The recorder's camera fits one straight ball flight (horizontal, vertical,
# start time) through the frames after impact. Its confidence grows with the
# frames the fitted track found the ball in: CAMERA_FIT_FULL_CONFIDENCE_HITS or
# more earns the ceiling, CAMERA_FIT_ZERO_CONFIDENCE_HITS or fewer only the
# floor, linearly in between (like the radar's channel-spread score above).
CAMERA_FIT_FULL_CONFIDENCE_HITS = 10
CAMERA_FIT_ZERO_CONFIDENCE_HITS = 3


def camera_fit_confidence(camera_launch: dict | None) -> float:
    """Launch confidence of the camera's ball-flight fit, from its ball hits.

    No diagnostics (or no hit count) means no evidence beyond the angle
    itself: the floor, which still beats the table estimate.
    """
    hits = (camera_launch or {}).get("hits")
    if hits is None:
        score = 0.0
    else:
        span = CAMERA_FIT_FULL_CONFIDENCE_HITS - CAMERA_FIT_ZERO_CONFIDENCE_HITS
        score = min(1.0, max(0.0, (hits - CAMERA_FIT_ZERO_CONFIDENCE_HITS) / span))
    span = ANGLE_CONFIDENCE_CEILING - ANGLE_CONFIDENCE_FLOOR
    return round(ANGLE_CONFIDENCE_FLOOR + span * score, 3)


def camera_horizontal_confidence(camera_launch: dict | None) -> float:
    """Horizontal launch confidence of the camera's fit.

    A camera sideways angle is a start direction only against a target line
    the recorder knows (``aim_status`` "set", or "scene_lost" with the last
    good correction). Unaimed, moved since it was aimed (the recorder then
    omits it), or with no aim reported, it is shown at the floor, which keeps
    it below ``SPIN_AXIS_MIN_HORIZONTAL_CONFIDENCE`` so the D-plane derives no
    spin axis from it.
    """
    if (camera_launch or {}).get("aim_status") not in CAMERA_AIMED_STATUSES:
        return ANGLE_CONFIDENCE_FLOOR
    return camera_fit_confidence(camera_launch)


def _apply_camera_launch(
    shot: Shot,
    vertical_deg: float | None,
    horizontal_deg: float | None,
    camera_launch: dict | None,
) -> None:
    """Write the swing recorder's camera launch angles onto the shot.

    The camera's own fit evidence (``camera_launch``) sets the confidences.
    ``--max-single-channel-spread`` never applies: that gate judges the radar's
    channels, and a camera angle has none.
    """
    if vertical_deg is not None:
        shot.launch_angle_vertical = vertical_deg
        shot.launch_angle_vertical_source = "camera"
        shot.launch_angle_vertical_confidence = camera_fit_confidence(camera_launch)
        shot.launch_angle_confidence = shot.launch_angle_vertical_confidence
        shot.angle_source = "camera"
    if horizontal_deg is not None:
        shot.launch_angle_horizontal = horizontal_deg
        shot.launch_angle_horizontal_confidence = camera_horizontal_confidence(camera_launch)
        shot.launch_angle_horizontal_source = "camera"


def _apply_recorder_club_delivery(shot: Shot, delivery: ClubDelivery) -> None:
    """Hand the recorder's camera club path and attack angle to the D-plane.

    They go where ``d_plane.trusted_club_path``/``trusted_attack_angle`` read
    a camera delivery: the camera-fused fields, with the recorder's tier. At a
    ``TRUSTED_DELIVERY_TIERS`` tier they drive face angle, lofts and spin axis
    in ``_apply_club_delivery`` (source "camera"), and simulators get them; a
    "low" one is shown as experimental only. ``club_path_deg``/``club_angle_deg``
    stay a club radar's.
    """
    shot.experimental_fused_status = RECORDER_CAMERA_DELIVERY_STATUS
    if delivery.club_path_deg is not None:
        shot.experimental_fused_club_path_deg = delivery.club_path_deg
        shot.experimental_fused_club_path_confidence = delivery.confidence
    if delivery.attack_angle_deg is not None:
        shot.experimental_fused_attack_angle_deg = delivery.attack_angle_deg
        shot.experimental_fused_attack_angle_confidence = delivery.confidence


def _carries_recorder_camera_results(shot: Shot) -> bool:
    """Whether the recorder already measured this swing with its camera."""
    return (
        shot.launch_angle_vertical_source == "camera"
        or shot.launch_angle_horizontal_source == "camera"
        or shot.experimental_fused_status == RECORDER_CAMERA_DELIVERY_STATUS
    )


def _snapshot_inclinometer_for_shot(shot: Shot) -> None:
    """Attach the stable pre-impact enclosure orientation used by this shot."""
    if inclinometer_service is None or shot.mode == "mock":
        return

    impact_timestamp = shot.impact_timestamp or time.time()
    selection = inclinometer_service.snapshot_for_impact(impact_timestamp)
    data = selection.to_dict()
    data["zero_offset_deg"] = inclinometer_runtime_config.get("zero_offset_deg", 0.0)
    snapshot = selection.snapshot
    if snapshot is not None and iwr6843_runtime is not None:
        configured_tilt = math.degrees(iwr6843_runtime.calibration.tilt_rad)
        effective_tilt = configured_tilt + snapshot.calibrated_pitch_deg
        data.update(
            {
                "applied": True,
                "configured_iwr_tilt_deg": round(configured_tilt, 3),
                "effective_iwr_tilt_deg": round(effective_tilt, 3),
            }
        )
        logger.info(
            "[SERVER] Inclinometer pitch: raw %+.2fdeg, calibrated %+.2fdeg, "
            "IWR tilt %.2fdeg (age %.0fms)",
            snapshot.raw_pitch_deg,
            snapshot.calibrated_pitch_deg,
            effective_tilt,
            (selection.age_s or 0.0) * 1000.0,
        )
    else:
        data["applied"] = False
        logger.warning("[SERVER] Inclinometer correction not applied: %s", selection.status)
    shot.inclinometer = data


def _process_iwr6843_angle(shot: Shot) -> float | None:
    """Apply a correlated LCMF-v1 result without risking the OPS shot."""
    if iwr6843_runtime is None or shot.mode == "mock":
        return None

    started = time.time()
    try:
        shot_result = iwr6843_runtime.process_shot(
            impact_timestamp=shot.impact_timestamp,
            ball_speed_mph=shot.ball_speed_mph,
            club=shot.club.value,
            club_speed_mph=shot.club_speed_mph,
            tilt_deg=(
                shot.inclinometer.get("effective_iwr_tilt_deg")
                if shot.inclinometer and shot.inclinometer.get("applied")
                else None
            ),
        )
        capture = shot_result.capture
        measurement = shot_result.measurement
        club_path = getattr(shot_result, "club_path", None)
        if measurement is not None:
            shot.iwr6843_ball_range_evidence = getattr(measurement, "range_evidence", None)
        session_log = get_session_logger()
        if session_log:
            session_log.log_iwr6843_capture(
                shot_number=_shot_number_for_log(shot, session_log),
                shot_timestamp=shot.impact_timestamp,
                trigger_timestamp=(capture.trigger_timestamp if capture is not None else None),
                capture_path=(str(capture.path) if capture and capture.path else None),
                capture_bytes=(len(capture.raw) if capture and capture.raw else 0),
                dump_duration_s=(capture.dump_duration_s if capture is not None else None),
                capture_error=(
                    capture.error
                    if capture is not None
                    else "no capture matched the OPS impact timestamp"
                ),
                ball_speed_mph=shot.ball_speed_mph,
                measurement=(measurement.to_dict() if measurement is not None else None),
                club_path=(club_path.to_dict() if club_path is not None else None),
                temperature_report=(
                    getattr(capture, "temperature_report", None) if capture is not None else None
                ),
            )

        if capture is None:
            logger.warning("[SERVER] IWR6843 capture timed out; preserving OPS shot")
            _emit_iwr6843_trigger_status(
                shot,
                state="error",
                reason="no capture matched the OPS impact timestamp",
            )
        elif not capture.valid:
            logger.warning(
                "[SERVER] IWR6843 capture #%d failed: %s; preserving OPS shot",
                capture.sequence,
                capture.error,
            )
            _emit_iwr6843_trigger_status(
                shot,
                state="error",
                reason=capture.error or "invalid IWR6843 capture",
            )
        elif measurement is None:
            logger.warning("[SERVER] IWR6843 capture had no LCMF measurement")
            _emit_iwr6843_trigger_status(
                shot,
                state="rejected",
                reason="no LCMF measurement",
            )
        elif measurement.accepted:
            _apply_radar_launch(shot, measurement)
            horizontal_deg = getattr(measurement, "horizontal_deg", None)
            if horizontal_deg is not None:
                logger.info(
                    "[SERVER] IWR6843 TX2 horizontal proxy: %.2f° (coherence %.0f%%, status=%s)",
                    horizontal_deg,
                    (getattr(measurement, "horizontal_confidence", None) or 0.0) * 100,
                    getattr(measurement, "horizontal_status", None),
                )
            logger.info(
                "[SERVER] IWR6843 LCMF-v1 launch: %.2f° "
                "(%d snapshots/%d frames, component std %.2f°)",
                measurement.angle_deg,
                measurement.n_snapshots,
                measurement.n_frames,
                measurement.component_std_deg,
            )
            _emit_iwr6843_trigger_status(
                shot,
                state="accepted",
                reason="accepted",
                angle_deg=measurement.angle_deg,
            )
        else:
            logger.warning(
                "[SERVER] IWR6843 LCMF-v1 withheld angle: %s",
                measurement.status,
            )
            _emit_iwr6843_trigger_status(
                shot,
                state="rejected",
                reason=measurement.status,
            )

        # IWR club path/AoA remain experimental even when their internal
        # quality gates accept them. Publish them through the normal UI path,
        # but never populate the canonical club fields or silently label them
        # as production radar measurements.
        if club_path is not None:
            shot.iwr6843_club_range_evidence = getattr(club_path, "range_evidence", None)
            accepted_path = club_path.path_deg if club_path.accepted else None
            candidate_path = (
                accepted_path
                if accepted_path is not None
                else getattr(club_path, "candidate_path_deg", None)
            )
            candidate_attack = getattr(club_path, "candidate_attack_angle_deg", None)
            candidate_path_status = getattr(club_path, "candidate_path_status", None)
            shot.experimental_club_path_status = (
                club_path.status
                if accepted_path is not None
                else (
                    candidate_path_status
                    if candidate_path_status not in (None, "candidate_available")
                    else club_path.status
                )
            )
            shot.experimental_attack_angle_status = (
                getattr(club_path, "attack_angle_status", None) or club_path.status
            )
            if candidate_path is not None:
                shot.experimental_club_path_deg = round(candidate_path, 1)
            if candidate_attack is not None:
                shot.experimental_attack_angle_deg = round(candidate_attack, 1)
            if accepted_path is not None:
                logger.info(
                    "[SERVER] Experimental IWR6843 club path: %.2f° (confidence %.2f, %d frames)",
                    accepted_path,
                    club_path.confidence or 0.0,
                    club_path.n_frames,
                )
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.warning("[SERVER] IWR6843 processing error: %s", error, exc_info=True)
        log_session_error(
            "IWR6843 shot processing failed",
            component="server",
            context={
                "stage": "iwr6843",
                "ball_speed_mph": shot.ball_speed_mph,
                "club": shot.club.value,
            },
            exc=error,
        )
        _emit_iwr6843_trigger_status(shot, state="error", reason=str(error))
    return (time.time() - started) * 1000.0


def _emit_iwr6843_trigger_status(
    shot: Shot,
    *,
    state: str,
    reason: str,
    angle_deg: float | None = None,
) -> None:
    """Enrich the existing OPS trigger row with the correlated TI result."""
    iwr_status = {"state": state, "reason": reason}
    if angle_deg is not None:
        iwr_status["angle_deg"] = round(angle_deg, 2)
    socketio.emit(
        "trigger_diagnostic_update",
        {
            "timestamp": shot.timestamp.isoformat(),
            "iwr6843": iwr_status,
        },
    )


_CAMERA_ARCHIVE_UNSET = object()


def _load_camera_capture_archive(camera_capture) -> dict[str, object] | None:
    """Load one camera clip into memory for all per-shot estimators."""
    if camera_capture is None or not camera_capture.valid or not camera_capture.path:
        return None
    frames_path = Path(camera_capture.path) / "frames.npz"
    if not frames_path.exists():
        return None

    import numpy as np  # noqa: PLC0415  pylint: disable=import-outside-toplevel

    try:
        with np.load(frames_path) as archive:
            return {name: archive[name] for name in archive.files}
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.warning("[SERVER] Camera capture archive could not be loaded: %s", error)
        return None


def _fuse_camera_club_delivery(
    shot: Shot,
    camera_capture,
    camera_archive=_CAMERA_ARCHIVE_UNSET,
    *,
    reference_ball=None,
) -> None:
    """Impact-centered camera + IWR depth club delivery, experimentally."""
    try:
        from openflight.camera.club_delivery import (  # noqa: PLC0415
            CameraDeliveryGeometry,
            ChainedDelivery,
            estimate_chained_delivery,
        )

        fused = ChainedDelivery(status="rejected_no_camera_capture")
        if camera_capture is not None and camera_capture.valid and camera_capture.path:
            frames_path = Path(camera_capture.path) / "frames.npz"
            if frames_path.exists():
                archive = (
                    _load_camera_capture_archive(camera_capture)
                    if camera_archive is _CAMERA_ARCHIVE_UNSET
                    else camera_archive
                )
                if archive is None:
                    fused = ChainedDelivery(status="rejected_missing_camera_frames")
                else:
                    trigger_index = (
                        int(archive["pre_trigger_count"]) - 1
                        if "pre_trigger_count" in archive
                        else None
                    )
                    if iwr6843_runtime is None:
                        fused = ChainedDelivery(status="rejected_no_iwr_runtime")
                    else:
                        calibration = iwr6843_runtime.calibration
                        if calibration.tee_range_m is None:
                            fused = ChainedDelivery(status="rejected_missing_tee_geometry")
                        else:
                            fused = estimate_chained_delivery(
                                archive["frames"],
                                archive["host_timestamp_ns"],
                                trigger_index=trigger_index,
                                range_evidence=shot.iwr6843_club_range_evidence,
                                geometry=CameraDeliveryGeometry(
                                    camera_height_m=float(camera_capture_config["mount_height_m"]),
                                    radar_height_m=calibration.radar_height_m,
                                    tee_range_m=float(calibration.tee_range_m),
                                    ball_height_m=calibration.tee_ball_height_m,
                                    camera_lateral_offset_m=float(
                                        camera_capture_config.get("lateral_offset_m", 0.0)
                                    ),
                                    image_width_px=int(camera_capture_config["width"]),
                                    image_height_px=int(camera_capture_config["height"]),
                                    horizontal_pixel_sign=(
                                        -1.0
                                        if camera_capture_config.get("mirror_horizontal")
                                        else 1.0
                                    ),
                                    roll_correction_deg=float(
                                        camera_capture_config.get("roll_correction_deg", 0.0)
                                    ),
                                ),
                                ops_club_speed_mph=shot.club_speed_mph,
                                ball_tracker=camera_reference_ball_tracker,
                                reference_ball=reference_ball,
                            )
            else:
                fused = ChainedDelivery(status="rejected_missing_camera_frames")
        shot.experimental_fused_attack_angle_deg = fused.attack_angle_deg
        shot.experimental_fused_club_path_deg = fused.club_path_deg
        shot.experimental_fused_status = fused.status
        shot.experimental_fused_attack_angle_confidence = fused.attack_confidence_tier
        shot.experimental_fused_club_path_confidence = fused.path_confidence_tier
        shot.experimental_camera_trace_deg = None
        shot.experimental_aoa_offset_source = "none_chained_3d"
        logger.info(
            "[SERVER] Camera/IWR chained club delivery: AoA %s path %s "
            "(status=%s, features=%d, speed_ratio=%s, velocity_mad=%s mph, "
            "path_windows=%d, path_mad=%s deg, impact_frame=%s)",
            fused.attack_angle_deg,
            fused.club_path_deg,
            fused.status,
            fused.n_features,
            fused.speed_ratio_ops,
            fused.velocity_mad_mph,
            fused.path_window_count,
            fused.path_window_mad_deg,
            fused.impact_frame,
        )
    except Exception as error:  # pylint: disable=broad-exception-caught
        shot.experimental_fused_status = "error"
        logger.warning("[SERVER] Camera club-delivery fusion error: %s", error, exc_info=True)
        log_session_error(
            "Camera club-delivery fusion failed",
            component="camera_capture",
            context={"stage": "club_delivery_fusion", "ball_speed_mph": shot.ball_speed_mph},
            exc=error,
        )


def _fuse_camera_ball_flight(
    shot: Shot,
    camera_capture,
    camera_archive=_CAMERA_ARCHIVE_UNSET,
    *,
    reference_ball=None,
) -> None:
    """Select experimental camera horizontal while preserving IWR fallback."""
    try:
        from openflight.camera.ball_flight import (  # noqa: PLC0415
            CameraBallEstimate,
            CameraBallGeometry,
            estimate_camera_ball_flight,
            estimate_horizontal_launch,
            select_camera_assisted_horizontal,
        )

        estimate = CameraBallEstimate(status="rejected_no_camera_capture")
        if camera_capture is not None and camera_capture.valid and camera_capture.path:
            frames_path = Path(camera_capture.path) / "frames.npz"
            if not frames_path.exists():
                estimate = CameraBallEstimate(status="rejected_missing_camera_frames")
            elif iwr6843_runtime is None:
                estimate = CameraBallEstimate(status="rejected_no_iwr_runtime")
            else:
                calibration = iwr6843_runtime.calibration
                if calibration.tee_range_m is None:
                    estimate = CameraBallEstimate(status="rejected_missing_tee_geometry")
                else:
                    archive = (
                        _load_camera_capture_archive(camera_capture)
                        if camera_archive is _CAMERA_ARCHIVE_UNSET
                        else camera_archive
                    )
                    if archive is None:
                        estimate = CameraBallEstimate(status="rejected_missing_camera_frames")
                    else:
                        trigger_ns = int(archive["trigger_host_timestamp_ns"])
                        geometry = CameraBallGeometry(
                            camera_height_m=float(camera_capture_config["mount_height_m"]),
                            radar_height_m=calibration.radar_height_m,
                            tee_range_m=float(calibration.tee_range_m),
                            ball_height_m=calibration.tee_ball_height_m,
                            camera_lateral_offset_m=float(
                                camera_capture_config.get("lateral_offset_m", 0.0)
                            ),
                            horizontal_offset_deg=float(
                                camera_capture_config.get("horizontal_offset_deg", 0.0)
                            ),
                            roll_correction_deg=float(
                                camera_capture_config.get("roll_correction_deg", 0.0)
                            ),
                            horizontal_pixel_sign=(
                                -1.0 if camera_capture_config.get("mirror_horizontal") else 1.0
                            ),
                            image_width_px=int(camera_capture_config["width"]),
                            image_height_px=int(camera_capture_config["height"]),
                        )
                        if camera_capture_config.get("shot_analysis_enabled", False):
                            estimate = estimate_horizontal_launch(
                                archive["frames"],
                                archive["host_timestamp_ns"],
                                trigger_ns=trigger_ns,
                                geometry=geometry,
                                ops_ball_speed_mph=shot.ball_speed_raw_mph or shot.ball_speed_mph,
                                vertical_deg=shot.launch_angle_vertical,
                                vertical_source=shot.launch_angle_vertical_source,
                                reference_ball=reference_ball,
                            )
                        else:
                            estimate = estimate_camera_ball_flight(
                                archive["frames"],
                                archive["host_timestamp_ns"],
                                trigger_ns=trigger_ns,
                                range_evidence=shot.iwr6843_ball_range_evidence,
                                geometry=geometry,
                                ops_ball_speed_mph=shot.ball_speed_raw_mph or shot.ball_speed_mph,
                                iwr_vertical_deg=shot.launch_angle_vertical,
                                ball_tracker=camera_ball_flight_reference_tracker,
                            )

        decision = select_camera_assisted_horizontal(
            estimate,
            iwr_horizontal_deg=shot.iwr6843_horizontal_deg,
            iwr_confidence=shot.iwr6843_horizontal_confidence,
        )
        shot.experimental_camera_horizontal_deg = decision.camera_horizontal_deg
        shot.experimental_camera_horizontal_confidence = (
            decision.confidence
            if decision.source in ("camera_assisted_experimental", "camera_only_experimental")
            else None
        )
        shot.experimental_camera_horizontal_status = (
            decision.status
            if estimate.confidence_tier != "withheld"
            else f"{decision.status}:{estimate.status}"
        )
        shot.experimental_camera_iwr_delta_deg = decision.camera_iwr_delta_deg
        if decision.selected_deg is not None:
            shot.launch_angle_horizontal = decision.selected_deg
            shot.launch_angle_horizontal_confidence = decision.confidence
            shot.launch_angle_horizontal_source = decision.source
        logger.info(
            "[SERVER] Camera-assisted horizontal: selected=%s camera=%s IWR=%s "
            "delta=%s status=%s support=%d",
            decision.selected_deg,
            decision.camera_horizontal_deg,
            decision.iwr_horizontal_deg,
            decision.camera_iwr_delta_deg,
            decision.status,
            estimate.support,
        )
    except Exception as error:  # pylint: disable=broad-exception-caught
        shot.experimental_camera_horizontal_status = "error"
        logger.warning("[SERVER] Camera ball-flight fusion error: %s", error, exc_info=True)
        log_session_error(
            "Camera ball-flight fusion failed",
            component="camera_capture",
            context={"stage": "ball_flight_fusion", "ball_speed_mph": shot.ball_speed_mph},
            exc=error,
        )


def _fuse_camera_measurements(shot: Shot, camera_capture) -> float:
    """Decode one camera clip and share it across all live estimators."""
    analysis_started = time.perf_counter()
    captured_auto_exposure = (
        camera_capture.metadata.get("auto_exposure")
        if camera_capture is not None
        and isinstance(getattr(camera_capture, "metadata", None), dict)
        else None
    )
    analysis_eligible = (
        bool(captured_auto_exposure.get("analysis_eligible"))
        if isinstance(captured_auto_exposure, dict)
        else (
            camera_capture_runtime.camera_analysis_eligible
            if camera_capture_runtime is not None
            else True
        )
    )
    if not analysis_eligible:
        shot.experimental_camera_horizontal_status = "rejected_lighting_quality"
        shot.experimental_camera_horizontal_deg = None
        shot.experimental_camera_horizontal_confidence = None
        shot.experimental_camera_iwr_delta_deg = None
        shot.experimental_fused_attack_angle_deg = None
        shot.experimental_fused_club_path_deg = None
        shot.experimental_fused_status = "rejected_lighting_quality"
        shot.experimental_fused_attack_angle_confidence = "withheld"
        shot.experimental_fused_club_path_confidence = "withheld"
        logger.warning(
            "[SERVER] Camera analysis withheld for lighting quality; using radar fallback"
        )
        return (time.perf_counter() - analysis_started) * 1000.0
    camera_archive = _load_camera_capture_archive(camera_capture)
    reference_ball = None
    if camera_capture_config.get("shot_analysis_enabled", False) and camera_archive is not None:
        try:
            import numpy as np  # noqa: PLC0415  pylint: disable=import-outside-toplevel

            from openflight.camera.club_motion import (  # noqa: PLC0415
                detect_impact_reference_ball,
            )

            timestamps = np.asarray(camera_archive["host_timestamp_ns"], dtype=np.int64)
            trigger_ns = int(camera_archive["trigger_host_timestamp_ns"])
            trigger_frame = int(np.argmin(np.abs(timestamps - trigger_ns)))
            reference_ball = detect_impact_reference_ball(
                camera_archive["frames"],
                trigger_frame_index=trigger_frame,
            )
        except Exception as error:  # pylint: disable=broad-exception-caught
            logger.warning("[SERVER] Impact-aware reference ball unavailable: %s", error)
    _fuse_camera_ball_flight(
        shot,
        camera_capture,
        camera_archive,
        reference_ball=reference_ball,
    )
    _fuse_camera_club_delivery(
        shot,
        camera_capture,
        camera_archive,
        reference_ball=reference_ball,
    )
    elapsed_ms = (time.perf_counter() - analysis_started) * 1000.0
    logger.info("[SERVER] Camera analysis: %.1fms", elapsed_ms)
    return elapsed_ms


def _attach_camera_replay(shot: Shot, camera_capture) -> None:
    """Expose a matched raw clip without doing any video conversion."""
    if (
        camera_replay_manager is None
        or camera_capture is None
        or not camera_capture.valid
        or not camera_capture.path
    ):
        return
    try:
        shot.camera_replay = camera_replay_manager.register(
            camera_capture.path,
            camera_capture.metadata,
        )
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.warning("[CAMERA] Replay registration failed: %s", error)
        log_session_error(
            "Camera replay registration failed",
            component="camera_capture",
            context={"stage": "replay_registration"},
            exc=error,
        )


def _enrich_shot_from_optional_hardware(shot: Shot) -> _ShotEnrichmentResult:
    """Mutate a shot with available radar/camera measurements and timings."""
    if shot.mode == "mock" and _mock_enrichment_enabled():
        return _ShotEnrichmentResult(iwr6843_ms=monitor.enrich(shot))

    # Snapshot orientation before IWR capture can block, and select only data
    # timestamped before impact so impact vibration cannot bias the geometry.
    _snapshot_inclinometer_for_shot(shot)
    iwr6843_ms = _process_iwr6843_angle(shot)
    kld7_ms = None
    camera_capture_ms = None
    camera_analysis_ms = None
    # Process K-LD7 angle radars (vertical = launch angle, horizontal = club path)
    try:
        if shot.mode != "mock":
            kld7_start = time.time()
            shot_ts = shot.impact_timestamp or kld7_start
            session_log = get_session_logger()
            if kld7_vertical or kld7_horizontal:
                _maybe_wait_for_kld7_post_shot_frames(shot_ts)

            # --- Vertical K-LD7 (launch angle) ---
            if kld7_vertical:
                raw_buffer = kld7_vertical.snapshot_buffer()
                _warn_if_kld7_buffer_underfilled("vertical", len(raw_buffer))
                kld7_angle = kld7_vertical.get_angle_for_shot(
                    shot_timestamp=shot_ts,
                    ball_speed_mph=shot.ball_speed_mph,
                    impact_timestamp=shot.impact_timestamp_kld7,
                    club=shot.club,
                )
                vertical_selection_details = None
                if kld7_angle and kld7_angle.vertical_deg is not None:
                    accepted, vertical_selection_details = _select_vertical_radar_launch(
                        kld7_angle, shot
                    )
                    selection_reason = vertical_selection_details["selection_reason"]
                    if not accepted:
                        logger.warning(
                            "[SERVER] Vertical angle %.1f° rejected: %s "
                            "(expected=%s°, delta=%s°, conf=%.0f%%)",
                            kld7_angle.vertical_deg,
                            selection_reason,
                            vertical_selection_details.get("expected_launch_deg"),
                            vertical_selection_details.get("delta_deg"),
                            kld7_angle.confidence * 100,
                        )
                    else:
                        accepted_conf = kld7_angle.confidence
                        if vertical_selection_details.get("acceptance_path") == "marginal":
                            accepted_conf = min(
                                accepted_conf, _VERTICAL_MARGINAL_DISPLAY_CONFIDENCE
                            )
                        shot.launch_angle_vertical = kld7_angle.vertical_deg
                        shot.launch_angle_confidence = accepted_conf
                        shot.launch_angle_vertical_confidence = accepted_conf
                        shot.launch_angle_vertical_source = "radar"
                        shot.angle_source = "radar"
                        logger.info(
                            "[SERVER] Vertical angle: %.1f° (conf=%.0f%%, %d frames, %s)",
                            kld7_angle.vertical_deg,
                            kld7_angle.confidence * 100,
                            kld7_angle.num_frames,
                            selection_reason,
                        )
                # Club angle of attack (same RADC buffer, club speed from OPS).
                # Compute BEFORE logging the buffer so the log entry can
                # include club_angle alongside ball_angle for offline analysis.
                club_angle_v = None
                if shot.club_speed_mph:
                    club_angle_v = kld7_vertical.get_club_angle(
                        club_speed_mph=shot.club_speed_mph,
                        shot_timestamp=shot_ts,
                    )
                    if club_angle_v and club_angle_v.vertical_deg is not None:
                        # Negate: the radar sees where the club IS (above center = positive),
                        # but AoA is the club's attack direction (descending = negative).
                        candidate_aoa = -club_angle_v.vertical_deg
                        # Reject physically impossible AoA values.
                        # Real AoA ranges from ~-15° (steep iron) to ~+8° (ascending driver).
                        if -15.0 <= candidate_aoa <= 8.0:
                            shot.club_angle_deg = candidate_aoa
                            logger.info(
                                "[SERVER] Club AoA: %.1f° (conf=%.0f%%)",
                                shot.club_angle_deg,
                                club_angle_v.confidence * 100,
                            )
                        else:
                            logger.warning(
                                "[SERVER] Club AoA rejected: %.1f° outside plausible range",
                                candidate_aoa,
                            )

                if session_log and raw_buffer:
                    session_log.log_kld7_buffer(
                        shot_number=_shot_number_for_log(shot, session_log),
                        shot_timestamp=shot_ts,
                        orientation="vertical",
                        buffer_frames=raw_buffer,
                        ball_angle=_kld7_angle_log_payload(
                            kld7_angle,
                            "vertical_deg",
                            selection_details=vertical_selection_details,
                        ),
                        club_angle=_kld7_angle_log_payload(club_angle_v, "vertical_deg"),
                    )

                kld7_vertical.reset()

            # --- Horizontal K-LD7 (club path / aim direction) ---
            if kld7_horizontal:
                raw_buffer_h = kld7_horizontal.snapshot_buffer()
                _warn_if_kld7_buffer_underfilled("horizontal", len(raw_buffer_h))
                kld7_angle_h = kld7_horizontal.get_angle_for_shot(
                    shot_timestamp=shot_ts,
                    ball_speed_mph=shot.ball_speed_mph,
                )
                horizontal_selection_details = None
                if kld7_angle_h and kld7_angle_h.horizontal_deg is not None:
                    horizontal_limit = 15.0
                    accepted_h, horizontal_selection_details = _select_horizontal_radar_launch(
                        kld7_angle_h, horizontal_limit
                    )
                    selection_reason_h = horizontal_selection_details["selection_reason"]
                    if accepted_h:
                        shot.launch_angle_horizontal = kld7_angle_h.horizontal_deg
                        shot.launch_angle_horizontal_confidence = kld7_angle_h.confidence
                        shot.launch_angle_horizontal_source = "radar"
                        if shot.angle_source is None:
                            shot.angle_source = "radar"
                        if shot.launch_angle_confidence is None:
                            shot.launch_angle_confidence = kld7_angle_h.confidence
                        logger.info(
                            "[SERVER] Horizontal angle: %.1f° (conf=%.0f%%, %d frames, %s)",
                            kld7_angle_h.horizontal_deg,
                            kld7_angle_h.confidence * 100,
                            kld7_angle_h.num_frames,
                            selection_reason_h,
                        )
                    else:
                        logger.warning(
                            "[SERVER] Horizontal angle %.1f° rejected: %s "
                            "(limit=±%.0f°, conf=%.0f%%)",
                            kld7_angle_h.horizontal_deg,
                            selection_reason_h,
                            horizontal_limit,
                            kld7_angle_h.confidence * 100,
                        )
                # Club path (same RADC buffer, club speed from OPS).
                # Compute BEFORE logging the buffer so the log entry can
                # include club_angle alongside ball_angle for offline analysis.
                club_angle_h = None
                if shot.club_speed_mph:
                    club_angle_h = kld7_horizontal.get_club_angle(
                        club_speed_mph=shot.club_speed_mph,
                        shot_timestamp=shot_ts,
                    )
                    if club_angle_h and club_angle_h.horizontal_deg is not None:
                        shot.club_path_deg = club_angle_h.horizontal_deg
                        logger.info(
                            "[SERVER] Club path: %.1f° (conf=%.0f%%)",
                            club_angle_h.horizontal_deg,
                            club_angle_h.confidence * 100,
                        )

                if session_log and raw_buffer_h:
                    session_log.log_kld7_buffer(
                        shot_number=_shot_number_for_log(shot, session_log),
                        shot_timestamp=shot_ts,
                        orientation="horizontal",
                        buffer_frames=raw_buffer_h,
                        ball_angle=_kld7_angle_log_payload(
                            kld7_angle_h,
                            "horizontal_deg",
                            selection_details=horizontal_selection_details,
                        ),
                        club_angle=_kld7_angle_log_payload(club_angle_h, "horizontal_deg"),
                    )

                kld7_horizontal.reset()

            if kld7_vertical or kld7_horizontal:
                kld7_ms = (time.time() - kld7_start) * 1000
                logger.info("[SERVER] K-LD7 processing: %.1fms", kld7_ms)
    except Exception as e:
        logger.warning("[SERVER] Angle post-processing error: %s", e, exc_info=True)
        log_session_error(
            "Angle post-processing failed",
            component="server",
            context={
                "stage": "angle_postprocessing",
                "ball_speed_mph": shot.ball_speed_mph,
                "club": shot.club.value,
            },
            exc=e,
        )

    camera_capture = None
    try:
        if camera_capture_runtime is not None and shot.mode != "mock":
            camera_capture_start = time.time()
            camera_capture = camera_capture_runtime.capture_for_shot(
                shot.impact_timestamp,
                timeout_s=2.0,
            )
            camera_capture_ms = (time.time() - camera_capture_start) * 1000.0
            session_log = get_session_logger()
            if session_log:
                shot_number = _shot_number_for_log(shot, session_log)
                if camera_capture is not None:
                    session_log.log_camera_capture(
                        shot_number=shot_number,
                        shot_timestamp=shot.impact_timestamp,
                        trigger_timestamp=camera_capture.trigger_timestamp,
                        capture_path=str(camera_capture.path) if camera_capture.path else None,
                        metadata=camera_capture.metadata,
                        capture_error=camera_capture.error,
                    )
                    if camera_capture.valid:
                        logger.info(
                            "[SERVER] Camera capture #%d matched -> %s",
                            camera_capture.sequence,
                            camera_capture.path,
                        )
                    else:
                        logger.warning(
                            "[SERVER] Camera capture #%d failed: %s",
                            camera_capture.sequence,
                            camera_capture.error,
                        )
                else:
                    session_log.log_camera_capture(
                        shot_number=shot_number,
                        shot_timestamp=shot.impact_timestamp,
                        trigger_timestamp=None,
                        capture_path=None,
                        capture_error="no_matching_camera_capture",
                    )
                    logger.warning("[SERVER] No camera capture matched this shot")
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.warning("[SERVER] Camera capture matching error: %s", error, exc_info=True)
        log_session_error(
            "Camera capture matching failed",
            component="camera_capture",
            context={"stage": "camera_capture_match", "ball_speed_mph": shot.ball_speed_mph},
            exc=error,
        )

    _attach_camera_replay(shot, camera_capture)
    _observe_camera_ball(camera_capture)

    # A measured swing comes from the recorder, which owns the camera. With no
    # clip here there is nothing to fuse, and "rejected: no camera capture"
    # would only be noise on the club tiles; when the recorder already measured
    # it with its camera, kiosk fusion would only overwrite those results.
    recorder_owns_camera_analysis = shot.mode == MEASURED_SHOT_MODE and (
        camera_capture is None or _carries_recorder_camera_results(shot)
    )
    if shot.mode != "mock" and not recorder_owns_camera_analysis:
        camera_analysis_ms = _fuse_camera_measurements(shot, camera_capture)

    return _ShotEnrichmentResult(
        iwr6843_ms=iwr6843_ms,
        kld7_ms=kld7_ms,
        camera_capture_ms=camera_capture_ms,
        camera_analysis_ms=camera_analysis_ms,
    )


def _stamp_air(shot: Shot) -> None:
    """Put the monitor's latest air reading on the shot (never blocks or fails it)."""
    if air_meter is None or shot.air is not None:
        return
    try:
        shot.air = air_meter.snapshot()
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.warning("[SERVER] Air reading unavailable: %s", error)


def _finalize_shot_detected(
    shot: Shot,
    *,
    emit_event: str,
    initial_ui_ms: float | None = None,
    enrichment: _ShotEnrichmentResult | None = None,
) -> None:
    """Apply required fallbacks, persist once, and publish the final shot."""
    enrichment = enrichment or _ShotEnrichmentResult()
    _stamp_air(shot)
    iwr6843_ms = enrichment.iwr6843_ms
    kld7_ms = enrichment.kld7_ms
    camera_capture_ms = enrichment.camera_capture_ms
    camera_analysis_ms = enrichment.camera_analysis_ms

    # Always emit user-facing launch angles. Radar/camera measurements win;
    # rejected or missing axes fall back to conservative estimates.
    _ensure_user_facing_launch_angles(shot)
    _apply_club_delivery(shot)

    # Ball-speed cosine correction: the OPS reads the radial component of
    # a ball departing at the launch angle. Applied AFTER the K-LD7 (which
    # must anchor to the radial speed) and BEFORE carry/ballistics.
    if ball_speed_correction_enabled and shot.launch_angle_vertical is not None:
        raw_speed = shot.ball_speed_mph
        shot.ball_speed_raw_mph = raw_speed
        shot.ball_speed_mph = correct_ball_speed(
            raw_speed,
            shot.launch_angle_vertical,
            ball_speed_correction_distance_ft,
            ball_speed_correction_ball_above_radar_ft,
        )
        logger.info(
            "[SERVER] Ball speed cosine correction: %.1f -> %.1f mph (LA %.1f)",
            raw_speed,
            shot.ball_speed_mph,
            shot.launch_angle_vertical,
        )

    # Calculated spin runs AFTER the cosine correction (the model is
    # calibrated on true ball speed) and BEFORE carry/ballistics.
    if calculated_spin_enabled:
        _apply_calculated_spin(shot)

    # Compute carry. Prefer the physics simulator (drag + Magnus, RK4) when
    # ballistics is enabled and a vertical launch angle is available; fall
    # back to the table estimator otherwise (either ballistics disabled or
    # angle missing → resolve_launch returns None). This is the only place
    # that writes carry_spin_adjusted for a live shot. Mock shots simulate too;
    # the UI trajectory comes from the same run, so it lands at the carry.
    # A putt never flies: it gets Open-Birdie's roll distance and no carry.
    putt = is_putt(shot)
    conditions = resolve_launch(shot) if ballistics_enabled and not putt else None
    if putt:
        shot.roll_distance_ft = putt_roll_distance_ft(shot.ball_speed_mph)
        shot.carry_spin_adjusted = 0.0
        logger.info("[SERVER] Putt roll: %.1f ft", shot.roll_distance_ft)
    elif conditions is not None:
        trajectory = simulate(conditions)
        shot.carry_spin_adjusted = trajectory.carry_yards
        shot.trajectory = display_trajectory(trajectory)
        logger.info(
            "[SERVER] Ballistic carry: %.0f yds (spin: %.0f rpm, source: %s)",
            shot.carry_spin_adjusted,
            conditions.spin_rpm,
            conditions.spin_source,
        )
    elif shot.mode != "mock":
        has_reliable_spin = (
            shot.spin_rpm
            and shot.spin_rpm > 0
            and shot.spin_confidence is not None
            and shot.spin_confidence >= SPIN_CONFIDENCE_RELIABLE
        )
        spin_for_carry = (
            shot.spin_rpm
            if has_reliable_spin
            else get_optimal_spin_for_ball_speed(shot.ball_speed_mph, shot.club)
        )
        shot.carry_spin_adjusted = estimate_carry_with_spin(
            shot.ball_speed_mph,
            spin_for_carry,
            shot.club,
            club_speed_mph=shot.club_speed_mph,
        )
        reason = "ballistics disabled" if not ballistics_enabled else "no launch angle"
        logger.info(
            "[SERVER] Table carry (%s): %.0f yds (spin: %.0f rpm%s)",
            reason,
            shot.carry_spin_adjusted,
            spin_for_carry,
            "" if shot.spin_rpm and shot.spin_rpm > 0 else " avg",
        )
    if shot.mode == MEASURED_SHOT_MODE:
        fill_shot_reasons(shot)
    if shot.spin_rejection_reason:
        logger.info(
            "[SERVER] Spin unavailable: %s (snr=%s, candidate=%s rpm)",
            shot.spin_rejection_reason,
            "%.2f" % shot.spin_snr if shot.spin_snr is not None else "N/A",
            "%.0f" % (shot.spin_peak_freq_hz * 60) if shot.spin_peak_freq_hz is not None else "N/A",
        )

    # Log shot with all data (radar + spin + camera) in one entry
    try:
        session_log = get_session_logger()
        if session_log:
            session_log.log_shot(
                shot=shot,
                pipeline_ms={
                    "initial_ui": (round(initial_ui_ms, 1) if initial_ui_ms is not None else None),
                    "iwr6843": (round(iwr6843_ms, 1) if iwr6843_ms is not None else None),
                    "kld7": round(kld7_ms, 1) if kld7_ms is not None else None,
                    "camera_capture": (
                        round(camera_capture_ms, 1) if camera_capture_ms is not None else None
                    ),
                    "camera_analysis": (
                        round(camera_analysis_ms, 1) if camera_analysis_ms is not None else None
                    ),
                },
            )
        _note_shot_logged(shot)
    except Exception as e:
        logger.warning("[SERVER] Failed to log shot: %s", e, exc_info=True)
        log_session_error(
            "Session shot logging failed",
            component="server",
            context={"stage": "session_log_shot", "ball_speed_mph": shot.ball_speed_mph},
            exc=e,
        )

    # Emit shot with launch angle data included
    shot_data = None
    try:
        shot_data = shot_to_dict(shot)
        stats = monitor.get_session_stats() if monitor else {}
        socketio.emit(emit_event, {"shot": shot_data, "stats": stats})

        # Log shot info
        angle_str = ""
        if shot.launch_angle_vertical is not None:
            angle_str = ", Launch: %.1f°" % shot.launch_angle_vertical
        logger.info(
            "[SERVER] Shot: ball=%.1f mph, carry=%.0f yds%s",
            shot.ball_speed_mph,
            shot.estimated_carry_yards,
            angle_str,
        )
    except Exception as e:
        logger.error("[SERVER] Failed to emit shot: %s", e, exc_info=True)
        log_session_error(
            "WebSocket shot emit failed",
            component="server",
            context={"stage": f"emit_{emit_event}", "ball_speed_mph": shot.ball_speed_mph},
            exc=e,
        )

    # Phones get the final shot, marked final and carrying the event_id of any
    # provisional shot published for it. Phone transports are independent of
    # WebSocket delivery; a stalled client cannot affect recording or the UI.
    if shot_data is not None:
        _publish_phone_shot(
            shot_data,
            final=True,
            enrichment=_final_phone_enrichment(emit_event, enrichment),
        )

    # Forward to simulator connectors (optional)
    _forward_shot_to_simulators(shot)

    # Debug logging (optional)
    if debug_mode:
        try:
            debug_log_entry = {
                "type": "shot",
                "timestamp": datetime.now().isoformat(),
                "radar": {
                    "ball_speed_mph": shot_data["ball_speed_mph"],
                    "club_speed_mph": shot_data["club_speed_mph"],
                    "smash_factor": shot_data["smash_factor"],
                    "peak_magnitude": shot_data["peak_magnitude"],
                },
                "club": shot_data["club"],
            }

            if debug_log_file:
                debug_log_file.write(json.dumps(debug_log_entry) + "\n")
                debug_log_file.flush()

            socketio.emit("debug_shot", debug_log_entry)
        except Exception as e:
            print(f"[WARN] Debug logging error: {e}")


def _finish_shot_detected(
    shot: Shot,
    *,
    emit_event: str,
    initial_ui_ms: float | None = None,
) -> None:
    """Attempt optional enrichment, then always perform required finalization."""
    # Optional hardware may return after the coordinator has timed out this
    # shot. Mutate a shallow dataclass copy so a late result cannot change the
    # already-finalized OPS object retained by the monitor.
    enriched_shot = replace(shot) if _has_slow_shot_enrichment(shot) else shot
    enrichment = _ShotEnrichmentResult()
    try:
        enrichment = _enrich_shot_from_optional_hardware(enriched_shot)
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.error("[SERVER] Deferred shot enrichment failed: %s", error, exc_info=True)
        log_session_error(
            "Deferred shot enrichment failed",
            component="server",
            context={"stage": "deferred_enrichment", "ball_speed_mph": shot.ball_speed_mph},
            exc=error,
        )

    _queue_shot_finalization(
        shot,
        emit_event=emit_event,
        initial_ui_ms=initial_ui_ms,
        enrichment=enrichment,
        final_shot=enriched_shot,
    )


def _queue_shot_finalization(
    shot: Shot,
    *,
    emit_event: str,
    initial_ui_ms: float | None,
    enrichment: _ShotEnrichmentResult | None = None,
    final_shot: Shot | None = None,
) -> None:
    """Record a ready shot for the exclusive finalization worker."""
    _queue_ordered_shot_finalization(
        _PendingShotFinalization(
            shot=final_shot if final_shot is not None else shot,
            emit_event=emit_event,
            initial_ui_ms=initial_ui_ms,
            enrichment=(enrichment if enrichment is not None else _ShotEnrichmentResult()),
        ),
        source_shot=shot,
    )


def _queue_ordered_shot_finalization(
    pending: _PendingShotFinalization,
    *,
    source_shot: Shot,
) -> None:
    """Make a completed shot visible to the ordered finalization worker."""

    shot_number = pending.shot.shot_number
    if shot_number is None:
        raise ValueError("shot must have a stable number before finalization")

    with _shot_finalization_condition:
        registered = _shot_finalization_registered.get(shot_number)
        if registered is None or registered.shot is not source_shot:
            logger.info(
                "[SERVER] Ignoring late enrichment for finalized shot #%d",
                shot_number,
            )
            return
        if shot_number in _shot_finalization_ready:
            logger.warning("[SERVER] Shot #%d is already waiting for finalization", shot_number)
            return
        _shot_finalization_ready[shot_number] = pending
        _ensure_shot_finalization_worker_locked()
        _shot_finalization_condition.notify_all()


def _final_phone_enrichment(
    emit_event: str,
    enrichment: _ShotEnrichmentResult,
) -> dict | None:
    """Describe optional-hardware progress on a final phone shot.

    Only shots that were published provisionally (``emit_event`` is
    ``shot_update``) carry an ``enrichment`` object; the rest never waited.
    """
    if emit_event != "shot_update":
        return None
    if enrichment.skipped_reason:
        return {"status": "skipped", "reason": enrichment.skipped_reason}
    return {"status": "complete"}


def _publish_phone_shot(
    shot_data: dict,
    *,
    final: bool,
    enrichment: dict | None,
) -> None:
    """Hand one shot to the BLE and SSE phone transports; never raises."""
    try:
        phone_shot_cache.remember(
            stable_shot_event_id(shot_data),
            encode_shot_event(shot_data, final=final, enrichment=enrichment),
        )
    except (KeyError, TypeError, ValueError):
        logger.warning("[SERVER] Could not cache shot for phone catch-up", exc_info=True)
    transports = [("network stream", shot_stream)]
    if ble_publisher is not None:
        transports.append(("BLE", ble_publisher))
    for name, transport in transports:
        try:
            transport.publish_shot(shot_data, final=final, enrichment=enrichment)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.warning("[SERVER] Failed to queue shot over %s", name, exc_info=True)


def phone_catch_up(last_event_id=None) -> list[tuple[str, bytes]]:
    """The current-session shots a reconnecting phone missed, oldest first.

    Shared by BLE ``hello`` and the network stream's ``Last-Event-ID``; see
    ``openflight.phone_catch_up`` for the rule. The session decides which
    shots exist, so cleared and deleted shots are never replayed. A shot is
    replayed as the bytes last published for it, or rebuilt as a final shot
    when that is no longer cached.
    """
    session = monitor
    if session is None or not hasattr(session, "get_shots"):
        return []
    entries = []
    for shot in session.get_shots():
        try:
            shot_data = shot_to_dict(shot)
            event_id = stable_shot_event_id(shot_data)
            payload = phone_shot_cache.get(event_id) or encode_shot_event(shot_data, final=True)
        except (AttributeError, KeyError, TypeError, ValueError):
            logger.warning("[SERVER] Skipped a shot that could not be replayed", exc_info=True)
            continue
        entries.append((event_id, payload))
    return select_catch_up(entries, normalize_last_event_id(last_event_id))


def phone_deletion_catch_up(last_event_id=None) -> list[dict]:
    """``shot_deleted`` events a reconnecting phone missed, oldest first.

    Shared by BLE ``hello`` and the network stream; sent before the catch-up
    shots. See ``openflight.phone_catch_up`` for the rule.
    """
    return [
        build_shot_deleted_event(timestamp)
        for timestamp in phone_shot_cache.deletions_since(normalize_last_event_id(last_event_id))
    ]


def _publish_phone_event(event: dict) -> None:
    """Hand one event to the BLE and SSE phone transports; never raises."""
    transports = [("network stream", shot_stream)]
    if ble_publisher is not None:
        transports.append(("BLE", ble_publisher))
    for name, transport in transports:
        try:
            transport.publish_event(event)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.warning("[SERVER] Failed to queue event over %s", name, exc_info=True)


def _emit_initial_ops_shot(shot: Shot) -> bool:
    """Publish immediately available OPS metrics before slow enrichments."""
    try:
        shot_data = shot_to_dict(shot)
        stats = monitor.get_session_stats() if monitor else {}
        pending = {}
        if iwr6843_runtime is not None:
            pending["iwr6843"] = True
        if camera_capture_runtime is not None:
            pending["camera"] = True
        socketio.emit(
            "shot",
            {
                "shot": shot_data,
                "stats": stats,
                "pending": pending,
            },
        )
        # Phones get the same provisional shot. The final one follows
        # from _finalize_shot_detected with the same event_id.
        _publish_phone_shot(shot_data, final=False, enrichment={"status": "pending"})
        return True
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.error("[SERVER] Failed to emit initial OPS shot: %s", error, exc_info=True)
        log_session_error(
            "Initial WebSocket shot emit failed",
            component="server",
            context={"stage": "emit_initial_shot", "ball_speed_mph": shot.ball_speed_mph},
            exc=error,
        )
        return False


def _emit_ops_enrichment_skipped(shot: Shot, *, reason: str) -> None:
    """Immediately clear provisional hardware progress when admission fails."""
    skipped_hardware = []
    if iwr6843_runtime is not None:
        skipped_hardware.append("iwr6843")
    if camera_capture_runtime is not None:
        skipped_hardware.append("camera")
    try:
        socketio.emit(
            "shot_update",
            {
                "shot": shot_to_dict(shot),
                "stats": monitor.get_session_stats() if monitor else {},
                "pending": {},
                "enrichment": {
                    "status": "skipped",
                    "reason": reason,
                    "hardware": skipped_hardware,
                },
            },
        )
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.warning(
            "[SERVER] Failed to clear skipped shot enrichment status: %s",
            error,
            exc_info=True,
        )


def _mock_enrichment_enabled() -> bool:
    """Whether the mock monitor simulates optional hardware (``--mock-enrichment-ms``)."""
    return getattr(monitor, "enrichment_ms", 0) > 0 and hasattr(monitor, "enrich")


def _has_slow_shot_enrichment(shot: Shot) -> bool:
    """Whether optional hardware can add seconds to this shot callback."""
    if shot.mode == "mock":
        return _mock_enrichment_enabled()
    return iwr6843_runtime is not None or camera_capture_runtime is not None


def _drain_shot_enrichment_queue() -> None:
    """Finish deferred shots in detection order, one hardware consumer at a time."""
    global shot_enrichment_task  # pylint: disable=global-statement

    while True:
        try:
            shot, emit_event, initial_ui_ms = shot_enrichment_queue.get_nowait()
        except queue.Empty:
            with shot_enrichment_task_lock:
                if shot_enrichment_queue.empty():
                    shot_enrichment_task = None
                    return
            continue

        try:
            _finish_shot_detected(
                shot,
                emit_event=emit_event,
                initial_ui_ms=initial_ui_ms,
            )
        except Exception as error:  # pylint: disable=broad-exception-caught
            logger.error("[SERVER] Deferred shot finalization failed: %s", error, exc_info=True)
            log_session_error(
                "Deferred shot finalization failed",
                component="server",
                context={"stage": "deferred_finalization", "ball_speed_mph": shot.ball_speed_mph},
                exc=error,
            )
        finally:
            shot_enrichment_queue.task_done()


def _defer_shot_enrichment(
    shot: Shot,
    *,
    emit_event: str,
    initial_ui_ms: float | None,
) -> None:
    """Queue optional hardware work without blocking the OPS capture callback."""
    global shot_enrichment_task  # pylint: disable=global-statement

    with shot_enrichment_task_lock:
        shot_enrichment_queue.put_nowait((shot, emit_event, initial_ui_ms))
        if shot_enrichment_task is not None:
            return
        try:
            # Reserve the slot while the task starts. The worker needs the same
            # lock before clearing it, which closes the fast-finish race.
            shot_enrichment_task = True
            task = socketio.start_background_task(_drain_shot_enrichment_queue)
            shot_enrichment_task = task
        except Exception:
            shot_enrichment_task = None
            queued_shot, _event, _latency = shot_enrichment_queue.get_nowait()
            shot_enrichment_queue.task_done()
            if queued_shot is not shot:
                raise RuntimeError("shot enrichment queue lost FIFO ordering") from None
            raise


def on_shot_detected(shot: Shot) -> None:
    """Serialize detection order before publishing or queueing a shot."""
    with _shot_callback_lock:
        _handle_shot_detected(shot)


def _handle_shot_detected(shot: Shot) -> None:
    """Publish OPS metrics promptly, then enrich optional hardware data."""
    _assign_shot_number(shot)
    if not shot.profile_id:  # a recorder's swing already has its player at the swing
        active_profile = get_profile_store().get_active()
        shot.profile_id = active_profile.id
        shot.profile_name = active_profile.name
    logger.info("[SERVER] Shot callback: %.1f mph", shot.ball_speed_mph)

    if not _has_slow_shot_enrichment(shot):
        _register_shot_for_finalization(
            shot,
            emit_event="shot",
            initial_ui_ms=None,
        )
        _finish_shot_detected(shot, emit_event="shot")
        return

    emitted = _emit_initial_ops_shot(shot)
    initial_ui_ms = None
    if emitted and shot.impact_timestamp is not None:
        initial_ui_ms = max(0.0, (time.time() - shot.impact_timestamp) * 1000.0)
        logger.info(
            "[SERVER] Initial OPS metrics emitted %.0fms after impact; "
            "hardware enrichment continues in background",
            initial_ui_ms,
        )
    final_event = "shot_update" if emitted else "shot"
    _register_shot_for_finalization(
        shot,
        emit_event=final_event,
        initial_ui_ms=initial_ui_ms,
        needs_watchdog=True,
    )
    try:
        _defer_shot_enrichment(
            shot,
            emit_event=final_event,
            initial_ui_ms=initial_ui_ms,
        )
    except queue.Full:
        logger.warning(
            "[SERVER] Shot enrichment queue is full (%d waiting); "
            "skipping optional hardware for shot #%d",
            _SHOT_ENRICHMENT_QUEUE_CAPACITY,
            shot.shot_number,
        )
        if emitted:
            _emit_ops_enrichment_skipped(shot, reason="queue_full")
        _queue_shot_finalization(
            shot,
            emit_event=final_event,
            initial_ui_ms=initial_ui_ms,
            enrichment=_ShotEnrichmentResult(skipped_reason="queue_full"),
        )
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.warning(
            "[SERVER] Could not defer shot enrichment: %s",
            error,
            exc_info=True,
        )
        if emitted:
            _emit_ops_enrichment_skipped(shot, reason="worker_unavailable")
        _queue_shot_finalization(
            shot,
            emit_event=final_event,
            initial_ui_ms=initial_ui_ms,
            enrichment=_ShotEnrichmentResult(skipped_reason="worker_unavailable"),
        )


def swing_speed_to_dict(event: SwingSpeedEvent) -> dict:
    """Convert a swing speed training event to a UI payload."""
    return {
        "peak_speed_mph": round(event.peak_speed_mph, 1),
        "timestamp": event.timestamp.isoformat(),
        "duration_ms": round(event.duration_ms),
        "reading_count": event.reading_count,
        "trigger_speed_mph": round(event.trigger_speed_mph, 1),
        "peak_magnitude": event.peak_magnitude,
        "training_implement": event.training_implement,
        "training_implement_label": event.training_implement_label,
        "profile_id": event.profile_id,
        "profile_name": event.profile_name,
        "unit": event.unit,
        "mode": event.mode,
    }


def swing_speed_to_shot_dict(event: SwingSpeedEvent) -> dict:
    """Convert a swing speed event to the existing shot UI shape."""
    peak_speed = round(event.peak_speed_mph, 1)
    return {
        "ball_speed_mph": peak_speed,
        "ball_speed_raw_mph": None,
        "club_speed_mph": peak_speed,
        "smash_factor": None,
        "estimated_carry_yards": 0,
        "carry_range": [0, 0],
        "club": event.training_implement_label,
        "profile_id": event.profile_id,
        "profile_name": event.profile_name,
        "timestamp": event.timestamp.isoformat(),
        "peak_magnitude": event.peak_magnitude,
        "launch_angle_vertical": None,
        "launch_angle_horizontal": None,
        "launch_angle_confidence": None,
        "launch_angle_vertical_confidence": None,
        "launch_angle_horizontal_confidence": None,
        "launch_angle_vertical_source": None,
        "launch_angle_horizontal_source": None,
        "angle_source": None,
        "club_angle_deg": None,
        "club_path_deg": None,
        "spin_axis_deg": None,
        "spin_rpm": None,
        "spin_rpm_measured": None,
        "spin_source": None,
        "spin_confidence": None,
        "spin_quality": None,
        "spin_snr": None,
        "spin_modulation_depth": None,
        "spin_peak_freq_hz": None,
        "spin_peak_freq_rpm": None,
        "spin_seam_cycles": None,
        "spin_at_lower_rail": None,
        "spin_at_upper_rail": None,
        "spin_candidates": None,
        "spin_phase_method": None,
        "spin_phase_rpm": None,
        "spin_phase_snr": None,
        "spin_phase_agreement_pct": None,
        "spin_phase_confirmed": None,
        "spin_rejection_reason": None,
        "carry_spin_adjusted": None,
        "trajectory": None,
        "mode": event.mode,
        "swing_speed_duration_ms": round(event.duration_ms),
        "swing_speed_reading_count": event.reading_count,
        "swing_speed_trigger_mph": round(event.trigger_speed_mph, 1),
        "training_implement": event.training_implement,
        "training_implement_label": event.training_implement_label,
    }


def on_swing_speed_detected(event: SwingSpeedEvent):
    """Handle swing speed training reps and emit them to connected clients."""
    active_profile = get_profile_store().get_active()
    event.profile_id = active_profile.id
    event.profile_name = active_profile.name
    event_data = swing_speed_to_dict(event)
    shot_data = swing_speed_to_shot_dict(event)
    stats = monitor.get_session_stats() if monitor else {}
    socketio.emit("swing_speed", {"event": event_data, "stats": stats})
    socketio.emit("shot", {"shot": shot_data, "stats": stats})
    logger.info(
        "[SERVER] Swing speed event emitted: peak=%.1f mph, readings=%d",
        event.peak_speed_mph,
        event.reading_count,
    )


def start_monitor(
    port: Optional[str] = None,
    mock: bool = False,
    trigger_type: str = "sound",
    debug: bool = False,
    trigger_kwargs: Optional[dict] = None,
    sample_rate_ksps: int = 30,
    swing_speed_mode: bool = False,
    swing_speed_kwargs: Optional[dict] = None,
    ops_baud: Optional[int] = None,
    mock_enrichment_ms: float = 0.0,
):
    """
    Start the monitor in launch monitor or swing speed mode.

    Args:
        port: Serial port for radar
        mock: Run in mock mode without radar
        trigger_type: Trigger strategy (hardware, sound, speed, or polling)
        debug: Enable verbose debug output
        ops_baud: Target UART baud when the OPS243 is on the GPIO header
        mock_enrichment_ms: In mock mode, simulate optional hardware taking this
            long, so shots go provisional then final (0 disables)
    """
    global monitor, mock_mode, mock_swing_speed_mode, debug_mode, radar_config

    if trigger_type == "hardware" and sample_rate_ksps != 30:
        raise ValueError("Hardware trigger mode requires a 30 ksps sample rate")

    # Stop any existing monitor first
    if monitor is not None:
        print("[MONITOR] Stopping existing monitor before starting new one")
        stop_monitor()

    mock_mode = mock
    mock_swing_speed_mode = bool(mock and swing_speed_mode)
    debug_mode = debug
    if mock and swing_speed_mode:
        monitor = MockSwingSpeedMonitor(**(swing_speed_kwargs or {}))
        print("[MODE] Mock swing speed training mode")
    elif mock:
        # Mock mode for testing without radar
        monitor = MockLaunchMonitor(enrichment_ms=mock_enrichment_ms)
    elif swing_speed_mode:
        from .swing_speed import SwingSpeedMonitor

        monitor = SwingSpeedMonitor(
            port=port,
            **(swing_speed_kwargs or {}),
        )
        print("[MODE] Swing speed training mode")
    else:
        from .rolling_buffer import RollingBufferMonitor

        monitor = RollingBufferMonitor(
            port=port,
            trigger_type=trigger_type,
            sample_rate_ksps=sample_rate_ksps,
            ops_baud=ops_baud,
            **(trigger_kwargs or {}),
        )
        print(
            "[MODE] Rolling buffer mode "
            f"(trigger: {trigger_type}, sample_rate: {sample_rate_ksps}ksps)"
        )

    monitor.connect()
    _reset_shot_sequence()
    if not swing_speed_mode:
        # A swing-speed session tags reps with a training implement, not a club.
        _restore_saved_club()

    if swing_speed_mode:
        swing_config = swing_speed_kwargs or {}
        radar_config = {
            **radar_config,
            "min_speed": int(swing_config.get("trigger_threshold_mph", 30)),
            "max_speed": int(swing_config.get("max_speed_mph") or 0),
        }

    logger.info(
        "[SERVER] Starting monitor: mode=%s, trigger=%s, sample_rate=%dksps",
        "swing-speed" if swing_speed_mode else ("mock" if mock else "rolling-buffer"),
        trigger_type,
        sample_rate_ksps,
    )

    # Start session logging
    session_logger = get_session_logger()
    if session_logger:
        radar_info = monitor.get_radar_info() if not mock else {}
        session_logger.start_session(
            radar_port=port if not mock else "mock",
            firmware_version=radar_info.get("Version"),
            camera_enabled=camera_capture_runtime is not None,
            camera_model="capture" if camera_capture_runtime is not None else None,
            config=_session_start_config(),
            mode="swing-speed" if swing_speed_mode else ("mock" if mock else "rolling-buffer"),
            trigger_type=None if swing_speed_mode or mock else trigger_type,
        )
        if not mock and radar_info:
            session_logger.log_connection(
                device="ops243",
                port=port or "auto",
                baud=getattr(monitor.radar, "baud", 0) if hasattr(monitor, "radar") else 0,
                firmware=radar_info.get("Version"),
            )
            # Capture the OPS radar-clock -> host-epoch offset once at startup
            # before the trigger loop runs. Sound-triggered captures use this to
            # anchor K-LD7 correlation to the OPS trigger_time instead of the
            # USB first-byte arrival time.
            radar = getattr(monitor, "radar", None)
            if not swing_speed_mode and radar is not None and hasattr(radar, "read_clock_sync"):
                try:
                    clock_sync = radar.read_clock_sync()
                    session_logger.log_clock_sync(
                        device="ops243",
                        port=port or "auto",
                        summary=clock_sync,
                    )
                except Exception:  # pylint: disable=broad-except
                    # Instrumentation must never break startup.
                    logger.warning("[SERVER] OPS clock sync read failed", exc_info=True)
        if not mock and iwr6843_runtime is not None:
            session_logger.log_connection(
                device="iwr6843",
                port=iwr6843_runtime.capture_monitor.port,
                baud=getattr(iwr6843_runtime.capture_monitor.radar, "baud", 1_041_667),
                firmware="custom-l3-dump",
                estimator="lcmf_v1",
                trigger_pin_bcm=iwr6843_runtime_config.get("trigger_pin_bcm"),
            )
        if not mock and inclinometer_service is not None:
            session_logger.log_connection(
                device=inclinometer_runtime_config.get("sensor", "lis3dh"),
                port=f"i2c-{inclinometer_runtime_config.get('i2c_bus', 1)}",
                baud=0,
                address=inclinometer_runtime_config.get("i2c_address", "0x18"),
                sample_hz=inclinometer_runtime_config.get("sample_hz", 10.0),
            )

    if swing_speed_mode:
        monitor.start(
            event_callback=on_swing_speed_detected,
            live_callback=on_live_reading,
        )
        # Speed reps stream continuously; there is no dump to wait out.
        _report_status_light(STATUS_SOURCE_MONITOR, READY)
    elif not mock:

        def on_trigger_diagnostic(data: dict):
            """Forward trigger diagnostics to connected UI clients."""
            socketio.emit("trigger_diagnostic", data)

        # The capture loop reports its own readiness from here on.
        monitor.start(  # pylint: disable=unexpected-keyword-arg
            shot_callback=on_shot_detected,
            live_callback=on_live_reading,
            diagnostic_callback=on_trigger_diagnostic,
            processing_callback=on_shot_processing,
            readiness_callback=on_capture_readiness,
        )
        if iwr6843_runtime is not None:
            iwr6843_runtime.capture_monitor.arm()
    else:
        monitor.start(  # pylint: disable=unexpected-keyword-arg
            shot_callback=on_shot_detected,
            live_callback=on_live_reading,
            processing_callback=on_shot_processing,
        )
        # Simulate shot is always available. A swing recorder that reports
        # (POST /api/shots/measuring) adds its own state on top.
        _report_status_light(STATUS_SOURCE_MONITOR, READY)


def _cloud_raw_uploads_enabled() -> bool:
    """True when this Pi has opted in to raw cloud uploads. Never raises."""
    try:
        from .cloud.config import load_config

        config = load_config()
        return bool(config and config.is_active() and config.upload_raw)
    except Exception:  # pylint: disable=broad-exception-caught
        return False


def _fire_cloud_push(session_logger):
    """Best-effort, non-blocking cloud push on session end.

    Fully guarded: the uploader is opt-in and must never delay or break the
    shot/session path. The systemd timer is the safety net if this no-ops.
    """
    try:
        from .cloud.config import load_config
        from .cloud.trigger import fire_push_async

        config = load_config()
        if config is None or not config.is_active():
            return
        log_dir = getattr(session_logger, "log_dir", None)
        if log_dir is not None:
            fire_push_async(config, log_dir=log_dir)
    except Exception:  # pylint: disable=broad-exception-caught
        pass


def _run_cloud_push_for_ui():
    """Run a manual cloud push and report the result to connected UI clients."""
    socketio.emit("cloud_upload_status", {"state": "running", "message": "Uploading..."})
    try:
        from .cloud import commands
        from .cloud.client import CloudClient
        from .cloud.config import CloudConfig, load_config

        config = load_config() or CloudConfig()
        session_logger = get_session_logger()
        log_dir = getattr(session_logger, "log_dir", None)
        if log_dir is None:
            log_dir = session_logger.DEFAULT_LOG_DIR if session_logger else None
        if log_dir is None:
            log_dir = Path.home() / "openflight_sessions"

        messages = []
        summary = commands.cmd_push(
            config,
            Path(log_dir),
            CloudClient(config.endpoint, token=config.device_token or None),
            out=messages.append,
        )

        if summary.get("needs_relink"):
            state = "error"
            message = "Cloud token rejected. Re-link this Pi."
        elif summary.get("skipped") == "inactive":
            state = "error"
            message = "Cloud uploader is not linked."
        elif summary.get("offline"):
            state = "error"
            message = "Cloud unreachable."
        elif summary.get("uploaded", 0) > 0:
            state = "complete"
            message = f"Uploaded {summary['uploaded']} session(s)."
        elif messages:
            state = "complete"
            message = messages[-1]
        else:
            state = "complete"
            message = "Nothing to upload."

        socketio.emit(
            "cloud_upload_status",
            {"state": state, "message": message, "summary": summary},
        )
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.warning("[SERVER] Manual cloud upload failed: %s", exc, exc_info=True)
        socketio.emit(
            "cloud_upload_status",
            {"state": "error", "message": str(exc)},
        )


def stop_monitor():
    """Stop the launch monitor."""
    global monitor, mock_swing_speed_mode  # pylint: disable=global-statement

    # Before the (possibly slow) stop: nothing from here on is measured.
    _report_status_light(STATUS_SOURCE_MONITOR, OFFLINE)

    # End session logging
    session_logger = get_session_logger()
    if session_logger:
        session_logger.end_session()
        _fire_cloud_push(session_logger)

    if monitor:
        monitor.stop()
        monitor.disconnect()
        monitor = None
    mock_swing_speed_mode = False


class MockLaunchMonitor:
    """Mock launch monitor for UI development without radar hardware.

    Like the rolling-buffer radar it reports ``capturing`` then ``calculating``
    to ``processing_callback`` (and ``failed`` for ``simulate_shot(fail=True)``).
    With ``enrichment_ms`` it also stands in for IWR6843/camera hardware: shots
    are recorded without horizontal launch, club path and spin axis, and
    ``enrich`` supplies them after that delay, so mock shots go provisional then
    final through the real enrichment pipeline.
    """

    def __init__(self, *, enrichment_ms: float = 0.0, processing_step_s: float = 0.15):
        """Initialize mock monitor."""
        if enrichment_ms < 0:
            raise ValueError("Mock enrichment delay must not be negative")
        self.enrichment_ms = enrichment_ms
        self.processing_step_s = processing_step_s
        self._shots: List[Shot] = []
        self._running = False
        self._shot_callback = None
        self._processing_callback = None
        self._current_club = ClubType.DRIVER
        self._club_history = SelectionHistory(self._current_club)

    def connect(self):
        """Connect to mock radar (no-op)."""
        return True

    def disconnect(self):
        """Disconnect from mock radar."""
        self.stop()

    def start(self, shot_callback=None, live_callback=None, processing_callback=None):  # pylint: disable=unused-argument
        """Start mock monitoring."""
        self._shot_callback = shot_callback
        self._processing_callback = processing_callback
        self._running = True
        print("Mock monitor started - simulate shots via WebSocket")

    def stop(self):
        """Stop mock monitoring."""
        self._running = False

    def _notify_processing(self, state: str, *, pause: bool = True) -> None:
        """Report a processing state; UI errors must not break the simulated shot."""
        if self._processing_callback is None:
            return
        try:
            self._processing_callback(state)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.warning("[MOCK] Processing callback failed", exc_info=True)
        if pause and self.processing_step_s > 0:
            time.sleep(self.processing_step_s)

    @staticmethod
    def _simulated_direction(confidence: float) -> dict:
        """Horizontal launch, club path and spin axis: what IWR6843/camera measure."""
        defaults = SHOT_SIMULATION_DEFAULTS
        launch_h = random.gauss(0, defaults.horizontal_launch_std_dev_deg)
        return {
            "launch_angle_horizontal": round(launch_h, 1),
            "launch_angle_horizontal_confidence": confidence,
            "launch_angle_horizontal_source": "mock",
            "club_path_deg": round(
                random.uniform(-defaults.club_path_max_abs_deg, defaults.club_path_max_abs_deg),
                1,
            ),
            "spin_axis_deg": round(
                launch_h
                - random.uniform(
                    -defaults.spin_axis_error_max_abs_deg,
                    defaults.spin_axis_error_max_abs_deg,
                ),
                1,
            ),
        }

    def enrich(self, shot: Shot) -> float:
        """Simulate optional hardware: wait ``enrichment_ms``, then add direction.

        Returns the elapsed milliseconds, as the hardware timings are reported.
        """
        started = time.monotonic()
        time.sleep(self.enrichment_ms / 1000.0)
        confidence = shot.launch_angle_confidence or SHOT_SIMULATION_DEFAULTS.confidence_min
        for field, value in self._simulated_direction(confidence).items():
            setattr(shot, field, value)
        return (time.monotonic() - started) * 1000.0

    def _simulated_swing(self, ball_speed: Optional[float]) -> tuple[float, float, float, float]:
        """Full-swing ball speed, spin, vertical launch and attack angle."""
        physics = get_club_physics(self._current_club)
        profile = get_club_simulation_profile(self._current_club)
        defaults = SHOT_SIMULATION_DEFAULTS
        if ball_speed is None:
            ball_speed = max(
                defaults.min_ball_speed_mph,
                min(
                    defaults.max_ball_speed_mph,
                    random.gauss(
                        physics.average_ball_speed_mph,
                        profile.ball_speed_std_dev_mph,
                    ),
                ),
            )
        spin_rpm = max(
            defaults.min_spin_rpm,
            random.gauss(profile.average_spin_rpm, profile.spin_std_dev_rpm),
        )
        launch_v = max(
            defaults.min_launch_deg,
            random.gauss(physics.optimal_launch_deg, profile.launch_std_dev_deg),
        )
        club_aoa = random.gauss(
            defaults.angle_of_attack_mean_deg,
            defaults.angle_of_attack_std_dev_deg,
        )
        return ball_speed, spin_rpm, launch_v, club_aoa

    def _simulated_putt(self, ball_speed: Optional[float]) -> tuple[float, float, float, float]:
        """Putt ball speed, spin, vertical launch and attack angle."""
        physics = get_club_physics(ClubType.PUTTER)
        profile = get_club_simulation_profile(ClubType.PUTTER)
        defaults = PUTT_SIMULATION_DEFAULTS
        if ball_speed is None:
            ball_speed = max(
                defaults.min_ball_speed_mph,
                random.gauss(physics.average_ball_speed_mph, profile.ball_speed_std_dev_mph),
            )
        spin_rpm = max(
            defaults.min_spin_rpm,
            random.gauss(profile.average_spin_rpm, profile.spin_std_dev_rpm),
        )
        launch_v = min(
            defaults.max_launch_deg,
            max(
                defaults.min_launch_deg,
                random.gauss(physics.optimal_launch_deg, profile.launch_std_dev_deg),
            ),
        )
        club_aoa = random.gauss(
            defaults.angle_of_attack_mean_deg,
            defaults.angle_of_attack_std_dev_deg,
        )
        return ball_speed, spin_rpm, launch_v, club_aoa

    def simulate_shot(self, ball_speed: float = None, *, fail: bool = False):
        """Simulate a shot for testing using realistic TrackMan-based values.

        ``fail`` simulates a capture the radar could not process: ``failed`` is
        reported and no shot is recorded (returns ``None``).
        """
        self._notify_processing("capturing")
        self._notify_processing("calculating", pause=not fail)
        if fail:
            self._notify_processing("failed", pause=False)
            return None

        profile = get_club_simulation_profile(self._current_club)
        defaults = SHOT_SIMULATION_DEFAULTS
        simulate_launch = (
            self._simulated_putt if self._current_club is ClubType.PUTTER else self._simulated_swing
        )
        ball_speed, spin_rpm, launch_v, club_aoa = simulate_launch(ball_speed)

        smash_factor = profile.average_smash + random.uniform(
            -defaults.smash_variation, defaults.smash_variation
        )
        club_speed = ball_speed / smash_factor

        launch_confidence = round(
            random.uniform(defaults.confidence_min, defaults.confidence_max), 2
        )
        # With simulated enrichment these arrive later, as from IWR6843/camera.
        direction = (
            {field: None for field in self._simulated_direction(launch_confidence)}
            if self.enrichment_ms > 0
            else self._simulated_direction(launch_confidence)
        )

        shot = Shot(
            ball_speed_mph=ball_speed,
            club_speed_mph=club_speed,
            timestamp=datetime.now(),
            club=self._current_club,
            spin_rpm=spin_rpm,
            spin_confidence=random.choice(defaults.spin_confidence_choices),
            launch_angle_vertical=round(launch_v, 1),
            launch_angle_confidence=launch_confidence,
            launch_angle_vertical_confidence=launch_confidence,
            launch_angle_vertical_source="mock",
            angle_source="mock",
            club_angle_deg=round(club_aoa, 1),
            mode="mock",
            **direction,
        )

        self._shots.append(shot)

        if self._shot_callback:
            self._shot_callback(shot)

        return shot

    def get_shots(self) -> List[Shot]:
        """Get all recorded shots."""
        return self._shots.copy()

    def get_session_stats(self) -> dict:
        """Get session statistics."""
        return summarize_shots(self._shots, mode="mock")

    def clear_session(self):
        """Clear all recorded shots."""
        self._shots = []

    def set_club(self, club: ClubType):
        """Set the current club for future shots."""
        self._current_club = club
        self._club_history.record(club)

    def restore_club(self, club: ClubType):
        """Start on the club in use before a restart, for swings made then too."""
        self._current_club = club
        self._club_history = SelectionHistory(club)

    def club_at(self, age_s: float) -> ClubType:
        """The club that was selected ``age_s`` seconds ago."""
        return self._club_history.at(age_s)

    @property
    def current_club(self) -> ClubType:
        """Club selected for the next shot."""
        return self._current_club

    def record_measured_shot(self, shot: Shot) -> Shot:
        """Publish a shot measured outside the OPS path, like a simulated one.

        Before the OPS243 is fitted, the camera-triggered TI radar recorder
        measures real swings. They join this session's history and stats and go
        through the same shot callback as simulated shots.
        """
        self._shots.append(shot)
        if self._shot_callback:
            self._shot_callback(shot)
        return shot


class _MockSwingRadar:
    """Tiny radar facade so UI tuning can exercise the swing speed controls."""

    port = "mock"
    baud = 0

    def set_min_speed_filter(self, value):  # pylint: disable=unused-argument
        """Accept mock lower speed updates."""

    def set_max_speed_filter(self, value):  # pylint: disable=unused-argument
        """Accept mock upper speed updates."""

    def set_magnitude_filter(self, min_mag=0, max_mag=0):  # pylint: disable=unused-argument
        """Accept mock magnitude updates."""

    def set_transmit_power(self, level):  # pylint: disable=unused-argument
        """Accept mock transmit power updates."""


class MockSwingSpeedMonitor:
    """Mock swing speed monitor for UI development without OPS hardware."""

    def __init__(
        self,
        trigger_threshold_mph: float = 30.0,
        max_speed_mph: Optional[float] = 130.0,
        min_readings: int = 3,
        single_reading_peak_mph: float = 60.0,
        **kwargs,  # pylint: disable=unused-argument
    ):
        self.trigger_threshold_mph = float(trigger_threshold_mph)
        self.max_speed_mph = None if max_speed_mph is None else float(max_speed_mph)
        self.min_readings = int(min_readings)
        self.single_reading_peak_mph = float(single_reading_peak_mph)
        self.radar = _MockSwingRadar()
        self._events: List[SwingSpeedEvent] = []
        self._running = False
        self._event_callback = None
        self.training_implement = "driver"
        self.training_implement_label = "Driver"

    def connect(self):
        """Connect to mock radar."""
        return True

    def disconnect(self):
        """Disconnect from mock radar."""
        self.stop()

    def start(self, event_callback=None, live_callback=None):  # pylint: disable=unused-argument
        """Start mock swing speed monitoring."""
        self._event_callback = event_callback
        self._running = True
        print("Mock swing speed monitor started - simulate swings via WebSocket")

    def stop(self):
        """Stop mock monitoring."""
        self._running = False

    def get_radar_info(self):
        """Return mock radar metadata."""
        return {"Version": "mock-swing-speed"}

    def simulate_shot(self, peak_speed: float = None):
        """Simulate a club-only swing speed rep."""
        lower = max(20.0, float(self.trigger_threshold_mph))
        upper = float(self.max_speed_mph) if self.max_speed_mph is not None else 130.0
        upper = max(lower + 1.0, upper)

        if peak_speed is None:
            center = min(max(lower + 35.0, 95.0), upper - 4.0)
            peak_speed = random.gauss(center, 6.0)

        peak_speed = max(lower, min(upper, float(peak_speed)))
        trigger_speed = max(lower, min(peak_speed, peak_speed - random.uniform(12.0, 24.0)))
        reading_count = random.randint(max(1, self.min_readings), max(self.min_readings + 3, 8))

        event = SwingSpeedEvent(
            peak_speed_mph=peak_speed,
            timestamp=datetime.now(),
            duration_ms=random.uniform(850.0, 1800.0),
            reading_count=reading_count,
            trigger_speed_mph=trigger_speed,
            peak_magnitude=random.uniform(80.0, 450.0),
            training_implement=self.training_implement,
            training_implement_label=self.training_implement_label,
        )
        self._events.append(event)

        if self._event_callback:
            self._event_callback(event)

        return event

    def get_shots(self) -> List[Shot]:
        """Swing speed mode has no ball-flight shots."""
        return []

    def get_events(self) -> List[SwingSpeedEvent]:
        """Get all simulated swing speed reps."""
        return list(self._events)

    def get_session_stats(self) -> dict:
        """Get swing speed session statistics."""
        if not self._events:
            return {
                "shot_count": 0,
                "avg_ball_speed": 0,
                "max_ball_speed": 0,
                "min_ball_speed": 0,
                "avg_club_speed": None,
                "avg_smash_factor": None,
                "avg_carry_est": 0,
            }

        speeds = [event.peak_speed_mph for event in self._events]
        return {
            "shot_count": len(self._events),
            "avg_ball_speed": statistics.mean(speeds),
            "max_ball_speed": max(speeds),
            "min_ball_speed": min(speeds),
            "std_dev": statistics.stdev(speeds) if len(speeds) > 1 else 0,
            "avg_club_speed": statistics.mean(speeds),
            "avg_smash_factor": None,
            "avg_carry_est": 0,
        }

    def clear_session(self):
        """Clear all simulated swing speed reps."""
        self._events = []

    def set_club(self, club: ClubType):  # pylint: disable=unused-argument
        """Accept club changes for API compatibility."""

    def set_training_implement(self, implement: str, label: str):
        """Set the training implement stamped onto future mock reps."""
        self.training_implement = implement
        self.training_implement_label = label


def _add_ballistics_arguments(parser):
    """Add the preferred ballistic carry model and its explicit opt-out."""
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--ballistics",
        action="store_true",
        dest="ballistics",
        help=(
            "Use the physics-based carry simulator (drag + Magnus, RK4). "
            "This is the default; shots without a vertical launch angle "
            "fall back to the legacy table estimator."
        ),
    )
    group.add_argument(
        "--no-ballistics",
        action="store_false",
        dest="ballistics",
        help="Disable the physics simulator and use the legacy carry table for all shots.",
    )
    parser.set_defaults(ballistics=True)


def _add_battery_arguments(parser):
    """Add explicit battery-provider selection."""
    parser.add_argument(
        "--battery",
        choices=SUPPORTED_BATTERY_PROVIDERS,
        default=None,
        help="Show battery and external-power status using the selected provider",
    )


def _add_status_light_arguments(parser):
    """Add the optional front-panel status light."""
    parser.add_argument(
        "--status-led-gpio",
        type=int,
        default=None,
        metavar="BCM",
        help=(
            "BCM GPIO driving a front-panel status LED: solid when ready for a swing, "
            "blinking while the last swing is measured, off when not ready. "
            "Suggested: 23 (physical pin 16). Default: no LED"
        ),
    )


def _apply_kld7_device_defaults(args, dev_root: Path = Path("/dev")) -> None:
    """Preserve kiosk symlink discovery while keeping CLI policy in the server."""
    vertical = dev_root / "kld7_vertical"
    horizontal = dev_root / "kld7_horizontal"
    if args.kld7 and args.kld7_port is None and vertical.exists():
        args.kld7_port = str(vertical)
    if args.kld7 and horizontal.exists():
        args.kld7_horizontal = True
    if args.kld7_horizontal and args.kld7_horizontal_port is None and horizontal.exists():
        args.kld7_horizontal_port = str(horizontal)


def main():
    """Run the server."""
    import argparse  # pylint: disable=import-outside-toplevel

    parser = argparse.ArgumentParser(description="OpenFlight UI Server")
    parser.add_argument("--port", "-p", help="Serial port for radar")
    parser.add_argument(
        "--ops-baud",
        type=int,
        default=None,
        help=(
            "Target UART baud for the OPS243 on the GPIO header "
            f"(default {OPS243Radar.DEFAULT_UART_BAUD}). Only meaningful when "
            "--port is a UART device such as /dev/ttyAMA0; drop to 115200 if "
            "230400 proves unreliable on your board."
        ),
    )
    parser.add_argument("--mock", "-m", action="store_true", help="Run in mock mode without radar")
    parser.add_argument(
        "--mock-swing-speed",
        action="store_true",
        help="Run swing speed training mode with simulated reps and no OPS radar",
    )
    parser.add_argument(
        "--mock-enrichment-ms",
        type=float,
        default=0.0,
        metavar="MS",
        help=(
            "With --mock, simulate IWR6843/camera enrichment taking MS milliseconds: "
            "shots arrive provisional, then final with direction data (default: off)"
        ),
    )
    parser.add_argument("--host", default="0.0.0.0", help="Host to bind to (default: 0.0.0.0)")
    parser.add_argument(
        "--web-port", type=int, default=8080, help="Web server port (default: 8080)"
    )
    parser.add_argument(
        "--startup-status-file",
        default=None,
        help="Write structured initialization progress for the optional kiosk splash",
    )
    parser.add_argument(
        "--debug", "-d", action="store_true", help="Enable verbose FFT/CFAR debug output"
    )
    parser.add_argument(
        "--radar-log", action="store_true", help="Log raw radar data to console (Python logging)"
    )
    parser.add_argument(
        "--show-raw", action="store_true", help="Show raw radar readings in console (signed values)"
    )
    parser.add_argument(
        "--camera-capture",
        action="store_true",
        help=(
            "Enable high-speed camera rolling-buffer capture and replay "
            "(with --mock: live preview and exposure only; simulated shots take no clips)"
        ),
    )
    parser.add_argument(
        "--recorder-camera-url",
        default=None,
        help=(
            "Show the swing recorder's camera on the Camera tab (its --preview-port, "
            "for example http://127.0.0.1:8091) when this server does not run the camera"
        ),
    )
    parser.add_argument(
        "--camera-shot-analysis",
        action="store_true",
        help=(
            "Enable camera capture with experimental impact-aware ball and club analysis "
            "instead of the legacy camera analyzer"
        ),
    )
    parser.add_argument("--camera-capture-width", type=int, default=640)
    parser.add_argument("--camera-capture-height", type=int, default=400)
    parser.add_argument("--camera-capture-fps", type=float, default=300.0)
    parser.add_argument("--camera-capture-pre-ms", type=float, default=150.0)
    parser.add_argument("--camera-capture-post-ms", type=float, default=50.0)
    parser.add_argument(
        "--camera-capture-exposure-us",
        type=int,
        default=1000,
        help="Exposure seed used by the one-time startup calibration.",
    )
    parser.add_argument(
        "--camera-capture-gain",
        type=float,
        default=4.0,
        help="Analogue-gain seed used by the one-time startup calibration.",
    )
    parser.add_argument(
        "--camera-capture-mount-height-m",
        type=float,
        default=0.20955,
        help="Camera optical-center height above the hitting surface (default: 8.25 in).",
    )
    parser.add_argument(
        "--camera-capture-horizontal-offset-deg",
        type=float,
        default=0.0,
        help="Measured camera target-line correction added to horizontal launch angles.",
    )
    parser.add_argument(
        "--camera-capture-lateral-offset-m",
        type=float,
        default=0.0,
        help=(
            "Camera optical-center lateral position relative to radar center in meters; "
            "positive is target-right when looking downrange."
        ),
    )
    parser.add_argument(
        "--camera-capture-roll-deg",
        type=float,
        default=0.0,
        help=(
            "Clockwise image-roll correction applied to camera preview and geometry "
            "without modifying saved raw frames."
        ),
    )
    parser.add_argument(
        "--camera-capture-stream",
        choices=("raw", "main-y"),
        default="raw",
        help="Camera stream to persist (raw preserves OV9281 R8 detail; main-y is smaller).",
    )
    parser.add_argument(
        "--camera-capture-scaler-crop",
        default=None,
        help="Optional Picamera2 ScalerCrop as X,Y,W,H.",
    )
    parser.add_argument(
        "--camera-capture-rotate-180",
        action="store_true",
        help="Rotate saved camera frames 180 degrees.",
    )
    parser.add_argument(
        "--camera-capture-mirror-horizontal",
        action="store_true",
        help="Mirror saved frames left-to-right after mount rotation.",
    )
    parser.add_argument(
        "--session-location",
        "-l",
        default="range",
        help="Location identifier for session logs (e.g., 'range', 'course', 'home')",
    )
    parser.add_argument(
        "--log-dir", help="Directory for session logs (default: ~/openflight_sessions)"
    )
    parser.add_argument(
        "--profiles-path",
        default=None,
        help=(
            "Path to profiles.json (default: OPENFLIGHT_PROFILES_PATH or "
            "~/.config/openflight/profiles.json)"
        ),
    )
    parser.add_argument("--no-logging", action="store_true", help="Disable session logging")
    _add_battery_arguments(parser)
    _add_status_light_arguments(parser)
    parser.add_argument(
        "--sim",
        action="store_true",
        help="Enable simulator connectors from config/sim.json (GSPro / OpenGolfSim / PAR-TEE). "
        "Off by default.",
    )
    _add_ballistics_arguments(parser)
    parser.add_argument(
        "--no-air-meter",
        action="store_true",
        help="Don't listen for the Govee H5075 air meter (on by default on Linux)",
    )
    parser.add_argument(
        "--air-meter-address",
        default=None,
        help="Bluetooth address of the Govee meter (default: the first GVH5075 heard)",
    )
    parser.add_argument(
        "--ble",
        action="store_true",
        help="Advertise completed shots over Bluetooth LE for the OpenFlight iOS app",
    )
    parser.add_argument(
        "--trigger",
        choices=["hardware", "sound", "speed"],
        default="sound",
        help="Trigger strategy (default: sound)",
    )
    parser.add_argument(
        "--trigger-threshold",
        "--speed-trigger-threshold",
        "--trigger-speed",
        dest="trigger_threshold",
        type=float,
        default=None,
        help="Internal or host speed-trigger threshold in mph (hardware default: 25)",
    )
    parser.add_argument(
        "--trigger-magnitude",
        type=int,
        default=25,
        help="OPS243 internal trigger magnitude SMn, 1-2000 (default: 25)",
    )
    parser.add_argument(
        "--pre-trigger-segments",
        type=int,
        default=6,
        help="Internal hardware-trigger pre-trigger segments S#n, 0-32 (default: 6)",
    )
    parser.add_argument(
        "--swing-speed",
        action="store_true",
        help="Run club-only swing speed training mode (no impact or ball required)",
    )
    parser.add_argument(
        "--swing-speed-threshold",
        type=float,
        default=30.0,
        help="Outbound speed threshold that starts a swing speed rep (default: 30 mph)",
    )
    parser.add_argument(
        "--swing-speed-max",
        type=float,
        default=130.0,
        help="Maximum plausible swing speed accepted from OPS reports; use 0 to disable (default: 130 mph)",
    )
    parser.add_argument(
        "--swing-speed-min-readings",
        type=int,
        default=3,
        help="Minimum qualifying radar readings required to count a swing speed rep (default: 3)",
    )
    parser.add_argument(
        "--swing-speed-single-peak",
        type=float,
        default=60.0,
        help="Peak speed that can count as a swing from one radar reading (default: 60 mph)",
    )
    parser.add_argument(
        "--swing-speed-num-reports",
        type=int,
        default=8,
        help="Number of OPS speed candidates to report per sample cycle (default: 8)",
    )
    parser.add_argument(
        "--swing-speed-end-ms",
        type=float,
        default=1000.0,
        help="Milliseconds below threshold before ending a swing speed rep (default: 1000)",
    )
    parser.add_argument(
        "--swing-speed-cooldown-ms",
        type=float,
        default=750.0,
        help="Cooldown after a swing speed rep before accepting another (default: 750)",
    )
    parser.add_argument(
        "--swing-speed-rejected-cooldown-ms",
        type=float,
        default=100.0,
        help="Cooldown after an ignored short motion before re-arming (default: 100)",
    )
    parser.add_argument(
        "--sound-pre-trigger",
        type=int,
        default=16,
        help=(
            "Pre-trigger segments S#n, 0-32 "
            "(default: 16 = 50/50 split, each segment ~4.27ms at 30ksps)"
        ),
    )
    parser.add_argument(
        "--sample-rate",
        type=int,
        default=30,
        help=(
            "Radar sample rate in ksps (default: 30). "
            "Lower = longer buffer but lower max speed. "
            "25=174mph/164ms, 27=187mph/152ms"
        ),
    )
    parser.add_argument(
        "--iwr6843",
        action="store_true",
        help="Enable TI IWR6843 L3 capture and LCMF-v1 vertical launch angle",
    )
    parser.add_argument(
        "--inclinometer",
        action="store_true",
        help="Enable LIS3DH or LSM6DS3 enclosure pitch compensation for IWR6843 tilt (auto-detected)",
    )
    parser.add_argument(
        "--inclinometer-zero-offset",
        type=float,
        default=0.0,
        help="Degrees added to raw inclinometer pitch (default: 0)",
    )
    parser.add_argument(
        "--inclinometer-pitch-axis",
        choices=("x", "y"),
        default="y",
        help=(
            "Accelerometer axis that runs along the radar tilt direction: the one that "
            "reads about +1g with the enclosure on its back (default: y)"
        ),
    )
    parser.add_argument(
        "--inclinometer-pitch-reverse",
        action="store_true",
        help="Flip the pitch axis when it reads about -1g with the enclosure on its back",
    )
    parser.add_argument(
        "--iwr6843-port", default=None, help="TI serial port (auto-detect by default)"
    )
    parser.add_argument(
        "--iwr6843-config",
        default="config/iwr6843_l3dump_wide_24f3ms_53bin_iq16.cfg",
        help="TI RF config matching the flashed L3 firmware",
    )
    parser.add_argument(
        "--iwr6843-cal",
        default="config/iwr6843_calibration_reference.json",
        help="TI complex array/range calibration JSON",
    )
    parser.add_argument(
        "--iwr6843-trigger-pin",
        type=int,
        default=17,
        help="BCM GPIO receiving the shared sound-trigger edge (default: 17)",
    )
    parser.add_argument(
        "--iwr6843-tee-m",
        type=float,
        default=1.575,
        help="Antenna-center to tee slant range in metres (default: 1.575)",
    )
    parser.add_argument(
        "--iwr6843-net-m",
        type=float,
        default=4.6,
        help="Antenna-center to net range in metres (default: 4.6)",
    )
    parser.add_argument(
        "--iwr6843-tilt-deg",
        type=float,
        default=None,
        help="Override mount tilt from the TI calibration JSON",
    )
    parser.add_argument(
        "--iwr6843-radar-height-m",
        type=float,
        default=None,
        help="Override antenna-center height from the TI calibration JSON",
    )
    parser.add_argument(
        "--iwr6843-ball-height-m",
        type=float,
        default=0.040,
        help="Ball-center height above the floor/mat (default: 0.040)",
    )
    parser.add_argument(
        "--iwr6843-tx-order",
        choices=("auto", "normal", "reversed"),
        default="auto",
        help="TI TDM chirp order; auto reads the chirp masks from the cfg",
    )
    parser.add_argument(
        "--iwr6843-capture-timeout",
        type=float,
        default=16.0,
        help=(
            "Maximum seconds an OPS shot waits for its TI UART dump "
            "(default: 16). A 25-frame ring is 763,200 bytes, which takes "
            "7.4 s at the saturated 1,041,667 baud link."
        ),
    )
    parser.add_argument(
        "--iwr6843-output-dir",
        default=None,
        help=(
            "Raw TI dump directory, used when --debug or cloud raw uploads "
            "(openflight-cloud raw on) are enabled (default: <session-log-dir>/iwr6843)"
        ),
    )
    parser.add_argument(
        "--iwr6843-azimuth-offset-deg",
        type=float,
        default=0.0,
        help=(
            "Azimuth of the radar boresight relative to the target line, in degrees. "
            "Positive means boresight points right of the target line. Added to "
            "measured horizontal launch and club path; 0 reports both relative "
            "to boresight."
        ),
    )
    parser.add_argument(
        "--iwr6843-horizontal-phase-reference-rad",
        type=float,
        default=None,
        help=(
            "Static target-line phase measured by horizontal aim calibration. "
            "Subtracted from the TX2 horizontal proxy before angle conversion."
        ),
    )
    parser.add_argument(
        "--kld7",
        action="store_true",
        help="[DEPRECATED] Enable K-LD7 vertical angle radar (launch angle)",
    )
    parser.add_argument(
        "--kld7-port",
        default=None,
        help="K-LD7 vertical serial port (auto-detect if not specified)",
    )
    parser.add_argument(
        "--kld7-angle-offset",
        type=float,
        default=1.5,
        help=(
            "K-LD7 vertical boresight offset in degrees. Not user-measurable "
            "without a corner reflector; 1.5 is the calibrated default for the "
            "standard mount (default: 1.5)"
        ),
    )
    parser.add_argument(
        "--max-single-channel-spread",
        type=float,
        default=None,
        metavar="DEG",
        help=(
            "Withhold a radar vertical launch that rests on one channel when the "
            "two channels disagreed by more than DEG (component spread); the club "
            "and speed estimate stands in and the horizontal launch is kept. "
            "Off by default."
        ),
    )
    parser.add_argument(
        "--spin-model",
        choices=("kinematic", "club-anchored"),
        default="kinematic",
        help=(
            "Calculated-spin model. kinematic: 170*v*sin(LA)^1.2 (needs a measured "
            "launch). club-anchored: the club's typical (TrackMan tour) spin, nudged "
            "within limits for ball speed and measured launch; less sensitive to "
            "launch-angle noise. club-anchored turns calculated spin on by itself."
        ),
    )
    parser.add_argument(
        "--calculated-spin",
        action="store_true",
        help=(
            "Replace radar-measured spin with the kinematic estimate "
            "(170*v*sin(LA)^1.2) when the launch angle was measured. The 24 GHz "
            "OPS return carries no usable spin line (see "
            "src/openflight/spin_estimate.py); the measured value is kept in "
            "spin_rpm_measured for offline scoring"
        ),
    )
    parser.add_argument(
        "--wood-spin-axis",
        action="store_true",
        help=(
            "Also derive a spin axis (draw/fade curve) for drivers, woods and "
            "hybrids. Off by default: an off-centre strike on those clubs tilts "
            "the axis as much as face-to-path does, and strike location is not "
            "measured, so the curve can be far out or reversed. Irons and wedges "
            "always get one when launch direction and club path are trusted "
            "(see src/openflight/d_plane.py)"
        ),
    )
    parser.add_argument(
        "--kld7-mount-tilt",
        type=float,
        default=os.getenv("KLD7_MOUNT_TILT"),
        help=(
            "K-LD7 vertical radar mount tilt in degrees. REQUIRED with --kld7 — "
            "measure it with a phone inclinometer against the radar face; there is "
            "no default because a wrong tilt silently corrupts the launch angle"
        ),
    )
    parser.add_argument(
        "--kld7-ball-distance",
        type=float,
        default=5.0,
        help="Radar-to-tee distance in feet (default: 5.0)",
    )
    parser.add_argument(
        "--net-distance",
        dest="net_distance",
        type=float,
        default=10.0,
        help=(
            "Ball-to-net/screen distance in feet (two_ray). For nets beyond the "
            "~11ft FSK range wrap, far-flight frames are de-aliased and kept "
            "instead of dropped (default: 10.0; nets at/inside the wrap are "
            "unaffected)."
        ),
    )
    parser.add_argument(
        "--kld7-radar-height-inches",
        dest="kld7_radar_height_inches",
        type=float,
        default=4.0,
        help=(
            "K-LD7 radar height above the ball in inches, used by the ball-speed "
            "cosine correction geometry (default: 4.0)"
        ),
    )
    parser.add_argument(
        "--kld7-vertical-raw",
        dest="kld7_vertical_raw",
        action="store_true",
        help=(
            "TEST MODE: show the raw vertical launch angle for every shot the "
            "estimator produces, bypassing all display guardrails (plausibility, "
            "soft-lane, estimator-agreement, confidence floor). Default off."
        ),
    )
    parser.add_argument(
        "--kld7-horizontal",
        action="store_true",
        help="[DEPRECATED] Enable K-LD7 horizontal angle radar (club path)",
    )
    parser.add_argument("--kld7-horizontal-port", default=None, help="K-LD7 horizontal serial port")
    parser.add_argument(
        "--kld7-horizontal-offset",
        type=float,
        default=0.0,
        help="K-LD7 horizontal angle offset in degrees (default: 0.0)",
    )
    args = parser.parse_args()
    _apply_kld7_device_defaults(args)
    if args.camera_shot_analysis:
        args.camera_capture = True

    if args.trigger_threshold is not None and args.trigger_threshold < 0:
        parser.error("--trigger-threshold must be non-negative")
    if args.trigger == "hardware" and not 1 <= args.trigger_magnitude <= 2000:
        parser.error("--trigger-magnitude must be between 1 and 2000")
    if args.trigger == "hardware" and args.sample_rate != 30:
        parser.error("--trigger hardware requires --sample-rate 30")
    if args.trigger == "hardware" and not 0 <= args.pre_trigger_segments <= 32:
        parser.error("--pre-trigger-segments must be between 0 and 32")

    # Mount tilt cannot be defaulted safely (a wrong value silently biases the
    # launch angle), so require it whenever the K-LD7 radars are enabled.
    if args.kld7 and args.kld7_mount_tilt is None:
        parser.error("--kld7-mount-tilt is required when --kld7 is passed")
    if args.mock_enrichment_ms < 0:
        parser.error("--mock-enrichment-ms must not be negative")
    if args.mock_enrichment_ms > 0 and (not args.mock or args.mock_swing_speed):
        parser.error("--mock-enrichment-ms requires --mock (launch monitor mode)")
    if args.mock_swing_speed:
        args.mock = True
        args.swing_speed = True
    elif args.swing_speed and args.mock:
        parser.error(
            "--swing-speed requires real OPS243 radar hardware; use --mock-swing-speed for UI testing"
        )

    if args.iwr6843 and args.kld7:
        parser.error("--iwr6843 and vertical --kld7 cannot both own launch angle")
    if args.iwr6843 and args.kld7_horizontal:
        parser.error("--iwr6843 and horizontal --kld7 cannot both own club path")
    if args.inclinometer and not args.iwr6843:
        parser.error("--inclinometer requires --iwr6843")
    if args.iwr6843 and args.mock:
        parser.error("--iwr6843 cannot be used with --mock")
    # --camera-capture is allowed with --mock: the camera still previews, sets its
    # exposure and saves GPIO-triggered clips, while simulated shots never take a
    # clip (_enrich_shot_from_optional_hardware skips mock shots). Shot analysis
    # needs real radar shots to fuse with, so it stays blocked.
    if args.camera_shot_analysis and args.mock:
        parser.error("--camera-shot-analysis cannot be used with --mock")
    if args.iwr6843 and (args.iwr6843_tee_m <= 0 or args.iwr6843_net_m <= 0):
        parser.error("--iwr6843-tee-m and --iwr6843-net-m must be positive")
    if args.camera_capture and (
        args.camera_capture_width <= 0
        or args.camera_capture_height <= 0
        or args.camera_capture_fps <= 0
        or args.camera_capture_pre_ms <= 0
        or args.camera_capture_post_ms <= 0
        or args.camera_capture_exposure_us <= 0
        or args.camera_capture_gain <= 0
        or args.camera_capture_mount_height_m <= 0
    ):
        parser.error("--camera-capture dimensions, timing, exposure, and gain must be positive")
    camera_capture_scaler_crop = None
    if args.camera_capture_scaler_crop:
        try:
            from .camera.capture_runtime import parse_scaler_crop

            camera_capture_scaler_crop = parse_scaler_crop(args.camera_capture_scaler_crop)
        except ValueError as exc:
            parser.error(f"--camera-capture-scaler-crop: {exc}")
    # The radar can only be moved to a rate it has an API command for, so an
    # unsupported value is refused by the hardware and leaves the link at
    # whatever answered -- a silent slow link, which presents as an
    # unresponsive app rather than a bad flag. Fail at the CLI instead.
    if args.ops_baud is not None and args.ops_baud not in UART_BAUD_COMMANDS:
        supported = ", ".join(str(b) for b in sorted(UART_BAUD_COMMANDS))
        parser.error(f"--ops-baud must be one of {supported} (got {args.ops_baud})")
    # Driving a pin another part already uses could short a signal or toggle
    # the UPS charger, so refuse before anything touches the GPIO.
    if args.status_led_gpio is not None:
        try:
            check_status_led_pin(args.status_led_gpio, sound_trigger_pin=args.iwr6843_trigger_pin)
        except ValueError as error:
            parser.error(f"--status-led-gpio: {error}")
    global ballistics_enabled
    global battery_provider
    global profile_store
    global ball_speed_correction_enabled
    global ball_speed_correction_distance_ft
    global ball_speed_correction_ball_above_radar_ft
    # Cosine correction rides on whichever vertical radar supplies launch.
    # LCMF itself always receives the original OPS radial speed first.
    ball_speed_correction_enabled = args.kld7 or args.iwr6843
    ball_speed_correction_distance_ft = args.kld7_ball_distance
    ball_speed_correction_ball_above_radar_ft = -args.kld7_radar_height_inches / 12.0
    global _VERTICAL_RADAR_GATE_BYPASS
    _VERTICAL_RADAR_GATE_BYPASS = args.kld7_vertical_raw
    global calculated_spin_enabled, spin_model, single_channel_max_spread_deg
    spin_model = args.spin_model
    single_channel_max_spread_deg = args.max_single_channel_spread
    calculated_spin_enabled = args.calculated_spin or spin_model == SPIN_MODEL_CLUB_ANCHORED
    global wood_spin_axis_enabled
    wood_spin_axis_enabled = args.wood_spin_axis
    ballistics_enabled = args.ballistics
    battery_provider = args.battery
    profile_store = ProfileStore(args.profiles_path)
    startup_status = StartupStatusReporter(
        args.startup_status_file,
        configured_startup_components(
            mock=args.mock,
            camera=args.camera_capture,
            iwr6843=args.iwr6843,
            inclinometer=args.inclinometer,
            kld7=args.kld7,
            kld7_horizontal=args.kld7_horizontal,
            battery=bool(args.battery),
            simulators=args.sim,
        ),
    )
    startup_status.start("server", "Preparing OpenFlight server")

    # Configure logging - always show INFO and above for openflight modules
    # This ensures trigger events and important messages are visible
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    # Set rolling buffer logger to INFO so trigger events are visible
    logging.getLogger("openflight.rolling_buffer").setLevel(logging.INFO)
    logging.getLogger("openflight.rolling_buffer.trigger").setLevel(logging.INFO)
    logging.getLogger("openflight.rolling_buffer.monitor").setLevel(logging.INFO)

    print("=" * 50)
    print("  OpenFlight UI Server")
    print("=" * 50)
    print()

    # Claimed before any hardware starts, switched off: the light stays dark
    # until every reporting source says a swing would be measured.
    global status_light  # pylint: disable=global-statement
    if args.status_led_gpio is not None:
        status_light = create_status_light(args.status_led_gpio)
        if status_light is not None:
            print(f"Status light: BCM{args.status_led_gpio}")
        else:
            print("Status light unavailable - running without it (see the warning above)")

    # Initialize session logger (enabled for both real and mock modes)
    if not args.no_logging:
        log_dir = Path(args.log_dir) if args.log_dir else None
        init_session_logger(log_dir=log_dir, location=args.session_location, enabled=True)
        start_clock_service(log_dir)
        # Every measured shot also goes to the player's Supabase, when one is
        # linked (~/.config/openflight/supabase.json); offline it waits on disk.
        from .cloud_shots import start_from_config  # pylint: disable=import-outside-toplevel

        cloud_uploader = start_from_config()
        if cloud_uploader is not None:
            get_session_logger().add_listener(cloud_uploader.observe)
        # And to the player's private website, when one is linked
        # (~/.config/openflight/shots-site.json).
        global site_uploader  # pylint: disable=global-statement
        site_uploader = shots_site.start_from_config(_shots_site_content)
        if site_uploader is not None:
            get_session_logger().add_listener(site_uploader.observe)
        print(f"Session logging enabled (location: {args.session_location})")
    else:
        init_session_logger(enabled=False)
        start_clock_service(Path(args.log_dir) if args.log_dir else None)
        print("Session logging DISABLED")

    if ballistics_enabled:
        print("Ballistic carry model: ENABLED (simulator + drag/Magnus)")
    else:
        print("Ballistic carry model: DISABLED (table fallback for all shots)")

    # Configure radar logging if requested
    if args.radar_log:
        logging.basicConfig(
            level=logging.DEBUG, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
        )
        radar_logger = logging.getLogger("ops243")
        radar_raw_logger = logging.getLogger("ops243.raw")
        radar_logger.setLevel(logging.DEBUG)
        radar_raw_logger.setLevel(logging.DEBUG)
        print("Radar raw logging ENABLED - all readings will be logged")

    # Enable raw reading console output if requested
    if args.show_raw:
        set_show_raw_readings(True)
        print("Raw radar readings display ENABLED - signed speed values will be shown")

    # Start the monitor. Keep sound-only settings out of the other strategies.
    if args.trigger == "sound":
        trigger_kwargs = {"pre_trigger_segments": args.sound_pre_trigger}
    elif args.trigger == "hardware":
        trigger_kwargs = {
            "trigger_threshold_mph": (
                args.trigger_threshold if args.trigger_threshold is not None else 25.0
            ),
            "trigger_magnitude": args.trigger_magnitude,
            "pre_trigger_segments": args.pre_trigger_segments,
        }
    elif args.trigger == "speed":
        trigger_kwargs = {}
        if args.trigger_threshold is not None:
            trigger_kwargs["min_trigger_speed_mph"] = args.trigger_threshold
    else:
        trigger_kwargs = {}
    swing_speed_kwargs = {
        "trigger_threshold_mph": args.swing_speed_threshold,
        "max_speed_mph": None if args.swing_speed_max <= 0 else args.swing_speed_max,
        "min_readings": args.swing_speed_min_readings,
        "single_reading_peak_mph": args.swing_speed_single_peak,
        "num_reports": args.swing_speed_num_reports,
        "end_quiet_ms": args.swing_speed_end_ms,
        "cooldown_ms": args.swing_speed_cooldown_ms,
        "rejected_cooldown_ms": args.swing_speed_rejected_cooldown_ms,
    }

    global recorder_camera_url  # pylint: disable=global-statement
    recorder_camera_url = args.recorder_camera_url
    if args.camera_capture:
        startup_status.start("camera", "Connecting high-speed camera")
        camera_capture_base = (
            Path(args.log_dir).expanduser() if args.log_dir else Path.home() / "openflight_sessions"
        )
        camera_capture_output_dir = camera_capture_base / args.session_location / "camera"
        if not init_camera_capture(
            output_dir=camera_capture_output_dir,
            gpio_pin=args.iwr6843_trigger_pin,
            width=args.camera_capture_width,
            height=args.camera_capture_height,
            fps=args.camera_capture_fps,
            pre_ms=args.camera_capture_pre_ms,
            post_ms=args.camera_capture_post_ms,
            exposure_us=args.camera_capture_exposure_us,
            gain=args.camera_capture_gain,
            mount_height_m=args.camera_capture_mount_height_m,
            lateral_offset_m=args.camera_capture_lateral_offset_m,
            horizontal_offset_deg=args.camera_capture_horizontal_offset_deg,
            roll_correction_deg=args.camera_capture_roll_deg,
            stream=args.camera_capture_stream,
            rotate_180=args.camera_capture_rotate_180,
            mirror_horizontal=args.camera_capture_mirror_horizontal,
            scaler_crop=camera_capture_scaler_crop,
            use_gpio_trigger=not args.iwr6843,
            shot_analysis_enabled=args.camera_shot_analysis,
        ):
            print("Camera capture unavailable - running without high-speed camera capture")
            startup_status.skip("camera", "High-speed camera unavailable; continuing")
        else:
            print(f"Camera capture enabled: {camera_capture_output_dir}")
            if args.camera_shot_analysis:
                print("Impact-aware camera shot analysis: ENABLED")
            startup_status.ready("camera", "High-speed camera connected")

    if args.iwr6843:
        startup_status.start("ti", "Connecting TI radar")
        iwr_output_dir = (
            Path(args.iwr6843_output_dir).expanduser()
            if args.iwr6843_output_dir
            else (
                Path(args.log_dir).expanduser()
                if args.log_dir
                else Path.home() / "openflight_sessions"
            )
            / "iwr6843"
        )
        if init_iwr6843(
            port=args.iwr6843_port,
            config_path=args.iwr6843_config,
            calibration_path=args.iwr6843_cal,
            output_dir=iwr_output_dir,
            trigger_pin=args.iwr6843_trigger_pin,
            tee_range_m=args.iwr6843_tee_m,
            net_range_m=args.iwr6843_net_m,
            tx_order=args.iwr6843_tx_order,
            capture_timeout_s=args.iwr6843_capture_timeout,
            tilt_deg=args.iwr6843_tilt_deg,
            radar_height_m=args.iwr6843_radar_height_m,
            ball_height_m=args.iwr6843_ball_height_m,
            azimuth_offset_deg=args.iwr6843_azimuth_offset_deg,
            horizontal_phase_reference_rad=args.iwr6843_horizontal_phase_reference_rad,
            # Raw cloud uploads need the dumps on disk to send them.
            save_dumps=args.debug or _cloud_raw_uploads_enabled(),
        ):
            calibration = iwr6843_runtime.calibration
            ball_speed_correction_distance_ft = args.iwr6843_tee_m * 3.28084
            ball_speed_correction_ball_above_radar_ft = (
                calibration.tee_ball_height_m - calibration.radar_height_m
            ) * 3.28084
            print(
                "IWR6843 enabled (LCMF-v1 launch angle, "
                f"BCM{args.iwr6843_trigger_pin}, {iwr6843_runtime.tx_order} TX order)"
            )
            if args.debug:
                print(f"IWR6843 raw dumps enabled: {iwr_output_dir}")
            _apply_rig_setup_to_iwr6843()
            startup_status.ready("ti", "TI radar connected")
        else:
            startup_status.error(
                "ti",
                "TI radar failed to initialize",
                _iwr6843_startup_recovery(iwr6843_runtime_config.get("error")),
            )
            print("ERROR: IWR6843 requested but failed to initialize. Exiting.")
            _cleanup_hardware_for_shutdown()
            sys.exit(1)

    if args.inclinometer:
        startup_status.start("inclinometer", "Connecting inclinometer")
        if not init_inclinometer(
            zero_offset_deg=args.inclinometer_zero_offset,
            pitch_axis=args.inclinometer_pitch_axis,
            pitch_reverse=args.inclinometer_pitch_reverse,
        ):
            print("WARNING: Inclinometer unavailable; continuing with configured IWR6843 tilt")
            startup_status.skip("inclinometer", "Inclinometer unavailable; continuing")
        else:
            startup_status.ready("inclinometer", "Inclinometer connected")

    # Initialize K-LD7 angle radars (if enabled)
    if args.kld7:
        startup_status.start("kld7_vertical", "Connecting K-LD7 launch radar")
        if init_kld7(
            port=args.kld7_port,
            orientation="vertical",
            angle_offset_deg=args.kld7_angle_offset,
            base_freq=0,
            mount_tilt_deg=args.kld7_mount_tilt,
            ball_distance_ft=args.kld7_ball_distance,
            vertical_flight_window_net_distance_ft=args.net_distance,
        ):
            offset_str = (
                f", offset: {args.kld7_angle_offset:+.1f}°" if args.kld7_angle_offset else ""
            )
            print(f"K-LD7 vertical radar enabled (launch angle{offset_str})")
            startup_status.ready("kld7_vertical", "K-LD7 launch radar connected")
        else:
            startup_status.error(
                "kld7_vertical",
                "K-LD7 launch radar failed to connect",
                "Check the K-LD7 USB connection and power, then relaunch OpenFlight.",
            )
            print("ERROR: K-LD7 vertical requested but failed to connect. Exiting.")
            _cleanup_hardware_for_shutdown()
            sys.exit(1)

    if args.kld7_horizontal:
        startup_status.start("kld7_horizontal", "Connecting K-LD7 path radar")
        if init_kld7(
            port=args.kld7_horizontal_port,
            orientation="horizontal",
            angle_offset_deg=args.kld7_horizontal_offset,
            base_freq=2,
        ):
            offset_str = (
                f", offset: {args.kld7_horizontal_offset:+.1f}°"
                if args.kld7_horizontal_offset
                else ""
            )
            print(f"K-LD7 horizontal radar enabled (club path{offset_str})")
            startup_status.ready("kld7_horizontal", "K-LD7 path radar connected")
        else:
            startup_status.error(
                "kld7_horizontal",
                "K-LD7 path radar failed to connect",
                "Check the K-LD7 USB connection and power, then relaunch OpenFlight.",
            )
            print("ERROR: K-LD7 horizontal requested but failed to connect. Exiting.")
            _cleanup_hardware_for_shutdown()
            sys.exit(1)

    monitor_component = "monitor" if args.mock else "ops"
    monitor_label = "shot simulator" if args.mock else "OPS radar"
    startup_status.start(monitor_component, f"Starting {monitor_label}")
    try:
        start_monitor(
            port=args.port,
            mock=args.mock,
            trigger_type=args.trigger,
            debug=args.debug,
            trigger_kwargs=trigger_kwargs,
            sample_rate_ksps=args.sample_rate,
            swing_speed_mode=args.swing_speed,
            swing_speed_kwargs=swing_speed_kwargs,
            ops_baud=args.ops_baud,
            mock_enrichment_ms=args.mock_enrichment_ms,
        )
    except Exception:
        monitor_recovery = (
            "Relaunch OpenFlight and check the terminal log."
            if args.mock
            else "Check the OPS radar USB and power connections, then relaunch OpenFlight."
        )
        startup_status.error(
            monitor_component,
            f"{'Shot simulator' if args.mock else 'OPS radar'} failed to initialize",
            monitor_recovery,
        )
        _cleanup_hardware_for_shutdown()
        raise
    startup_status.ready(monitor_component, f"{monitor_label.capitalize()} ready")

    if battery_provider:
        startup_status.start("battery", "Starting power monitor")
        start_power_monitor(battery_provider)
        print(f"Battery monitoring: ENABLED ({battery_provider})")
        startup_status.ready("battery", "Power monitor ready")

    if not args.no_logging:  # with nothing recorded, the card does not fill
        start_storage_watch(Path.home())

    global air_meter  # pylint: disable=global-statement
    if not args.no_air_meter and sys.platform.startswith("linux"):
        from .air_meter import AirMeter, GoveeScanner  # pylint: disable=import-outside-toplevel

        air_meter = AirMeter()
        GoveeScanner(air_meter, address=args.air_meter_address).start()
        print("Air meter: listening for a Govee H5075 (temperature/humidity on each shot)")

    global ble_publisher  # pylint: disable=global-statement
    if args.ble:
        from .ble import BleShotPublisher  # pylint: disable=import-outside-toplevel

        ble_publisher = BleShotPublisher(
            command_handler=dispatch_phone_control_command,
            catch_up_provider=phone_catch_up,
            catch_up_events_provider=phone_deletion_catch_up,
        )
        ble_publisher.start()
        print("Bluetooth LE enabled (advertising as OpenFlight)")

    # Simulator connectors (off unless --sim). Started after the monitor exists
    # so inbound club updates can call monitor.set_club().
    global sim_connectors  # pylint: disable=global-statement
    if args.sim:
        startup_status.start("simulators", "Connecting golf simulators")
    sim_cfgs = load_sim_config() if args.sim else []
    sim_connectors = build_connectors(
        sim_cfgs, on_status=_sim_on_status, on_inbound=_sim_on_inbound
    )
    _share_club_with_sims(active_club)
    _share_player_with_sims()
    for connector in sim_connectors:
        connector.start()
        print(f"Simulator connector enabled: {connector.name} -> {connector.host}:{connector.port}")
    if args.sim and not sim_connectors:
        print("Simulator connectors enabled (--sim) but none are enabled in config/sim.json")
        startup_status.skip("simulators", "No simulator connections are configured")
    elif args.sim:
        startup_status.ready("simulators", "Simulator connections started")

    if args.mock:
        print("Running in MOCK mode - no radar required")
        print("Simulate shots via WebSocket or API")
    if args.swing_speed:
        print("Running in SWING SPEED mode - no ball impact trigger required")

    print(f"Server starting at http://{args.host}:{args.web_port}")
    print()
    startup_status.start("server", "Starting OpenFlight server")

    previous_sigterm = signal.signal(signal.SIGTERM, _shut_down_on_sigterm)
    try:
        # Note: Flask debug mode (reloader) is disabled to prevent duplicate processes
        # fighting over the serial port. OpenFlight --debug enables verbose logging only.
        socketio.run(
            app, host=args.host, port=args.web_port, debug=False, allow_unsafe_werkzeug=True
        )
    finally:
        _cleanup_hardware_for_shutdown()
        signal.signal(signal.SIGTERM, previous_sigterm)


if __name__ == "__main__":
    main()
