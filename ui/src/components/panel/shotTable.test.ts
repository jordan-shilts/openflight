import { describe, expect, it } from 'vitest';
import type { Shot } from '../../types/shot';
import {
  dayText,
  filterChoices,
  filterRows,
  NEWEST_FIRST,
  nextSort,
  rowCells,
  shotCell,
  shotRows,
  sortRows,
  type ShotColumn,
} from './shotTable';

const shot = (overrides: Partial<Shot> = {}) =>
  ({
    timestamp: '2026-12-20T15:00:00',
    profile_id: 'morgan',
    profile_name: 'Morgan',
    club: '7-iron',
    ball_speed_mph: 104,
    ball_speed_source: 'ops243',
    club_speed_mph: 78,
    launch_angle_vertical: 18,
    launch_angle_horizontal: 2,
    angle_source: 'camera',
    spin_rpm: 6100,
    spin_source: 'calculated',
    carry_spin_adjusted: 145,
    estimated_carry_yards: 140,
    ...overrides,
  }) as Shot;

const NOTHING = { player: null, club: null, day: null };
const rows = shotRows([
  shot({ club_speed_mph: 90, club: 'driver' }),
  shot({ club_speed_mph: null, club: 'putter' }),
  shot({ profile_id: 'taylor', profile_name: 'Taylor', club_speed_mph: 70, timestamp: '2026-12-21T09:00:00' }),
  shot({ club_speed_mph: 80, club: 'pw', timestamp: '2026-12-21T10:00:00' }),
  shot({ club_speed_mph: 80, club: 'pw', timestamp: 'stored-9' }),
]);
const orders = (column: ShotColumn, descending: boolean) =>
  sortRows(rows, { column, descending }).map(({ order }) => order);

describe('the order of the shots', () => {
  it('numbers each player’s own shots', () => {
    expect(rows.map(({ number }) => number)).toEqual([1, 2, 1, 3, 4]);
  });

  it('puts missing numbers last both ways, and the newest of equal ones first', () => {
    expect(orders('club_speed', true)).toEqual([0, 4, 3, 2, 1]);
    expect(orders('club_speed', false)).toEqual([2, 4, 3, 0, 1]);
  });

  it('sorts by time without needing one, by name, and by the club’s place in the bag', () => {
    expect(orders('when', true)).toEqual([4, 3, 2, 1, 0]);
    expect(orders('player', false)).toEqual([4, 3, 1, 0, 2]);
    expect(orders('club', false)).toEqual([0, 2, 4, 3, 1]);
  });

  it('keeps a putt’s feet out of the carries', () => {
    const carries = shotRows([shot({ roll_distance_ft: 300 }), shot()]);
    expect(sortRows(carries, { column: 'carry', descending: true }).map(({ order }) => order)).toEqual([1, 0]);
  });

  it('starts numbers from the biggest and names from the top, and turns round on a second press', () => {
    const carry = nextSort(NEWEST_FIRST, 'carry');
    expect(carry).toEqual({ column: 'carry', descending: true });
    expect(nextSort(carry, 'carry')).toEqual({ column: 'carry', descending: false });
    expect(nextSort(carry, 'club')).toEqual({ column: 'club', descending: false });
  });
});

describe('the filters', () => {
  it('combine', () => {
    const wanted = { player: 'morgan', club: 'pw', day: new Date('2026-12-21T12:00:00').toDateString() };
    expect(filterRows(rows, wanted).map(({ order }) => order)).toEqual([3]);
    expect(filterRows(rows, NOTHING)).toHaveLength(5);
  });

  it('count each choice among what the other filters let through', () => {
    expect(filterChoices(rows, { ...NOTHING, player: 'morgan', club: 'pw' }, 'club')).toEqual([
      { id: 'driver', count: 1 },
      { id: 'pw', count: 2 },
      { id: 'putter', count: 1 },
    ]);
    expect(filterChoices(rows, NOTHING, 'player')).toEqual([
      { id: 'morgan', count: 4 },
      { id: 'taylor', count: 1 },
    ]);
  });

  it('list the newest day first and a shot without a time last', () => {
    const days = filterChoices(rows, NOTHING, 'day').map(({ id }) => dayText(id, new Date('2026-12-21T20:00:00')));
    expect(days).toEqual(['Today', 'Sun, Dec 20', 'No date']);
  });
});

describe('a cell', () => {
  it('shows a measured number bare, and direction with its side', () => {
    expect(shotCell('ball_speed', shot(), 'imperial')).toEqual({ text: '104.0', note: null });
    expect(shotCell('launch_h', shot({ launch_angle_horizontal: -3.1 }), 'imperial').text).toBe('3.1 L');
    expect(shotCell('launch_h', shot({ launch_angle_horizontal: 0 }), 'imperial').text).toBe('0.0');
  });

  it('never shows a doubtful number without a word', () => {
    const unsure = shot({ ball_speed_source: 'unsure' });
    expect(shotCell('ball_speed', unsure, 'imperial').note).toBe('not confirmed');
    expect(shotCell('carry', unsure, 'imperial').note).toBe('unsure');
    const guessed = shot({ angle_source: 'estimated' });
    expect(shotCell('launch_v', guessed, 'imperial').note).toBe('not seen');
    expect(shotCell('carry', guessed, 'imperial').note).toBe('estimated');
    expect(shotCell('spin', shot(), 'imperial').note).toBe('estimated');
  });

  it('says why a number is missing, in the recorder’s words when it has any', () => {
    expect(shotCell('ball_speed', shot({ ball_speed_mph: NaN }), 'imperial')).toEqual({
      text: null,
      note: 'Speed not timed',
    });
    const missing = [{ field: 'club_speed' as const, code: 'late', text: 'Radar still reading' }];
    expect(shotCell('club_speed', shot({ club_speed_mph: null, missing }), 'imperial').note).toBe(
      'Radar still reading'
    );
  });

  it('fills six columns whatever was hit, and marks a simulated shot', () => {
    for (const one of [shot(), shot({ roll_distance_ft: 8 }), shot({ mode: 'swing-speed' })]) {
      expect(rowCells(one, 'imperial').reduce((sum, { span }) => sum + span, 0)).toBe(6);
    }
    expect(rowCells(shot({ mode: 'mock' }), 'imperial')[0].note).toBe('simulated');
  });
});
