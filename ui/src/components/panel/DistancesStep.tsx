import { useState } from 'react';
import type { MessageKey } from '../../i18n/en';
import { useI18n } from '../../i18n/useI18n';
import { changeRigSetup, type RigSetupChange } from '../../services/rigSetup';
import type { RigSetupSnapshot } from '../../stores/useRigSetupStore';
import { formatRigDistance, rigDistanceStepMeters } from '../../utils/units';
import { InfoButton } from './InfoButton';
import { RigLength } from './RigLength';
import { DEFAULT_BALL_DISTANCE_M, netTooClose, RANGES, type RoomPart } from './roomLayout';
import { RoomPicture } from './RoomPicture';
import { DISTANCE_SOURCE_KEYS, roomOf, waitingForSwing } from './setupSteps';
import type { StepProps } from './SetupSteps';
import { Stepper } from './Stepper';

const NAMES: Record<RoomPart, MessageKey> = {
  ball: 'setup.ballDistance',
  net: 'setup.netDistance',
  height: 'setup.radarHeight',
};

const FROM_WHERE: Record<RoomPart, MessageKey> = {
  ball: 'setup.measureBall',
  net: 'setup.measureNet',
  height: 'setup.measureHeight',
};

/** The swings the camera learns the ball's size from: the server's MIN_SCALE_SAMPLES. */
const SWINGS_TO_LEARN = 3;

const changeOf = (part: RoomPart, metres: number): RigSetupChange => {
  if (part === 'ball') return { ball_distance_m: metres };
  return part === 'net' ? { net_distance_m: metres } : { radar_height_m: metres };
};

/**
 * The change that puts a part back as it is now. The server brings back what the
 * camera had learned at that ball distance too.
 */
function putsBack(part: RoomPart, snapshot: RigSetupSnapshot): RigSetupChange {
  const setup = snapshot.active;
  const { ball_distance_m, auto_distance, net_enabled, net_distance_m } = snapshot.setups[setup];
  if (part === 'height') return { radar_height_m: snapshot.radar_height_m };
  if (part === 'net') return { setup, net_enabled, net_distance_m };
  return { setup, ball_distance_m, auto_distance };
}

interface DistancesStepProps extends StepProps {
  /** The part being set, or none: then all three are only shown. */
  part: RoomPart | null;
  onPart: (part: RoomPart | null) => void;
}

/** The three distances, set on the picture itself: drag a part, or tap it for minus and plus. */
export function DistancesStep({ snapshot, unitSystem, error, part, onPart }: DistancesStepProps) {
  const { t } = useI18n();
  const [preview, setPreview] = useState<{ part: RoomPart; metres: number } | null>(null);
  const [undo, setUndo] = useState<Partial<Record<RoomPart, RigSetupChange>>>({});
  const setup = snapshot.setups[snapshot.active];
  const isCourse = snapshot.active === 'course';
  const room = roomOf(snapshot);
  const shown = preview ? { ...room, [preview.part]: preview.metres } : room;
  const step = rigDistanceStepMeters(unitSystem);
  const format = (metres: number) => formatRigDistance(metres, unitSystem);

  const showPreview = (moved: RoomPart, metres: number | null) =>
    setPreview(metres === null ? null : { part: moved, metres });
  /** Undo goes back to how the part was before its first change here. */
  const change = async (changed: RoomPart, wanted: RigSetupChange) => {
    const back = putsBack(changed, snapshot);
    const saved = await changeRigSetup({ setup: snapshot.active, ...wanted });
    if (saved) setUndo((before) => (changed in before ? before : { ...before, [changed]: back }));
    setPreview(null);
  };
  const back = part === null ? null : undo[part];
  const takeBack = async () => {
    if (!back || part === null || !(await changeRigSetup(back))) return;
    setUndo((before) => {
      const rest = { ...before };
      delete rest[part];
      return rest;
    });
  };

  const source = t(
    waitingForSwing(snapshot) ? 'setup.sourceWaiting' : DISTANCE_SOURCE_KEYS[snapshot.effective.distance_source]
  );
  /** Letting go here makes the camera learn the ball's size again: swings hit at one place do not hold for another. */
  const relearns =
    preview?.part === 'ball' &&
    !isCourse &&
    preview.metres !== setup.ball_distance_m &&
    snapshot.scale_samples_needed < SWINGS_TO_LEARN;
  /** The words under a number: where it is measured from, or what is still to do. */
  const words = (of: RoomPart): string => {
    if (of === 'net' && netTooClose(shown)) return t('setup.netTooClose');
    if (of !== 'ball') return t(FROM_WHERE[of]);
    if (relearns) return t('setup.hintRelearns');
    if (!isCourse && setup.ball_distance_m === null) return t('setup.hintTapeOnce');
    if (part !== 'ball') return shown.ball === null ? source : t(FROM_WHERE.ball);
    if (!snapshot.camera_ready && (!isCourse || setup.auto_distance)) {
      return t('setup.hintTeachCamera', { count: snapshot.scale_samples_needed });
    }
    return `${t(FROM_WHERE.ball)} · ${source}`;
  };

  const number = (of: RoomPart) => {
    const name = t(NAMES[of]);
    const value = shown[of];
    const isOff = of === 'net' && value === null;
    const text = isOff ? t('setup.off') : value === null ? '—' : format(value);
    const isBad = of === 'net' && netTooClose(shown);
    const small = (
      <span className={`room__words${isBad ? ' room__words--bad' : ''}`} role={part === of ? 'status' : undefined}>
        {words(of)}
      </span>
    );
    if (part !== of) {
      return (
        <button type="button" className="room__pick" aria-label={`${name}: ${text}`} onClick={() => onPart(of)}>
          <RigLength text={text} />
          {small}
        </button>
      );
    }
    return (
      <>
        {isOff ? (
          <RigLength text={text} />
        ) : (
          <Stepper
            name={name}
            decreaseLabel={t('setup.decrease', { name })}
            increaseLabel={t('setup.increase', { name })}
            {...RANGES[of]}
            step={step}
            format={(metres) => <RigLength text={format(metres)} />}
            start={DEFAULT_BALL_DISTANCE_M}
            value={value}
            onPreview={(metres) => showPreview(of, metres)}
            onCommit={(metres) => change(of, changeOf(of, metres))}
          />
        )}
        {small}
      </>
    );
  };

  const toggle = (name: string, on: boolean, onClick: () => void) => (
    <button type="button" className="room__button room__toggle" aria-pressed={on} onClick={onClick}>
      {name}
      <span className="room__switch" aria-hidden="true" />
    </button>
  );

  return (
    <section className="setup__room" aria-label={t('setup.distances')}>
      <RoomPicture
        room={shown}
        course={isCourse}
        step={step}
        selected={part}
        onSelect={onPart}
        onPreview={showPreview}
        onDrop={(dropped, metres) => void change(dropped, changeOf(dropped, metres))}
        number={number}
      >
        <div className="room__tools">
          {error ? (
            <p className="room__error" role="alert">
              {error}
            </p>
          ) : null}
          {back ? (
            <button type="button" className="room__button" onClick={() => void takeBack()}>
              {t('setup.undo')}
            </button>
          ) : null}
          {part === 'net'
            ? toggle(t('setup.net'), setup.net_enabled, () => void change('net', { net_enabled: !setup.net_enabled }))
            : null}
          {part === 'ball' && isCourse
            ? toggle(t('setup.auto'), setup.auto_distance, () => void change('ball', { auto_distance: true }))
            : null}
        </div>
        <div className="room__info">
          <InfoButton title={t('setup.distances')}>
            <p>{t('setup.infoRoom')}</p>
            <p>{t('setup.infoDistances')}</p>
          </InfoButton>
        </div>
      </RoomPicture>
    </section>
  );
}
