import { useI18n } from '../../i18n/useI18n';
import type { CameraAimState } from '../../services/cameraAim';
import { changeRigSetup } from '../../services/rigSetup';
import type { RigSetupId, RigSetupSnapshot, StraightResult } from '../../stores/useRigSetupStore';
import { formatRigDistance, rigDistanceStepMeters, type UnitSystem } from '../../utils/units';
import { LevelPicture } from './LevelPicture';
import { PlacePicture } from './PlacePicture';
import { RoomPicture } from './RoomPicture';
import type { StepChrome } from './SetupPanel';
import {
  DISTANCE_SOURCE_KEYS,
  setIsNext,
  straightHolds,
  straightIsOptional,
  straightProgress,
  straightText,
  waitingForSwing,
} from './setupSteps';
import { cameraSetFailure, levelReading, noReadingText, squareDetail } from './squareLevel';
import { StepPage } from './StepPage';
import { Stepper } from './Stepper';
import { StraightPicture } from './StraightPicture';

// Friendly limits. The server has the final say on what it accepts.
const BALL_DISTANCE_RANGE = { min: 0.6, max: 6 };
const NET_DISTANCE_RANGE = { min: 1, max: 15 };
const RADAR_HEIGHT_RANGE = { min: 0.02, max: 1.5 };
/** Where minus and plus begin before a distance is set: OpenFlight's default. */
const DEFAULT_BALL_DISTANCE_M = 1.575;

interface StepProps extends StepChrome {
  snapshot: RigSetupSnapshot;
  unitSystem: UnitSystem;
  aim: CameraAimState;
}

const PLACES: { id: RigSetupId; name: 'setup.simulator' | 'setup.course' }[] = [
  { id: 'simulator', name: 'setup.simulator' },
  { id: 'course', name: 'setup.course' },
];

export function PlaceStep({ snapshot, error, foot }: StepProps) {
  const { t } = useI18n();
  const isCourse = snapshot.active === 'course';
  return (
    <StepPage
      id="place"
      name={t('setup.place')}
      picture={
        <div className="place-cards" role="group" aria-label={t('setup.location')}>
          {PLACES.map(({ id, name }) => (
            <button
              key={id}
              type="button"
              className="place-card"
              aria-pressed={snapshot.active === id}
              onClick={() => void changeRigSetup({ active: id })}
            >
              <PlacePicture place={id} />
              <strong>{t(name)}</strong>
            </button>
          ))}
        </div>
      }
      text={t(isCourse ? 'setup.course' : 'setup.simulator')}
      detail={t(isCourse ? 'setup.courseDetail' : 'setup.simulatorDetail')}
      info={<p>{t('setup.infoPlace')}</p>}
      error={error}
      foot={foot}
    />
  );
}

export function LevelStep({ aim, error, foot }: StepProps) {
  const { t } = useI18n();
  const reading = aim.kind === 'report' ? levelReading(aim.report, t) : null;
  return (
    <StepPage
      id="level"
      name={t('setup.levelStep')}
      picture={<LevelPicture reading={reading} />}
      tone={reading?.tone ?? 'muted'}
      text={aim.kind === 'report' ? levelReading(aim.report, t).text : noReadingText(aim, t)}
      detail={reading ? reading.raise : squareDetail(aim, t)}
      info={<p>{t('setup.infoLevel')}</p>}
      error={error}
      foot={foot}
    >
      {reading && reading.parts.length > 0 ? (
        <ul className="level-parts">
          {reading.parts.map((part) => (
            <li key={part}>{part}</li>
          ))}
        </ul>
      ) : null}
    </StepPage>
  );
}

/** The room as it is set up now, every length on it. */
export function SetupRoom({ snapshot, unitSystem }: Pick<StepProps, 'snapshot' | 'unitSystem'>) {
  const setup = snapshot.setups[snapshot.active];
  const format = (metres: number) => formatRigDistance(metres, unitSystem);
  const ball = snapshot.effective.ball_distance_m;
  return (
    <RoomPicture
      ballDistance={ball === null ? null : format(ball)}
      netDistance={setup.net_enabled ? format(setup.net_distance_m) : null}
      radarHeight={format(snapshot.radar_height_m)}
      course={snapshot.active === 'course'}
    />
  );
}

export function DistancesStep({ snapshot, unitSystem, error, foot }: StepProps) {
  const { t } = useI18n();
  const setup = snapshot.setups[snapshot.active];
  const isCourse = snapshot.active === 'course';
  const distance = snapshot.effective.ball_distance_m;
  const shared = {
    step: rigDistanceStepMeters(unitSystem),
    format: (metres: number) => formatRigDistance(metres, unitSystem),
  };
  const labels = (name: string) => ({
    name,
    decreaseLabel: t('setup.decrease', { name }),
    increaseLabel: t('setup.increase', { name }),
  });

  let hint: string | null = null;
  if (!isCourse && setup.ball_distance_m === null) {
    hint = t('setup.hintTapeOnce');
  } else if (!snapshot.camera_ready && (!isCourse || setup.auto_distance)) {
    hint = t('setup.hintTeachCamera', { count: snapshot.scale_samples_needed });
  }

  return (
    <StepPage
      id="distances"
      name={t('setup.distances')}
      picture={<SetupRoom snapshot={snapshot} unitSystem={unitSystem} />}
      tone={error ? 'bad' : 'plain'}
      text={error ?? hint ?? t('setup.distances')}
      info={<p>{t('setup.infoDistances')}</p>}
      foot={foot}
    >
      <div className="distance-row">
        <span className="distance-row__name">
          {t('setup.ballDistance')}
          <small>
            {t(
              waitingForSwing(snapshot)
                ? 'setup.sourceWaiting'
                : DISTANCE_SOURCE_KEYS[snapshot.effective.distance_source]
            )}
          </small>
        </span>
        {isCourse ? (
          <button
            type="button"
            className="distance-row__switch"
            aria-pressed={setup.auto_distance}
            onClick={() => void changeRigSetup({ auto_distance: true })}
          >
            {t('setup.auto')}
          </button>
        ) : null}
        <Stepper
          {...labels(t('setup.ballDistance'))}
          {...BALL_DISTANCE_RANGE}
          {...shared}
          start={DEFAULT_BALL_DISTANCE_M}
          value={distance}
          onCommit={(value) => changeRigSetup({ ball_distance_m: value })}
        />
      </div>
      <div className="distance-row">
        <span className="distance-row__name">{t('setup.net')}</span>
        <button
          type="button"
          className="distance-row__switch"
          aria-label={t('setup.net')}
          aria-pressed={setup.net_enabled}
          onClick={() => void changeRigSetup({ net_enabled: !setup.net_enabled })}
        >
          {t(setup.net_enabled ? 'setup.on' : 'setup.off')}
        </button>
        {setup.net_enabled ? (
          <Stepper
            {...labels(t('setup.net'))}
            {...NET_DISTANCE_RANGE}
            {...shared}
            start={setup.net_distance_m}
            value={setup.net_distance_m}
            onCommit={(value) => changeRigSetup({ net_distance_m: value })}
          />
        ) : null}
      </div>
      <div className="distance-row">
        <span className="distance-row__name">{t('setup.radarHeight')}</span>
        <Stepper
          {...labels(t('setup.radarHeight'))}
          {...RADAR_HEIGHT_RANGE}
          {...shared}
          start={snapshot.radar_height_m}
          value={snapshot.radar_height_m}
          onCommit={(value) => changeRigSetup({ radar_height_m: value })}
        />
      </div>
    </StepPage>
  );
}

interface StraightStepProps extends StepProps {
  /** How the last tap on Set went. */
  result: StraightResult | null;
  onSet: () => void;
  onClear: () => void;
}

export function StraightStep({ snapshot, aim, error, foot, result, onSet, onClear }: StraightStepProps) {
  const { t } = useI18n();
  const holds = straightHolds(snapshot, aim);
  const { set, ready, counts, needed, total } = straightProgress(snapshot, aim);
  const failure = cameraSetFailure(result?.camera, t);
  const done = total - needed;
  let detail = t(counts === 'swings' ? 'setup.straightNeedSwings' : 'setup.straightNeedShots');
  if (holds) detail = t('setup.straightSetDetail');
  else if (ready) detail = t('setup.straightReadyDetail');
  else if (straightIsOptional(aim)) detail = `${detail}. ${t('setup.straightOptionalDetail')}`;
  return (
    <StepPage
      id="straight"
      name={t('setup.straightLine')}
      picture={<StraightPicture set={holds} />}
      tone={failure ? 'bad' : holds ? 'good' : 'plain'}
      text={failure ? t('square.setNotSet') : straightText(snapshot, aim, t)}
      detail={detail}
      info={<p>{t('setup.infoStraight')}</p>}
      error={error ?? failure}
      foot={foot}
    >
      <div className="straight-dots" role="img" aria-label={t('setup.straightProgress', { count: done, total })}>
        {Array.from({ length: total }, (_, index) => (
          <span key={index} className={index < done ? 'straight-dots__done' : undefined} />
        ))}
      </div>
      <div className="setup-step__pair">
        <button
          type="button"
          className={`page__button${setIsNext(snapshot, aim) ? ' page__button--primary' : ''}`}
          disabled={!ready}
          onClick={onSet}
        >
          {t('setup.straightSetAction')}
        </button>
        {set ? (
          <button type="button" className="page__button" onClick={onClear}>
            {t('setup.straightClear')}
          </button>
        ) : null}
      </div>
    </StepPage>
  );
}
