import { AVERAGE_BALL_SPEEDS } from '../../data/clubs';
import type { HistoryRow } from '../../services/shotHistory';
import type { Shot } from '../../types/shot';
import {
  getDisplayCarryYards,
  hasMeasuredLaunch,
  hasMeasuredStartLine,
  isPuttShot,
  isSwingSpeedShot,
  isUnaimed,
} from '../../types/shot';

/** Spin is left out: this monitor estimates it, so its spread would say nothing about the player. */
export type UsualMetricId = 'carry' | 'ball_speed' | 'club_speed' | 'launch_v' | 'launch_h';

/** Trusted values in yards, mph and degrees; null where the shot has none. */
export type UsualValues = Record<UsualMetricId, number | null>;

export interface UsualRange {
  /** Eight of ten shots fall between low and high. */
  low: number;
  high: number;
  median: number;
  average: number;
}

export type UsualRanges = Partial<Record<UsualMetricId, UsualRange>>;

/** Fewer shots than this say too little to call anything usual. */
export const MIN_USUAL_SHOTS = 5;

const METRIC_IDS: readonly UsualMetricId[] = ['carry', 'ball_speed', 'club_speed', 'launch_v', 'launch_h'];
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
    ? {
        low: quantile(values, 0.1),
        high: quantile(values, 0.9),
        median: quantile(values, 0.5),
        average: values.reduce((sum, value) => sum + value, 0) / values.length,
      }
    : null;
}

/** Slower than this share of an average full swing is a chip or a pitch. */
const FULL_SWING_SHARE = 2 / 3;

/** Whether the club was swung for distance; a club without an average is always taken to be. */
export function isFullSwing(club: string | null, ballSpeedMph: number | null): boolean {
  return ballSpeedMph !== null && ballSpeedMph >= (AVERAGE_BALL_SPEEDS[club ?? ''] ?? 0) * FULL_SWING_SHARE;
}

/** Why a shot says nothing about how far the player hits a club. */
export type ShotProblem = 'deleted' | 'simulated' | 'unsure' | 'estimated' | 'putt';

function speedProblem(source: string | null | undefined): ShotProblem | null {
  return source === 'unsure' || source === 'estimated' ? source : null;
}

/** Made by the Simulate shot button, not hit. */
export function isSimulatedShot(shot: Shot): boolean {
  return shot.mode === 'mock' || [shot.angle_source, shot.launch_angle_vertical_source].map(String).includes('mock');
}

export function shotProblem(shot: Shot): ShotProblem | null {
  if (isSimulatedShot(shot)) {
    return 'simulated';
  }
  return isPuttShot(shot) ? 'putt' : speedProblem(shot.ball_speed_source);
}

/** The same for a stored shot. */
export function historyProblem(row: HistoryRow): ShotProblem | null {
  if (row.deleted) {
    return 'deleted';
  }
  if (row.source === 'simulated') {
    return 'simulated';
  }
  // A putt is stored with a carry of 0.
  return speedProblem(row.ball_speed_source) ?? (row.carry_yards === 0 ? 'putt' : null);
}

/** What a live shot adds to the usual numbers, or null when none of it can be trusted. */
export function shotValues(shot: Shot): UsualValues | null {
  if (shotProblem(shot) || isSwingSpeedShot(shot)) {
    return null;
  }
  const launchRead = hasMeasuredLaunch(shot);
  return {
    carry: launchRead && Number.isFinite(getDisplayCarryYards(shot)) ? getDisplayCarryYards(shot) : null,
    ball_speed: shot.ball_speed_mph,
    club_speed: shot.club_speed_mph,
    launch_v: launchRead ? shot.launch_angle_vertical : null,
    launch_h: hasMeasuredStartLine(shot) ? shot.launch_angle_horizontal : null,
  };
}

/** The same for a stored shot. */
export function historyValues(row: HistoryRow): UsualValues | null {
  if (historyProblem(row) || row.carry_yards === null) {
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

/** Far enough apart that no clock or time zone mix-up explains it. */
const OTHER_DAY_MS = 36 * 60 * 60 * 1000;

function onOtherDays(first: unknown, second: unknown): boolean {
  // NaN when either time is missing, which is not "far apart".
  return Math.abs(Date.parse(String(first)) - Date.parse(String(second))) > OTHER_DAY_MS;
}

/**
 * Whether a stored shot is one that is also on screen. Shot numbers start over
 * each session, so a match from another day is a different ball.
 */
export function isSameShot(
  row: Pick<HistoryRow, 'shot_number' | 'ball_speed_mph' | 'shot_at'>,
  shot: Pick<Shot, 'shot_number' | 'ball_speed_mph'> & { timestamp?: unknown }
): boolean {
  return (
    row.shot_number != null &&
    row.shot_number === shot.shot_number &&
    row.ball_speed_mph !== null &&
    Math.abs(row.ball_speed_mph - shot.ball_speed_mph) < SAME_SPEED_MPH &&
    !onOtherDays(row.shot_at, shot.timestamp)
  );
}

/**
 * The player's usual numbers with this shot's club, from the stored shots and
 * the earlier ones on screen. The shot itself never counts towards what it is
 * compared with, and one that is both stored and on screen counts once. Only
 * full swings are compared, as in the Bag; a chip is not a short full swing.
 */
export function usualRanges(shot: Shot, earlierShots: Shot[], history: HistoryRow[]): UsualRanges {
  if (!isFullSwing(shot.club, shot.ball_speed_mph)) {
    return {};
  }
  const sameClub = earlierShots.filter((earlier) => earlier.club === shot.club);
  const onScreen = [...sameClub, shot];
  const stored = history.filter(
    (row) =>
      row.club === shot.club &&
      isPlayersRow(row, shot.profile_id, shot.profile_name) &&
      !onScreen.some((shown) => isSameShot(row, shown))
  );
  const values = [...stored.map(historyValues), ...sameClub.map(shotValues)]
    .filter((entry) => entry !== null)
    .filter((entry) => isFullSwing(shot.club, entry.ball_speed));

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

/** The same with the average always in the middle, so that sliders under each other line up; no dot without a value. */
export function averageBar(
  range: UsualRange,
  value: number | null
): { left: number; width: number; mark: number | null } {
  const { low, high, average } = range;
  const span = Math.max(average - low, high - average) * 4 || 1;
  const at = (position: number) => Math.min(96, Math.max(4, 50 + ((position - average) / span) * 100));
  return { left: at(low), width: at(high) - at(low), mark: value === null ? null : at(value) };
}
