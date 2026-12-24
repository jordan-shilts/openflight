"""Measure a resting golf ball's apparent width from a saved swing clip.

The ball is found the way detect_impact_reference_ball finds it, by the spot
it leaves behind at impact, because nothing else in the frame is round, small
and gone afterwards. That detector is tuned for a ball low in a brightly lit
frame, so this one sets its threshold from the clip's own noise and works
anywhere in the frame.

Width is measured across the ball, edge to edge at half height of the
before-minus-after signal. Subtracting the after-frame removes the background,
and a horizontal width still holds when grass hides the bottom of the ball.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import ndimage

from openflight.camera.clip_rate import look_count, look_start

BEFORE_FRAMES = 20
AFTER_START_FRAMES = 6
AFTER_FRAMES = 14
MIN_FRAMES = BEFORE_FRAMES + AFTER_FRAMES
MIN_CONTRAST = 12.0
NOISE_K = 5.0
MIN_AREA_PX = 30
MAX_AREA_PX = 1200
MIN_SIDE_PX = 7
MAX_SIDE_PX = 42
MIN_FILL = 0.55  # a disc fills pi/4 = 0.785 of its bounding box
MAX_ASPECT = 1.7
ROW_SPAN = 3  # rows either side of the widest one
EDGE_MARGIN_X = 0.08  # fractions of the frame where a resting ball can't usefully be
EDGE_MARGIN_TOP = 0.15
EDGE_MARGIN_BOTTOM = 0.03
MAX_DEPARTURE_FRAMES = 6  # a struck ball is gone in a frame or two; a shadow drifts
SPLIT_MIN_RATIO = 6.0  # a split-off piece must stand this far above the rest of its blob


@dataclass(frozen=True)
class BallSize:
    """Where the ball sat and how wide it looked, in pixels."""

    x: float
    y: float
    diameter_px: float
    contrast: float
    # which search found it: "candidates" (the strict shape), "split", "opened"
    # (a tee opened away) or "loose" (the loose shape, often the floor reflection)
    found_by: str | None = None


def _half_height_width(row: np.ndarray, center: int, half: float) -> float | None:
    """Sub-pixel distance between the two half-height crossings around ``center``."""
    if not 0 < center < len(row) - 1 or row[center] < half:
        return None
    left = center
    while left > 0 and row[left] >= half:
        left -= 1
    right = center
    while right < len(row) - 1 and row[right] >= half:
        right += 1
    if row[left] >= half or row[right] >= half:
        return None  # ran off the crop without falling below half height
    left_edge = left + (half - row[left]) / (row[left + 1] - row[left])
    right_edge = right - (half - row[right]) / (row[right - 1] - row[right])
    return float(right_edge - left_edge)


def _diameter_from_chords(chords: list[tuple[int, float]]) -> float:
    """Fit a circle to the chord widths; rows off-centre are shorter by geometry.

    A chord at row y of a circle centred on row c has w^2 = D^2 - 4(y - c)^2, so
    w^2 + 4y^2 is a straight line in y whose fit gives D directly.
    """
    widest = max(width for _row, width in chords)
    usable = [(row, width) for row, width in chords if width >= 0.8 * widest]
    if len(usable) < 3:
        return widest
    rows = np.array([row for row, _width in usable], dtype=np.float64)
    rows -= rows.mean()
    widths = np.array([width for _row, width in usable], dtype=np.float64)
    design = np.column_stack((np.ones_like(rows), rows))
    (constant, slope), *_ = np.linalg.lstsq(design, widths**2 + 4.0 * rows**2, rcond=None)
    fitted = constant + slope**2 / 16.0
    if fitted <= 0.0:
        return widest
    diameter = float(np.sqrt(fitted))
    # A noisy fit may not stray far from what was actually seen.
    return diameter if widest - 0.5 <= diameter <= widest * 1.2 else widest


def _left_suddenly(frames: np.ndarray, box: tuple[slice, slice], after_start: int) -> bool:
    """Whether this spot went from "there" to "gone" in a few frames.

    A real clip showed why: light slowly drifting off a bright patch passes every
    shape test, but it takes the whole clip to fade.
    """
    rows, columns = box
    level = frames[:, rows, columns].mean(axis=(1, 2)).astype(np.float64)
    high = float(np.median(level[:BEFORE_FRAMES]))
    low = float(np.median(level[after_start : after_start + AFTER_FRAMES]))
    span = high - low
    if span <= 0.0:
        return False
    still_there = np.flatnonzero(level >= high - 0.25 * span)
    if len(still_there) == 0:
        return False
    last_there = int(still_there[-1])
    gone = np.flatnonzero(level[last_there:] <= low + 0.25 * span)
    return len(gone) > 0 and int(gone[0]) <= MAX_DEPARTURE_FRAMES


# A teed ball's departure blob runs into its tee and shadow below: 18x26 px on
# the driver strikes of 2026-12-23 (seq 21, 22), which the 1.25 limit refused.
# Only tried when nothing passes the strict shape (``measure_ball_before_impact``).
TALL_ASPECT_STRICT = 1.25
TALL_ASPECT_LOOSE = 1.6
# ...and then only down at the mat: a loose shape high in the frame is an arm or a
# shaft (2026-12-19 seq 7 and 85, 2026-12-23 seq 10), never the resting ball.
LOOSE_MIN_ROW_FRACTION = 0.55
_tall_aspect = TALL_ASPECT_STRICT


def _ball_like(region: np.ndarray, box: tuple[slice, slice]) -> bool:
    """Size and shape tests for one blob; ``region`` marks its pixels inside ``box``."""
    rows, columns = box
    height = rows.stop - rows.start
    width = columns.stop - columns.start
    area = int(np.count_nonzero(region))
    if not MIN_AREA_PX <= area <= MAX_AREA_PX:
        return False
    if not (MIN_SIDE_PX <= width <= MAX_SIDE_PX and MIN_SIDE_PX <= height <= MAX_SIDE_PX):
        return False
    # A ball half hidden in grass is wider than tall, never the reverse.
    if width / height > MAX_ASPECT or height / width > _tall_aspect:
        return False
    return area / (width * height) >= MIN_FILL


def _departure_mask(signal: np.ndarray) -> np.ndarray:
    noise = 1.4826 * float(np.median(np.abs(signal - np.median(signal))))
    mask = signal >= max(MIN_CONTRAST, NOISE_K * noise)
    height_px, width_px = signal.shape
    mask[: int(height_px * EDGE_MARGIN_TOP)] = False
    mask[height_px - int(height_px * EDGE_MARGIN_BOTTOM) :] = False
    mask[:, : int(width_px * EDGE_MARGIN_X)] = False
    mask[:, width_px - int(width_px * EDGE_MARGIN_X) :] = False
    return mask


def _candidates(signal: np.ndarray) -> list[tuple[float, tuple[slice, slice]]]:
    labels, _count = ndimage.label(_departure_mask(signal))
    found = []
    for index, box in enumerate(ndimage.find_objects(labels), start=1):
        if box is None:
            continue
        region = labels[box] == index
        if _ball_like(region, box):
            found.append((float(np.mean(signal[box][region])), box))
    return found


def _split_candidates(signal: np.ndarray) -> list[tuple[float, tuple[slice, slice]]]:
    """Balls that merged with a much fainter change beside them.

    In the garage (2026-11-15) the impact screen billowed 13 frames after the
    strike and darkened the mat edge next to the ball; ball and mat edge made
    one blob that failed the shape tests. Each failing blob is split at half its
    own height, and a piece counts only when it stands far above the rest of the
    blob (the garage ball 9.8 times; no piece of a clip without a strike passed
    5.3 in 1,000 clips from 2026-11-12 to 11-15).
    """
    labels, _count = ndimage.label(_departure_mask(signal))
    found = []
    for index, box in enumerate(ndimage.find_objects(labels), start=1):
        if box is None:
            continue
        region = labels[box] == index
        if _ball_like(region, box):
            continue
        values = np.where(region, signal[box], 0.0)
        pieces, _pieces = ndimage.label(values >= 0.5 * float(values.max()))
        for piece_index, piece_box in enumerate(ndimage.find_objects(pieces), start=1):
            if piece_box is None:
                continue
            piece = np.zeros_like(region)
            piece[piece_box] = pieces[piece_box] == piece_index
            rest = region & ~piece
            if not rest.any():
                continue
            whole_box = (
                slice(box[0].start + piece_box[0].start, box[0].start + piece_box[0].stop),
                slice(box[1].start + piece_box[1].start, box[1].start + piece_box[1].stop),
            )
            if not _ball_like(piece[piece_box], whole_box):
                continue
            piece_mean = float(np.mean(signal[box][piece]))
            if piece_mean >= SPLIT_MIN_RATIO * float(np.mean(signal[box][rest])):
                found.append((piece_mean, whole_box))
    return found


# A ball on a low tee leaves one blob with its tee, the tee's shadow and the
# mat edge under it (2026-12-23: 18x26, 23x26, 19x30 and 61x25 px on the four
# lost driver strikes, seq 21, 22, 36 and 63), which the shape tests refuse.
# Opening the departure mask with a disc a little smaller than the ball cuts
# the thin tee and streaks away and leaves the ball, at its own spot and size
# (12.3-12.6 px). Tried only when the strict shape found nothing, and only for a
# strong departure in the band of rows where a resting ball sits (teed or on the
# mat), so an arm, a shaft or a ball set down in front of the mat never counts.
# (A band around the last swing's ball row instead let a ball being set down
# 13 px lower count, 2026-12-23 seq 13; the fixed band changed nothing in 8
# older sessions.)
OPEN_RADIUS_PX = 3
OPENED_MIN_CONTRAST = 100.0
OPENED_ROW_BAND = (0.51, 0.60)  # fractions of the frame height, the ball's centre
# With the resting ball's row known (``strike_check``), the band follows it:
# Dec 19's ball sat at row ~248 (0.62), outside the fixed band, and six of its
# wedge strikes from the mat were missed.
OPENED_ROWS_ABOVE_REST_PX = 30.0
OPENED_ROWS_BELOW_REST_PX = 15.0
_opened_rows: tuple[float, float] | None = None


def _opened_candidates(signal: np.ndarray) -> list[tuple[float, tuple[slice, slice]]]:
    """Ball-shaped departures once thin attachments (a tee, a shaft) are opened away."""
    radius = OPEN_RADIUS_PX
    yy, xx = np.mgrid[-radius : radius + 1, -radius : radius + 1]
    disc = xx * xx + yy * yy <= radius * radius + 0.5
    opened = ndimage.binary_opening(_departure_mask(signal), structure=disc)
    labels, _count = ndimage.label(opened)
    if _opened_rows is not None:
        low, high = _opened_rows
    else:
        low, high = (fraction * signal.shape[0] for fraction in OPENED_ROW_BAND)
    found = []
    for index, box in enumerate(ndimage.find_objects(labels), start=1):
        if box is None:
            continue
        region = labels[box] == index
        centre_row = (box[0].start + box[0].stop - 1) / 2.0
        if not low <= centre_row <= high or not _ball_like(region, box):
            continue
        contrast = float(np.mean(signal[box][region]))
        if contrast >= OPENED_MIN_CONTRAST:
            found.append((contrast, box))
    return found


@dataclass(frozen=True)
class _Pass:
    """One try of the departure search: its finders, shape limit and lowest row."""

    finders: tuple
    tall_aspect: float
    loose: bool = False


# In order: the strict shape (and its split pieces), the tee opened away, and
# last the loose shape low in the frame. The loose pass often finds the ball's
# floor reflection (9-10 px, ~30 px under the ball), not the ball: it is kept
# for the one strike only it saw (2026-12-23 seq 97, a sand wedge), and the
# strike check (strike_check.py) reports the resting ball's spot for it instead.
_PASSES = (
    _Pass((_candidates, _split_candidates), TALL_ASPECT_STRICT),
    _Pass((_opened_candidates,), TALL_ASPECT_STRICT),
    _Pass((_candidates, _split_candidates), TALL_ASPECT_LOOSE, loose=True),
)


def measure_ball_before_impact(
    frames: np.ndarray,
    *,
    trigger_frame_index: int,
    rest_row: float | None = None,
) -> BallSize | None:
    """The ball that left during this clip, or None if no ball clearly did.

    ``rest_row``: the resting ball's row, when known; the opened search keeps to
    the rows around it instead of the fixed ``OPENED_ROW_BAND``.
    """
    if frames.ndim != 3 or len(frames) < MIN_FRAMES:
        return None
    if not 0 <= trigger_frame_index < len(frames):
        return None
    after_start = min(len(frames) - AFTER_FRAMES, trigger_frame_index + AFTER_START_FRAMES)
    if after_start < BEFORE_FRAMES:
        return None
    before = np.median(frames[:BEFORE_FRAMES], axis=0).astype(np.float32)
    after = np.median(frames[after_start : after_start + AFTER_FRAMES], axis=0).astype(np.float32)
    signal = ndimage.gaussian_filter(before - after, sigma=0.6)

    global _tall_aspect, _opened_rows  # pylint: disable=global-statement
    best = None
    found_by = None
    if rest_row is not None:
        _opened_rows = (rest_row - OPENED_ROWS_ABOVE_REST_PX, rest_row + OPENED_ROWS_BELOW_REST_PX)
    try:
        for search in _PASSES:
            _tall_aspect = search.tall_aspect
            for finder in search.finders:  # split blobs only when nothing else left
                departures = sorted(finder(signal), key=lambda item: item[0], reverse=True)
                if search.loose:
                    floor_row = LOOSE_MIN_ROW_FRACTION * signal.shape[0]
                    departures = [item for item in departures if item[1][0].start >= floor_row]
                best = next(
                    (item for item in departures if _left_suddenly(frames, item[1], after_start)),
                    None,
                )
                if best is not None:
                    found_by = "loose" if search.loose else finder.__name__.strip("_").split("_")[0]
                    break
            if best is not None:
                break
    finally:
        _tall_aspect = TALL_ASPECT_STRICT
        _opened_rows = None
    if best is None:
        return None
    contrast, (rows, columns) = best

    margin = 4
    top = max(0, rows.start - margin)
    left = max(0, columns.start - margin)
    crop = signal[top : rows.stop + margin, left : columns.stop + margin]
    peak = float(np.percentile(signal[rows, columns], 90))
    half = peak / 2.0

    spans = np.count_nonzero(crop >= half, axis=1)
    widest_row = int(np.argmax(spans))
    chords: list[tuple[int, float]] = []
    for row_index in range(
        max(0, widest_row - ROW_SPAN), min(len(crop), widest_row + ROW_SPAN + 1)
    ):
        row = crop[row_index]
        above = np.flatnonzero(row >= half)
        if len(above) == 0:
            continue
        width = _half_height_width(row, int((above[0] + above[-1]) / 2), half)
        if width is not None:
            chords.append((row_index, width))
    if not chords:
        return None
    diameter = _diameter_from_chords(chords)
    return BallSize(
        x=float((columns.start + columns.stop - 1) / 2.0),
        y=float((rows.start + rows.stop - 1) / 2.0),
        diameter_px=diameter,
        contrast=contrast,
        found_by=found_by,
    )


def measure_ball_in_clip(clip_dir: Path | str) -> BallSize | None:
    """Measure the ball in a saved shot-format clip; None if unreadable or no ball."""
    try:
        with np.load(Path(clip_dir) / "frames.npz") as archive:
            frames = archive["frames"]
            trigger_frame_index = int(archive["pre_trigger_count"]) - 1
            looks = look_count(archive.get("sensor_timestamp_ns"))
    except (OSError, KeyError, ValueError, EOFError):
        return None
    frames = frames[look_start(trigger_frame_index, looks) :: looks]
    return measure_ball_before_impact(frames, trigger_frame_index=trigger_frame_index // looks)
