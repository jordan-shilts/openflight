import type { PracticeRecord } from '../../services/practiceRecords';
import { convertDistanceFromYards, type UnitSystem } from '../../utils/units';
import type { Landing } from './practiceShot';
import { median, type PooledShot } from './shotPool';
import { isFullSwing } from './usualRange';

export const GAME_BALLS = 10;
/** Targets are round numbers in the player's own unit. */
export const TARGET_STEP = 5;
/** Nearest and farthest stay this far apart, so there is always another target to draw. */
export const MIN_SPREAD = 20;
export const TARGET_LIMITS = { min: 20, max: 300 };
/** A club needs this many trusted shots before it is suggested. */
const MIN_CLUB_SHOTS = 3;
/** A club whose usual carry is further off than this share of the target is no suggestion. */
const SUGGESTION_REACH = 0.15;
/** Ten points lost for each 2% of the distance missed: nothing left at a fifth of it. */
const POINTS_LOST_PER_SHARE = 500;

/** In yards. */
export interface TargetRange {
  min: number;
  max: number;
}

export const DEFAULT_RANGE: TargetRange = { min: 60, max: 170 };

/** One ball as it is saved in a `target_game`. */
export interface TargetBall {
  target_yards: number;
  carry_yards: number;
  side_yards: number | null;
  points: number;
  club: string;
  shot_number: number | null;
}

export interface TargetGame {
  range: TargetRange;
  /** The flag that is out now, in yards. */
  target: number;
  balls: TargetBall[];
}

/** A target or limit in the player's unit, on a round number. */
export function roundTarget(yards: number, unitSystem: UnitSystem): number {
  return Math.round(convertDistanceFromYards(yards, unitSystem) / TARGET_STEP) * TARGET_STEP;
}

export function toYards(shown: number, unitSystem: UnitSystem): number {
  return shown / convertDistanceFromYards(1, unitSystem);
}

/** From the flag, straight across the ground; on distance alone when the direction was not read. */
export function missYards(ball: Pick<TargetBall, 'target_yards' | 'carry_yards' | 'side_yards'>): number {
  return Math.hypot(ball.carry_yards - ball.target_yards, ball.side_yards ?? 0);
}

export function pointsFor(miss: number, target: number): number {
  return Math.round(Math.max(0, 100 - (miss / target) * POINTS_LOST_PER_SHARE));
}

/** A round distance inside the range, not one this game already had while others are left. */
export function drawTarget(
  range: TargetRange,
  used: number[],
  unitSystem: UnitSystem,
  random: () => number = Math.random
): number {
  const all: number[] = [];
  for (let at = roundTarget(range.min, unitSystem); at <= roundTarget(range.max, unitSystem); at += TARGET_STEP) {
    all.push(at);
  }
  const shown = used.map((yards) => roundTarget(yards, unitSystem));
  const fresh = all.filter((at) => !shown.includes(at));
  const choices = fresh.length > 0 ? fresh : all.filter((at) => at !== shown.at(-1));
  return toYards(choices[Math.floor(random() * choices.length)], unitSystem);
}

export function scoreBall(
  target: number,
  landing: Landing,
  shot: { club: string; shot_number?: number | null }
): TargetBall {
  const ball = { target_yards: target, carry_yards: landing.carry, side_yards: landing.side };
  return {
    ...ball,
    points: pointsFor(missYards(ball), target),
    club: shot.club,
    shot_number: shot.shot_number ?? null,
  };
}

/**
 * Where a ball sits on the target of the scoring: 1 is the edge, where the
 * points run out. Long is up, right is right; a wider miss stops at the edge.
 */
export function spotOnFace(ball: Pick<TargetBall, 'target_yards' | 'carry_yards' | 'side_yards'>): {
  x: number;
  y: number;
} {
  const edge = (ball.target_yards * 100) / POINTS_LOST_PER_SHARE;
  const scale = 1 / Math.max(edge, missYards(ball));
  return { x: (ball.side_yards ?? 0) * scale, y: (ball.target_yards - ball.carry_yards) * scale };
}

export const totalPoints = (balls: TargetBall[]) => balls.reduce((sum, ball) => sum + ball.points, 0);

export interface ClubCarry {
  club: string;
  carry: number;
}

/** The middle carry of every club with enough trusted full swings, shortest first; a chip is no usual carry. */
export function clubCarries(pool: PooledShot[]): ClubCarry[] {
  const carries = new Map<string, number[]>();
  for (const shot of pool) {
    if (shot.carry === null || !isFullSwing(shot.club, shot.ball_speed)) continue;
    carries.set(shot.club, [...(carries.get(shot.club) ?? []), shot.carry]);
  }
  return [...carries]
    .flatMap(([club, values]) => {
      const carry = median(values);
      return carry === null || values.length < MIN_CLUB_SHOTS ? [] : [{ club, carry }];
    })
    .sort((a, b) => a.carry - b.carry);
}

/** Flags the player's own full swings can reach; the usual ones while too few clubs are known. */
export function defaultRange(carries: ClubCarry[], unitSystem: UnitSystem): TargetRange {
  if (carries.length < 2) return DEFAULT_RANGE;
  const inLimits = (yards: number, low: number, high: number) => Math.min(high, Math.max(low, yards));
  const round = (yards: number) => toYards(roundTarget(yards, unitSystem), unitSystem);
  const min = inLimits(round(carries[0].carry), TARGET_LIMITS.min, TARGET_LIMITS.max - MIN_SPREAD);
  return { min, max: inLimits(round(carries[carries.length - 1].carry), min + MIN_SPREAD, TARGET_LIMITS.max) };
}

/** Whether flags can come out where none of the player's clubs usually goes. */
export function isOutsideReach(range: TargetRange, carries: ClubCarry[]): boolean {
  if (carries.length < 2) return false;
  return (
    range.min < carries[0].carry * (1 - SUGGESTION_REACH) ||
    range.max > carries[carries.length - 1].carry * (1 + SUGGESTION_REACH)
  );
}

/** The club whose usual carry is nearest, with that carry; null when none comes close. */
export function suggestClub(pool: PooledShot[], target: number): ClubCarry | null {
  const off = (entry: ClubCarry) => Math.abs(entry.carry - target);
  const near = clubCarries(pool).filter((entry) => off(entry) <= target * SUGGESTION_REACH);
  return near.reduce<ClubCarry | null>((best, entry) => (best === null || off(entry) < off(best) ? entry : best), null);
}

export function gameRecord(game: TargetGame): Record<string, unknown> {
  return {
    balls: game.balls,
    total: totalPoints(game.balls),
    min_yards: game.range.min,
    max_yards: game.range.max,
  };
}

export interface GameSummary {
  balls: TargetBall[];
  total: number;
  best: TargetBall;
  averageMiss: number;
  /** Balls scored on distance alone, so the average miss leaves out their side. */
  withoutDirection: number;
  /** Null for a game saved without them. */
  range: TargetRange | null;
  /** Null until the monitor has saved it. */
  savedAt: string | null;
}

export const bestTotal = (games: GameSummary[]) => Math.max(...games.map((game) => game.total));

/** The player's saved games, oldest first; a record of another shape is left out. */
export function savedGames(records: PracticeRecord[]): GameSummary[] {
  return records.flatMap((record): GameSummary[] => {
    const balls = record.data.balls;
    if (record.kind !== 'target_game' || !Array.isArray(balls) || balls.length === 0) return [];
    const played = balls as TargetBall[];
    const { min_yards: min, max_yards: max } = record.data;
    return [
      {
        balls: played,
        total: totalPoints(played),
        best: played.reduce((best, ball) =>
          ball.points > best.points || (ball.points === best.points && missYards(ball) < missYards(best)) ? ball : best
        ),
        averageMiss: played.reduce((sum, ball) => sum + missYards(ball), 0) / played.length,
        withoutDirection: played.filter((ball) => ball.side_yards === null).length,
        range: typeof min === 'number' && typeof max === 'number' ? { min, max } : null,
        savedAt: record.saved_at ?? null,
      },
    ];
  });
}

const RANGE_KEY = 'openflight.target-range';

/** Within the steppers' limits, give or take a step for a change of unit. */
function isUsableRange(range: Partial<TargetRange> | null): range is TargetRange {
  const { min, max } = range ?? {};
  return (
    typeof min === 'number' &&
    typeof max === 'number' &&
    min >= TARGET_LIMITS.min - TARGET_STEP &&
    max <= TARGET_LIMITS.max + TARGET_STEP &&
    max - min >= MIN_SPREAD - TARGET_STEP
  );
}

/** The range last chosen on this device, or null. */
export function readRange(): TargetRange | null {
  try {
    const stored = JSON.parse(window.localStorage.getItem(RANGE_KEY) ?? 'null') as Partial<TargetRange> | null;
    return isUsableRange(stored) ? { min: stored.min, max: stored.max } : null;
  } catch {
    return null;
  }
}

export function keepRange(range: TargetRange): void {
  try {
    window.localStorage.setItem(RANGE_KEY, JSON.stringify(range));
  } catch {
    // Storage can be unavailable; the range then lasts until the page closes.
  }
}

const GAME_KEY = 'openflight.target-game';

/** Keeps a started game on this device, so a reload does not lose it; null once it is over. */
export function keepGame(profileId: string, game: TargetGame | null): void {
  try {
    if (game) {
      window.localStorage.setItem(GAME_KEY, JSON.stringify({ ...game, profileId }));
    } else {
      window.localStorage.removeItem(GAME_KEY);
    }
  } catch {
    // Storage can be unavailable; the game then lasts until the page closes.
  }
}

function isBall(ball: Partial<TargetBall> | null): boolean {
  return [ball?.target_yards, ball?.carry_yards, ball?.points].every(Number.isFinite) && typeof ball?.club === 'string';
}

/** The game this player was in when the page closed, or null. */
export function readGame(profileId: string): TargetGame | null {
  try {
    const stored = JSON.parse(window.localStorage.getItem(GAME_KEY) ?? 'null') as
      (Partial<TargetGame> & { profileId?: string }) | null;
    const { range, target, balls } = stored ?? {};
    const usable =
      stored?.profileId === profileId &&
      isUsableRange(range ?? null) &&
      Number.isFinite(target) &&
      Array.isArray(balls) &&
      balls.length > 0 &&
      balls.length < GAME_BALLS &&
      balls.every(isBall);
    return usable ? ({ range, target, balls } as TargetGame) : null;
  } catch {
    return null;
  }
}
