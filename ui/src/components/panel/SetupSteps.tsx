import { useI18n } from '../../i18n/useI18n';
import type { CameraAimState } from '../../services/cameraAim';
import { changeRigSetup } from '../../services/rigSetup';
import type { RigSetupId, RigSetupSnapshot, StraightResult } from '../../stores/useRigSetupStore';
import type { UnitSystem } from '../../utils/units';
import { LevelPicture } from './LevelPicture';
import { PlacePicture } from './PlacePicture';
import type { StepChrome } from './SetupPanel';
import { setIsNext, straightHolds, straightIsOptional, straightProgress, straightText } from './setupSteps';
import { cameraSetFailure, levelReading, noReadingText, squareDetail } from './squareLevel';
import { StepPage } from './StepPage';
import { StraightPicture } from './StraightPicture';

export interface StepProps extends StepChrome {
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
