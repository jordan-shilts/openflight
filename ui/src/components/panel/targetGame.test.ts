import { afterEach, describe, expect, it, vi } from 'vitest';
import { makeRecord } from './practiceFixtures';
import type { PooledShot } from './shotPool';
import {
  clubCarries,
  DEFAULT_RANGE,
  defaultRange,
  drawTarget,
  gameRecord,
  isOutsideReach,
  keepRange,
  missYards,
  pointsFor,
  readRange,
  roundTarget,
  savedGames,
  scoreBall,
  spotOnFace,
  suggestClub,
  toYards,
} from './targetGame';

const HIT = { club: '9-iron', shot_number: 4 };
/** A full swing, unless told otherwise. */
const pooled = (club: string, carry: number | null, ball_speed = 150) => ({ club, carry, ball_speed }) as PooledShot;

describe('scoring', () => {
  it('takes the straight distance from landing to flag', () => {
    const ball = scoreBall(100, { carry: 103, side: 4 }, HIT);
    expect(missYards(ball)).toBe(5);
    expect(ball).toEqual({
      target_yards: 100,
      carry_yards: 103,
      side_yards: 4,
      points: 75,
      club: '9-iron',
      shot_number: 4,
    });
  });

  it('gives 100 on the flag, nothing from a fifth of the distance on, never less', () => {
    expect(pointsFor(0, 120)).toBe(100);
    expect(pointsFor(24, 120)).toBe(0);
    expect(pointsFor(90, 120)).toBe(0);
  });

  it('scores on distance only when the direction was not read', () => {
    expect(scoreBall(100, { carry: 98, side: null }, HIT)).toMatchObject({ side_yards: null, points: 90 });
  });

  it('keeps a missing shot number as null', () => {
    expect(scoreBall(100, { carry: 98, side: 0 }, { club: 'pw' }).shot_number).toBeNull();
  });
});

describe('targets', () => {
  it('draws from the whole range, ends included', () => {
    expect(drawTarget(DEFAULT_RANGE, [], 'imperial', () => 0)).toBe(60);
    expect(drawTarget(DEFAULT_RANGE, [], 'imperial', () => 0.9999)).toBe(170);
  });

  it('is a round number in the player unit', () => {
    for (const random of [0, 0.2, 0.5, 0.77, 0.99]) {
      const metres = drawTarget(DEFAULT_RANGE, [], 'metric', () => random) * 0.9144;
      expect(metres / 5).toBeCloseTo(Math.round(metres / 5), 6);
    }
    expect(roundTarget(60, 'metric')).toBe(55);
    expect(roundTarget(toYards(85, 'metric'), 'metric')).toBe(85);
  });

  it('does not repeat while other distances are left, and never twice in a row', () => {
    const range = { min: 100, max: 120 };
    const used: number[] = [];
    for (let ball = 0; ball < 5; ball++) used.push(drawTarget(range, used, 'imperial', () => 0));
    expect(used).toEqual([100, 105, 110, 115, 120]);
    expect(drawTarget(range, used, 'imperial', () => 0.9999)).toBe(115);
  });
});

describe('the suggested club', () => {
  const pool = [
    ...[118, 120, 125].map((carry) => pooled('9-iron', carry)),
    ...[60, 62, 64].map((carry) => pooled('sw', carry)),
    ...[100, 101].map((carry) => pooled('pw', carry)),
    pooled('pw', null),
  ];

  it('is the one whose middle carry is nearest', () => {
    expect(suggestClub(pool, 115)).toEqual({ club: '9-iron', carry: 120 });
    expect(suggestClub(pool, 70)).toEqual({ club: 'sw', carry: 62 });
  });

  it('is none when no club comes close', () => {
    expect(suggestClub(pool, 90)).toBeNull();
  });

  it('leaves out clubs with fewer than three carries', () => {
    expect(suggestClub(pool, 105)?.club).toBe('9-iron');
    expect(suggestClub([], 100)).toBeNull();
    expect(clubCarries(pool).map((entry) => entry.club)).toEqual(['sw', '9-iron']);
  });
});

describe('the range before one is chosen', () => {
  const carries = [
    { club: 'lw', carry: 66 },
    { club: 'driver', carry: 251 },
  ];

  it('runs from the shortest full swing to the longest, on round numbers', () => {
    expect(defaultRange(carries, 'imperial')).toEqual({ min: 65, max: 250 });
    const metric = defaultRange(carries, 'metric');
    expect([roundTarget(metric.min, 'metric'), roundTarget(metric.max, 'metric')]).toEqual([60, 230]);
  });

  it('never takes a chip for the usual carry of a club', () => {
    const chips = [9, 11, 12, 13, 14].map((carry) => pooled('lw', carry, 25));
    const full = [66, 67, 68].map((carry) => pooled('lw', carry, 66));
    expect(clubCarries([...chips, ...full])).toEqual([{ club: 'lw', carry: 67 }]);
    expect(clubCarries(chips)).toEqual([]);
  });

  it('keeps within the limits and leaves room between the flags', () => {
    expect(defaultRange([], 'imperial')).toEqual(DEFAULT_RANGE);
    expect(
      defaultRange(
        [
          { club: '8-iron', carry: 140 },
          { club: '7-iron', carry: 145 },
        ],
        'imperial'
      )
    ).toEqual({ min: 140, max: 160 });
    expect(
      defaultRange(
        [
          { club: 'lw', carry: 8 },
          { club: 'driver', carry: 330 },
        ],
        'imperial'
      )
    ).toEqual({ min: 20, max: 300 });
  });

  it('knows when a chosen one goes past the clubs', () => {
    expect(isOutsideReach({ min: 60, max: 260 }, carries)).toBe(false);
    expect(isOutsideReach({ min: 40, max: 200 }, carries)).toBe(true);
    expect(isOutsideReach({ min: 70, max: 300 }, carries)).toBe(true);
    expect(isOutsideReach({ min: 20, max: 300 }, [])).toBe(false);
  });
});

describe('a ball on the target of the scoring', () => {
  const spot = (carry_yards: number, side_yards: number | null) =>
    spotOnFace({ target_yards: 100, carry_yards, side_yards });

  it('is up for long and right for right, with the edge where the points run out', () => {
    expect(spot(100, 0)).toEqual({ x: 0, y: 0 });
    expect(spot(110, 0)).toEqual({ x: 0, y: -0.5 });
    expect(spot(100, 10)).toEqual({ x: 0.5, y: 0 });
    expect(spot(80, null)).toEqual({ x: 0, y: 1 });
  });

  it('stops at the edge, however wide the miss', () => {
    const { x, y } = spot(160, 80);
    expect(Math.hypot(x, y)).toBeCloseTo(1);
    expect([x, y]).toEqual([0.8, -0.6]);
  });
});

describe('saved games', () => {
  const ball = (target: number, carry: number, side: number | null = 0) => scoreBall(target, { carry, side }, HIT);

  it('come back with total, best ball and average miss', () => {
    const balls = [ball(100, 90), ball(100, 98, null), ball(100, 104)];
    const data = gameRecord({ range: DEFAULT_RANGE, target: 100, balls });
    expect(data).toMatchObject({ total: 220, min_yards: 60, max_yards: 170 });
    const [game] = savedGames([makeRecord('target_game', data)]);
    expect(game.total).toBe(220);
    expect(game.best).toBe(balls[1]);
    expect(game.averageMiss).toBeCloseTo(16 / 3);
    expect(game.withoutDirection).toBe(1);
  });

  it('prefers the closer ball when points are equal', () => {
    const balls = [ball(100, 60), ball(100, 75)];
    expect(savedGames([makeRecord('target_game', { balls })])[0].best).toBe(balls[1]);
  });

  it('leave out other records and damaged ones', () => {
    expect(savedGames([makeRecord('wedge_ball', {}), makeRecord('target_game', {})])).toEqual([]);
  });
});

describe('the remembered range', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('survives a reload, and a damaged one is forgotten', () => {
    const kept = new Map<string, string>();
    vi.stubGlobal('window', {
      localStorage: {
        getItem: (key: string) => kept.get(key) ?? null,
        setItem: (key: string, value: string) => kept.set(key, value),
      },
    });
    expect(readRange()).toBeNull();
    keepRange({ min: 40, max: 90 });
    expect(readRange()).toEqual({ min: 40, max: 90 });
    for (const bad of [
      '{',
      '{"min":90,"max":40}',
      '{"min":"40"}',
      '{"min":0.1,"max":0.2}',
      '{"min":100,"max":101}',
      '{"min":60,"max":9000}',
    ]) {
      kept.set([...kept.keys()][0], bad);
      expect(readRange()).toBeNull();
    }
  });

  it('works without storage', () => {
    vi.stubGlobal('window', undefined);
    expect(readRange()).toBeNull();
    expect(() => keepRange(DEFAULT_RANGE)).not.toThrow();
  });
});
