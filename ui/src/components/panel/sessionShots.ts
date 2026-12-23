import type { Shot } from '../../types/shot';
import { hasMeasuredStartLine, isPuttShot, isSwingSpeedShot } from '../../types/shot';
import { t } from '../../i18n';
import type { UnitSystem } from '../../utils/units';
import { convertHeightFromFeet, getHeightUnit } from '../../utils/units';
import { shotStats, sideText, type ShotStat } from './shotReadout';
import { isSimulatedShot } from './usualRange';

export interface ShotDetailRow {
  id: string;
  label: string;
  /** Null when the monitor did not read it. */
  value: string | null;
  /** How the value came about; empty when nothing says. */
  how: string;
}

export function clubCounts(shots: Shot[]): Map<string, number> {
  const counts = new Map<string, number>();
  for (const shot of shots) {
    counts.set(shot.club, (counts.get(shot.club) ?? 0) + 1);
  }
  return counts;
}

/** The most hit club; the first one hit wins a tie. */
export function mostHitClub(shots: Shot[]): string | null {
  return [...clubCounts(shots)].reduce<[string | null, number]>(
    (best, club) => (club[1] > best[1] ? club : best),
    [null, 0]
  )[0];
}

/** Where the shot finished, or the reason that cannot be said. */
export function finishText(shot: Shot, unitSystem: UnitSystem): string {
  if (shot.ball_speed_source === 'unsure') {
    return t('shot.unsureTitle');
  }
  if (isSimulatedShot(shot)) {
    return t('session.simulated');
  }
  if (isSwingSpeedShot(shot) || isPuttShot(shot)) {
    return '';
  }
  const landing = shot.trajectory?.points.at(-1);
  return landing && hasMeasuredStartLine(shot) ? sideText(landing[2], unitSystem) : t('shot.notRead');
}

const SWING_IDS: readonly string[] = ['swing_last', 'swing_implement'];

function statSource(stat: ShotStat, shot: Shot): string {
  if (stat.provenance) {
    return t(`shot.${stat.provenance}`);
  }
  switch (stat.id) {
    case 'spin_axis':
      return t('shot.calculated');
    case 'club_path':
    case 'club_aoa':
      // No remark means a sensor read it.
      return stat.note ?? t('shot.measured');
    default:
      return isSwingSpeedShot(shot) ? '' : (stat.note ?? '');
  }
}

function flightRows(shot: Shot, carrySource: string, unitSystem: UnitSystem): ShotDetailRow[] {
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
  const rows = stats.map((stat): ShotDetailRow => {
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
  }));
}
