"""Shot history for the kiosk: /api/history, the Bag, usual numbers and /history.

This device's own session logs are the source, so the history is complete with
no network and never waits for one. Supabase (``cloud_shots``) is the backup: a
background read keeps a copy of it on this device, and shots that are only there
(a log lost with an old card) are added from that copy, each counted once.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import cloud_shots
from .cloud_shots import SESSIONS, SHOTS, CloudConfig, Outbox, is_simulated, session_row, shot_row
from .deleted_shots import shot_moment

logger = logging.getLogger(__name__)

SHOT_COLUMNS = (
    "id",
    "session_id",
    "shot_number",
    "shot_at",
    "club",
    "profile_name",
    "ball_speed_mph",
    "club_speed_mph",
    "smash_factor",
    "launch_v_deg",
    "launch_h_deg",
    "spin_rpm",
    "spin_axis_deg",
    "carry_yards",
    "face_angle_deg",
    "club_path_deg",
    "attack_angle_deg",
    "dynamic_loft_deg",
    "source",
    "launch_source",
    "ball_speed_source",
    "launch_angle_horizontal_source",
    "camera_aim_status",
    "profile_id",
    "roll_distance_ft",
    "status_reason",
    "missing",
    "doubtful",
)
# Kept inside the stored entry rather than in columns of their own. The kiosk
# needs them: an "unsure" speed, a direction nobody measured (stored as 0.0
# until 2026-12-19) and one read before the camera was aimed must not count
# towards a player's usual numbers, and a renamed player keeps theirs. The last
# three say why the shot is unsure and what it left out (``measure_reasons``).
DATA_COLUMNS = {
    "ball_speed_source": ("ball_speed_source",),
    "launch_angle_horizontal_source": ("launch_angle_horizontal_source",),
    "camera_aim_status": ("camera_launch", "aim_status"),
    "profile_id": ("profile_id",),
    "roll_distance_ft": ("roll_distance_ft",),
    "status_reason": ("status_reason",),
    "missing": ("missing",),
    "doubtful": ("doubtful",),
}
# The ones that are lists: Supabase must send them as JSON, not as text.
JSON_COLUMNS = ("missing", "doubtful")
SESSION_COLUMNS = ("id", "started_at", "info")
CLOUD_TIMEOUT_S = 10.0
CLOUD_PAGE = 1000  # Supabase's own default limit; a larger request is cut to it silently
CLOUD_REFRESH_S = 3600.0
CLOUD_RETRY_S = 300.0
CLOUD_COPY_PATH = cloud_shots.OUTBOX_PATH.with_name("supabase-copy.json")
LOCAL_DEVICE_ID = "00000000-0000-0000-0000-000000000000"


class CloudUnavailable(Exception):
    """Supabase did not answer in time (or is not linked)."""


def _get(config: CloudConfig, path: str, opener: Callable) -> list:
    request = urllib.request.Request(
        f"{config.url}/rest/v1/{path}",
        headers={"apikey": config.key, cloud_shots.TOKEN_HEADER: config.device_token},
    )
    try:
        with opener(request, timeout=CLOUD_TIMEOUT_S) as reply:
            return json.loads(reply.read())
    except (urllib.error.URLError, OSError, TimeoutError, ValueError) as error:
        raise CloudUnavailable(str(error)) from error


def _cloud_select() -> str:
    """The select list, reading DATA_COLUMNS out of the ``data`` JSON (escaped:
    ``->>`` for text, ``->`` for JSON_COLUMNS)."""

    def selected(column: str) -> str:
        path = DATA_COLUMNS.get(column)
        if path is None:
            return column
        *parents, key = path
        last = "-%3E" if column in JSON_COLUMNS else "-%3E%3E"
        return f"{column}:data" + "".join(f"-%3E{parent}" for parent in parents) + f"{last}{key}"

    return ",".join(selected(column) for column in SHOT_COLUMNS)


def _from_data(data: dict, path: tuple):
    value = data
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _get_all(config: CloudConfig, path: str, opener: Callable) -> list:
    """Every row of a query, page by page, each once."""
    rows: dict[str, dict] = {}
    offset = 0
    while True:
        page = _get(config, f"{path}&limit={CLOUD_PAGE}&offset={offset}", opener)
        new = [row for row in page if row["id"] not in rows]
        if not new:
            return list(rows.values())
        rows.update((row["id"], row) for row in new)
        offset += len(page)


def cloud_history(config: CloudConfig, *, opener: Callable = urllib.request.urlopen) -> dict:
    """Every stored shot and session for this device, oldest first."""
    # A shot uploaded between two pages goes in at the front, so none is skipped.
    shots = _get_all(
        config, f"{SHOTS}?select={_cloud_select()}&order=shot_at.desc.nullslast,id", opener
    )[::-1]
    sessions = _get_all(
        config, f"{SESSIONS}?select={','.join(SESSION_COLUMNS)}&order=started_at.asc,id", opener
    )
    return {"shots": shots, "sessions": sessions}


def _columns(row: dict, columns: tuple) -> dict:
    return {key: row.get(key) for key in columns}


def _shot_columns(row: dict) -> dict:
    """An upload row (``shot_row``) as the page's flat shot."""
    data = row.get("data") or {}
    return _columns(
        {**row, **{key: _from_data(data, path) for key, path in DATA_COLUMNS.items()}}, SHOT_COLUMNS
    )


# One entry per log: the kiosk asks often and only today's log still changes.
_logs_lock = threading.Lock()
_logs: dict[Path, tuple[tuple[int, int], dict]] = {}


def _read_session_log(log: Path) -> dict:
    """One log's measured shots, and its session when it has any."""
    shots = []
    session = session_row({"session_id": log.stem}, LOCAL_DEVICE_ID)
    for entry in cloud_shots.read_log(log):
        if entry.get("type") == "session_start":
            session = session_row(entry, LOCAL_DEVICE_ID)
        elif entry.get("type") == "shot_detected" and not is_simulated(entry):
            shots.append(_shot_columns(shot_row(entry, session["id"], LOCAL_DEVICE_ID)))
    return {"shots": shots, "sessions": [_columns(session, SESSION_COLUMNS)] if shots else []}


def device_history(log_dir: Path) -> dict:
    """The same shape from this device's session logs (measured shots only)."""
    shots, sessions = [], []
    for log in sorted(Path(log_dir).glob("session_*.jsonl")):
        try:
            stat = log.stat()
            version = (stat.st_mtime_ns, stat.st_size)
            with _logs_lock:
                known = _logs.get(log)
            if known is None or known[0] != version:
                known = (version, _read_session_log(log))
                with _logs_lock:
                    _logs[log] = known
        except OSError as error:
            logger.warning("[HISTORY] could not read %s: %s", log.name, error)
            continue
        shots.extend(known[1]["shots"])
        sessions.extend(known[1]["sessions"])
    return {"shots": shots, "sessions": sessions}


class CloudCopy:
    """What Supabase had when it last answered, kept on this device."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path is not None else CLOUD_COPY_PATH
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._next_try = 0.0

    def read(self, device_id: str) -> dict:
        """The saved shots and sessions; none when nothing was saved for this device."""
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if saved["device_id"] == device_id:
                # A copy saved by an older version lacks the columns added since.
                shots = [_columns(shot, SHOT_COLUMNS) for shot in saved["shots"]]
                return {"shots": shots, "sessions": list(saved["sessions"])}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            logger.warning("[HISTORY] could not read the copy of Supabase: %s", error)
        return {"shots": [], "sessions": []}

    def refresh(self, config: CloudConfig, *, opener: Callable = urllib.request.urlopen) -> None:
        """Read Supabase and save it. Raises CloudUnavailable or OSError."""
        fetched = cloud_history(config, opener=opener)
        # A token Supabase no longer knows gets an empty list, not an error.
        if not fetched["shots"] and self.read(config.device_id)["shots"]:
            logger.warning("[HISTORY] Supabase returned no shots, keeping the saved copy")
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump({"device_id": config.device_id, **fetched}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.path)

    def refresh_soon(
        self,
        config: CloudConfig,
        *,
        opener: Callable = urllib.request.urlopen,
        clock: Callable[[], float] = time.monotonic,
    ) -> threading.Thread | None:
        """Refresh in the background when it is due, so nobody waits for the network."""

        def run() -> None:
            wait = CLOUD_REFRESH_S
            try:
                self.refresh(config, opener=opener)
            except (CloudUnavailable, OSError) as error:
                wait = CLOUD_RETRY_S
                logger.info("[HISTORY] Supabase was not read, using what is here: %s", error)
            except Exception:  # pylint: disable=broad-exception-caught
                logger.warning("[HISTORY] Supabase sent something unexpected", exc_info=True)
            finally:
                with self._lock:
                    self._next_try = clock() + wait
                    self._thread = None

        with self._lock:
            if self._thread is not None or clock() < self._next_try:
                return None
            self._thread = threading.Thread(target=run, name="cloud-copy", daemon=True)
            self._thread.start()
            return self._thread


def _same_swing(shot: dict) -> tuple | None:
    """What two copies of one swing share when their ids differ."""
    moment, speed = shot_moment(shot.get("shot_at")), shot.get("ball_speed_mph")
    if moment is None or speed is None:
        return None
    return moment.replace(microsecond=0), shot.get("shot_number"), round(speed, 1)


def _add_missing(history: dict, extra: dict) -> int:
    """Add the shots and sessions ``history`` lacks; return how many shots that was."""
    ids = {shot["id"] for shot in history["shots"]}
    swings = {_same_swing(shot) for shot in history["shots"]} - {None}
    added = 0
    for shot in extra["shots"]:
        swing = _same_swing(shot)
        if shot["id"] in ids or swing in swings or shot.get("source") == "simulated":
            continue
        history["shots"].append(shot)
        ids.add(shot["id"])
        if swing is not None:
            swings.add(swing)
        added += 1
    sessions = {session["id"] for session in history["sessions"]}
    history["sessions"].extend(s for s in extra["sessions"] if s["id"] not in sessions)
    if added:
        oldest = datetime.min.replace(tzinfo=timezone.utc)
        history["shots"].sort(key=lambda shot: shot_moment(shot.get("shot_at")) or oldest)
    return added


def load_history(
    log_dir: Path,
    *,
    config: CloudConfig | None = None,
    outbox: Outbox | None = None,
    copy: CloudCopy | None = None,
) -> dict:
    """What /api/history returns: every measured shot, from this device first.

    ``restored`` counts the shots only Supabase still had, ``pending`` those
    waiting to upload.
    """
    history = device_history(log_dir)
    waiting = outbox.pending() if outbox is not None else []
    queued = {
        "shots": [_shot_columns(item["row"]) for item in waiting if item["table"] == SHOTS],
        "sessions": [
            _columns(item["row"], SESSION_COLUMNS) for item in waiting if item["table"] == SESSIONS
        ],
    }
    _add_missing(history, queued)
    restored = 0
    if config is not None and copy is not None:
        restored = _add_missing(history, copy.read(config.device_id))
        copy.refresh_soon(config)
    return {
        **history,
        "source": "device",
        "pending": len(queued["shots"]),
        "restored": restored,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
