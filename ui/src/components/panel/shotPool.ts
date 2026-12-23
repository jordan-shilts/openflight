import type { HistoryRow } from '../../services/shotHistory';
import type { Shot } from '../../types/shot';
import { historyValues, isSameShot, shotValues, type UsualValues } from './usualRange';

/** One trusted shot, stored or from today, in yards, mph and degrees. */
export interface PooledShot extends UsualValues {
  key: string;
  club: string;
  /** Finished this far right of the target line; null when the direction was not read. */
  side: number | null;
  /** On screen now, rather than from an earlier session. */
  today: boolean;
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
export function shotPool(profileName: string, sessionShots: Shot[], history: HistoryRow[]): PooledShot[] {
  if (!profileName) {
    return [];
  }
  const stored = history.flatMap((row, index): PooledShot[] => {
    if (row.profile_name !== profileName || !row.club || sessionShots.some((shot) => isSameShot(row, shot))) {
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
