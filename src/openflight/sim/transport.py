"""Protocol-agnostic TCP transport for simulator connectors.

Owns the socket, the connect/reconnect state machine, JSON framing, and an
optional heartbeat thread. All wire-format knowledge is delegated to a codec;
this module never imports a specific protocol.
"""

import logging
import os
import socket
import struct
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Deque, List, Optional, Protocol, Tuple

from openflight.sim.types import (
    ConnectionState,
    InboundEvent,
    PeerInfo,
    ShotAck,
    SimError,
    StatusEvent,
)

try:
    import fcntl
    import termios
except ImportError:  # Windows
    fcntl = termios = None

logger = logging.getLogger(__name__)

# Sims live on the local network, where a connect attempt is cheap and a long
# backoff only means a sim that came back (or a network that switched, e.g. home
# Wi-Fi to the Pi's own hotspot) waits up to half a minute for its shots.
DEFAULT_BACKOFF: Tuple[float, ...] = (0.5, 1.0, 2.0, 3.0)

# A sim that keeps refusing is away (its computer is off, asleep or on another
# network). After this many failed attempts in a row it is tried at the slower
# pace, quietly: 2026-11-19..28 a sim that was never there cost 32,000 connects,
# as many log lines and 11,000 session-log rows. A shot to send still retries at
# the shortest interval, and a sim that comes back is found within AWAY_RETRY_S.
AWAY_AFTER_ATTEMPTS = 8
AWAY_RETRY_S = 10.0

# A shot that can't go out right away (no connection yet, or the link died under
# it) waits this long for a connection before it is given up. Long enough to
# ride out a network switch, short enough that a stale shot never lands later
# on a different hole.
PENDING_SHOT_TTL_S = 20.0

# A shot that has not even left this computer after this long (its network is
# gone) needs a new connection: reconnect and send it on that one.
SHOT_DEPARTURE_TIMEOUT_S = 2.0

# Once a shot has left, it is sent again only if the other computer refused it.
# Not when the sim is slow to reply, and not when no receipt comes back: a link
# that fails only on the way back looks the same as one that lost the shot, and
# whether GSPro ignores a repeated ShotNumber is not known, so a repeat could be
# played as a second stroke. After this long with no reply the golfer is told
# the shot was not confirmed.
SHOT_REPLY_WAIT_S = 10.0

# How a shot stands when it did not simply go out. All but the first reach
# deliver()'s ``on_problem``; deliver() returning False is the first.
SHOT_WAITING = "waiting"  # not a failure yet: held for a connection
SHOT_REPLACED = "replaced"  # a newer one was hit while it waited: never sent
SHOT_EXPIRED = "expired"  # no connection within PENDING_SHOT_TTL_S: never sent
SHOT_STOPPED = "stopped"  # OpenFlight stopped while it waited: never sent
SHOT_REFUSED = "refused"  # the sim answered with an error
SHOT_UNCONFIRMED = "unconfirmed"  # it was sent, but the sim never said it got it

# Dead-link detection while idle (Linux): a peer that vanished without closing
# (it left the network) is noticed in a few seconds instead of TCP's ~15 min.
_KEEPALIVE_IDLE_S = 2
_KEEPALIVE_INTERVAL_S = 1
_KEEPALIVE_COUNT = 3
_USER_TIMEOUT_MS = 4000


@dataclass
class _Outgoing:
    """A shot on its way: the bytes, when to give up, and who to tell how it went."""

    data: bytes
    deadline: float
    on_delivered: Optional[Callable[[], None]] = None
    on_problem: Optional[Callable[[str], None]] = None
    delivered: bool = False
    sent_at: float = 0.0
    attempts: int = 0
    # Where its last byte sits in everything sent on this connection; None until
    # it has been handed to the socket.
    end_offset: Optional[int] = None


# Linux: like SIOCOUTQ, but only what has not been sent even once.
_SIOCOUTQNSD = 0x894B


def _queued_bytes(sock: socket.socket) -> Optional[Tuple[int, int]]:
    """What we sent that the other computer has not confirmed receiving, and how
    much of that has not even left this one. None where the OS can't say (only
    Linux, so the Pi, is asked).
    """
    if fcntl is None or not sys.platform.startswith("linux"):
        return None
    try:
        # On a TCP socket TIOCOUTQ is SIOCOUTQ: unsent plus sent-but-unacknowledged.
        unconfirmed, unsent = (
            struct.unpack("i", fcntl.ioctl(sock.fileno(), request, b"\0" * 4))[0]
            for request in (termios.TIOCOUTQ, _SIOCOUTQNSD)
        )
    except (OSError, ValueError):
        return None
    return unconfirmed, unsent


def _is_shot_reply(message: str) -> bool:
    """Whether a 200 that came after a shot answers it, rather than a heartbeat.

    Everything but a heartbeat's own answer counts: GSPro's wording is not pinned
    down ("Shot received successfully" in its documentation, "Ball Data received"
    seen from its connector), and a wrong guess would call every shot unconfirmed.
    """
    return "heartbeat" not in message.lower()


def _tune_socket(sock: socket.socket) -> None:
    """Low latency, and notice a dead peer in seconds (where the OS allows it)."""
    options = [
        (socket.IPPROTO_TCP, socket.TCP_NODELAY, 1),
        (socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1),
    ]
    for name, value in (
        ("TCP_KEEPIDLE", _KEEPALIVE_IDLE_S),
        ("TCP_KEEPALIVE", _KEEPALIVE_IDLE_S),  # macOS spelling of KEEPIDLE
        ("TCP_KEEPINTVL", _KEEPALIVE_INTERVAL_S),
        ("TCP_KEEPCNT", _KEEPALIVE_COUNT),
        ("TCP_USER_TIMEOUT", _USER_TIMEOUT_MS),
    ):
        opt = getattr(socket, name, None)
        if opt is not None:
            options.append((socket.IPPROTO_TCP, opt, value))
    for level, opt, value in options:
        try:
            sock.setsockopt(level, opt, value)
        except OSError:
            pass


# Diagnostic: set OPENFLIGHT_SIM_LOG_RAW=1 to log every inbound frame verbatim
# (useful for capturing a simulator's exact wire format).
_LOG_RAW_FRAMES = bool(os.environ.get("OPENFLIGHT_SIM_LOG_RAW"))

# Backstop for the inbound framer: real frames are a few hundred bytes, so if the
# undrained buffer ever passes this with no complete frame, the peer is misframing
# (truncation / protocol bug) and we drop it rather than grow memory without limit.
_MAX_FRAME_BYTES = 64 * 1024


class Codec(Protocol):
    """Wire format for one simulator. See gspro.codec (the shared OpenConnect V1
    codec used by GSPro, OpenGolfSim, and PAR-TEE)."""

    name: str

    def build_shot(self, resolved) -> bytes: ...
    def parse_inbound(self, frame: bytes) -> List[InboundEvent]: ...
    def heartbeat_bytes(self) -> Optional[bytes]: ...
    def on_connect_bytes(self) -> Optional[bytes]: ...
    def fields_for_target(self) -> List[str]: ...


def find_json_end(buf: bytes) -> Optional[int]:
    """Index past the first complete top-level JSON object in buf, or None.

    Neither OpenConnectV1 nor OpenGolfSim length-prefixes or delimits frames,
    so we frame on balanced top-level braces (string-aware so quoted braces
    don't count).
    """
    depth = 0
    in_str = False
    escape = False
    started = False
    for i, b in enumerate(buf):
        ch = chr(b) if b < 128 else ""
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
                if started and depth == 0:
                    return i + 1
    return None


class TcpSimClient:
    """TCP client with reconnect, framing, and an optional heartbeat.

    Lifecycle:
      start() — spawn connection thread; DISABLED → CONNECTING → CONNECTED.
      stop()  — terminate threads; transitions to STOPPED.

    Callbacks:
      on_inbound(InboundEvent) — called per decoded inbound event
      on_status(StatusEvent)   — called on every state change

    The heartbeat thread is only spawned when ``codec.heartbeat_bytes()``
    returns bytes; codecs whose protocol has no keepalive return None.
    """

    def __init__(
        self,
        host: str,
        port: int,
        codec: Codec,
        heartbeat_interval_s: float = 5.0,
        name: str = "sim",
        on_inbound: Optional[Callable[[InboundEvent], None]] = None,
        on_status: Optional[Callable[[StatusEvent], None]] = None,
        backoff_seconds: Tuple[float, ...] = DEFAULT_BACKOFF,
        away_retry_s: Optional[float] = None,
    ):
        self._host = host
        self._port = port
        self._codec = codec
        self._hb_interval = heartbeat_interval_s
        self._name = name
        self.on_inbound = on_inbound
        self.on_status = on_status
        self._backoff = backoff_seconds
        # A caller with its own (test) backoff keeps it unless it asks for the slow pace.
        if away_retry_s is None:
            away_retry_s = (
                AWAY_RETRY_S if backoff_seconds == DEFAULT_BACKOFF else backoff_seconds[-1]
            )
        self._away_retry_s = max(away_retry_s, backoff_seconds[-1])
        self._last_connect_error = ""
        self._state = ConnectionState.DISABLED
        self._state_lock = threading.Lock()
        self._peer = ""  # the sim's own name, once it has said (PeerInfo)
        self._place = ""  # where it runs, when it says
        self._away = False  # refused long enough to count as not running
        self._was_connected = False  # at least once since it was created
        self._sock: Optional[socket.socket] = None
        self._sock_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._conn_thread: Optional[threading.Thread] = None
        self._hb_thread: Optional[threading.Thread] = None
        self._last_send_time = 0.0
        self._send_time_lock = threading.Lock()
        # Shot delivery across drops and network switches.
        self._shot_lock = threading.Lock()
        self._pending: Optional[_Outgoing] = None  # waiting for a connection
        self._in_flight: Deque[_Outgoing] = deque()  # sent, not yet answered
        self._last_shot_at: Optional[float] = None  # to time the sim's replies
        # Bytes given to this connection, how many have left this computer, and how
        # many the sim's computer has confirmed (all under _sock_lock).
        self._sent_bytes = 0
        self._departed_bytes = 0
        self._arrived_bytes = 0
        self._refused = False  # the other computer reset this connection
        self._wake = threading.Event()  # cuts a reconnect backoff short

    # --- public state ---------------------------------------------------------

    @property
    def state(self) -> ConnectionState:
        with self._state_lock:
            return self._state

    @property
    def peer(self) -> str:
        """The simulator's own name if it reported one (e.g. "Open-Birdie"), else ""."""
        return self._peer

    @property
    def place(self) -> str:
        """Where the simulator says it runs ("Mac", "Pi"), else ""."""
        return self._place

    @property
    def away(self) -> bool:
        """True while the sim has refused long enough to count as not running."""
        return self._away and not self.is_connected()

    @property
    def was_connected(self) -> bool:
        """True once the sim has been connected, even if it is gone now."""
        return self._was_connected

    def is_connected(self) -> bool:
        return self.state == ConnectionState.CONNECTED

    # --- start / stop ---------------------------------------------------------

    def start(self) -> None:
        if self._conn_thread is not None and self._conn_thread.is_alive():
            return
        self._stop_event.clear()
        self._conn_thread = threading.Thread(
            target=self._connection_loop,
            name=f"{self._name}-conn",
            daemon=True,
        )
        self._conn_thread.start()
        # Only run a heartbeat thread if the codec's protocol uses one.
        if self._codec.heartbeat_bytes() is not None:
            self._hb_thread = threading.Thread(
                target=self._heartbeat_loop,
                name=f"{self._name}-hb",
                daemon=True,
            )
            self._hb_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake.set()
        self._close_socket()
        for t in (self._conn_thread, self._hb_thread):
            if t is not None:
                t.join(timeout=3.0)
        self._conn_thread = None
        self._hb_thread = None
        self._settle_in_flight()
        with self._shot_lock:
            waiting, self._pending = self._pending, None
        if waiting is not None:
            self._report_problem(waiting, SHOT_STOPPED)
        self._set_state(ConnectionState.STOPPED)

    # --- send -----------------------------------------------------------------

    def send_raw(self, data: bytes) -> None:
        self._send(data)

    def _send(self, data: bytes, item: Optional[_Outgoing] = None) -> None:
        with self._sock_lock:
            if self._sock is None:
                # ConnectionError (an OSError subclass) rather than RuntimeError so
                # the shot pipeline's `except OSError` guard catches a send that
                # races a disconnect, instead of it propagating into on_shot_detected.
                raise ConnectionError("send_raw called while not connected")
            try:
                self._sock.sendall(data)
            except OSError as e:
                self._note_refused(e)
                raise
            self._sent_bytes += len(data)
            if item is not None:
                item.end_offset = self._sent_bytes
        with self._send_time_lock:
            self._last_send_time = time.time()

    def deliver(
        self,
        data: bytes,
        on_delivered: Optional[Callable[[], None]] = None,
        on_problem: Optional[Callable[[str], None]] = None,
    ) -> bool:
        """Send a shot now, or hold it until the connection is back. Never raises.

        Returns True when it went out on this call. Otherwise it waits up to
        PENDING_SHOT_TTL_S for a (re)connection, which is tried at once rather
        than after the backoff. Only the newest held shot is kept: older ones
        are most likely swings the golfer already hit again.

        A shot is sent again only when it can't have arrived: it never left this
        computer, or the other one refused it.

        ``on_delivered`` runs once, when the shot first goes out. ``on_problem``
        runs with one of the other SHOT_* values if the shot did not get through,
        or can't be shown to have.
        """
        item = _Outgoing(
            data=data,
            deadline=time.monotonic() + PENDING_SHOT_TTL_S,
            on_delivered=on_delivered,
            on_problem=on_problem,
        )
        if self.is_connected():
            try:
                self._send_shot(item)
                return True
            except OSError as e:
                logger.info("[%s] shot send failed, holding it for a reconnect: %s", self._name, e)
                self._close_socket()
        self._hold(item)
        return False

    @property
    def has_pending_shot(self) -> bool:
        with self._shot_lock:
            return self._pending is not None or bool(self._in_flight)

    # --- internals ------------------------------------------------------------

    def _call_back(self, callback: Optional[Callable], *args) -> None:
        if callback is None:
            return
        try:
            callback(*args)
        except Exception:  # pylint: disable=broad-except
            logger.exception("[%s] shot callback raised", self._name)

    def _report_problem(self, item: _Outgoing, problem: str) -> None:
        """Say in the log and to the caller that a shot did not (surely) get through."""
        logger.warning("[%s] shot not played or not confirmed: %s", self._name, problem)
        self._call_back(item.on_problem, problem)

    def _hold(self, item: _Outgoing) -> None:
        if self._stop_event.is_set():
            self._report_problem(item, SHOT_STOPPED)
            return
        with self._shot_lock:
            older, self._pending = self._pending, item
        if older is not None:
            self._report_problem(older, SHOT_REPLACED)
        self._wake.set()

    def _send_shot(self, item: _Outgoing) -> None:
        item.attempts += 1
        item.end_offset = None
        # Listed before the bytes leave: a local sim can answer before the send
        # even returns.
        item.sent_at = time.monotonic()
        with self._shot_lock:
            self._in_flight.append(item)
            self._last_shot_at = item.sent_at
        try:
            self._send(item.data, item)
        except OSError:
            with self._shot_lock:
                if item in self._in_flight:
                    self._in_flight.remove(item)
            raise
        if not item.delivered:
            item.delivered = True
            self._call_back(item.on_delivered)

    def _flush_pending(self) -> None:
        with self._shot_lock:
            item, self._pending = self._pending, None
        if item is None:
            return
        if time.monotonic() > item.deadline:
            self._report_problem(item, SHOT_EXPIRED)
            return
        try:
            self._send_shot(item)
            logger.info("[%s] sent a held shot (attempt %d)", self._name, item.attempts)
        except OSError as e:
            logger.info("[%s] held shot send failed: %s", self._name, e)
            self._put_back(item)
            self._close_socket()

    def _put_back(self, item: _Outgoing) -> None:
        """Hold a shot again, unless a newer one is already waiting."""
        with self._shot_lock:
            newer_waits = self._pending is not None
            if not newer_waits:
                self._pending = item
        if newer_waits:
            self._report_problem(item, SHOT_REPLACED)

    def _drop_expired_pending(self) -> None:
        """Give up a held shot whose time is up, so its fast retries stop too."""
        with self._shot_lock:
            item = self._pending
            if item is None or time.monotonic() <= item.deadline:
                return
            self._pending = None
        self._report_problem(item, SHOT_EXPIRED)

    def _settle_in_flight(self) -> None:
        """After a connection ends: send again what can't have arrived, and only that."""
        with self._sock_lock:
            arrived, departed, refused = self._arrived_bytes, self._departed_bytes, self._refused
        with self._shot_lock:
            # One with no offset yet is still in its sender's hands, which will hold it.
            ended = [item for item in self._in_flight if item.end_offset is not None]
            for item in ended:
                self._in_flight.remove(item)
        for item in reversed(ended):  # newest first: it is the one worth keeping
            lost = item.end_offset > departed or (refused and item.end_offset > arrived)
            if not lost:
                self._report_problem(item, SHOT_UNCONFIRMED)
            elif self._stop_event.is_set():
                self._report_problem(item, SHOT_STOPPED)
            elif time.monotonic() > item.deadline:
                self._report_problem(item, SHOT_EXPIRED)
            else:
                logger.info("[%s] the last shot never arrived; sending it again", self._name)
                self._put_back(item)

    def _note_refused(self, error: OSError) -> None:
        """Remember a reset: that computer had no such connection for what it hadn't
        confirmed, unlike a timeout, which says nothing of what got through."""
        if isinstance(error, (ConnectionResetError, BrokenPipeError)):
            self._refused = True

    def _note_shot_reply(self, event) -> None:
        """The sim answered a shot (or refused one): nothing more to wait for.

        Also times the answer. Any 200 that comes while a shot waits is timed,
        whatever it says, so the log shows what a sim really replies.
        """
        if not isinstance(event, (ShotAck, SimError)):
            return
        answered = None
        answers_shot = isinstance(event, SimError) or _is_shot_reply(event.message or "")
        with self._shot_lock:
            # The oldest unanswered shot's; a very late answer has only the last one.
            asked_at = self._in_flight[0].sent_at if self._in_flight else self._last_shot_at
            if asked_at is not None and (answers_shot or self._in_flight):
                event.since_shot_s = round(time.monotonic() - asked_at, 3)
            if answers_shot and self._in_flight:
                answered = self._in_flight.popleft()  # in order, without a number
        if answered is not None and isinstance(event, SimError):
            self._report_problem(answered, SHOT_REFUSED)

    def _shot_never_left(self) -> bool:
        """True when a shot is stuck on this computer, so it needs a new connection.

        Shots that left just wait for the sim's reply here, and are let go after
        SHOT_REPLY_WAIT_S. (TCP itself ends a link that confirms nothing for
        _USER_TIMEOUT_MS.)
        """
        with self._shot_lock:
            waiting = [item for item in self._in_flight if item.end_offset is not None]
        if not waiting:
            return False
        with self._sock_lock:
            if self._sock is None:
                return False
            self._note_progress_locked()
            departed = self._departed_bytes
        now = time.monotonic()
        for item in waiting:
            if item.end_offset > departed:
                if now - item.sent_at >= SHOT_DEPARTURE_TIMEOUT_S:
                    return True
            elif now - item.sent_at >= SHOT_REPLY_WAIT_S:
                with self._shot_lock:
                    if item not in self._in_flight:
                        continue  # answered just now
                    self._in_flight.remove(item)
                self._report_problem(item, SHOT_UNCONFIRMED)
        return False

    def _note_progress_locked(self) -> int:
        """Update how far what we sent has got; returns what is unconfirmed.

        Where the OS can't say, everything counts as arrived: a shot that may
        have been played is not worth playing twice.
        """
        unconfirmed, unsent = _queued_bytes(self._sock) or (0, 0)
        self._arrived_bytes = self._sent_bytes - unconfirmed
        self._departed_bytes = self._sent_bytes - unsent
        return unconfirmed

    def _send_heartbeat(self) -> None:
        # Separate path that does NOT update _last_send_time, otherwise
        # heartbeats would keep themselves alive even when no real traffic.
        beat = self._codec.heartbeat_bytes()
        if beat is None:
            return
        with self._sock_lock:
            if self._sock is None:
                return
            try:
                self._sock.sendall(beat)
                self._sent_bytes += len(beat)
                failed = None
            except OSError as e:
                self._note_refused(e)
                failed = e
        if failed is not None:
            # The link is gone: drop it now so the reconnect starts, instead of
            # finding out when the next shot vanishes into it.
            logger.info("[%s] heartbeat send failed, reconnecting: %s", self._name, failed)
            self._close_socket()

    def _heartbeat_loop(self) -> None:
        interval = max(self._hb_interval, 0.05)
        while not self._stop_event.is_set():
            self._stop_event.wait(timeout=interval)
            if self._stop_event.is_set():
                return
            if self.state != ConnectionState.CONNECTED:
                continue
            with self._send_time_lock:
                idle_for = time.time() - self._last_send_time
            if idle_for < interval:
                continue
            self._send_heartbeat()

    def _set_state(self, new_state: ConnectionState, **status_kwargs) -> None:
        with self._state_lock:
            if self._state == new_state and not status_kwargs:
                return
            self._state = new_state
        if self.on_status is not None:
            status_kwargs.setdefault("peer", self._peer)
            status_kwargs.setdefault("place", self._place)
            self.on_status(
                StatusEvent(
                    state=new_state,
                    target=self._name,
                    host=self._host,
                    port=self._port,
                    **status_kwargs,
                )
            )

    def _close_socket(self) -> None:
        with self._sock_lock:
            if self._sock is None:
                return
            if self._note_progress_locked() and not self._stop_event.is_set():
                # Discard what is stuck instead of letting the OS go on retrying it
                # after close: a shot sent again on the next connection must not
                # turn up from this one as well.
                try:
                    self._sock.setsockopt(
                        socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
                    )
                except OSError:
                    pass
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _try_connect(self) -> bool:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(5.0)
        _tune_socket(s)
        try:
            # The host is looked up on every attempt, so a name like
            # "mac.local" follows the sim from home Wi-Fi to the Pi's hotspot.
            s.connect((self._host, self._port))
        except OSError as e:
            try:
                s.close()
            except OSError:
                pass
            # Once per reason: an absent sim fails the same way every time.
            if str(e) != self._last_connect_error:
                self._last_connect_error = str(e)
                logger.info("[%s] connect failed: %s", self._name, e)
            return False
        self._last_connect_error = ""
        with self._sock_lock:
            self._sock = s
            self._sent_bytes = self._departed_bytes = self._arrived_bytes = 0
            self._refused = False
        # Some protocols (e.g. OpenGolfSim) want a hello/device-ready frame.
        hello = self._codec.on_connect_bytes()
        if hello is not None:
            try:
                self.send_raw(hello)
            except OSError as e:
                logger.info("[%s] on-connect send failed: %s", self._name, e)
        return True

    def _backoff_for_attempt(self, attempt: int) -> float:
        if attempt >= AWAY_AFTER_ATTEMPTS:
            return self._away_retry_s
        idx = min(attempt, len(self._backoff) - 1)
        return self._backoff[idx]

    def _connection_loop(self) -> None:
        attempt = 0
        last_report = None
        while not self._stop_event.is_set():
            reconnect_reason = ""
            if attempt < AWAY_AFTER_ATTEMPTS:
                # An away sim keeps its waiting state through each quick try,
                # rather than flipping (and reporting) twice per attempt.
                self._set_state(ConnectionState.CONNECTING)
            if self._try_connect():
                attempt = 0
                last_report = None
                self._away = False
                self._was_connected = True
                self._peer = ""  # whoever answers this connection names itself afresh
                self._place = ""
                self._set_state(ConnectionState.CONNECTED)
                self._flush_pending()
                reconnect_reason = self._recv_loop()
                self._close_socket()
                self._settle_in_flight()
                if self._stop_event.is_set():
                    break
                # Connection dropped — fall through to reconnect
            wait = self._backoff_for_attempt(attempt)
            # Until the first successful connection, report CONNECTING during the
            # retry backoff; RECONNECT_BACKOFF ("reconnecting") is reserved for a
            # connection that was once established and then lost, so we never
            # imply a connection that never happened.
            backoff_state = (
                ConnectionState.RECONNECT_BACKOFF
                if self._was_connected
                else ConnectionState.CONNECTING
            )
            # Tell the screen and the log when something changed, not every try.
            away = attempt >= AWAY_AFTER_ATTEMPTS
            self._away = away
            report = (backoff_state, wait, reconnect_reason, away)
            if report != last_report:
                last_report = report
                self._set_state(
                    backoff_state,
                    attempt=attempt + 1,
                    next_retry_in_s=wait,
                    message=reconnect_reason,
                    away=away,
                )
            attempt += 1
            self._drop_expired_pending()
            with self._shot_lock:
                shot_waiting = self._pending is not None
            if shot_waiting and attempt > 1:
                # A shot is waiting: keep trying at the shortest interval.
                wait = self._backoff[0]
            self._wake.wait(timeout=wait)
            self._wake.clear()

    def _dispatch(self, event: InboundEvent) -> None:
        if self.on_inbound is None:
            return
        try:
            self.on_inbound(event)
        except Exception:  # pylint: disable=broad-except
            logger.exception("[%s] on_inbound raised", self._name)

    def _recv_loop(self) -> str:
        buffer = bytearray()
        while not self._stop_event.is_set():
            with self._sock_lock:
                sock = self._sock
            if sock is None:
                return "local socket unavailable"
            # A shot can be held just as the connection comes up, after the flush
            # that follows connecting: don't leave it for the next reconnect.
            self._flush_pending()
            if self._shot_never_left():
                return f"a shot could not be sent within {SHOT_DEPARTURE_TIMEOUT_S:g} s"
            sock.settimeout(0.2)
            try:
                data = sock.recv(4096)
            except socket.timeout:
                continue
            except OSError as error:
                self._note_refused(error)
                return f"receive failed: {type(error).__name__}: {error}"
            if not data:
                return "peer closed connection (EOF)"
            buffer.extend(data)
            # Drain every complete JSON object currently in the buffer.
            while True:
                end = find_json_end(bytes(buffer))
                if end is None:
                    break
                chunk = bytes(buffer[:end])
                del buffer[:end]
                if _LOG_RAW_FRAMES:
                    logger.info("[%s] raw ← %s", self._name, chunk.decode("utf-8", "replace"))
                try:
                    events = self._codec.parse_inbound(chunk)
                except ValueError as e:
                    logger.warning("[%s] dropping malformed frame: %s", self._name, e)
                    continue
                for event in events:
                    if isinstance(event, PeerInfo):
                        # the sim named itself: show that instead of the protocol name
                        if event.name != self._peer or event.place != self._place:
                            self._peer = event.name
                            self._place = event.place
                            self._set_state(self.state, peer=event.name, place=event.place)
                            # It just named itself: tell it our club and player now
                            # (the heartbeat carries them), not at the next beat.
                            self._send_heartbeat()
                        continue
                    self._note_shot_reply(event)
                    self._dispatch(event)
            # Drained all complete frames; if the incomplete remainder has grown
            # past the cap, the peer never closed a frame — drop it and resync.
            if len(buffer) > _MAX_FRAME_BYTES:
                logger.warning(
                    "[%s] inbound buffer exceeded %d bytes with no complete frame; resetting",
                    self._name,
                    _MAX_FRAME_BYTES,
                )
                buffer.clear()
        return "client stopped"
