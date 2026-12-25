"""OPS243 club speed on the camera trigger: ``S!`` into the rolling buffer.

The swing recorder (``scripts/hardware-test/camera_motion_capture.py``)
measures ball speed with the TI radar, triggered by the camera seeing the
resting ball vanish. Its OPS243-A sits unused because the OPS's own trigger, a
sound sensor on HOST_INT, is faulty, and its internal speed trigger misfires on
this rig (2026-11-19: the ball's return is too weak for SM25). Here the same
camera trigger sends the OPS a software trigger instead. A worker thread owns
the OPS243 serial port in rolling-buffer mode: ``trigger(timestamp)`` only
queues the camera's time, the thread writes ``S!``, reads the dump, runs the
existing ``RollingBufferProcessor`` (ball speed, ``find_club_speed``), re-arms,
and keeps each result by trigger time for the TI radar's worker to collect.

Where the swing lands in the buffer
-----------------------------------
The rolling buffer is a fixed 4,096 samples in 32 segments of 128 (AN-027-A
p2). ``S#n`` keeps n segments from before the trigger and samples 32 - n after
it; at 30 ksps a segment is 4.27 ms, so the buffer is 136.5 ms and the default
``S#16`` gives 68.3 ms before the trigger and 68.3 ms after. (AN-027's own
example, S#8 at 10 ksps, puts the trigger 102 ms = 8 x 12.8 ms after the first
sample; the committed TrackMan session at S#16 logs trigger_time - sample_time
= 68.0 ms on every capture.)

The camera's trigger comes a little after impact. The recorder's
``BallLeavesTrigger`` fires on the first frame in which the ball is gone; on
the 62 swings that reached the screen on 2026-11-19/20 the trigger callback
ran 5.0-5.8 ms (median 5.4, worst 10.9) after that frame's sensor timestamp,
and the clip's flight fit puts impact a median 2 ms after the same timestamp
(-7 to +7). So the camera hands over its trigger about 3.5 ms after impact.
Waking this thread costs well under a millisecond (5 ms at worst, Python's
thread switch interval), ``S!\\r`` is 0.13 ms on the wire at 230,400 baud, and
the firmware takes a trigger at a segment boundary, up to 4.3 ms later. Impact
therefore sits about 4-10 ms (worst ~20 ms) before the OPS's trigger point,
48-64 ms into the buffer. That leaves 45+ ms of club approach, where the club
picker's main branch looks back 30 ms (``CLUB_BRANCH_HISTORY_MS``; its plateau
is the 18 ms up to 4 ms before the ball's onset; only its magnitude fallback
reaches further), and 72-88 ms of ball, more than a
110 mph ball needs for the ~3 m from tee to net (~60 ms). It is also where
the sound trigger put impact when the processor was tuned: the strike's sound
takes ~4.4 ms to cross 1.5 m, and the committed TrackMan session's impacts
sit 2-10 ms before its S#16 trigger point. So S#16 stays. Trigger lag can grow
to ~38 ms before the club's window starts to fall off the front of the buffer;
past the whole 68 ms the impact is not in the buffer at all, and such a late
trigger is not sent (status "late"). ``pre_trigger_segments`` moves the split
if the hardware shows a longer ``S!`` latency; every capture logs the numbers
to judge it by (``send_delay_ms``, ``ops_trigger_lag_ms``,
``impact_before_trigger_ms``).

What gets reported
------------------
A club speed is reported only when the OPS's ball speed agrees with the TI
radar's and the smash factor is physical; otherwise nothing, and the kiosk
keeps no club speed rather than a wrong one:

* Ball agreement: within ``max(4 mph, 5%)`` of the TI ball speed the kiosk
  shows. The OPS reads radial speed, about 2% under the true speed (committed
  TrackMan session: -2.7 mph), while the TI speed is cosine-corrected; the two
  agreed within 1.2-4.7 mph (1-4%) in the 2026-11-19 garage comparison. The
  failures this guards against are far bigger: the OPS reading only the club
  (75-81 mph against a ~110 mph ball that night), or the club approach taken
  for the ball (65 against 162 mph in the TrackMan session).
* Smash factor, TI ball speed over OPS club speed (what the kiosk shows),
  between 1.0 and 1.6. A ball can't leave slower than the club that hit it
  squarely enough to fly, so under 1.0 the pick is the ball itself or a
  stray; the legal limit is about 1.50-1.52, and 1.6 leaves room for the
  OPS's ~2% radial underread of the club plus the 5% ball tolerance.

The club speed itself is the production ``find_club_speed`` (fastest
pre-impact branch, 70th percentile of its plateau). The median pick that
``scripts/analysis/replay_club_speed.py`` proposes for a behind-the-ball
setup beat the old magnitude pick it was written against, but not the
current picker: on the committed 22-shot TrackMan session (OPS behind the
ball) the RMSE is 5.47 mph for production, 5.81 for median and 6.67 for
magnitude, and the median's bias is twice production's (-4.6 against -2.4
mph). Club speed is radial too and needs no cosine correction
(``speed_correction``: the club travels almost along the line of sight).

Starting a recording itself
---------------------------
With ``self_trigger_mph`` the board also watches for a club itself (its internal
speed trigger, firmware 1.3.2 or later): the second way to start a recording, for
the swings the camera's trigger misses. Of the 301 saved dumps with a label
(2026-12-19 to 24), 164 of 166 real strikes and 22 of 135 other triggers hold
something outbound at 25 mph or more; the two strikes without it are chips with
the ball at 19 and 23 mph. The club first reads 25 mph a median 21 ms (-5 to 42)
before the camera's trigger would come (``SELF_START_LEAD_S``).

The Pi hears of it only when the dump starts, once the board has filled the part
after its trigger: at S#16 68 ms after it, so 26-73 ms after the camera's trigger
would have come. The camera still holds those frames; the TI radar, which records
mostly after its trigger, would see only the end of the flight, so it is left out
of a swing started this way (``on_self_start``). Cutting the saved dumps to where
the board would have cut them, the ball reads the same on 183 of 186 and the club
on 180 of 185: the split stays as it is.

A dump is a dump whichever way it started: when the camera triggers too, the one
the board is already sending is taken for it.
"""

from __future__ import annotations

import json
import logging
import queue
import re
import statistics
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .clubs import ClubType
from .clubs.physics import get_club_physics
from .durable import sync_soon
from .measured_shot import CLUB_SPEED_MPH
from .rolling_buffer.processor import RollingBufferProcessor
from .rolling_buffer.types import IQCapture, ProcessedCapture

logger = logging.getLogger("openflight.ops243_club_speed")

SAMPLE_RATE_KSPS = 30
SEGMENT_SAMPLES = 128
SEGMENTS = 32
DEFAULT_PORT = "/dev/ttyAMA0"
DEFAULT_PRE_TRIGGER_SEGMENTS = 16
DEFAULT_TRANSMIT_POWER = 3

# The kiosk's label for this sensor (measured_shot.CLUB_SPEED_SOURCES).
CLUB_SPEED_SOURCE = "ops243"

# Gates (see the module docstring).
BALL_AGREEMENT_MPH = 4.0
BALL_AGREEMENT_FRACTION = 0.05
SMASH_RANGE = (1.0, 1.6)

# A dump is ~40.6 KB: 1.8 s at 230,400 baud. A board that will only talk at
# 57,600 or less needs 7+ s per swing, so its club speed would arrive long
# after the shot; it is turned off instead.
MAX_DUMP_S = 4.0
DUMP_TIMEOUT_S = 4.0
# Beside ops243.jsonl: camera trigger to re-armed, one line per dump.
REARM_LOG_NAME = "ops243_rearm.jsonl"
REARM_KEEP = 512
# Captures a swing waits for, at most, once its own capture is in flight.
RESULT_WAIT_S = 1.0
# The TI radar and the OPS get the same trigger timestamp; any slack covers rounding.
MATCH_TOLERANCE_S = 0.5
# This many empty or unreadable dumps in a row and the OPS is presumed gone.
MAX_CONSECUTIVE_FAILURES = 3
# Now and then the board answers S! with a line or two and no dump: 4 of some 385
# saved triggers. A dump that has not got going after this long never does (at the
# slowest setting seen, its first byte comes 0.2 s after S!), so it is asked for once more.
BROKEN_REPLY_QUIET_S = 0.5
BROKEN_REPLY_SHOWN = 200  # characters of it kept, to find out why
# An answer to S! begins up to this long before the part after the trigger can have
# filled: at most 14.9 ms on 374 saved dumps, 17.5 ms on 300 on the bench (2026-12-24).
ANSWER_EARLY_MS = 20.0
SAMPLE_TIME = re.compile(r'"sample_time"\s*:\s*"?([\d.]+)')
# The board puts its trigger exactly S#n segments into the buffer (68.0 ms at
# S#16, 30 ksps; every saved dump is 68.0, 26.0 or 205.0 ms). A dump is read at
# the configured setting only when its trigger sits on that whole segment
# (SEGMENT_FIT_TOLERANCE, about 0.6 ms) and it came back no slower than that
# setting allows (DUMP_TIME_SLACK_S). A looser band is not safe: at 10 ksps,
# S#5 and S#6 put the trigger at 64.0 and 76.8 ms, and read at 30 ksps a
# 33 mph chip comes out near 100 mph.
# The settings a dump's split may be read at besides the configured S#16 at
# 30 ksps: the two the board has been seen to fall back to (2026-12-23 and Dec 11
# #34: S#6 at 30 ksps, its trigger 25.6 ms in; Dec 12 14:11, Dec 19 and
# 2026-12-23 seq 85: S#16 at its 10 ksps power-on default, 204.8 ms in). Any other
# split is left unread: a 10 ksps dump at S#n puts its trigger where a 30 ksps
# one at S#3n would, and read at the wrong rate every speed is off by 3x.
SEEN_SETTINGS = ((30000, 6), (10000, 16))
# How close the trigger must sit to a whole segment to name the board's setting.
SEGMENT_FIT_TOLERANCE = 0.15
# The same band in milliseconds at the configured 30 ksps (about 0.64 ms): how
# far the trigger may sit from the configured S#n split (split_ms).
TRIGGER_SPLIT_TOLERANCE_MS = SEGMENT_FIT_TOLERANCE * SEGMENT_SAMPLES / SAMPLE_RATE_KSPS
# The board samples the post-trigger part of its buffer before it sends a byte,
# so the dump cannot come back sooner than that plus its transfer. 25.6 ms is
# both S#6 at 30 ksps (111 ms after the trigger) and S#2 at 10 ksps (384 ms): a
# dump that took longer than the claimed setting allows was sampled slower.
# Saved dumps (9 sessions, 375): dump_s - transfer - post-trigger span is
# -0.03..+0.01 s at all three settings (1.84-1.86 s at S#16/30 ksps, 1.89 s at
# S#6, 1.96-1.99 s at S#16/10 ksps, 41031-41078 bytes at 230400 baud).
DUMP_TIME_SLACK_S = 0.1
# A sample this close to either end of the 12-bit converter is a clipped one:
# the board's rails read 3 and 4088. All 75 labelled strikes of 2026-12-23 hit
# them at P3 (median 1% of the samples, drivers 3-6%).
ADC_LOW_RAIL = 20
ADC_HIGH_RAIL = 4075


def overload_pct(i_samples, q_samples) -> Optional[float]:
    """Percent of a dump's samples with I or Q at a converter rail; None without samples.

    Clipping makes echoes that are not there and shifts the club pick, so this
    is the number to compare when the transmit power (``P0``-``P7``) is changed.
    """
    count = min(len(i_samples), len(q_samples))
    if not count:
        return None
    clipped = sum(
        not (ADC_LOW_RAIL < i < ADC_HIGH_RAIL and ADC_LOW_RAIL < q < ADC_HIGH_RAIL)
        for i, q in zip(i_samples, q_samples)
    )
    return round(100.0 * clipped / count, 2)


def folding_speed_mph(sample_rate: int) -> float:
    """The fastest speed a dump at ``sample_rate`` reads unfolded (I/Q: +-rate/2)."""
    return sample_rate / 2.0 * RollingBufferProcessor.WAVELENGTH_M / 2.0 / 0.44704


def settings_from_split(
    offset_ms: float,
    num_samples: int,
    *,
    dump_s: Optional[float] = None,
    transfer_s: Optional[float] = None,
) -> Optional[tuple[int, int]]:
    """(sample rate, pre-trigger segments) that put the board's trigger at ``offset_ms``.

    2026-12-23 lost three real shots to "wrong_rate" dumps that were readable:
    at 26 ms the board had fallen back to S#6 but still sampled at 30 ksps (the
    3-hybrid's dump read 127.4 mph against the TI's 129.5); at 205 ms it had
    kept S#16 but dropped to its 10 ksps default (a 33.2 mph chip). Only those
    two settings (SEEN_SETTINGS) are read, and only when the trigger sits on
    their whole segment. With ``dump_s`` (S! to the dump's last byte) and
    ``transfer_s`` (its bytes at the link's rate), a dump slower than the
    setting's post-trigger sampling plus the transfer was sampled at a lower
    rate (DUMP_TIME_SLACK_S). None when no setting fits.
    """
    for rate, whole in SEEN_SETTINGS:
        if split_fits(offset_ms, num_samples, rate, whole, dump_s=dump_s, transfer_s=transfer_s):
            return rate, whole
    return None


def split_fits(
    offset_ms: float,
    num_samples: int,
    rate: int,
    whole: int,
    *,
    dump_s: Optional[float] = None,
    transfer_s: Optional[float] = None,
) -> bool:
    """Whether a trigger ``offset_ms`` in, and a dump that took ``dump_s``, fit S#``whole`` at ``rate``.

    The trigger must sit within SEGMENT_FIT_TOLERANCE of that whole segment, and
    (when both times are known) the dump may not take longer than the setting's
    post-trigger sampling plus its transfer (DUMP_TIME_SLACK_S).
    """
    segment = num_samples / SEGMENTS
    index = offset_ms / 1000.0 * rate
    if not 0 < index < num_samples or abs(index / segment - whole) > SEGMENT_FIT_TOLERANCE:
        return False
    if dump_s is not None and transfer_s is not None:
        post_s = (num_samples - whole * segment) / rate
        if dump_s > transfer_s + post_s + DUMP_TIME_SLACK_S:
            return False
    return True


def split_ms(pre_trigger_segments: int) -> tuple[float, float]:
    """Milliseconds of buffer before and after a trigger for ``S#n``."""
    segment_ms = SEGMENT_SAMPLES / (SAMPLE_RATE_KSPS * 1000.0) * 1000.0
    pre = max(0, min(SEGMENTS, pre_trigger_segments))
    return pre * segment_ms, (SEGMENTS - pre) * segment_ms


def club_type_of(club: Optional[str]) -> ClubType:
    """The recorder's club name ("7-iron") as a ClubType; UNKNOWN when unrecognised."""
    if not club:
        return ClubType.UNKNOWN
    try:
        return ClubType(club.strip().lower())
    except ValueError:
        return ClubType.UNKNOWN


def _rounded(value: Optional[float], digits: int = 1) -> Optional[float]:
    return None if value is None else round(value, digits)


@dataclass
class OPSCapture:
    """What one camera trigger got from the OPS243.

    ``status`` is "ok" (a dump with a ball), "no_ball" (a dump with no
    outbound reading), "refused" (the OPS was starting, re-arming or still
    dumping), "late" (the trigger reached the OPS after the impact had left
    the buffer, so no ``S!`` was sent), "no_dump" (``S!`` got no or a short
    reply), "unparseable" or "wrong_rate" (the board's trigger was not where
    its split puts it at 30 ksps, so it sampled at another rate). Times: ``send_delay_ms`` is camera
    trigger to ``S!`` written; ``ops_trigger_lag_ms`` is ``S!`` written to the
    board's own trigger point, inferred from the dump's first byte (an upper
    bound: it includes the board's start of output); ``trigger_offset_ms``
    is the board's trigger point in its buffer and ``impact_ms`` the
    processor's club-to-ball transition there.
    """

    trigger_timestamp: float
    status: str
    detail: str = ""
    send_delay_ms: Optional[float] = None
    ops_trigger_lag_ms: Optional[float] = None
    dump_s: Optional[float] = None
    response_bytes: int = 0
    ball_speed_mph: Optional[float] = None
    club_speed_mph: Optional[float] = None
    trigger_offset_ms: Optional[float] = None
    impact_ms: Optional[float] = None
    impact_source: Optional[str] = None
    # The board's own speed trigger started this dump, not S!.
    self_started: bool = False
    # Read at a rate below 30 ksps (``settings_from_split``): any speed above this
    # folds back into the readings, so a full swing can look like a chip.
    folds_above_mph: Optional[float] = None
    # the rate the dump was read at (saved, so a replay reads it the same way);
    # None when it was not read
    sample_rate_hz: Optional[int] = None
    # share of the samples at the converter's rails (``overload_pct``)
    overload_pct: Optional[float] = None
    processed: Optional[ProcessedCapture] = field(default=None, repr=False, compare=False)

    @property
    def impact_before_trigger_ms(self) -> Optional[float]:
        """How long before the board's trigger point the impact was, from the dump."""
        if self.trigger_offset_ms is None or self.impact_ms is None:
            return None
        if self.impact_source != "ops_transition":
            return None
        return self.trigger_offset_ms - self.impact_ms

    def club_speed_for(
        self, club: Optional[str], processor: Optional[RollingBufferProcessor] = None
    ) -> Optional[float]:
        """Club speed for the club in play.

        The worker processes before the club is known; only the wedges' smooth
        club-to-ball merge picks differently, from the same timeline, without
        another FFT.
        """
        club_type = club_type_of(club)
        if club_type is ClubType.UNKNOWN or self.processed is None:
            return self.club_speed_mph
        speed, _timestamp = (processor or RollingBufferProcessor()).find_club_speed(
            self.processed.timeline,
            self.processed.ball_speed_mph,
            self.processed.ball_timestamp_ms,
            club_type=club_type,
        )
        return speed

    def to_dict(self) -> dict:
        """JSON-ready summary for the session logs."""
        out = asdict(self)
        out.pop("processed")
        out["impact_before_trigger_ms"] = self.impact_before_trigger_ms
        return {
            key: round(value, 2)
            if isinstance(value, float) and key != "trigger_timestamp"
            else value
            for key, value in out.items()
        }


@dataclass(frozen=True)
class ClubSpeedVerdict:
    """The OPS club speed for one swing, or why there is none."""

    club_speed_mph: Optional[float]
    reason: str
    ops_ball_mph: Optional[float] = None
    ti_ball_mph: Optional[float] = None
    smash: Optional[float] = None
    capture: Optional[dict] = None

    def to_record(self) -> dict:
        """The swing's ``radar.jsonl`` entry."""
        return {
            "club_speed_mph": self.club_speed_mph,
            "reason": self.reason,
            "ops_ball_mph": _rounded(self.ops_ball_mph, 2),
            "ti_ball_mph": _rounded(self.ti_ball_mph, 2),
            "smash": _rounded(self.smash, 3),
            "capture": self.capture,
        }

    def add_to(self, payload: dict) -> dict:
        """The kiosk payload with this club speed, when there is one: both
        fields or neither, as the kiosk insists."""
        if self.club_speed_mph is None:
            return payload
        out = dict(payload)
        out["club_speed_mph"] = self.club_speed_mph
        out["club_speed_source"] = CLUB_SPEED_SOURCE
        return out

    def line(self) -> str:
        """One log line."""
        if self.club_speed_mph is None:
            return f"no club speed ({self.reason})"
        if self.ti_ball_mph is None:
            return (
                f"club {self.club_speed_mph:.1f} mph (OPS ball {self.ops_ball_mph:.1f} mph"
                f" on its own, smash {self.smash:.2f})"
            )
        return (
            f"club {self.club_speed_mph:.1f} mph (OPS ball {self.ops_ball_mph:.1f} vs TI "
            f"{self.ti_ball_mph:.1f} mph, smash {self.smash:.2f})"
        )


def ball_tolerance_mph(ti_ball_mph: float) -> float:
    """How far the OPS ball speed may sit from the TI's and still be the same ball."""
    return max(BALL_AGREEMENT_MPH, BALL_AGREEMENT_FRACTION * ti_ball_mph)


def judge_club_speed(  # pylint: disable=too-many-return-statements
    capture: Optional[OPSCapture],
    ti_ball_mph: Optional[float],
    *,
    club: Optional[str] = None,
    processor: Optional[RollingBufferProcessor] = None,
) -> ClubSpeedVerdict:
    """The club speed to show for this swing, if the gates pass (module docstring)."""
    if capture is None:
        return ClubSpeedVerdict(None, "no OPS capture for this swing", ti_ball_mph=ti_ball_mph)
    summary = capture.to_dict()
    ops_ball = capture.ball_speed_mph

    def refuse(reason: str, smash: Optional[float] = None) -> ClubSpeedVerdict:
        return ClubSpeedVerdict(
            None,
            reason,
            ops_ball_mph=ops_ball,
            ti_ball_mph=ti_ball_mph,
            smash=smash,
            capture=summary,
        )

    if capture.status != "ok":
        return refuse(
            f"OPS capture {capture.status}" + (f": {capture.detail}" if capture.detail else "")
        )
    if capture.folds_above_mph is not None:
        # read at a low rate: a club over the folding speed reads as a slower one
        # (2026-12-12 14:11: 9-iron clubs of 80+ mph among 17-61 mph readings)
        return refuse(f"read at a low rate: speeds over {capture.folds_above_mph:.0f} mph fold")
    if ti_ball_mph is None or ti_ball_mph <= 0:
        # Dec 11: 10 of 31 swings had no TI ball, chips and thin strikes among
        # them, and so no club speed. The OPS's own ball stands in when its
        # swing evidence says it is the ball (faster than everything it saw
        # clearly, or a chip's), never when the club was the fastest thing
        # (16:51:42 on Nov 29: a 69 mph "ball" that was the club's approach).
        reference_ball = _ops_ball_on_its_own(capture)
        if reference_ball is None:
            return refuse("no TI ball speed to check the OPS against")
    else:
        if ops_ball is None:
            return refuse("OPS saw no ball")
        tolerance = ball_tolerance_mph(ti_ball_mph)
        if abs(ops_ball - ti_ball_mph) > tolerance:
            return refuse(
                f"ball speeds disagree: OPS {ops_ball:.1f} vs TI {ti_ball_mph:.1f} mph "
                f"(more than {tolerance:.1f})"
            )
        reference_ball = ti_ball_mph
    club_speed = capture.club_speed_for(club, processor)
    if club_speed is None or club_speed <= 0:
        return refuse("OPS found no club")
    smash = reference_ball / club_speed
    low, high = SMASH_RANGE
    if not low <= smash <= high:
        return refuse(
            f"smash {smash:.2f} outside {low:.2f}-{high:.2f} (club {club_speed:.1f} mph)",
            smash,
        )
    if not CLUB_SPEED_MPH[0] <= club_speed <= CLUB_SPEED_MPH[1]:
        return refuse(f"club {club_speed:.1f} mph outside what the kiosk takes", smash)
    return ClubSpeedVerdict(
        round(club_speed, 1),
        "ok",
        ops_ball_mph=ops_ball,
        ti_ball_mph=ti_ball_mph,
        smash=smash,
        capture=summary,
    )


# A swing as the OPS sees it from behind the ball (garage 2026-11-29, 35
# captures): every strike, 6-iron and 5-wood, gave 16-57 strong outbound
# readings at 40+ mph (the club coming through, then the ball). Triggers at
# address, a ball raked into place and a bumped camera gave none: nothing
# strong above 32 mph. Practice swings gave 12-16, but in those the camera saw
# no ball leave. The 40 mph floor, 8 mph over the fastest waggle, keeps half
# swings, punches and chips with a 40+ mph club; it must stay above waggles.
# Readings at 150+ mph are left out: the club's own second harmonic sits there
# (~174 mph off an 87 mph club).
SWING_FAST_MPH = 40.0
SWING_MAX_MPH = 150.0
SWING_STRONG_MAGNITUDE = 25.0
SWING_MIN_FAST_READINGS = 5
# The OPS's ball pick counts as the ball only when nothing clearly faster was
# in the dump: on 16:51:42 its 69 mph "ball" was the club's approach, with the
# club itself at 87-89 mph (the OPS's ~2% radial underread gives the slack).
BALL_ABOVE_CLUB_SLACK_MPH = 3.0
# A chip never reaches SWING_FAST_MPH (garage 2026-12-11 15:52:50 and 15:57:06:
# sand and lob wedge chips, club 20-25 mph, ball 30-38 mph, both seen leaving by
# the camera and both dropped). Below the full-swing floor the OPS's own club and
# ball picks count as a short swing when the ball is the faster of the two by a
# wedge's smash factor. The waggle at address (13:28:23) read a 66 mph "club":
# above CHIP_CLUB_MAX_MPH, so not a chip. The camera must also see the ball leave.
CHIP_CLUB_MIN_MPH = 8.0
CHIP_CLUB_MAX_MPH = SWING_FAST_MPH
CHIP_BALL_MIN_MPH = 12.0
CHIP_SMASH_MIN = 1.05
CHIP_SMASH_MAX = 1.9
# The ball speeds short shots need (ballistics.simulate, wedges at 20-30 deg):
# 5 yd 16-19 mph, 10 yd 23-26, 20 yd 32-37, 40 yd 46-51, 60 yd 58-63, off a club
# roughly 1.1-1.5x slower. Three of those fall outside the chip rule: a 5 yd
# chip's club is under the OPS's ~15 mph floor (no club line at all), a thin one
# leaves no faster than its club, and a 50 yd pitch's club can pass 40 mph in too
# few readings for a full swing. Such a ball counts only when the camera also
# followed it at this speed: the OPS alone reads these off a waggle too.
SHORT_BALL_MAX_MPH = 75.0
SHORT_CLUB_MAX_MPH = 55.0
SHORT_SMASH_MIN = 0.97


@dataclass(frozen=True)
class SwingEvidence:
    """What the OPS saw of one swing: was it a full swing, and did it read a ball.

    ``fast_readings`` counts strong outbound readings between SWING_FAST_MPH
    and SWING_MAX_MPH; ``fastest_clear_mph`` is the fastest of them (the club,
    or the ball when the ball's line is strong); ``ball_mph`` is the OPS's ball
    pick when it is at least as fast as everything else it saw clearly, else
    None (then it was the club, not a ball).
    """

    fast_readings: int
    fastest_clear_mph: Optional[float]
    ball_mph: Optional[float]
    # a chip (no full swing): the OPS's ball, faster than its club by a wedge's smash
    chip_ball_mph: Optional[float] = None
    # a ball at a short shot's speed the chip rule leaves out; needs the camera's track
    short_ball_mph: Optional[float] = None
    # the dump was read at a low rate (``OPSCapture.folds_above_mph``): its speeds
    # need the camera's track before they stand for the ball
    folds_above_mph: Optional[float] = None

    @property
    def full_swing(self) -> bool:
        """Whether a club came through at speed."""
        return self.fast_readings >= SWING_MIN_FAST_READINGS

    @property
    def chip(self) -> bool:
        """Whether a short swing (a chip or a pitch) sent a ball away."""
        return not self.full_swing and self.chip_ball_mph is not None

    def to_record(self) -> dict:
        """The swing's ``radar.jsonl`` entry."""
        return {
            "full_swing": self.full_swing,
            "fast_readings": self.fast_readings,
            "fastest_clear_mph": _rounded(self.fastest_clear_mph),
            "ball_mph": _rounded(self.ball_mph),
            "chip_ball_mph": _rounded(self.chip_ball_mph),
            "short_ball_mph": _rounded(self.short_ball_mph),
            "folds_above_mph": self.folds_above_mph,
        }


def swing_evidence(capture: Optional[OPSCapture]) -> Optional[SwingEvidence]:
    """What this swing's OPS dump shows; None when the OPS never read the swing."""
    if capture is None or capture.status not in ("ok", "no_ball"):
        return None
    evidence = _swing_evidence(capture)
    if capture.folds_above_mph is not None:
        evidence = replace(evidence, folds_above_mph=capture.folds_above_mph)
    return evidence


def _swing_evidence(capture: OPSCapture) -> SwingEvidence:
    processed = capture.processed
    if processed is None:
        return SwingEvidence(0, None, None)
    clear = [
        reading.speed_mph
        for reading in processed.timeline.readings
        if reading.is_outbound
        and SWING_FAST_MPH <= reading.speed_mph < SWING_MAX_MPH
        and reading.magnitude >= SWING_STRONG_MAGNITUDE
    ]
    fastest = max(clear) if clear else None
    ball = processed.ball_speed_mph
    # With no swing there is no ball to read: the 73 mph pick at address on
    # 13:28:23 was faint noise. A ball's own line can be faint (102 mph at
    # magnitude <25 on 13:44:05), so only the club needs to be clear.
    evidence = SwingEvidence(len(clear), fastest, None)
    if evidence.full_swing and ball is not None and ball >= fastest - BALL_ABOVE_CLUB_SLACK_MPH:
        return SwingEvidence(len(clear), fastest, ball)
    club = getattr(processed, "club_speed_mph", None)
    if not evidence.full_swing and _is_chip(ball, club):
        return SwingEvidence(len(clear), fastest, None, chip_ball_mph=ball)
    if not evidence.full_swing and _is_short_shot(ball, club):
        return SwingEvidence(len(clear), fastest, None, short_ball_mph=ball)
    return evidence


def _is_chip(ball: Optional[float], club: Optional[float]) -> bool:
    """A short swing's club and ball: a slow club, a ball faster by a wedge's smash."""
    if ball is None or club is None:
        return False
    if not CHIP_CLUB_MIN_MPH <= club < CHIP_CLUB_MAX_MPH or ball < CHIP_BALL_MIN_MPH:
        return False
    return CHIP_SMASH_MIN <= ball / club <= CHIP_SMASH_MAX


def _is_short_shot(ball: Optional[float], club: Optional[float]) -> bool:
    """A ball at a short shot's speed whose club was not read, or was read outside a chip's."""
    if ball is None or not CHIP_BALL_MIN_MPH <= ball <= SHORT_BALL_MAX_MPH:
        return False
    if club is None:
        return True
    return club <= SHORT_CLUB_MAX_MPH and SHORT_SMASH_MIN <= ball / club <= CHIP_SMASH_MAX


def _ops_ball_on_its_own(capture: OPSCapture) -> Optional[float]:
    """The OPS's ball speed when its swing evidence says it is the ball, else None."""
    evidence = swing_evidence(capture)
    if evidence is None:
        return None
    if evidence.ball_mph is not None:
        return evidence.ball_mph
    return evidence.chip_ball_mph if evidence.chip else None


def unseen_ti_ball(capture: Optional[OPSCapture], ti_ball_mph: Optional[float]) -> Optional[float]:
    """The OPS's own ball when the TI's ball is faster than anything the OPS saw; else None.

    Garage 2026-12-11 17:33: two sand wedge chips went up at 75 and 96 mph from
    the TI (clean-looking tracks, 14 and 22 points). The OPS read 40 and 44 mph
    balls off 27-31 mph clubs and nothing outbound above 57 mph. The OPS reads
    the whole swing (to ~200 mph), so a ball faster than all of it, by more
    than the two radars' agreement tolerance, was never there. Only when the
    OPS's swing evidence names a ball of its own; a TI slower than the OPS is
    ``credible_ball``'s question, not this one.
    """
    if capture is None or capture.processed is None or ti_ball_mph is None:
        return None
    if capture.folds_above_mph is not None:
        # read at a low rate, its "nothing faster" says nothing above the folding
        # speed, and its own ball can be a folded one: the TI's ball stands
        return None
    own = _ops_ball_on_its_own(capture)
    if own is None:
        return None
    outbound = [r.speed_mph for r in capture.processed.timeline.readings if r.is_outbound]
    if not outbound or ti_ball_mph - max(outbound) <= ball_tolerance_mph(ti_ball_mph):
        return None
    return own


# The OPS's club pick can be a slow part of the swing: four woods of 2026-12-23
# (#26, #56, #77, #83) read 79-89 mph beside a clear 102-111, so a 153-166 mph
# ball looked like smash 1.8-2.1. The fastest clear reading stands for the club
# when the ball is this much faster than it: nearer, it is the ball's own line.
FASTEST_CLUB_MIN_SMASH = 1.2
# Which radar's ball goes up when the TI and the OPS disagree (``pick_ball``).
# Garage round 2026-12-23 #42 (seq 65), a 6-iron: the TI posted 79.4 mph off a
# clutter line the Net cap had cut at 2.77 m, the OPS read the ball at 114.2 off
# an 82.7 mph club and was refused as "ball speeds disagree". 79.4 / 82.7 = 0.96
# is no strike; 114.2 / 82.7 = 1.38 is a 6-iron's. A ball faster than its club by
# at least SMASH_MIN and by no more than the club's typical smash plus
# SMASH_HIGH_SLACK (at most SMASH_HIGH_MAX) is physical.
SMASH_MIN = 1.0
SMASH_HIGH_SLACK = 0.12
SMASH_HIGH_MAX = 1.6
# A TI line of quality "low" that sits this far under the OPS's ball (and inside
# ball_tolerance_mph) gives way to it: on 2026-12-23 (#4, 5, 9, 47, 70) and
# 2026-12-19 the capped low TI read 3-5 mph under an OPS that the uncapped TI
# agreed with to ~1 mph.
LOW_TI_UNDER_MPH = 2.0
# A dump read at a low rate folds speeds above ``folds_above_mph``: a TI ball
# at this share of that or more may have folded, so the OPS can't overrule it.
FOLDED_TI_SHARE = 0.9


def physical_smash(club: Optional[str]) -> tuple[float, float]:
    """The (low, high) ball/club speed ratio a real strike with ``club`` gives."""
    optimal = get_club_physics(club_type_of(club)).optimal_smash
    return SMASH_MIN, min(SMASH_HIGH_MAX, optimal + SMASH_HIGH_SLACK)


@dataclass(frozen=True)
class BallPick:
    """The OPS's ball in place of the TI's, and why (``pick_ball``)."""

    ball_mph: float
    reason: str  # "smash", "capped" or "low_quality"
    ops_ball_mph: float
    ti_ball_mph: float
    club_mph: Optional[float] = None
    ops_smash: Optional[float] = None
    ti_smash: Optional[float] = None

    def to_record(self) -> dict:
        """The swing's ``radar.jsonl`` entry."""
        return {
            "reason": self.reason,
            "ops_ball_mph": _rounded(self.ops_ball_mph, 2),
            "ti_ball_mph": _rounded(self.ti_ball_mph, 2),
            "club_mph": _rounded(self.club_mph, 2),
            "ops_smash": _rounded(self.ops_smash, 3),
            "ti_smash": _rounded(self.ti_smash, 3),
        }


def pick_ball(  # pylint: disable=too-many-return-statements
    capture: Optional[OPSCapture],
    ti_ball_mph: Optional[float],
    *,
    club: Optional[str] = None,
    ti_quality: Optional[str] = None,
    ti_capped: bool = False,
    processor: Optional[RollingBufferProcessor] = None,
) -> Optional[BallPick]:
    """The OPS's ball when it, not the TI's, is the strike's; None keeps the TI's.

    Only an OPS ball that is the fastest thing the OPS saw clearly counts
    (``swing_evidence``): an OPS "ball" under the club was the club (2026-12-23
    #19: OPS 75.3 mph off a 112 mph club, TI 154). Then:

    * the two disagree (``ball_tolerance_mph``): the OPS's wins when its ball is
      physical against the OPS's club (``physical_smash``) and the TI's is not,
      or the TI's line ended at the Net cap (``ti_capped``: it was cut there);
    * they disagree and neither ball is physical against the club, but the OPS's
      is, and the TI's is not, against the fastest thing the OPS saw clearly
      below its ball (FASTEST_CLUB_MIN_SMASH): the OPS's wins;
    * they disagree and neither ball is physical against either: it can't be
      settled, and the pick's reason is "unsure" (the hit is kept as unsure,
      never sent to a simulator, not posted at either number);
    * they agree, but the TI's line is of quality "low" and LOW_TI_UNDER_MPH or
      more under the OPS's: the OPS's wins.

    The club is the OPS's own pick for no club in particular (its plateau before
    the ball), not the wedges' terminal pick, which sits at the ball. A chip's
    ball (``SwingEvidence.chip``) counts too, against the club's own pick
    (``club_speed_for``: a wedge's is read before the ball's line appears):
    2026-12-19 17:49:45, a lob wedge chip, the TI read 63.5 mph (smash 2.07 off
    the 30.6 mph club) and the OPS 34.6 (1.13), and the 63.5 went up.
    """
    if capture is None or capture.status != "ok" or ti_ball_mph is None or ti_ball_mph <= 0:
        return None
    folds = capture.folds_above_mph
    if folds is not None and ti_ball_mph >= FOLDED_TI_SHARE * folds:
        # read at a low rate (2026-12-12 14:11, 10 ksps): a TI ball that fast
        # folded back into the OPS's readings, which can't overrule it
        return None
    evidence = swing_evidence(capture)
    if evidence is None:
        return None
    if evidence.ball_mph is not None:
        ops_ball = evidence.ball_mph
        club_mph = capture.club_speed_mph
    elif evidence.chip:
        ops_ball = evidence.chip_ball_mph
        club_mph = capture.club_speed_for(club, processor)
    else:
        return None
    has_club = club_mph is not None and club_mph > 0
    ops_smash = ops_ball / club_mph if has_club else None
    ti_smash = ti_ball_mph / club_mph if has_club else None

    def pick(reason: str) -> BallPick:
        return BallPick(ops_ball, reason, ops_ball, ti_ball_mph, club_mph, ops_smash, ti_smash)

    if abs(ops_ball - ti_ball_mph) <= ball_tolerance_mph(ti_ball_mph):
        if ti_quality == "low" and ops_ball - ti_ball_mph >= LOW_TI_UNDER_MPH:
            return pick("low_quality")
        return None
    if not has_club:
        return None
    low, high = physical_smash(club)
    ops_physical = low <= ops_smash <= high
    ti_physical = low <= ti_smash <= high
    if ops_physical and not ti_physical:
        return pick("smash")
    if ops_physical and ti_capped:
        return pick("capped")
    if not ops_physical and not ti_physical:
        fastest = evidence.fastest_clear_mph
        if fastest is not None and fastest > club_mph:
            by_fastest, ti_by_fastest = ops_ball / fastest, ti_ball_mph / fastest
            if FASTEST_CLUB_MIN_SMASH <= by_fastest <= high and not low <= ti_by_fastest <= high:
                return BallPick(
                    ops_ball, "smash", ops_ball, ti_ball_mph, fastest, by_fastest, ti_by_fastest
                )
        return pick("unsure")
    return None


# The board's own trigger (module docstring). The bench test
# (test_ops243_self_trigger.py) shows what a club reads.
SELF_TRIGGER_MPH = 25.0
# How strong the echo must be (the board's SM). With nobody there it started on noise 3
# times in 20 s at 25 and never at 50 to 400 (2026-12-24, 20 s each). Scaled from those
# three noise dumps, 209 of 212 saved real strikes reach 50 and 207 reach 100. The five
# that don't are chips with the ball under 24 mph; the weakest full shot is near 580.
SELF_TRIGGER_MAGNITUDE = 100
SELF_START_LEAD_S = 0.021
# How often the port is looked at for a dump the board started itself.
SELF_POLL_S = 0.004
# What is in the port is a dump if its first marker is there within this long; else
# a stray reply, which must not hold up a camera trigger. This many in a row are the
# end of a dump whose start was lost, after which the board waits to be re-armed.
OWN_DUMP_WAIT_S = 0.03
STRAY_LIMIT = 5
STRAY_WINDOW_S = 1.0
# This many dumps the board started with no ball and no club in them, within
# SELF_FALSE_WINDOW_S, and its own trigger is turned off: each one leaves the
# radar deaf for ~2.5 s, which would cost more hits than it catches.
SELF_FALSE_LIMIT = 6
SELF_FALSE_WINDOW_S = 60.0
# A lamp in view starts it each time it is armed, and says so itself: this many are enough.
SELF_LAMP_LIMIT = 2
# Turned off, it is tried again after this long: the lamp may be off, or the rig moved.
SELF_PAUSE_S = 600.0

# Anything lit or run by the mains in the radar's view (a tube's gas, a lamp's supply)
# echoes twice a cycle, 120 times a second, as if it moved both ways at 13 to 60 mph.
# On 2026-12-24 one started the radar (at level 25) 9 times in 21 s, and three were read as a ball at
# 17 to 20 mph. Its echo over one 1/120 s, the median of all of them, peaks at 7 to 14
# times its own middle; in 382 dumps from the mat never above 3.0. Nothing else moved
# when no moment stands above that peak: 1.3 times it at most in the nine, 1.6 or more
# with any saved ball of 20 mph and up laid over them.
MAINS_PULSE_HZ = 120
MAINS_PULSE_MIN_PEAK = 5.0
MAINS_PULSE_MAX_OTHER = 1.5
MAINS_PULSE_MIN_COUNT = 5
MAINS_PULSE_MPH = (25.0, 60.0)
MAINS_OTHER_MIN_MPH = 15.0
MAINS_DETAIL = "only something pulsing with the mains, 120 times a second: a lamp in view?"


def only_mains_pulse(capture: IQCapture, sample_rate: int = SAMPLE_RATE_KSPS * 1000) -> bool:
    """Whether a dump shows a lamp's 120 Hz pulse and nothing else that moves."""
    signal = np.asarray(capture.i_samples, float) + 1j * np.asarray(capture.q_samples, float)
    sampled = np.flatnonzero(signal)
    if not sampled.size:
        return False
    period = sample_rate // MAINS_PULSE_HZ
    # A dump started just after PA begins with zeros, then steps up to the board's level.
    started_late = sampled[0] > 0
    signal = signal[sampled[0] :]
    if len(signal) < (MAINS_PULSE_MIN_COUNT + 3) * period:
        return False
    spectrum = np.fft.fft(signal - signal.mean())
    # the fastest speed this rate can show is half of it
    mph = np.abs(np.fft.fftfreq(len(signal))) * 2 * folding_speed_mph(sample_rate)

    def by_pulse(band) -> np.ndarray:
        level = np.abs(np.fft.ifft(spectrum * band))[period if started_late else 0 :]
        count = len(level) // period
        # the filter smears the dump's two ends into each other
        return level[: count * period].reshape(count, period)[1:-1]

    low, high = MAINS_PULSE_MPH
    pulse = np.median(by_pulse((mph >= low) & (mph <= high)), axis=0)
    if pulse.max() < MAINS_PULSE_MIN_PEAK * np.median(pulse):
        return False
    moving = by_pulse(mph >= MAINS_OTHER_MIN_MPH)
    return bool(moving.max() <= MAINS_PULSE_MAX_OTHER * np.median(moving, axis=0).max())


def _default_radar(port: str):
    from .ops243 import OPS243Radar  # pylint: disable=import-outside-toplevel

    return OPS243Radar(port=port)


def arm_self_trigger(
    radar,
    mph: float,
    magnitude: int,
    *,
    pre_trigger_segments: int = DEFAULT_PRE_TRIGGER_SEGMENTS,
    transmit_power: int = DEFAULT_TRANSMIT_POWER,
) -> None:
    """Set the board to start a dump itself, and to answer ``S!``, from now on.

    Ends with ``PA``: after a change of settings the board samples again only then.
    Without it, on the bench of 2026-12-24, the first ``S!`` after the setup got no
    answer; after the re-arm's ``PA`` every one did.
    """
    radar.configure_for_internal_speed_trigger(
        trigger_threshold_mph=mph,
        pre_trigger_segments=pre_trigger_segments,
        trigger_magnitude=magnitude,
        sample_rate_ksps=SAMPLE_RATE_KSPS,
        transmit_power=transmit_power,
    )
    if not radar.rearm_internal_speed_trigger(SAMPLE_RATE_KSPS):
        raise ConnectionError("the OPS243 did not take the command to start sampling")


class OPS243ClubSpeed(threading.Thread):
    """Owns the OPS243 in rolling-buffer mode and dumps it on each camera trigger.

    Start it, call ``trigger(timestamp)`` from the trigger path (never blocks:
    it only queues the time), and collect with ``verdict_for``. A missing or
    unresponsive radar prints one warning and turns the feature off; the
    recorder carries on without club speed.
    """

    # pylint: disable=too-many-instance-attributes

    def __init__(  # pylint: disable=too-many-arguments
        self,
        port: str = DEFAULT_PORT,
        *,
        pre_trigger_segments: int = DEFAULT_PRE_TRIGGER_SEGMENTS,
        transmit_power: int = DEFAULT_TRANSMIT_POWER,
        save_path: Optional[Path] = None,
        radar_factory: Callable[[str], object] = _default_radar,
        processor: Optional[RollingBufferProcessor] = None,
        clock: Callable[[], float] = time.time,
        log: Callable[[str], None] = print,
        keep: int = 16,
        retry_s: Optional[float] = None,
        self_trigger_mph: Optional[float] = None,
        self_trigger_magnitude: int = SELF_TRIGGER_MAGNITUDE,
        on_self_start: Optional[Callable[[float, float], Optional[float]]] = None,
    ):
        """``self_trigger_mph`` lets the board start a dump itself. ``on_self_start``
        is then called with the swing's wall time and how many seconds ago it was,
        as soon as such a dump starts (it must be quick: the dump is arriving). It
        returns the time to keep the capture under, or None for the one it was given.
        """
        super().__init__(name="ops243-club-speed", daemon=True)
        if not 1 <= pre_trigger_segments <= SEGMENTS:
            # S#0 keeps nothing from before the trigger, and the impact is before it.
            raise ValueError(f"pre_trigger_segments must be 1-{SEGMENTS}")
        if not 0 <= transmit_power <= 7:
            raise ValueError("transmit_power must be 0 (max) to 7 (min)")
        self.port = port
        self.pre_trigger_segments = pre_trigger_segments
        self.transmit_power = transmit_power
        self.pre_ms, self.post_ms = split_ms(pre_trigger_segments)
        self.save_path = save_path
        self.radar_factory = radar_factory
        self.processor = processor or RollingBufferProcessor()
        self.clock = clock
        self.log = log
        # Seconds between tries to reach a radar that does not answer; None gives up.
        self.retry_s = retry_s
        self.self_trigger_mph = self_trigger_mph
        self.self_trigger_magnitude = self_trigger_magnitude
        self.on_self_start = on_self_start
        # Whether the board is set to start a dump itself right now, how many it
        # started, and when the ones with nothing in them were.
        self.self_trigger_on = False
        self.self_starts = 0
        self._strays: deque[float] = deque(maxlen=STRAY_LIMIT)
        # when each was, and whether it was a lamp's
        self._false_starts: deque[tuple[float, bool]] = deque()
        self._self_paused_until: Optional[float] = None
        self.radar = None
        self.enabled = True
        self.off_reason: Optional[str] = None
        self.refused = 0
        self.unsolicited = 0
        self._saved = 0
        self._triggers: queue.Queue[Optional[float]] = queue.Queue(maxsize=1)
        self._results: deque[OPSCapture] = deque(maxlen=keep)
        self._condition = threading.Condition()
        # _armed: a trigger now gets a dump (the trigger path reads it).
        # _needs_rearm: the worker owes the board a re-arm (its own state).
        self._armed = False
        self._needs_rearm = False
        self._in_flight: Optional[float] = None
        self._failures = 0
        # Re-arms in a row after which the board did not tell its rate.
        self._rate_silences = 0
        # Seconds from a camera trigger until the board was re-armed after its dump.
        self.rearm_times: deque[float] = deque(maxlen=REARM_KEEP)
        # ``overload_pct`` of each dump with a ball in it.
        self.overloads: deque[float] = deque(maxlen=REARM_KEEP)
        self._stop_event = threading.Event()

    # -- the trigger path ---------------------------------------------------

    @property
    def armed(self) -> bool:
        """Whether a trigger now would get a dump."""
        with self._condition:
            return self._armed and self.enabled

    def trigger(self, timestamp: float) -> bool:
        """Queue a camera trigger for ``S!``; False when the OPS can't take it now.

        Called on the camera's trigger path: it takes a lock and queues a
        float, never touching the serial port.
        """
        timestamp = float(timestamp)
        with self._condition:
            if not self.enabled:
                return False
            why = None
            if self.radar is None:
                why = "the OPS243 is still starting"
            elif self._in_flight is not None:
                why = "the last dump is still in flight"
            elif not self._armed:
                why = "the OPS243 is re-arming after the last dump"
            else:
                try:
                    self._triggers.put_nowait(timestamp)
                except queue.Full:
                    why = "the last trigger is still queued"
            if why is not None:
                self.refused += 1
                self._results.append(OPSCapture(timestamp, "refused", detail=why))
                self._condition.notify_all()
                return False
            self._in_flight = timestamp
            self._armed = False
        return True

    # -- results by trigger time --------------------------------------------

    def near(
        self, timestamp: float, tolerance_s: float = MATCH_TOLERANCE_S
    ) -> Optional[OPSCapture]:
        """The capture triggered closest to ``timestamp``, within the tolerance."""
        with self._condition:
            return self._closest(timestamp, tolerance_s)

    def _closest(self, timestamp: float, tolerance_s: float) -> Optional[OPSCapture]:
        items = [
            item for item in self._results if abs(item.trigger_timestamp - timestamp) <= tolerance_s
        ]
        if not items:
            return None
        return min(items, key=lambda item: abs(item.trigger_timestamp - timestamp))

    def wait_near(
        self,
        timestamp: float,
        timeout_s: float = RESULT_WAIT_S,
        tolerance_s: float = MATCH_TOLERANCE_S,
    ) -> Optional[OPSCapture]:
        """``near``, waiting up to ``timeout_s`` only while this swing's own capture
        is still in flight. A swing the OPS never took returns at once."""
        deadline = time.monotonic() + timeout_s
        with self._condition:
            while True:
                found = self._closest(timestamp, tolerance_s)
                if found is not None:
                    return found
                pending = self._in_flight
                if pending is None or abs(pending - timestamp) > tolerance_s:
                    return None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._condition.wait(remaining)

    def verdict_for(
        self,
        timestamp: float,
        ti_ball_mph: Optional[float],
        *,
        club: Optional[str] = None,
        wait_s: float = RESULT_WAIT_S,
    ) -> ClubSpeedVerdict:
        """This swing's club speed, or why there is none."""
        capture = self.wait_near(timestamp, wait_s)
        if capture is None and not self.enabled:
            return ClubSpeedVerdict(
                None, f"OPS243 off: {self.off_reason or 'stopped'}", ti_ball_mph=ti_ball_mph
            )
        if capture is None and self.near_in_flight(timestamp):
            return ClubSpeedVerdict(
                None, "OPS dump still in flight (waited too long)", ti_ball_mph=ti_ball_mph
            )
        return judge_club_speed(capture, ti_ball_mph, club=club, processor=self.processor)

    def unseen_ti_ball_for(
        self, timestamp: float, ti_ball_mph: Optional[float], *, wait_s: float = RESULT_WAIT_S
    ) -> Optional[float]:
        """``unseen_ti_ball`` for this swing's capture."""
        return unseen_ti_ball(self.wait_near(timestamp, wait_s), ti_ball_mph)

    def ball_pick_for(
        self,
        timestamp: float,
        ti_ball_mph: Optional[float],
        *,
        club: Optional[str] = None,
        ti_quality: Optional[str] = None,
        ti_capped: bool = False,
        wait_s: float = RESULT_WAIT_S,
    ) -> Optional[BallPick]:
        """``pick_ball`` for this swing's capture."""
        return pick_ball(
            self.wait_near(timestamp, wait_s),
            ti_ball_mph,
            club=club,
            ti_quality=ti_quality,
            ti_capped=ti_capped,
            processor=self.processor,
        )

    def evidence_for(
        self, timestamp: float, *, wait_s: float = RESULT_WAIT_S
    ) -> Optional[SwingEvidence]:
        """What the OPS saw of this swing (``swing_evidence``); None if it never read it."""
        return swing_evidence(self.wait_near(timestamp, wait_s))

    def near_in_flight(self, timestamp: float) -> bool:
        """Whether this swing's capture is still being read from the OPS."""
        with self._condition:
            pending = self._in_flight
        return pending is not None and abs(pending - timestamp) <= MATCH_TOLERANCE_S

    # -- the worker thread --------------------------------------------------

    def run(self) -> None:
        """Serve triggers; with ``retry_s``, go back to a radar that went away.

        Round of 2026-12-19: after a power blip the OPS243 answered nothing at
        startup, the recorder ran on without it and eight swings were lost.
        """
        while True:
            self._serve()
            if self.retry_s is None or self._stop_event.wait(self.retry_s):
                return

    def _serve(self) -> None:
        """Connect and take triggers until stopped or the radar is given up on."""
        try:
            self.radar = self._open()
        except Exception as error:  # pylint: disable=broad-exception-caught
            self._turn_off(f"no OPS243 on {self.port} ({error})")
            return
        with self._condition:
            self._armed = True
            self.enabled = True
            self.off_reason = None
        self._failures = 0
        self._needs_rearm = False
        self.log(
            f"OPS243 club speed on {self.port} at {self.radar.baud} baud: S#"
            f"{self.pre_trigger_segments} keeps {self.pre_ms:.0f} ms before each camera "
            f"trigger and {self.post_ms:.0f} ms after"
        )
        try:
            while self.enabled and not self._stop_event.is_set():
                try:
                    timestamp = self._triggers.get(
                        timeout=SELF_POLL_S if self.self_trigger_on else 0.25
                    )
                except queue.Empty:
                    self._idle()
                    continue
                if timestamp is None:
                    break
                self._take(timestamp)
        except Exception as error:  # pylint: disable=broad-exception-caught
            self._turn_off(f"OPS243 stopped: {error}")
        finally:
            self._close()

    def stop(self, timeout_s: float = 6.0) -> None:
        """Stop the thread; a dump in flight is allowed to finish."""
        self._stop_event.set()
        try:
            self._triggers.put_nowait(None)
        except queue.Full:
            pass
        if self.is_alive():
            self.join(timeout=timeout_s)

    def _open(self):
        radar = self.radar_factory(self.port)
        try:
            radar.connect(idle_first=True)
            dump_s = radar.DUMP_BYTES / radar.bytes_per_second
            if dump_s > MAX_DUMP_S:
                raise ConnectionError(
                    f"its UART only reached {radar.baud} baud, {dump_s:.0f} s per dump"
                )
            self._configure(radar)
        except Exception:
            radar.disconnect()
            raise
        return radar

    def _configure(self, radar) -> None:
        """Set the board to its rolling buffer, with its own trigger when asked for.

        A board that will not take its own trigger (older firmware) is set up
        without it: the camera's trigger works as before.
        """
        self.self_trigger_on = False
        if self.self_trigger_mph is not None and self._self_paused_until is None:
            try:
                arm_self_trigger(
                    radar,
                    self.self_trigger_mph,
                    self.self_trigger_magnitude,
                    pre_trigger_segments=self.pre_trigger_segments,
                    transmit_power=self.transmit_power,
                )
                self.self_trigger_on = True
                self.log(
                    f"OPS243 starts recordings itself at {self.self_trigger_mph:g} mph,"
                    f" level {self.self_trigger_magnitude}"
                )
                return
            except (RuntimeError, ValueError) as error:
                self.self_trigger_mph = None
                self.log(f"OPS243 can't start a recording itself ({error}); the camera still does")
        radar.configure_for_rolling_buffer(
            pre_trigger_segments=self.pre_trigger_segments,
            sample_rate_ksps=SAMPLE_RATE_KSPS,
            transmit_power=self.transmit_power,
        )

    def _close(self) -> None:
        with self._condition:
            self._armed = False
            self._condition.notify_all()
        if self.radar is not None:
            try:
                self.radar.disconnect()
            except Exception:  # pylint: disable=broad-exception-caught
                logger.debug("[OPS-CLUB] disconnect failed", exc_info=True)

    def _turn_off(self, reason: str) -> None:
        """One warning, then the feature is off: for the rest of the run, or
        until a retry (``retry_s``) reaches the radar again."""
        with self._condition:
            already_off = not self.enabled
            self.enabled = False
            self.off_reason = reason
            self._armed = False
            self._in_flight = None
            self._condition.notify_all()
        if self.retry_s is None:
            self._stop_event.set()
        if not already_off:
            self.log(f"WARNING: OPS243 club speed off: {reason}. Swings go on without club speed.")
            logger.warning("[OPS-CLUB] off: %s", reason)

    def _idle(self) -> None:
        """Between swings: retry a failed re-arm; clear a dump nobody asked for."""
        if self._needs_rearm:
            self._rearm()
            return
        serial_port = getattr(self.radar, "serial", None)
        if serial_port is None or not serial_port.in_waiting:
            paused_until = self._self_paused_until
            if paused_until is not None and self.clock() >= paused_until:
                self._resume_self_trigger()
            return
        with self._condition:
            if self._in_flight is not None:
                return  # a trigger just arrived; its S! comes next
            self._armed = False
        if self.self_trigger_on:
            self._take_self_started()
            return
        # HOST_INT still wired to the faulty sound sensor, or line noise: the
        # board dumped on its own and now idles until re-armed.
        self.unsolicited += 1
        if self.unsolicited == 1 or self.unsolicited % 10 == 0:
            self.log(
                f"OPS243 sent a dump nobody asked for ({self.unsolicited} so far; "
                "HOST_INT?); re-arming"
            )
        self._rearm()

    def _take(self, timestamp: float) -> None:
        """One trigger: S!, read, process, keep the result, re-arm."""
        before_send = self.clock()
        send_delay_ms = (before_send - timestamp) * 1000.0
        if send_delay_ms > self.pre_ms:
            # The impact has already left the buffer; a dump would only make
            # the OPS deaf for the next swing. It is still armed.
            self._keep(
                OPSCapture(
                    timestamp,
                    "late",
                    detail=(
                        f"S! would go {send_delay_ms:.0f} ms after the camera trigger; "
                        f"the buffer holds {self.pre_ms:.0f} ms before it"
                    ),
                    send_delay_ms=send_delay_ms,
                ),
                rearmed=True,
            )
            return
        own = False
        try:
            # The board may be sending this swing already: S! would clear the start
            # of that dump out of the port.
            own = self.self_trigger_on and bool(self.radar.serial.in_waiting)
            if own:
                response = self._read_own_dump()
                own = bool(response)  # else a stray reply to a command
            if not own:
                response = self._ask_for_dump()
                own = self._answered_too_soon()
            if len(response) < self.radar.BROKEN_REPLY_BYTES:
                result = self._ask_again(timestamp, response, before_send)
            else:
                result = self._process(timestamp, response, sent_by=before_send, self_started=own)
        except Exception as error:  # pylint: disable=broad-exception-caught
            result = OPSCapture(timestamp, "no_dump", detail=f"{type(error).__name__}: {error}")
        # S! is written microseconds after this thread picks the trigger up.
        result.send_delay_ms = send_delay_ms
        self._finish_take(timestamp, result)

    def _ask_for_dump(self) -> str:
        return self.radar.trigger_capture(timeout=DUMP_TIMEOUT_S, quiet_s=BROKEN_REPLY_QUIET_S)

    def _ask_again(self, timestamp: float, broken: str, before_send: float) -> OPSCapture:
        """S! once more, after a reply that broke off before its dump.

        The second dump is this swing's only when the board had stopped sampling and
        kept its buffer (``_held_its_buffer``). Else it shows the moment after the ball
        had gone, and "no ball" read off that would be false."""
        text = f"{len(broken)} bytes back from S!: {broken[:BROKEN_REPLY_SHOWN]!r}"
        waited_s = self.clock() - before_send
        response = self._ask_for_dump()
        whole = len(response) >= self.radar.BROKEN_REPLY_BYTES
        if whole and self._held_its_buffer(broken, response):
            result = self._process(timestamp, response, sent_by=before_send)
            result.detail = "; ".join(filter(None, (result.detail, f"asked twice ({text})")))
            result.ops_trigger_lag_ms = None  # timed from the second S!
        else:
            again = (
                "asked again, it sent a later moment"
                if whole
                else f"asked again: {len(response)} bytes: {response[:BROKEN_REPLY_SHOWN]!r}"
            )
            result = OPSCapture(
                timestamp,
                "no_dump",
                detail=f"{text}; {again}",
                dump_s=self.clock() - before_send,
                response_bytes=len(broken),
            )
        self.log(f"OPS243 broke off its answer after {waited_s:.2f} s ({result.detail})")
        return result

    @staticmethod
    def _held_its_buffer(broken: str, response: str) -> bool:
        """Whether a second S!'s dump is the buffer the first one had stopped at: only
        the same sample time proves it. How soon the dump begins does not."""
        first, second = (SAMPLE_TIME.search(text) for text in (broken, response))
        return first is not None and second is not None and first[1] == second[1]

    def _read_own_dump(self, on_first_byte: Optional[Callable[[], None]] = None) -> str:
        """The dump the board started itself, whose first bytes are in the port."""
        return self.radar.wait_for_hardware_trigger(
            timeout=OWN_DUMP_WAIT_S,
            discard_pending_input=False,
            on_first_byte=on_first_byte,
        )

    def _answered_too_soon(self) -> bool:
        """Whether S!'s dump began sooner than any answer to S! does: the board had
        triggered itself first, and this is its own dump."""
        if not self.self_trigger_on:
            return False
        sent = getattr(self.radar, "last_software_trigger_timestamp", None)
        first = getattr(self.radar, "last_software_trigger_first_byte_timestamp", None)
        if sent is None or first is None:
            return False
        return (first - sent) * 1000.0 < self.post_ms - ANSWER_EARLY_MS

    def _take_self_started(self) -> None:
        """A dump the board started itself: tell the recorder, read it, keep it."""
        seen = self.clock()
        swing = seen - self.post_ms / 1000.0 + SELF_START_LEAD_S
        kept_as = {"timestamp": swing, "dump": False}

        def started() -> None:
            kept_as["dump"] = True
            self.self_starts += 1
            with self._condition:
                self._in_flight = swing
            if self.on_self_start is None:
                return
            try:
                taken_as = self.on_self_start(swing, max(0.0, self.clock() - swing))
            except Exception as error:  # pylint: disable=broad-exception-caught
                self.log(f"OPS243: starting a recording failed: {error!r}")
                return
            if taken_as is not None:
                kept_as["timestamp"] = float(taken_as)
                with self._condition:
                    self._in_flight = kept_as["timestamp"]

        try:
            response = self._read_own_dump(started)
            if not kept_as["dump"]:
                self._note_stray(seen)
                return
            self._strays.clear()
            result = self._process(kept_as["timestamp"], response, sent_by=seen, self_started=True)
        except Exception as error:  # pylint: disable=broad-exception-caught
            result = OPSCapture(
                kept_as["timestamp"], "no_dump", detail=f"{type(error).__name__}: {error}"
            )
        self._finish_take(kept_as["timestamp"], result, false_start=self._false_start(result))

    def _note_stray(self, now: float) -> None:
        """Bytes that were no dump: carry on, or re-arm after the end of a lost one."""
        self._strays.append(now)
        if len(self._strays) == STRAY_LIMIT and 0 <= now - self._strays[0] <= STRAY_WINDOW_S:
            self._strays.clear()
            self.unsolicited += 1
            self._rearm()
            return
        with self._condition:
            self._armed = True

    def _false_start(self, result: OPSCapture) -> Optional[str]:
        """Why the board's own trigger should stop for now, when it keeps firing on nothing."""
        if result.status != "no_ball":
            return None
        now = self.clock()
        self._false_starts.append((now, result.detail == MAINS_DETAIL))
        while now - self._false_starts[0][0] > SELF_FALSE_WINDOW_S:
            self._false_starts.popleft()
        lamps = sum(lamp for _at, lamp in self._false_starts)
        if lamps >= SELF_LAMP_LIMIT:
            return f"its own trigger fired {lamps} times on {MAINS_DETAIL}"
        if len(self._false_starts) >= SELF_FALSE_LIMIT:
            return (
                f"its own trigger fired {SELF_FALSE_LIMIT} times in"
                f" {SELF_FALSE_WINDOW_S:.0f} s with no ball"
            )
        return None

    def _pause_self_trigger(self, why: str) -> None:
        """The board's own trigger off for ``SELF_PAUSE_S``; the camera's goes on."""
        self._false_starts.clear()
        self._self_paused_until = self.clock() + SELF_PAUSE_S
        self._configure_again(f"{why}; off for {SELF_PAUSE_S / 60:.0f} minutes")

    def _resume_self_trigger(self) -> None:
        with self._condition:
            if self._in_flight is not None:
                return  # a trigger just arrived; this waits
            self._armed = False
        self._self_paused_until = None
        self._configure_again("trying its own trigger again")

    def _finish_take(
        self, timestamp: float, result: OPSCapture, *, false_start: Optional[str] = None
    ) -> None:
        """Keep a dump's result and re-arm the board, or set it up again.

        ``false_start`` turns its own trigger off instead of re-arming it: armed first,
        it fired again in the middle of the new settings (2026-12-24)."""
        self._keep(result, rearmed=False)
        if result.status in ("no_dump", "unparseable"):
            self._failures += 1
            if self._failures >= MAX_CONSECUTIVE_FAILURES:
                self._turn_off(
                    f"{self._failures} triggers in a row got no readable dump ({result.detail})"
                )
                return
        else:
            self._failures = 0
        # a dump read at the board's fallen-back setting still means it must be set up again
        if result.status == "wrong_rate" or "read as S#" in result.detail:
            self._configure_again(result.detail)
            return
        if false_start:
            self._pause_self_trigger(false_start)
            return
        self._rearm()
        self._note_rearm(timestamp, result)

    def _note_rearm(self, timestamp: float, result: OPSCapture) -> None:
        """Time from the camera trigger until this dump's re-arm, so the wait
        before Ready is measured: kept, and saved beside the dumps."""
        with self._condition:
            armed = self._armed
        if not armed:
            return
        seconds = self.clock() - timestamp
        self.rearm_times.append(seconds)
        if self.save_path is None:
            return
        entry = {
            "trigger_timestamp": timestamp,
            "status": result.status,
            "dump_s": None if result.dump_s is None else round(result.dump_s, 3),
            "armed_after_s": round(seconds, 3),
        }
        if "bytes back from S!" in result.detail:
            entry["detail"] = result.detail
        try:
            path = self.save_path.with_name(REARM_LOG_NAME)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")
            sync_soon(path)
        except OSError as error:
            logger.warning("[OPS-CLUB] could not save the re-arm time: %s", error)

    def rearm_summary(self) -> str:
        """One line on how long the OPS243 took to re-arm after a trigger."""
        times = sorted(self.rearm_times)
        if not times:
            return "OPS243: no re-arm timed"
        return (
            f"OPS243 re-armed {len(times)} time(s) after a trigger: median "
            f"{statistics.median(times):.2f} s, worst {times[-1]:.2f} s"
        )

    def overload_summary(self) -> str:
        """One line on how much of the session's ball dumps the OPS243 clipped."""
        shares = sorted(self.overloads)
        if not shares:
            return "OPS243: no ball dump to judge its transmit power by"
        return (
            f"OPS243 at P{self.transmit_power}: {len(shares)} ball dump(s), samples clipped "
            f"median {statistics.median(shares):.1f}%, worst {shares[-1]:.1f}%"
        )

    def _configure_again(self, why: str) -> None:
        """Set the board up from scratch (rate included) instead of a plain re-arm."""
        self.log(f"OPS243 off its setting ({why}); setting the OPS243 up again")
        logger.warning("[OPS-CLUB] %s; configuring again", why)
        try:
            self._configure(self.radar)
        except Exception as error:  # pylint: disable=broad-exception-caught
            self._turn_off(f"could not set the OPS243 up again ({error})")
            return
        self._needs_rearm = False
        with self._condition:
            self._armed = True
            self._condition.notify_all()

    def _process(
        self, timestamp: float, response: str, *, sent_by: float, self_started: bool = False
    ) -> OPSCapture:
        """Parse and process one dump into the swing's OPSCapture."""
        if self_started:
            # whichever read it: the port's own dump, or an S! it had come before
            first_byte = max(
                getattr(self.radar, "last_hardware_trigger_first_byte_timestamp", None) or 0.0,
                getattr(self.radar, "last_software_trigger_first_byte_timestamp", None) or 0.0,
            )
            first_byte = first_byte or None
            sent = (first_byte or sent_by) - self.post_ms / 1000.0
        else:
            sent = getattr(self.radar, "last_software_trigger_timestamp", None) or sent_by
            first_byte = getattr(self.radar, "last_software_trigger_first_byte_timestamp", None)
        dump_s = self.clock() - sent
        if len(response) < self.radar.BROKEN_REPLY_BYTES:
            return OPSCapture(
                timestamp,
                "no_dump",
                detail=f"{len(response)} bytes back from S!",
                dump_s=dump_s,
                response_bytes=len(response),
            )
        capture = self.processor.parse_capture(response, first_byte_timestamp=first_byte)
        if capture is None:
            return OPSCapture(
                timestamp,
                "unparseable",
                detail="dump incomplete or I/Q lengths differ",
                dump_s=dump_s,
                response_bytes=len(response),
            )
        offset_ms = capture.trigger_offset_ms
        per_second = getattr(self.radar, "bytes_per_second", None)
        transfer_s = (
            len(response) / per_second
            if isinstance(per_second, (int, float)) and per_second > 0
            else None
        )
        if not split_fits(
            offset_ms,
            capture.num_samples,
            SAMPLE_RATE_KSPS * 1000,
            self.pre_trigger_segments,
            dump_s=dump_s,
            transfer_s=transfer_s,
        ):
            result = OPSCapture(
                timestamp,
                "wrong_rate",
                detail=(
                    f"its trigger sits {offset_ms:.1f} ms into the buffer and the dump took "
                    f"{dump_s:.2f} s, which do not fit S#{self.pre_trigger_segments} at "
                    f"{SAMPLE_RATE_KSPS} ksps ({self.pre_ms:.0f} ms): the OPS243 is not "
                    f"sampling at {SAMPLE_RATE_KSPS} ksps at S#{self.pre_trigger_segments}"
                ),
                dump_s=dump_s,
                response_bytes=len(response),
                trigger_offset_ms=offset_ms,
            )
            settings = settings_from_split(
                offset_ms,
                capture.num_samples,
                dump_s=dump_s,
                transfer_s=transfer_s,
            )
            if settings is not None:
                rate, segments = settings
                processed = RollingBufferProcessor(sample_rate=rate).process_capture(capture)
                if processed is not None:
                    result.status = "ok"
                    result.detail += f"; read as S#{segments} at {rate / 1000:g} ksps"
                    result.processed = processed
                    result.sample_rate_hz = rate
                    result.ball_speed_mph = processed.ball_speed_mph
                    result.club_speed_mph = processed.club_speed_mph
                    result.impact_ms = processed.impact.timestamp_ms if processed.impact else None
                    result.impact_source = processed.impact.source if processed.impact else None
                    if rate != SAMPLE_RATE_KSPS * 1000:
                        # 2026-12-12 14:11: twelve 205 ms dumps read at 10 ksps gave
                        # 17-61 mph for 9-irons the TI timed at 93-127 mph; only slow
                        # shots read true (2026-12-23 seq 85, a 33 mph chip).
                        result.folds_above_mph = round(folding_speed_mph(rate), 1)
                        result.detail += f", speeds over {result.folds_above_mph:.0f} mph fold"
            result.self_started = self_started
            self._save(result, capture)
            return result
        lag_ms = None
        if capture.trigger_timestamp is not None:
            lag_ms = (capture.trigger_timestamp - sent) * 1000.0
        result = OPSCapture(
            timestamp,
            "no_ball",
            ops_trigger_lag_ms=lag_ms,
            dump_s=dump_s,
            response_bytes=len(response),
            trigger_offset_ms=capture.trigger_offset_ms,
        )
        result.sample_rate_hz = SAMPLE_RATE_KSPS * 1000
        processed = None
        if self_started and only_mains_pulse(capture):
            result.detail = MAINS_DETAIL
        else:
            processed = self.processor.process_capture(capture)
        if processed is not None:
            result.status = "ok"
            result.processed = processed
            result.ball_speed_mph = processed.ball_speed_mph
            result.club_speed_mph = processed.club_speed_mph
            result.impact_ms = processed.impact.timestamp_ms if processed.impact else None
            result.impact_source = processed.impact.source if processed.impact else None
        result.self_started = self_started
        self._save(result, capture)
        return result

    def _save(self, result: OPSCapture, capture: IQCapture) -> None:
        """Every dump, replayable by scripts/analysis/replay_captures.py."""
        result.overload_pct = overload_pct(capture.i_samples, capture.q_samples)
        if result.status == "ok" and result.overload_pct is not None:
            self.overloads.append(result.overload_pct)
        if self.save_path is None:
            return
        self._saved += 1
        processed = result.processed
        entry = {
            "type": "rolling_buffer_capture",
            "source": "ops243_club_speed",
            "shot_number": self._saved,
            "pre_trigger_segments": self.pre_trigger_segments,
            "transmit_power": self.transmit_power,
            "sample_time": capture.sample_time,
            "trigger_time": capture.trigger_time,
            "trigger_offset_ms": capture.trigger_offset_ms,
            "sample_count": capture.num_samples,
            "ball_timestamp_ms": processed.ball_timestamp_ms if processed else None,
            "club_timestamp_ms": processed.club_timestamp_ms if processed else None,
            **result.to_dict(),
            "i_samples": list(capture.i_samples),
            "q_samples": list(capture.q_samples),
        }
        try:
            self.save_path.parent.mkdir(parents=True, exist_ok=True)
            with self.save_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")
            sync_soon(self.save_path)
        except OSError as error:
            logger.warning("[OPS-CLUB] could not save the dump: %s", error)

    def _keep(self, result: OPSCapture, *, rearmed: bool) -> None:
        with self._condition:
            self._results.append(result)
            self._in_flight = None
            if rearmed:
                self._armed = True
            self._condition.notify_all()

    def _send_rearm(self) -> bool:
        if self.self_trigger_on:
            return self.radar.rearm_internal_speed_trigger(SAMPLE_RATE_KSPS)
        return self.radar.rearm_rolling_buffer(pre_trigger_segments=self.pre_trigger_segments)

    def _rearm(self) -> None:
        """PA, S#n, PA after a dump (PA alone with its own trigger on, which keeps its
        settings); twice before counting it a failure."""
        for _attempt in range(2):
            if self._send_rearm():
                self._needs_rearm = False
                if self._rate_dropped():
                    return
                with self._condition:
                    self._armed = True
                return
        self._needs_rearm = True
        self._failures += 1
        if self._failures >= MAX_CONSECUTIVE_FAILURES:
            self._turn_off("the OPS243 stopped taking re-arm commands")

    def _rate_dropped(self) -> bool:
        """Ask the board its rate after a re-arm; set it up again when it fell back.

        2026-12-23 seq 85 came right after a normal dump and was sampled at the
        10 ksps power-on default, where a full swing's speeds fold: without the
        question, the swing itself is what finds out. A board that does not
        answer is left as it is, and after MAX_CONSECUTIVE_FAILURES silences it
        is not asked again: each one costs the full wait before the next swing.
        """
        read_rate = getattr(self.radar, "read_sample_rate", None)
        if read_rate is None or self._rate_silences >= MAX_CONSECUTIVE_FAILURES:
            return False
        rate = read_rate()
        self._rate_silences = self._rate_silences + 1 if rate is None else 0
        if rate is None or rate == SAMPLE_RATE_KSPS * 1000:
            return False
        self._configure_again(f"{rate} samples a second after its re-arm")
        return True
