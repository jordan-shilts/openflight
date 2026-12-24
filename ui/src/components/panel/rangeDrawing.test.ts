import { describe, expect, it } from 'vitest';
import type { ShotTrajectory } from '../../types/shot';
import { project, sceneView, toRangePoints, yardageStep } from './rangeDrawing';

const KIOSK = { width: 1024, height: 380, rem: 24 };
const PHONE = { width: 390, height: 500, rem: 18 };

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

  it('puts right of the target line on the right, higher up and further away toward the horizon', () => {
    const view = sceneView(KIOSK, 150);
    const near = project(view, 50, 0, 0);
    const far = project(view, 150, 0, 0);
    expect(near.x).toBe(view.centerX);
    expect(far.y).toBeLessThan(near.y);
    expect(far.y).toBeGreaterThan(view.horizon);
    expect(project(view, 150, 0, 10).x).toBeGreaterThan(view.centerX);
    expect(project(view, 150, 0, -10).x).toBeLessThan(view.centerX);
    expect(project(view, 150, 20, 0).y).toBeLessThan(far.y);
  });

  it.each([
    ['a chip', 8, 6],
    ['a flop', 12, 45],
    ['a wedge', 90, 85],
    ['a 7 iron', 145, 90],
    ['a drive', 260, 95],
  ])('keeps all of %s in the picture on every screen', (_name, carry, apexFt) => {
    for (const size of [KIOSK, PHONE, { width: 800, height: 215, rem: 18.7 }]) {
      const points = toRangePoints(flight(carry, apexFt));
      const view = sceneView(size, carry, points);
      for (const point of points) {
        const at = project(view, point.distance, point.height, point.lateral);
        expect(at.y).toBeGreaterThan(0);
        expect(at.y).toBeLessThan(size.height);
      }
    }
  });

  it('moves the target line over for the flight card, except on an upright phone', () => {
    expect(sceneView(KIOSK, 150, [], 0.4).centerX).toBeCloseTo(KIOSK.width * 0.4);
    const phone = { ...PHONE, height: 260 };
    expect(sceneView(phone, 150, [], 0.4).centerX).toBe(sceneView(phone, 150).centerX);
  });

  it('zooms in for a chip, and has a picture for a shot with no carry', () => {
    expect(sceneView(KIOSK, 10).scale).toBeLessThan(sceneView(KIOSK, 150).scale);
    expect(sceneView(KIOSK, 0).scale).toBe(1);
    expect(yardageStep(0.3)).toBe(20);
    expect(yardageStep(1.5)).toBe(50);
  });
});
