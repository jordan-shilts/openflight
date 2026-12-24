import { afterEach, describe, expect, it } from 'vitest';
import { LOCALES, setActiveLocale } from '../../i18n';
import type { Shot } from '../../types/shot';
import { spokenShot } from './spokenShot';

const landing = (side: number) =>
  ({
    points: [
      [0, 0, 0, 0],
      [152, 0, side, 5],
    ],
  }) as Shot['trajectory'];
const shot = (changes: Partial<Shot> = {}) =>
  ({
    club: '7-iron',
    ball_speed_mph: 112,
    ball_speed_source: 'ops243',
    launch_angle_vertical: 17,
    launch_angle_horizontal: -1.5,
    launch_angle_horizontal_source: 'camera',
    angle_source: 'camera',
    estimated_carry_yards: 150,
    carry_spin_adjusted: 152,
    trajectory: landing(-4),
    ...changes,
  }) as Shot;

afterEach(() => setActiveLocale('en'));

describe('the spoken shot', () => {
  it.each([
    ['the carry and the side', {}, '152, 4 left'],
    ['the other side', { trajectory: landing(6.2) }, '152, 6 right'],
    ['a straight one', { trajectory: landing(0.3) }, '152, straight'],
    ['an estimate as one', { angle_source: 'estimated' as const }, 'about 152, 4 left'],
    ['no side that was not read', { launch_angle_horizontal: null, trajectory: landing(0) }, '152'],
    ['no number for an unsure hit', { ball_speed_source: 'unsure' as const }, 'Not sure about that one'],
    ['a putt by its roll', { club: 'putter', roll_distance_ft: 12 }, 'Putt, 12 ft'],
    [
      'an estimated putt as one',
      { club: 'putter', roll_distance_ft: 12, ball_speed_source: 'estimated' as const },
      'Putt, about 12 ft',
    ],
    [
      'a swing without a ball by its club speed',
      { mode: 'swing-speed' as const, club_speed_mph: 98.4, estimated_carry_yards: 0, carry_spin_adjusted: 0 },
      '98 mph',
    ],
  ])('says %s', (_what, changes, words) => {
    expect(spokenShot(shot(changes), 'imperial')).toBe(words);
  });

  it('follows the units and the language', () => {
    expect(spokenShot(shot(), 'metric')).toBe('139, 4 left');
    for (const { id } of LOCALES.filter((locale) => locale.id !== 'en')) {
      setActiveLocale(id);
      expect(spokenShot(shot(), 'imperial')).not.toContain('left');
    }
  });
});
