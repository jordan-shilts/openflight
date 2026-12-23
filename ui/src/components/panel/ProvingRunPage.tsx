import { useEffect, useMemo, useRef, useState } from 'react';
import type { PracticeRecord } from '../../services/practiceRecords';
import { getClubName } from '../../data/clubs';
import { getHtmlLang } from '../../i18n';
import { useI18n } from '../../i18n/useI18n';
import { useDragScroll } from '../../hooks/useDragScroll';
import { useUnitPreference } from '../../state/useUnitPreference';
import { usePracticeStore } from '../../stores/usePracticeStore';
import { useProfileStore } from '../../stores/useProfileStore';
import { formatSpeed, getSpeedUnit } from '../../utils/units';
import { PanelAction } from './PanelAction';
import { PanelHeader } from './PanelHeader';
import { markBall, saveProvingEvent, shotName, startProvingDrill } from './provingDrill';
import { localText, provingList, type ProvingList } from './provingList';
import {
  ballInPlay,
  ballPlaces,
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

interface ProvingRunPageProps {
  onBack: () => void;
  /** Switches to Live on the Shot screen, where the run asks for each ball. */
  onHit: () => void;
}

/** Loads this player's runs; everything shown comes from their saved records. */
export function ProvingRunPage({ onBack, onHit }: ProvingRunPageProps) {
  const profileId = useProfileStore((state) => state.activeProfileId);
  const records = usePracticeStore((state) => state.records);
  const unsaved = usePracticeStore((state) => state.unsaved);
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
      profileId={profileId}
      records={records}
      // Starting before the saved runs are known could leave one unfinished behind.
      loaded={profileId !== '' && loadedFor === profileId}
      unsavedCount={unsaved.filter((record) => record.kind === 'proving_run').length}
      onBack={onBack}
      onHit={onHit}
    />
  );
}

interface ProvingRunViewProps extends ProvingRunPageProps {
  profileId: string;
  records: PracticeRecord[];
  loaded: boolean;
  unsavedCount: number;
  list?: ProvingList;
}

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
  unsavedCount,
  list = provingList,
  onBack,
  onHit,
}: ProvingRunViewProps) {
  const { t, locale } = useI18n();
  const { unitSystem } = useUnitPreference();
  const [confirmNew, setConfirmNew] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const dragScroll = useDragScroll(scrollRef);
  const runs = useMemo(() => readRuns(records), [records]);
  const run = currentRun(runs, list);
  const past = runs.filter((entry) => entry !== run).reverse();
  const finished = run !== null && isFinished(run);
  const inPlay = run && ballInPlay(run);
  const toMark = run ? unmarkedPlaces(run) : [];
  const problems = run ? wentWrong(run) : [];

  const hit = () => {
    startProvingDrill(profileId);
    onHit();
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
  const ballTitle = (place: BallPlace) =>
    `${t('proving.ball', { number: place.number })}: ${localText(place.runStep.step.do, locale)}`;

  const undoButton = run?.lastMark ? (
    <button type="button" className="page__button" onClick={() => saveProvingEvent(profileId, undoEvent(run))}>
      {t('proving.undoLast')}
    </button>
  ) : null;

  const card = () => {
    if (!run) {
      return (
        <>
          <small>{t('proving.ballCount', { count: list.steps.reduce((sum, step) => sum + step.count, 0) })}</small>
          <strong>{t('proving.intro')}</strong>
          <p>{t('proving.introDetail')}</p>
          <div className="page__row">
            <button type="button" className="page__button page__button--primary" onClick={startNew}>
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
            <button type="button" className="page__button page__button--primary" onClick={startNew}>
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
        <p>{t('proving.lookFor', { check: localText(step.check, locale) })}</p>
        <div className="page__row">
          <button type="button" className="page__button page__button--primary" onClick={hit}>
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
    return (
      <li
        key={step.id}
        className="proving__step"
        aria-current={inPlay?.runStep.step.id === step.id ? 'step' : undefined}
      >
        <span className="proving__step-name">{localText(step.do, locale)}</span>
        <span className="proving__step-score">
          {run && result.done === result.total ? scoreText(result) : t('proving.ballCount', { count: step.count })}
        </span>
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
      balls: Array.from({ length: step.count }, () => ({ shot: null, result: null, reason: null })),
    }));

  const pastRow = (entry: ProvingRun) => (
    <li key={entry.id}>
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

  return (
    <div className="panel">
      <PanelHeader
        title={t('proving.title')}
        subtitle={list.version}
        actions={
          <PanelAction variant="secondary" onClick={onBack}>
            {t('proving.back')}
          </PanelAction>
        }
      />
      <div className="panel__body page proving" ref={scrollRef} {...dragScroll} aria-busy={!loaded}>
        {!loaded ? (
          <p className="page__note">{t('proving.loading')}</p>
        ) : (
          <>
            {unsavedCount > 0 ? <p className="page__note">{t('proving.unsaved', { count: unsavedCount })}</p> : null}
            <div className="page__columns proving__top">
              <section className="proving__card">{card()}</section>
              <ol className="proving__steps">{steps.map(stepRow)}</ol>
            </div>

            {run && toMark.length > 0 ? (
              <section className="proving__section">
                <h3 className="page__title">{t('proving.toMark')}</h3>
                {toMark.map((place) => (
                  <div key={place.number} className="proving__item">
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
                          onClick={() => markBall(profileId, run, place, result)}
                        >
                          {t(`proving.${result}`)}
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
              </section>
            ) : null}

            {run && problems.length > 0 ? (
              <section className="proving__section">
                <h3 className="page__title">{t('proving.wentWrong')}</h3>
                {problems.map((place) => {
                  const { shot, result, reason } = place.ball;
                  return (
                    <div key={place.number} className="proving__item">
                      <div className="proving__item-text">
                        <strong>{ballTitle(place)}</strong>
                        <span>
                          {result === 'wrong' ? null : `${t(`proving.state.${ballState(place.ball)}`)}. `}
                          {shot ? describeShot(shot) : null}
                        </span>
                        {result === 'wrong' ? <span className="page__note">{t('proving.whatWasWrong')}</span> : null}
                      </div>
                      {result === 'wrong' ? (
                        <div className="page__row proving__reasons">
                          {PROVING_REASONS.map((id) => (
                            <button
                              key={id}
                              type="button"
                              className="page__button"
                              aria-pressed={reason === id}
                              onClick={() => saveProvingEvent(profileId, reasonEvent(run, place, id))}
                            >
                              {t(`proving.reason.${id}`)}
                            </button>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </section>
            ) : null}

            {past.length > 0 ? (
              <section className="proving__section">
                <h3 className="page__title">{t('proving.past')}</h3>
                <ul className="proving__past">{past.map(pastRow)}</ul>
              </section>
            ) : null}

            <div className="proving__foot">
              <p className="page__note">{t('proving.rules')}</p>
              {run && !finished ? (
                <button
                  type="button"
                  className="page__button"
                  onClick={() => (confirmNew ? startNew() : setConfirmNew(true))}
                >
                  {t(confirmNew ? 'proving.newRunConfirm' : 'proving.newRun')}
                </button>
              ) : null}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
