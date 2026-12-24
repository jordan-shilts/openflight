import { describe, expect, it } from 'vitest';
import type { HistoryRow } from '../../services/shotHistory';
import type { Shot } from '../../types/shot';
import { historyValues, quantile, averageBar, rangeBar, shotValues, usualRanges } from './usualRange';

function row(overrides: Partial<HistoryRow> = {}): HistoryRow {
  return {
    shot_number: 1,
    club: '7-iron',
    profile_name: 'Morgan',
    ball_speed_mph: 104.02,
    club_speed_mph: 77,
    launch_v_deg: 18,
    launch_h_deg: 1,
    carry_yards: 140,
    source: 'measured',
    launch_source: 'camera',
    ball_speed_source: 'ops243',
    launch_angle_horizontal_source: 'camera',
    ...overrides,
  };
}

function shot(overrides: Partial<Shot> = {}): Shot {
  return {
    shot_number: 50,
    ball_speed_mph: 110,
    club_speed_mph: 80,
    launch_angle_vertical: 17,
    launch_angle_horizontal: 2,
    launch_angle_horizontal_source: 'camera',
    angle_source: 'camera',
    ball_speed_source: 'ops243',
    carry_spin_adjusted: 150,
    estimated_carry_yards: 145,
    club: '7-iron',
    profile_name: 'Morgan',
    timestamp: '2026-12-20T10:00:00',
    ...overrides,
  } as Shot;
}

const stored = (count: number, overrides: Partial<HistoryRow> = {}) =>
  Array.from({ length: count }, (_, index) => row({ shot_number: index + 1, carry_yards: 130 + index, ...overrides }));

describe('usual ranges', () => {
  it('needs five shots with the club', () => {
    expect(usualRanges(shot(), [], stored(4)).carry).toBeUndefined();
    expect(usualRanges(shot(), [], stored(5)).carry).toEqual({ low: 130.4, high: 133.6, median: 132, average: 132 });
  });

  it('counts only this player and this club', () => {
    const others = [...stored(9, { profile_name: 'Taylor' }), ...stored(9, { club: 'driver' })];
    expect(usualRanges(shot(), [], others)).toEqual({});
    expect(usualRanges(shot({ profile_name: undefined }), [], stored(9, { profile_name: null }))).toEqual({});
  });

  it('follows a player through a new name, and keeps two of the same name apart', () => {
    const mine = stored(5, { profile_id: 'p1', profile_name: 'Old name' });
    const namesake = stored(9, { profile_id: 'p2', carry_yards: 300 });
    expect(usualRanges(shot({ profile_id: 'p1' }), [], [...mine, ...namesake]).carry?.median).toBe(132);
    // Shots from before ids were stored still match by name.
    expect(usualRanges(shot({ profile_id: 'p1' }), [], stored(5)).carry?.median).toBe(132);
  });

  it('adds the earlier shots on screen, never the shot being judged', () => {
    const earlier = [shot({ shot_number: 48, carry_spin_adjusted: 200 })];
    const ranges = usualRanges(shot({ carry_spin_adjusted: 999 }), earlier, stored(4));
    expect(ranges.carry?.high).toBeGreaterThan(133);
    expect(ranges.carry?.high).toBeLessThan(200);
  });

  it('counts a shot that is both stored and on screen once', () => {
    const current = shot({ shot_number: 5, ball_speed_mph: 104 });
    expect(usualRanges(current, [], stored(5)).carry).toBeUndefined();
    const earlier = shot({ shot_number: 4, ball_speed_mph: 104 });
    expect(usualRanges(current, [earlier], stored(5)).carry).toBeUndefined();
  });

  it('does not mistake another session’s shot of the same number for this one', () => {
    expect(usualRanges(shot({ shot_number: 5, ball_speed_mph: 90 }), [], stored(5)).carry).toBeDefined();
  });
});

describe('what counts towards the usual numbers', () => {
  it('leaves out unsure and estimated speeds, simulated shots and putts', () => {
    for (const source of ['unsure', 'estimated'] as const) {
      expect(historyValues(row({ ball_speed_source: source }))).toBeNull();
      expect(shotValues(shot({ ball_speed_source: source }))).toBeNull();
    }
    expect(historyValues(row({ source: 'simulated' }))).toBeNull();
    expect(shotValues(shot({ angle_source: 'mock' as Shot['angle_source'] }))).toBeNull();
    expect(historyValues(row({ club: 'putter', carry_yards: 0 }))).toBeNull();
    expect(shotValues(shot({ roll_distance_ft: 11 }))).toBeNull();
  });

  it('leaves out a stored shot that was deleted on the monitor', () => {
    expect(historyValues(row({ deleted: true }))).toBeNull();
    expect(historyValues(row({ deleted: false }))).not.toBeNull();
    const five = Array.from({ length: 5 }, (_, index) => row({ shot_number: index + 1, deleted: index === 4 }));
    expect(usualRanges(shot(), [], five).carry).toBeUndefined();
  });

  it('keeps the measured speed of a shot whose height was estimated, but not its height or carry', () => {
    const expected = { carry: null, launch_v: null };
    expect(historyValues(row({ launch_source: 'estimated' }))).toMatchObject({ ...expected, ball_speed: 104.02 });
    expect(shotValues(shot({ angle_source: 'estimated' }))).toMatchObject({ ...expected, ball_speed: 110 });
  });

  it('leaves out a direction nobody measured, which older shots stored as 0.0', () => {
    const neutral = { launch_h_deg: 0, launch_angle_horizontal_source: 'estimated' };
    expect(historyValues(row(neutral))).toMatchObject({ launch_h: null, carry: 140 });
  });

  it('counts a camera direction beside an estimated height', () => {
    expect(shotValues(shot({ angle_source: 'estimated' }))).toMatchObject({ launch_v: null, launch_h: 2 });
    expect(historyValues(row({ launch_source: 'estimated' }))).toMatchObject({ launch_v: null, launch_h: 1 });
  });

  it('leaves out a camera direction read before the monitor was aimed', () => {
    for (const aim of ['unset', 'moved']) {
      expect(shotValues(shot({ camera_launch: { aim_status: aim } }))).toMatchObject({ launch_h: null, carry: 150 });
      expect(historyValues(row({ camera_aim_status: aim }))).toMatchObject({ launch_h: null, carry: 140 });
    }
    expect(shotValues(shot({ camera_launch: { aim_status: 'set' } }))?.launch_h).toBe(2);
    // The camera's aim says nothing about the radar's own direction.
    expect(historyValues(row({ camera_aim_status: 'unset', launch_angle_horizontal_source: 'radar' }))?.launch_h).toBe(
      1
    );
  });

  it('counts shots stored before the monitor said where a speed came from', () => {
    expect(historyValues(row({ ball_speed_source: null }))?.ball_speed).toBe(104.02);
  });
});

describe('the bar', () => {
  it('interpolates between values', () => {
    expect(quantile([30, 10, 20], 0.5)).toBe(20);
    expect(quantile([10, 20], 0.25)).toBe(12.5);
  });

  it('puts the band in the middle and keeps a wild shot on the bar', () => {
    const range = { low: 100, high: 120, median: 110 };
    const { left, width, mark } = rangeBar(range, 110);
    expect(left + width / 2).toBeCloseTo(50);
    expect(mark).toBeCloseTo(50);
    expect(rangeBar(range, 900).mark).toBe(99);
    expect(rangeBar(range, -900).mark).toBe(1);
  });

  it('survives a player who hits the same number every time', () => {
    const { left, width, mark } = rangeBar({ low: 100, high: 100, median: 100 }, 100);
    expect([left, width, mark]).toEqual([50, 0, 50]);
  });
});

describe('full swings only', () => {
  const full = Array.from({ length: 5 }, (_, index) => row({ shot_number: index + 1 }));
  const chips = Array.from({ length: 6 }, (_, index) =>
    row({ shot_number: index + 10, ball_speed_mph: 40, carry_yards: 30 })
  );

  it('leaves chips out of the usual, as the Bag does', () => {
    expect(usualRanges(shot(), [], [...full, ...chips]).carry?.median).toBe(140);
  });

  it('does not measure a chip against full swings', () => {
    expect(usualRanges(shot({ ball_speed_mph: 40 }), [], full)).toEqual({});
  });
});

describe('the slider around an average', () => {
  const range = { low: 90, high: 104, median: 101, average: 100 };

  it('keeps the average in the middle, the usual range around it and this shot in proportion', () => {
    const bar = averageBar(range, 104);
    expect(bar).toEqual({ left: 25, width: 35, mark: 60 });
    expect(averageBar(range, 100).mark).toBe(50);
    expect(averageBar(range, null).mark).toBeNull();
  });

  it('keeps a far shot on the track, and five equal shots drawable', () => {
    expect(averageBar(range, 300).mark).toBe(96);
    expect(averageBar(range, 0).mark).toBe(4);
    expect(averageBar({ low: 5, high: 5, median: 5, average: 5 }, 5)).toEqual({ left: 50, width: 0, mark: 50 });
  });
});
