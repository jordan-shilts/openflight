"""GPIO-triggered IWR6843 L3 capture and OPS-shot correlation."""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from openflight.durable import sync_soon
from openflight.gpio_factory import ensure_lgpio_pin_factory
from openflight.iwr6843.driver import PORT_GONE_ERRORS, IWR6843Radar
from openflight.iwr6843.dump import HEADER, parse_header, payload_nbytes
from openflight.measuring_status import MEASURING, OFFLINE, READY

logger = logging.getLogger(__name__)

_GRACEFUL_DUMP_SHUTDOWN_S = 12.0


def tx_order_from_config(config_path: str | Path) -> str:
    """Infer the vertical physical TX order from chirp masks in a cfg."""
    masks = []
    with Path(config_path).open(encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if line.startswith("chirpCfg"):
                masks.append(line.rsplit(maxsplit=1)[-1])
    if masks == ["1", "4"]:
        return "normal"
    if masks == ["4", "1"]:
        return "reversed"
    if masks == ["1", "2", "4"]:
        return "normal"
    raise ValueError(f"IWR6843 config must contain chirp TX masks 1/4, 4/1, or 1/2/4, got {masks}")


@dataclass(frozen=True)
class IWR6843Capture:
    """One GPIO edge and its completed L3 dump."""

    sequence: int
    trigger_timestamp: float
    completed_timestamp: float
    dump_duration_s: float
    raw: bytes | None
    path: Path | None
    error: str | None = None
    temperature_report: dict[str, int] | None = None
    # ``time.monotonic()`` at the edge. The wall stamp above is taken once, at
    # the edge, and only labels the swing; every wait and age is timed on this.
    trigger_monotonic: float | None = None

    @property
    def valid(self) -> bool:
        """Whether a complete dump was captured."""
        return self.raw is not None and self.error is None


# Edges closer than this on the monotonic clock are one strike ringing.
DEBOUNCE_S = 0.1
# Wall minus monotonic moving by more than this between two edges: the clock
# was stepped (a client time, NTP).
CLOCK_STEP_S = 1.0

# Failed dumps in a row before the monitor asks the TI whether it lost its setup.
FAILED_DUMPS_TO_CHECK = 2
# While a started TI is lost (silent mid-session, the kiosk asking for RESET),
# how often the capture thread asks it ``stats``: a RESET is then found and the
# config sent within about a second, not at the next swing.
LOST_PROBE_S = 0.25
# While the TI's port itself is gone (its USB dropped), how often it is looked for.
REOPEN_EVERY_S = 2.0


class IWR6843CaptureMonitor:
    """Capture TI rolling-buffer dumps on the same sound edge used by OPS.

    The GPIO callback only timestamps and queues the edge. Serial transfer is
    handled on a dedicated thread because one 768 KiB dump takes several
    seconds at the firmware UART rate.
    """

    def __init__(
        self,
        *,
        config_path: str | Path,
        output_dir: str | Path,
        port: str | None = None,
        gpio_pin: int = 17,
        radar: IWR6843Radar | None = None,
        button_factory: Callable | None = None,
        match_tolerance_s: float = 0.75,
        save_dumps: bool = False,
        trigger_observers: list[Callable[[float], None]] | None = None,
        status_callback: Callable[[str], None] | None = None,
    ):
        """``status_callback`` hears whether a swing now gets a TI capture.

        It is called with ``measuring_status.OFFLINE`` until armed and once
        stopped, ``READY`` while armed and idle, and ``MEASURING`` from an
        accepted edge until its dump completes. It runs under the monitor's
        lock (so reports arrive in order) and must return quickly without
        calling back into the monitor.
        """
        self.config_path = Path(config_path)
        self.output_dir = Path(output_dir).expanduser()
        self.gpio_pin = gpio_pin
        self.match_tolerance_s = match_tolerance_s
        self.save_dumps = save_dumps
        self.radar = radar or IWR6843Radar(port=port)
        self._button_factory = button_factory
        self._button = None
        self._running = False
        self._armed = False
        self._capture_active = False
        self._sequence = 0
        self._last_edge_timestamp = 0.0
        self._last_edge_monotonic: float | None = None
        self._last_wall_minus_mono: float | None = None
        # (wall stamp, monotonic) per accepted edge; a bare float is read as a
        # wall stamp taken now.
        self._events: queue.Queue = queue.Queue(maxsize=1)
        self._captures: deque[IWR6843Capture] = deque()
        self._condition = threading.Condition()
        self._worker: threading.Thread | None = None
        self._trigger_observers = list(trigger_observers or [])
        self._status_callback = status_callback
        # Dumps that failed in a row, and whether the TI then stopped answering.
        self.failed_in_a_row = 0
        self.lost = False
        # True while the whole config goes out again after a RESET (kiosk:
        # "Radar starting, don't press RESET again").
        self.configuring = False
        self.reconfigured = 0
        self.lost_probe_s = LOST_PROBE_S
        self.reopen_every_s = REOPEN_EVERY_S
        self._next_reopen = 0.0  # time.monotonic()

    def _report_status(self, state: str) -> None:
        """Pass a readiness change to ``status_callback``; errors never break capture."""
        if self._status_callback is None:
            return
        try:
            self._status_callback(state)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.warning("[IWR6843] Status callback failed", exc_info=True)

    @property
    def port(self) -> str:
        """Connected TI serial port."""
        return self.radar.port

    @property
    def trigger_input_active(self) -> bool | None:
        """Whether the trigger line is high right now; None without a readable input.

        A sound sensor whose GATE sits high with no sound sends no more rising
        edges, so nothing triggers until it drops (on the SEN-14262 that means
        R17 is missing or too large at 3.3 V).
        """
        value = getattr(self._button, "is_pressed", None)
        return None if value is None else bool(value)

    @property
    def capture_busy(self) -> bool:
        """Whether a dump is queued or being read, so a trigger now is refused."""
        with self._condition:
            return self._capture_active or not self._events.empty()

    def start(self, *, armed: bool = True) -> None:
        """Configure the radar and GPIO, optionally arming trigger capture."""
        if self._running:
            return
        if not self.config_path.is_file():
            raise FileNotFoundError(f"IWR6843 config not found: {self.config_path}")
        if self.save_dumps:
            self.output_dir.mkdir(parents=True, exist_ok=True)
        configured = False
        try:
            self.radar.send_config(str(self.config_path))
            configured = True

            button_factory = self._button_factory
            if button_factory is None:
                # Must precede the first gpiozero device: on a Pi 5 gpiozero's
                # own auto-detection fails outright. See gpio_factory.
                ensure_lgpio_pin_factory()

                from gpiozero import Button  # pylint: disable=import-error,import-outside-toplevel

                button_factory = Button
            # No gpiozero debounce: lgpio delays delivery by the debounce interval,
            # which previously cost the first 50 ms of ball flight.
            self._button = button_factory(self.gpio_pin, pull_up=False, bounce_time=None)
            self._running = True
            self._worker = threading.Thread(
                target=self._capture_loop,
                name="iwr6843-capture",
                daemon=True,
            )
            self._worker.start()
            if armed:
                self.arm()
            else:
                # Holds the status light dark until arm() is called.
                with self._condition:
                    self._report_status(OFFLINE)
        except Exception:
            self._running = False
            if self._button is not None:
                self._button.close()
                self._button = None
            if configured:
                self._stop_sensor_and_close()
            else:
                self.radar.close()
            raise
        logger.info(
            "[IWR6843] Configured on BCM%d using %s (%s%s)",
            self.gpio_pin,
            self.port,
            self.config_path.name,
            ", armed" if self._armed else ", waiting for OPS",
        )

    def arm(self) -> None:
        """Accept GPIO edges after the OPS trigger path is fully initialized."""
        if not self._running:
            raise RuntimeError("cannot arm an IWR6843 monitor that is not running")
        if self._armed:
            return
        # Attach while logically disarmed so a line already high from OPS
        # startup cannot synchronously create a false capture.
        self._button.when_pressed = self.notify_trigger
        with self._condition:
            self._armed = True
            self._report_status(READY)
        logger.info("[IWR6843] Armed on BCM%d", self.gpio_pin)

    def notify_trigger(self, timestamp: float | None = None) -> bool:
        """Queue a GPIO edge without doing serial work in the callback."""
        if not self._running or not self._armed:
            return False
        edge_monotonic = time.monotonic()
        edge_timestamp = time.time() if timestamp is None else float(timestamp)
        with self._condition:
            self._note_clock_step(edge_timestamp - edge_monotonic)
            # Reject acoustic ringing and any second edge while the seven-second
            # UART dump is in flight. The OPS side makes the same shot wait.
            # Re-check running/armed under the lock: stop() may have won the race.
            # An echo is close on the monotonic clock and on the edges' own
            # stamps; on wall time alone a clock stepped back would refuse
            # every strike until it caught up.
            if (
                not self._running
                or not self._armed
                or self._capture_active
                or not self._events.empty()
                or (
                    self._last_edge_monotonic is not None
                    and edge_monotonic - self._last_edge_monotonic < DEBOUNCE_S
                    and 0.0 <= edge_timestamp - self._last_edge_timestamp < DEBOUNCE_S
                )
            ):
                logger.debug("[IWR6843] Ignoring duplicate/busy trigger edge")
                return False
            self._last_edge_timestamp = edge_timestamp
            self._last_edge_monotonic = edge_monotonic
            self._events.put_nowait((edge_timestamp, edge_monotonic))
            self._report_status(MEASURING)
            self._condition.notify_all()
        for observer in self._trigger_observers:
            try:
                observer(edge_timestamp)
            except Exception:  # pylint: disable=broad-exception-caught
                logger.warning("[IWR6843] Trigger observer failed", exc_info=True)
        return True

    def _note_clock_step(self, wall_minus_mono: float) -> None:
        """Forget the last edge's wall stamp once the wall clock was stepped."""
        previous, self._last_wall_minus_mono = self._last_wall_minus_mono, wall_minus_mono
        if previous is not None and abs(wall_minus_mono - previous) > CLOCK_STEP_S:
            self.clock_moved()

    def clock_moved(self) -> None:
        """The wall clock was stepped: the last edge's wall stamp means nothing now."""
        logger.info("[IWR6843] The clock moved: last edge forgotten")
        self._last_edge_timestamp = 0.0
        self._last_edge_monotonic = None

    def _validate_dump(self, raw: bytes) -> dict:
        if len(raw) < HEADER.size:
            raise ValueError(f"short IWR6843 dump: {len(raw)} bytes")
        metadata = parse_header(raw)
        expected = metadata["header_nbytes"] + payload_nbytes(metadata, raw)
        if len(raw) != expected:
            raise ValueError(f"short IWR6843 dump: {len(raw)} bytes, expected {expected}")
        return metadata

    def _capture_path(self, sequence: int, trigger_timestamp: float) -> Path:
        timestamp = datetime.fromtimestamp(trigger_timestamp).strftime("%Y%m%d_%H%M%S_%f")[:-3]
        return self.output_dir / f"iwr6843_{timestamp}_{sequence:03d}.l3dump"

    def _capture_loop(self) -> None:
        while self._running:
            if self.lost:
                try:
                    edge_timestamp = self._events.get(timeout=self.lost_probe_s)
                except queue.Empty:
                    # Same thread as the dumps, so this never talks over one.
                    self._check_after_failed_dumps()
                    continue
            else:
                edge_timestamp = self._events.get()
            if edge_timestamp is None or not self._running:
                break
            if isinstance(edge_timestamp, tuple):
                edge_timestamp, edge_monotonic = edge_timestamp
            else:
                edge_monotonic = time.monotonic()
            with self._condition:
                self._capture_active = True
                self._sequence += 1
                sequence = self._sequence
            start = time.monotonic()
            raw = None
            path = None
            error = None
            metadata = None
            port_gone = False
            try:
                logger.info(
                    "[IWR6843] Trigger #%d: dumping firmware-frozen L3 ring",
                    sequence,
                )
                raw = self.radar.read_dump()
                metadata = self._validate_dump(raw)
                if self.save_dumps:
                    path = self._capture_path(sequence, edge_timestamp)
                    path.write_bytes(raw)
                    sync_soon(path)
            except Exception as exc:  # pylint: disable=broad-exception-caught
                error = str(exc)
                # from the readout itself, not from saving it (a full card)
                port_gone = raw is None and isinstance(exc, PORT_GONE_ERRORS)
                raw = None
                logger.warning("[IWR6843] Capture #%d failed: %s", sequence, exc, exc_info=True)
            if error is None:
                self.failed_in_a_row = 0
                self.lost = False
            else:
                self.failed_in_a_row += 1
                if port_gone:
                    # This swing's result goes out first; the port is looked
                    # for once the loop is idle.
                    self._mark_lost()
                elif self.failed_in_a_row >= FAILED_DUMPS_TO_CHECK:
                    self._check_after_failed_dumps()
            completed = time.monotonic()
            capture = IWR6843Capture(
                sequence=sequence,
                trigger_timestamp=edge_timestamp,
                # carried from the edge's stamp, so a step mid-dump never
                # splits one swing's times
                completed_timestamp=edge_timestamp + (completed - edge_monotonic),
                dump_duration_s=completed - start,
                trigger_monotonic=edge_monotonic,
                raw=raw,
                path=path,
                error=error,
                temperature_report=(
                    metadata.get("temperature_report") if metadata is not None else None
                ),
            )
            with self._condition:
                self._capture_active = False
                self._captures.append(capture)
                if self._running and self._armed:
                    self._report_status(READY)
                self._condition.notify_all()
            logger.info(
                "[IWR6843] Capture #%d complete: %s in %.2fs",
                sequence,
                f"{len(raw)} bytes" if raw is not None else error,
                capture.dump_duration_s,
            )

    def _mark_lost(self) -> None:
        if not self.lost:
            logger.warning("[IWR6843] TI stopped answering mid-session")
        self.lost = True

    def _reopen_port(self) -> bool:
        """The TI's USB dropped: open its port again if it is back. Tried every
        ``reopen_every_s`` at most; the caller then sends the config."""
        now = time.monotonic()
        if not self._running or now < self._next_reopen:
            return False
        try:
            reopened = self.radar.reopen()
        except Exception as error:  # pylint: disable=broad-exception-caught
            logger.warning("[IWR6843] Reopening the TI's port failed: %s", error)
            reopened = False
        self._next_reopen = time.monotonic() + self.reopen_every_s
        if reopened:
            logger.warning("[IWR6843] TI's port is back on %s", self.port)
        return reopened

    def _check_after_failed_dumps(self) -> None:
        """Dumps keep failing mid-session: was the TI reset, or is it gone?

        A RESET (or a brown-out) while recording wipes the TI's setup: it then
        answers ``stats`` with ``active=0``, and the whole config is sent again
        (sensorStop, flushCfg, the profile, sensorStart), never a reset or a
        power cycle. A TI that does not answer at all is ``lost``: the kiosk
        asks for RESET, and the next failed swing after the press finds
        ``active=0`` and configures it. A TI whose USB dropped and came back
        answers only on a new handle, so its port is opened again
        (``_reopen_port``) and the config sent.
        """
        try:
            health = self.radar.stats()
        except PORT_GONE_ERRORS:
            self._mark_lost()
            if not self._reopen_port():
                return
            health = "active=0"  # power may have dropped with the USB: configure it
        except Exception:  # pylint: disable=broad-exception-caught
            health = ""
        if "active=1" in health:
            if self.lost:
                logger.warning("[IWR6843] TI answers again and is running")
            self.lost = False  # running: a bad dump, not a lost setup
            return
        if "active=0" not in health:
            self._mark_lost()
            return
        self.configuring = True
        try:
            self.radar.send_config(str(self.config_path))
        except Exception:  # pylint: disable=broad-exception-caught
            logger.warning("[IWR6843] TI was reset; sending the config again failed", exc_info=True)
            self.lost = True
            return
        finally:
            self.configuring = False
        self.reconfigured += 1
        self.failed_in_a_row = 0
        self.lost = False
        logger.warning("[IWR6843] TI had lost its setup (RESET or USB?); full config sent again")

    def capture_for_shot(
        self,
        impact_timestamp: float | None,
        *,
        timeout_s: float = 12.0,
    ) -> IWR6843Capture | None:
        """Consume the capture nearest an OPS impact timestamp."""
        called_monotonic = time.monotonic()
        called_wall = time.time()
        deadline = called_monotonic + timeout_s
        with self._condition:
            while True:
                if impact_timestamp is None and self._captures:
                    return self._captures.popleft()

                if impact_timestamp is not None:
                    cutoff = impact_timestamp - self.match_tolerance_s
                    while self._captures and self._captures[0].trigger_timestamp < cutoff:
                        stale = self._captures.popleft()
                        logger.warning(
                            "[IWR6843] Discarding unmatched capture #%d (edge %.3f, shot %.3f)",
                            stale.sequence,
                            stale.trigger_timestamp,
                            impact_timestamp,
                        )
                    matches = [
                        capture
                        for capture in self._captures
                        if abs(capture.trigger_timestamp - impact_timestamp)
                        <= self.match_tolerance_s
                    ]
                    if matches:
                        selected = min(
                            matches,
                            key=lambda capture: abs(capture.trigger_timestamp - impact_timestamp),
                        )
                        self._captures.remove(selected)
                        return selected

                    matching_capture_active = abs(
                        self._last_edge_timestamp - impact_timestamp
                    ) <= self.match_tolerance_s and (
                        self._capture_active or not self._events.empty()
                    )
                    # how old the impact is, read once against the wall clock
                    # and then timed on the monotonic one
                    impact_age_s = (called_wall - impact_timestamp) + (
                        time.monotonic() - called_monotonic
                    )
                    if impact_age_s > self.match_tolerance_s and not matching_capture_active:
                        return None

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._condition.wait(remaining)

    def stop(self) -> None:
        """Drain active capture, stop firmware, then release host resources."""
        if not self._running:
            return
        with self._condition:
            self._armed = False
            self._running = False
            self._report_status(OFFLINE)
        if self._button is not None:
            self._button.when_pressed = None
            self._button.close()
            self._button = None
        try:
            self._events.put_nowait(None)
        except queue.Full:
            pass
        if self._worker is not None:
            # Preserve a complete debug dump and its trailing CLI prompt before
            # issuing sensorStop. Closing early strands firmware mid-transfer.
            self._worker.join(timeout=_GRACEFUL_DUMP_SHUTDOWN_S)
            if self._worker.is_alive():
                logger.warning(
                    "[IWR6843] Active dump did not finish within %.1fs; "
                    "forcing serial close (board reset may be required)",
                    _GRACEFUL_DUMP_SHUTDOWN_S,
                )
                self.radar.close()
                self._worker.join(timeout=2.0)
            else:
                self._stop_sensor_and_close()
            self._worker = None
        else:
            self._stop_sensor_and_close()
        logger.info("[IWR6843] Capture monitor stopped")

    def _stop_sensor_and_close(self) -> None:
        """Best-effort firmware stop that never leaks the serial descriptor."""
        try:
            self.radar.stop_sensor()
            logger.info("[IWR6843] Firmware capture stopped and verified inactive")
        except Exception:  # pylint: disable=broad-exception-caught
            logger.warning(
                "[IWR6843] Firmware did not stop cleanly; board reset may be required",
                exc_info=True,
            )
        finally:
            self.radar.close()


__all__ = [
    "IWR6843Capture",
    "IWR6843CaptureMonitor",
    "tx_order_from_config",
]
