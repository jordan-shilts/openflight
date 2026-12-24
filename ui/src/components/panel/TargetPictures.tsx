import type { CSSProperties } from 'react';
import { useI18n } from '../../i18n/useI18n';
import type { UnitSystem } from '../../utils/units';
import {
  roundTarget,
  spotOnFace,
  TARGET_LIMITS,
  toYards,
  type ClubCarry,
  type TargetBall,
  type TargetRange,
} from './targetGame';

const FACE_RINGS = [100, 75, 50, 25] as const;
const LINE_STEP = 50;

const percent = (yards: number) => `${(yards / TARGET_LIMITS.max) * 100}%`;

/** The practice range from the side: where the flags can come out, and how far the player's clubs go. */
export function RangePicture({
  range,
  carries,
  unitSystem,
}: {
  range: TargetRange;
  carries: ClubCarry[];
  unitSystem: UnitSystem;
}) {
  const { t } = useI18n();
  const end = roundTarget(TARGET_LIMITS.max, unitSystem);
  const lines = Array.from({ length: Math.ceil(end / LINE_STEP) - 1 }, (_, index) => (index + 1) * LINE_STEP);
  return (
    <div className="target-range" aria-hidden="true">
      <span
        className="target-range__band"
        style={{ left: percent(range.min), width: percent(range.max - range.min) } as CSSProperties}
      />
      {lines.map((shown) => (
        <span key={shown} className="target-range__line" style={{ left: percent(toYards(shown, unitSystem)) }}>
          {shown}
        </span>
      ))}
      {[range.min, range.max].map((yards, index) => (
        <svg key={index} className="target-range__flag" style={{ left: percent(yards) }} viewBox="0 0 24 60">
          <path className="practice-art__pole" d="M3 60V2" />
          <path className="practice-art__flag" d="M3 2l20 8-20 8z" />
        </svg>
      ))}
      {carries.map(({ club, carry }) => (
        <span key={club} className="target-range__club" style={{ left: percent(Math.min(carry, TARGET_LIMITS.max)) }} />
      ))}
      {carries.length > 0 ? (
        <span className="target-range__key">
          <i /> {t('targets.yourClubs')}
        </span>
      ) : null}
    </div>
  );
}

/** The scoring as a target: 100 in the middle, 0 at the edge, and where each ball of a game landed. */
export function TargetFace({ balls = [] }: { balls?: TargetBall[] }) {
  const { t } = useI18n();
  return (
    <svg className="target-face" viewBox="-108 -108 216 224" role="img" aria-label={t('targets.face')}>
      {[...FACE_RINGS].reverse().map((points) => (
        <circle
          key={points}
          className={`target-face__ring target-face__ring--${points}`}
          r={Math.max(100 - points + 25, 25)}
        />
      ))}
      {/* The balls need the room more than the numbers do. */}
      {balls.length === 0 ? (
        <>
          {[75, 50, 25, 0].map((points) => (
            <text
              key={points}
              className={`target-face__points${points === 0 ? ' target-face__points--edge' : ''}`}
              y={100 - points + 13}
            >
              {points}
            </text>
          ))}
          <text className="target-face__points target-face__points--middle" y="7">
            100
          </text>
        </>
      ) : null}
      {balls.map((ball, index) => {
        const { x, y } = spotOnFace(ball);
        return (
          <circle
            key={index}
            className={`target-face__ball${ball.side_yards === null ? ' target-face__ball--no-side' : ''}`}
            cx={x * 100}
            cy={y * 100}
            r="6"
          />
        );
      })}
    </svg>
  );
}
