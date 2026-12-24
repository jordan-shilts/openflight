import type { HistoryRow } from '../../services/shotHistory';
import type { Shot } from '../../types/shot';
import { getDisplayCarryYards, hasMeasuredStartLine, isPuttShot, isSwingSpeedShot, isUnaimed } from '../../types/shot';

/** Spin is left out: this monitor estimates it, so its spread would say nothing about the player. */
export type UsualMetricId = 'carry' | 'ball_speed' | 'club_speed' | 'launch_v' | 'launch_h';

/** Trusted values in yards, mph and degrees; null where the shot has none. */
export type UsualValues = Record<UsualMetricId, number | null>;

export interface UsualRange {
  /** Eight of ten shots fall between low and high. */
  low: number;
  high: number;
  median: number;
}

export type UsualRanges = Partial<Record<UsualMetricId, UsualRange>>;

/** Fewer shots than this say too little to call anything usual. */
export const MIN_USUAL_SHOTS = 5;

const METRIC_IDS: readonly UsualMetricId[] = ['carry', 'ball_speed', 'club_speed', 'launch_v', 'launch_h'];
const UNTRUSTED_SPEED: ReadonlySet<string> = new Set(['unsure', 'estimated']);
/** The history keeps full precision while a live shot is rounded to 0.1 mph. */
const SAME_SPEED_MPH = 0.06;

/** Linear interpolation between the two nearest values. */
export function quantile(values: number[], fraction: number): number {
  const sorted = [...values].sort((a, b) => a - b);
  const position = (sorted.length - 1) * fraction;
  const below = Math.floor(position);
  const above = Math.min(below + 1, sorted.length - 1);
  return sorted[below] + (sorted[above] - sorted[below]) * (position - below);
}

/** Where eight of ten values fall, or null for too few of them. */
export function usualRange(values: number[]): UsualRange | null {
  return values.length >= MIN_USUAL_SHOTS
    ? { low: quantile(values, 0.1), high: quantile(values, 0.9), median: quantile(values, 0.5) }
    : null;
}

/** Made by the Simulate shot button, not hit. */
export function isSimulatedShot(shot: Shot): boolean {
  return shot.mode === 'mock' || [shot.angle_source, shot.launch_angle_vertical_source].map(String).includes('mock');
}

/** What a live shot adds to the usual numbers, or null when none of it can be trusted. */
export function shotValues(shot: Shot): UsualValues | null {
  const notABall = isSimulatedShot(shot) || isPuttShot(shot) || isSwingSpeedShot(shot);
  if (notABall || UNTRUSTED_SPEED.has(shot.ball_speed_source ?? '')) {
    return null;
  }
  const launchRead = shot.angle_source !== 'estimated' && shot.launch_angle_vertical !== null;
  return {
    carry: launchRead ? getDisplayCarryYards(shot) : null,
    ball_speed: shot.ball_speed_mph,
    club_speed: shot.club_speed_mph,
    launch_v: launchRead ? shot.launch_angle_vertical : null,
    launch_h: hasMeasuredStartLine(shot) ? shot.launch_angle_horizontal : null,
  };
}

/** The same for a stored shot. */
export function historyValues(row: HistoryRow): UsualValues | null {
  // A putt is stored with a carry of 0.
  if (
    row.deleted ||
    row.source === 'simulated' ||
    UNTRUSTED_SPEED.has(row.ball_speed_source ?? '') ||
    !row.carry_yards
  ) {
    return null;
  }
  const launchRead = row.launch_source !== 'estimated' && row.launch_v_deg !== null;
  const directionSource = row.launch_angle_horizontal_source ?? row.launch_source;
  const directionRead =
    directionSource !== 'estimated' && !(directionSource === 'camera' && isUnaimed(row.camera_aim_status));
  return {
    carry: launchRead ? row.carry_yards : null,
    ball_speed: row.ball_speed_mph,
    club_speed: row.club_speed_mph,
    launch_v: launchRead ? row.launch_v_deg : null,
    launch_h: directionRead ? row.launch_h_deg : null,
  };
}

/** Stored under this player's id, so a new name keeps the old shots; older shots have only a name. */
export function isPlayersRow(row: HistoryRow, profileId: string | undefined, profileName: string | undefined): boolean {
  if (row.profile_id && profileId) {
    return row.profile_id === profileId;
  }
  return Boolean(profileName) && row.profile_name === profileName;
}

/** Whether a stored shot is one that is also on screen. */
export function isSameShot(row: HistoryRow, shot: Pick<Shot, 'shot_number' | 'ball_speed_mph'>): boolean {
  return (
    row.shot_number != null &&
    row.shot_number === shot.shot_number &&
    row.ball_speed_mph !== null &&
    Math.abs(row.ball_speed_mph - shot.ball_speed_mph) < SAME_SPEED_MPH
  );
}

/**
 * The player's usual numbers with this shot's club, from the stored shots and
 * the earlier ones on screen. The shot itself never counts towards what it is
 * compared with, and one that is both stored and on screen counts once.
 */
export function usualRanges(shot: Shot, earlierShots: Shot[], history: HistoryRow[]): UsualRanges {
  const sameClub = earlierShots.filter((earlier) => earlier.club === shot.club);
  const onScreen = [...sameClub, shot];
  const stored = history.filter(
    (row) =>
      row.club === shot.club &&
      isPlayersRow(row, shot.profile_id, shot.profile_name) &&
      !onScreen.some((shown) => isSameShot(row, shown))
  );
  const values = [...stored.map(historyValues), ...sameClub.map(shotValues)].filter((entry) => entry !== null);

  const ranges: UsualRanges = {};
  for (const id of METRIC_IDS) {
    const known = values.map((entry) => entry[id]).filter((value) => value !== null);
    ranges[id] = usualRange(known) ?? undefined;
  }
  return ranges;
}

/** Where the band and this shot sit along the bar, in percent of its width. */
export function rangeBar(range: UsualRange, value: number): { left: number; width: number; mark: number } {
  const pad = (range.high - range.low) * 0.75 || 1;
  const start = range.low - pad;
  const span = range.high - range.low + pad * 2;
  const at = (position: number) => Math.min(99, Math.max(1, ((position - start) / span) * 100));
  return { left: at(range.low), width: at(range.high) - at(range.low), mark: at(value) };
}
