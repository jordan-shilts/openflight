import type { Shot } from '../../types/shot';
import { filterShotsByProfile } from '../../types/shot';
import { getClubLabel } from '../../data/clubs';
import { t } from '../../i18n';
import type { DrillStatus } from '../../stores/useDrillStore';
import { usePracticeStore } from '../../stores/usePracticeStore';
import { useProfileStore } from '../../stores/useProfileStore';
import { useShotHistoryStore } from '../../stores/useShotHistoryStore';
import { useShotStore } from '../../stores/useShotStore';
import { useUnitPreferenceStore } from '../../stores/useUnitPreferenceStore';
import { createArmed } from '../../utils/armed';
import { formatDistance, getDistanceUnit } from '../../utils/units';
import { againText, runDrill, whenFinal } from './practiceDrill';
import { readLanding, type BallProblem } from './practiceShot';
import { ballResult, depthOff, distanceText, problemText, sideOff } from './practiceText';
import { fullSwingPool } from './shotPool';
import {
  drawTarget,
  GAME_BALLS,
  gameRecord,
  keepGame,
  scoreBall,
  suggestClub,
  totalPoints,
  type TargetBall,
  type TargetGame,
  type TargetRange,
} from './targetGame';

/** The flag stays this long after a ball, so the result can be read against it. */
export const RESULT_MS = 5000;

interface TargetDrillOptions {
  profileId: string;
  range: TargetRange;
  /** A game cut off by a reload, to go on with. */
  resume?: TargetGame | null;
  /** Finished, or stopped early after this many balls with nothing saved. */
  onEnd: (stoppedAfter: number | null) => void;
  random?: () => number;
}

type Verdict = 'reading' | BallProblem | TargetBall;

const units = () => useUnitPreferenceStore.getState().unitSystem;

/** The player's trusted shots, for the club that usually goes this far. */
function pool(profileId: string) {
  const name = useProfileStore.getState().profiles.find((profile) => profile.id === profileId)?.name ?? '';
  return fullSwingPool(
    { id: profileId, name },
    filterShotsByProfile(useShotStore.getState().shots, profileId),
    useShotHistoryStore.getState().rows,
    usePracticeStore.getState().records
  ).pool;
}

/** Ten balls, a new flag for each. Saved only when all ten are hit. */
export function startTargetDrill({
  profileId,
  range,
  resume = null,
  onEnd,
  random = Math.random,
}: TargetDrillOptions): void {
  let game: TargetGame = resume ?? { range, target: drawTarget(range, [], units(), random), balls: [] };
  keepGame(profileId, resume);
  let suggestion = suggestClub(pool(profileId), game.target);
  /** The ball just scored, while its flag is still out. */
  let result: TargetBall | null = null;
  /** Why the latest ball has to be hit again. */
  let problem: BallProblem | null = null;
  let resultTimer: ReturnType<typeof setTimeout> | undefined;
  const stopping = createArmed(() => drill.refresh());
  const verdicts = new Map<string, Verdict>();
  const isFinished = () => game.balls.length >= GAME_BALLS;

  const nextFlag = () => {
    result = null;
    const used = game.balls.map((ball) => ball.target_yards);
    game = { ...game, target: drawTarget(game.range, used, units(), random) };
    keepGame(profileId, game);
    suggestion = suggestClub(pool(profileId), game.target);
    drill.refresh();
  };

  const judge = (shot: Shot, target: number): void => {
    if (isFinished()) {
      verdicts.delete(shot.timestamp);
      return;
    }
    const landing = readLanding(shot);
    if (typeof landing === 'string') {
      verdicts.set(shot.timestamp, landing);
      problem = landing;
      // The result still on screen was the ball before this one.
      if (result) {
        clearTimeout(resultTimer);
        nextFlag();
      }
      return;
    }
    problem = null;
    const ball = scoreBall(target, landing, shot);
    verdicts.set(shot.timestamp, ball);
    game = { ...game, balls: [...game.balls, ball] };
    result = ball;
    clearTimeout(resultTimer);
    if (isFinished()) {
      void usePracticeStore.getState().add(profileId, 'target_game', gameRecord(game));
      keepGame(profileId, null);
    } else {
      keepGame(profileId, game);
      resultTimer = setTimeout(nextFlag, RESULT_MS);
    }
  };

  const sentence = (shot: Shot): string | null => {
    const verdict = verdicts.get(shot.timestamp);
    if (verdict === undefined) return null;
    if (verdict === 'reading') return t('practice.reading');
    if (typeof verdict === 'string') return problemText(verdict);
    const text = ballResult(verdict, units());
    // The flag on the range is already the next one.
    return verdict.target_yards === game.target
      ? text
      : `${text} ${t('targets.flagWas', { distance: distanceText(verdict.target_yards, units()) })}`;
  };

  const describe = (waitingFor: string | null): DrillStatus => {
    const count = game.balls.length;
    const score = t('targets.points', { points: totalPoints(game.balls) });
    if (stopping.isArmed()) {
      return {
        caption: t('targets.stopWarning'),
        headline: t('targets.stopQuestion'),
        // The safe answer takes the place of Stop, under the finger.
        action: t('targets.keepPlaying'),
        confirm: { label: t('targets.stopConfirm'), onPress: () => stopping.press(end) },
        settling: stopping.isSettling(),
      };
    }
    if (isFinished()) {
      return { caption: t('targets.finished'), headline: score, large: true, action: t('targets.summary') };
    }
    if (waitingFor !== null) {
      return {
        caption: t('practice.waiting', { name: waitingFor }),
        headline: t('practice.ballOf', { ball: count + 1, total: GAME_BALLS }),
        action: t('practice.stop'),
      };
    }
    if (result) {
      const points = t('targets.points', { points: result.points });
      return {
        caption: `${points}, ${sideOff(result, units())}. ${t('practice.ballOf', { ball: count, total: GAME_BALLS })}`,
        ...depthOff(result, units()),
        large: true,
        action: t('practice.stop'),
      };
    }
    const progress = [
      t('practice.ballOf', { ball: count + 1, total: GAME_BALLS }),
      count > 0 ? score : null,
      suggestion
        ? t('targets.suggestion', {
            club: getClubLabel(suggestion.club),
            distance: distanceText(suggestion.carry, units()),
          })
        : null,
    ];
    return {
      caption: againText(problem, count + 1) ?? progress.filter((part) => part !== null).join(', '),
      number: formatDistance(game.target, units(), 0),
      headline: t('targets.flag', { unit: getDistanceUnit(units()) }),
      large: true,
      // A shot still being read belongs to this ball, so it does not step back yet.
      waiting: useShotStore.getState().shotProcessingShotTimestamp === null,
      action: t('practice.stop'),
    };
  };

  const end = () => {
    clearTimeout(resultTimer);
    stopping.cancel();
    drill.stop();
    keepGame(profileId, null);
    onEnd(isFinished() ? null : game.balls.length);
  };

  const drill = runDrill(profileId, (waitingFor) => ({
    kind: 'targets',
    finished: isFinished(),
    // Another player's shots do not aim at this flag.
    targetYards: waitingFor === null ? game.target : undefined,
    describe: () => describe(waitingFor),
    sentence,
    onShot: (shot) => {
      if (isFinished()) return;
      verdicts.set(shot.timestamp, 'reading');
      // The flag that was out when the ball was hit, however long the sensors take.
      const target = game.target;
      whenFinal(shot.timestamp, (final) => {
        if (!drill.isRunning()) return;
        stopping.cancel();
        judge(final, target);
        drill.refresh();
      });
    },
    onAction: () => {
      if (stopping.isArmed()) {
        stopping.keep();
      } else if (isFinished() || game.balls.length === 0) {
        end();
      } else {
        stopping.press(end);
      }
    },
  }));
}
