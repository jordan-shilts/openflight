import { getClubLabel } from '../../data/clubs';
import { t, type MessageKey } from '../../i18n';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, getDistanceUnit } from '../../utils/units';
import type { BallProblem } from './practiceShot';
import type { TargetBall } from './targetGame';
import type { Square, Swing } from './wedgeChart';

export const SWING_LABELS: Record<Swing, MessageKey> = {
  half: 'wedge.half',
  three_quarter: 'wedge.threeQuarter',
  full: 'wedge.full',
};

const PROBLEM_TEXT: Record<BallProblem, MessageKey> = {
  unsure: 'practice.unsure',
  simulated: 'practice.simulated',
  no_flight: 'practice.noFlight',
  not_read: 'practice.notRead',
};

/** Why this ball did not count, as a sentence. */
export const problemText = (problem: BallProblem) => t(PROBLEM_TEXT[problem]);

/** "62 yds". */
export function distanceText(yards: number, unitSystem: UnitSystem): string {
  return `${formatDistance(yards, unitSystem, 0)} ${getDistanceUnit(unitSystem)}`;
}

/** "56° half". */
export const squareName = (square: Square) => `${getClubLabel(square.club)} ${t(SWING_LABELS[square.swing])}`;

/** How far past or short of the flag: "8" and "long", or only "Right distance". */
export function depthOff(ball: TargetBall, unitSystem: UnitSystem): { number?: string; headline: string } {
  const off = ball.carry_yards - ball.target_yards;
  const number = formatDistance(Math.abs(off), unitSystem, 0);
  return number === '0'
    ? { headline: t('targets.rightDistance') }
    : { number, headline: t(off > 0 ? 'targets.longWord' : 'targets.shortWord') };
}

/** "5 right", "on line", or that the direction was not read. */
export function sideOff(ball: TargetBall, unitSystem: UnitSystem): string {
  if (ball.side_yards === null) {
    return t('targets.noDirection');
  }
  const distance = formatDistance(Math.abs(ball.side_yards), unitSystem, 0);
  return distance === '0'
    ? t('targets.onLine')
    : t(ball.side_yards > 0 ? 'targets.right' : 'targets.left', { distance });
}

/** "8 long and 5 right. 74 points." */
export function ballResult(ball: TargetBall, unitSystem: UnitSystem): string {
  const shown = (yards: number) => formatDistance(Math.abs(yards), unitSystem, 0);
  const off = ball.carry_yards - ball.target_yards;
  const depth =
    shown(off) === '0'
      ? t('targets.rightDistance')
      : t(off > 0 ? 'targets.long' : 'targets.short', { distance: shown(off) });
  const points = t('targets.points', { points: ball.points });
  if (ball.side_yards === null) {
    return `${depth}. ${points}. ${t('targets.distanceOnly')}`;
  }
  return `${t('targets.miss', { depth, side: sideOff(ball, unitSystem) })} ${points}.`;
}
