import { describe, expect, it } from 'vitest';
import type { Shot } from '../../types/shot';
import { whyDoubtful, whyMissing } from './whyMissing';

const measured = {
  club: '7-iron',
  ball_speed_mph: 110,
  ball_speed_source: 'ops243',
  club_speed_mph: 82,
  launch_angle_vertical: 17,
  launch_angle_horizontal: 1,
  launch_angle_horizontal_source: 'camera',
  angle_source: 'camera',
  spin_source: 'measured',
} as unknown as Shot;
const shot = (changes: Partial<Shot>) => ({ ...measured, ...changes });

describe('whyMissing', () => {
  it('says nothing about a number that was measured', () => {
    for (const id of ['ball_speed', 'club_speed', 'smash', 'launch_v', 'launch_h', 'carry', 'spin']) {
      expect(whyMissing(id, measured)).toBeNull();
    }
    expect(whyDoubtful(measured)).toBeNull();
  });

  it.each([
    ['club_speed', { club_speed_mph: null }, 'Club not seen'],
    ['smash', { club_speed_mph: null }, 'Club not seen'],
    ['ball_speed', { ball_speed_source: 'unsure' }, 'Speed not confirmed'],
    ['carry', { ball_speed_source: 'unsure' }, 'Speed not confirmed'],
    ['ball_speed', { ball_speed_source: 'estimated' }, 'Speed not timed'],
    ['launch_v', { angle_source: 'estimated' }, 'Launch not seen'],
    ['carry', { angle_source: 'estimated' }, 'Launch not seen'],
    ['launch_h', { launch_angle_horizontal: null }, 'Direction not seen'],
    ['launch_h', { camera_launch: { aim_status: 'moved' } }, 'Camera not aimed'],
    ['spin', { spin_source: null }, 'Spin not measured'],
  ] as Array<[string, Partial<Shot>, string]>)('explains %s from an older shot: %j', (id, changes, words) => {
    expect(whyMissing(id, shot(changes))).toBe(words);
  });

  it("uses the recorder's own reason first", () => {
    const told = shot({
      club_speed_mph: null,
      status_reason: 'The radar heard two speeds.',
      missing: [{ field: 'club_speed', code: 'readout', text: 'Radar still reading' }],
    });
    expect(whyMissing('club_speed', told)).toBe('Radar still reading');
    expect(whyDoubtful(told)).toBe('The radar heard two speeds.');
  });

  it('names the most serious cause of a doubtful shot', () => {
    expect(whyDoubtful(shot({ club_speed_mph: null }))).toBe('Club not seen');
    expect(whyDoubtful(shot({ club_speed_mph: null, angle_source: 'estimated' }))).toBe('Launch not seen');
    expect(whyDoubtful(shot({ ball_speed_source: 'unsure', angle_source: 'estimated' }))).toBe('Speed not confirmed');
  });

  it('does not ask a putt for a launch, or explain a simulated shot', () => {
    expect(whyDoubtful(shot({ roll_distance_ft: 12, launch_angle_vertical: null, club_speed_mph: null }))).toBeNull();
    expect(whyMissing('club_speed', shot({ mode: 'mock', club_speed_mph: null }))).toBeNull();
  });
});
