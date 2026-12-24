import { useEffect, useState } from 'react';
import { useI18n } from '../../i18n/useI18n';
import { useCameraAim, type CameraAimState } from '../../services/cameraAim';
import { changeRigSetup, refreshRigSetup, setStraightLine } from '../../services/rigSetup';
import { useUnitPreference } from '../../state/useUnitPreference';
import { useRigSetupStore, type RigSetupSnapshot, type StraightResult } from '../../stores/useRigSetupStore';
import { formatRigDistance, type UnitSystem } from '../../utils/units';
import { PhoneHeader } from '../phone/PhoneHeader';
import { LiveAimStep } from './AimStep';
import { DistancesStep } from './DistancesStep';
import { netTooClose, type RoomPart } from './roomLayout';
import { LevelStep, PlaceStep, StraightStep } from './SetupSteps';
import { firstStepNeeding, overviewKey, roomOf, setupSteps, waitingForSwing, type SetupStepId } from './setupSteps';
import { StepTile } from './StepTile';
import './SetupPanel.css';

/** What Setup puts on every step. */
export interface StepChrome {
  /** A change the kiosk did not take. */
  error: string | null;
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
  /** The step to open; left out, the first one that needs the player, else the room. */
  open?: SetupStepId;
  /** The part of the room in hand when it opens. */
  openPart?: RoomPart;
}

/** Setup: five steps along the top and the open one under them. The room with its distances is the one to rest on. */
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
  openPart,
}: SetupPanelViewProps & { snapshot: RigSetupSnapshot }) {
  const { t } = useI18n();
  const [chosen, setChosen] = useState<SetupStepId | null>(open ?? null);
  const room = roomOf(snapshot);
  // In hand from the start only when it is what needs the player.
  const [part, setPart] = useState<RoomPart | null>(
    openPart ?? (netTooClose(room) ? 'net' : room.ball === null && !waitingForSwing(snapshot) ? 'ball' : null)
  );
  const format = (metres: number) => formatRigDistance(metres, unitSystem);
  const steps = setupSteps(snapshot, aim, format, t);

  // Chosen once, on the recorder's first answer: a step must not turn into
  // another under the player's hands when it comes good.
  if (chosen === null && aim.kind !== 'loading') setChosen(firstStepNeeding(steps) ?? 'distances');
  const shown = chosen ?? 'distances';
  const shared = { error: saveFailed ? t('setup.saveFailed') : null, snapshot, unitSystem, aim };

  const openStep = (id: SetupStepId) => {
    // Its tile again: put down what is in hand.
    if (id === 'distances' && shown === 'distances') setPart(null);
    setChosen(id);
  };

  return (
    <div className={`panel setup${shown === 'distances' ? ' setup--room' : ''}`}>
      <PhoneHeader title={t('nav.setup')} />
      <h1 className="setup__hidden">
        {t('nav.setup')}: {t(overviewKey(steps, aim))}
      </h1>
      <nav className="setup__tiles" aria-label={t('nav.setup')}>
        {steps.map((step) => (
          <StepTile key={step.id} step={step} current={step.id === shown} onOpen={() => openStep(step.id)} />
        ))}
      </nav>
      {shown === 'place' ? <PlaceStep {...shared} /> : null}
      {shown === 'level' ? <LevelStep {...shared} /> : null}
      {shown === 'aim' ? <LiveAimStep error={shared.error} aim={aim} onNewLine={() => setChosen('straight')} /> : null}
      {shown === 'distances' ? <DistancesStep {...shared} part={part} onPart={setPart} /> : null}
      {shown === 'straight' ? (
        <StraightStep {...shared} result={straightResult} onSet={onSetStraight} onClear={onClearStraight} />
      ) : null}
    </div>
  );
}
