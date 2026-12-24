import { describe, expect, it } from 'vitest';
import { makeRecord, wedgeBall } from './practiceFixtures';
import { removalsForShot, squareBalls, squareSummary, wedgeChart, widestHole, type Swing } from './wedgeChart';

const HALF = { club: 'sw', swing: 'half' } as const;
const reset = (data: Record<string, unknown> = {}) => makeRecord('wedge_reset', { ...HALF, ...data });
const filled = (club: string, swing: Swing, carry: number) =>
  [carry - 2, carry, carry + 3].map((yards) => wedgeBall(club, swing, yards));

describe('a square', () => {
  it('is empty before any ball', () => {
    expect(squareSummary([], HALF)).toEqual({
      square: HALF,
      count: 0,
      filled: false,
      median: null,
      low: null,
      high: null,
    });
  });

  it('is filled by the third ball, not the second', () => {
    const balls = [wedgeBall('sw', 'half', 50), wedgeBall('sw', 'half', 58), wedgeBall('sw', 'half', 53)];
    expect(squareSummary(balls.slice(0, 2), HALF)).toMatchObject({ count: 2, filled: false, median: 54 });
    expect(squareSummary(balls, HALF)).toMatchObject({ count: 3, filled: true, median: 53, low: 50, high: 58 });
  });

  it('counts only its own club and swing', () => {
    const records = [wedgeBall('sw', 'half', 50), wedgeBall('sw', 'full', 80), wedgeBall('lw', 'half', 40)];
    expect(squareSummary(records, HALF)).toMatchObject({ count: 1, median: 50 });
  });

  it('follows the latest ten balls and still counts them all', () => {
    const records = [20, 21, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69].map((carry) => wedgeBall('sw', 'half', carry));
    expect(squareSummary(records, HALF)).toMatchObject({ count: 12, low: 60, high: 69, median: 64.5 });
  });

  it('starts again after a reset, for that square only', () => {
    const records = [wedgeBall('sw', 'half', 50), wedgeBall('sw', 'full', 80), reset(), wedgeBall('sw', 'half', 55)];
    expect(squareBalls(records, HALF).map((ball) => ball.carry)).toEqual([55]);
    expect(squareBalls(records, { club: 'sw', swing: 'full' })).toHaveLength(1);
  });

  it('leaves out a ball taken back, wherever its undo is saved', () => {
    const [a, b] = [wedgeBall('sw', 'half', 50, 'a'), wedgeBall('sw', 'half', 90, 'b')];
    expect(squareBalls([a, b, reset({ removes: 'b' })], HALF).map((ball) => ball.id)).toEqual(['a']);
    // Saved out of order after a lost connection.
    expect(squareBalls([reset({ removes: 'b' }), a, b], HALF).map((ball) => ball.id)).toEqual(['a']);
  });

  it('skips a record without a carry', () => {
    expect(squareBalls([makeRecord('wedge_ball', { ...HALF, carry_yards: null })], HALF)).toEqual([]);
  });
});

describe('the chart', () => {
  it('has four wedges by three swings', () => {
    expect(wedgeChart([])).toHaveLength(12);
  });

  it('names the widest hole between neighbours, whatever the club', () => {
    const chart = wedgeChart([...filled('lw', 'half', 40), ...filled('sw', 'half', 55), ...filled('gw', 'full', 90)]);
    expect(widestHole(chart)).toMatchObject({
      from: { square: { club: 'sw', swing: 'half' }, median: 55 },
      to: { square: { club: 'gw', swing: 'full' }, median: 90 },
    });
  });

  it('leaves out unfilled squares and needs two filled ones', () => {
    const records = [...filled('lw', 'half', 40), wedgeBall('gw', 'full', 90), wedgeBall('gw', 'full', 91)];
    expect(widestHole(wedgeChart(records))).toBeNull();
    expect(widestHole([])).toBeNull();
  });
});

describe('a deleted shot', () => {
  const records = [wedgeBall('sw', 'half', 50, 'a', 'shot-1'), wedgeBall('gw', 'full', 90, 'b', 'shot-2')];

  it('is taken out of the square it is in', () => {
    const removals = removalsForShot(records, 'shot-2');
    expect(removals).toEqual([{ club: 'gw', swing: 'full', removes: 'b' }]);
    expect(removalsForShot([...records, makeRecord('wedge_reset', removals[0])], 'shot-2')).toEqual([]);
  });

  it('needs nothing when it never counted', () => {
    expect(removalsForShot(records, 'shot-9')).toEqual([]);
  });
});
