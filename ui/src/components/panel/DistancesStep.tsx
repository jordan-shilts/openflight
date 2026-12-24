import { useState } from 'react';
import { useI18n } from '../../i18n/useI18n';
import { changeRigSetup, type RigSetupChange } from '../../services/rigSetup';
import type { RigSetupSnapshot } from '../../stores/useRigSetupStore';
import type { MessageKey } from '../../i18n/en';
import { formatRigDistance, rigDistanceStepMeters } from '../../utils/units';
import { InfoButton } from './InfoButton';
import { DEFAULT_BALL_DISTANCE_M, netTooClose, type RoomPart } from './roomLayout';
import { RoomPicture } from './RoomPicture';
import { DISTANCE_SOURCE_KEYS, roomOf, waitingForSwing } from './setupSteps';
import type { StepProps } from './SetupSteps';
import { Stepper } from './Stepper';

// Friendly limits. The server has the final say on what it accepts.
const RANGES: Record<RoomPart, { min: number; max: number }> = {
  ball: { min: 0.6, max: 6 },
  net: { min: 1, max: 15 },
  height: { min: 0.02, max: 1.5 },
};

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

const changeOf = (part: RoomPart, metres: number): RigSetupChange => {
  if (part === 'ball') return { ball_distance_m: metres };
  return part === 'net' ? { net_distance_m: metres } : { radar_height_m: metres };
};

/** The change that puts a part back as it is now; null when there is nothing to go back to. */
function putsBack(part: RoomPart, snapshot: RigSetupSnapshot): RigSetupChange | null {
  const setup = snapshot.active;
  const values = snapshot.setups[setup];
  if (part === 'height') return { radar_height_m: snapshot.radar_height_m };
  if (part === 'net') return { setup, net_enabled: values.net_enabled, net_distance_m: values.net_distance_m };
  const byHand = values.ball_distance_m === null ? {} : { ball_distance_m: values.ball_distance_m };
  // On the course, back to Auto; a distance typed before it comes back too.
  if (setup === 'course' && values.auto_distance) return { setup, ...byHand, auto_distance: true };
  return values.ball_distance_m === null ? null : { setup, ...byHand };
}

interface DistancesStepProps extends StepProps {
  part: RoomPart;
  onPart: (part: RoomPart) => void;
}

/** The distances, set on the picture itself: tap a part, then drag it or use minus and plus. */
export function DistancesStep({ snapshot, unitSystem, error, foot, part, onPart }: DistancesStepProps) {
  const { t } = useI18n();
  const [preview, setPreview] = useState<{ part: RoomPart; metres: number } | null>(null);
  const [undo, setUndo] = useState<Partial<Record<RoomPart, RigSetupChange | null>>>({});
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
  const back = undo[part];
  const takeBack = async () => {
    if (!back || !(await changeRigSetup(back))) return;
    setUndo((before) => {
      const rest = { ...before };
      delete rest[part];
      return rest;
    });
  };

  let hint: string | null = null;
  if (netTooClose(shown)) {
    hint = t('setup.netTooClose');
  } else if (part === 'ball' && !isCourse && setup.ball_distance_m === null) {
    hint = t('setup.hintTapeOnce');
  } else if (part === 'ball' && !snapshot.camera_ready && (!isCourse || setup.auto_distance)) {
    hint = t('setup.hintTeachCamera', { count: snapshot.scale_samples_needed });
  }
  const words = error ?? hint ?? t(FROM_WHERE[part]);
  const name = t(NAMES[part]);
  const source = waitingForSwing(snapshot)
    ? 'setup.sourceWaiting'
    : DISTANCE_SOURCE_KEYS[snapshot.effective.distance_source];
  const isOff = part === 'net' && !setup.net_enabled;

  return (
    <section className="setup-room" aria-label={t('setup.distances')}>
      <div className="setup__room">
        <RoomPicture
          room={shown}
          course={isCourse}
          format={format}
          selected={part}
          onSelect={onPart}
          drag={{
            step,
            ranges: RANGES,
            onPreview: showPreview,
            onDrop: (dropped, metres) => void change(dropped, changeOf(dropped, metres)),
          }}
        >
          <div className="room__head">
            <span
              className={`room__text${error || netTooClose(shown) ? ' tone--bad' : ''}`}
              role={error ? 'alert' : 'status'}
            >
              {words}
            </span>
            <InfoButton title={t('setup.distances')}>
              <p>{t('setup.infoRoom')}</p>
              <p>{t('setup.infoDistances')}</p>
            </InfoButton>
          </div>
        </RoomPicture>
      </div>
      <div className="setup-room__bar">
        <div className="distance-row">
          <span className="distance-row__name">
            {name}
            {part === 'ball' ? <small className="distance-row__source">{t(source)}</small> : null}
            <small className="distance-row__words">{words}</small>
          </span>
          {part === 'ball' && isCourse ? (
            <button
              type="button"
              className="distance-row__switch"
              aria-pressed={setup.auto_distance}
              onClick={() => void change('ball', { auto_distance: true })}
            >
              {t('setup.auto')}
            </button>
          ) : null}
          {part === 'net' ? (
            <button
              type="button"
              className="distance-row__switch"
              aria-label={t('setup.net')}
              aria-pressed={setup.net_enabled}
              onClick={() => void change('net', { net_enabled: !setup.net_enabled })}
            >
              {t(setup.net_enabled ? 'setup.on' : 'setup.off')}
            </button>
          ) : null}
          {isOff ? null : (
            <Stepper
              key={part}
              name={name}
              decreaseLabel={t('setup.decrease', { name })}
              increaseLabel={t('setup.increase', { name })}
              {...RANGES[part]}
              step={step}
              format={format}
              start={DEFAULT_BALL_DISTANCE_M}
              value={shown[part]}
              onPreview={(metres) => showPreview(part, metres)}
              onCommit={(metres) => change(part, changeOf(part, metres))}
            />
          )}
          <button
            type="button"
            className="page__button distance-row__undo"
            disabled={!back}
            onClick={() => void takeBack()}
          >
            {t('setup.undo')}
          </button>
        </div>
        <div className="setup-step__foot">{foot}</div>
      </div>
    </section>
  );
}
