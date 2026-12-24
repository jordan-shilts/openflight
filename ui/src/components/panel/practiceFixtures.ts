import type { PracticeKind, PracticeRecord } from '../../services/practiceRecords';
import type { Shot } from '../../types/shot';

/** A camera-read wedge that carried 60 yards and finished 5 right. For tests. */
export function makeShot(overrides: Partial<Shot> = {}): Shot {
  return {
    mode: 'rolling-buffer',
    shot_number: 1,
    ball_speed_mph: 60,
    ball_speed_source: 'ops243',
    club_speed_mph: null,
    smash_factor: null,
    estimated_carry_yards: 60,
    carry_range: [55, 65],
    club: 'sw',
    profile_id: 'morgan',
    profile_name: 'Morgan',
    timestamp: 't1',
    peak_magnitude: null,
    launch_angle_vertical: 30,
    launch_angle_horizontal: 3,
    launch_angle_confidence: 0.9,
    angle_source: 'camera',
    club_angle_deg: null,
    club_path_deg: null,
    spin_axis_deg: null,
    spin_rpm: null,
    spin_confidence: null,
    spin_quality: null,
    spin_source: null,
    carry_spin_adjusted: 60,
    trajectory: {
      points: [
        [0, 0, 0, 0],
        [60, 0, 5, 3],
      ],
      carry_yards: 60,
      apex_ft: 40,
      landing_angle_deg: 45,
      flight_time_s: 3,
    },
    ...overrides,
  };
}

/** The same shot landing somewhere else. */
export function landed(timestamp: string, carry: number, side: number, overrides: Partial<Shot> = {}): Shot {
  const shot = makeShot({ timestamp, carry_spin_adjusted: carry, ...overrides });
  return {
    ...shot,
    trajectory: {
      ...shot.trajectory!,
      points: [
        [0, 0, 0, 0],
        [carry, 0, side, 3],
      ],
      carry_yards: carry,
    },
  };
}

let nextId = 0;
export function makeRecord(
  kind: PracticeKind,
  data: Record<string, unknown>,
  id = `record-${nextId++}`
): PracticeRecord {
  return { id, profile_id: 'morgan', kind, data };
}

export const wedgeBall = (club: string, swing: string, carry: number, id?: string, shot_timestamp = `shot-${id}`) =>
  makeRecord('wedge_ball', { club, swing, carry_yards: carry, shot_timestamp }, id);
