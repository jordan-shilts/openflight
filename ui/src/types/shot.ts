export type SpinQuality = 'high' | 'medium' | 'low' | 'experimental' | 'withheld';

export interface CameraReplay {
  id: string;
  frame_count: number;
  trigger_frame: number;
  playback_fps: number;
  duration_seconds: number;
  display_mirror_horizontal: boolean;
}

export type TrajectoryPoint = [distanceYd: number, heightFt: number, lateralYd: number, timeS: number];

/** The simulated flight behind `carry_spin_adjusted`; absent when carry came from an estimate. */
export interface ShotTrajectory {
  points: TrajectoryPoint[];
  carry_yards: number;
  apex_ft: number;
  landing_angle_deg: number;
  flight_time_s: number;
}

export interface Shot {
  /** `radar-only`: measured by the camera-triggered TI radar, before the OPS243 is fitted. */
  mode?: 'rolling-buffer' | 'mock' | 'swing-speed' | 'radar-only';
  shot_number?: number | null;
  ball_speed_mph: number;
  /** What gave the ball speed on a recorder-posted swing; `camera`: a slow strike no radar
   * read, timed by the camera; `estimated`: a strike nothing timed. */
  ball_speed_source?: 'radar' | 'ops243' | 'camera' | 'estimated' | 'unsure' | null;
  club_speed_mph: number | null;
  smash_factor: number | null;
  estimated_carry_yards: number;
  carry_range: [number, number];
  club: string;
  profile_id?: string;
  profile_name?: string;
  timestamp: string;
  impact_timestamp?: number | null;
  peak_magnitude: number | null;
  // Launch angle data (from K-LD7 radar (deprecated), camera, or estimation)
  launch_angle_vertical: number | null;
  launch_angle_horizontal: number | null;
  launch_angle_confidence: number | null;
  launch_angle_vertical_confidence?: number | null;
  launch_angle_horizontal_confidence?: number | null;
  launch_angle_vertical_source?: string | null;
  launch_angle_horizontal_source?: string | null;
  angle_source: 'radar' | 'camera' | 'estimated' | null;
  club_angle_deg: number | null;
  club_path_deg: number | null;
  experimental_attack_angle_deg?: number | null;
  experimental_attack_angle_status?: string | null;
  experimental_club_path_deg?: number | null;
  experimental_club_path_status?: string | null;
  experimental_fused_attack_angle_deg?: number | null;
  experimental_fused_club_path_deg?: number | null;
  experimental_fused_status?: string | null;
  experimental_fused_attack_angle_confidence?: 'high' | 'medium' | 'low' | 'withheld' | null;
  experimental_fused_club_path_confidence?: 'high' | 'medium' | 'low' | 'withheld' | null;
  experimental_camera_trace_deg?: number | null;
  experimental_aoa_offset_source?: string | null;
  iwr6843_horizontal_deg?: number | null;
  iwr6843_horizontal_confidence?: number | null;
  experimental_camera_horizontal_deg?: number | null;
  experimental_camera_horizontal_confidence?: number | null;
  experimental_camera_horizontal_status?: string | null;
  experimental_camera_iwr_delta_deg?: number | null;
  spin_axis_deg: number | null;
  /**
   * D-plane club delivery from the server, each present only when its inputs
   * were measured and trusted. The Club tab derives its own display values
   * (clubDelivery.ts); these are what drove ball flight and went to a simulator.
   */
  face_angle_deg?: number | null;
  face_to_path_deg?: number | null;
  dynamic_loft_deg?: number | null;
  spin_loft_deg?: number | null;
  delivery_club_path_source?: 'measured' | 'camera' | null;
  delivery_attack_angle_source?: 'measured' | 'camera' | 'typical' | null;
  // Rolling buffer mode spin data
  spin_rpm: number | null;
  spin_confidence: number | null;
  spin_quality: SpinQuality | null;
  spin_source: 'measured' | 'calculated' | null;
  spin_method?: string | null;
  spin_multipath_fade_hz?: number | null;
  carry_spin_adjusted: number | null;
  /** Putt roll on a flat green, in feet. A putt has no flight, and carry is 0. */
  roll_distance_ft?: number | null;
  trajectory?: ShotTrajectory | null;
  swing_speed_duration_ms?: number;
  swing_speed_reading_count?: number;
  swing_speed_trigger_mph?: number;
  training_implement?: string;
  training_implement_label?: string;
  camera_replay?: CameraReplay | null;
  /**
   * The recorder's camera reading of this swing; `aim_status` "moved"/"unset": sideways not aimed.
   * `aim_confidence` "held": the sideways was measured against a line carried on (scene hidden,
   * a ball line taken again blind, a chip's own ball): show it as doubtful. `aim_source` says
   * what measured the line, `method` which search found the ball (e.g. "recovery_faded").
   */
  camera_launch?: {
    aim_status?: string | null;
    aim_confidence?: 'high' | 'held' | 'none' | null;
    aim_source?: string | null;
    method?: string | null;
  } | null;
  /** From an earlier session, or before a restart; it kept fewer details than a shot on screen. */
  stored?: boolean;
  /** Where a stored shot finished, right of the target line; its flight was not kept. */
  finish_side_yards?: number | null;
  /** Why the shot is unsure or its ball speed estimated, in a sentence; null when measured. */
  status_reason?: string | null;
  /** Its code (`reasonDetail.<code>` translates the sentence). */
  status_reason_code?: string | null;
  /** Each value left out or estimated: `launch` covers both angles when both are out,
   * `direction` the sideways alone. */
  missing?: ShotReason[] | null;
  /** Each value shown that should be read with care. */
  doubtful?: ShotReason[] | null;
}

/** What a reason can name (openflight.measure_reasons.FIELDS). */
export type ReasonField = 'ball_speed' | 'club_speed' | 'launch' | 'direction' | 'carry';

/** A value and why: `text` is a few words for under the number (`reason.<code>` translates
 * it). */
export interface ShotReason {
  field: ReasonField;
  code: string;
  text: string;
}

export interface SessionStats {
  shot_count: number;
  /** Null when no shot had a speed that can be trusted. */
  avg_ball_speed: number | null;
  max_ball_speed: number | null;
  min_ball_speed: number | null;
  std_dev?: number;
  avg_club_speed: number | null;
  avg_smash_factor: number | null;
  /** Null when no shot had a carry that can be trusted. */
  avg_carry_est: number | null;
  /** Computed in the UI only; null when no putts are included. */
  avg_roll_ft?: number | null;
  // Rolling buffer mode spin stats
  avg_spin_rpm?: number | null;
  spin_detection_rate?: number;
  mode?: 'rolling-buffer';
}

export interface SessionState {
  stats: SessionStats;
  shots: Shot[];
  club?: string;
  /** The simulator named that club; older servers do not say. */
  club_from_sim?: boolean;
}

export interface TriggerDiagnostic {
  timestamp: string;
  trigger_type: string;
  accepted: boolean;
  reason: string;
  response_bytes: number;
  total_readings: number;
  outbound_readings: number;
  inbound_readings: number;
  peak_outbound_mph: number;
  peak_inbound_mph: number;
  all_outbound_speeds: number[];
  all_inbound_speeds: number[];
  peak_outbound_magnitude: number;
  peak_inbound_magnitude: number;
  latency_ms: number | null;
  // Present when accepted (shot created):
  ball_speed_mph?: number | null;
  club_speed_mph?: number | null;
  spin_rpm?: number | null;
  carry_yards?: number | null;
  iwr6843?: IWR6843Diagnostic;
}

export type IWR6843DiagnosticState = 'accepted' | 'rejected' | 'error';

export interface IWR6843Diagnostic {
  state: IWR6843DiagnosticState;
  reason: string;
  angle_deg?: number;
}

export interface TriggerDiagnosticUpdate {
  timestamp: string;
  iwr6843: IWR6843Diagnostic;
}

export interface TriggerStatus {
  mode: 'rolling-buffer' | 'mock' | 'swing-speed';
  trigger_type: string | null;
  radar_connected: boolean;
  radar_port: string | null;
  triggers_total: number;
  triggers_accepted: number;
  triggers_rejected: number;
}

export interface SwingSpeedStats {
  count: number;
  last_speed_mph: number;
  best_speed_mph: number;
  avg_speed_mph: number;
}

export interface SwingSpeedStatsFilter {
  profileId?: string | null;
  trainingImplement?: string | null;
  club?: string | null;
}

export function isSwingSpeedShot(shot: Shot | null): boolean {
  return shot?.mode === 'swing-speed' || shot?.club === 'Swing Speed';
}

/** Measured by the camera-triggered TI radar alone: no club data, no measured spin. */
export function isRadarOnlyShot(shot: Shot | null): boolean {
  return shot?.mode === 'radar-only';
}

export function getDisplayCarryYards(shot: Shot): number {
  return shot.carry_spin_adjusted ?? shot.estimated_carry_yards;
}

export function isPuttShot(shot: Shot): shot is Shot & { roll_distance_ft: number } {
  return shot.roll_distance_ft != null;
}

/** The camera had no target line to measure a direction against. */
export function isUnaimed(aimStatus: string | null | undefined): boolean {
  return aimStatus === 'unset' || aimStatus === 'moved';
}

/**
 * How far the ball's start direction can be trusted. Its own source decides:
 * `angle_source` speaks for the height, which can be estimated while the
 * camera read the direction.
 */
export function startLineStatus(shot: Shot): 'measured' | 'notAimed' | 'notRead' {
  const source = shot.launch_angle_horizontal_source ?? shot.angle_source;
  // Without an angle the camera was the one asked, unless another sensor answered.
  if (isUnaimed(shot.camera_launch?.aim_status) && (source === 'camera' || shot.launch_angle_horizontal === null)) {
    return 'notAimed';
  }
  return shot.launch_angle_horizontal !== null && source !== 'estimated' ? 'measured' : 'notRead';
}

/** Whether the ball's start direction was read, rather than assumed dead straight. */
export function hasMeasuredStartLine(shot: Shot): boolean {
  return startLineStatus(shot) === 'measured';
}

/** The radars were not sure of this ball's speed, so neither it nor what follows from it is averaged. */
export function hasTrustedSpeed(shot: Shot): boolean {
  return shot.ball_speed_source !== 'unsure' && shot.ball_speed_source !== 'estimated';
}

/** The launch was read, rather than guessed from the club. */
export function hasMeasuredLaunch(shot: Shot): boolean {
  return shot.angle_source !== 'estimated' && shot.launch_angle_vertical != null;
}

/** Carries behind carry stats: trusted ones only. A putt rolls, so its 0 carry is left out. */
export function statsCarryYards(shots: Shot[]): number[] {
  return shots
    .filter((shot) => !isPuttShot(shot) && hasTrustedSpeed(shot) && shot.angle_source !== 'estimated')
    .map(getDisplayCarryYards)
    .filter(Number.isFinite);
}

export function getSwingSpeedMph(shot: Shot): number {
  return shot.club_speed_mph ?? shot.ball_speed_mph;
}

export function filterShotsByProfile(shots: Shot[], profileId: string): Shot[] {
  if (!profileId) return [];
  return shots.filter((shot) => shot.profile_id === profileId);
}

export function countShotsByProfile(shots: Shot[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const shot of shots) {
    const id = shot.profile_id;
    if (!id) continue;
    counts[id] = (counts[id] ?? 0) + 1;
  }
  return counts;
}

export function excludeShotsByProfile(shots: Shot[], profileId: string): Shot[] {
  if (!profileId) return shots;
  return shots.filter((shot) => shot.profile_id !== profileId);
}

function normalizeToken(value: string | null | undefined): string {
  return (value?.trim() || '').toLowerCase();
}

export function filterSwingSpeedShots(shots: Shot[], filter: SwingSpeedStatsFilter = {}): Shot[] {
  const scoped = filter.profileId ? filterShotsByProfile(shots, filter.profileId) : shots;
  const trainingImplement = normalizeToken(filter.trainingImplement);
  const club = normalizeToken(filter.club);

  return scoped.filter((shot) => {
    if (!isSwingSpeedShot(shot)) {
      return false;
    }

    if (trainingImplement) {
      const shotImplement = normalizeToken(shot.training_implement);
      const shotImplementLabel = normalizeToken(shot.training_implement_label);
      const shotClub = normalizeToken(shot.club);

      return (
        shotImplement === trainingImplement ||
        shotImplementLabel === trainingImplement ||
        shotClub === trainingImplement
      );
    }

    if (club && normalizeToken(shot.club) !== club) {
      return false;
    }

    return true;
  });
}

export function computeSwingSpeedStats(shots: Shot[], filter: SwingSpeedStatsFilter = {}): SwingSpeedStats {
  const swingSpeeds = filterSwingSpeedShots(shots, filter).map(getSwingSpeedMph);

  if (swingSpeeds.length === 0) {
    return {
      count: 0,
      last_speed_mph: 0,
      best_speed_mph: 0,
      avg_speed_mph: 0,
    };
  }

  const total = swingSpeeds.reduce((sum, speed) => sum + speed, 0);

  return {
    count: swingSpeeds.length,
    last_speed_mph: swingSpeeds[swingSpeeds.length - 1],
    best_speed_mph: Math.max(...swingSpeeds),
    avg_speed_mph: total / swingSpeeds.length,
  };
}

/**
 * Stats over an array of shots: every one is counted, and only trusted numbers are averaged.
 */
export function computeStats(shots: Shot[]): SessionStats {
  if (shots.length === 0) {
    return {
      shot_count: 0,
      avg_ball_speed: null,
      max_ball_speed: null,
      min_ball_speed: null,
      avg_club_speed: null,
      avg_smash_factor: null,
      avg_carry_est: null,
      avg_roll_ft: null,
    };
  }

  const trusted = shots.filter(hasTrustedSpeed);
  const ballSpeeds = trusted.map((s) => s.ball_speed_mph).filter(Number.isFinite);
  const clubSpeeds = shots.map((s) => s.club_speed_mph).filter((v): v is number => v !== null);
  const smashFactors = trusted.map((s) => s.smash_factor).filter((v): v is number => v !== null);
  const carries = statsCarryYards(shots);
  const rolls = shots.filter(isPuttShot).map((s) => s.roll_distance_ft);

  const mean = (arr: number[]) => arr.reduce((a, b) => a + b, 0) / arr.length;
  const stdDev = (arr: number[]) => {
    if (arr.length < 2) return 0;
    const m = mean(arr);
    return Math.sqrt(arr.reduce((sum, x) => sum + (x - m) ** 2, 0) / (arr.length - 1));
  };

  return {
    shot_count: shots.length,
    avg_ball_speed: ballSpeeds.length > 0 ? mean(ballSpeeds) : null,
    max_ball_speed: ballSpeeds.length > 0 ? Math.max(...ballSpeeds) : null,
    min_ball_speed: ballSpeeds.length > 0 ? Math.min(...ballSpeeds) : null,
    std_dev: stdDev(ballSpeeds),
    avg_club_speed: clubSpeeds.length > 0 ? mean(clubSpeeds) : null,
    avg_smash_factor: smashFactors.length > 0 ? mean(smashFactors) : null,
    avg_carry_est: carries.length > 0 ? mean(carries) : null,
    avg_roll_ft: rolls.length > 0 ? mean(rolls) : null,
  };
}

/**
 * Get unique clubs from shots array.
 */
export function getUniqueClubs(shots: Shot[]): string[] {
  const clubs = new Set(shots.map((s) => s.club));
  return Array.from(clubs);
}
