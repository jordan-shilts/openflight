import type { UnitSystem } from '../../utils/units';
import { convertDistanceFromYards, getDistanceUnit } from '../../utils/units';
import { axisTicks, niceStep } from './flightChart';
import { median } from './shotPool';

export interface Landing {
  key: string;
  carry: number;
  side: number;
}

export interface DispersionChartProps {
  landings: Landing[];
  selectedKey?: string | null;
  unitSystem: UnitSystem;
  ariaLabel: string;
  /** For a width of `CHART_WIDTH`. */
  height?: number;
}

export const CHART_WIDTH = 330;
export const CHART_HEIGHT = 230;
/** Never zooms in past this half-height in yards, so a tight group looks tight. */
const MIN_REACH = 9;
/** 1.6 standard deviations hold most of a group without chasing its one wild shot. */
const PATTERN_SPREAD = 1.6;
const MIN_PATTERN_SHOTS = 3;

function spread(values: number[], center: number): number {
  return Math.sqrt(values.reduce((sum, value) => sum + (value - center) ** 2, 0) / values.length);
}

/**
 * Where shots landed, from above: target straight up, the same scale both ways,
 * the pattern around the middle shot. Draw it only with at least one landing.
 */
export function DispersionChart({
  landings,
  selectedKey = null,
  unitSystem,
  ariaLabel,
  height = CHART_HEIGHT,
}: DispersionChartProps) {
  const carries = landings.map((landing) => landing.carry);
  const sides = landings.map((landing) => landing.side);
  const middleCarry = median(carries) ?? 0;
  const middleSide = median(sides) ?? 0;
  const hasPattern = landings.length >= MIN_PATTERN_SHOTS;
  const patternCarry = hasPattern ? spread(carries, middleCarry) * PATTERN_SPREAD : 0;
  const patternSide = hasPattern ? spread(sides, middleSide) * PATTERN_SPREAD : 0;
  // The pattern can reach past every shot, so the chart makes room for both.
  const nearest = Math.min(...carries, middleCarry - patternCarry);
  const farthest = Math.max(...carries, middleCarry + patternCarry);
  const middle = (nearest + farthest) / 2;
  const widest = Math.max(...sides.map(Math.abs), Math.abs(middleSide) + patternSide);
  const reach = Math.max(MIN_REACH, ((farthest - nearest) / 2) * 1.3, ((widest * height) / CHART_WIDTH) * 1.2);
  const scale = height / 2 / reach;
  const x = (side: number) => CHART_WIDTH / 2 + side * scale;
  const y = (carry: number) => height / 2 - (carry - middle) * scale;

  const perYard = convertDistanceFromYards(1, unitSystem);
  const step = niceStep(reach * 2 * perYard, 4);
  const lines = axisTicks(Math.ceil(((middle + reach) * perYard) / step) * step, step)
    .map((label) => ({ label, at: y(label / perYard) }))
    .filter(({ label, at }) => label > 0 && at > 18 && at < height - 6);

  const selectedLast = [...landings].sort((a, b) => Number(a.key === selectedKey) - Number(b.key === selectedKey));

  return (
    <svg className="dispersion" viewBox={`0 0 ${CHART_WIDTH} ${height}`} role="img" aria-label={ariaLabel}>
      <rect className="dispersion__turf" width={CHART_WIDTH} height={height} />
      {lines.map(({ label, at }, index) => (
        <g key={label}>
          <path className="dispersion__line" d={`M0 ${at}H${CHART_WIDTH}`} />
          <text className="dispersion__label" x="7" y={at - 5}>
            {index === lines.length - 1 ? `${label} ${getDistanceUnit(unitSystem)}` : label}
          </text>
        </g>
      ))}
      <path className="dispersion__target" d={`M${CHART_WIDTH / 2} 0V${height}`} />
      {hasPattern ? (
        <ellipse
          className="dispersion__pattern"
          cx={x(middleSide)}
          cy={y(middleCarry)}
          rx={patternSide * scale}
          ry={patternCarry * scale}
        />
      ) : null}
      {selectedLast.map((landing) => (
        <circle
          key={landing.key}
          className={landing.key === selectedKey ? 'dispersion__shot dispersion__shot--selected' : 'dispersion__shot'}
          cx={x(landing.side)}
          cy={y(landing.carry)}
          r={landing.key === selectedKey ? 8 : 5}
        />
      ))}
    </svg>
  );
}
