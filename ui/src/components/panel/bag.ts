import { BAG_CLUB_IDS } from '../../data/clubs';
import { tallyShots, type Tally } from './bagTally';
import { summarize, type PooledShot, type PoolSummary, type SortedShot } from './shotPool';
import { isFullSwing, usualRange, type UsualRange } from './usualRange';

/** Goes before a carry worked out from guessed launches, so it never passes for a measured one. */
export const ESTIMATED = '~';

/** One full swing club this player has hit. */
export interface BagRow extends PoolSummary {
  club: string;
  shots: PooledShot[];
}

/** A club's row with every shot hit with it, counted or not. */
export interface TalliedRow extends BagRow {
  tally: Tally;
  /** Ball speeds of every full swing whose speed was read, launch read or not; null for too few. */
  ballSpeed: UsualRange | null;
  /** The middle carry with guessed launches included, when too few were read for `carry`. */
  estimatedCarry: number | null;
}

/** Two clubs next to each other in the bag. */
export interface ClubPair {
  longer: BagRow;
  shorter: BagRow;
  /** Between the middle carries; below zero when the shorter club goes farther. */
  yards: number;
}

const LAST_SHOTS = 10;
/** Closer than this, two clubs do the same job. */
const OVERLAP_YARDS = 5;

/** Clubs in bag order, longest first. The putter and training sticks are not in it. */
export function bagRows(pool: PooledShot[], lastOnly = false): BagRow[] {
  return BAG_CLUB_IDS.flatMap((club) => {
    const all = pool.filter((shot) => shot.club === club);
    if (all.length === 0) {
      return [];
    }
    const shots = lastOnly ? all.filter((shot) => shot.carry !== null).slice(-LAST_SHOTS) : all;
    return [{ club, shots, ...summarize(shots) }];
  });
}

/**
 * Chips and pitches say nothing about how far a club goes, so they are left out
 * as part swings, like the wedge chart's; they stay counted among the shots hit.
 */
export function withoutChips(shots: SortedShot[]): SortedShot[] {
  return shots.map((shot) =>
    shot.values &&
    (shot.leftOut === null || shot.leftOut === 'noCarry') &&
    !isFullSwing(shot.club, shot.values.ball_speed)
      ? { ...shot, leftOut: 'partSwing', estimatedCarry: null }
      : shot
  );
}

/**
 * The same rows from every shot hit, so a club whose shots were all left out
 * still shows. A player's own bag gives one row for each of its clubs, hit or not.
 */
export function talliedRows(shots: SortedShot[], lastOnly = false, bag: readonly string[] | null = null): TalliedRow[] {
  const pool = shots.flatMap(({ leftOut, values }) => (values && !leftOut ? [values] : []));
  const rows = new Map(bagRows(pool, lastOnly).map((row) => [row.club, row]));
  return (bag ?? BAG_CLUB_IDS).flatMap((club) => {
    const hits = shots.filter((shot) => shot.club === club);
    const tally = tallyShots(hits);
    if (tally.hit === 0 && !bag) {
      return [];
    }
    const row = rows.get(club) ?? { club, shots: [], ...summarize([]) };
    const last = <T>(values: T[]) => (lastOnly ? values.slice(-LAST_SHOTS) : values);
    const speeds = last(
      hits.flatMap(({ leftOut, values }) =>
        values?.ball_speed == null || leftOut === 'partSwing' ? [] : [values.ball_speed]
      )
    );
    const carries = last(
      hits.flatMap(({ leftOut, values, estimatedCarry }) => {
        const carry = leftOut === null ? values?.carry : estimatedCarry;
        return carry == null ? [] : [carry];
      })
    );
    return [
      {
        ...row,
        tally,
        ballSpeed: usualRange(speeds),
        estimatedCarry: row.carry ? null : (usualRange(carries)?.median ?? null),
      },
    ];
  });
}

/**
 * The widest gap and the closest overlap between neighbours. A club with too
 * few shots breaks the chain: the clubs around it are not neighbours.
 */
export function bagGaps(rows: BagRow[]): { widest: ClubPair | null; overlap: ClubPair | null } {
  const pairs = rows.slice(1).flatMap((shorter, index): ClubPair[] => {
    const longer = rows[index];
    return longer.carry && shorter.carry
      ? [{ longer, shorter, yards: longer.carry.median - shorter.carry.median }]
      : [];
  });
  pairs.sort((a, b) => b.yards - a.yards);
  const widest = pairs[0];
  const closest = pairs.at(-1);
  return {
    widest: widest && widest.yards >= OVERLAP_YARDS ? widest : null,
    overlap: closest && closest.yards < OVERLAP_YARDS ? closest : null,
  };
}

/** Places a carry along the bars, in percent; the bars share one scale that need not start at zero. */
export function bagScale(rows: BagRow[]): (yards: number) => number {
  const ranges = rows.flatMap((row) => (row.carry ? [row.carry] : []));
  const low = Math.min(...ranges.map((range) => range.low));
  const high = Math.max(...ranges.map((range) => range.high));
  const pad = (high - low) * 0.06 || 1;
  return (yards) => ((yards - low + pad) / (high - low + pad * 2)) * 100;
}

function smallest(rows: BagRow[], score: (row: BagRow) => number): BagRow | null {
  return rows.length === 0 ? null : rows.reduce((best, row) => (score(row) < score(best) ? row : best));
}

/** Eight of ten carries spread wider than this share of the distance is not steady. */
const STEADY_SHARE = 0.15;
/** A middle shot this close to the line is straight: about 2 degrees, and never less than 3 yards. */
const STRAIGHT_SHARE = 0.035;
const STRAIGHT_YARDS = 3;

export interface Recap {
  /** The club with the smallest carry spread for its distance; null when none is steady. */
  steadiest: BagRow | null;
  /** Whether two clubs had enough full shots to compare. */
  compared: boolean;
  /** The club whose middle shot finished farthest off line for its distance; null when all were straight. */
  workOn: BagRow | null;
  /** Whether enough directions were read with any club to judge that. */
  directionsRead: boolean;
  /** Chips and pitches, which say nothing about a full swing. */
  shortSwings: number;
}

/** What today's full swings say; null where too few of them do. */
export function sessionRecap(pool: PooledShot[]): Recap {
  const full = pool.filter(({ club, ball_speed }) => isFullSwing(club, ball_speed));
  const enough = bagRows(full).filter((row) => row.carry !== null);
  const middle = (row: BagRow) => row.carry?.median || 1;
  const spread = (row: BagRow) => (row.carry ? row.carry.high - row.carry.low : 0) / middle(row);
  const offLine = (row: BagRow) => Math.abs(row.side ?? 0);
  const directed = enough.filter((row) => row.side !== null);
  return {
    // One club has nothing to be steadier than.
    steadiest:
      enough.length < 2
        ? null
        : smallest(
            enough.filter((row) => spread(row) <= STEADY_SHARE),
            spread
          ),
    compared: enough.length >= 2,
    workOn: smallest(
      directed.filter((row) => offLine(row) >= Math.max(STRAIGHT_YARDS, middle(row) * STRAIGHT_SHARE)),
      (row) => -offLine(row) / middle(row)
    ),
    directionsRead: directed.length > 0,
    shortSwings: pool.length - full.length,
  };
}
