import type { Shot } from '../../types/shot';
import { hasMeasuredStartLine, hasTrustedSpeed, isPuttShot, isSwingSpeedShot } from '../../types/shot';
import { getHtmlLang, t } from '../../i18n';
import type { UnitSystem } from '../../utils/units';
import { convertHeightFromFeet, getHeightUnit } from '../../utils/units';
import { shotStats, sideText, type ShotStat } from './shotReadout';
import { finishSide } from './shotPool';
import { isSimulatedShot } from './usualRange';
import { whyCareful, whyMissing } from './whyMissing';

export interface ShotDetailRow {
  id: string;
  label: string;
  /** Null when the monitor did not read it. */
  value: string | null;
  /** How the value came about; empty when nothing says. */
  how: string;
  /** Why it is missing or doubtful, in a few words; empty when it is neither. */
  why: string;
}

export function clubCounts(shots: Array<{ club: string }>): Map<string, number> {
  const counts = new Map<string, number>();
  for (const shot of shots) {
    counts.set(shot.club, (counts.get(shot.club) ?? 0) + 1);
  }
  return counts;
}

/** Why this ball has no place in the landing picture; null when it has one. */
export function whyNoFinish(shot: Shot): string | null {
  if (isSimulatedShot(shot)) return t('session.simulated');
  if (isSwingSpeedShot(shot)) return t('shots.swingOnly');
  if (isPuttShot(shot)) return t('shots.putt');
  const why = whyMissing('carry', shot) ?? whyMissing('launch_h', shot);
  return why ?? (finishSide(shot) === null ? t('shot.notRead') : null);
}

/**
 * How far off line it finished. Its direction can be read while its launch was
 * not, so this asks less than the landing picture does.
 */
export function finishYards(shot: Shot): number | null {
  const flew = !isSimulatedShot(shot) && !isSwingSpeedShot(shot) && !isPuttShot(shot);
  return flew && hasTrustedSpeed(shot) && hasMeasuredStartLine(shot) ? finishSide(shot) : null;
}

/** Where the shot finished, or the reason that cannot be said. */
export function finishText(shot: Shot, unitSystem: UnitSystem): string {
  const side = finishYards(shot);
  return side === null ? (whyNoFinish(shot) ?? '') : sideText(side, unitSystem);
}

/** The balls the landing picture leaves out, by reason, the most common first. */
export function leftOutReasons(shots: Shot[]): Array<[reason: string, count: number]> {
  const counts = new Map<string, number>();
  for (const shot of shots) {
    const why = whyNoFinish(shot);
    if (why !== null) counts.set(why, (counts.get(why) ?? 0) + 1);
  }
  return [...counts].sort((a, b) => b[1] - a[1]);
}

/** Null when it was not kept. `storedShot` then makes up a key like "stored-9", which some browsers read as a date. */
export function shotTime(shot: Shot): Date | null {
  const at = new Date(shot.timestamp);
  return shot.timestamp.startsWith('stored-') || Number.isNaN(at.getTime()) ? null : at;
}

/** The time of a ball hit today, the day of an older one; empty when neither was kept. */
export function whenText(shot: Shot, now = new Date()): string {
  const at = shotTime(shot);
  if (at === null) {
    return '';
  }
  const options: Intl.DateTimeFormatOptions =
    at.toDateString() === now.toDateString()
      ? { hour: 'numeric', minute: '2-digit' }
      : { day: 'numeric', month: 'short' };
  return new Intl.DateTimeFormat(getHtmlLang(), options).format(at);
}

/** The time alone, under a heading that names the day. */
export function clockText(shot: Shot): string {
  const at = shotTime(shot);
  return at ? new Intl.DateTimeFormat(getHtmlLang(), { hour: 'numeric', minute: '2-digit' }).format(at) : '';
}

const SWING_IDS: readonly string[] = ['swing_last', 'swing_implement'];

function statSource(stat: ShotStat, shot: Shot): string {
  if (stat.provenance) {
    return t(`shot.${stat.provenance}`);
  }
  if (stat.id === 'spin_axis') {
    return t('shot.calculated');
  }
  return isSwingSpeedShot(shot) ? '' : (stat.note ?? '');
}

type DetailValue = Omit<ShotDetailRow, 'why'>;

/** What the numbers of the flight rest on. */
const FLIGHT_IDS: readonly string[] = ['apex', 'landing', 'hang'];

/** A number nothing on this shot explains was simply not measured. */
function whyOf({ id, value }: DetailValue, shot: Shot): string {
  if (isSimulatedShot(shot)) return value === null ? t('session.simulated') : '';
  if (id === 'finish') {
    return (value === null ? whyNoFinish(shot) : (whyMissing('carry', shot) ?? whyCareful('launch_h', shot))) ?? '';
  }
  const why = whyMissing(FLIGHT_IDS.includes(id) ? 'carry' : id, shot);
  return why ?? (value === null ? t('shot.notRead') : (whyCareful(id, shot) ?? ''));
}

function flightRows(shot: Shot, carrySource: string, unitSystem: UnitSystem): DetailValue[] {
  const { trajectory } = shot;
  const landing = trajectory?.points.at(-1);
  if (!trajectory || !landing) {
    return [];
  }
  const height = convertHeightFromFeet(trajectory.apex_ft, unitSystem).toFixed(0);
  const side = hasMeasuredStartLine(shot) ? sideText(landing[2], unitSystem) : null;
  return [
    { id: 'finish', label: t('session.finished'), value: side, how: carrySource },
    { id: 'apex', label: t('flight.apex'), value: `${height} ${getHeightUnit(unitSystem)}`, how: carrySource },
    {
      id: 'landing',
      label: t('flight.landingAngle'),
      value: `${trajectory.landing_angle_deg.toFixed(1)}°`,
      how: carrySource,
    },
    { id: 'hang', label: t('flight.hangTime'), value: `${trajectory.flight_time_s.toFixed(1)} s`, how: carrySource },
  ];
}

/** Every value of one shot with how it was obtained. */
export function shotDetail(shot: Shot, unitSystem: UnitSystem): ShotDetailRow[] {
  const simulated = isSimulatedShot(shot) ? t('session.simulated') : null;
  const stats = [...shotStats(shot, unitSystem).values()].filter(
    (stat) => !isSwingSpeedShot(shot) || SWING_IDS.includes(stat.id)
  );
  const rows = stats.map((stat): DetailValue => {
    // "2.6° right" and "14.0°" carry their unit without a space.
    const gap = stat.unit === '' || stat.unit.startsWith('°') ? '' : ' ';
    return {
      id: stat.id,
      label: stat.label,
      value: stat.value === null ? null : `${stat.value}${gap}${stat.unit}`,
      how: statSource(stat, shot),
    };
  });
  const carrySource = rows.find((row) => row.id === 'carry')?.how ?? '';
  return [...rows, ...flightRows(shot, carrySource, unitSystem)].map((row) => ({
    ...row,
    how: row.value === null ? '' : (simulated ?? row.how),
    why: whyOf(row, shot),
  }));
}
