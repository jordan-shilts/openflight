import { useI18n } from '../../i18n/useI18n';
import type { CameraAimView } from '../../services/cameraAim';
import { pictureHint, type SquareTone } from './squareLevel';

interface AimPictureProps {
  /** The newest camera picture (an object URL). */
  src: string;
  view: CameraAimView | null;
  /** The card's colour, so the line turns green when the words do. */
  tone: SquareTone;
}

const points = (line: [number, number][]) => line.map(([x, y]) => `${x},${y}`).join(' ');

/** A resting ball is a few pixels wide: ring it with room to see the ball inside. */
const BALL_RING_MIN_RADIUS = 12;

/**
 * The live camera picture with the line to meet (dashed) and where things are
 * now (solid, and a ring on the spot taken for the ball).
 */
export function AimPicture({ src, view, tone }: AimPictureProps) {
  const { t } = useI18n();
  const hint = pictureHint(view, tone, t);
  return (
    <figure className="aim-picture">
      <div className="aim-picture__frame">
        <img src={src} alt={t('square.picture')} draggable={false} />
        {view ? (
          <svg
            className={`aim-picture__overlay square-level__line--${tone}`}
            viewBox={`0 0 ${view.width} ${view.height}`}
            aria-hidden="true"
          >
            {view.line ? <polyline points={points(view.line)} /> : null}
            {view.guide ? <polyline className="aim-picture__guide" points={points(view.guide)} /> : null}
            {view.ball ? (
              <circle cx={view.ball.x} cy={view.ball.y} r={Math.max(view.ball.diameter, BALL_RING_MIN_RADIUS)} />
            ) : null}
          </svg>
        ) : null}
      </div>
      {hint ? <figcaption className="aim-picture__hint">{hint}</figcaption> : null}
    </figure>
  );
}
