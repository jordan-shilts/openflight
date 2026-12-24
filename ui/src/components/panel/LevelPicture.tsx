import { useI18n } from '../../i18n/useI18n';
import { bubbleOffset, LEVEL_GOOD_DEG, LEVEL_MAX_DEG, lowEdges, type LevelReading } from './squareLevel';

const CENTRE = { x: 160, y: 158 };
const VIAL = 62;
const BUBBLE = 15;
const TRAVEL = VIAL - BUBBLE - 3;
const HALF = { width: 130, height: 88 };

/** A bubble level on the monitor, from above with the ball in front, and an arrow at the edge to raise. */
export function LevelPicture({ reading }: { reading: LevelReading | null }) {
  const { t } = useI18n();
  const tilt = reading?.tilt ?? null;
  const bubble = tilt ? bubbleOffset(tilt) : null;
  const low = tilt ? lowEdges(tilt) : [];
  const raise = {
    x: CENTRE.x + (low.includes('left') ? -1 : low.includes('right') ? 1 : 0) * (HALF.width - 28),
    y: CENTRE.y + (low.includes('front') ? -1 : low.includes('back') ? 1 : 0) * (HALF.height - 26),
  };
  return (
    <svg className="setup-drawing level-picture" viewBox="0 0 320 256" aria-hidden="true">
      <path className="setup-drawing__line" d={`M${CENTRE.x} ${CENTRE.y - HALF.height}V26`} />
      <circle className="setup-drawing__ball" cx={CENTRE.x} cy="20" r="11" />
      <text x={CENTRE.x + 20} y="26" className="level-picture__name">
        {t('shots.colBall')}
      </text>
      <rect
        className="setup-drawing__monitor"
        x={CENTRE.x - HALF.width}
        y={CENTRE.y - HALF.height}
        width={2 * HALF.width}
        height={2 * HALF.height}
        rx="16"
      />
      <circle className="level-picture__vial" cx={CENTRE.x} cy={CENTRE.y} r={VIAL} />
      <circle
        className="level-picture__ring"
        cx={CENTRE.x}
        cy={CENTRE.y}
        r={BUBBLE + (TRAVEL * LEVEL_GOOD_DEG) / LEVEL_MAX_DEG + 2}
      />
      {bubble ? (
        <circle
          className={`level-picture__bubble tone--${reading?.tone}`}
          cx={CENTRE.x + bubble.x * TRAVEL}
          cy={CENTRE.y + bubble.y * TRAVEL}
          r={BUBBLE}
        />
      ) : null}
      {low.length > 0 ? (
        <g className="level-picture__raise" transform={`translate(${raise.x} ${raise.y})`}>
          <circle r="18" />
          <path d="M0 9V-8M-7 -1.5L0 -8.5L7 -1.5" />
        </g>
      ) : null}
    </svg>
  );
}
