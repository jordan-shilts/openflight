import { useEffect, useState, type ReactNode } from 'react';
import { useI18n } from '../../i18n/useI18n';
import { useCameraAim, type CameraAimState } from '../../services/cameraAim';
import { changeRigSetup, refreshRigSetup, setStraightLine } from '../../services/rigSetup';
import { useUnitPreference } from '../../state/useUnitPreference';
import { useRigSetupStore, type RigSetupSnapshot, type StraightResult } from '../../stores/useRigSetupStore';
import { formatRigDistance, type UnitSystem } from '../../utils/units';
import { PhoneHeader } from '../phone/PhoneHeader';
import { LiveAimStep } from './AimStep';
import { DistancesStep } from './DistancesStep';
import { InfoButton } from './InfoButton';
import { netTooClose, type RoomPart } from './roomLayout';
import { RoomPicture } from './RoomPicture';
import { LevelStep, PlaceStep, StraightStep } from './SetupSteps';
import {
  firstStepNeeding,
  overviewKey,
  roomOf,
  setIsNext,
  SETUP_STEPS,
  setupSteps,
  type SetupStepId,
} from './setupSteps';
import { StepTile } from './StepTile';
import './SetupPanel.css';

/** What Setup puts on every step. */
export interface StepChrome {
  /** A change the kiosk did not take. */
  error: string | null;
  foot: ReactNode;
}

/** Without a swing recorder there is no camera aim to show. */
const NO_RECORDER: CameraAimState = { kind: 'unavailable', reason: 'no_recorder' };

export function SetupPanel() {
  const { unitSystem } = useUnitPreference();
  const snapshot = useRigSetupStore((state) => state.snapshot);
  const saveFailed = useRigSetupStore((state) => state.saveFailed);
  // Polled every second while Setup is open, never otherwise.
  const aim = useCameraAim();
  const [straightResult, setStraightResult] = useState<StraightResult | null>(null);

  useEffect(() => {
    void refreshRigSetup();
  }, []);

  return (
    <SetupPanelView
      snapshot={snapshot}
      saveFailed={saveFailed}
      unitSystem={unitSystem}
      aim={aim}
      straightResult={straightResult}
      onSetStraight={() => void setStraightLine().then(setStraightResult)}
      onClearStraight={() => {
        setStraightResult(null);
        void changeRigSetup({ straight_line: 'clear' });
      }}
    />
  );
}

interface SetupPanelViewProps {
  snapshot: RigSetupSnapshot | null;
  saveFailed: boolean;
  unitSystem: UnitSystem;
  /** The live level and aim from the swing recorder. */
  aim?: CameraAimState;
  /** How the last tap on Set went. */
  straightResult?: StraightResult | null;
  onSetStraight?: () => void;
  onClearStraight?: () => void;
  /** The step to open, or the overview; left out, the first one that needs the player. */
  open?: SetupStepId | 'overview';
}

/** Setup, one thing at a time: five steps, and an overview of them all. */
export function SetupPanelView({ snapshot, ...rest }: SetupPanelViewProps) {
  const { t } = useI18n();
  if (snapshot === null) {
    return (
      <div className="panel setup">
        <PhoneHeader title={t('nav.setup')} />
        <div className="panel__body panel__body--empty">
          {rest.saveFailed ? t('setup.unavailable') : t('setup.loading')}
        </div>
      </div>
    );
  }
  return <SetupFlow snapshot={snapshot} {...rest} />;
}

function SetupFlow({
  snapshot,
  saveFailed,
  unitSystem,
  aim = NO_RECORDER,
  straightResult = null,
  onSetStraight = () => {},
  onClearStraight = () => {},
  open,
}: SetupPanelViewProps & { snapshot: RigSetupSnapshot }) {
  const { t } = useI18n();
  const [chosen, setChosen] = useState<SetupStepId | 'overview' | null>(open ?? null);
  const [part, setPart] = useState<RoomPart>(netTooClose(roomOf(snapshot)) ? 'net' : 'ball');
  const format = (metres: number) => formatRigDistance(metres, unitSystem);
  const steps = setupSteps(snapshot, aim, format, t);

  // Chosen once, on the recorder's first answer: a step must not turn into
  // another under the player's hands when it comes good.
  if (chosen === null && aim.kind !== 'loading') setChosen(firstStepNeeding(steps) ?? 'overview');
  const shown = chosen ?? 'overview';
  const error = saveFailed ? t('setup.saveFailed') : null;

  const tiles = steps.map((step) => (
    <StepTile key={step.id} step={step} current={step.id === shown} onOpen={() => setChosen(step.id)} />
  ));

  if (shown === 'overview') {
    return (
      <div className="panel setup setup--steps">
        <PhoneHeader title={t('nav.setup')} />
        <nav className="setup__tiles setup__overview" aria-label={t('nav.setup')}>
          {tiles}
        </nav>
        <section className="setup__room" aria-label={t('nav.setup')}>
          <RoomPicture
            room={roomOf(snapshot)}
            course={snapshot.active === 'course'}
            format={format}
            selected={null}
            onSelect={(tapped) => {
              setPart(tapped);
              setChosen('distances');
            }}
          >
            <div className="room__head">
              {error ? (
                <p className="room__text tone--bad" role="alert">
                  {error}
                </p>
              ) : (
                <h1 className="room__text">{t(overviewKey(steps, aim))}</h1>
              )}
              <InfoButton title={t('setup.distances')}>
                <p>{t('setup.infoRoom')}</p>
              </InfoButton>
            </div>
          </RoomPicture>
        </section>
      </div>
    );
  }

  const place = SETUP_STEPS.indexOf(shown);
  const next: SetupStepId | 'overview' = place + 1 < SETUP_STEPS.length ? SETUP_STEPS[place + 1] : 'overview';
  const chrome: StepChrome = {
    error,
    foot: (
      <>
        <button
          type="button"
          className="page__button"
          disabled={place === 0}
          onClick={() => setChosen(SETUP_STEPS[place - 1])}
        >
          {t('setup.previous')}
        </button>
        <button
          type="button"
          className={`page__button${shown === 'straight' && setIsNext(snapshot, aim) ? '' : ' page__button--primary'}`}
          onClick={() => setChosen(next)}
        >
          {t(next === 'overview' ? 'setup.finish' : 'setup.next')}
        </button>
      </>
    ),
  };
  const shared = { ...chrome, snapshot, unitSystem, aim };

  return (
    <div className="panel setup setup--steps">
      <PhoneHeader title={t('nav.setup')} />
      <h1 className="setup__hidden">{t('nav.setup')}</h1>
      <nav className="setup__tiles" aria-label={t('nav.setup')}>
        {tiles}
      </nav>
      {shown === 'place' ? <PlaceStep {...shared} /> : null}
      {shown === 'level' ? <LevelStep {...shared} /> : null}
      {shown === 'aim' ? <LiveAimStep {...chrome} aim={aim} onNewLine={() => setChosen('straight')} /> : null}
      {shown === 'distances' ? <DistancesStep {...shared} part={part} onPart={setPart} /> : null}
      {shown === 'straight' ? (
        <StraightStep {...shared} result={straightResult} onSet={onSetStraight} onClear={onClearStraight} />
      ) : null}
    </div>
  );
}
