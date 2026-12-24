import { describe, expect, it } from 'vitest';
import type { Shot } from '../../types/shot';
import { clubCounts, finishText, leftOutReasons, mostHitClub, shotDetail } from './sessionShots';

const shot = (overrides: Partial<Shot> = {}) =>
  ({
    ball_speed_mph: 104,
    ball_speed_source: 'ops243',
    club_speed_mph: 78,
    smash_factor: 1.33,
    launch_angle_vertical: 18,
    launch_angle_horizontal: 2.6,
    launch_angle_confidence: 0.8,
    launch_angle_vertical_source: 'camera',
    launch_angle_horizontal_source: 'camera',
    angle_source: 'camera',
    club_angle_deg: null,
    club_path_deg: null,
    spin_axis_deg: null,
    spin_rpm: 6100,
    spin_source: 'calculated',
    carry_spin_adjusted: 145,
    estimated_carry_yards: 140,
    club: '7-iron',
    timestamp: 't1',
    trajectory: {
      points: [
        [0, 0, 0, 0],
        [145, 0, 6.4, 5],
      ],
      carry_yards: 145,
      apex_ft: 84,
      landing_angle_deg: 46,
      flight_time_s: 5.1,
    },
    ...overrides,
  }) as Shot;

const detail = (overrides?: Partial<Shot>) =>
  Object.fromEntries(shotDetail(shot(overrides), 'imperial').map((row) => [row.id, [row.value, row.how]]));

describe('session clubs', () => {
  it('goes by the club on each shot; the first wins a tie', () => {
    const shots = [shot({ club: 'pw' }), shot(), shot({ club: 'pw' }), shot()];
    expect([...clubCounts(shots)]).toEqual([
      ['pw', 2],
      ['7-iron', 2],
    ]);
    expect(mostHitClub(shots)).toBe('pw');
    expect(mostHitClub([...shots, shot()])).toBe('7-iron');
    expect(mostHitClub([])).toBeNull();
  });
});

describe('where a ball finished', () => {
  it('says the side, or why there is none', () => {
    const text = (overrides: Partial<Shot>) => finishText(shot(overrides), 'imperial');
    expect(text({})).toBe('6 yds right');
    expect(text({ ball_speed_source: 'unsure' })).toBe('Speed not confirmed');
    expect(text({ launch_angle_vertical_source: 'mock' })).toBe('Simulated');
    expect(text({ launch_angle_horizontal: null })).toBe('Direction not seen');
    expect(text({ launch_angle_horizontal_source: 'estimated' })).toBe('Direction not seen');
    expect(text({ launch_angle_horizontal: null, camera_launch: { aim_status: 'moved' } })).toBe('Camera not aimed');
    expect(text({ trajectory: null })).toBe('Not read');
    expect(text({ club: 'putter', roll_distance_ft: 12 })).toBe('Putt: it rolled, no flight');
    expect(text({ mode: 'swing-speed' })).toBe('Swing only');
  });

  it('counts why balls are not in the landing picture, the most common reason first', () => {
    const shots = [
      shot(),
      shot({ launch_angle_horizontal: null }),
      shot({ ball_speed_source: 'unsure', launch_angle_horizontal: null }),
      shot({ launch_angle_horizontal: null }),
    ];
    expect(leftOutReasons(shots)).toEqual([
      ['Direction not seen', 2],
      ['Speed not confirmed', 1],
    ]);
  });
});

describe('shot detail', () => {
  it('says how every value was obtained', () => {
    expect(detail({ club_path_deg: 1.2, spin_axis_deg: 3 })).toMatchObject({
      ball_speed: ['104.0 mph', 'measured'],
      carry: ['145 yds', 'calculated'],
      club_speed: ['78.0 mph', 'measured'],
      smash: ['1.33', 'calculated'],
      launch_h: ['2.6° right', 'measured'],
      spin: ['6,100 rpm', 'estimated'],
      spin_axis: ['3.0° right', 'calculated'],
      club_path: ['1.2° right', 'measured'],
      club_aoa: [null, ''],
      finish: ['6 yds right', 'calculated'],
      apex: ['84 ft', 'calculated'],
    });
  });

  it('never calls a flight without a read direction straight', () => {
    expect(detail({ launch_angle_horizontal: null })).toMatchObject({ launch_h: [null, ''], finish: [null, ''] });
  });

  it('passes a doubtful speed or launch on to what rests on it', () => {
    expect(detail({ ball_speed_source: 'unsure' })).toMatchObject({
      carry: ['145 yds', 'unsure'],
      apex: ['84 ft', 'unsure'],
    });
    expect(detail({ angle_source: 'estimated' })).toMatchObject({
      carry: ['145 yds', 'estimated'],
      // The camera still read the direction; how far right rests on the carry.
      finish: ['6 yds right', 'estimated'],
    });
  });

  it('says why a number is missing or doubtful', () => {
    const why = (overrides?: Partial<Shot>) =>
      Object.fromEntries(shotDetail(shot(overrides), 'imperial').map((row) => [row.id, row.why]));
    expect(why({ club_speed_mph: null, smash_factor: null, angle_source: 'estimated' })).toMatchObject({
      ball_speed: '',
      club_speed: 'Club not seen',
      smash: 'Club not seen',
      launch_v: 'Launch not seen',
      carry: 'Launch not seen',
      apex: 'Launch not seen',
      spin_axis: 'Spin not measured',
    });
    expect(why({ launch_angle_horizontal: null })).toMatchObject({
      finish: 'Direction not seen',
      launch_h: 'Direction not seen',
    });
  });

  it('marks every value of a simulated shot', () => {
    const sources = Object.values(detail({ angle_source: 'mock' as Shot['angle_source'] })).filter(([value]) => value);
    expect(new Set(sources.map(([, how]) => how))).toEqual(new Set(['Simulated']));
  });

  it('shows a swing speed rep its own speed and no totals', () => {
    expect(Object.keys(detail({ mode: 'swing-speed', club: 'Swing Speed', trajectory: null }))).toEqual([
      'swing_last',
      'swing_implement',
    ]);
  });
});
