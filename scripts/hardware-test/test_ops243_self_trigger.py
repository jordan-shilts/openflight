#!/usr/bin/env python3
"""Bench test: can the OPS243-A start a recording itself, beside the camera's trigger?

The swing recorder's ``--ops243-self-trigger`` rests on four things only the real board
can show. Nobody has to hit a ball. Stop the recorder first: it owns the serial port.

    sudo systemctl stop openflight-swing-recorder
    uv run python scripts/hardware-test/test_ops243_self_trigger.py
    uv run python scripts/hardware-test/test_ops243_self_trigger.py --quiet
    uv run python scripts/hardware-test/test_ops243_self_trigger.py --wave 60
    sudo systemctl start openflight-swing-recorder

1. ask:    ``S!`` (the camera's trigger) still gets a full dump in this mode, and ``PA``
           alone makes the board ready for the next one. When only a line or two comes
           back, it is asked once more, and "same_moment" says whether the board had
           kept its buffer: only then can the recorder save such a swing.
2. double: a second trigger while a dump is on its way. One dump must come, not two.
3. still:  with nobody moving, the board starts nothing by itself. Asked at one level of
           echo after another (its SM setting), so the lowest quiet one is known.
           --quiet [MINUTES] runs only this, at the recorder's own level, for 30 minutes:
           20 seconds say little about an evening of play.
4. wave:   (--wave SECONDS) swing a club through the ball's place, without a ball. Each
           start prints how late the Pi heard of it and the speeds in its dump. Try
           --magnitude lower when real swings start nothing, higher when hands do.

Everything is also written to ~/ops243_self_trigger_<time>.jsonl, with every dump that
nobody asked for in full, so what the board took for a club can be looked at. Nothing is saved on
the board, so the recorder sets it up as before when it starts again.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from openflight.ops243 import OPS243Radar  # noqa: E402  pylint: disable=wrong-import-position
from openflight.ops243_club_speed import (  # noqa: E402  pylint: disable=wrong-import-position
    BROKEN_REPLY_QUIET_S,
    BROKEN_REPLY_SHOWN,
    DEFAULT_PORT,
    DEFAULT_PRE_TRIGGER_SEGMENTS,
    SAMPLE_TIME,
    SELF_TRIGGER_MAGNITUDE,
    SELF_TRIGGER_MPH,
    OPS243ClubSpeed,
    arm_self_trigger,
    split_ms,
)
from openflight.rolling_buffer.processor import (  # noqa: E402  pylint: disable=wrong-import-position
    RollingBufferProcessor,
)

DUMP_MIN_BYTES = 30000  # a whole dump is ~40,600
QUIET_AFTER_DUMP_S = 3.0  # a second dump would have begun by then
STILL_LEVELS = (25, 50, 100, 200, 400)


def listen(radar, seconds: float) -> int:
    """Bytes the board sends within ``seconds`` that nobody asked for."""
    seen = 0
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        waiting = radar.serial.in_waiting
        if waiting:
            seen += len(radar.serial.read(waiting))
        time.sleep(0.005)
    return seen


def describe(response: str) -> dict:
    """What a dump shows: its strongest outbound echo and its fastest, each with the
    time from the board's trigger. Every speed the board could have acted on counts,
    so unlike the recorder's reading nothing has to look like a ball."""
    processor = RollingBufferProcessor()
    capture = processor.parse_capture(response)
    if capture is None:
        return {"readable": False}
    offset_ms = (capture.trigger_time - capture.sample_time) * 1000.0
    readings = [r for r in processor.process_overlapping(capture).readings if r.is_outbound]
    shown = {"readable": True, "outbound": len(readings)}
    for name, key in (("strongest", "magnitude"), ("fastest", "speed_mph")):
        top = max(readings, key=lambda r, key=key: getattr(r, key), default=None)
        if top is not None:
            shown[name] = {
                "mph": round(top.speed_mph, 1),
                "magnitude": round(top.magnitude, 1),
                "ms_from_trigger": round(top.timestamp_ms - offset_ms, 1),
            }
    return shown


def ask(radar, note, times: int) -> bool:
    """Stage 1: ``S!`` and ``PA``, several times over."""
    good = 0
    for turn in range(1, times + 1):
        response = radar.trigger_capture(timeout=6.0, quiet_s=BROKEN_REPLY_QUIET_S)
        sent = radar.last_software_trigger_timestamp
        first = radar.last_software_trigger_first_byte_timestamp
        first_ms = None if first is None else round((first - sent) * 1000.0, 1)
        whole = len(response) >= DUMP_MIN_BYTES and '"Q"' in response
        if len(response) < radar.BROKEN_REPLY_BYTES:
            again = radar.trigger_capture(timeout=6.0, quiet_s=BROKEN_REPLY_QUIET_S)
            moments = [SAMPLE_TIME.search(text) for text in (response, again)]
            note(
                "broken",
                turn=turn,
                text=response,
                bytes_again=len(again),
                same_moment=moments[0][1] == moments[1][1] if all(moments) else None,
                start_again=again[:BROKEN_REPLY_SHOWN],
            )
        rearmed = radar.rearm_internal_speed_trigger()
        good += whole and rearmed
        note("ask", turn=turn, bytes=len(response), first_byte_ms=first_ms, rearmed=rearmed)
    return good == times


def double(radar, note, gap_s: float) -> bool:
    """Stage 2: a second ``S!`` close behind the first, as when both start one swing."""
    radar.serial.reset_input_buffer()
    radar.serial.write(b"S!\r")
    radar.serial.flush()
    time.sleep(gap_s)
    radar.serial.write(b"S!\r")
    radar.serial.flush()
    got = listen(radar, 2.5)
    more = listen(radar, QUIET_AFTER_DUMP_S)
    rearmed = radar.rearm_internal_speed_trigger()
    after = radar.trigger_capture(timeout=6.0)
    radar.rearm_internal_speed_trigger()
    one = DUMP_MIN_BYTES <= got + more < 2 * DUMP_MIN_BYTES
    note(
        "double",
        gap_ms=round(gap_s * 1000),
        bytes=got,
        bytes_after=more,
        rearmed=rearmed,
        next_dump_bytes=len(after),
    )
    return one and len(after) >= DUMP_MIN_BYTES


def still(radar, note, seconds: float, magnitude: int) -> bool:
    """Stage 3 at one level: nobody moves, nothing comes. What does come is kept."""
    print(f"Keep still for {seconds:.0f} seconds (level {magnitude})...")
    began = time.monotonic()
    starts = 0
    while (left := seconds - (time.monotonic() - began)) > 0:
        response = radar.wait_for_hardware_trigger(timeout=left, discard_pending_input=False)
        if not response:
            break
        starts += 1
        after_s = round(radar.last_hardware_trigger_first_byte_timestamp - time.time(), 1)
        after_s = round(time.monotonic() - began + after_s, 1)
        note("start", level=magnitude, after_s=after_s, **describe(response), raw=response)
        radar.rearm_internal_speed_trigger()
    note("still", level=magnitude, seconds=seconds, starts=starts)
    return starts == 0


def wave(args, note) -> None:
    """Stage 4: the recorder's own code takes what the board starts."""
    starts = []

    def started(swing: float, age_s: float) -> None:
        starts.append(swing)
        note("start", number=len(starts), heard_ms_after=round(age_s * 1000.0, 1))

    ops = OPS243ClubSpeed(
        args.port,
        self_trigger_mph=args.mph,
        self_trigger_magnitude=args.magnitude,
        on_self_start=started,
    )
    ops.start()
    deadline = time.monotonic() + 15.0
    while not ops.armed and ops.enabled and time.monotonic() < deadline:
        time.sleep(0.05)
    if not ops.self_trigger_on:
        print(f"The board did not take its own trigger: {ops.off_reason or 'see above'}")
        ops.stop()
        return
    print(f"Swing a club through the ball's place now, no ball, for {args.wave:.0f} seconds.")
    shown = 0
    deadline = time.monotonic() + args.wave
    while time.monotonic() < deadline or shown < len(starts):
        if shown < len(starts):
            result = ops.wait_near(starts[shown], 5.0)
            shown += 1
            readings = getattr(getattr(result, "processed", None), "timeline", None)
            readings = getattr(readings, "readings", None) or []
            fastest = max(
                (r for r in readings if r.is_outbound), key=lambda r: r.speed_mph, default=None
            )
            note(
                "dump",
                number=shown,
                status=getattr(result, "status", None),
                ball_mph=getattr(result, "ball_speed_mph", None),
                club_mph=getattr(result, "club_speed_mph", None),
                fastest_mph=None if fastest is None else round(fastest.speed_mph, 1),
                fastest_magnitude=None if fastest is None else round(fastest.magnitude, 1),
            )
        time.sleep(0.05)
    print(f"{len(starts)} start(s) in {args.wave:.0f} seconds.")
    ops.stop()


def main() -> int:
    """Run the stages and say what passed."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--port", default=DEFAULT_PORT)
    parser.add_argument("--mph", type=float, default=SELF_TRIGGER_MPH)
    parser.add_argument("--magnitude", type=int, default=SELF_TRIGGER_MAGNITUDE)
    parser.add_argument("--times", type=int, default=5, help="dumps to ask for in stage 1")
    parser.add_argument(
        "--still", type=float, default=20.0, help="seconds of stage 3 at each level"
    )
    parser.add_argument("--wave", type=float, default=0.0, help="seconds of stage 4 (only that)")
    parser.add_argument(
        "--quiet",
        type=float,
        nargs="?",
        const=30.0,
        default=0.0,
        metavar="MINUTES",
        help="only stage 3, for this long (30), at --magnitude",
    )
    args = parser.parse_args()

    log = Path.home() / f"ops243_self_trigger_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"

    def note(stage: str, **values) -> None:
        row = {"time": round(time.time(), 3), "stage": stage, **values}
        shown = (f"{k} {v}" for k, v in values.items() if k != "raw")
        print("  " + stage + ": " + ", ".join(shown))
        with log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")

    if args.wave:
        wave(args, note)
        print(f"Saved to {log}")
        return 0

    radar = OPS243Radar(port=args.port)
    try:
        radar.connect(idle_first=True)
        note("board", firmware=radar.get_firmware_version(), baud=radar.baud)
        arm_self_trigger(radar, args.mph, args.magnitude)
        if args.quiet:
            good = still(radar, note, args.quiet * 60.0, args.magnitude)
            print(f"{'PASS' if good else 'FAIL'}  still, level {args.magnitude}")
            print(f"Saved to {log}")
            return 0 if good else 1
        post_ms = split_ms(DEFAULT_PRE_TRIGGER_SEGMENTS)[1]
        print(f"A dump's first byte should come about {post_ms:.0f} ms after it is asked for.")
        passed = {
            "ask": ask(radar, note, args.times),
            "double, 10 ms apart": double(radar, note, 0.010),
            "double, 90 ms apart": double(radar, note, 0.090),
        }
        for level in sorted({args.magnitude, *STILL_LEVELS}):
            arm_self_trigger(radar, args.mph, level)
            passed[f"still, level {level}"] = still(radar, note, args.still, level)
    finally:
        radar.disconnect()
    for name, good in passed.items():
        print(f"{'PASS' if good else 'FAIL'}  {name}")
    print(f"Saved to {log}")
    # one quiet level is enough: it is the one to run --wave at
    quiet = [level for level in STILL_LEVELS if passed.get(f"still, level {level}")]
    print(f"Lowest quiet level: {quiet[0]}" if quiet else "No level was quiet.")
    asked = all(good for name, good in passed.items() if not name.startswith("still"))
    return 0 if asked and quiet else 1


if __name__ == "__main__":
    sys.exit(main())
