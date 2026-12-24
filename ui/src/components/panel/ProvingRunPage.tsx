import { useEffect, useMemo, useState } from 'react';
import { getClubName } from '../../data/clubs';
import { getHtmlLang } from '../../i18n';
import { useArmed, useSettle } from '../../hooks/useArmed';
import { useI18n } from '../../i18n/useI18n';
import { useDrillStore } from '../../stores/useDrillStore';
import { usePracticeStore } from '../../stores/usePracticeStore';
import { formatSpeed, getSpeedUnit } from '../../utils/units';
import { AnswerSign } from './AnswerSign';
import { PagedList } from './PagedList';
import { PracticeNotes } from './PracticeNotes';
import type { PracticePageProps } from './practicePages';
import { markBall, PROVING_DRILL, saveProvingEvent, shotName, startProvingDrill } from './provingDrill';
import { localText, provingList, type ProvingList } from './provingList';
import {
  ballInPlay,
  ballPlaces,
  emptyBall,
  currentRun,
  isFinished,
  isUnmarked,
  PROVING_REASONS,
  readRuns,
  reasonEvent,
  runScore,
  score,
  skipEvent,
  startEvent,
  undoEvent,
  unmarkedPlaces,
  wentWrong,
  type Ball,
  type BallPlace,
  type ProvingRun,
  type ProvingShot,
  type RunStep,
  type Score,
} from './provingRun';
import './ProvingRunPage.css';

/** Loads this player's runs; everything shown comes from their saved records. */
export function ProvingRunPage(props: PracticePageProps) {
  const { profileId } = props;
  const running = useDrillStore((state) => state.drill?.kind === PROVING_DRILL);
  const [loadedFor, setLoadedFor] = useState('');

  useEffect(() => {
    if (profileId) {
      void usePracticeStore
        .getState()
        .load(profileId)
        .then(() => setLoadedFor(profileId));
    }
  }, [profileId]);

  return (
    <ProvingRunView
      {...props}
      // Its own run on the Shot screen does not stand in its way.
      blocked={running ? null : props.blocked}
      // Starting before the saved runs are known could leave one unfinished behind.
      loaded={profileId !== '' && loadedFor === profileId}
    />
  );
}

interface ProvingRunViewProps extends Pick<
  PracticePageProps,
  'profileId' | 'records' | 'waiting' | 'refused' | 'loadFailed' | 'unitSystem' | 'blocked' | 'onShowShot'
> {
  loaded: boolean;
  /** Open on this list; for tests, which cannot tap. */
  initialView?: ProvingView | null;
  list?: ProvingList;
}

/** What the right half shows. */
type ProvingView = 'steps' | 'toMark' | 'wentWrong' | 'past';

const newRunId = () => `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

function ballState(ball: Ball) {
  return ball.result ?? (isUnmarked(ball) ? 'unmarked' : 'open');
}

const BALL_SIGNS = {
  right: '✓',
  wrong: '✕',
  missed: '✕',
  false_hit: '✕',
  skipped: '–',
  unmarked: '?',
  open: '',
} as const;

export function ProvingRunView({
  profileId,
  records,
  loaded,
  waiting,
  refused,
  loadFailed,
  unitSystem,
  blocked,
  list = provingList,
  initialView = null,
  onShowShot,
}: ProvingRunViewProps) {
  const { t, locale } = useI18n();
  const newRun = useArmed();
  // The rows below a marked one slide up under the finger.
  const rows = useSettle();
  const settling = rows.isSettling();
  const runs = useMemo(() => readRuns(records), [records]);
  const run = currentRun(runs, list);
  const [picked, setPicked] = useState<ProvingView | null>(initialView);
  const past = runs.filter((entry) => entry !== run).reverse();
  const finished = run !== null && isFinished(run);
  const inPlay = run && ballInPlay(run);
  const toMark = run ? unmarkedPlaces(run) : [];
  const problems = run ? wentWrong(run) : [];

  const answer = (place: BallPlace, result: 'right' | 'wrong') => {
    if (run && !rows.isSettling()) {
      rows.start();
      markBall(profileId, run, place, result);
    }
  };
  const giveReason = (place: BallPlace, id: (typeof PROVING_REASONS)[number]) => {
    if (run && !rows.isSettling()) {
      saveProvingEvent(profileId, reasonEvent(run, place, id));
    }
  };
  const hit = () => {
    startProvingDrill(profileId);
    onShowShot();
  };
  const startNew = () => {
    saveProvingEvent(profileId, startEvent(list, newRunId(), new Date().toISOString()));
    hit();
  };
  const describeShot = (shot: ProvingShot) => {
    const speed = `${formatSpeed(shot.ball_speed_mph, unitSystem, 0)} ${getSpeedUnit(unitSystem)}`;
    const doubt = shot.unsure
      ? ` (${t('shot.unsure')})`
      : shot.sources.ball_speed === 'estimated'
        ? ` (${t('shot.estimated')})`
        : '';
    return `${shotName(shot)}, ${getClubName(shot.club)}, ${speed}${doubt}`;
  };
  const scoreText = ({ right, total, skipped, unmarked }: Score) =>
    [
      t('proving.score', { right, total }),
      ...(skipped > 0 ? [t('proving.skippedCount', { count: skipped })] : []),
      ...(unmarked > 0 ? [t('proving.toMarkCount', { count: unmarked })] : []),
    ].join(', ');
  const ballTitle = (place: BallPlace) => `${place.number}. ${localText(place.runStep.step.do, locale)}`;

  const undoButton = run?.lastMark ? (
    <button type="button" className="page__button" onClick={() => saveProvingEvent(profileId, undoEvent(run))}>
      {t('proving.undoLast')}
    </button>
  ) : null;

  const card = () => {
    if (!run) {
      return (
        <>
          <small>{t('proving.count', { count: list.steps.reduce((sum, step) => sum + step.count, 0) })}</small>
          <strong className="proving__intro">{t('proving.intro')}</strong>
          <p>{t('proving.introDetail')}</p>
          <div className="page__row">
            <button
              type="button"
              className="page__button page__button--primary"
              onClick={startNew}
              disabled={blocked !== null}
            >
              {t('proving.start')}
            </button>
          </div>
        </>
      );
    }
    if (finished) {
      const total = runScore(run);
      return (
        <>
          <small>{t('proving.result')}</small>
          <strong className="proving__overall">{scoreText(total)}</strong>
          <p>
            {t(problems.length > 0 ? 'proving.notPassed' : total.skipped > 0 ? 'proving.partly' : 'proving.passed')}
          </p>
          <div className="page__row">
            <button
              type="button"
              className="page__button page__button--primary"
              onClick={startNew}
              disabled={blocked !== null}
            >
              {t('proving.newRun')}
            </button>
            {undoButton}
          </div>
        </>
      );
    }
    if (!inPlay) {
      return (
        <>
          <small>{t('proving.almost')}</small>
          <strong>{t('proving.markToFinish')}</strong>
          <div className="page__row">{undoButton}</div>
        </>
      );
    }
    const { step, balls } = inPlay.runStep;
    return (
      <>
        <small>{t('proving.progress', { number: inPlay.number, total: ballPlaces(run).length })}</small>
        <strong>{localText(step.do, locale)}</strong>
        <p>
          {t('proving.lookFor', { check: localText(step.check, locale) })}
          {step.note ? ` ${localText(step.note, locale)}.` : null}
        </p>
        <div className="page__row">
          <button
            type="button"
            className="page__button page__button--primary"
            onClick={hit}
            disabled={blocked !== null}
          >
            {t('proving.continue')}
          </button>
          {undoButton}
          {balls.some((ball) => ballState(ball) === 'open') ? (
            <button
              type="button"
              className="page__button"
              onClick={() => saveProvingEvent(profileId, skipEvent(run, step.id))}
            >
              {t('proving.skip')}
            </button>
          ) : null}
        </div>
      </>
    );
  };

  const stepRow = ({ step, balls }: RunStep) => {
    const result = score(balls);
    // One mark says it all, beside the name.
    const single = balls.length === 1;
    return (
      <li
        key={step.id}
        className={`proving__step${single ? ' proving__step--single' : ''}`}
        aria-current={inPlay?.runStep.step.id === step.id ? 'step' : undefined}
      >
        <span className="proving__step-name">{localText(step.do, locale)}</span>
        {single ? null : (
          <span className="proving__step-score">
            {run && result.done === result.total ? scoreText(result) : `× ${step.count}`}
          </span>
        )}
        <span className="proving__marks">
          {balls.map((ball, index) => {
            const state = ballState(ball);
            return (
              <span
                key={index}
                className={`proving__mark proving__mark--${state}`}
                role="img"
                aria-label={t(`proving.state.${state}`)}
              >
                {BALL_SIGNS[state]}
              </span>
            );
          })}
        </span>
      </li>
    );
  };

  const steps: RunStep[] =
    run?.steps ??
    list.steps.map((step) => ({
      step,
      balls: Array.from({ length: step.count }, emptyBall),
    }));

  const pastRow = (entry: ProvingRun) => (
    <li key={entry.id} className="proving__past">
      <strong>
        {new Intl.DateTimeFormat(getHtmlLang(locale), { dateStyle: 'medium', timeStyle: 'short' }).format(
          new Date(entry.startedAt)
        )}
      </strong>
      <span>{scoreText(runScore(entry))}</span>
      {isFinished(entry) ? null : <span>{t('proving.unfinished')}</span>}
      <span className="page__note">{t('proving.listVersion', { version: entry.listVersion })}</span>
    </li>
  );

  const markRow = (place: BallPlace) => (
    <li key={place.number} className="proving__item">
      <div className="proving__item-text">
        <strong>{ballTitle(place)}</strong>
        <span>{place.ball.shot ? describeShot(place.ball.shot) : null}</span>
        <span className="page__note">{localText(place.runStep.step.check, locale)}</span>
      </div>
      <div className="page__row">
        {(['right', 'wrong'] as const).map((result) => (
          <button
            key={result}
            type="button"
            className="page__button proving__answer"
            aria-disabled={settling || undefined}
            onClick={() => answer(place, result)}
          >
            <AnswerSign sign={result === 'right' ? 'check' : 'cross'} />
            {t(`proving.${result}`)}
          </button>
        ))}
      </div>
    </li>
  );

  const problemRow = (place: BallPlace) => {
    const { shot, result, reason } = place.ball;
    const askReason = result === 'wrong' && shot !== null;
    return (
      <li key={place.number} className="proving__item">
        <div className="proving__item-text">
          <strong>{ballTitle(place)}</strong>
          <span>
            {result === 'wrong' ? null : `${t(`proving.state.${ballState(place.ball)}`)}. `}
            {shot ? describeShot(shot) : null}
            {result === 'wrong' && !shot ? localText(place.runStep.step.check, locale) : null}
          </span>
          {askReason ? <span className="page__note">{t('proving.whatWasWrong')}</span> : null}
        </div>
        {askReason ? (
          <div className="page__row proving__reasons">
            {PROVING_REASONS.map((id) => (
              <button
                key={id}
                type="button"
                className="page__button"
                aria-pressed={reason === id}
                aria-disabled={settling || undefined}
                onClick={() => giveReason(place, id)}
              >
                {t(`proving.reason.${id}`)}
              </button>
            ))}
          </div>
        ) : null}
      </li>
    );
  };

  const views = (
    [
      { id: 'steps', count: steps.length },
      { id: 'toMark', count: toMark.length },
      { id: 'wentWrong', count: problems.length },
      { id: 'past', count: past.length },
    ] satisfies { id: ProvingView; count: number }[]
  ).filter(({ count }) => count > 0);
  // What there is to do now, until something else is picked.
  let view: ProvingView = 'steps';
  if (picked !== null && views.some(({ id }) => id === picked)) view = picked;
  else if (run && !finished && !inPlay && toMark.length > 0) view = 'toMark';
  else if (finished && problems.length > 0) view = 'wentWrong';
  const currentStep = Math.max(
    0,
    steps.findIndex(({ step }) => step.id === inPlay?.runStep.step.id)
  );

  return (
    <div className="proving" aria-busy={!loaded}>
      {!loaded ? (
        <p className="page__note">{t('proving.loading')}</p>
      ) : (
        <>
          <PracticeNotes waiting={waiting} refused={refused} loadFailed={loadFailed} />
          {blocked ? <p className="page__note">{blocked}</p> : null}
          <div className="proving__columns">
            <div className="proving__left">
              <section className="proving__card">{card()}</section>
              <div className="proving__foot">
                <p className="page__note">
                  {t('proving.rules')} {t('proving.listVersion', { version: list.version })}
                </p>
                {run && !finished && blocked === null ? (
                  <button
                    type="button"
                    className="page__button"
                    aria-disabled={newRun.isSettling() || undefined}
                    onClick={() => newRun.press(startNew)}
                  >
                    {t(newRun.isArmed() ? 'proving.newRunConfirm' : 'proving.newRun')}
                  </button>
                ) : null}
              </div>
            </div>
            <section className="proving__right">
              {views.length > 1 ? (
                <div className="switch-row" role="group" aria-label={t('proving.title')}>
                  {views.map(({ id, count }) => (
                    <button
                      key={id}
                      type="button"
                      className="page__button"
                      aria-pressed={id === view}
                      onClick={() => setPicked(id)}
                    >
                      {t(`proving.${id}`)} {id === 'steps' ? null : <small>{count}</small>}
                    </button>
                  ))}
                </div>
              ) : null}
              {view === 'steps' ? (
                <PagedList
                  key={`steps-${currentStep}`}
                  items={steps}
                  rowRem={2.2}
                  rows={steps.length}
                  startAt={currentStep}
                  ariaLabel={t('proving.steps')}
                >
                  {stepRow}
                </PagedList>
              ) : null}
              {view === 'toMark' ? (
                <PagedList key="toMark" items={toMark} rowRem={5} rows={10} ariaLabel={t('proving.toMark')}>
                  {markRow}
                </PagedList>
              ) : null}
              {view === 'wentWrong' ? (
                <PagedList key="wentWrong" items={problems} rowRem={8.5} rows={10} ariaLabel={t('proving.wentWrong')}>
                  {problemRow}
                </PagedList>
              ) : null}
              {view === 'past' ? (
                <PagedList key="past" items={past} rowRem={3} rows={10} ariaLabel={t('proving.past')}>
                  {pastRow}
                </PagedList>
              ) : null}
            </section>
          </div>
        </>
      )}
    </div>
  );
}
