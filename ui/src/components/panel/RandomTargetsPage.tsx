import { useMemo, useState } from 'react';
import type { PracticeRecord } from '../../services/practiceRecords';
import { getClubLabel } from '../../data/clubs';
import { useI18n } from '../../i18n/useI18n';
import { usePracticePageStore } from '../../stores/usePracticePageStore';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, getDistanceUnit } from '../../utils/units';
import { PracticeNotes } from './PracticeNotes';
import type { PracticePageProps } from './practicePages';
import { distanceText } from './practiceText';
import { Stepper } from './Stepper';
import { startTargetDrill } from './targetDrill';
import {
  clubCarries,
  GAME_BALLS,
  keepRange,
  MIN_SPREAD,
  readGame,
  readRange,
  roundTarget,
  savedGames,
  TARGET_LIMITS,
  TARGET_STEP,
  toYards,
  type GameSummary,
  type TargetGame,
  type TargetRange,
} from './targetGame';

interface RandomTargetsProps {
  records: PracticeRecord[];
  unitSystem: UnitSystem;
  range: TargetRange;
  onChangeRange: (range: TargetRange) => void;
  blocked: string | null;
  onStart: () => void;
  /** The next ball of a game cut off by a reload. */
  resumeAt?: number | null;
  onResume?: () => void;
  /** Shortest and longest usual carry of the player's clubs, once known. */
  reach?: { low: number; high: number } | null;
  /** Balls hit in a game just stopped early. */
  stoppedAfter?: number | null;
  waiting?: number;
  refused?: number;
  loadFailed?: boolean;
}

function LastGame({ games, unitSystem }: { games: GameSummary[]; unitSystem: UnitSystem }) {
  const { t } = useI18n();
  const last = games.at(-1);
  if (!last) {
    return (
      <>
        <h3 className="page__title">{t('targets.howTitle')}</h3>
        <p className="page__note">{t('targets.how')}</p>
      </>
    );
  }
  const personalBest = Math.max(...games.map((game) => game.total));
  const isBest = games.length > 1 && games.slice(0, -1).every((game) => game.total < last.total);
  const unit = getDistanceUnit(unitSystem);
  return (
    <>
      <h3 className="page__title">{t('targets.lastGame')}</h3>
      <dl className="targets__facts">
        <div>
          <dt>{t('targets.total')}</dt>
          <dd className="page__number">{last.total}</dd>
        </div>
        <div>
          <dt>{t('targets.personalBest')}</dt>
          <dd className="page__number">{personalBest}</dd>
        </div>
        <div>
          <dt>{t('targets.averageMiss')}</dt>
          <dd className="page__number">
            {formatDistance(last.averageMiss, unitSystem, 0)} <small>{unit}</small>
          </dd>
        </div>
      </dl>
      <p className="page__note">
        {[
          isBest ? t('targets.newBest') : null,
          t('targets.bestBall', {
            points: last.best.points,
            distance: distanceText(last.best.target_yards, unitSystem),
            club: getClubLabel(last.best.club),
          }),
          last.withoutDirection > 0 ? t('targets.withoutDirection', { count: last.withoutDirection }) : null,
        ]
          .filter((part) => part !== null)
          .join(' ')}
      </p>
      <ol className="targets__balls" aria-label={t('targets.everyBall')}>
        {last.balls.map((ball, index) => (
          <li key={index}>
            <span className="targets__bar" aria-hidden="true">
              <span style={{ height: `${ball.points}%` }} />
            </span>
            <strong>{ball.points}</strong>
            <small>{formatDistance(ball.target_yards, unitSystem, 0)}</small>
          </li>
        ))}
      </ol>
      <p className="page__note">{t('targets.ballsKey', { unit })}</p>
    </>
  );
}

/** Ten balls at ten flags: the distances to draw from, and how the last game went. */
export function RandomTargets({
  records,
  unitSystem,
  range,
  onChangeRange,
  blocked,
  onStart,
  resumeAt = null,
  onResume,
  reach = null,
  stoppedAfter = null,
  waiting = 0,
  refused = 0,
  loadFailed = false,
}: RandomTargetsProps) {
  const { t } = useI18n();
  const unit = getDistanceUnit(unitSystem);
  const min = roundTarget(range.min, unitSystem);
  const max = roundTarget(range.max, unitSystem);
  const stepper = (
    name: string,
    value: number,
    limits: { min: number; max: number },
    change: (yards: number) => void
  ) => (
    <div className="targets__limit">
      <span>{name}</span>
      <Stepper
        name={name}
        decreaseLabel={t('setup.decrease', { name })}
        increaseLabel={t('setup.increase', { name })}
        {...limits}
        step={TARGET_STEP}
        start={value}
        value={value}
        format={(shown) => `${shown} ${unit}`}
        onCommit={async (shown) => change(toYards(shown, unitSystem))}
      />
    </div>
  );

  return (
    <div className="page__columns targets">
      <div className="practice__side">
        {stoppedAfter === null ? null : (
          <p className="practice__alert" role="status">
            {t(stoppedAfter === 1 ? 'targets.stoppedOne' : 'targets.stopped', { count: stoppedAfter })}
          </p>
        )}
        {stepper(
          t('targets.nearest'),
          min,
          { min: roundTarget(TARGET_LIMITS.min, unitSystem), max: max - MIN_SPREAD },
          (yards) => onChangeRange({ ...range, min: yards })
        )}
        {stepper(
          t('targets.farthest'),
          max,
          { min: min + MIN_SPREAD, max: roundTarget(TARGET_LIMITS.max, unitSystem) },
          (yards) => onChangeRange({ ...range, max: yards })
        )}
        {resumeAt !== null && blocked === null ? (
          <>
            <p className="practice__alert" role="status">
              {t('targets.interrupted')}
            </p>
            <div className="page__row">
              <button type="button" className="page__button page__button--primary practice__start" onClick={onResume}>
                {t('targets.resume', { ball: resumeAt, total: GAME_BALLS })}
              </button>
            </div>
          </>
        ) : null}
        <div className="page__row">
          <button
            type="button"
            className={`page__button practice__start${resumeAt === null ? ' page__button--primary' : ''}`}
            disabled={blocked !== null}
            onClick={onStart}
          >
            {t('targets.start', { count: GAME_BALLS })}
          </button>
        </div>
        <p className="page__note">{blocked ?? t('targets.savedAtEnd', { count: GAME_BALLS })}</p>
        {reach ? (
          <p className="page__note">
            {t('targets.reach', {
              low: formatDistance(reach.low, unitSystem, 0),
              high: formatDistance(reach.high, unitSystem, 0),
              unit,
            })}
          </p>
        ) : null}
        <PracticeNotes waiting={waiting} refused={refused} loadFailed={loadFailed} />
      </div>
      <div className="practice__side">
        <LastGame games={savedGames(records)} unitSystem={unitSystem} />
      </div>
    </div>
  );
}

export function RandomTargetsPage({
  profileId,
  records,
  pool,
  unitSystem,
  blocked,
  waiting,
  refused,
  loadFailed,
  onShowShot,
  onShowPractice,
}: PracticePageProps) {
  const [range, setRange] = useState(readRange);
  const carries = useMemo(() => clubCarries(pool), [pool]);
  const stoppedAfter = usePracticePageStore((state) => state.stoppedAfter);

  const interrupted = readGame(profileId);

  const start = (resume: TargetGame | null) => {
    usePracticePageStore.getState().setStoppedAfter(null);
    startTargetDrill({
      profileId,
      range,
      resume,
      onEnd: (balls) => {
        const { open, setStoppedAfter } = usePracticePageStore.getState();
        // Stopping before the first ball loses nothing worth a line.
        open('targets');
        setStoppedAfter(balls === 0 ? null : balls);
        onShowPractice();
      },
    });
    onShowShot();
  };

  return (
    <RandomTargets
      records={records}
      unitSystem={unitSystem}
      range={range}
      onChangeRange={(next) => {
        setRange(next);
        keepRange(next);
      }}
      blocked={blocked}
      onStart={() => start(null)}
      resumeAt={interrupted ? interrupted.balls.length + 1 : null}
      onResume={() => start(interrupted)}
      reach={carries.length > 1 ? { low: carries[0].carry, high: carries[carries.length - 1].carry } : null}
      stoppedAfter={stoppedAfter}
      waiting={waiting}
      refused={refused}
      loadFailed={loadFailed}
    />
  );
}
