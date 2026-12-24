"""IWR6843 serial driver — the host side of the L3-dump firmware contract.

Firmware v3+ speaks a SINGLE UART (the CP2105 Enhanced interface) at
1,041,667 baud for both CLI commands and the binary dump; the dump is framed
by its "ILD1" magic plus the header-declared length, so CLI echo and payload
can share the pipe. Hardware-validated 2026-07-13 at 100% of wire rate.

Gotchas baked in (each cost a debugging session):
- DTR/RTS must be held low on open (TI EVMs tie them to reset/boot mode).
- One serial handle only — two handles on one tty steal each other's bytes.
- A dump that goes quiet has lost bytes, it is not late: the reader gives up
  on it after ``STALL_TOLERANCE_S`` so the radar can take the next swing.
"""

from __future__ import annotations

import glob
import logging
import termios
import time

import serial

from openflight.iwr6843.dump import HEADER, MAGIC, parse_header, payload_nbytes

BAUD = 1_041_667
_PORT_GLOBS = ("/dev/ttyUSB*", "/dev/tty.SLAB_USBtoUART*")
# How long a dump may go silent before the read gives up on it.
#
# The firmware sends a dump as one blocking write with no flow control, so a
# byte that is not on the wire is lost, not late. Recorder sessions
# 2026-11-10..19 (1096 complete dumps, 42 short):
# - Every short dump with a logged duration (41) ended when a full one would
#   have, to 0.01 s; the reader then sat out the old 4 s tolerance (4.2 s with
#   the port's 0.3 s read timeout), so the radar took no swing for 6.6 s
#   (8.5 s on the club profile).
# - The only silence inside a complete dump is between the command echo and
#   the header (post-trigger frames, sensor stop, temperature read): 0.06 s.
#   1073 dumps finished within 0.07 s of pure wire time. The other 23 ran up
#   to 1.47 s over, but the radar's own clock in the header puts each of them
#   at the header within 3 ms of schedule: that time went after the payload
#   (the RF restart, which ``_wait_for_dump_cli_ready`` waits for, not this).
# - The firmware itself abandons the dump if the post-trigger frames take
#   250 ms (``l3_freezeHwaAfterPostFrames``).
# 1.0 s is four times that limit; a short dump now costs 1.2 s, not 4.2 s.
STALL_TOLERANCE_S = 1.0
# How long a TI may send nothing at all, not even the command's echo, before a
# dump is given up on. It echoes in milliseconds unless its RF restart after the
# last dump runs long (up to 1.47 s, above). A TI without its firmware running
# never answers, and the full 40 s kept the kiosk off Ready on every such swing.
SILENT_TOLERANCE_S = 3.0

# What a handle whose USB dropped raises. pyserial's own SerialException is an
# OSError, but flushing its input (the first thing every command does) raises
# termios.error, which is not.
PORT_GONE_ERRORS = (OSError, termios.error)

logger = logging.getLogger(__name__)


def open_port(port: str, baud: int = BAUD, timeout: float = 0.3) -> serial.Serial:
    """DTR/RTS-safe serial open."""
    ser = serial.Serial()
    ser.port, ser.baudrate, ser.timeout = port, baud, timeout
    ser.dtr = False
    ser.rts = False
    ser.open()
    return ser


class IWR6843Radar:
    """CLI + dump transport for the custom L3-dump firmware."""

    def __init__(self, port: str | None = None, baud: int = BAUD):
        if port is None:
            port = self.detect_port(baud)
            if port is None:
                raise RuntimeError("no IWR6843 CLI found — board on, flashed, single-port fw?")
        self.port = port
        self.baud = baud
        self.ser = open_port(port, baud)

    def reopen(self, *, window_s: float = 0.6) -> bool:
        """Open the TI's port again after its USB dropped; False while it is not back.

        The old handle stays dead when the port returns, and the port can return
        under another name: the one it had is tried first.
        """
        try:
            self.close()
        except PORT_GONE_ERRORS:
            pass
        baud = getattr(self, "baud", BAUD)
        port = self.detect_port(baud, window_s=window_s, prefer=self.port)
        if port is None:
            return False
        self.ser = open_port(port, baud)
        self.port = port
        return True

    @staticmethod
    def detect_port(
        baud: int = BAUD, *, window_s: float = 1.5, prefer: str | None = None
    ) -> str | None:
        """First serial port whose CLI answers `help` with our commands.

        ``prefer`` is tried first (the port the TI answered on before), and
        ``window_s`` is how long a silent port is listened to. A port that
        vanishes or errors mid-probe (a USB dropout) is skipped, never raised.
        """
        candidates: list[str] = []
        for pattern in _PORT_GLOBS:
            candidates.extend(sorted(glob.glob(pattern)))
        if prefer in candidates:
            candidates.remove(prefer)
            candidates.insert(0, prefer)
        for cand in candidates:
            try:
                ser = open_port(cand, baud)
            except (OSError, serial.SerialException):
                continue
            resp = b""
            try:
                ser.reset_input_buffer()
                ser.write(b"help\n")
                deadline = time.time() + window_s
                while time.time() < deadline and b"sensorStart" not in resp:
                    resp += ser.read(512)
            except PORT_GONE_ERRORS:
                continue
            finally:
                try:
                    ser.close()
                except (OSError, serial.SerialException):
                    pass
            if b"sensorStart" in resp:
                return cand
        return None

    def cmd(self, line: str, window: float = 1.5) -> str:
        """Send one CLI line; collect the response until Done/Error/timeout."""
        self.ser.reset_input_buffer()
        self.ser.write((line + "\n").encode())
        resp = b""
        deadline = time.time() + window
        while time.time() < deadline:
            resp += self.ser.read(512)
            if b"Done" in resp or b"Error" in resp:
                break
        return resp.decode(errors="replace")

    def drain_stale_output(
        self,
        *,
        max_wait_s: float = 10.0,
        initial_quiet_s: float = 0.25,
        stream_quiet_s: float = 4.25,
    ) -> int:
        """Drain an abandoned binary dump before sending configuration commands.

        If a host process exits during ``l3dump``, the firmware can still be
        writing the old payload through the CP2105. Commands sent into that
        stream are not safe to associate with their responses. Once bytes are
        observed, tolerate the bridge's known multi-second stalls before
        declaring the stream quiet.
        """
        drained = 0
        saw_data = False
        start = time.monotonic()
        last_data = start
        while time.monotonic() - start < max_wait_s:
            waiting = self.ser.in_waiting
            if waiting:
                chunk = self.ser.read(min(waiting, 4096))
                if chunk:
                    drained += len(chunk)
                    saw_data = True
                    last_data = time.monotonic()
                    continue
            quiet_s = stream_quiet_s if saw_data else initial_quiet_s
            if time.monotonic() - last_data >= quiet_s:
                break
            time.sleep(0.01)
        if drained:
            logger.warning(
                "[IWR6843] Drained %d stale UART bytes before configuration",
                drained,
            )
        return drained

    @staticmethod
    def _require_done(command: str, response: str) -> None:
        if "Error" in response:
            raise RuntimeError(f"config rejected: {command!r}: {response.strip()}")
        if "Done" not in response:
            raise RuntimeError(
                f"IWR6843 did not acknowledge {command!r}; "
                "the firmware may be wedged (press RESET and retry)"
            )

    def send_config(self, cfg_path: str) -> None:
        """Stop and flush old state, then stream the cfg; raise on Error.

        The firmware's geometry guard rejects a cfg whose loops/samples don't
        match the flashed build — that surfaces here as RuntimeError.
        """
        self.drain_stale_output()
        self._require_done("sensorStop", self.cmd("sensorStop", 3.0))
        self._require_done("flushCfg", self.cmd("flushCfg", 1.5))
        with open(cfg_path, encoding="utf-8") as cfg:
            for rawline in cfg:
                line = rawline.strip()
                if not line or line.startswith("%"):
                    continue
                # The driver owns the lifecycle commands so every config gets
                # the required stop/flush ordering without sending duplicates.
                if line in {"sensorStop", "flushCfg"}:
                    continue
                window = 6.0 if line.startswith("sensorStart") else 1.5
                resp = self.cmd(line, window)
                self._require_done(line, resp)
        deadline = time.monotonic() + 6.0
        health = ""
        while time.monotonic() < deadline:
            health = self.stats()
            self._require_done("stats", health)
            if "active=1" in health:
                break
            time.sleep(0.1)
        else:
            raise RuntimeError(f"IWR6843 did not enter active capture mode: {health.strip()}")

    def read_dump(
        self,
        timeout_s: float = 40.0,
        stall_tolerance_s: float = STALL_TOLERANCE_S,
        silent_tolerance_s: float = SILENT_TOLERANCE_S,
    ) -> bytes:
        """Fire `l3dump` and return one dump: complete, or what arrived of it.

        Syncs on the ILD1 magic past the CLI echo and sizes the read from the
        dump's own header, so any firmware geometry works. A dump that goes
        silent for ``stall_tolerance_s`` before its declared size is returned
        short (see ``STALL_TOLERANCE_S``), and one that never starts empty
        (``SILENT_TOLERANCE_S``).
        """
        self.ser.reset_input_buffer()
        self.ser.write(b"l3dump\n")
        buf = bytearray()
        expected: int | None = None
        start = time.time()
        last = start
        while time.time() - start < timeout_s:
            waiting = self.ser.in_waiting
            chunk = self.ser.read(waiting if waiting else 1)
            if chunk:
                buf.extend(chunk)
                last = time.time()
            elif time.time() - last > (stall_tolerance_s if buf else silent_tolerance_s):
                break
            if expected is None:
                idx = buf.find(MAGIC)
                if idx >= 0 and len(buf) - idx >= HEADER.size:
                    del buf[:idx]
                    try:
                        metadata = parse_header(buf)
                        expected = metadata["header_nbytes"] + payload_nbytes(metadata, buf)
                    except ValueError:
                        expected = None
            elif len(buf) >= expected:
                break
        if expected is None:
            return bytes(buf)

        payload = bytes(buf[:expected])
        if len(payload) == expected:
            # The binary payload can finish just before the CLI handler returns.
            # Wait for its trailing Done before another command can be consumed
            # by the firmware while it is still completing dump/restart work.
            elapsed = time.time() - start
            trailer = self._wait_for_dump_cli_ready(
                buf[expected:], timeout_s=min(1.0, max(0.0, timeout_s - elapsed))
            )
            if b"Error" in trailer:
                raise RuntimeError(
                    f"IWR6843 dump completed but firmware restart failed: "
                    f"{trailer.decode(errors='replace').strip()}"
                )
        return payload

    def _wait_for_dump_cli_ready(self, initial: bytes, *, timeout_s: float) -> bytes:
        """Consume the dump handler's trailing response before reusing the CLI."""
        response = bytearray(initial)
        deadline = time.monotonic() + timeout_s
        while b"Done" not in response and b"Error" not in response:
            if time.monotonic() >= deadline:
                break
            waiting = self.ser.in_waiting
            chunk = self.ser.read(waiting if waiting else 1)
            if chunk:
                response.extend(chunk)
        return bytes(response)

    def stats(self) -> str:
        """Firmware health line (frames/wraps/active/calib/rf_faults)."""
        return self.cmd("stats", 2.0)

    def stop_sensor(self) -> None:
        """Stop capture and verify the firmware returned to its idle CLI state."""
        self._require_done("sensorStop", self.cmd("sensorStop", 3.0))
        health = self.stats()
        self._require_done("stats", health)
        if "active=0" not in health:
            raise RuntimeError(f"IWR6843 remained active after sensorStop: {health.strip()}")

    def close(self) -> None:
        """Release the serial port."""
        self.ser.close()

    def __enter__(self) -> "IWR6843Radar":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
