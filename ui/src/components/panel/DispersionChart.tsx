import { t } from '../../i18n';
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
  /** Too small for words: no distances. */
  bare?: boolean;
}

export const CHART_WIDTH = 330;
export const CHART_HEIGHT = 230;
/** Never zooms in past this half-height in yards, so a tight group looks tight. */
const MIN_REACH = 9;
/** The same sideways: a chip a yard off line is on line. */
const MIN_SIDE_REACH = 6;
/** Sideways is drawn this much larger than distance at most, so a straight club does not look wild. */
const MAX_STRETCH = 4;
/** Room around the balls. */
const MARGIN = 1.2;
/** Along the bottom, for how far left and right the lines are. */
const SIDE_LABELS = 28;
/** 1.6 standard deviations hold most of a group without chasing its one wild shot. */
const PATTERN_SPREAD = 1.6;
const MIN_PATTERN_SHOTS = 3;

function spread(values: number[], center: number): number {
  return Math.sqrt(values.reduce((sum, value) => sum + (value - center) ** 2, 0) / values.length);
}

/**
 * Where shots landed, from above: target straight up, zoomed to the balls, the
 * pattern around the middle shot. Left and right have their own larger scale,
 * marked along the bottom: chips and full shots with one club would otherwise
 * be a thin column of dots. Draw it only with at least one landing.
 */
export function DispersionChart({
  landings,
  selectedKey = null,
  unitSystem,
  ariaLabel,
  height = CHART_HEIGHT,
  bare = false,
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
  const reach = Math.max(MIN_REACH, ((farthest - nearest) / 2) * MARGIN);
  const field = bare ? height : height - SIDE_LABELS;
  const scale = field / 2 / reach;
  const sideReach = Math.max(MIN_SIDE_REACH, widest * MARGIN, CHART_WIDTH / 2 / (scale * MAX_STRETCH));
  const sideScale = CHART_WIDTH / 2 / sideReach;
  const x = (side: number) => CHART_WIDTH / 2 + side * sideScale;
  const y = (carry: number) => field / 2 - (carry - middle) * scale;

  const perYard = convertDistanceFromYards(1, unitSystem);
  const step = niceStep(reach * 2 * perYard, 4);
  const lines = axisTicks(Math.ceil(((middle + reach) * perYard) / step) * step, step)
    .map((label) => ({ label, at: y(label / perYard) }))
    .filter(({ label, at }) => label > 0 && at > 18 && at < field);
  const sideStep = niceStep(sideReach * perYard * 0.9, 2);
  const sideLines = [-sideStep, sideStep];

  const selectedLast = [...landings].sort((a, b) => Number(a.key === selectedKey) - Number(b.key === selectedKey));

  return (
    <svg className="dispersion" viewBox={`0 0 ${CHART_WIDTH} ${height}`} role="img" aria-label={ariaLabel}>
      <rect className="dispersion__turf" width={CHART_WIDTH} height={height} />
      {lines.map(({ label, at }, index) => (
        <g key={label}>
          <path className="dispersion__line" d={`M0 ${at}H${CHART_WIDTH}`} />
          {bare ? null : (
            <text className="dispersion__label" x="7" y={at - 5}>
              {index === lines.length - 1 ? `${label} ${getDistanceUnit(unitSystem)}` : label}
            </text>
          )}
        </g>
      ))}
      {sideLines.map((label) => {
        const at = x(label / perYard);
        return (
          <g key={label}>
            <path className="dispersion__line" d={`M${at} 0V${field}`} />
            {bare ? null : (
              <text className="dispersion__label" x={at} y={height - 9} textAnchor="middle">
                {`${Math.abs(label)} ${t(label > 0 ? 'flight.rightShort' : 'flight.leftShort')}`}
              </text>
            )}
          </g>
        );
      })}
      <path className="dispersion__target" d={`M${CHART_WIDTH / 2} 0V${field}`} />
      {hasPattern ? (
        <ellipse
          className="dispersion__pattern"
          cx={x(middleSide)}
          cy={y(middleCarry)}
          rx={patternSide * sideScale}
          ry={patternCarry * scale}
        />
      ) : null}
      {selectedLast.map((landing) => (
        <circle
          key={landing.key}
          className={landing.key === selectedKey ? 'dispersion__shot dispersion__shot--selected' : 'dispersion__shot'}
          cx={x(landing.side)}
          cy={y(landing.carry)}
          r={(landing.key === selectedKey ? 9 : 6.5) * (bare ? 1.6 : 1)}
        />
      ))}
    </svg>
  );
}
