"""Every real shot into the player's own Supabase project, offline first.

The kiosk's session log (``session_logger``) hands each ``session_start`` and
``shot_detected`` entry to :class:`CloudShots`, which turns them into rows of
``golf_sessions`` and ``golf_shots`` (supabase/migrations in this repo) and
sends them from a background thread. Rows go to an outbox file before
anything is sent and leave it only once Supabase has them, so shots hit with
no network (travel, a Wi-Fi drop) arrive later. A row's id is derived from
its session and shot, so a row sent twice, or a log replayed by ``backfill``,
is stored once.

Config, ``~/.config/openflight/supabase.json`` (mode 0600, written by ``link``)::

    {"url": "https://<ref>.supabase.co", "key": "<publishable key>",
     "device_id": "<golf_devices.id>", "device_token": "<secret>"}

The publishable key may be public; the device token is this Pi's write
credential (the database stores only its SHA-256) and is never logged or
printed. Simulated (``--mock``) shots are not sent.

CLI::

    python -m openflight.cloud_shots link --url URL --key KEY --name garage-pi
    python -m openflight.cloud_shots check
    python -m openflight.cloud_shots backfill ~/openflight_sessions/session_*.jsonl
    python -m openflight.cloud_shots status
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

logger = logging.getLogger(__name__)

CONFIG_PATH = Path.home() / ".config" / "openflight" / "supabase.json"
OUTBOX_PATH = Path.home() / ".local" / "share" / "openflight" / "supabase-outbox.jsonl"
REJECTED_PATH = OUTBOX_PATH.with_name("supabase-rejected.jsonl")
# Fixed, so ids stay the same across restarts, machines and backfills.
NAMESPACE = uuid.UUID("6f1c2b0e-9d41-4f7a-8a43-2f5d1c7e9b10")
TOKEN_HEADER = "x-openflight-device-token"
SESSIONS, SHOTS = "golf_sessions", "golf_shots"
BATCH = 200
TIMEOUT_S = 10.0
RETRY_S = 5.0
MAX_RETRY_S = 300.0
# Large per-shot diagnostics stay on the Pi; the row keeps everything else.
HEAVY_KEYS = ("readings", "spin_candidates")
SESSION_INFO_KEYS = ("session_id", "mode", "app_version", "trigger_type", "radar_port")


@dataclass(frozen=True)
class CloudConfig:
    url: str
    key: str
    device_id: str
    device_token: str

    @classmethod
    def load(cls, path: Path | None = None) -> "CloudConfig | None":
        """The saved config, or None when there is none (uploads off)."""
        path = Path(path) if path is not None else CONFIG_PATH
        try:
            raw = json.loads(path.read_text())
        except FileNotFoundError:
            return None
        if raw.get("enabled") is False:
            return None
        config = cls(
            url=str(raw["url"]).rstrip("/"),
            key=str(raw["key"]),
            device_id=str(uuid.UUID(str(raw["device_id"]))),
            device_token=str(raw["device_token"]),
        )
        if len(config.device_token) < 32:
            raise ValueError(f"{path}: device_token is too short")
        if config.key.startswith("sb_secret_"):
            raise ValueError(f"{path}: use the publishable key, never a secret key")
        return config

    def save(self, path: Path | None = None) -> None:
        path = Path(path) if path is not None else CONFIG_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump(self.__dict__, handle, indent=1)
        os.chmod(path, 0o600)


def token_sha256(token: str) -> str:
    """What the database stores for a device token (golf_request_device())."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# --- log entries to rows ----------------------------------------------------


def _number(value):
    """A finite float, or None (JSON has no NaN; the database checks ranges)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _clean(value):
    """The entry as strict JSON: NaN and infinity become null."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value


def _when(text: str | None) -> str | None:
    """An ISO time with its offset; the Pi logs local time without one."""
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.astimezone()  # the Pi's own zone
    return moment.isoformat()


def is_simulated(entry: dict) -> bool:
    """A --mock shot (the kiosk's test button), not a swing."""
    return "mock" in (entry.get("angle_source"), entry.get("launch_angle_vertical_source"))


def session_uuid(entry: dict) -> str:
    """The session's row id: its own uuid, or one derived from its name."""
    given = entry.get("session_uuid")
    if given:
        return str(uuid.UUID(str(given)))
    return str(uuid.uuid5(NAMESPACE, f"session:{entry.get('session_id') or entry.get('ts')}"))


def session_row(entry: dict, device_id: str) -> dict:
    return {
        "id": session_uuid(entry),
        "device_id": device_id,
        "started_at": _when(entry.get("start_time") or entry.get("ts")),
        "info": _clean({key: entry.get(key) for key in SESSION_INFO_KEYS if key in entry}),
    }


def shot_row(entry: dict, session_id: str, device_id: str) -> dict:
    shot_at = entry.get("timestamp") or entry.get("ts")
    # A shot re-dated after a clock jump keeps the id it was first sent with.
    first_at = entry.get("timestamp_uncorrected") or entry.get("ts_uncorrected") or shot_at
    number = entry.get("shot_number")
    carry = _number(entry.get("carry_spin_adjusted"))
    if carry is None:
        carry = _number(entry.get("estimated_carry_yards"))
    data = {key: value for key, value in entry.items() if key not in HEAVY_KEYS}
    return {
        "id": str(uuid.uuid5(NAMESPACE, f"shot:{session_id}:{number}:{first_at}")),
        "session_id": session_id,
        "device_id": device_id,
        "shot_number": number if isinstance(number, int) and not isinstance(number, bool) else None,
        "shot_at": _when(shot_at),
        "club": entry.get("club"),
        "profile_name": entry.get("profile_name"),
        "ball_speed_mph": _number(entry.get("ball_speed_mph")),
        "club_speed_mph": _number(entry.get("club_speed_mph")),
        "smash_factor": _number(entry.get("smash_factor")),
        "launch_v_deg": _number(entry.get("launch_angle_vertical")),
        "launch_h_deg": _number(entry.get("launch_angle_horizontal")),
        "spin_rpm": _number(entry.get("spin_rpm")),
        "spin_axis_deg": _number(entry.get("spin_axis_deg")),
        "carry_yards": carry,
        "face_angle_deg": _number(entry.get("face_angle_deg")),
        "club_path_deg": _number(entry.get("club_path_deg")),
        "attack_angle_deg": _number(entry.get("club_angle_deg")),
        "dynamic_loft_deg": _number(entry.get("dynamic_loft_deg")),
        "source": "simulated" if is_simulated(entry) else "measured",
        "launch_source": entry.get("angle_source") or entry.get("launch_angle_vertical_source"),
        "data": _clean(data),
    }


# --- sending ----------------------------------------------------------------


class Refused(Exception):
    """Supabase turned the rows down; sending them again cannot help."""


class Unavailable(Exception):
    """No network, a timeout, a server error or a bad credential: try later."""


def post_rows(
    config: CloudConfig,
    table: str,
    rows: list[dict],
    *,
    opener: Callable = urllib.request.urlopen,
    merge: bool = False,
) -> None:
    """Insert rows, ignoring ones already there (ids are stable).

    ``merge`` overwrites rows already there instead: re-dated rows after a clock jump.
    """
    request = urllib.request.Request(
        f"{config.url}/rest/v1/{table}?on_conflict=id",
        data=json.dumps(rows, allow_nan=False).encode("utf-8"),
        headers={
            "apikey": config.key,
            TOKEN_HEADER: config.device_token,
            "Content-Type": "application/json",
            "Prefer": (
                "resolution=merge-duplicates,return=minimal"
                if merge
                else "resolution=ignore-duplicates,return=minimal"
            ),
        },
        method="POST",
    )
    try:
        with opener(request, timeout=TIMEOUT_S) as reply:
            reply.read()
    except urllib.error.HTTPError as error:
        detail = error.read()[:300].decode("utf-8", "replace")
        # 400/409/422: the rows break a rule. 401/403 (bad key or token), 404 (no
        # table yet), 408/429 and 5xx may pass later.
        if error.code in (400, 409, 422):
            raise Refused(f"{table}: HTTP {error.code} {detail}") from error
        raise Unavailable(f"{table}: HTTP {error.code} {detail}") from error
    except (urllib.error.URLError, OSError, TimeoutError) as error:
        raise Unavailable(f"{table}: {error}") from error


class Outbox:
    """Rows waiting to be sent, one JSON line each, safe across restarts."""

    def __init__(self, path: Path | None = None, rejected_path: Path | None = None):
        self.path = Path(path) if path is not None else OUTBOX_PATH
        self.rejected_path = (
            Path(rejected_path)
            if rejected_path
            else self.path.with_name(
                self.path.stem.replace("outbox", "rejected") + self.path.suffix
            )
        )
        self._lock = threading.Lock()

    def add(self, table: str, row: dict) -> None:
        line = json.dumps({"table": table, "row": row}, allow_nan=False) + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())

    def revise(self, table: str, row: dict) -> None:
        """A corrected row: replaces a waiting one with its id, else waits as an update."""
        with self._lock:
            items = self._read()
            for item in items:
                if item["table"] == table and item["row"]["id"] == row["id"]:
                    item["row"] = row
                    break
            else:
                items.append({"table": table, "row": row, "upsert": True})
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as handle:
                handle.write("".join(json.dumps(item, allow_nan=False) + "\n" for item in items))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)

    def pending(self) -> list[dict]:
        with self._lock:
            return self._read()

    def _read(self) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        items = []
        for line in lines:
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue  # a line cut short by a power cut
            if isinstance(item, dict) and item.get("table") in (SESSIONS, SHOTS):
                items.append(item)
        return items

    def remove(self, sent: Iterable[dict], rejected: Iterable[dict] = ()) -> None:
        """Drop rows Supabase took (or refused, which go to the rejected file)."""
        done = {(item["table"], item["row"]["id"]): item["row"] for item in sent}
        refused = list(rejected)
        done.update({(item["table"], item["row"]["id"]): item["row"] for item in refused})
        with self._lock:
            keep = []
            for item in self._read():
                key = (item["table"], item["row"]["id"])
                if key not in done:
                    keep.append(item)
                elif item["row"] != done[key]:
                    # Re-dated (revise) while the old version was on its way: send it as an update.
                    keep.append({**item, "upsert": True})
            if refused:
                with self.rejected_path.open("a", encoding="utf-8") as handle:
                    for item in refused:
                        handle.write(json.dumps(item) + "\n")
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text("".join(json.dumps(item) + "\n" for item in keep), encoding="utf-8")
            os.replace(tmp, self.path)


class CloudShots(threading.Thread):
    """Queues the session log's shots and sends them in the background."""

    def __init__(
        self,
        config: CloudConfig,
        outbox: Outbox | None = None,
        *,
        include_simulated: bool = False,
        post: Callable[..., None] | None = None,
        retry_s: float = RETRY_S,
        max_retry_s: float = MAX_RETRY_S,
    ):
        super().__init__(name="cloud-shots", daemon=True)
        self.config = config
        self.outbox = outbox or Outbox()
        self.include_simulated = include_simulated
        # Looked up when sending, so the module's sender can be swapped in tests.
        self.post = (
            post if post is not None else (lambda *args, **kwargs: post_rows(*args, **kwargs))
        )
        self.retry_s = retry_s
        self.max_retry_s = max_retry_s
        self.stop_event = threading.Event()
        self._wake = threading.Event()
        self._session_id: str | None = None
        # A session is sent with its first measured shot, so kiosk restarts
        # and demo sessions leave no empty sessions behind.
        self._session_row: dict | None = None
        self._session_sent = False
        self.last_error: str | None = None
        self.sent = 0

    # The session logger calls this for every entry it writes.
    def observe(self, entry: dict) -> None:
        try:
            self._observe(entry)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.warning("[CLOUD] Could not queue a %s entry", entry.get("type"), exc_info=True)

    def _observe(self, entry: dict) -> None:
        kind = entry.get("type")
        if kind == "session_start":
            self.begin_session(entry)
            return
        if kind == "clock_jump":
            self.restamp(entry.get("corrected") or [])
            return
        if kind != "shot_detected" or (is_simulated(entry) and not self.include_simulated):
            return
        if self._session_row is None:
            # A shot with no session_start seen (a log cut short): give it one.
            self.begin_session({"ts": entry.get("ts"), "session_id": f"orphan-{entry.get('ts')}"})
        if not self._session_sent:
            self.outbox.add(SESSIONS, self._session_row)
            self._session_sent = True
        self.outbox.add(SHOTS, shot_row(entry, self._session_id, self.config.device_id))
        self._wake.set()

    def begin_session(self, entry: dict) -> None:
        """Shots from here on belong to this session."""
        self._session_row = session_row(entry, self.config.device_id)
        self._session_id = self._session_row["id"]
        self._session_sent = False

    def restamp(self, corrected: list[dict]) -> None:
        """Rows for entries the session log re-dated after a clock jump."""
        for entry in corrected:
            kind = entry.get("type")
            if kind == "session_start":
                row = session_row(entry, self.config.device_id)
                if row["id"] != self._session_id:
                    continue
                self._session_row = row
                if self._session_sent:
                    self.outbox.revise(SESSIONS, row)
            elif kind == "shot_detected" and self._session_id is not None:
                if is_simulated(entry) and not self.include_simulated:
                    continue
                self.outbox.revise(SHOTS, shot_row(entry, self._session_id, self.config.device_id))
        self._wake.set()

    def flush(self) -> int:
        """Send what is waiting; return how many rows are still waiting."""
        pending = self.outbox.pending()
        # Sessions first: a shot's session must exist before the shot.
        for table in (SESSIONS, SHOTS):
            for merge in (False, True):
                items = [
                    item
                    for item in pending
                    if item["table"] == table and bool(item.get("upsert")) == merge
                ]
                for start in range(0, len(items), BATCH):
                    batch = items[start : start + BATCH]
                    self._send(table, batch, merge)
        self.last_error = None
        return len(self.outbox.pending())

    def _post(self, table: str, rows: list[dict], merge: bool) -> None:
        if merge:
            self.post(self.config, table, rows, merge=True)
        else:
            self.post(self.config, table, rows)

    def _send(self, table: str, batch: list[dict], merge: bool) -> None:
        try:
            self._post(table, [item["row"] for item in batch], merge)
        except Refused as error:
            self._split(table, batch, error)
            return
        self.outbox.remove(batch)
        self.sent += len(batch)

    def _split(self, table: str, batch: list[dict], error: Refused) -> None:
        """Find the refused rows one by one, so one bad row never blocks the rest."""
        if len(batch) == 1:
            logger.warning("[CLOUD] Supabase refused a row (kept in the rejected file): %s", error)
            self.outbox.remove([], rejected=batch)
            return
        for item in batch:
            try:
                self._post(table, [item["row"]], bool(item.get("upsert")))
            except Refused as single:
                self._split(table, [item], single)
                continue
            self.outbox.remove([item])
            self.sent += 1

    def run(self) -> None:
        delay = self.retry_s
        while not self.stop_event.is_set():
            # Cleared before sending, so a shot queued meanwhile is not missed.
            self._wake.clear()
            try:
                self.flush()
                delay = self.retry_s
                self._wake.wait()
            except Unavailable as error:
                if self.last_error != str(error):
                    logger.info(
                        "[CLOUD] Shots wait on the device until Supabase answers: %s", error
                    )
                self.last_error = str(error)
                self._wake.wait(delay)
                delay = min(delay * 2, self.max_retry_s)

    def stop(self) -> None:
        self.stop_event.set()
        self._wake.set()


def start_from_config(path: Path | None = None) -> CloudShots | None:
    """The running uploader, or None when no Supabase is linked."""
    try:
        config = CloudConfig.load(path)
    except (KeyError, ValueError, json.JSONDecodeError) as error:
        logger.warning(
            "[CLOUD] %s is not usable, shots stay on the device: %s", path or CONFIG_PATH, error
        )
        return None
    if config is None:
        return None
    uploader = CloudShots(config)
    uploader.start()
    logger.info("[CLOUD] Sending shots to %s as device %s", config.url, config.device_id)
    return uploader


# --- command line -------------------------------------------------------------


def read_log(path: Path) -> Iterable[dict]:
    with Path(path).open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if '"session_start"' not in line and '"shot_detected"' not in line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m openflight.cloud_shots")
    sub = parser.add_subparsers(dest="command", required=True)
    link = sub.add_parser("link", help="Make this device's token and save the config")
    link.add_argument("--url", required=True)
    link.add_argument("--key", required=True, help="The project's publishable key")
    link.add_argument("--name", default="openflight")
    sub.add_parser("check", help="Ask Supabase whether this device's token works")
    backfill = sub.add_parser("backfill", help="Queue and send shots from session logs")
    backfill.add_argument("logs", nargs="+", type=Path)
    sub.add_parser("status", help="Rows waiting in the outbox")
    args = parser.parse_args(argv)

    if args.command == "link":
        existing = CloudConfig.load()
        if existing is not None:
            print(
                f"Already linked as device {existing.device_id}; delete {CONFIG_PATH} first to relink."
            )
            return 1
        token = secrets.token_urlsafe(32)
        config = CloudConfig(
            url=args.url.rstrip("/"), key=args.key, device_id=str(uuid.uuid4()), device_token=token
        )
        config.save()
        # The token stays in the file; only its hash is printed, for golf_devices.
        print(
            json.dumps(
                {
                    "device_id": config.device_id,
                    "name": args.name,
                    "token_sha256": token_sha256(token),
                }
            )
        )
        return 0

    config = CloudConfig.load()
    if config is None:
        print(f"No Supabase linked ({CONFIG_PATH} missing).")
        return 1
    if args.command == "check":
        request = urllib.request.Request(
            f"{config.url}/rest/v1/{SHOTS}?select=id&limit=1",
            headers={
                "apikey": config.key,
                TOKEN_HEADER: config.device_token,
                "Prefer": "count=exact",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as reply:
                count = reply.headers.get("Content-Range", "?")
        except urllib.error.HTTPError as error:
            print(
                f"Supabase answered HTTP {error.code}: {error.read()[:200].decode('utf-8', 'replace')}"
            )
            return 1
        except (urllib.error.URLError, OSError) as error:
            print(f"Supabase not reachable: {error}")
            return 1
        print(f"Linked as device {config.device_id}; shots stored: {count.split('/')[-1]}")
        return 0
    if args.command == "status":
        pending = Outbox().pending()
        print(f"{len(pending)} row(s) waiting in {OUTBOX_PATH}")
        return 0
    if args.command == "backfill":
        uploader = CloudShots(config)
        queued = 0
        for log in args.logs:
            uploader.begin_session({"session_id": Path(log).stem})  # a log with no session_start
            for entry in read_log(log):
                if entry.get("type") == "shot_detected" and is_simulated(entry):
                    continue
                uploader.observe(entry)
                queued += entry.get("type") == "shot_detected"
        print(f"Queued {queued} measured shot(s) from {len(args.logs)} log(s); sending...")
        started = time.monotonic()
        try:
            left = uploader.flush()
        except Unavailable as error:
            print(f"Supabase not reachable ({error}); the rows wait in {OUTBOX_PATH}.")
            return 1
        print(
            f"Sent {uploader.sent} row(s) in {time.monotonic() - started:.1f} s; {left} still waiting."
        )
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
