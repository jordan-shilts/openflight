import { t } from '../../i18n';
import { en, type MessageKey } from '../../i18n/en';
import type { ReasonField, Shot } from '../../types/shot';
import { hasMeasuredLaunch, isPuttShot, isSwingSpeedShot, startLineStatus } from '../../types/shot';
import { selectAttackAngle, selectClubPath, type DeliveryAngle } from './clubDelivery';
import { isSimulatedShot } from './usualRange';

/** The recorder's name for a number, by the id the screens use. */
const FIELDS: Record<string, ReasonField> = {
  ball_speed: 'ball_speed',
  club_speed: 'club_speed',
  launch_v: 'launch',
  launch_h: 'direction',
  carry: 'carry',
};

function speedReason(shot: Shot): MessageKey | null {
  if (shot.ball_speed_source === 'unsure') return 'why.speedUnsure';
  if (shot.ball_speed_source === 'estimated' || !Number.isFinite(shot.ball_speed_mph)) return 'why.speedNotTimed';
  return null;
}

/** A monitor that tried and could not says so; one with nothing to read the club never will. */
function clubAngleReason({ value, source }: DeliveryAngle): MessageKey | null {
  if (value !== null) return null;
  return source === 'experimental' ? 'why.clubUnclear' : 'why.notFitted';
}

/** Worked out from what the shot kept: older shots carry no reason of their own. */
function fallbackReason(id: string, shot: Shot): MessageKey | null {
  switch (id) {
    case 'ball_speed':
      return speedReason(shot);
    case 'club_speed':
      return shot.club_speed_mph === null ? 'why.clubNotSeen' : null;
    case 'smash':
      return speedReason(shot) ?? (shot.club_speed_mph === null ? 'why.clubNotSeen' : null);
    case 'launch_v':
      if (isPuttShot(shot)) return 'why.notForPutt';
      return hasMeasuredLaunch(shot) ? null : 'why.launchNotSeen';
    case 'launch_h': {
      const status = startLineStatus(shot);
      if (status === 'measured') return null;
      return status === 'notAimed' ? 'why.notAimed' : 'why.directionNotSeen';
    }
    case 'carry':
      return speedReason(shot) ?? (hasMeasuredLaunch(shot) || isPuttShot(shot) ? null : 'why.launchNotSeen');
    case 'spin':
      if (isPuttShot(shot)) return 'why.notForPutt';
      return shot.spin_source === 'measured' ? null : 'why.spinNotMeasured';
    case 'spin_axis':
      if (isPuttShot(shot)) return 'why.notForPutt';
      return shot.spin_axis_deg === null ? 'why.spinNotMeasured' : null;
    case 'club_path':
      return clubAngleReason(selectClubPath(shot));
    case 'club_aoa':
      return clubAngleReason(selectAttackAngle(shot));
    default:
      return null;
  }
}

/** The recorder's words in this screen's language; its own text for a code this version doesn't know. */
export function recorderWords(kind: 'reason' | 'reasonDetail', code: string | null | undefined, text: string): string {
  const key = `${kind}.${code}`;
  return key in en ? t(key as MessageKey) : text;
}

/**
 * Why a number is missing or doubtful, in a few words; null when it was measured.
 * The recorder's own reason comes first, else one worked out from the shot.
 */
export function whyMissing(id: string, shot: Shot): string | null {
  if (isSimulatedShot(shot) || isSwingSpeedShot(shot)) return null;
  const entry = shot.missing?.find(({ field }) => field === FIELDS[id]);
  if (entry) return recorderWords('reason', entry.code, entry.text);
  const key = fallbackReason(id, shot);
  return key === null ? null : t(key);
}

/** Why a number that was measured is still to be read with care, in a few words. */
export function whyCareful(id: string, shot: Shot): string | null {
  const entry = shot.doubtful?.find(({ field }) => field === FIELDS[id]);
  return entry ? recorderWords('reason', entry.code, entry.text) : null;
}

/** The one reason worth a line beside the whole shot, the most serious first; null when all was read. */
export function whyDoubtful(shot: Shot): string | null {
  if (shot.status_reason) return recorderWords('reasonDetail', shot.status_reason_code, shot.status_reason);
  for (const id of ['ball_speed', 'launch_v', 'launch_h', 'club_speed']) {
    if (isPuttShot(shot) && id !== 'ball_speed') return null;
    const why = whyMissing(id, shot);
    if (why !== null) return why;
  }
  return null;
}
