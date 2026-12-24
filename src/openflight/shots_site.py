"""This monitor's finished shot history, sent to the player's private website.

The website (``shots-site/`` in this repo) shows past shots away from the
monitor. It gets what the monitor's own screens read, with the corrections and
deletions applied, so both show the same numbers. A background thread sends it
soon after the start and after each change, only when something is different,
and tries again later without a network. Nothing here can hold up a shot.

Config, ``~/.config/openflight/shots-site.json`` (mode 0600, written by ``link``)::

    {"url": "https://<the website>", "upload_token": "<secret>"}

Without the file nothing is sent. The token sends shots, and asks for the single-use
code that signs the owner's phone in (``sign_in_link``). It is never logged or
printed; the website knows its SHA-256.

CLI::

    python -m openflight.shots_site link --url https://<the website>
    python -m openflight.shots_site check
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import logging
import os
import secrets
import sys
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urlsplit

from .cloud_shots import token_sha256
from .player_bag import BAG_KEY

logger = logging.getLogger(__name__)

CONFIG_PATH = Path.home() / ".config" / "openflight" / "shots-site.json"
MIN_TOKEN = 32
# Under Vercel's limit of 4.5 MB for a request; about 40,000 shots.
MAX_UPLOAD_BYTES = 4_000_000
TIMEOUT_S = 30.0
# Somebody is looking at their phone meanwhile.
CODE_TIMEOUT_S = 8.0
# The kiosk has better things to do in its first seconds.
START_DELAY_S = 20.0
# Several shots, or a deletion and its undo, go up as one.
SETTLE_S = 5.0
# Shots can also be corrected by another program, which tells nobody.
RECHECK_S = 900.0
RETRY_S = 15.0
MAX_RETRY_S = 900.0


@dataclass(frozen=True)
class SiteConfig:
    """Where the website is, and the secret that lets this monitor send to it."""

    url: str
    upload_token: str

    def __repr__(self) -> str:
        return f"SiteConfig(url={self.url!r})"  # never the token, not even in a traceback

    def __post_init__(self):
        parts = urlsplit(self.url)
        local = parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1")
        if not parts.hostname or not (parts.scheme == "https" or local):
            raise ValueError("url must start with https://")
        if len(self.upload_token) < MIN_TOKEN:
            raise ValueError("upload_token is too short")

    @classmethod
    def load(cls, path: Path | None = None) -> "SiteConfig | None":
        """The saved config, or None when there is none (nothing is sent)."""
        path = Path(path) if path is not None else CONFIG_PATH
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        return cls(url=str(raw["url"]).rstrip("/"), upload_token=str(raw["upload_token"]))

    def save(self, path: Path | None = None) -> None:
        """Write it for this user only. Raises FileExistsError rather than replace a token."""
        path = Path(path) if path is not None else CONFIG_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"url": self.url, "upload_token": self.upload_token}, handle, indent=1)


def site_content(history: dict, roster: dict, practice: Callable[[str], list]) -> dict | None:
    """What the website shows, from what ``/api/history`` returns and the player roster.

    None when this monitor has no shots at all: a new card or a lost log folder
    must not empty the website. Simulated and deleted shots stay out, as they do
    on the monitor's screens.
    """
    if not history["shots"]:
        return None
    return {
        "version": 1,
        "shots": [
            shot
            for shot in history["shots"]
            if shot.get("source") != "simulated" and not shot.get("deleted")
        ],
        "profiles": [
            {
                "id": p["id"],
                "name": p["name"],
                "created_at": p["created_at"],
                # The Bag shows these clubs; nothing else in the settings is for the website.
                "settings": {key: p["settings"][key] for key in (BAG_KEY,) if key in p["settings"]},
            }
            for p in roster["profiles"]
        ],
        "active_profile_id": roster["active_profile_id"],
        # The Bag leaves out the chips these name.
        "practice": {p["id"]: practice(p["id"]) for p in roster["profiles"]},
    }


class NotTaken(Exception):
    """The website turned this content down; sending the same again cannot help."""


class NotReached(Exception):
    """No network, a timeout, a server error or a wrong token: try later."""


def _ask(config: SiteConfig, request: tuple, timeout_s: float, opener: Callable) -> bytes:
    """The website's answer to ``(method, path, body)``, asked with this monitor's token."""
    method, path, body = request
    asked = urllib.request.Request(
        f"{config.url}{path}",
        data=body,
        headers={
            "Authorization": f"Bearer {config.upload_token}",
            "Content-Type": "application/gzip",
            "User-Agent": "openflight",
        },
        method=method,
    )
    try:
        with opener(asked, timeout=timeout_s) as reply:
            return reply.read()
    except urllib.error.HTTPError as error:
        detail = f"HTTP {error.code} {error.read()[:200].decode('utf-8', 'replace')}"
        if error.code in (400, 413):
            raise NotTaken(detail) from error
        raise NotReached(detail) from error
    except OSError as error:  # URLError and timeouts are OSErrors
        raise NotReached(str(error)) from error


def send(config: SiteConfig, content: dict, *, opener: Callable = urllib.request.urlopen) -> None:
    """Send everything once."""
    packed = gzip.compress(json.dumps(content, allow_nan=False).encode("utf-8"), mtime=0)
    if len(packed) > MAX_UPLOAD_BYTES:
        raise NotTaken(f"{len(packed)} bytes is more than the website takes")
    _ask(config, ("PUT", "/api/upload", packed), TIMEOUT_S, opener)


def sign_in_link(config: SiteConfig, *, opener: Callable = urllib.request.urlopen) -> str:
    """An address that signs one phone in to the website, once, within minutes.

    Raises NotReached or NotTaken when the website gives no code.
    """
    answer = _ask(config, ("POST", "/api/code", b""), CODE_TIMEOUT_S, opener)
    try:
        code = json.loads(answer)["code"]
    except (KeyError, TypeError, ValueError) as error:
        raise NotReached("the website's answer holds no code") from error
    # After the #, which a browser never sends over the network.
    return f"{config.url}/#phone={quote(str(code))}"


def _fingerprint(content: dict) -> str:
    """Changes with anything worth sending. Who is up to hit is not, on its own."""
    lasting = {key: value for key, value in content.items() if key != "active_profile_id"}
    return hashlib.sha256(json.dumps(lasting, sort_keys=True).encode("utf-8")).hexdigest()


class ShotsSite(threading.Thread):
    """Keeps the website up to date from a background thread."""

    def __init__(
        self,
        config: SiteConfig,
        build: Callable[[], dict | None],
        *,
        post: Callable[[SiteConfig, dict], None] = send,
        start_delay_s: float = START_DELAY_S,
        settle_s: float = SETTLE_S,
        recheck_s: float = RECHECK_S,
        retry_s: float = RETRY_S,
        max_retry_s: float = MAX_RETRY_S,
    ):
        super().__init__(name="shots-site", daemon=True)
        self.config = config
        self.build = build
        self.post = post
        self.start_delay_s = start_delay_s
        self.settle_s = settle_s
        self.recheck_s = recheck_s
        self.retry_s = retry_s
        self.max_retry_s = max_retry_s
        self._changed = threading.Event()
        self._stopping = threading.Event()
        self._done: str | None = None
        self._last_problem: str | None = None

    def changed(self) -> None:
        """Something the website shows may be different now. Returns at once."""
        self._changed.set()

    def observe(self, entry: dict) -> None:
        """For the session log, which passes on every entry after writing it."""
        if entry.get("type") == "shot_detected":
            self.changed()

    def stop(self) -> None:
        """End the thread after what it is doing."""
        self._stopping.set()
        self._changed.set()

    def update(self) -> bool:
        """Send the shots if they changed since the last time; True when they were sent."""
        content = self.build()
        if content is None:
            return False
        fingerprint = _fingerprint(content)
        if fingerprint == self._done:
            return False
        try:
            self.post(self.config, content)
        except NotTaken as error:
            # Until something changes; the shots themselves are safe on the monitor.
            logger.warning("[SITE] The shots website did not take the shots: %s", error)
            self._done = fingerprint
            return False
        self._done = fingerprint
        logger.info("[SITE] Sent %d shots to the shots website", len(content["shots"]))
        return True

    def run(self) -> None:
        self._stopping.wait(self.start_delay_s)
        delay = self.retry_s
        while not self._stopping.is_set():
            # Cleared before reading, so a shot hit meanwhile is not missed.
            self._changed.clear()
            try:
                self.update()
                wait, delay = self.recheck_s, self.retry_s
                self._last_problem = None
            except Exception as error:  # pylint: disable=broad-exception-caught
                self._report(error)
                wait, delay = delay, min(delay * 2, self.max_retry_s)
            if self._last_problem is not None:
                # A shot does not bring the network back, so the wait stands.
                self._stopping.wait(wait)
            elif self._changed.wait(wait):
                self._stopping.wait(self.settle_s)

    def _report(self, error: Exception) -> None:
        """Say each problem once, not on every try."""
        problem = f"{type(error).__name__}: {error}"
        if problem != self._last_problem:
            expected = isinstance(error, NotReached)
            logger.log(
                logging.INFO if expected else logging.WARNING,
                "[SITE] The shots website waits: %s",
                problem,
                exc_info=not expected,
            )
        self._last_problem = problem


def start_from_config(
    build: Callable[[], dict | None], path: Path | None = None
) -> ShotsSite | None:
    """The running uploader, or None when no website is linked."""
    try:
        config = SiteConfig.load(path)
    except (KeyError, TypeError, ValueError, OSError) as error:
        logger.warning(
            "[SITE] %s is not usable, nothing goes to the shots website: %s",
            path or CONFIG_PATH,
            error,
        )
        return None
    if config is None:
        return None
    site = ShotsSite(config, build)
    site.start()
    logger.info("[SITE] Sending shots to %s", config.url)
    return site


def _link(url: str) -> int:
    config = SiteConfig(url=url.rstrip("/"), upload_token=secrets.token_urlsafe(32))
    try:
        config.save()
    except FileExistsError:
        print(f"Already linked; delete {CONFIG_PATH} first to link again.")
        return 1
    print(f"Saved {CONFIG_PATH}. Give the website this setting, then restart OpenFlight:")
    print(f"UPLOAD_TOKEN_SHA256={token_sha256(config.upload_token)}")
    return 0


def _check(opener: Callable = urllib.request.urlopen) -> int:
    """Send something the website must turn down, so its answer tells the token works."""
    config = SiteConfig.load()
    if config is None:
        print(f"No shots website linked ({CONFIG_PATH} missing).")
        return 1
    try:
        send(config, {"version": 0}, opener=opener)
    except NotTaken:
        print("The website knows this monitor.")
        return 0
    except NotReached as error:
        print(f"Not working yet: {error}")
        return 1
    print("The address answers, but it is not the shots website.")
    return 1


def main(argv: list[str] | None = None) -> int:
    """``link`` and ``check``, run by hand on the monitor."""
    parser = argparse.ArgumentParser(prog="python -m openflight.shots_site")
    commands = parser.add_subparsers(dest="command", required=True)
    link = commands.add_parser("link", help="Make this monitor's upload token and save it")
    link.add_argument("--url", required=True, help="https:// address of the website")
    commands.add_parser("check", help="Ask the website whether it knows this monitor")
    args = parser.parse_args(argv)
    try:
        return _link(args.url) if args.command == "link" else _check()
    except ValueError as error:
        print(f"Not usable: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
