import { useMemo, useState } from 'react';
import type { PracticeRecord } from '../../services/practiceRecords';
import { getClubLabel } from '../../data/clubs';
import { getHtmlLang } from '../../i18n';
import { useI18n } from '../../i18n/useI18n';
import { usePracticePageStore } from '../../stores/usePracticePageStore';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, getDistanceUnit } from '../../utils/units';
import { InfoButton } from './InfoButton';
import { PagedList } from './PagedList';
import { PracticeNotes } from './PracticeNotes';
import type { PracticePageProps } from './practicePages';
import { distanceText } from './practiceText';
import { Stepper } from './Stepper';
import { RangePicture, TargetFace } from './TargetPictures';
import { startTargetDrill } from './targetDrill';
import {
  bestTotal,
  clubCarries,
  defaultRange,
  GAME_BALLS,
  isOutsideReach,
  keepRange,
  MIN_SPREAD,
  readGame,
  readRange,
  roundTarget,
  savedGames,
  TARGET_LIMITS,
  TARGET_STEP,
  toYards,
  type ClubCarry,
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
  /** How far the player's clubs usually go, shortest first; marked on the range. */
  carries?: ClubCarry[];
  /** Balls hit in a game just stopped early. */
  stoppedAfter?: number | null;
  waiting?: number;
  refused?: number;
  loadFailed?: boolean;
  /** Opens on this list; for tests, which cannot tap. */
  initialView?: 'last' | 'best';
}

const NO_CARRIES: ClubCarry[] = [];

function LastGame({ games, unitSystem }: { games: GameSummary[]; unitSystem: UnitSystem }) {
  const { t } = useI18n();
  const last = games[games.length - 1];
  const isBest = games.length > 1 && games.slice(0, -1).every((game) => game.total < last.total);
  const unit = getDistanceUnit(unitSystem);
  return (
    <>
      <div className="targets__last">
        <TargetFace balls={last.balls} />
        <dl className="targets__facts">
          <div className="targets__total">
            <dt>{isBest ? <em>{t('targets.newBest')}</em> : t('targets.total')}</dt>
            <dd className="page__number">{last.total}</dd>
          </div>
          <div>
            <dt>{t('targets.personalBest')}</dt>
            <dd>{bestTotal(games)}</dd>
          </div>
          <div>
            <dt>{t('targets.averageMiss')}</dt>
            <dd>
              {formatDistance(last.averageMiss, unitSystem, 0)} {unit}
              {last.withoutDirection > 0 ? (
                <small>{t('targets.withoutDirection', { count: last.withoutDirection })}</small>
              ) : null}
            </dd>
          </div>
          <div>
            <dt>{t('targets.bestBall')}</dt>
            <dd>
              {last.best.points}
              <small>
                {distanceText(last.best.target_yards, unitSystem)}, {getClubLabel(last.best.club)}
              </small>
            </dd>
          </div>
        </dl>
      </div>
      <table className="targets__balls" aria-label={t('targets.everyBall')}>
        <tbody>
          <tr>
            <th scope="row">{t('targets.total')}</th>
            {last.balls.map((ball, index) => (
              <td key={index} className={ball === last.best ? 'targets__best' : undefined}>
                {ball.points}
              </td>
            ))}
          </tr>
          <tr>
            <th scope="row">{t('targets.target', { unit })}</th>
            {last.balls.map((ball, index) => (
              <td key={index}>{formatDistance(ball.target_yards, unitSystem, 0)}</td>
            ))}
          </tr>
        </tbody>
      </table>
    </>
  );
}

/** Every saved game, the best first. */
function BestGames({ games, unitSystem }: { games: GameSummary[]; unitSystem: UnitSystem }) {
  const { t, locale } = useI18n();
  const ranked = [...games].sort((a, b) => b.total - a.total).map((game, index) => ({ game, place: index + 1 }));
  const last = games[games.length - 1];
  const best = Math.max(1, bestTotal(games));
  return (
    <PagedList items={ranked} rowRem={2.2} rows={10} ariaLabel={t('targets.bestGames')}>
      {({ game, place }) => (
        <li key={place} className="targets__game" aria-current={game === last || undefined}>
          <span className="targets__place">{place}</span>
          <strong className="page__number">{game.total}</strong>
          <span className="targets__bar" aria-hidden="true">
            <span style={{ width: `${(game.total / best) * 100}%` }} />
          </span>
          <span className="targets__when">
            {game === last ? <b>{t('targets.lastGame')}</b> : null}
            {game !== last && game.savedAt
              ? new Intl.DateTimeFormat(getHtmlLang(locale), { day: 'numeric', month: 'short' }).format(
                  new Date(game.savedAt)
                )
              : null}
            {game.range ? (
              <small>
                {t('wedge.range', {
                  low: formatDistance(game.range.min, unitSystem, 0),
                  high: distanceText(game.range.max, unitSystem),
                })}
              </small>
            ) : null}
          </span>
        </li>
      )}
    </PagedList>
  );
}

/** Ten balls at ten flags: the distances to draw from, and how earlier games went. */
export function RandomTargets({
  records,
  unitSystem,
  range,
  onChangeRange,
  blocked,
  onStart,
  resumeAt = null,
  onResume,
  carries = NO_CARRIES,
  stoppedAfter = null,
  waiting = 0,
  refused = 0,
  loadFailed = false,
  initialView = 'last',
}: RandomTargetsProps) {
  const { t } = useI18n();
  const [view, setView] = useState(initialView);
  const unit = getDistanceUnit(unitSystem);
  const min = roundTarget(range.min, unitSystem);
  const max = roundTarget(range.max, unitSystem);
  const games = savedGames(records);
  const canResume = resumeAt !== null && blocked === null;
  const stepper = (
    name: string,
    value: number,
    limits: { min: number; max: number },
    change: (yards: number) => void
  ) => (
    <div className="targets__limit">
      <span>
        {name}, {unit}
      </span>
      <Stepper
        name={name}
        decreaseLabel={t('setup.decrease', { name })}
        increaseLabel={t('setup.increase', { name })}
        {...limits}
        step={TARGET_STEP}
        start={value}
        value={value}
        format={String}
        onCommit={async (shown) => change(toYards(shown, unitSystem))}
      />
    </div>
  );
  // One line at most, the most pressing first.
  let status: string | null = blocked;
  if (canResume) status = t('targets.interrupted', { ball: resumeAt });
  else if (status === null && stoppedAfter !== null) {
    status = t(stoppedAfter === 1 ? 'targets.stoppedOne' : 'targets.stopped', { count: stoppedAfter });
  } else if (status === null && isOutsideReach(range, carries)) {
    status = t('targets.outside', {
      low: formatDistance(carries[0].carry, unitSystem, 0),
      high: formatDistance(carries[carries.length - 1].carry, unitSystem, 0),
      unit,
    });
  }

  return (
    <div className="page__columns targets">
      <div className="practice__side">
        <RangePicture range={range} carries={carries} unitSystem={unitSystem} />
        {/* Nothing to choose while no game can start. */}
        {blocked === null ? (
          <div className="targets__limits">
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
          </div>
        ) : null}
        <PracticeNotes waiting={waiting} refused={refused} loadFailed={loadFailed} />
        {status ? (
          <p className="practice__alert" role="status">
            {status}
          </p>
        ) : null}
        <div className="practice__buttons">
          {canResume ? (
            <button type="button" className="page__button page__button--primary practice__start" onClick={onResume}>
              {t('targets.resume')}
            </button>
          ) : null}
          <button
            type="button"
            className={`page__button practice__start${canResume ? '' : ' page__button--primary'}`}
            disabled={blocked !== null}
            onClick={onStart}
          >
            {t('targets.start', { count: GAME_BALLS })}
          </button>
        </div>
      </div>
      <div className="practice__side">
        <div className="practice__head">
          {games.length > 0 ? (
            <div className="switch-row" role="group" aria-label={t('targets.title')}>
              {(['last', 'best'] as const).map((id) => (
                <button
                  key={id}
                  type="button"
                  className="page__button"
                  aria-pressed={id === view}
                  onClick={() => setView(id)}
                >
                  {t(id === 'last' ? 'targets.lastGame' : 'targets.bestGames')}
                </button>
              ))}
            </div>
          ) : (
            <h3 className="page__title">{t('targets.total')}</h3>
          )}
          <InfoButton title={t('targets.title')}>
            <div className="targets__how">
              <TargetFace />
              <p>{t('targets.how', { count: GAME_BALLS })}</p>
            </div>
          </InfoButton>
        </div>
        {games.length === 0 ? <TargetFace /> : null}
        {games.length > 0 && view === 'last' ? <LastGame games={games} unitSystem={unitSystem} /> : null}
        {games.length > 0 && view === 'best' ? <BestGames games={games} unitSystem={unitSystem} /> : null}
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
  const [chosen, setChosen] = useState(readRange);
  const carries = useMemo(() => clubCarries(pool), [pool]);
  const range = chosen ?? defaultRange(carries, unitSystem);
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
        setChosen(next);
        keepRange(next);
      }}
      blocked={blocked}
      onStart={() => start(null)}
      resumeAt={interrupted ? interrupted.balls.length + 1 : null}
      onResume={() => start(interrupted)}
      carries={carries}
      stoppedAfter={stoppedAfter}
      waiting={waiting}
      refused={refused}
      loadFailed={loadFailed}
    />
  );
}
