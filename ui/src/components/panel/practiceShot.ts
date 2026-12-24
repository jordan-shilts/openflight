import type { Shot } from '../../types/shot';
import { isPuttShot, isSwingSpeedShot } from '../../types/shot';
import { shownSide } from './shotPool';
import { shotValues } from './usualRange';

/** Why a ball does not count in practice. */
export type BallProblem = 'unsure' | 'simulated' | 'no_flight' | 'not_read';

export interface Landing {
  carry: number;
  /** Yards right of the target line; null when the direction was not read. */
  side: number | null;
}

/**
 * Where a ball came down, or why that cannot be trusted. Trust is decided by
 * `shotValues`, the same as for the usual ranges; this only finds the words.
 */
export function readLanding(shot: Shot): Landing | BallProblem {
  const values = shotValues(shot);
  if (values?.carry != null) {
    return { carry: values.carry, side: shownSide(shot, values) };
  }
  if (shot.ball_speed_source === 'unsure') return 'unsure';
  if (isPuttShot(shot) || isSwingSpeedShot(shot)) return 'no_flight';
  return shot.mode === 'mock' ? 'simulated' : 'not_read';
}
