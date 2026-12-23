"""Shot delivery across dropped links and network switches.

When the Pi moves between home Wi-Fi and its own hotspot, or the sim's machine
does, the TCP link to the sim dies, sometimes without a FIN. These tests run a
small Open Connect sim on a real socket and check that a shot taken in that
window still arrives once, that a slow reply never sends it twice, and that a
shot the sim did not get is reported.
"""

# pylint: disable=protected-access
import json
import socket
import struct
import threading
import time

import pytest

from openflight.clubs import ClubType
from openflight.gspro.codec import GSProCodec
from openflight.sim import transport as transport_mod
from openflight.sim.transport import TcpSimClient
from openflight.sim.types import ConnectionState, ResolvedShot, ShotAck


def _resolved(n=7) -> ResolvedShot:
    return ResolvedShot(
        shot_number=n,
        ball_speed_mph=140.0,
        vla=12.0,
        hla=0.0,
        total_spin_rpm=2500.0,
        spin_axis_deg=0.0,
        back_spin_rpm=2500.0,
        side_spin_rpm=0.0,
        carry_yards=255.0,
        club_path_deg=0.0,
        club=ClubType.DRIVER,
        club_speed_mph=None,
        provenance={},
    )


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class ScriptedSim:
    """An Open Connect sim on a real socket.

    ``reply_after_s``: how long a shot's reply takes.
    ``name``: sent in every reply's Simulator field (Open-Birdie does this).
    ``ack_on``: which connections (0-based) ack shots; a connection that
    doesn't ack stays silent but open, like a peer that left the network.
    """

    def __init__(
        self,
        port=0,
        name="Open-Birdie",
        ack_on=lambda conn_index: True,
        greet=True,
        ack_heartbeats=True,
        reply_after_s=0.0,
    ):
        self.reply_after_s = reply_after_s
        self.name = name
        self.ack_on = ack_on
        self.greet = greet
        self.ack_heartbeats = ack_heartbeats
        self.shots = []  # (connection index, ShotNumber)
        self.connections = 0
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", port))
        self._listener.listen(4)
        self._listener.settimeout(0.1)
        self.port = self._listener.getsockname()[1]
        self._stop = threading.Event()
        self._socks = []
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def _reply(self, sock, obj):
        if self.name:
            obj = {**obj, "Simulator": self.name}
        try:
            sock.sendall(json.dumps(obj).encode())
        except OSError:
            pass

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                sock, _ = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            index = self.connections
            self.connections += 1
            self._socks.append(sock)
            threading.Thread(target=self._serve, args=(sock, index), daemon=True).start()

    def _serve(self, sock, index):
        sock.settimeout(0.1)
        if self.greet:
            self._reply(
                sock,
                {"Code": 201, "Message": "GSPro Player Information", "Player": {"Handed": "RH"}},
            )
        buf = b""
        while not self._stop.is_set():
            try:
                chunk = sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            if not chunk:
                return
            buf += chunk
            while True:
                end = transport_mod.find_json_end(buf)
                if end is None:
                    break
                msg = json.loads(buf[:end])
                buf = buf[end:]
                opts = msg.get("ShotDataOptions", {})
                if opts.get("IsHeartBeat"):
                    if self.ack_heartbeats and self.ack_on(index):
                        self._reply(sock, {"Code": 200, "Message": "Heartbeat OK"})
                    continue
                self.shots.append((index, msg["ShotNumber"]))
                if self.ack_on(index):
                    reply = (sock, {"Code": 200, "Message": "Shot received successfully"})
                    if self.reply_after_s:
                        threading.Timer(self.reply_after_s, self._reply, reply).start()
                    else:
                        self._reply(*reply)

    def stop(self):
        self._stop.set()
        for s in self._socks:
            try:
                s.close()
            except OSError:
                pass
        self._listener.close()
        self._thread.join(timeout=2)


@pytest.fixture
def fast_timeouts(monkeypatch):
    monkeypatch.setattr(transport_mod, "SHOT_DEPARTURE_TIMEOUT_S", 0.4)
    monkeypatch.setattr(transport_mod, "SHOT_REPLY_WAIT_S", 5.0)
    monkeypatch.setattr(transport_mod, "PENDING_SHOT_TTL_S", 5.0)


class DeadLink:
    """Makes the first connection a dead one from ``cut()`` on: what is sent then
    never reaches the sim.

    ``left``: whether it got off this computer (the sim's end is gone) or not
    (our own network is). Checked against real packet loss with iptables when
    this was written; that needs root, so it is not a test.
    """

    def __init__(self, client, monkeypatch, left):
        self._client = client
        self._cut_sock = None
        self._cut_at = 0
        real_send = client._send

        def send(data, item=None):
            if self._cut_sock is None or client._sock is not self._cut_sock:
                real_send(data, item)
                return
            client._sent_bytes += len(data)
            if item is not None:
                item.end_offset = client._sent_bytes

        def queued(sock):
            stuck = client._sent_bytes - self._cut_at if sock is self._cut_sock else 0
            return stuck, 0 if left else stuck

        monkeypatch.setattr(client, "_send", send)
        monkeypatch.setattr(transport_mod, "_queued_bytes", queued)

    def cut(self):
        self._cut_at = self._client._sent_bytes
        self._cut_sock = self._client._sock


def _client(port, **kw):
    kw.setdefault("backoff_seconds", (0.05, 0.1, 0.2))
    return TcpSimClient("127.0.0.1", port, GSProCodec(), heartbeat_interval_s=60, **kw)


def _until(predicate, timeout=4.0):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def _shot_bytes(client, n=7):
    return client._codec.build_shot(_resolved(n))  # pylint: disable=protected-access


def test_connected_shot_goes_out_now_and_reports_once(fast_timeouts):
    sim = ScriptedSim()
    client = _client(sim.port)
    delivered = []
    client.start()
    try:
        assert _until(lambda: client.peer == "Open-Birdie")
        assert client.deliver(_shot_bytes(client), on_delivered=lambda: delivered.append(1))
        assert _until(lambda: sim.shots == [(0, 7)])
        assert _until(lambda: not client.has_pending_shot)
        time.sleep(0.6)  # past the ack timeout: nothing more happens
        assert sim.shots == [(0, 7)] and sim.connections == 1 and delivered == [1]
    finally:
        client.stop()
        sim.stop()


def test_shot_taken_while_sim_unreachable_arrives_when_it_comes_up(fast_timeouts):
    port = _free_port()
    client = _client(port, backoff_seconds=(0.05, 1.0, 3.0))
    delivered = []
    client.start()
    sim = None
    try:
        time.sleep(0.3)  # a few failed attempts; backoff now long
        assert client.state != ConnectionState.CONNECTED
        assert not client.deliver(_shot_bytes(client), on_delivered=lambda: delivered.append(1))
        assert delivered == []
        sim = ScriptedSim(port=port)  # the network came back
        # A waiting shot keeps retries at the shortest interval, not 3 s.
        assert _until(lambda: sim.shots == [(0, 7)], timeout=1.5)
        assert delivered == [1]
        assert _until(lambda: not client.has_pending_shot)
    finally:
        client.stop()
        if sim:
            sim.stop()


def test_a_slow_reply_never_sends_the_shot_again(fast_timeouts):
    """GSPro taking over 2 s to reply used to get the same shot 4 times in 7.5 s."""
    sim = ScriptedSim(name="", greet=False)
    client = _client(sim.port)
    problems = []
    client.start()
    try:
        assert _until(client.is_connected)
        client.deliver(_shot_bytes(client, 1))
        assert _until(lambda: not client.has_pending_shot)  # it is known to reply now
        sim.reply_after_s = 1.5
        client.deliver(_shot_bytes(client, 2), on_problem=problems.append)
        assert _until(lambda: not client.has_pending_shot)
        assert sim.shots == [(0, 1), (0, 2)]
        assert sim.connections == 1 and problems == []
    finally:
        client.stop()
        sim.stop()


def test_a_shot_that_never_left_is_sent_again_once(fast_timeouts, monkeypatch):
    sim = ScriptedSim()
    client = _client(sim.port)
    link = DeadLink(client, monkeypatch, left=False)
    delivered = []
    problems = []
    statuses = []
    client.on_status = statuses.append
    client.start()
    try:
        assert _until(lambda: client.peer == "Open-Birdie")
        link.cut()
        assert client.deliver(
            _shot_bytes(client),
            on_delivered=lambda: delivered.append(1),
            on_problem=problems.append,
        )
        assert _until(lambda: sim.shots == [(1, 7)])
        assert _until(lambda: not client.has_pending_shot)
        time.sleep(0.6)
        assert sim.shots == [(1, 7)]
        assert delivered == [1] and problems == []  # the UI hears about it once
        assert any("could not be sent" in (s.message or "") for s in statuses)
    finally:
        client.stop()
        sim.stop()


def test_a_shot_with_no_receipt_is_not_repeated(fast_timeouts, monkeypatch):
    """Only the way back may have failed: the sim could have played it."""
    sim = ScriptedSim()
    client = _client(sim.port)
    link = DeadLink(client, monkeypatch, left=True)
    problems = []
    client.start()
    try:
        assert _until(lambda: client.peer == "Open-Birdie")
        link.cut()
        client.deliver(_shot_bytes(client), on_problem=problems.append)
        client._close_socket()  # as TCP does after _USER_TIMEOUT_MS
        assert _until(lambda: problems == [transport_mod.SHOT_UNCONFIRMED])
        assert _until(lambda: sim.connections == 2)
        time.sleep(0.3)
        assert sim.shots == [] and not client.has_pending_shot
    finally:
        client.stop()
        sim.stop()


def test_a_shot_the_other_computer_refused_is_sent_again(fast_timeouts, monkeypatch):
    sim = ScriptedSim()
    client = _client(sim.port)
    link = DeadLink(client, monkeypatch, left=True)
    problems = []
    client.start()
    try:
        assert _until(lambda: client.peer == "Open-Birdie")
        link.cut()
        client.deliver(_shot_bytes(client), on_problem=problems.append)
        # A real reset of the connection.
        sim._socks[0].setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        sim._socks[0].close()
        assert _until(lambda: sim.shots == [(1, 7)])
        assert problems == []
    finally:
        client.stop()
        sim.stop()


def test_a_heartbeat_lost_after_the_shot_does_not_send_the_shot_again(fast_timeouts, monkeypatch):
    sim = ScriptedSim(ack_on=lambda i: i >= 1)  # got the shot, never answered it
    client = _client(sim.port)
    link = DeadLink(client, monkeypatch, left=False)
    problems = []
    client.start()
    try:
        assert _until(lambda: client.peer == "Open-Birdie")
        client.deliver(_shot_bytes(client), on_problem=problems.append)
        assert _until(lambda: sim.shots == [(0, 7)])
        link.cut()
        client.send_raw(b"{}")  # stuck behind it
        client._close_socket()
        assert _until(lambda: problems == [transport_mod.SHOT_UNCONFIRMED])
        assert _until(lambda: sim.connections == 2)
        time.sleep(0.3)
        assert sim.shots == [(0, 7)]
    finally:
        client.stop()
        sim.stop()


def test_a_shot_the_sim_got_but_never_confirmed_is_reported_not_repeated(fast_timeouts):
    """The sim stops just after taking the shot: it may or may not have played it."""
    sim = ScriptedSim(ack_on=lambda i: i >= 1)
    client = _client(sim.port)
    problems = []
    client.start()
    try:
        assert _until(lambda: client.peer == "Open-Birdie")
        client.deliver(_shot_bytes(client), on_problem=problems.append)
        assert _until(lambda: sim.shots == [(0, 7)])
        sim._socks[0].shutdown(socket.SHUT_RDWR)
        assert _until(lambda: sim.connections == 2)
        assert _until(lambda: problems == [transport_mod.SHOT_UNCONFIRMED])
        time.sleep(0.3)
        assert sim.shots == [(0, 7)] and not client.has_pending_shot
    finally:
        client.stop()
        sim.stop()


@pytest.mark.parametrize("name", ["Open-Birdie", ""])
def test_no_reply_is_reported_from_the_first_shot(fast_timeouts, monkeypatch, name):
    """Also from GSPro, which never names itself, frozen since before we connected."""
    monkeypatch.setattr(transport_mod, "SHOT_REPLY_WAIT_S", 0.5)
    sim = ScriptedSim(name=name, ack_on=lambda i: False)
    client = _client(sim.port)
    problems = []
    client.start()
    try:
        assert _until(lambda: client.is_connected())
        client.deliver(_shot_bytes(client), on_problem=problems.append)
        assert _until(lambda: problems == [transport_mod.SHOT_UNCONFIRMED])
        assert sim.shots == [(0, 7)] and sim.connections == 1
    finally:
        client.stop()
        sim.stop()


def test_a_refused_shot_is_answered_and_not_repeated(fast_timeouts):
    sim = ScriptedSim(ack_on=lambda i: False)
    client = _client(sim.port)
    problems = []
    events = []
    client.on_inbound = events.append
    client.start()
    try:
        assert _until(lambda: client.peer == "Open-Birdie")
        client.deliver(_shot_bytes(client), on_problem=problems.append)
        assert _until(lambda: sim.shots == [(0, 7)])
        sim._reply(sim._socks[0], {"Code": 501, "Message": "Bad format"})
        assert _until(lambda: not client.has_pending_shot)
        assert problems == [transport_mod.SHOT_REFUSED]
        assert events[-1].since_shot_s is not None
    finally:
        client.stop()
        sim.stop()


def test_the_os_knows_what_the_other_computer_has_not_received():
    """The real check, on a real socket: a full receiver leaves bytes unconfirmed."""
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    sender = socket.create_connection(listener.getsockname())
    receiver, _ = listener.accept()
    try:
        if transport_mod._queued_bytes(sender) is None:
            pytest.skip("this OS can't say")
        sender.sendall(b"shot")
        assert _until(lambda: transport_mod._queued_bytes(sender) == (0, 0))
        sender.setblocking(False)
        with pytest.raises(BlockingIOError):
            while True:
                sender.send(b"x" * 65536)
        unconfirmed, unsent = transport_mod._queued_bytes(sender)
        assert unconfirmed >= unsent > 0  # no room at the other end, so it stays here
    finally:
        for sock in (sender, receiver, listener):
            sock.close()


def test_replies_are_timed_whatever_they_say(fast_timeouts):
    client = _client(1)
    now = time.monotonic()
    # Two shots out: the reply is to the first, not the one sent just now.
    client._in_flight.append(transport_mod._Outgoing(b"{}", deadline=now + 5, sent_at=now - 1.5))

    client._last_shot_at = now
    heartbeat = ShotAck(message="Heartbeat OK")
    client._note_shot_reply(heartbeat)
    assert client.has_pending_shot  # not taken for an answer, but timed for the log
    assert heartbeat.since_shot_s == pytest.approx(1.5, abs=0.2)

    client._note_shot_reply(ShotAck(message="Any other wording"))
    assert not client.has_pending_shot

    idle = ShotAck(message="Heartbeat OK")
    client._note_shot_reply(idle)
    assert idle.since_shot_s is None


def test_a_shot_held_just_as_the_link_comes_up_still_goes_out(fast_timeouts):
    """It used to sit there until the next reconnect, or be given up unseen."""
    sim = ScriptedSim()
    client = _client(sim.port)
    client.start()
    try:
        assert _until(lambda: client.peer == "Open-Birdie")
        client._hold(transport_mod._Outgoing(_shot_bytes(client), deadline=time.monotonic() + 5))
        assert _until(lambda: sim.shots == [(0, 7)])
    finally:
        client.stop()
        sim.stop()


def test_sim_that_never_acks_is_not_resent_or_dropped(fast_timeouts):
    sim = ScriptedSim(name="", greet=False, ack_on=lambda i: False)
    client = _client(sim.port)
    client.start()
    try:
        assert _until(lambda: client.is_connected())
        time.sleep(0.2)
        assert client.deliver(_shot_bytes(client))
        time.sleep(1.0)
        assert sim.shots == [(0, 7)]
        assert sim.connections == 1
        assert client.is_connected()
    finally:
        client.stop()
        sim.stop()


def test_heartbeat_reply_is_not_mistaken_for_a_shot_ack(fast_timeouts):
    client = _client(1)
    with client._shot_lock:  # pylint: disable=protected-access
        client._in_flight.append(transport_mod._Outgoing(b"{}", deadline=time.monotonic() + 5))

    client._note_shot_reply(ShotAck(ok=True, message="Heartbeat OK"))  # pylint: disable=protected-access
    assert client.has_pending_shot
    client._note_shot_reply(ShotAck(ok=True, message="Shot received successfully"))  # pylint: disable=protected-access
    assert not client.has_pending_shot


def test_held_shot_that_waits_too_long_is_dropped(monkeypatch):
    monkeypatch.setattr(transport_mod, "PENDING_SHOT_TTL_S", 0.2)
    port = _free_port()
    client = _client(port)
    delivered = []
    problems = []
    client.start()
    sim = None
    try:
        assert not client.deliver(
            _shot_bytes(client),
            on_delivered=lambda: delivered.append(1),
            on_problem=problems.append,
        )
        time.sleep(0.4)
        sim = ScriptedSim(port=port)
        assert _until(lambda: client.is_connected())
        time.sleep(0.3)
        assert sim.shots == [] and delivered == []
        assert problems == [transport_mod.SHOT_EXPIRED]
        assert not client.has_pending_shot
    finally:
        client.stop()
        if sim:
            sim.stop()


def test_newer_held_shot_replaces_an_older_one(fast_timeouts):
    port = _free_port()
    client = _client(port, backoff_seconds=(0.05,))
    client.start()
    sim = None
    try:
        time.sleep(0.1)
        problems = []
        for n in (1, 2):
            assert not client.deliver(
                _shot_bytes(client, n), on_problem=lambda why, n=n: problems.append((n, why))
            )
        assert problems == [(1, transport_mod.SHOT_REPLACED)]
        sim = ScriptedSim(port=port)
        assert _until(lambda: sim.shots == [(0, 2)], timeout=2.0)
        time.sleep(0.3)
        assert sim.shots == [(0, 2)]
    finally:
        client.stop()
        if sim:
            sim.stop()


def test_a_shot_waiting_at_shutdown_is_accounted_for(fast_timeouts):
    client = _client(_free_port())
    problems = []
    client.start()
    client.deliver(_shot_bytes(client), on_problem=problems.append)
    client.stop()
    client.deliver(_shot_bytes(client), on_problem=problems.append)  # finished just after

    assert problems == [transport_mod.SHOT_STOPPED] * 2
    assert not client.has_pending_shot


def test_stop_wakes_a_long_backoff_promptly():
    client = _client(_free_port(), backoff_seconds=(30.0,))
    client.start()
    time.sleep(0.2)
    started = time.time()
    client.stop()
    assert time.time() - started < 1.5
