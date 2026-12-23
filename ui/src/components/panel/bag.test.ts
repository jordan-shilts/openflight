import { describe, expect, it } from 'vitest';
import { bagGaps, bagRows, bagScale, sessionRecap } from './bag';
import type { PooledShot } from './shotPool';

let next = 0;
const pooled = (club: string, carry: number | null, side: number | null = 0): PooledShot => ({
  key: `s${next++}`,
  club,
  carry,
  side,
  ball_speed: 100,
  club_speed: null,
  launch_v: 18,
  launch_h: side === null ? null : 0,
  today: true,
});
/** Five shots around a carry, `step` yards apart. */
const five = (club: string, middle: number, step = 1, side: number | null = 0) =>
  [-2, -1, 0, 1, 2].map((offset) => pooled(club, middle + offset * step, side));
const names = (pair: { longer: { club: string }; shorter: { club: string } } | null) =>
  pair && [pair.longer.club, pair.shorter.club];

describe('bag rows', () => {
  it('follows the bag from longest to shortest, leaving out the putter and training sticks', () => {
    const rows = bagRows([
      ...five('pw', 110),
      ...five('driver', 230),
      ...five('5-hybrid', 180),
      pooled('putter', 3),
      pooled('Swing Speed', 100),
    ]);
    expect(rows.map((row) => row.club)).toEqual(['driver', '5-hybrid', 'pw']);
  });

  it('gives a band from the 10th to the 90th percentile, and none for four shots', () => {
    const [enough, few] = bagRows([...five('7-iron', 150, 10), ...five('8-iron', 140).slice(1)]);
    expect(enough.carry).toEqual({ low: 134, high: 166, median: 150 });
    expect(few).toMatchObject({ count: 4, carry: null, side: null });
  });

  it('counts only the last ten carries when asked', () => {
    const old = Array.from({ length: 8 }, () => pooled('7-iron', 100));
    const recent = Array.from({ length: 10 }, () => pooled('7-iron', 150));
    const shots = [...old, ...recent, pooled('7-iron', null)];
    expect(bagRows(shots)[0]).toMatchObject({ count: 18 });
    expect(bagRows(shots, true)[0]).toMatchObject({ count: 10, carry: { low: 150, high: 150 } });
  });
});

describe('bag gaps', () => {
  it('finds the widest gap and the closest overlap', () => {
    const { widest, overlap } = bagGaps(
      bagRows([...five('6-iron', 170), ...five('7-iron', 150), ...five('8-iron', 147), ...five('9-iron', 130)])
    );
    expect([names(widest), widest?.yards]).toEqual([['6-iron', '7-iron'], 20]);
    expect([names(overlap), overlap?.yards]).toEqual([['7-iron', '8-iron'], 3]);
  });

  it('claims no gap across a club with too few shots', () => {
    const rows = bagRows([...five('7-iron', 150), pooled('8-iron', 140), ...five('9-iron', 120)]);
    expect(bagGaps(rows)).toEqual({ widest: null, overlap: null });
  });

  it('calls clubs that only overlap no gap, also when the shorter one goes farther', () => {
    const { widest, overlap } = bagGaps(bagRows([...five('7-iron', 140), ...five('8-iron', 152)]));
    expect(widest).toBeNull();
    expect(overlap?.yards).toBe(-12);
  });

  it('keeps every band on the scale, even a single one with no width', () => {
    const at = bagScale(bagRows(Array.from({ length: 5 }, () => pooled('7-iron', 150))));
    expect(at(150)).toBe(50);
    const wide = bagRows([...five('driver', 230, 10), ...five('lw', 60)]);
    const place = bagScale(wide);
    expect(place(wide[1].carry!.low)).toBeGreaterThan(0);
    expect(place(wide[0].carry!.high)).toBeLessThan(100);
  });
});

describe('session recap', () => {
  it('judges steadiness and direction against distance, not in plain yards', () => {
    const recap = sessionRecap([...five('driver', 240, 3, 12), ...five('lw', 60, 2, 6)]);
    // The driver is spread wider in yards, and farther off line, but goes four times as far.
    expect(recap.steadiest?.club).toBe('driver');
    expect(recap.workOn?.club).toBe('lw');
  });

  it('needs five shots each with two clubs to name a steadiest', () => {
    expect(sessionRecap([...five('7-iron', 150), ...five('8-iron', 140).slice(1)]).steadiest).toBeNull();
  });

  it('can point at the only club, on either side', () => {
    expect(sessionRecap(five('7-iron', 150, 1, -8)).workOn).toMatchObject({ club: '7-iron', side: -8 });
  });

  it('says nothing about direction when it was not read often enough', () => {
    const shots = [...five('7-iron', 150, 1, null), ...five('7-iron', 150, 1, 9).slice(1)];
    expect(sessionRecap(shots).workOn).toBeNull();
    expect(sessionRecap([])).toEqual({ steadiest: null, workOn: null });
  });
});
