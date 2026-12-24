import type { HistoryRow } from '../../services/shotHistory';
import type { PracticeRecord } from '../../services/practiceRecords';
import type { Shot } from '../../types/shot';
import type { Landing } from './DispersionChart';
import {
  historyValues,
  isPlayersRow,
  isSameShot,
  MIN_USUAL_SHOTS,
  shotValues,
  usualRange,
  type UsualRange,
  type UsualValues,
} from './usualRange';

/** One trusted shot, stored or from today, in yards, mph and degrees. */
export interface PooledShot extends UsualValues {
  key: string;
  club: string;
  /** Finished this far right of the target line; null when the direction was not read. */
  side: number | null;
  /** On screen now, rather than from an earlier session. */
  today: boolean;
}

export interface Player {
  id: string;
  name: string;
}

const RADIANS = Math.PI / 180;

/**
 * Stored shots keep no flight. This monitor does not measure curve, so the
 * server flew them straight along their start line, and this is that landing.
 * A shot with a spin axis curved by an amount nobody stored, so it has no side.
 */
function storedSide(row: HistoryRow, values: UsualValues): number | null {
  if (values.carry === null || values.launch_h === null || row.spin_axis_deg != null) {
    return null;
  }
  return values.carry * Math.tan(values.launch_h * RADIANS);
}

export function shownSide(shot: Shot, values: UsualValues): number | null {
  return values.launch_h === null ? null : (shot.trajectory?.points.at(-1)?.[2] ?? null);
}

/**
 * Every shot of one player that can be trusted, oldest first, each counted
 * once. Unsure, estimated, simulated and putted ones are left out, the same as
 * for the usual ranges.
 */
export function shotPool(player: Player, sessionShots: Shot[], history: HistoryRow[]): PooledShot[] {
  if (!player.name) {
    return [];
  }
  const stored = history.flatMap((row, index): PooledShot[] => {
    if (!isPlayersRow(row, player.id, player.name) || !row.club || sessionShots.some((shot) => isSameShot(row, shot))) {
      return [];
    }
    const values = historyValues(row);
    return values
      ? [{ ...values, key: `stored-${index}`, club: row.club, side: storedSide(row, values), today: false }]
      : [];
  });
  const shown = sessionShots.flatMap((shot): PooledShot[] => {
    const values = shotValues(shot);
    return values
      ? [{ ...values, key: shot.timestamp, club: shot.club, side: shownSide(shot, values), today: true }]
      : [];
  });
  return [...stored, ...shown];
}

/** Middle value, or null for none. */
export function median(values: number[]): number | null {
  if (values.length === 0) {
    return null;
  }
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

/** Far enough apart that no clock or time zone mix-up explains it. */
const OTHER_DAY_MS = 36 * 60 * 60 * 1000;

function onOtherDays(first: unknown, second: unknown): boolean {
  // NaN when either time is missing, which is not "far apart".
  return Math.abs(Date.parse(String(first)) - Date.parse(String(second))) > OTHER_DAY_MS;
}

/**
 * Finds the wedge chart's half and three-quarter balls, which are short on purpose.
 * A stored shot goes by shot number and ball speed, like `isSameShot`; numbers
 * start over each session, so a match from another day is a different ball.
 */
export function partSwings(records: PracticeRecord[]) {
  const timestamps = new Set<unknown>();
  const byNumber = new Map<unknown, PracticeRecord['data'][]>();
  for (const { kind, data } of records) {
    if (kind !== 'wedge_ball' || data.swing === 'full') continue;
    timestamps.add(data.shot_timestamp);
    byNumber.set(data.shot_number, [...(byNumber.get(data.shot_number) ?? []), data]);
  }
  return {
    hasShot: (shot: Shot) => timestamps.has(shot.timestamp),
    hasRow: (row: HistoryRow) =>
      (byNumber.get(row.shot_number) ?? []).some(
        (data) =>
          typeof data.ball_speed_mph === 'number' &&
          isSameShot(row, { shot_number: row.shot_number, ball_speed_mph: data.ball_speed_mph }) &&
          !onOtherDays(row.shot_at, data.shot_timestamp)
      ),
  };
}

/** The pool without the wedge chart's part swings, and how many of them that left out. */
export function fullSwingPool(
  player: Player,
  sessionShots: Shot[],
  history: HistoryRow[],
  records: PracticeRecord[]
): { pool: PooledShot[]; partSwingCount: number } {
  const drill = partSwings(records);
  const drillShots = new Set(sessionShots.filter(drill.hasShot).map((shot) => shot.timestamp));
  // Today's shots stay in for the matching, so a stored copy of a drill ball is not counted instead.
  const pool = shotPool(
    player,
    sessionShots,
    history.filter((row) => !drill.hasRow(row))
  ).filter((shot) => !drillShots.has(shot.key));
  return { pool, partSwingCount: shotPool(player, sessionShots, history).length - pool.length };
}

/** The shots a pattern can show: those with both a carry and a side. */
export function landings(pool: PooledShot[]): Landing[] {
  return pool.flatMap(({ key, carry, side }) => (carry !== null && side !== null ? [{ key, carry, side }] : []));
}

export interface PoolSummary {
  /** Shots with a carry. */
  count: number;
  /** Null for too few shots, as is `side`. */
  carry: UsualRange | null;
  /** Where the middle shot finishes. */
  side: number | null;
}

export function summarize(pool: PooledShot[]): PoolSummary {
  const carries = pool.flatMap((shot) => (shot.carry === null ? [] : [shot.carry]));
  const sides = landings(pool).map((landing) => landing.side);
  return {
    count: carries.length,
    carry: usualRange(carries),
    side: sides.length >= MIN_USUAL_SHOTS ? median(sides) : null,
  };
}
