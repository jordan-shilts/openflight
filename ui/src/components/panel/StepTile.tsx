import { useI18n } from '../../i18n/useI18n';
import { SETUP_STEPS, STEP_NAMES, type SetupStep } from './setupSteps';

interface StepTileProps {
  step: SetupStep;
  current: boolean;
  onOpen: () => void;
}

/** One step: its number (a tick once done), its name and its value. */
export function StepTile({ step, current, onOpen }: StepTileProps) {
  const { t } = useI18n();
  const { id, status, value } = step;
  return (
    <button
      type="button"
      className={`step-tile step-tile--${status}`}
      aria-current={current ? 'step' : undefined}
      onClick={onOpen}
    >
      <span className="step-tile__mark" aria-hidden="true">
        {status === 'done' ? (
          <svg viewBox="0 0 24 24">
            <path d="M5 12.5l4.5 4.5L19 7.5" />
          </svg>
        ) : (
          SETUP_STEPS.indexOf(id) + 1
        )}
      </span>
      <span className="step-tile__words">
        <strong>{t(STEP_NAMES[id])}</strong>
        <span className="step-tile__value">{value}</span>
      </span>
      {status === 'done' || status === 'needs' ? (
        <span className="setup__hidden">{t(status === 'done' ? 'setup.stateDone' : 'setup.stateNeeds')}</span>
      ) : null}
    </button>
  );
}
