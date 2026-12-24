import { useMemo, useRef, type ReactNode } from 'react';
import type { Shot } from '../../types/shot';
import { getDisplayCarryYards } from '../../types/shot';
import { useChartSize, useFlightTime, type ChartSize } from '../../hooks/useFlightPlayback';
import { useI18n } from '../../i18n/useI18n';
import type { UnitSystem } from '../../utils/units';
import { convertHeightFromFeet, formatDistance, getDistanceUnit, getHeightUnit } from '../../utils/units';
import { apexPoint, flownBy, toFlightPoints, type FlightPoint } from './flightChart';
import { levelView, pixelsPerFoot, project } from './rangeDrawing';
import { carryProvenance, isLoose } from './provenance';
import './FlightCard.css';

interface FlightCardProps {
  shot: Shot;
  /** Play the flight once on mount; otherwise draw it landed. */
  animate: boolean;
  unitSystem: UnitSystem;
  /** Beside the facts, for a button. */
  children?: ReactNode;
}

/** Used until the first measurement, and for server rendering in tests. */
const DEFAULT_SIZE: ChartSize = { width: 1024, height: 400, rem: 24 };

/** A pitch is drawn shorter than a full shot; from here on they all take the whole width, in yards. */
const FULL_WIDTH_YARDS = 120;
const SHORTEST_SHARE = 0.3;

function withWord(label: string, word: string | null): string {
  return word ? `${label} ${word}` : label;
}

/**
 * The flight from the side: one line on the sky, its height, how steeply it
 * landed and how long it hung. The big number and the range beside it say how
 * far and to which side. Nothing without a flight: an unsure read, a putt or a
 * shot the server flew nowhere.
 */
export function FlightCard({ shot, animate, unitSystem, children }: FlightCardProps) {
  const { t } = useI18n();
  const chartRef = useRef<HTMLDivElement>(null);
  const size = useChartSize(chartRef, DEFAULT_SIZE);
  const trajectory = shot.trajectory && shot.trajectory.points.length >= 2 ? shot.trajectory : null;
  const time = useFlightTime(trajectory?.flight_time_s ?? 0, animate);
  const points = useMemo(() => (trajectory ? toFlightPoints(trajectory, 'imperial') : []), [trajectory]);
  const provenance = carryProvenance(shot);
  const apex = apexPoint(points);
  if (!trajectory || !apex || provenance === 'unsure') return null;

  const estimatedWord = isLoose(provenance) ? t(`shot.${provenance}`) : null;
  const heightUnit = getHeightUnit(unitSystem);
  const apexHeight = convertHeightFromFeet(trajectory.apex_ft, unitSystem).toFixed(0);
  const label = t('flight.chartLabel', {
    carry: formatDistance(getDisplayCarryYards(shot), unitSystem, 0),
    distanceUnit: getDistanceUnit(unitSystem),
    apex: apexHeight,
    heightUnit,
  });

  // The range behind it is drawn from the same view, so both lines start on one level and climb by one scale.
  const view = levelView(size);
  const ground = project(view, 0, 0, 0).y;
  const perFoot = pixelsPerFoot(view, trajectory.apex_ft);
  const left = view.portrait ? size.rem : size.width * 0.54;
  const width = (view.portrait ? size.width * 0.72 : size.width - size.rem) - left;
  const farthest = Math.max(1, ...points.map((point) => point.distance));
  const perYard = (width * Math.min(1, Math.max(SHORTEST_SHARE, farthest / FULL_WIDTH_YARDS))) / farthest;
  const at = (point: FlightPoint) => ({ x: left + point.distance * perYard, y: ground - point.height * perFoot });

  const flown = flownBy(points, time);
  const ball = at(flown[flown.length - 1]);
  const top = at(apex);
  const ballRadius = size.rem * 0.24;
  // Under a high line there is room for the words; over it stand the buttons.
  const labelInside = !view.portrait && ground - top.y > size.rem * 2.6;

  return (
    <div className="flight-card">
      <div ref={chartRef} className="flight-card__side">
        <svg
          className="flight-chart"
          viewBox={`0 0 ${size.width} ${size.height}`}
          role="img"
          aria-label={withWord(label, estimatedWord)}
        >
          <line className="flight-chart__ground" x1={left} x2={left + width} y1={ground} y2={ground} />
          <polyline
            className={`flight-chart__flight${estimatedWord ? ' flight-chart__flight--estimated' : ''}`}
            points={flown.map((point) => `${at(point).x.toFixed(1)},${at(point).y.toFixed(1)}`).join(' ')}
          />
          {time >= apex.time ? (
            <g className="flight-chart__apex">
              <circle className="flight-chart__ball" cx={top.x} cy={top.y} r={ballRadius * 0.55} />
              <text
                className="flight-chart__label"
                x={top.x}
                y={labelInside ? top.y + size.rem * 1.1 : top.y - size.rem * 0.55}
                textAnchor="middle"
              >
                {withWord(`${t('flight.apex')} ${apexHeight} ${heightUnit}`, estimatedWord)}
              </text>
            </g>
          ) : null}
          <circle className="flight-chart__ball" cx={ball.x} cy={ball.y} r={ballRadius} />
        </svg>
      </div>
      <div className="flight-card__facts">
        <dl>
          <div>
            <dt>{t('flight.landingAngle')}</dt>
            <dd>{withWord(`${trajectory.landing_angle_deg.toFixed(1)}°`, estimatedWord)}</dd>
          </div>
          <div>
            <dt>{t('flight.hangTime')}</dt>
            <dd>{withWord(`${trajectory.flight_time_s.toFixed(1)} s`, estimatedWord)}</dd>
          </div>
        </dl>
        {children}
      </div>
    </div>
  );
}
