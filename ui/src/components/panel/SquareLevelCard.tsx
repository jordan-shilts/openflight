import { useI18n } from '../../i18n/useI18n';
import { useState } from 'react';
import { setBallLine, type CameraAimState } from '../../services/cameraAim';
import { levelLine, squareLine } from './squareLevel';

interface SquareLevelCardProps {
  aim: CameraAimState;
}

/**
 * Setup's "Square & level": one big line for how square the monitor stands
 * to the target line (green, amber, red), one for how level it is. Read from
 * the mat, so nothing else, and no number twice.
 */
export function SquareLevelCard({ aim }: SquareLevelCardProps) {
  const { t } = useI18n();
  const line = squareLine(aim, t);
  const [asked, setAsked] = useState<boolean | null>(null);
  if (line === null) return null;
  const ballLineOn = aim.kind === 'report' ? (asked ?? Boolean(aim.report.ball_line)) : null;
  return (
    <section className="square-level" aria-label={t('square.title')}>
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
    </section>
  );
}
