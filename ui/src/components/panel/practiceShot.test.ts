import { describe, expect, it } from 'vitest';
import { makeShot } from './practiceFixtures';
import { readLanding } from './practiceShot';

describe('readLanding', () => {
  it('gives carry and side of a trusted shot', () => {
    expect(readLanding(makeShot())).toEqual({ carry: 60, side: 5 });
  });

  it('keeps the carry when only the direction was not read', () => {
    expect(readLanding(makeShot({ launch_angle_horizontal_source: 'estimated' }))).toEqual({ carry: 60, side: null });
    expect(readLanding(makeShot({ launch_angle_horizontal: null }))).toEqual({ carry: 60, side: null });
  });

  it.each([
    ['unsure', { ball_speed_source: 'unsure' }],
    ['simulated', { mode: 'mock', launch_angle_vertical_source: 'mock' }],
    ['no_flight', { club: 'putter', roll_distance_ft: 12 }],
    ['no_flight', { mode: 'swing-speed', club: 'Swing Speed' }],
    ['not_read', { ball_speed_source: 'estimated' }],
    ['not_read', { launch_angle_vertical: null }],
    ['not_read', { angle_source: 'estimated' }],
  ] as const)('says %s for %o', (problem, overrides) => {
    expect(readLanding(makeShot(overrides))).toBe(problem);
  });
});
