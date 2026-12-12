import { useI18n } from '../../i18n/useI18n';
import type { CameraAimState } from '../../services/cameraAim';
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
  if (line === null) return null;
  return (
    <section className="square-level" aria-label={t('square.title')}>
      <span className="square-level__title">{t('square.title')}</span>
      <span className={`square-level__line square-level__line--${line.tone}`} role="status" aria-live="polite">
        {line.text}
      </span>
      {aim.kind === 'report' ? <span className="square-level__level">{levelLine(aim.report.level, t)}</span> : null}
    </section>
  );
}
