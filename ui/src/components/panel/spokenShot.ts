import { t } from '../../i18n';
import type { Shot } from '../../types/shot';
import { getDisplayCarryYards, isPuttShot, startLineStatus } from '../../types/shot';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, formatRollDistance, getRollDistanceUnit } from '../../utils/units';
import { carryProvenance, isLoose } from './provenance';

/** The shot in as few words as will do, e.g. "152, 4 left". An estimate is always "about". */
export function spokenShot(shot: Shot, unitSystem: UnitSystem): string {
  if (shot.ball_speed_source === 'unsure') {
    return t('speech.unsure');
  }
  if (isPuttShot(shot)) {
    return t('speech.putt', {
      distance: formatRollDistance(shot.roll_distance_ft, unitSystem),
      unit: getRollDistanceUnit(unitSystem),
    });
  }
  const distance = formatDistance(getDisplayCarryYards(shot), unitSystem, 0);
  const carry = isLoose(carryProvenance(shot)) ? t('speech.about', { distance }) : distance;
  const landing = startLineStatus(shot) === 'measured' ? shot.trajectory?.points.at(-1) : undefined;
  if (!landing) {
    return carry;
  }
  const side = formatDistance(Math.abs(landing[2]), unitSystem, 0);
  if (Number(side) === 0) {
    return `${carry}, ${t('speech.straight')}`;
  }
  return `${carry}, ${t(landing[2] > 0 ? 'speech.right' : 'speech.left', { distance: side })}`;
}
