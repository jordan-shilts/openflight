import type { ShotTrajectory } from '../../types/shot';
import type { UnitSystem } from '../../utils/units';
import { convertDistanceFromYards, convertHeightFromFeet } from '../../utils/units';

/** A trajectory sample in display units (yds and ft, or m and m) and seconds. */
export interface FlightPoint {
  distance: number;
  height: number;
  /** Offset from the target line; right of it is positive. */
  lateral: number;
  time: number;
}

const NICE_FACTORS = [1, 2, 2.5, 5, 10];
const ANIMATION_SPEEDUP = 2;
const MIN_ANIMATION_MS = 1200;
const MAX_ANIMATION_MS = 3500;

export function toFlightPoints(trajectory: ShotTrajectory, unitSystem: UnitSystem): FlightPoint[] {
  return trajectory.points.map(([distanceYd, heightFt, lateralYd, timeS]) => ({
    distance: convertDistanceFromYards(distanceYd, unitSystem),
    height: convertHeightFromFeet(heightFt, unitSystem),
    lateral: convertDistanceFromYards(lateralYd, unitSystem),
    time: timeS,
  }));
}

/** Smallest 1, 2, 2.5 or 5 × 10ⁿ step that splits `span` into at most `maxTicks` intervals. */
export function niceStep(span: number, maxTicks: number): number {
  const rough = span / maxTicks;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const factor = NICE_FACTORS.find((candidate) => candidate * magnitude >= rough) ?? 10;
  return factor * magnitude;
}

export function axisTicks(max: number, step: number): number[] {
  const count = Math.round(max / step);
  return Array.from({ length: count + 1 }, (_, index) => Number((index * step).toFixed(6)));
}

export function flownBy(points: FlightPoint[], time: number): FlightPoint[] {
  const flown: FlightPoint[] = [];
  for (const point of points) {
    if (point.time <= time || flown.length === 0) {
      flown.push(point);
      continue;
    }
    const previous = flown[flown.length - 1];
    const fraction = (time - previous.time) / (point.time - previous.time);
    flown.push({
      distance: previous.distance + fraction * (point.distance - previous.distance),
      height: previous.height + fraction * (point.height - previous.height),
      lateral: previous.lateral + fraction * (point.lateral - previous.lateral),
      time,
    });
    break;
  }
  return flown;
}

export function apexPoint(points: FlightPoint[]): FlightPoint | null {
  return points.reduce<FlightPoint | null>((best, point) => (!best || point.height > best.height ? point : best), null);
}

export function flightAnimationMs(flightTimeS: number): number {
  return Math.min(MAX_ANIMATION_MS, Math.max(MIN_ANIMATION_MS, (flightTimeS * 1000) / ANIMATION_SPEEDUP));
}

export function flightTimeAt(elapsedMs: number, flightTimeS: number): number {
  return Math.min(1, Math.max(0, elapsedMs / flightAnimationMs(flightTimeS))) * flightTimeS;
}
