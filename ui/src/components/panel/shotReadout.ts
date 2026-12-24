import type { Shot } from '../../types/shot';
import { getDisplayCarryYards, isPuttShot, startLineStatus } from '../../types/shot';
import { t } from '../../i18n';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, formatRollDistance, getDistanceUnit, getRollDistanceUnit } from '../../utils/units';
import { buildLiveMetrics, NO_VALUE } from './liveMetrics';
import { carryProvenance, metricProvenance, type Provenance } from './provenance';
import { whyDoubtful } from './whyMissing';
import type { UsualMetricId, UsualRanges } from './usualRange';

export { isLoose, type Provenance } from './provenance';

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

/** Every number this shot can show, keyed by metric id, in the words the Shot screen uses. */
export function shotStats(shot: Shot, unitSystem: UnitSystem): Map<string, ShotStat> {
  const metrics = buildLiveMetrics(shot, unitSystem, NO_SWING_STATS, { fullGrid: true });
  return new Map(
    metrics.map((metric) => {
      const stat: ShotStat = {
        id: metric.id,
        label: metric.label,
        // A stored shot can lack its speed or carry, which formats as "NaN".
        value: metric.value === NO_VALUE || metric.value === 'NaN' ? null : metric.value,
        unit: metric.unit ?? '',
        provenance: metricProvenance(metric.id, shot),
        note: metric.subtext ?? null,
      };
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

/** A reason of a few words, set beside whole sentences. */
function asSentence(words: string | null): string | null {
  return words && !/[.!?]$/.test(words) ? `${words}.` : words;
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

/** The same for a list: "12 R", "3 L" or "0". */
export function sideShort(yards: number, unitSystem: UnitSystem): string {
  const distance = formatDistance(Math.abs(yards), unitSystem, 0);
  return Number(distance) === 0 ? '0' : `${distance} ${t(yards > 0 ? 'flight.rightShort' : 'flight.leftShort')}`;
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

/** Which side it finished, for the full screen number; null when it had no flight worth telling. */
export function finishSentence(shot: Shot, unitSystem: UnitSystem): string | null {
  return shot.ball_speed_source === 'unsure' || isPuttShot(shot) ? null : directionSentence(shot, unitSystem);
}

/** What only a sentence can say: why an unsure hit is kept back, and how a putt rolled. */
export function specialSentence(shot: Shot, unitSystem: UnitSystem): string | null {
  if (shot.ball_speed_source === 'unsure') {
    return [asSentence(whyDoubtful(shot)), t('shot.unsureDetail')].filter(Boolean).join(' ');
  }
  if (isPuttShot(shot)) {
    return t('flight.puttDetail', {
      distance: formatRollDistance(shot.roll_distance_ft, unitSystem),
      unit: getRollDistanceUnit(unitSystem),
    });
  }
  return null;
}

/** One plain line about the shot: against the usual carry, then where it finished. */
export function shotSentence(shot: Shot, ranges: UsualRanges, unitSystem: UnitSystem): string {
  const special = specialSentence(shot, unitSystem);
  if (special !== null) {
    return special;
  }
  return [carrySentence(shot, ranges, unitSystem), directionSentence(shot, unitSystem)]
    .filter((sentence) => sentence !== null)
    .join(' ');
}
