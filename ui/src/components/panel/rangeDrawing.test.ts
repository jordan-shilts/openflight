import { describe, expect, it } from 'vitest';
import type { ShotTrajectory } from '../../types/shot';
import {
  aboveView,
  drawFlight,
  liftToScale,
  project,
  rangeView,
  smoothFlight,
  straightFlight,
  toRangePoints,
  type FlightDrawing,
} from './rangeDrawing';

const KIOSK = { width: 1024, height: 528, rem: 24 };
const PHONE = { width: 390, height: 500, rem: 18 };
const SCREENS = [KIOSK, { width: 800, height: 351, rem: 18.7 }, { width: 800, height: 430, rem: 18.7 }, PHONE];

function flight(carry: number, apexFt: number, side = 0): ShotTrajectory {
  return {
    points: [
      [0, 0, 0, 0],
      [carry * 0.55, apexFt, side / 2, 2],
      [carry, 0, side, 4],
    ],
    carry_yards: carry,
    apex_ft: apexFt,
    landing_angle_deg: 40,
    flight_time_s: 4,
  };
}

describe('range scene', () => {
  it('turns heights into yards and leaves the rest alone', () => {
    expect(toRangePoints(flight(150, 90, -6))[1]).toEqual({ distance: 82.5, height: 30, lateral: -3, time: 2 });
  });

  it('puts the ball at the foot of the picture, clear of the numbers, whatever the screen', () => {
    for (const size of SCREENS) {
      const view = rangeView(size);
      const ball = project(view, 0, 0, 0);
      expect(ball.x).toBeGreaterThan(size.width * (view.portrait ? 0.1 : 0.42));
      expect(ball.x).toBeLessThan(size.width * 0.6);
      expect(ball.y).toBeGreaterThan(view.horizon);
      expect(ball.y).toBeLessThan(size.height);
      expect(project(rangeView(size, 10), 0, 0, 0)).toEqual({
        x: expect.closeTo(ball.x, 6),
        y: expect.closeTo(ball.y, 6),
      });
    }
  });

  it('runs away to the right: farther is higher and farther right, and so is a miss to that side', () => {
    const view = rangeView(KIOSK);
    const near = project(view, 50, 0, 0);
    const far = project(view, 150, 0, 0);
    expect(far.y).toBeLessThan(near.y);
    expect(far.y).toBeGreaterThan(view.horizon);
    expect(far.x).toBeGreaterThan(near.x);
    expect(project(view, 150, 0, 10).x).toBeGreaterThan(far.x);
    expect(project(view, 150, 0, -10).x).toBeLessThan(far.x);
    expect(project(view, 150, 20, 0).y).toBeLessThan(far.y);
  });

  it.each([
    ['a chip', 8, 6, 0],
    ['a flop', 12, 45, 0],
    ['a wedge', 90, 85, 4],
    ['a 7 iron', 145, 90, -8],
    ['a sliced drive', 250, 95, 40],
    ['a towering one', 140, 175, 0],
  ])('keeps all of %s in the picture on every kiosk screen', (_name, carry, apexFt, side) => {
    for (const size of SCREENS.filter((screen) => screen !== PHONE)) {
      const view = rangeView(size, carry);
      for (const point of liftToScale(toRangePoints(flight(carry, apexFt, side)), view, apexFt)) {
        const at = project(view, point.distance, point.height, point.lateral);
        expect(at.y).toBeGreaterThan(0);
        expect(at.y).toBeLessThan(size.height);
        expect(at.x).toBeLessThan(size.width);
      }
    }
  });

  it('stops the highest and longest under the header’s buttons', () => {
    const view = rangeView(KIOSK, 262);
    const top = Math.min(
      ...liftToScale(toRangePoints(flight(262, 125, 30)), view, 125).map(
        ({ distance, height, lateral }) => project(view, distance, height, lateral).y
      )
    );
    expect(top).toBeGreaterThanOrEqual(KIOSK.rem * 5.1 - 0.001);
  });

  /** How far a flight's top stands over the ground under it, in pixels. */
  const climb = (size: (typeof SCREENS)[number], carry: number, apexFt: number) => {
    const view = rangeView(size, carry);
    const points = liftToScale(toRangePoints(flight(carry, apexFt)), view, apexFt);
    return Math.max(
      ...points.map(
        ({ distance, height, lateral }) =>
          project(view, distance, 0, lateral).y - project(view, distance, height, lateral).y
      )
    );
  };

  it('draws twice the height twice as high, however far the shot went', () => {
    for (const size of SCREENS) {
      expect(climb(size, 130, 96)).toBeCloseTo(2 * climb(size, 130, 48), 3);
      expect(climb(size, 200, 80)).toBeCloseTo(climb(size, 90, 80), 3);
    }
  });

  it('leaves the landing spot where it was', () => {
    const points = toRangePoints(flight(150, 90, -6));
    expect(liftToScale(points, rangeView(KIOSK), 90).at(-1)).toEqual(points.at(-1));
  });

  it('steps in for a chip only', () => {
    expect(rangeView(KIOSK, 12).scale).toBeLessThan(1);
    expect(rangeView(KIOSK, 40)).toEqual(rangeView(KIOSK, 250));
    expect(rangeView(KIOSK)).toEqual(rangeView(KIOSK, 250));
  });

  it('smooths a short flight without moving its ends or its clock', () => {
    const points = toRangePoints(flight(12, 9, 1));
    const smooth = smoothFlight(points);
    expect(smooth.length).toBeGreaterThan(50);
    expect(smooth[0]).toEqual(points[0]);
    expect(smooth.at(-1)).toEqual(points.at(-1));
    expect(smooth.every((point, index) => index === 0 || point.time > smooth[index - 1].time)).toBe(true);
    expect(smoothFlight([])).toEqual([]);
  });
});

describe('the range from above', () => {
  const shots = (...sides: number[]) => sides.map((side) => toRangePoints(flight(150, 90, side)));

  it('has up as away, left as left, and no height', () => {
    const view = aboveView(KIOSK, shots(-6));
    const tee = project(view, 0, 0, 0);
    expect(project(view, 150, 0, 0)).toEqual({ x: tee.x, y: expect.any(Number) });
    expect(project(view, 150, 0, 0).y).toBeLessThan(tee.y);
    expect(project(view, 150, 0, -6).x).toBeLessThan(tee.x);
    expect(project(view, 150, 0, 6).x).toBeGreaterThan(tee.x);
    expect(project(view, 80, 30, 0)).toEqual(project(view, 80, 0, 0));
  });

  it.each([
    ['a chip', 8, 1],
    ['a 7 iron', 145, -8],
    ['a sliced drive', 250, 70],
    ['a wild one', 120, -100],
  ])('keeps all of %s beside the numbers and under the header on every screen', (_name, carry, side) => {
    for (const size of SCREENS) {
      const points = toRangePoints(flight(carry, 80, side));
      const view = aboveView(size, [points]);
      for (const point of points) {
        const at = project(view, point.distance, point.height, point.lateral);
        expect(at.y).toBeGreaterThan(size.height * 0.2);
        expect(at.y).toBeLessThan(size.height);
        expect(at.x).toBeGreaterThan(size.width * (view.portrait ? 0.05 : 0.42));
        expect(at.x).toBeLessThan(size.width * 0.96);
      }
    }
  });

  it('makes room for the widest and longest of the earlier shots', () => {
    const alone = aboveView(KIOSK, shots(0)).above!;
    const together = aboveView(KIOSK, [...shots(0, 60), toRangePoints(flight(250, 90))]).above!;
    expect(together.along).toBeLessThan(alone.along);
    expect(together.across).toBeLessThan(alone.across);
  });

  it('is halfway between the two views halfway through the turn', () => {
    const from = rangeView(KIOSK);
    const to = aboveView(KIOSK, shots(0));
    const at = (view: Parameters<typeof project>[0]) => project(view, 100, 10, 5);
    const middle = at({ ...to, from, share: 0.5 });
    expect(middle.x).toBeCloseTo((at(from).x + at(to).x) / 2);
    expect(middle.y).toBeCloseTo((at(from).y + at(to).y) / 2);
  });
});

describe('the flight on the range', () => {
  /** A canvas that only remembers what was asked of it. */
  const recorder = () => {
    const calls: Array<[string, unknown[]]> = [];
    const stops: string[] = [];
    const gradient = { addColorStop: (_at: number, color: string) => stops.push(color) };
    const ctx = new Proxy({} as Record<string, unknown>, {
      get: (kept, name: string) =>
        kept[name] ??
        ((...args: unknown[]) => {
          calls.push([name, args]);
          return gradient;
        }),
      set: (kept, name: string, value) => {
        kept[name] = value;
        return true;
      },
    }) as unknown as CanvasRenderingContext2D;
    return { ctx, calls, stops };
  };
  const draw = (changes: Partial<FlightDrawing> = {}) => {
    const { ctx, calls, stops } = recorder();
    const flown = smoothFlight(toRangePoints(flight(145, 84)));
    drawFlight(ctx, rangeView(KIOSK), {
      flown,
      settled: 0,
      broken: false,
      earlier: [],
      overhead: 0,
      opacity: 1,
      ...changes,
    });
    return { names: calls.map(([name]) => name), stops };
  };
  const strengths = (stops: string[]) =>
    stops.filter((color) => color.startsWith('rgba(255,115,82')).map((color) => Number(/([\d.]+)\)$/.exec(color)![1]));

  it('fades the line from the ball back to the tee, and rests as one solid line once it lands', () => {
    const [tail, middle, head] = strengths(draw().stops);
    expect(tail).toBeLessThan(middle);
    expect(middle).toBeLessThan(head);
    expect(strengths(draw({ settled: 1 }).stops)).toEqual([1, 1, 1]);
  });

  it('shows the straight line and the curve away from it, for a curve that is known', () => {
    const flown = smoothFlight(toRangePoints(flight(145, 84, -14)));
    const straight = straightFlight(flown, 2);
    expect(straight?.at(-1)?.lateral).toBeCloseTo(145 * Math.tan((2 * Math.PI) / 180), 6);
    const strokes = (names: string[]) => names.filter((name) => name === 'stroke').length;
    expect(strokes(draw({ flown, straight }).names)).toBe(2);
    expect(strokes(draw({ flown }).names)).toBe(0);
    // A guess is one broken line and its shadow, never a curve.
    expect(strokes(draw({ flown, straight, broken: true }).names)).toBe(strokes(draw({ flown, broken: true }).names));
  });

  it('claims no curve for a ball that went straight', () => {
    const straight = flight(145, 84, 145 * Math.tan((3 * Math.PI) / 180));
    straight.points[1][2] = straight.points[1][0] * Math.tan((3 * Math.PI) / 180);
    expect(straightFlight(toRangePoints(straight), 3)).toBeUndefined();
    expect(straightFlight([], 3)).toBeUndefined();
  });

  it('leaves only dots of the earlier shots from behind the ball, and draws their latest lines from above', () => {
    const earlier = Array.from({ length: 30 }, (_, index) => toRangePoints(flight(140, 80, index - 15)));
    const count = (names: string[], name: string) => names.filter((other) => other === name).length;
    const behind = draw({ earlier }).names;
    expect(count(behind, 'stroke')).toBe(0);
    expect(count(behind, 'ellipse')).toBe(count(draw().names, 'ellipse') + 30);
    const above = draw({ earlier, overhead: 1 }).names;
    expect(count(above, 'stroke')).toBe(20);
    expect(count(above, 'ellipse')).toBe(count(behind, 'ellipse'));
  });

  it('breaks the line of a guess, and draws none before there is a flight', () => {
    expect(draw({ broken: true }).names).toContain('setLineDash');
    expect(draw().names.filter((name) => name === 'stroke')).toHaveLength(0);
    expect(strengths(draw({ flown: [] }).stops)).toEqual([]);
  });
});
