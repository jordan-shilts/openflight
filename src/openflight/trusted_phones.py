"""Who may change the monitor: its own screen, the owner's phones, or anyone on the Wi-Fi.

Several people can follow along on their phones. A friend's phone may read
everything, pick the club and pick who is hitting. Clearing shots, settings and
shutting down stay with the owner: the monitor's own touchscreen, and each phone
paired there once with a single-use code.

``ACCESS`` classifies every Socket.IO event and every HTTP route that changes
something. ``guard_http`` and ``GuardedSocketIO`` enforce it, so an event or
route that is missing from it is refused to friends, and fails a test.

This keeps friends from changing things by accident or as a joke. It is not a
lock against someone attacking the network: the monitor speaks plain HTTP, so a
paired phone's cookie can be read off an open Wi-Fi.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
import uuid
from enum import Enum
from functools import wraps
from pathlib import Path
from typing import Any, Callable

from flask import Flask, Request, jsonify, request
from flask_socketio import SocketIO

from .request_origin import is_from_this_device

logger = logging.getLogger(__name__)

COOKIE_NAME = "openflight_owner"
# The longest a browser keeps a cookie (Chrome's cap).
COOKIE_MAX_AGE_S = 400 * 24 * 3600
CODE_LIFETIME_S = 5 * 60
# Easy to read off a screen and type: no 0/O or 1/I/L.
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 8
MAX_WRONG_TRIES = 10
MAX_PHONES = 20
NOT_ALLOWED = "not_allowed"
NOT_ALLOWED_MESSAGE = "Only the owner can do that, on the monitor or on their own phone"


class Access(Enum):
    """The least a caller has to be."""

    FRIEND = "friend"  # anyone on the Wi-Fi
    OWNER = "owner"  # the monitor's own screen, or a paired phone
    DEVICE = "device"  # a program on the monitor itself, not even a paired phone


# Socket.IO events by name, HTTP by "METHOD route". A route's GET is open unless
# it is listed here.
ACCESS: dict[str, Access] = {
    # Reading
    "connect": Access.FRIEND,
    "disconnect": Access.FRIEND,
    "get_camera_capture_settings": Access.FRIEND,
    "get_debug_status": Access.FRIEND,
    "get_profiles": Access.FRIEND,
    "get_radar_config": Access.FRIEND,
    "get_session": Access.FRIEND,
    "get_trigger_status": Access.FRIEND,
    # Who is hitting, and with what
    "add_profile": Access.FRIEND,
    "set_active_profile": Access.FRIEND,
    "set_club": Access.FRIEND,
    "set_training_implement": Access.FRIEND,
    "POST /api/club": Access.FRIEND,
    # Saves a practice result; the route itself refuses a friend's "take it out again".
    "POST /api/practice/<profile_id>": Access.FRIEND,
    # Makes a video to watch; changes nothing.
    "POST /api/camera/replays/<replay_id>/prepare": Access.FRIEND,
    # Every browser and the Mac's watcher send their time as they connect. The clock
    # service takes one only when the monitor has no internet time and the time fits.
    "client_time": Access.FRIEND,
    "POST /api/clock": Access.FRIEND,
    # Turns a pairing code into a trusted phone; the code is the check.
    "POST /api/my-phone": Access.FRIEND,
    # Removes or renames what is there
    "clear_session": Access.OWNER,
    "delete_shot": Access.OWNER,
    "remove_profile": Access.OWNER,
    "rename_profile": Access.OWNER,
    "set_profile_bag": Access.OWNER,
    # Signs the caller in to the private website, where everyone's shots are.
    "POST /api/my-phone/site": Access.OWNER,
    # Settings, and what a session is made of
    "reinitialize_radar": Access.OWNER,
    "set_camera_capture_settings": Access.OWNER,
    "set_radar_config": Access.OWNER,
    "simulate_shot": Access.OWNER,
    "toggle_debug": Access.OWNER,
    "upload_cloud": Access.OWNER,
    "POST /api/calibration/iwr6843/orientation": Access.OWNER,
    "POST /api/camera-aim/ball-line": Access.OWNER,
    "POST /api/rig-setup": Access.OWNER,
    # Off
    "shutdown": Access.OWNER,
    "POST /api/screen/sleep": Access.OWNER,
    "POST /api/shutdown": Access.OWNER,
    # The swing recorder, a program on the same Pi
    "POST /api/rig-setup/observation": Access.DEVICE,
    "POST /api/shots/measured": Access.DEVICE,
    "POST /api/shots/measuring": Access.DEVICE,
    # Pairing, at the monitor's own screen
    "GET /api/my-phone": Access.DEVICE,
    "DELETE /api/my-phone": Access.DEVICE,
    "POST /api/my-phone/code": Access.DEVICE,
}

READING_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def access_for_route(method: str, rule: str) -> Access:
    """What a request needs. A route nobody classified is the owner's, if it changes anything."""
    default = Access.FRIEND if method in READING_METHODS else Access.OWNER
    return ACCESS.get(f"{method} {rule}", default)


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def clean_code(raw: Any) -> str:
    """A code as typed: any case, spaces and dashes allowed."""
    return "".join(ch for ch in raw.upper() if ch.isalnum()) if isinstance(raw, str) else ""


def trusted_phones_path(profiles_path: Path) -> Path:
    """Beside the roster, so a test's roster gets its own file."""
    return profiles_path.with_name(f"{profiles_path.stem}-phones.json")


class TrustedPhones:
    """The owner's phones, and the one pairing code that is open.

    Only hashes are kept, of the code and of each phone's token.
    """

    def __init__(self, path: Path, clock: Callable[[], float] = time.monotonic):
        self._path = Path(path)
        self._clock = clock
        self._lock = threading.Lock()
        self._code: str | None = None
        self._code_ends = 0.0
        self._wrong_tries = 0
        self._tokens: list[str] = self._load()

    @property
    def path(self) -> Path:
        """Where the hashes are kept."""
        return self._path

    def count(self) -> int:
        """How many phones were paired and not forgotten."""
        with self._lock:
            return len(self._tokens)

    def make_code(self) -> str:
        """A new single-use code. The one before it stops working."""
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        with self._lock:
            self._code = _digest(code)
            self._code_ends = self._clock() + CODE_LIFETIME_S
            self._wrong_tries = 0
        return code

    def claim(self, code: Any, token: str | None = None) -> str | None:
        """Trade a code for this phone's token; None when the code is no good.

        A phone that is trusted already keeps its token: on an iPhone the icon on
        the home screen holds a copy of it. Raises OSError when it cannot be saved;
        the phone is not trusted then, and the code still works.
        """
        offered = _digest(clean_code(code))
        with self._lock:
            if self._code is None or self._clock() >= self._code_ends:
                self._code = None
                return None
            if not hmac.compare_digest(offered, self._code):
                self._wrong_tries += 1
                if self._wrong_tries >= MAX_WRONG_TRIES:
                    self._code = None
                    logger.warning("[ACCESS] Too many wrong pairing codes; the code is void")
                return None
            if token is None or not self._knows(token):
                token = secrets.token_urlsafe(32)
                tokens = [*self._tokens, _digest(token)][-MAX_PHONES:]
                self._save(tokens)
                self._tokens = tokens
            self._code = None
        logger.info("[ACCESS] A phone was paired as the owner's")
        return token

    def is_trusted(self, token: str | None) -> bool:
        """Whether a phone was given this token, and it was not forgotten since."""
        if not token:
            return False
        with self._lock:
            return self._knows(token)

    def forget_all(self) -> None:
        """Trust no phone any more, from this moment. Raises OSError when it cannot be saved."""
        with self._lock:
            self._tokens = []
            self._code = None
            self._save([])
        logger.info("[ACCESS] Every paired phone was forgotten")

    def _knows(self, token: str) -> bool:
        offered = _digest(token)
        # No early exit, so the time taken says nothing about which one matched.
        return sum(hmac.compare_digest(offered, known) for known in self._tokens) > 0

    def _load(self) -> list[str]:
        try:
            saved = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as error:
            logger.warning("[ACCESS] Could not read %s: %s", self._path, error)
            return []
        tokens = saved.get("tokens") if isinstance(saved, dict) else None
        if not isinstance(tokens, list):
            return []
        return [token for token in tokens if isinstance(token, str) and token.isascii()]

    def _save(self, tokens: list[str]) -> None:
        temp_path = self._path.with_name(f"{self._path.name}.{uuid.uuid4().hex}.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with open(fd, "w", encoding="utf-8") as handle:
                json.dump({"tokens": tokens}, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self._path)
        except OSError:
            with contextlib.suppress(OSError):
                temp_path.unlink(missing_ok=True)
            raise


def is_owner(caller: Request, phones: TrustedPhones) -> bool:
    """The monitor's own screen, or a phone paired there."""
    return is_from_this_device(caller) or phones.is_trusted(caller.cookies.get(COOKIE_NAME))


def _allowed(needs: Access, phones: Callable[[], TrustedPhones]) -> bool:
    if needs is Access.FRIEND:
        return True
    if needs is Access.DEVICE:
        return is_from_this_device(request)
    return is_owner(request, phones())


def refusal():
    """The answer to an HTTP request that was not allowed."""
    return jsonify({"error": NOT_ALLOWED_MESSAGE, "reason": NOT_ALLOWED}), 403


def guard_http(app: Flask, phones: Callable[[], TrustedPhones]) -> None:
    """Refuse a request before its route runs, unless ``ACCESS`` allows the caller."""

    @app.before_request
    def check_access():
        if request.url_rule is None:
            return None
        if _allowed(access_for_route(request.method, request.url_rule.rule), phones):
            return None
        logger.info("[ACCESS] Refused %s %s", request.method, request.url_rule.rule)
        return refusal()


class GuardedSocketIO(SocketIO):
    """Socket.IO that refuses an event before its handler runs, unless ``ACCESS`` allows it.

    The role is worked out again for every event, so a forgotten phone loses its
    say at once, on a connection it already had.
    """

    def __init__(self, *args, phones: Callable[[], TrustedPhones], **kwargs):
        self._phones = phones
        super().__init__(*args, **kwargs)

    def on(self, message, namespace=None):
        """Register a handler; see ``flask_socketio.SocketIO.on``."""
        register = super().on(message, namespace)
        needs = ACCESS.get(message, Access.OWNER)

        def decorator(handler):
            if needs is Access.FRIEND:
                return register(handler)

            @wraps(handler)
            def guarded(*args):
                if _allowed(needs, self._phones):
                    return handler(*args)
                logger.info("[ACCESS] Refused %s", message)
                self.emit(NOT_ALLOWED, {"event": message}, to=request.sid)
                return {"ok": False, "reason": NOT_ALLOWED, "message": NOT_ALLOWED_MESSAGE}

            register(guarded)
            return handler

        return decorator
