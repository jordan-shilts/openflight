import { useI18n } from '../../i18n/useI18n';
import { useState } from 'react';
import { setBallLine, type CameraAimState } from '../../services/cameraAim';
import { useCameraPicture } from '../../services/cameraPicture';
import { AimPicture } from './AimPicture';
import { levelLine, squareLine } from './squareLevel';

interface SquareLevelCardProps {
  aim: CameraAimState;
}

/** The card with the camera's picture kept live beside it, for as long as Setup is open. */
export function LiveSquareLevelCard({ aim }: SquareLevelCardProps) {
  const picture = useCameraPicture(aim.kind === 'report');
  return <SquareLevelCard aim={aim} picture={picture} />;
}

/**
 * Setup's "Square & level": one big line for how square the monitor stands
 * to the target line (green, amber, red), one for how level it is. Read from
 * the mat, so nothing else, and no number twice. Beside it, the live camera
 * picture with the line to meet, so the monitor can be lined up by eye.
 */
export function SquareLevelCard({ aim, picture = null }: SquareLevelCardProps & { picture?: string | null }) {
  const { t } = useI18n();
  const line = squareLine(aim, t);
  const [asked, setAsked] = useState<boolean | null>(null);
  if (line === null) return null;
  const ballLineOn = aim.kind === 'report' ? (asked ?? Boolean(aim.report.ball_line)) : null;
  return (
    <section className="square-level" aria-label={t('square.title')}>
      {aim.kind === 'report' && picture !== null ? (
        <AimPicture src={picture} view={aim.report.view ?? null} tone={line.tone} />
      ) : null}
      <div className="square-level__reading">
        <span className="square-level__title">{t('square.title')}</span>
        <span className={`square-level__line square-level__line--${line.tone}`} role="status" aria-live="polite">
          {line.text}
        </span>
        {aim.kind === 'report' ? <span className="square-level__level">{levelLine(aim.report.level, t)}</span> : null}
        {ballLineOn !== null ? (
          <button
            type="button"
            className="setup-panel__button square-level__ball-line"
            aria-pressed={ballLineOn}
            onClick={() => {
              const next = !ballLineOn;
              setAsked(next);
              void setBallLine(next).then((ok) => {
                if (!ok) setAsked(null);
              });
            }}
          >
            {t(ballLineOn ? 'square.ballLineOn' : 'square.ballLineOff')}
          </button>
        ) : null}
      </div>
    </section>
  );
}
