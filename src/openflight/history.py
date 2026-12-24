"""Shot history for the kiosk's /history page.

The page shows every measured shot. They come from the player's Supabase
(``cloud_shots``) when it answers, with any shots still waiting in the outbox
added, so the newest swing is there before it has uploaded. With no network
(travel, a Wi-Fi drop) or no Supabase linked, they come from this device's own
session logs instead. Either way the page gets the same shape.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import cloud_shots
from .cloud_shots import SESSIONS, SHOTS, CloudConfig, Outbox, is_simulated, session_row, shot_row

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
)
# Kept in the shot row's ``data`` JSON, not columns of their own: why the shot is
# unsure or estimated (``status_reason``, text or null) and what was left out
# (``missing``, a list of {"field", "code", "text"}; ``measure_reasons``).
# ``missing`` is JSON, so the select takes it with ``->``, not ``->>``.
DATA_COLUMNS = ("status_reason", "missing")
DATA_SELECT = ("status_reason:data->>status_reason", "missing:data->missing")
SESSION_COLUMNS = ("id", "started_at", "info")
CLOUD_TIMEOUT_S = 4.0
CLOUD_CACHE_S = 10.0
MAX_SHOTS = 5000
LOCAL_DEVICE_ID = "00000000-0000-0000-0000-000000000000"

_cache_lock = threading.Lock()
_cache: dict = {"at": 0.0, "data": None}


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


def cloud_history(config: CloudConfig, *, opener: Callable = urllib.request.urlopen) -> dict:
    """Every stored shot and session for this device, oldest first."""
    shots = _get(
        config,
        f"{SHOTS}?select={','.join(SHOT_COLUMNS + DATA_SELECT)}"
        f"&order=shot_at.asc&limit={MAX_SHOTS}",
        opener,
    )
    sessions = _get(
        config, f"{SESSIONS}?select={','.join(SESSION_COLUMNS)}&order=started_at.asc", opener
    )
    return {"shots": [_cloud_shot(shot) for shot in shots], "sessions": sessions}


def _cloud_shot(row: dict) -> dict:
    """A shot as Supabase sent it, with the data fields always present."""
    out = dict(row)
    for key in DATA_COLUMNS:
        out.setdefault(key, None)
    return out


def _shot(row: dict) -> dict:
    """A ``cloud_shots.shot_row`` as /api/history shows it: its columns and the
    data fields, the same shape Supabase gives."""
    data = row.get("data") or {}
    out = _columns(row, SHOT_COLUMNS)
    for key in DATA_COLUMNS:
        out[key] = data.get(key)
    return out


def _columns(row: dict, columns: tuple) -> dict:
    return {key: row.get(key) for key in columns}


def device_history(log_dir: Path) -> dict:
    """The same shape from this device's session logs (measured shots only)."""
    shots, sessions = [], []
    for log in sorted(Path(log_dir).glob("session_*.jsonl")):
        session = session_row({"session_id": log.stem}, LOCAL_DEVICE_ID)
        found = False
        for entry in cloud_shots.read_log(log):
            if entry.get("type") == "session_start":
                session = session_row(entry, LOCAL_DEVICE_ID)
            elif entry.get("type") == "shot_detected" and not is_simulated(entry):
                shots.append(_shot(shot_row(entry, session["id"], LOCAL_DEVICE_ID)))
                found = True
        if found:
            sessions.append(_columns(session, SESSION_COLUMNS))
    return {"shots": shots[-MAX_SHOTS:], "sessions": sessions}


def _add_pending(history: dict, outbox: Outbox) -> int:
    """Add shots still waiting to upload; return how many are waiting."""
    have_shots = {shot["id"] for shot in history["shots"]}
    have_sessions = {session["id"] for session in history["sessions"]}
    pending = 0
    for item in outbox.pending():
        row = item["row"]
        if item["table"] == SHOTS:
            pending += 1
            if row["id"] not in have_shots:
                history["shots"].append(_shot(row))
                have_shots.add(row["id"])
        elif row["id"] not in have_sessions:
            history["sessions"].append(_columns(row, SESSION_COLUMNS))
            have_sessions.add(row["id"])
    if pending:
        history["shots"].sort(key=lambda shot: shot.get("shot_at") or "")
    return pending


def load_history(
    log_dir: Path,
    *,
    config: CloudConfig | None = None,
    outbox: Outbox | None = None,
    opener: Callable = urllib.request.urlopen,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """What /api/history returns: shots, sessions, where they came from."""
    source = "device"
    history = None
    if config is not None:
        with _cache_lock:
            fresh = _cache["data"] is not None and clock() - _cache["at"] < CLOUD_CACHE_S
            cached = _cache["data"] if fresh else None
        if cached is not None:
            history = {"shots": list(cached["shots"]), "sessions": list(cached["sessions"])}
            source = "cloud"
        else:
            try:
                fetched = cloud_history(config, opener=opener)
            except CloudUnavailable as error:
                logger.info(
                    "[HISTORY] Supabase not reachable, showing this device's logs: %s", error
                )
            else:
                with _cache_lock:
                    _cache["data"], _cache["at"] = fetched, clock()
                history = {"shots": list(fetched["shots"]), "sessions": list(fetched["sessions"])}
                source = "cloud"
    pending = 0
    if history is None:
        history = device_history(log_dir)
        if outbox is not None:
            pending = sum(1 for item in outbox.pending() if item["table"] == SHOTS)
    elif outbox is not None:
        pending = _add_pending(history, outbox)
    history["source"] = source
    history["pending"] = pending
    history["generated_at"] = datetime.now(timezone.utc).isoformat()
    return history


def clear_cache() -> None:
    """Forget the cached cloud answer (tests)."""
    with _cache_lock:
        _cache["data"], _cache["at"] = None, 0.0
