"""The right time for a Pi with no RTC battery, from the Mac or any browser.

A Pi 5 without its RTC cell boots with the time systemd-timesyncd last saved
(``/var/lib/systemd/timesync/clock``), which after a power-off can be days
old. On home Wi-Fi NTP fixes it within seconds; on the Pi's own hotspot there
is no internet, so the kiosk and recorder would name their sessions with the
stale date. This module:

* takes the time from a client (the Mac's watcher, or the kiosk page in any
  phone or laptop browser sends ``Date.now()`` when it connects) and sets the
  system clock when the Pi has no NTP sync and is more than 2 minutes off
  (:func:`decide_client_time`, :class:`ClockService`). A client's time is
  untrusted: it must not be earlier than a moment the Pi is known to have
  passed (:func:`floor_time`), nor implausibly far after it, and it is never
  applied while a swing is being captured or processed (it waits for idle).
* notices any jump of the wall clock against the monotonic clock, whoever
  made it (a client, the Mac over ssh, NTP) (:class:`ClockGuard`), so the
  session that was named before the jump can be re-dated
  (``SessionLogger.restamp``) and the screen can say "Clock set from <device>".

The system clock is set through ``sudo -n /usr/local/sbin/openflight-set-clock``
(see ``scripts/clock/``), a root-owned wrapper that only takes an epoch and
refuses when NTP is synced or the time is before the saved clock. It also
refuses, with exit ``EXIT_BUSY`` (75), while a swing is being measured or
within ``IDLE_AFTER_S`` of one, whoever calls it (the kiosk, or the Mac's ssh
fallback): the kiosk keeps ``BUSY_FILE`` saying until when (boot id and
uptime), so a clock step never lands mid-swing, where the shot's stamps
(and the club it is filed under) would straddle the jump.

CLI (for files written before this existed; prints what it would do unless
``--write``)::

    python -m openflight.clock_sync restamp-log LOG --offset S [--before ISO] [--write]
    python -m openflight.clock_sync restamp-recorder DIR --offset S [--before ISO] [--write]
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

logger = logging.getLogger(__name__)

MIN_OFFSET_S = 120.0  # closer than this is left alone
JUMP_THRESHOLD_S = 5.0  # wall minus monotonic moving by more than this is a jump
POLL_S = 1.0
IDLE_AFTER_S = 15.0  # no swing activity for this long counts as idle
# An untrusted client may move the clock at most this far past the floor. A Pi
# left unplugged longer than this needs NTP or the Mac's ssh fallback.
MAX_AHEAD_OF_FLOOR_S = 120 * 86400.0
# After one client correction in a boot, another only counts if it is this far off,
# so two devices with different (both plausible) clocks cannot flap the time.
RECORRECT_MIN_OFFSET_S = 3600.0
# Client corrections per boot (the first, and one gross re-correction). More
# would let two devices whose clocks differ by hours flip the time (and
# re-date and rename the session) on every reconnect.
MAX_CLIENT_CORRECTIONS = 2
NOTICE_KEEP_S = 60.0  # a client connecting this soon after a jump still hears about it
SET_CLOCK = "/usr/local/sbin/openflight-set-clock"
TIMESYNC_CLOCK = Path("/var/lib/systemd/timesync/clock")
TIMESYNC_SYNCED = Path("/run/systemd/timesync/synchronized")
SOURCE_HINT = Path.home() / ".local" / "state" / "openflight" / "clock-source.json"
# "BOOT_ID UPTIME_S": no clock step before that uptime this boot (the wrapper reads it)
BUSY_FILE = Path.home() / ".local" / "state" / "openflight" / "clock-busy"
EXIT_BUSY = 75  # EX_TEMPFAIL: the wrapper's "a swing is being measured, try again"
MONO_AT_MAX_AGE_S = 30.0  # a swing is written up within this long of its trigger
BACKUP_SUFFIX = ".before-clock-fix"
# ISO text fields and epoch-number fields of a log entry that carry a wall time.
TEXT_TIME_KEYS = ("ts", "timestamp", "start_time", "end_time")
EPOCH_TIME_KEYS = ("impact_timestamp", "impact_timestamp_kld7", "trigger_timestamp")


# --- deciding -----------------------------------------------------------------


@dataclass(frozen=True)
class Decision:
    action: str  # "apply", "defer", "ignore" or "reject"
    reason: str
    offset_s: Optional[float] = None

    def to_dict(self) -> dict:
        out = {"action": self.action, "reason": self.reason}
        if self.offset_s is not None:
            out["offset_s"] = round(self.offset_s, 3)
        return out


def decide_client_time(
    client_epoch_s,
    *,
    now_s: float,
    ntp_synced: bool,
    floor_s: float,
    busy: bool,
    corrected_already: bool = False,
    min_offset_s: float = MIN_OFFSET_S,
    max_ahead_s: float = MAX_AHEAD_OF_FLOOR_S,
    ahead_from_s: Optional[float] = None,
) -> Decision:
    """Whether to set the Pi's clock to a client's time, now, later or never."""
    if (
        isinstance(client_epoch_s, bool)
        or not isinstance(client_epoch_s, (int, float))
        or not math.isfinite(client_epoch_s)
        or client_epoch_s <= 0
    ):
        return Decision("reject", "not a time")
    if ntp_synced:
        return Decision("ignore", "the Pi has internet time")
    offset = float(client_epoch_s) - now_s
    if abs(offset) <= min_offset_s:
        return Decision("ignore", "the Pi's clock is close enough", offset)
    if corrected_already and abs(offset) <= RECORRECT_MIN_OFFSET_S:
        return Decision("ignore", "the clock was already set this boot", offset)
    if client_epoch_s < floor_s:
        return Decision("reject", "earlier than a time the Pi has already seen", offset)
    # Far-ahead is measured from the later of the floor and the Pi's own clock
    # (restored from the saved clock at boot), so a missing floor file cannot
    # turn every time down.
    # ``ahead_from_s``: the Pi's own clock before any client moved it this
    # boot, so a client's time never widens the bound for the next one
    if client_epoch_s > max(floor_s, now_s if ahead_from_s is None else ahead_from_s) + max_ahead_s:
        return Decision("reject", "too far after the Pi's last known time", offset)
    if busy:
        return Decision("defer", "waiting until no swing is being measured", offset)
    return Decision("apply", "the Pi's clock is off", offset)


def floor_time(
    paths: Iterable[Path], *, clock_file: Path = TIMESYNC_CLOCK, now_s: Optional[float] = None
) -> float:
    """The latest moment the Pi is known to have reached: saved clock and newest files.

    ``paths`` are directories (their entries' mtimes count, one level deep) or files.
    A file stamped later than ``now_s`` (the Pi's clock now) does not count: it
    was written while the clock was set too far ahead (a wrong phone, a hostile
    POST) and would otherwise turn every right time down for good.
    """
    newest = 0.0

    def take(mtime: float) -> None:
        nonlocal newest
        if now_s is None or mtime <= now_s:
            newest = max(newest, mtime)

    for path in [clock_file, *paths]:
        try:
            if path.is_dir():
                with os.scandir(path) as entries:
                    for entry in entries:
                        try:
                            take(entry.stat(follow_symlinks=False).st_mtime)
                        except OSError:
                            continue
            take(path.stat().st_mtime)
        except OSError:
            continue
    return newest


def ntp_synced() -> bool:
    """Whether systemd-timesyncd has synchronized the clock (this boot)."""
    if TIMESYNC_SYNCED.exists():
        return True
    try:
        out = subprocess.run(
            ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return out.stdout.strip() == "yes"


def boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


class ClockBusy(RuntimeError):
    """The wrapper refused because a swing is being measured: try again once idle."""


def write_busy_until(
    until_mono: float,
    path: Optional[Path] = None,
    *,
    boot: Optional[str] = None,
) -> None:
    """Tell the set-clock wrapper not to step the clock before ``until_mono``
    (``time.monotonic``, the same clock as ``/proc/uptime`` on the Pi) this
    boot. Best effort: without the file the kiosk's own check still holds."""
    boot = boot_id() if boot is None else boot
    path = BUSY_FILE if path is None else Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(f"{boot or '-'} {until_mono:.1f}\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError as error:
        logger.debug("[CLOCK] Could not write %s: %s", path, error)


def set_system_time(epoch_s: float) -> None:
    """Set the clock through the narrow sudo wrapper; raises ClockBusy when it
    refuses during a swing, RuntimeError on any other failure."""
    try:
        out = subprocess.run(
            ["sudo", "-n", SET_CLOCK, f"{epoch_s:.3f}"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(str(error)) from error
    if out.returncode == EXIT_BUSY:
        raise ClockBusy((out.stderr or out.stdout).strip() or "a swing is being measured")
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout).strip() or f"exit {out.returncode}")


def read_source_hint(path: Path = SOURCE_HINT, *, max_age_s: float = 30.0) -> Optional[str]:
    """The device the Mac's ssh fallback names just before it sets the clock itself.

    The hint carries the uptime it was written at (the same clock as
    ``time.monotonic``), because wall times around a jump mean nothing.
    """
    try:
        hint = json.loads(path.read_text())
        written = float(hint["uptime"])
        source = str(hint["source"])[:60]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return source if 0 <= time.monotonic() - written <= max_age_s else None


# --- noticing jumps -------------------------------------------------------------


@dataclass(frozen=True)
class Jump:
    """The wall clock moved by ``offset_s`` against the monotonic clock."""

    offset_s: float
    mono: float  # monotonic time it was noticed at
    delta_before: float  # wall minus monotonic before the jump
    delta_after: float  # and after

    def before(self, wall_s: float, mono_s: float) -> bool:
        """Whether a wall time stamped at ``mono_s`` was read before the jump."""
        return abs(wall_s - (mono_s + self.delta_before)) < abs(
            wall_s - (mono_s + self.delta_after)
        )


class ClockGuard:
    """Watches wall minus monotonic; one call to :meth:`check` per poll."""

    def __init__(
        self,
        *,
        threshold_s: float = JUMP_THRESHOLD_S,
        wall: Callable[[], float] = time.time,
        mono: Callable[[], float] = time.monotonic,
    ):
        self.threshold_s = threshold_s
        self._wall = wall
        self.mono = mono
        self._delta: Optional[float] = None

    def prime(self) -> "ClockGuard":
        """Take the baseline now, unless there is one: a step before the first
        :meth:`check` could not be told from the clock having always been so."""
        if self._delta is None:
            self._delta = self._wall() - self.mono()
        return self

    def check(self) -> Optional[Jump]:
        mono = self.mono()
        delta = self._wall() - mono
        previous, self._delta = self._delta, delta  # slow NTP slewing is absorbed poll by poll
        if previous is None or abs(delta - previous) <= self.threshold_s:
            return None
        return Jump(offset_s=delta - previous, mono=mono, delta_before=previous, delta_after=delta)


class ClockService:
    """Client times in, clock set when it is safe, and one notice per jump out."""

    def __init__(
        self,
        *,
        is_busy: Callable[[], bool],
        on_jump: Callable[[Jump, str], None],
        floor_paths: Iterable[Path] = (),
        set_time: Callable[[float], None] = set_system_time,
        synced: Callable[[], bool] = ntp_synced,
        wall: Callable[[], float] = time.time,
        mono: Callable[[], float] = time.monotonic,
        guard: Optional[ClockGuard] = None,
        clock_file: Path = TIMESYNC_CLOCK,
        source_hint: Path = SOURCE_HINT,
    ):
        self._is_busy = is_busy
        self._on_jump = on_jump
        self._floor_paths = [Path(p) for p in floor_paths]
        self._set_time = set_time
        self._synced = synced
        self._wall = wall
        self._mono = mono
        self.guard = guard or ClockGuard(wall=wall, mono=mono)
        self._clock_file = clock_file
        self._source_hint = source_hint
        self._lock = threading.Lock()
        self._pending: Optional[tuple[float, float, str]] = None  # client epoch, mono, source
        self._expect: Optional[tuple[str, float]] = None  # source we just applied, mono
        self._corrected = False
        self._corrections = 0
        # The floor as it was before any client moved the clock this boot: a
        # client time sets the clock, files written after it carry its date, so
        # re-reading the floor would let each correction raise the next one's
        # bounds (+120 days per POST, without end).
        self._boot_floor: Optional[float] = None
        self._boot_wall: Optional[float] = None
        self.notice: Optional[dict] = None
        self._notice_mono: Optional[float] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def floor(self) -> float:
        if self._boot_floor is None:
            self._boot_wall = self._wall()
            self._boot_floor = floor_time(
                self._floor_paths, clock_file=self._clock_file, now_s=self._boot_wall
            )
        return self._boot_floor

    def offer(self, client_epoch_s, source: str) -> Decision:
        """A client's time; applied now, kept until idle, or turned down."""
        source = (str(source or "a browser").strip() or "a browser")[:60]
        with self._lock:
            if self._corrections >= MAX_CLIENT_CORRECTIONS:
                return Decision("ignore", "the clock was already set from clients this boot")
            decision = decide_client_time(
                client_epoch_s,
                now_s=self._wall(),
                ntp_synced=self._synced(),
                floor_s=self.floor(),
                busy=self._is_busy(),
                corrected_already=self._corrected,
                ahead_from_s=self._boot_wall,
            )
            if decision.action == "defer":
                self._pending = (float(client_epoch_s), self._mono(), source)
            elif decision.action == "apply":
                decision = self._apply(float(client_epoch_s), source, decision)
        if decision.action not in ("ignore",):
            logger.info("[CLOCK] %s from %s: %s", decision.action, source, decision.reason)
        return decision

    def _apply(self, epoch_s: float, source: str, decision: Decision) -> Decision:
        self._pending = None
        self.guard.prime()  # a client can be served before start()'s baseline
        self._expect = (source, self._mono())
        try:
            self._set_time(epoch_s)
        except ClockBusy as error:
            # the wrapper saw a swing the kiosk had not: wait for idle, as for ours
            self._expect = None
            self._pending = (epoch_s, self._mono(), source)
            logger.info("[CLOCK] Waiting to set the clock from %s: %s", source, error)
            return Decision("defer", "a swing is being measured", decision.offset_s)
        except RuntimeError as error:
            self._expect = None
            logger.warning("[CLOCK] Could not set the clock from %s: %s", source, error)
            return Decision("reject", f"could not set the clock: {error}", decision.offset_s)
        self._corrected = True
        self._corrections += 1
        return decision

    def tick(self) -> Optional[Jump]:
        """One poll: notice a jump, and apply a waiting client time once idle."""
        jump = self.guard.check()
        if jump is not None:
            self._handle_jump(jump)
        with self._lock:
            pending = self._pending
            if pending is not None and not self._is_busy():
                self._pending = None  # offer() keeps it again if it must still wait
            else:
                pending = None
        if pending is not None:
            epoch, received, source = pending
            # The client's time has moved on since it was sent, as has ours.
            self.offer(epoch + (self._mono() - received), source)
        return jump

    def _handle_jump(self, jump: Jump) -> None:
        with self._lock:
            expected, self._expect = self._expect, None
        if expected is not None and jump.mono - expected[1] < 30.0:
            source = expected[0]
        else:
            source = read_source_hint(self._source_hint) or (
                "the internet (NTP)" if self._synced() else "another device"
            )
        logger.info("[CLOCK] The clock moved %+.1f s (set from %s)", jump.offset_s, source)
        self.notice = {"source": source, "offset_s": round(jump.offset_s, 1)}
        self._notice_mono = self._mono()
        try:
            self._on_jump(jump, source)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("[CLOCK] Re-dating after the clock moved failed")

    def recent_notice(self) -> Optional[dict]:
        if self.notice is None or self._notice_mono is None:
            return None
        return self.notice if self._mono() - self._notice_mono <= NOTICE_KEEP_S else None

    def status(self) -> dict:
        with self._lock:
            pending = self._pending is not None
        return {
            "epoch": self._wall(),
            "ntp_synced": self._synced(),
            "boot_id": boot_id(),
            "pending": pending,
            # a swing in flight or within IDLE_AFTER_S: the wrapper refuses now
            "busy": bool(self._is_busy()),
        }

    def start(self, poll_s: float = POLL_S) -> None:
        self.guard.prime()  # now, not at the first poll: NTP can step the clock before it
        self.floor()  # taken now, before any client time can move the clock

        def run():
            while not self._stop.wait(poll_s):
                try:
                    self.tick()
                except Exception:  # pylint: disable=broad-exception-caught
                    logger.exception("[CLOCK] Clock check failed")

        self._thread = threading.Thread(target=run, name="clock-guard", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


# --- re-dating entries ------------------------------------------------------------


def shift_time(when: datetime, offset_s: float) -> datetime:
    """``when`` moved by real seconds: a naive local time crosses a
    daylight-saving change right, an aware one keeps its zone."""
    moved = when.astimezone(timezone.utc) + timedelta(seconds=offset_s)
    if when.tzinfo is None:
        return moved.astimezone().replace(tzinfo=None)
    return moved.astimezone(when.tzinfo)


def _shift_text(text: str, offset_s: float) -> str:
    return shift_time(datetime.fromisoformat(text), offset_s).isoformat()


def shift_entry(entry: dict, offset_s: float) -> dict:
    """The entry with its wall times moved by ``offset_s``; originals kept as ``<key>_uncorrected``."""
    out = dict(entry)
    for key in TEXT_TIME_KEYS:
        value = entry.get(key)
        if isinstance(value, str):
            try:
                out[key] = _shift_text(value, offset_s)
            except ValueError:
                continue
            out.setdefault(f"{key}_uncorrected", value)
    for key in EPOCH_TIME_KEYS:
        value = entry.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            out[key] = value + offset_s
            out.setdefault(f"{key}_uncorrected", value)
    return out


def entry_before_jump(entry: dict, jump: Jump) -> bool:
    """Whether a log entry was written before the jump (by its ``mono``, else its ``ts``)."""
    try:
        wall = datetime.fromisoformat(entry["ts"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return False
    mono = entry.get("mono")
    if isinstance(mono, (int, float)) and not isinstance(mono, bool):
        # an entry re-dated after an earlier jump carries that timeline now,
        # so a second jump (a phone, then NTP) moves it again
        return jump.before(wall, float(mono))
    if "ts_uncorrected" in entry:
        return False  # already re-dated; without mono it cannot be told
    return wall_before_jump(wall, jump)


def _shot_made_before_jump(entry: dict, jump: Jump) -> bool:
    """Whether an entry written just after a forward jump holds a shot made before it.

    Only entries of this boot's watch (with ``mono``) are judged.
    """
    if entry.get("type") != "shot_detected" or "mono" not in entry:
        return False
    try:
        return wall_before_jump(datetime.fromisoformat(entry["timestamp"]).timestamp(), jump)
    except (KeyError, TypeError, ValueError):
        return False


def wall_before_jump(wall_s: float, jump: Jump) -> bool:
    """For a time with no monotonic stamp: only a forward jump can be told apart.

    Times read before it are at most the old clock at the jump; times after
    are at least the new one, so the midpoint separates them.
    """
    cut = jump.mono + (jump.delta_before + jump.delta_after) / 2.0
    return jump.offset_s > 0 and wall_s < cut


def session_id_for(start_iso: str) -> str:
    return datetime.fromisoformat(start_iso).strftime("%Y%m%d_%H%M%S")


def jump_before(wall_iso: str, offset_s: float) -> Jump:
    """A forward jump of ``offset_s`` that happened at local time ``wall_iso`` (old timeline)."""
    wall = datetime.fromisoformat(wall_iso).timestamp()
    return Jump(offset_s=offset_s, mono=0.0, delta_before=wall, delta_after=wall + offset_s)


def restamp_lines(lines: list[str], jump: Jump) -> tuple[list[str], list[dict]]:
    """Re-dated JSONL lines and the entries that changed."""
    fixed, corrected = [], []
    for line in lines:
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            fixed.append(line)  # a line cut short by a power cut stays as it was
            continue
        if not isinstance(entry, dict):
            fixed.append(line)
            continue
        if entry_before_jump(entry, jump):
            entry = shift_entry(entry, jump.offset_s)
        elif _shot_made_before_jump(entry, jump):
            made = entry["timestamp"]
            entry["timestamp"] = _shift_text(made, jump.offset_s)
            entry.setdefault("timestamp_uncorrected", made)
        else:
            fixed.append(line)
            continue
        if entry.get("type") == "session_start" and isinstance(entry.get("start_time"), str):
            entry.setdefault("session_id_uncorrected", entry.get("session_id"))
            entry["session_id"] = session_id_for(entry["start_time"])
        corrected.append(entry)
        fixed.append(json.dumps(entry))
    return fixed, corrected


def free_path(path: Path) -> Path:
    """``path``, or ``path`` with ``_2``, ``_3``... before the suffixes when it exists."""
    if not path.exists():
        return path
    name = path.name
    stem, dot, rest = name.partition(".")
    for n in range(2, 100):
        candidate = path.with_name(f"{stem}_{n}{dot}{rest}")
        if not candidate.exists():
            return candidate
    raise FileExistsError(path)


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def restamp_session_file(path: Path, jump: Jump, *, write: bool) -> dict:
    """Re-date a closed kiosk session log: new name, shifted times, original kept beside it."""
    path = Path(path)
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    fixed, corrected = restamp_lines(lines, jump)
    start = next((e for e in corrected if e.get("type") == "session_start"), None)
    new_path = path
    if start is not None:
        old_id = start.get("session_id_uncorrected") or ""
        if old_id and old_id in path.name:
            new_path = free_path(path.with_name(path.name.replace(old_id, start["session_id"], 1)))
    plan = {
        "file": str(path),
        "new_file": str(new_path),
        "backup": str(path.with_name(path.name + BACKUP_SUFFIX)),
        "entries_shifted": len(corrected),
        "shots_shifted": sum(e.get("type") == "shot_detected" for e in corrected),
        "offset_s": jump.offset_s,
    }
    if write and corrected:
        backup = Path(plan["backup"])
        if backup.exists():
            raise FileExistsError(f"{backup} exists: this file was re-dated before")
        shutil.copy2(path, backup)
        note = {
            "ts": datetime.now().isoformat(),
            "type": "clock_jump",
            "offset_s": jump.offset_s,
            "source": "restamp-log",
            "entries_shifted": len(corrected),
            "renamed_from": path.name,
        }
        write_atomic(new_path, "\n".join(fixed + [json.dumps(note)]) + "\n")
        if new_path != path:
            path.unlink()
    return plan


def mono_at(
    wall_s: float,
    *,
    wall: Callable[[], float] = time.time,
    mono: Callable[[], float] = time.monotonic,
) -> float:
    """``time.monotonic`` as it was at a wall time read moments ago, to stamp a
    record made some seconds after its event. An age out of ``MONO_AT_MAX_AGE_S``
    means the clock was moved in between: then the uptime now."""
    age = wall() - wall_s
    return round(mono() - (age if 0.0 <= age <= MONO_AT_MAX_AGE_S else 0.0), 3)


def _net_jump(jumps: list[Jump]) -> Jump:
    """All jumps as one, for a time with no monotonic stamp."""
    if len(jumps) == 1:
        return jumps[0]
    first, total = jumps[0], sum(j.offset_s for j in jumps)
    return Jump(
        offset_s=total,
        mono=first.mono,
        delta_before=first.delta_before,
        delta_after=first.delta_before + total,
    )


def _offset_through(wall_s: float, mono_s: float, jumps: list[Jump]) -> float:
    """How far the jumps move a time read at ``mono_s``: the sum of those after it.

    Wall minus monotonic tells which stretch between jumps it was read in. A
    time already on the last stretch (read there, or re-dated before) stays.
    """
    deltas = [jumps[0].delta_before, *(jump.delta_after for jump in jumps)]
    stretch = min(range(len(deltas)), key=lambda k: abs(wall_s - mono_s - deltas[k]))
    return sum(jump.offset_s for jump in jumps[stretch:])


def _row_offset(entry: dict, jumps: list[Jump]) -> float:
    """How far a radar.jsonl row moves (0.0: it stays)."""
    try:
        stamp = float(entry["trigger_timestamp"])
    except (KeyError, TypeError, ValueError):
        return 0.0
    mono = entry.get("mono")
    if isinstance(mono, (int, float)) and not isinstance(mono, bool):
        return _offset_through(stamp, float(mono), jumps)
    net = _net_jump(jumps)
    if "trigger_timestamp_uncorrected" in entry or not wall_before_jump(stamp, net):
        return 0.0
    return net.offset_s


def restamp_recorder_dir(
    path: Path, jumps: Jump | list[Jump], *, write: bool, named_mono: Optional[float] = None
) -> dict:
    """Re-date a recorder session folder that is not in use: its name and radar.jsonl.

    ``jumps`` in the order they happened; ``named_mono`` is the uptime the
    folder was named at, when known. Clip folders inside keep their names
    (radar.jsonl points at them); the folder gets a ``clock.jsonl`` note naming
    what it was called.
    """
    path = Path(path)
    jumps = [jumps] if isinstance(jumps, Jump) else list(jumps)
    net = _net_jump(jumps)
    try:
        started = datetime.strptime(path.name[:15], "%Y%m%d_%H%M%S")
    except ValueError as error:
        raise ValueError(f"{path.name} is not a recorder session folder") from error
    if named_mono is not None:
        name_offset = _offset_through(started.timestamp(), named_mono, jumps)
    else:
        name_offset = net.offset_s if wall_before_jump(started.timestamp(), net) else 0.0
    new_name = shift_time(started, name_offset).strftime("%Y%m%d_%H%M%S") + path.name[15:]
    new_path = free_path(path.with_name(new_name)) if new_name != path.name else path
    radar = path / "radar.jsonl"
    shifted = 0
    fixed: list[str] = []
    if radar.exists():
        for line in radar.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                fixed.append(line)
                continue
            offset = _row_offset(entry, jumps) if isinstance(entry, dict) else 0.0
            if offset:
                shifted += 1
                fixed.append(json.dumps(shift_entry(entry, offset)))
            else:
                fixed.append(line)
    plan = {
        "dir": str(path),
        "new_dir": str(new_path),
        "swings_shifted": shifted,
        "offset_s": net.offset_s,
    }
    if write and (shifted or new_path != path):
        if shifted:
            shutil.copy2(radar, free_path(radar.with_name(radar.name + BACKUP_SUFFIX)))
            write_atomic(radar, "\n".join(fixed) + "\n")
        with open(path / "clock.jsonl", "a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "renamed_from": path.name,
                        "offset_s": net.offset_s,
                        "swings_shifted": shifted,
                    }
                )
                + "\n"
            )
        if new_path != path:
            os.rename(path, new_path)
    return plan


class RecorderClockNotes:
    """The swing recorder's side: note jumps in its session folder, re-date it at exit.

    The recorder's parts (clip saver, TI and OPS loggers) hold paths inside
    the folder while it runs, so the folder is only renamed once they have
    stopped (:meth:`finish`). Until then ``clock.jsonl`` in the folder says
    what happened, for anyone reading it meanwhile.
    """

    def __init__(
        self, session_dir: Path, *, poll_s: float = POLL_S, guard: Optional[ClockGuard] = None
    ):
        self.session_dir = Path(session_dir)
        self.guard = guard or ClockGuard()
        self._named_mono = self.guard.mono()  # made right after the folder was named
        self.jumps: list[Jump] = []
        # heard once per jump (the recorder forgets its monitors' last edge)
        self.on_jump: Optional[Callable[[Jump], None]] = None
        self._poll_s = poll_s
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def check(self) -> Optional[Jump]:
        jump = self.guard.check()
        if jump is None:
            return None
        self.jumps.append(jump)
        note = {
            "noticed_at": datetime.now().isoformat(),
            "offset_s": round(jump.offset_s, 3),
            "mono": round(jump.mono, 3),
            "source": read_source_hint()
            or ("the internet (NTP)" if ntp_synced() else "another device"),
        }
        try:
            with open(self.session_dir / "clock.jsonl", "a", encoding="utf-8") as handle:
                handle.write(json.dumps(note) + "\n")
        except OSError:
            logger.warning("[CLOCK] Could not note the clock jump in %s", self.session_dir)
        print(
            f"[CLOCK] The clock moved {jump.offset_s:+.0f} s; {self.session_dir.name} is re-dated at exit"
        )
        if self.on_jump is not None:
            try:
                self.on_jump(jump)
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("[CLOCK] Handling the clock jump failed")
        return jump

    def start(self) -> "RecorderClockNotes":
        self.guard.prime()

        def run():
            while not self._stop.wait(self._poll_s):
                self.check()

        self._thread = threading.Thread(target=run, name="clock-notes", daemon=True)
        self._thread.start()
        return self

    def finish(self) -> Optional[dict]:
        """Stop watching; re-date the folder if it was named before a jump. Call after the parts stop."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        self.check()  # a step since the last poll
        if not self.jumps:
            return None
        try:
            plan = restamp_recorder_dir(
                self.session_dir, self.jumps, write=True, named_mono=self._named_mono
            )
        except (OSError, ValueError) as error:
            logger.warning("[CLOCK] Could not re-date %s: %s", self.session_dir, error)
            return None
        print(
            f"[CLOCK] {plan['dir']} -> {plan['new_dir']} ({plan['swings_shifted']} swing(s) re-dated)"
        )
        return plan


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m openflight.clock_sync")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("restamp-log", "restamp-recorder"):
        cmd = sub.add_parser(name)
        cmd.add_argument("path", type=Path)
        cmd.add_argument("--offset", type=float, required=True, help="seconds the clock was behind")
        cmd.add_argument(
            "--before",
            help="local time (old clock) the jump happened at; entries before it move. "
            "Default: the newest entry/swing written before a gap of more than --offset/2",
        )
        cmd.add_argument(
            "--write", action="store_true", help="change the files (default: only print)"
        )
    args = parser.parse_args(argv)
    if args.before is None:
        parser.error("--before is required (the old-clock time the clock was set at)")
    jump = jump_before(args.before, args.offset)
    if args.command == "restamp-log":
        plan = restamp_session_file(args.path, jump, write=args.write)
    else:
        plan = restamp_recorder_dir(args.path, jump, write=args.write)
    plan["written"] = bool(args.write)
    print(json.dumps(plan, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
