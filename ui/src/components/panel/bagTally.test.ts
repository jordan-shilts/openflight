import { describe, expect, it } from 'vitest';
import type { HistoryRow } from '../../services/shotHistory';
import type { Shot } from '../../types/shot';
import { talliedRows } from './bag';
import { otherPlayers, tallyShots } from './bagTally';
import { fullSwingPool, sortShots } from './shotPool';

const MORGAN = { id: 'morgan', name: 'Morgan' };

let number = 0;
const row = (overrides: Partial<HistoryRow> = {}): HistoryRow => ({
  shot_number: ++number,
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

describe('bag tally', () => {
  const stored = [
    row(),
    row({ launch_source: 'estimated' }),
    row({ launch_v_deg: null }),
    row({ carry_yards: null }),
    row({ ball_speed_source: 'unsure' }),
    row({ ball_speed_source: 'estimated' }),
    row({ club: null }),
    row({ club: 'unknown' }),
    row({ club: 'putter', carry_yards: 0 }),
    row({ deleted: true }),
    row({ source: 'simulated' }),
  ];

  it('gives every shot hit one reason, and leaves out only simulated ones', () => {
    const tally = tallyShots(sortShots(MORGAN, [], stored));

    expect(tally).toEqual({
      hit: 10,
      counted: 1,
      leftOut: { noCarry: 3, unsure: 1, estimated: 1, noClub: 2, putt: 1, deleted: 1 },
    });
    expect(Object.values(tally.leftOut).reduce((sum, count) => sum + count, tally.counted)).toBe(tally.hit);
  });

  it('counts for each club what its row counts', () => {
    const [club] = talliedRows(sortShots(MORGAN, [], stored));
    expect(club).toMatchObject({ club: '7-iron', count: 1, tally: { hit: 7, counted: 1 } });
  });

  it('counts a shot on screen once, and a speed training swing never', () => {
    const shown = { ...row(), shot_number: 90, launch_angle_vertical: 18, launch_angle_horizontal: 1, timestamp: 't' };
    const shots = [
      { ...shown, angle_source: 'camera', carry_spin_adjusted: 141 },
      { ...shown, shot_number: 91, mode: 'swing-speed' },
    ] as unknown as Shot[];
    expect(tallyShots(sortShots(MORGAN, shots, [row({ shot_number: 90 })]))).toMatchObject({ hit: 1, counted: 1 });
  });

  it('agrees with the pool the other screens use', () => {
    const { pool } = fullSwingPool(MORGAN, [], stored, []);
    expect(pool.filter((shot) => shot.carry !== null && shot.club === '7-iron')).toHaveLength(1);
  });

  it('counts the shots of the other players, most first', () => {
    const others = [
      row({ profile_name: 'Parker' }),
      row({ profile_name: 'Taylor' }),
      row({ profile_name: 'Taylor' }),
      row({ profile_name: 'Taylor', deleted: true }),
    ];
    expect(otherPlayers(MORGAN, [...stored, ...others])).toEqual([
      { name: 'Taylor', count: 2 },
      { name: 'Parker', count: 1 },
    ]);
  });
});
