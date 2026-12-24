import { describe, expect, it } from 'vitest';
import type { HistoryRow } from '../../services/shotHistory';
import type { Shot } from '../../types/shot';
import type { PracticeRecord } from '../../services/practiceRecords';
import { fullSwingPool, landings, median, partSwings, shotPool, summarize } from './shotPool';

const MORGAN = { id: 'morgan', name: 'Morgan' };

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
    const pool = shotPool(MORGAN, [shot()], [row()]);

    expect(pool.map((one) => [one.today, one.carry])).toEqual([
      [false, 140],
      [true, 150],
    ]);
    expect(pool[0].side).toBeCloseTo(4.89, 2);
    expect(pool[1].side).toBe(-5.2);
  });

  it('counts a shot that is stored and on screen once', () => {
    expect(shotPool(MORGAN, [shot()], [row({ shot_number: 9, ball_speed_mph: 110.02 })])).toHaveLength(1);
  });

  it('keeps a stored shot that only looks like one on screen, from another day', () => {
    const today = shot({ timestamp: '2026-12-23T18:00:00' });
    const same = { shot_number: 9, ball_speed_mph: 110 };
    expect(shotPool(MORGAN, [today], [row({ ...same, shot_at: '2026-12-01T18:00:00+00:00' })])).toHaveLength(2);
    expect(shotPool(MORGAN, [today], [row({ ...same, shot_at: '2026-12-23T18:00:00+00:00' })])).toHaveLength(1);
  });

  it('counts an older shot stored before the monitor said where its speed came from', () => {
    expect(shotPool(MORGAN, [], [row({ ball_speed_source: null, launch_source: null })])[0].carry).toBe(140);
  });

  it('leaves out other players, unsure hits and unnamed players', () => {
    expect(shotPool(MORGAN, [], [row({ profile_name: 'Taylor' }), row({ ball_speed_source: 'unsure' })])).toEqual([]);
    expect(shotPool(MORGAN, [shot({ ball_speed_source: 'unsure' })], [])).toEqual([]);
    expect(shotPool({ id: '', name: '' }, [shot()], [])).toEqual([]);
  });

  it('has no side for a direction nobody read, or a curve nobody stored', () => {
    const pool = shotPool(
      MORGAN,
      [shot({ launch_angle_horizontal: null })],
      [row({ launch_h_deg: null }), row({ shot_number: 2, spin_axis_deg: 8 })]
    );
    expect(pool.map((one) => one.side)).toEqual([null, null, null]);
  });

  it('finds the middle of odd, even and empty lists', () => {
    expect([median([3, 1, 2]), median([4, 1, 2, 3]), median([])]).toEqual([2, 2.5, null]);
  });
});

const wedgeBall = (
  data: Record<string, unknown> = {},
  kind: PracticeRecord['kind'] = 'wedge_ball'
): PracticeRecord => ({
  id: 'r1',
  profile_id: 'morgan',
  kind,
  data: { shot_timestamp: '2026-12-22T10:00:00', shot_number: 9, ball_speed_mph: 60.1, ...data },
});

describe('wedge chart balls', () => {
  const stored = row({ shot_number: 9, ball_speed_mph: 60.12, shot_at: '2026-12-22T18:00:00+00:00' });

  it('count like any other shot when they were full swings', () => {
    const { hasShot, hasRow } = partSwings([wedgeBall({ swing: 'full' })]);
    expect(hasShot(shot({ timestamp: '2026-12-22T10:00:00' }))).toBe(false);
    expect(hasRow(stored)).toBe(false);
  });

  it('are found on screen by timestamp', () => {
    const { hasShot } = partSwings([wedgeBall()]);
    expect(hasShot(shot({ timestamp: '2026-12-22T10:00:00' }))).toBe(true);
    expect(hasShot(shot({ timestamp: '2026-12-22T10:01:00' }))).toBe(false);
  });

  it('are found in the history by shot number and ball speed', () => {
    const { hasRow } = partSwings([wedgeBall({ ball_speed_mph: 88 }), wedgeBall()]);
    expect(hasRow(stored)).toBe(true);
    expect(hasRow({ ...stored, shot_at: undefined })).toBe(true);
    expect(hasRow({ ...stored, shot_number: 8 })).toBe(false);
    expect(hasRow({ ...stored, ball_speed_mph: 61 })).toBe(false);
  });

  it('are not mixed up with the same number and speed from another session', () => {
    expect(partSwings([wedgeBall()]).hasRow({ ...stored, shot_at: '2026-11-02T18:00:00+00:00' })).toBe(false);
  });

  it('ignores other records and ones missing their fields', () => {
    const { hasRow, hasShot } = partSwings([
      wedgeBall({}, 'target_game'),
      { ...wedgeBall(), data: {} },
      wedgeBall({ shot_number: null }),
    ]);
    expect(hasRow(stored)).toBe(false);
    expect(hasRow({ ...stored, shot_number: null })).toBe(false);
    expect(hasShot(shot({ timestamp: 'other' }))).toBe(false);
  });

  it('leave the pool once each, whether stored, on screen or both', () => {
    const onScreen = shot({ timestamp: '2026-12-22T10:00:00', shot_number: 9, ball_speed_mph: 60.1 });
    for (const [shots, rows] of [
      [[onScreen], []],
      [[], [stored]],
      [[onScreen], [stored]],
      // The recorded speed can differ from the stored one; the shot on screen still ties them together.
      [[{ ...onScreen, ball_speed_mph: 60.16 }], [{ ...stored, ball_speed_mph: 60.19 }]],
    ] as [Shot[], HistoryRow[]][]) {
      const { pool, partSwingCount } = fullSwingPool(MORGAN, [...shots, shot()], [...rows, row()], [wedgeBall()]);
      expect([pool.map((one) => one.carry), partSwingCount]).toEqual([[140, 150], 1]);
    }
  });
});

describe('summary', () => {
  it('needs five carries for a band and five directions for a middle', () => {
    const rows = Array.from({ length: 5 }, (_, index) => row({ shot_number: index, carry_yards: 140 + index }));
    const pool = shotPool(MORGAN, [], [...rows, row({ shot_number: 9, launch_source: 'estimated' })]);
    expect(summarize(pool)).toMatchObject({ count: 5, carry: { median: 142 } });
    expect(summarize(pool).side).toBeCloseTo(4.96, 2);

    const oneUnread = shotPool(MORGAN, [], [...rows.slice(1), row({ shot_number: 0, launch_h_deg: null })]);
    expect(landings(oneUnread)).toHaveLength(4);
    expect(summarize(oneUnread)).toMatchObject({ count: 5, side: null });
    expect(summarize([])).toEqual({ count: 0, carry: null, side: null });
  });
});
