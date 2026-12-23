import type { Shot } from '../../types/shot';
import { getDisplayCarryYards, isPuttShot, startLineStatus } from '../../types/shot';
import { t } from '../../i18n';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, formatRollDistance, getDistanceUnit, getRollDistanceUnit } from '../../utils/units';
import { selectAttackAngle, selectClubPath } from './clubDelivery';
import { buildLiveMetrics, NO_VALUE } from './liveMetrics';
import { isSimulatedShot, type UsualMetricId, type UsualRanges } from './usualRange';

/** How far a number can be trusted. Null when the metric's own subtext says it better. */
export type Provenance = 'measured' | 'calculated' | 'estimated' | 'unsure' | 'notAimed' | 'simulated';

/** Not measured closely enough to trust: hollow digits, and always named. */
export function isLoose(provenance: Provenance | null): provenance is 'estimated' | 'unsure' | 'notAimed' {
  return provenance === 'estimated' || provenance === 'unsure' || provenance === 'notAimed';
}

export interface ShotStat {
  id: string;
  label: string;
  /** Null when the monitor did not read it. */
  value: string | null;
  unit: string;
  provenance: Provenance | null;
  /** The metric's own remark, e.g. "Fade" or where a club angle came from. */
  note: string | null;
}

/** The numbers beside the big one, in this order; the big one steps out of the row. */
export const SHOT_STAT_IDS: readonly string[] = ['carry', 'ball_speed', 'club_speed', 'launch_v', 'launch_h', 'spin'];
const DEFAULT_HERO_ID = 'carry';
/** Within this many yards (or metres) of the median, a carry is the usual one. */
const USUAL_CARRY_SLACK = 2;
const NO_SWING_STATS = { count: 0, last_speed_mph: 0, best_speed_mph: 0, avg_speed_mph: 0 };

function speedProvenance(shot: Shot): Provenance {
  if (shot.ball_speed_source === 'unsure' || shot.ball_speed_source === 'estimated') {
    return shot.ball_speed_source;
  }
  return 'measured';
}

/** Worked out from the ball speed: as good as the speed and angle behind it, never "measured". */
function carryProvenance(shot: Shot): Provenance {
  const speed = speedProvenance(shot);
  if (isPuttShot(shot) || speed !== 'measured') {
    return speed === 'measured' ? 'calculated' : speed;
  }
  return shot.carry_spin_adjusted === null || shot.angle_source === 'estimated' ? 'estimated' : 'calculated';
}

const START_LINE_PROVENANCE = { measured: 'measured', notAimed: 'notAimed', notRead: 'estimated' } as const;

function provenance(id: string, shot: Shot): Provenance | null {
  if (isSimulatedShot(shot)) {
    return 'simulated';
  }
  switch (id) {
    case 'ball_speed':
      return speedProvenance(shot);
    case 'carry':
      return carryProvenance(shot);
    case 'smash':
      return speedProvenance(shot) === 'measured' ? 'calculated' : speedProvenance(shot);
    case 'club_speed':
      return 'measured';
    case 'launch_v':
      return shot.angle_source === 'estimated' ? 'estimated' : 'measured';
    case 'launch_h':
      return START_LINE_PROVENANCE[startLineStatus(shot)];
    case 'spin':
      return shot.spin_source === 'measured' ? 'measured' : 'estimated';
    case 'club_path':
      return selectClubPath(shot).source === 'measured' ? 'measured' : 'estimated';
    case 'club_aoa':
      return selectAttackAngle(shot).source === 'measured' ? 'measured' : 'estimated';
    default:
      return null;
  }
}

/** Every number this shot can show, keyed by metric id, in the words the Shot screen uses. */
export function shotStats(shot: Shot, unitSystem: UnitSystem): Map<string, ShotStat> {
  const metrics = buildLiveMetrics(shot, unitSystem, NO_SWING_STATS, { fullGrid: true });
  return new Map(
    metrics.map((metric) => {
      const stat: ShotStat = {
        id: metric.id,
        label: metric.label,
        value: metric.value === NO_VALUE ? null : metric.value,
        unit: metric.unit ?? '',
        provenance: provenance(metric.id, shot),
        note: metric.subtext ?? null,
      };
      if (metric.id === 'launch_v') {
        stat.label = t('shot.launch');
      }
      if (metric.id === 'launch_h') {
        stat.label = t('shot.direction');
        const angle = shot.launch_angle_horizontal;
        if (angle !== null) {
          // "2.6° right" instead of "+2.6°"; dead straight has no side.
          stat.value = Math.abs(angle).toFixed(1);
          stat.unit = Number(stat.value) === 0 ? '°' : t(angle > 0 ? 'shot.degreesRight' : 'shot.degreesLeft');
        }
      }
      return [metric.id, stat];
    })
  );
}

/** The player's pinned metric when this screen has it, else carry. */
export function heroStatId(stats: Map<string, ShotStat>, pinnedId: string | null): string {
  return pinnedId !== null && stats.has(pinnedId) ? pinnedId : DEFAULT_HERO_ID;
}

/** The shot's own value on the scale its usual range is kept in. */
export function usualValue(id: UsualMetricId, shot: Shot): number | null {
  switch (id) {
    case 'carry':
      return isPuttShot(shot) ? null : getDisplayCarryYards(shot);
    case 'ball_speed':
      return shot.ball_speed_mph;
    case 'club_speed':
      return shot.club_speed_mph;
    case 'launch_v':
      return shot.launch_angle_vertical;
    case 'launch_h':
      return shot.launch_angle_horizontal;
  }
}

function carrySentence(shot: Shot, ranges: UsualRanges, unitSystem: UnitSystem): string | null {
  if (!ranges.carry || carryProvenance(shot) !== 'calculated') {
    return null;
  }
  // From the rounded numbers, so it always agrees with the ones on screen.
  const shown = (yards: number) => Number(formatDistance(yards, unitSystem, 0));
  const difference = shown(getDisplayCarryYards(shot)) - shown(ranges.carry.median);
  if (Math.abs(difference) <= USUAL_CARRY_SLACK) {
    return t('shot.onUsual');
  }
  return t(difference > 0 ? 'shot.longerThanUsual' : 'shot.shorterThanUsual', {
    distance: Math.abs(difference),
    unit: getDistanceUnit(unitSystem),
  });
}

/** How far from the target line, e.g. "12 yds right". */
export function sideText(yards: number, unitSystem: UnitSystem): string {
  const distance = formatDistance(Math.abs(yards), unitSystem, 0);
  if (Number(distance) === 0) {
    return t('flight.onLine');
  }
  return t(yards > 0 ? 'flight.offlineRight' : 'flight.offlineLeft', { distance, unit: getDistanceUnit(unitSystem) });
}

function directionSentence(shot: Shot, unitSystem: UnitSystem): string | null {
  const startLine = startLineStatus(shot);
  if (startLine !== 'measured') {
    return t(startLine === 'notAimed' ? 'shot.directionNotAimed' : 'shot.directionNotRead');
  }
  const landing = shot.trajectory?.points.at(-1);
  if (!landing) {
    return null;
  }
  const distance = formatDistance(Math.abs(landing[2]), unitSystem, 0);
  if (Number(distance) === 0) {
    return t('shot.finishedOnLine');
  }
  return t(landing[2] > 0 ? 'shot.finishedRight' : 'shot.finishedLeft', {
    distance,
    unit: getDistanceUnit(unitSystem),
  });
}

/** One plain line about the shot: against the usual carry, then where it finished. */
export function shotSentence(shot: Shot, ranges: UsualRanges, unitSystem: UnitSystem): string {
  if (shot.ball_speed_source === 'unsure') {
    return t('shot.unsureDetail');
  }
  if (isPuttShot(shot)) {
    return t('flight.puttDetail', {
      distance: formatRollDistance(shot.roll_distance_ft, unitSystem),
      unit: getRollDistanceUnit(unitSystem),
    });
  }
  return [carrySentence(shot, ranges, unitSystem), directionSentence(shot, unitSystem)]
    .filter((sentence) => sentence !== null)
    .join(' ');
}
