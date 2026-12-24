"""Whether the swing recorder is ready for a swing or still reading the radar.

The camera-triggered recorder takes about seven seconds to pull a radar dump
over UART, and a swing made in that window is not measured. It reports
"measuring" when a swing freezes the radar and "ready" when it can take the
next one, so the kiosk can say so ("no_radar" while it waits for a radar
that does not answer). The recorder repeats its state every few
seconds; when it goes quiet the status falls back to "offline", so the screen
never shows Ready for a recorder that has stopped.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Callable

from .measure_reasons import STATUS_REASONS

OFFLINE = "offline"
READY = "ready"
MEASURING = "measuring"
# The recorder runs but the TI radar does not answer (it needs its RESET
# button after some power-ons); the screen asks for it.
NO_RADAR = "no_radar"
STATES = (OFFLINE, READY, MEASURING, NO_RADAR)
# The TI's start, sent alongside ready/measuring by a recorder that records
# camera + OPS243 swings while it brings the TI up: "restarting" while it
# re-sends the config or power-cycles the TI, "needs_reset" once only the
# RESET button is left, "starting" the moment the TI answers again and its
# config goes out (the ask for RESET ends then). "ok" (or nothing) once the TI
# is capturing.
TI_RADAR_STATES = ("ok", "restarting", "needs_reset", "starting")
# What the last wait ended with; sent once, alongside the "ready" that follows it.
RESULTS = ("shot", "no_ball", "failed")
STALE_AFTER_S = 30.0
MAX_EXPECTED_S = 60.0
# A setup problem the recorder found on its own (e.g. a Setup Net that cuts the
# TI ball line); repeated on every report while it holds, absent once it is fixed.
MAX_NOTICE_CHARS = 240


def parse_report(payload) -> dict:
    """Validated keyword arguments for ``MeasuringStatus.report``; ValueError names the field."""
    if not isinstance(payload, dict):
        raise ValueError("Send a JSON object")
    state = payload.get("state")
    if state not in STATES:
        raise ValueError(f"state must be one of: {', '.join(STATES)}")
    result = payload.get("result")
    if result is not None and result not in RESULTS:
        raise ValueError(f"result must be one of: {', '.join(RESULTS)}")
    if result is not None and state != READY:
        raise ValueError("result only comes with state ready")
    expected_s = payload.get("expected_s")
    if expected_s is not None:
        if (
            isinstance(expected_s, bool)
            or not isinstance(expected_s, (int, float))
            or not math.isfinite(expected_s)
            or not 0 < expected_s <= MAX_EXPECTED_S
        ):
            raise ValueError(f"expected_s must be a number up to {MAX_EXPECTED_S:g}")
        expected_s = float(expected_s)
    report = {"state": state, "result": result, "expected_s": expected_s}
    # Why the wait gave no shot (a ``measure_reasons`` code). An unknown code is
    # dropped, not refused: a newer recorder must not lose its ready report.
    result_reason = payload.get("result_reason")
    if result in ("no_ball", "failed") and result_reason in STATUS_REASONS:
        report["result_reason"] = result_reason
    speed_radar_ok = payload.get("speed_radar_ok")
    if speed_radar_ok is not None:
        if not isinstance(speed_radar_ok, bool):
            raise ValueError("speed_radar_ok must be true or false")
        report["speed_radar_ok"] = speed_radar_ok
    radar_notice = payload.get("radar_notice")
    if radar_notice is not None:
        if not isinstance(radar_notice, str) or not radar_notice.strip():
            raise ValueError("radar_notice must be text")
        report["radar_notice"] = radar_notice.strip()[:MAX_NOTICE_CHARS]
    ti_radar = payload.get("ti_radar")
    if ti_radar is not None:
        if ti_radar not in TI_RADAR_STATES:
            raise ValueError(f"ti_radar must be one of: {', '.join(TI_RADAR_STATES)}")
        report["ti_radar"] = ti_radar
    return report


class MeasuringStatus:
    """The recorder's last reported state, forgotten once it stops reporting."""

    def __init__(
        self,
        on_change: Callable[[dict], None],
        *,
        stale_after_s: float = STALE_AFTER_S,
        clock: Callable[[], float] = time.monotonic,
        timer_factory: Callable[..., threading.Timer] = threading.Timer,
    ):
        self._on_change = on_change
        self._stale_after_s = stale_after_s
        self._clock = clock
        self._timer_factory = timer_factory
        self._lock = threading.Lock()
        self._state = OFFLINE
        # False once the recorder says the OPS243 does not answer.
        self._speed_radar_ok = True
        self._radar_notice: str | None = None
        # The TI's start state from a recorder that records without it meanwhile.
        self._ti_radar = "ok"
        self._expected_s: float | None = None
        self._started: float | None = None
        self._timer: threading.Timer | None = None

    def snapshot(self) -> dict:
        """State for a client that just connected, with how far into a wait it is."""
        with self._lock:
            return self._payload()

    def report(
        self,
        state: str,
        *,
        expected_s: float | None = None,
        result: str | None = None,
        speed_radar_ok: bool = True,
        radar_notice: str | None = None,
        ti_radar: str = "ok",
        result_reason: str | None = None,
    ) -> dict:
        """Record what the recorder said; tell the screen only when it is news.

        A repeated state is a heartbeat: it keeps the status alive without
        restarting the countdown on screen.
        """
        with self._lock:
            moved = state != self._state or result is not None
            changed = (
                moved
                or speed_radar_ok != self._speed_radar_ok
                or radar_notice != self._radar_notice
                or ti_radar != self._ti_radar
            )
            self._speed_radar_ok = speed_radar_ok
            self._radar_notice = radar_notice
            self._ti_radar = ti_radar
            if moved:
                self._state = state
                self._expected_s = expected_s if state == MEASURING else None
                self._started = self._clock() if state == MEASURING else None
            self._restart_timer(state)
            payload = self._payload()
        if result is not None:
            payload["result"] = result
            if result_reason in STATUS_REASONS:
                payload["result_reason"] = result_reason
                payload["result_reason_text"] = STATUS_REASONS[result_reason][0]
        if changed:
            self._on_change(payload)
        return payload

    def stop(self) -> None:
        """Cancel the stale timer (shutdown and tests)."""
        with self._lock:
            self._cancel_timer()

    def _payload(self) -> dict:
        payload: dict = {"state": self._state}
        if not self._speed_radar_ok and self._state != OFFLINE:
            payload["speed_radar_ok"] = False
        if self._radar_notice is not None and self._state != OFFLINE:
            payload["radar_notice"] = self._radar_notice
        if self._ti_radar != "ok" and self._state != OFFLINE:
            payload["ti_radar"] = self._ti_radar
        if self._state == MEASURING:
            payload["expected_s"] = self._expected_s
            payload["elapsed_s"] = round(max(0.0, self._clock() - (self._started or 0.0)), 2)
        return payload

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _restart_timer(self, state: str) -> None:
        self._cancel_timer()
        if state == OFFLINE:
            return
        timer = self._timer_factory(self._stale_after_s, self._expire)
        timer.daemon = True
        self._timer = timer
        timer.start()

    def _expire(self) -> None:
        with self._lock:
            if self._state == OFFLINE:
                return
            self._state = OFFLINE
            self._expected_s = None
            self._started = None
            self._timer = None
            payload = self._payload()
        self._on_change(payload)
