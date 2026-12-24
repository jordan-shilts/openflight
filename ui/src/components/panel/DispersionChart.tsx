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

/** A ball whose side was not read: how far it went is all there is to draw. */
export interface DistanceOnly {
  key: string;
  carry: number;
  /** The launch was guessed too, so the distance is an estimate. */
  estimated: boolean;
}

export interface DispersionChartProps {
  landings: Landing[];
  /** Drawn hollow in a strip of their own, on the same distance scale. */
  distances?: DistanceOnly[];
  selectedKey?: string | null;
  unitSystem: UnitSystem;
  ariaLabel: string;
  /** For a width of `CHART_WIDTH`. */
  height?: number;
  /** Too small for words: no distances. */
  bare?: boolean;
  /** Balls of several clubs make no pattern. */
  mixed?: boolean;
}

export const CHART_WIDTH = 330;
export const CHART_HEIGHT = 230;
/** Never zooms in past this half-height in yards, so a tight group looks tight. */
const MIN_REACH = 9;
/** The same sideways, so a club hit on line looks it. */
const MIN_SIDE_REACH = 8;
/** Room around the balls. */
const MARGIN = 1.2;
/** Along the bottom, for how far left and right the lines are. */
const SIDE_LABELS = 28;
/** Beside the balls, for the distances. */
const DISTANCE_LABELS = 54;
const STRIP_WIDTH = 62;
/** Smaller dots past this many, so a long history is a shape instead of a white block. */
const STRIP_CROWD = 60;
/** 1.6 standard deviations hold most of a group without chasing its one wild shot. */
const PATTERN_SPREAD = 1.6;
const MIN_PATTERN_SHOTS = 3;

function spread(values: number[], center: number): number {
  return Math.sqrt(values.reduce((sum, value) => sum + (value - center) ** 2, 0) / values.length);
}

/** Places dots of the same distance beside each other instead of on top, from the strip's middle out. */
function stripPlaces(heights: number[], radius: number): number[] {
  const gap = radius * 2 + 1;
  const toEdge = Math.floor((STRIP_WIDTH / 2 - radius - 1) / gap);
  const columns = [0, ...Array.from({ length: toEdge }, (_, index) => [-(index + 1) * gap, (index + 1) * gap]).flat()];
  const places: number[] = heights.map(() => 0);
  const placed: number[] = [];
  const order = heights.map((_, index) => index).sort((a, b) => heights[a] - heights[b]);
  for (const index of order) {
    const free = columns.find((place) =>
      placed.every((other) => places[other] !== place || Math.abs(heights[other] - heights[index]) >= radius * 2)
    );
    places[index] = free ?? columns[placed.length % columns.length];
    placed.push(index);
  }
  return places;
}

/**
 * Where shots landed, from above: target straight up, zoomed to the balls, the
 * pattern around the middle shot. Left and right have their own larger scale,
 * marked along the bottom: chips and full shots with one club would otherwise
 * be a thin column of dots. Draw it only with at least one ball.
 */
export function DispersionChart({
  landings,
  distances = [],
  selectedKey = null,
  unitSystem,
  ariaLabel,
  height = CHART_HEIGHT,
  bare = false,
  mixed = false,
}: DispersionChartProps) {
  const carries = landings.map((landing) => landing.carry);
  const sides = landings.map((landing) => landing.side);
  const middleCarry = median(carries) ?? 0;
  const middleSide = median(sides) ?? 0;
  const hasPattern = !mixed && landings.length >= MIN_PATTERN_SHOTS;
  const patternCarry = hasPattern ? spread(carries, middleCarry) * PATTERN_SPREAD : 0;
  const patternSide = hasPattern ? spread(sides, middleSide) * PATTERN_SPREAD : 0;
  // The pattern can reach past every shot, so the chart makes room for both.
  const reached = [...carries, ...distances.map((ball) => ball.carry)];
  if (hasPattern) reached.push(middleCarry - patternCarry, middleCarry + patternCarry);
  const nearest = Math.min(...reached);
  const farthest = Math.max(...reached);
  const middle = (nearest + farthest) / 2;
  const widest = Math.max(0, ...sides.map(Math.abs), Math.abs(middleSide) + patternSide);
  const reach = Math.max(MIN_REACH, ((farthest - nearest) / 2) * MARGIN);
  const field = bare ? height : height - SIDE_LABELS;
  const scale = field / 2 / reach;
  const sideReach = Math.max(MIN_SIDE_REACH, widest * MARGIN);
  const left = bare ? 0 : DISTANCE_LABELS;
  const right = CHART_WIDTH - (distances.length > 0 ? STRIP_WIDTH : 0);
  const center = (left + right) / 2;
  const sideScale = (right - left) / 2 / sideReach;
  const x = (side: number) => center + side * sideScale;
  const y = (carry: number) => field / 2 - (carry - middle) * scale;

  const perYard = convertDistanceFromYards(1, unitSystem);
  const step = niceStep(reach * 2 * perYard, 4);
  const lines = axisTicks(Math.ceil(((middle + reach) * perYard) / step) * step, step)
    .map((label) => ({ label, at: y(label / perYard) }))
    .filter(({ label, at }) => label > 0 && at > 18 && at < field);
  const sideStep = niceStep(sideReach * perYard * 0.9, 2);
  const sideLines = [-sideStep, sideStep];

  const stripRadius = distances.length > STRIP_CROWD ? 2.4 : 4;
  const strip = stripPlaces(
    distances.map((ball) => y(ball.carry)),
    stripRadius
  );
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
      <path className="dispersion__target" d={`M${center} 0V${field}`} />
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
      {distances.length > 0 ? (
        <g className={`dispersion__strip${distances.length > STRIP_CROWD ? ' dispersion__strip--crowded' : ''}`}>
          <rect x={right} width={STRIP_WIDTH} height={height} />
          <text className="dispersion__strip-label" x={right + STRIP_WIDTH / 2} y={height - 9} textAnchor="middle">
            {t('session.noSide')}
          </text>
          {distances.map((ball, index) => (
            <circle
              key={ball.key}
              className={[
                'dispersion__distance',
                ball.estimated ? 'dispersion__distance--estimated' : '',
                ball.key === selectedKey ? 'dispersion__distance--selected' : '',
              ]
                .filter(Boolean)
                .join(' ')}
              cx={right + STRIP_WIDTH / 2 + strip[index]}
              cy={y(ball.carry)}
              r={ball.key === selectedKey ? 6 : stripRadius}
            />
          ))}
        </g>
      ) : null}
    </svg>
  );
}
