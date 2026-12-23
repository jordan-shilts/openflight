import type { Shot } from '../../types/shot';
import { filterShotsByProfile } from '../../types/shot';
import { getClubLabel } from '../../data/clubs';
import { t } from '../../i18n';
import { usePracticeStore } from '../../stores/usePracticeStore';
import { useProfileStore } from '../../stores/useProfileStore';
import { useShotHistoryStore } from '../../stores/useShotHistoryStore';
import { useShotStore } from '../../stores/useShotStore';
import { useUnitPreferenceStore } from '../../stores/useUnitPreferenceStore';
import { runDrill, whenFinal } from './practiceDrill';
import { readLanding, type BallProblem } from './practiceShot';
import { ballResult, distanceText, problemText } from './practiceText';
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
/** How long Stop waits for the second press. */
const ASK_MS = 6000;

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
  let asking = false;
  let resultTimer: ReturnType<typeof setTimeout> | undefined;
  let askTimer: ReturnType<typeof setTimeout> | undefined;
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
      return;
    }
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

  const describe = (waitingFor: string | null) => {
    const count = game.balls.length;
    const score = t('targets.points', { points: totalPoints(game.balls) });
    if (asking) {
      return {
        caption: t('targets.stopWarning'),
        headline: t('targets.stopQuestion'),
        action: t('targets.stopConfirm'),
      };
    }
    if (isFinished()) {
      return { caption: t('targets.finished'), headline: score, action: t('targets.summary') };
    }
    if (waitingFor !== null) {
      return {
        caption: t('practice.waiting', { name: waitingFor }),
        headline: t('practice.ballOf', { ball: count + 1, total: GAME_BALLS }),
        action: t('practice.stop'),
      };
    }
    if (result) {
      return {
        caption: `${t('practice.ballOf', { ball: count, total: GAME_BALLS })}, ${t('targets.inAll', { points: totalPoints(game.balls) })}`,
        headline: t('targets.points', { points: result.points }),
        action: t('practice.stop'),
      };
    }
    const caption = [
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
      caption: caption.filter((part) => part !== null).join(', '),
      headline: t('targets.flag', {
        distance: distanceText(game.target, units()),
      }),
      action: t('practice.stop'),
    };
  };

  const end = () => {
    clearTimeout(resultTimer);
    clearTimeout(askTimer);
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
        asking = false;
        judge(final, target);
        drill.refresh();
      });
    },
    onAction: () => {
      if (asking || isFinished() || game.balls.length === 0) {
        end();
        return;
      }
      asking = true;
      clearTimeout(askTimer);
      askTimer = setTimeout(() => {
        asking = false;
        drill.refresh();
      }, ASK_MS);
      drill.refresh();
    },
  }));
}
