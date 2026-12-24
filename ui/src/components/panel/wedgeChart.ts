import type { PracticeRecord } from '../../services/practiceRecords';
import { median } from './shotPool';

/** The rows and columns of the wedge chart. Lofts live in `data/clubs.ts`. */
export const WEDGES = ['pw', 'gw', 'sw', 'lw'] as const;
export const SWINGS = ['half', 'three_quarter', 'full'] as const;
export type Swing = (typeof SWINGS)[number];

export interface Square {
  club: string;
  swing: Swing;
}

export interface WedgeBall {
  id: string;
  carry: number;
  shotTimestamp: string | null;
}

/** This many balls make a number worth trusting. */
export const FILL_BALLS = 3;
/** A filled square follows the player: only its latest balls count. */
export const RECENT_BALLS = 10;

export interface SquareSummary {
  square: Square;
  /** Every ball saved for the square, also those too old to be in its number. */
  count: number;
  filled: boolean;
  median: number | null;
  low: number | null;
  high: number | null;
}

export const isSameSquare = (a: Square, b: Square) => a.club === b.club && a.swing === b.swing;

function squareOf(record: PracticeRecord): Square {
  return { club: String(record.data.club), swing: record.data.swing as Swing };
}

/**
 * The square's balls, oldest first. Records are never edited, so taking a ball
 * back is a `wedge_reset` naming it in `removes`, and one without a name starts
 * the whole square again.
 */
export function squareBalls(records: PracticeRecord[], square: Square): WedgeBall[] {
  let balls: WedgeBall[] = [];
  const removed = new Set<unknown>();
  for (const record of records) {
    if (!isSameSquare(squareOf(record), square)) continue;
    if (record.kind === 'wedge_reset') {
      if (record.data.removes === undefined) balls = [];
      else removed.add(record.data.removes);
    } else if (record.kind === 'wedge_ball' && typeof record.data.carry_yards === 'number') {
      const timestamp = record.data.shot_timestamp;
      balls.push({
        id: record.id,
        carry: record.data.carry_yards,
        shotTimestamp: typeof timestamp === 'string' ? timestamp : null,
      });
    }
  }
  return balls.filter((ball) => !removed.has(ball.id));
}

export function squareSummary(records: PracticeRecord[], square: Square): SquareSummary {
  const balls = squareBalls(records, square);
  const carries = balls.slice(-RECENT_BALLS).map((ball) => ball.carry);
  return {
    square,
    count: balls.length,
    filled: balls.length >= FILL_BALLS,
    median: median(carries),
    low: carries.length > 0 ? Math.min(...carries) : null,
    high: carries.length > 0 ? Math.max(...carries) : null,
  };
}

/** Every square, row by row. */
export function wedgeChart(records: PracticeRecord[]): SquareSummary[] {
  return WEDGES.flatMap((club) => SWINGS.map((swing) => squareSummary(records, { club, swing })));
}

export interface Hole {
  from: SquareSummary & { median: number };
  to: SquareSummary & { median: number };
}

/** The widest gap between neighbouring filled numbers, or null with fewer than two. */
export function widestHole(chart: SquareSummary[]): Hole | null {
  const filled = chart
    .filter((entry): entry is Hole['from'] => entry.filled && entry.median !== null)
    .sort((a, b) => a.median - b.median);
  let widest: Hole | null = null;
  for (let index = 1; index < filled.length; index++) {
    const hole = { from: filled[index - 1], to: filled[index] };
    if (!widest || hole.to.median - hole.from.median > widest.to.median - widest.from.median) widest = hole;
  }
  return widest;
}

/** What to save as `wedge_reset` so a deleted shot leaves the chart. Empty when it is not in it. */
export function removalsForShot(records: PracticeRecord[], shotTimestamp: string): Array<Square & { removes: string }> {
  // A stored shot writes the same moment another way: with a time zone.
  const moment = new Date(shotTimestamp).getTime();
  const isShot = (timestamp: string | null) =>
    timestamp !== null && (timestamp === shotTimestamp || new Date(timestamp).getTime() === moment);
  return WEDGES.flatMap((club) =>
    SWINGS.flatMap((swing) =>
      squareBalls(records, { club, swing })
        .filter((ball) => isShot(ball.shotTimestamp))
        .map((ball) => ({ club, swing, removes: ball.id }))
    )
  );
}
