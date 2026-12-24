import type { Shot } from '../../types/shot';
import { isPuttShot, startLineStatus } from '../../types/shot';
import { selectAttackAngle, selectClubPath } from './clubDelivery';
import { isSimulatedShot } from './usualRange';

/** How far a number can be trusted. Null when the metric's own subtext says it better. */
export type Provenance = 'measured' | 'calculated' | 'estimated' | 'unsure' | 'notAimed' | 'simulated';
export type LooseProvenance = 'estimated' | 'unsure' | 'notAimed';

/** Not measured closely enough to trust: hollow digits, and always named. */
export function isLoose(provenance: Provenance | null): provenance is LooseProvenance {
  return provenance === 'estimated' || provenance === 'unsure' || provenance === 'notAimed';
}

export function speedProvenance(shot: Shot): Provenance {
  if (shot.ball_speed_source === 'unsure' || shot.ball_speed_source === 'estimated') {
    return shot.ball_speed_source;
  }
  return 'measured';
}

/** Worked out from the ball speed: as good as the speed and angle behind it, never "measured". */
export function carryProvenance(shot: Shot): Provenance {
  const speed = speedProvenance(shot);
  if (isPuttShot(shot) || speed !== 'measured') {
    return speed === 'measured' ? 'calculated' : speed;
  }
  return shot.carry_spin_adjusted === null || shot.angle_source === 'estimated' ? 'estimated' : 'calculated';
}

const START_LINE_PROVENANCE = { measured: 'measured', notAimed: 'notAimed', notRead: 'estimated' } as const;

export function metricProvenance(id: string, shot: Shot): Provenance | null {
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
