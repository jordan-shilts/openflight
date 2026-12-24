import type { Shot } from '../types/shot';
import { getServerOrigin } from '../utils/serverOrigin';

/** One stored shot from `GET /api/history`; only the fields the kiosk reads. */
export interface HistoryRow {
  id?: string;
  shot_number: number | null;
  shot_at?: string | null;
  club: string | null;
  profile_name: string | null;
  profile_id?: string | null;
  ball_speed_mph: number | null;
  club_speed_mph: number | null;
  launch_v_deg: number | null;
  launch_h_deg: number | null;
  smash_factor?: number | null;
  spin_rpm?: number | null;
  spin_axis_deg?: number | null;
  club_path_deg?: number | null;
  attack_angle_deg?: number | null;
  /** Feet; only a putt rolls. */
  roll_distance_ft?: number | string | null;
  carry_yards: number | null;
  /** `simulated` is the kiosk's test button. */
  source: string | null;
  launch_source: string | null;
  ball_speed_source?: string | null;
  launch_angle_horizontal_source?: string | null;
  camera_aim_status?: string | null;
  status_reason?: string | null;
  missing?: Shot['missing'];
  /** Deleted on the monitor. The stored copy stays, but no longer counts. */
  deleted?: boolean;
}

/** Every stored shot, oldest first, or null when the server cannot say. Never throws. */
export async function fetchShotHistory(fetcher: typeof fetch = fetch): Promise<HistoryRow[] | null> {
  try {
    const response = await fetcher(`${getServerOrigin()}/api/history`, { cache: 'no-store' });
    if (!response.ok) {
      return null;
    }
    const body = (await response.json()) as { shots?: unknown };
    return Array.isArray(body.shots) ? (body.shots as HistoryRow[]) : null;
  } catch {
    return null;
  }
}
