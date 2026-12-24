import type { HistoryRow } from '../../services/shotHistory';
import type { PracticeRecord } from '../../services/practiceRecords';
import type { Shot } from '../../types/shot';
import { getDisplayCarryYards, isSwingSpeedShot } from '../../types/shot';
import type { DistanceOnly, Landing } from './DispersionChart';
import {
  historyProblem,
  historyValues,
  isPlayersRow,
  isSameShot,
  MIN_USUAL_SHOTS,
  shotProblem,
  shotValues,
  usualRange,
  type ShotProblem,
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

/** Why a shot is not in a club's carry numbers; `noCarry` had no launch read, so its carry would be a guess. */
export type LeftOutReason = ShotProblem | 'partSwing' | 'noCarry';

/** One shot the player hit, stored or from today. */
export interface SortedShot {
  club: string;
  /** Null when it counts towards the club's carry. */
  leftOut: LeftOutReason | null;
  /** Null when none of its values can be trusted. */
  values: PooledShot | null;
  /** With its launch guessed from the club: only for a `noCarry` shot, and always shown as estimated. */
  estimatedCarry: number | null;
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
export function storedSide(row: HistoryRow, values: UsualValues): number | null {
  if (values.carry === null || values.launch_h === null || row.spin_axis_deg != null) {
    return null;
  }
  return values.carry * Math.tan(values.launch_h * RADIANS);
}

/** How far right of the target line it finished, when its direction was read. */
export function finishSide(shot: Shot): number | null {
  return shot.trajectory?.points.at(-1)?.[2] ?? shot.finish_side_yards ?? null;
}

export function shownSide(shot: Shot, values: UsualValues): number | null {
  return values.launch_h === null ? null : finishSide(shot);
}

/** Every shot of one player, oldest first, each once, with why it is left out of the carry numbers. */
export function sortShots(
  player: Player,
  sessionShots: Shot[],
  history: HistoryRow[],
  records: PracticeRecord[] = []
): SortedShot[] {
  if (!player.name) {
    return [];
  }
  const drill = partSwings(records);
  const reason = (problem: ShotProblem | null, partSwing: boolean, carry: number | null | undefined) =>
    problem ?? (partSwing ? 'partSwing' : carry == null ? 'noCarry' : null);
  // A shot on screen stands for its stored copy.
  const stored = history
    .filter((row) => isPlayersRow(row, player.id, player.name) && !sessionShots.some((shot) => isSameShot(row, shot)))
    .map((row, index): SortedShot => {
      const values = historyValues(row);
      const club = row.club ?? '';
      const leftOut = reason(historyProblem(row), drill.hasRow(row), values?.carry);
      return {
        club,
        leftOut,
        estimatedCarry: leftOut === 'noCarry' ? row.carry_yards : null,
        values: values && { ...values, key: `stored-${index}`, club, side: storedSide(row, values), today: false },
      };
    });
  const shown = sessionShots
    .filter((shot) => !isSwingSpeedShot(shot))
    .map((shot): SortedShot => {
      const values = shotValues(shot);
      const leftOut = reason(shotProblem(shot), drill.hasShot(shot), values?.carry);
      const carry = getDisplayCarryYards(shot);
      return {
        club: shot.club,
        leftOut,
        estimatedCarry: leftOut === 'noCarry' && Number.isFinite(carry) ? carry : null,
        values: values && {
          ...values,
          key: shot.timestamp,
          club: shot.club,
          side: shownSide(shot, values),
          today: true,
        },
      };
    });
  return [...stored, ...shown];
}

/**
 * Every shot of one player that can be trusted, oldest first, each counted
 * once. Unsure, estimated, simulated and putted ones are left out, the same as
 * for the usual ranges.
 */
export function shotPool(player: Player, sessionShots: Shot[], history: HistoryRow[]): PooledShot[] {
  return sortShots(player, sessionShots, history).flatMap(({ club, values }) => (club && values ? [values] : []));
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

/**
 * Finds the wedge chart's half and three-quarter balls, which are short on purpose.
 * A stored shot goes by shot number, ball speed and day, like `isSameShot`.
 */
export function partSwings(records: PracticeRecord[]) {
  const timestamps = new Set<unknown>();
  const byNumber = new Map<unknown, PracticeRecord['data'][]>();
  for (const { kind, data } of records) {
    if (kind !== 'wedge_ball' || data.swing === 'full') continue;
    timestamps.add(data.shot_timestamp);
    byNumber.set(data.shot_number, [...(byNumber.get(data.shot_number) ?? []), data]);
  }
  const isStoredBall = (row: Pick<HistoryRow, 'shot_number' | 'ball_speed_mph' | 'shot_at'>) =>
    (byNumber.get(row.shot_number) ?? []).some(
      (data) =>
        typeof data.ball_speed_mph === 'number' &&
        isSameShot(row, {
          shot_number: row.shot_number,
          ball_speed_mph: data.ball_speed_mph,
          timestamp: data.shot_timestamp,
        })
    );
  return {
    hasShot: (shot: Shot) =>
      timestamps.has(shot.timestamp) ||
      (shot.stored === true &&
        isStoredBall({
          shot_number: shot.shot_number ?? null,
          ball_speed_mph: shot.ball_speed_mph,
          shot_at: shot.timestamp,
        })),
    hasRow: (row: HistoryRow) => isStoredBall(row),
  };
}

/** The pool without the wedge chart's part swings, and how many of them that left out. */
export function fullSwingPool(
  player: Player,
  sessionShots: Shot[],
  history: HistoryRow[],
  records: PracticeRecord[]
): { pool: PooledShot[]; partSwingCount: number } {
  const known = sortShots(player, sessionShots, history, records).filter(({ club, values }) => club && values);
  const pool = known.flatMap(({ leftOut, values }) => (values && leftOut !== 'partSwing' ? [values] : []));
  return { pool, partSwingCount: known.length - pool.length };
}

/** The shots a pattern can show: those with both a carry and a side. */
export function landings(pool: PooledShot[]): Landing[] {
  return pool.flatMap(({ key, carry, side }) => (carry !== null && side !== null ? [{ key, carry, side }] : []));
}

/** The other balls that are known to have gone some distance; one with a guessed launch only about. */
export function distancesOnly(shots: SortedShot[]): DistanceOnly[] {
  return shots.flatMap(({ leftOut, values, estimatedCarry }) => {
    if (!values || (leftOut !== null && leftOut !== 'noCarry') || (values.carry !== null && values.side !== null)) {
      return [];
    }
    const carry = values.carry ?? estimatedCarry;
    return carry ? [{ key: values.key, carry, estimated: values.carry === null }] : [];
  });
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
