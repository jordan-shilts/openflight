import { describe, expect, it } from 'vitest';
import type { ShotTrajectory } from '../../types/shot';
import {
  apexPoint,
  axisTicks,
  flightAnimationMs,
  flightTimeAt,
  flownBy,
  niceStep,
  toFlightPoints,
  type FlightPoint,
} from './flightChart';

const trajectory: ShotTrajectory = {
  points: [
    [0, 0, 0, 0],
    [100, 60, -1, 2],
    [150, 90, -2, 3.5],
    [250, 0, -4, 6],
  ],
  carry_yards: 250,
  apex_ft: 90,
  landing_angle_deg: 38.4,
  flight_time_s: 6,
};

const flight: FlightPoint[] = [
  { distance: 0, height: 0, lateral: 0, time: 0 },
  { distance: 100, height: 60, lateral: -1, time: 2 },
  { distance: 150, height: 90, lateral: -2, time: 3.5 },
  { distance: 250, height: 0, lateral: -4, time: 6 },
];

describe('toFlightPoints', () => {
  it('keeps yards and feet for imperial, with lateral and time', () => {
    expect(toFlightPoints(trajectory, 'imperial')).toEqual(flight);
  });

  it('converts distance and height to meters for metric', () => {
    const [, second] = toFlightPoints(trajectory, 'metric');

    expect(second.distance).toBeCloseTo(91.44, 2);
    expect(second.height).toBeCloseTo(18.288, 3);
    expect(second.lateral).toBeCloseTo(-0.9144, 4);
    expect(second.time).toBe(2);
  });
});

describe('niceStep', () => {
  it.each([
    [274.7, 6, 50],
    [129, 4, 50],
    [45, 4, 20],
    [100, 4, 25],
    [10, 6, 2],
    [39, 4, 10],
  ])('splits %d into at most %d steps of %d', (span, maxTicks, step) => {
    expect(niceStep(span, maxTicks)).toBe(step);
    expect(Math.ceil(span / step)).toBeLessThanOrEqual(maxTicks);
  });
});

describe('axisTicks', () => {
  it('lists every step from zero to the axis maximum', () => {
    expect(axisTicks(300, 50)).toEqual([0, 50, 100, 150, 200, 250, 300]);
    expect(axisTicks(7.5, 2.5)).toEqual([0, 2.5, 5, 7.5]);
  });
});

describe('flownBy', () => {
  it('starts with the launch point only', () => {
    expect(flownBy(flight, 0)).toEqual([flight[0], { ...flight[0] }]);
  });

  it('ends at a point interpolated between samples', () => {
    const flown = flownBy(flight, 1);

    expect(flown).toHaveLength(2);
    expect(flown[1]).toEqual({ distance: 50, height: 30, lateral: -0.5, time: 1 });
  });

  it('returns the whole flight once it has landed', () => {
    expect(flownBy(flight, 6)).toEqual(flight);
    expect(flownBy(flight, 99)).toEqual(flight);
  });
});

describe('apexPoint', () => {
  it('finds the highest sample', () => {
    expect(apexPoint(flight)).toEqual(flight[2]);
    expect(apexPoint([])).toBeNull();
  });
});

describe('flight animation timing', () => {
  it('replays at twice real speed within 1.2 to 3.5 seconds', () => {
    expect(flightAnimationMs(5)).toBe(2500);
    expect(flightAnimationMs(1)).toBe(1200);
    expect(flightAnimationMs(9)).toBe(3500);
  });

  it('maps elapsed replay time to flight time and stops at landing', () => {
    expect(flightTimeAt(0, 5)).toBe(0);
    expect(flightTimeAt(1250, 5)).toBe(2.5);
    expect(flightTimeAt(2500, 5)).toBe(5);
    expect(flightTimeAt(10_000, 5)).toBe(5);
    expect(flightTimeAt(-50, 5)).toBe(0);
  });
});
