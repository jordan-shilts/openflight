import { describe, expect, it } from 'vitest';
import type { HistoryRow } from '../../services/shotHistory';
import type { Shot } from '../../types/shot';
import { median, shotPool } from './shotPool';

const row = (overrides: Partial<HistoryRow> = {}): HistoryRow => ({
  shot_number: 1,
  club: '7-iron',
  profile_name: 'Morgan',
  ball_speed_mph: 104,
  club_speed_mph: 77,
  launch_v_deg: 18,
  launch_h_deg: 2,
  carry_yards: 140,
  source: 'measured',
  launch_source: 'camera',
  ...overrides,
});

const shot = (overrides: Partial<Shot> = {}) =>
  ({
    shot_number: 9,
    ball_speed_mph: 110,
    club_speed_mph: 80,
    launch_angle_vertical: 17,
    launch_angle_horizontal: -2,
    angle_source: 'camera',
    carry_spin_adjusted: 150,
    club: '7-iron',
    profile_name: 'Morgan',
    timestamp: 't9',
    trajectory: {
      points: [
        [0, 0, 0, 0],
        [150, 0, -5.2, 5],
      ],
    },
    ...overrides,
  }) as Shot;

describe('shot pool', () => {
  it('puts stored shots before today’s, each with where it finished', () => {
    const pool = shotPool('Morgan', [shot()], [row()]);

    expect(pool.map((one) => [one.today, one.carry])).toEqual([
      [false, 140],
      [true, 150],
    ]);
    expect(pool[0].side).toBeCloseTo(4.89, 2);
    expect(pool[1].side).toBe(-5.2);
  });

  it('counts a shot that is stored and on screen once', () => {
    expect(shotPool('Morgan', [shot()], [row({ shot_number: 9, ball_speed_mph: 110.02 })])).toHaveLength(1);
  });

  it('leaves out other players, unsure hits and unnamed players', () => {
    expect(shotPool('Morgan', [], [row({ profile_name: 'Taylor' }), row({ ball_speed_source: 'unsure' })])).toEqual([]);
    expect(shotPool('Morgan', [shot({ ball_speed_source: 'unsure' })], [])).toEqual([]);
    expect(shotPool('', [shot()], [])).toEqual([]);
  });

  it('has no side for a direction nobody read, or a curve nobody stored', () => {
    const pool = shotPool(
      'Morgan',
      [shot({ launch_angle_horizontal: null })],
      [row({ launch_h_deg: null }), row({ shot_number: 2, spin_axis_deg: 8 })]
    );
    expect(pool.map((one) => one.side)).toEqual([null, null, null]);
  });

  it('finds the middle of odd, even and empty lists', () => {
    expect([median([3, 1, 2]), median([4, 1, 2, 3]), median([])]).toEqual([2, 2.5, null]);
  });
});
