import type { HistoryRow } from '../../services/shotHistory';
import type { Profile } from '../../types/profile';
import type { Shot } from '../../types/shot';
import { storedSide } from './shotPool';
import { historyValues, isPlayersRow, isSameShot, isSimulatedShot } from './usualRange';

/** A stored shot as the screens know shots. What was not kept stays empty, never guessed. */
export function storedShot(row: HistoryRow, profiles: Profile[]): Shot {
  const owner = profiles.find((profile) => isPlayersRow(row, profile.id, profile.name));
  const values = historyValues(row);
  const roll = row.roll_distance_ft == null ? null : Number(row.roll_distance_ft);
  const carry = row.carry_yards;
  return {
    stored: true,
    timestamp: row.shot_at ?? `stored-${row.id ?? `${row.shot_number}-${row.ball_speed_mph}`}`,
    shot_number: row.shot_number,
    club: row.club ?? 'unknown',
    profile_id: owner?.id ?? row.profile_id ?? '',
    profile_name: owner?.name ?? row.profile_name ?? '',
    ball_speed_mph: row.ball_speed_mph ?? NaN,
    ball_speed_source: (row.ball_speed_source ?? null) as Shot['ball_speed_source'],
    club_speed_mph: row.club_speed_mph,
    smash_factor: row.smash_factor ?? null,
    estimated_carry_yards: carry ?? NaN,
    carry_spin_adjusted: carry,
    carry_range: [carry ?? NaN, carry ?? NaN],
    launch_angle_vertical: row.launch_v_deg,
    launch_angle_horizontal: row.launch_h_deg,
    launch_angle_horizontal_source: row.launch_angle_horizontal_source ?? null,
    launch_angle_confidence: null,
    angle_source: row.launch_source as Shot['angle_source'],
    camera_launch: { aim_status: row.camera_aim_status ?? null },
    club_angle_deg: row.attack_angle_deg ?? null,
    club_path_deg: row.club_path_deg ?? null,
    spin_axis_deg: row.spin_axis_deg ?? null,
    spin_rpm: row.spin_rpm ?? null,
    spin_confidence: null,
    spin_quality: null,
    // This monitor works spin out from the club; it does not measure it.
    spin_source: row.spin_rpm == null ? null : 'calculated',
    status_reason: row.status_reason ?? null,
    missing: row.missing ?? null,
    peak_magnitude: null,
    // Stored with a carry of 0 before the roll was kept.
    roll_distance_ft: roll ?? (carry === 0 ? 0 : null),
    finish_side_yards: values && storedSide(row, values),
  };
}

/**
 * Every shot anyone hit, oldest first, each once: the one list behind every
 * screen that shows or counts shots. A shot on screen stands for its stored
 * copy. Deleted shots are out, and so are ones from the Simulate button,
 * unless nobody has hit a real shot yet (trying the screens without a monitor).
 */
export function allShots(sessionShots: Shot[], history: HistoryRow[], profiles: Profile[]): Shot[] {
  const stored = history
    .filter((row) => !row.deleted && row.source !== 'simulated' && !sessionShots.some((shot) => isSameShot(row, shot)))
    .map((row) => storedShot(row, profiles));
  const real = sessionShots.filter((shot) => !isSimulatedShot(shot));
  return stored.length + real.length === 0 ? sessionShots : [...stored, ...real];
}

/** On screen now, or stored earlier the same day. */
export function hitToday(shots: Shot[], now: Date = new Date()): Shot[] {
  const today = now.toDateString();
  return shots.filter((shot) => !shot.stored || new Date(shot.timestamp).toDateString() === today);
}
