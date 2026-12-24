export interface DebugReading {
  speed: number;
  direction: 'inbound' | 'outbound' | 'unknown';
  magnitude: number | null;
  timestamp: string;
}

export type SimState = 'connected' | 'connecting' | 'reconnecting' | 'disabled' | 'stopped' | 'error';

export interface SimStatus {
  target: string;
  state: SimState;
  host?: string;
  port?: number;
  message?: string;
  attempt?: number;
  next_retry_in_s?: number;
  /** The simulator's own name when it reports one, e.g. "Open-Birdie" on the GSPro protocol. */
  peer?: string;
  /** Where that simulator runs ("Mac", "Pi"): what it said, else the label from sim.json. */
  place?: string;
  /** It has refused long enough to count as off: a game that isn't running, not a fault. */
  away?: boolean;
  /** A stand-in (the launch monitor's own game): fed only while no other simulator is connected. */
  fallback?: boolean;
}

export interface SimShotInfo {
  target: string;
  shot_number: number;
  fields: string[];
  values: Record<string, number | null>;
  provenance: Record<string, 'measured' | 'estimated'>;
}

/** The server's `sim_problem`: a shot a simulator did not (surely) get. */
export interface SimProblem {
  target: string;
  shot_number: number;
  club: string;
  ball_speed_mph: number;
  /**
   * `waiting` for a connection; `replaced` by a newer shot, `expired` before one
   * came, `stopped` with OpenFlight or `refused` by the game, so never played;
   * `unconfirmed`: it was sent, but the game never said it got it.
   */
  problem: 'waiting' | 'replaced' | 'expired' | 'stopped' | 'refused' | 'unconfirmed';
}

export interface SwingSpeedEvent {
  peak_speed_mph: number;
  timestamp: string;
  duration_ms: number;
  reading_count: number;
  trigger_speed_mph: number;
  peak_magnitude: number | null;
  profile_id?: string;
  profile_name?: string;
  unit: string;
  mode: 'swing-speed';
}

export interface RadarConfig {
  min_speed: number;
  max_speed: number;
  min_magnitude: number;
  transmit_power: number;
}

export interface DebugShotLog {
  type: 'shot';
  timestamp: string;
  radar: {
    ball_speed_mph: number;
    club_speed_mph: number | null;
    smash_factor: number | null;
    peak_magnitude: number;
  };
  camera: {
    launch_angle_vertical: number;
    launch_angle_horizontal: number;
    launch_angle_confidence: number;
    positions_tracked: number;
    launch_detected: boolean;
  } | null;
  club: string;
}
