import { useEffect, useMemo, useRef, useState } from 'react';
import type { Shot } from '../../types/shot';
import { getDisplayCarryYards, hasMeasuredStartLine } from '../../types/shot';
import { prefersReducedMotion, type ChartSize } from '../../hooks/useFlightPlayback';
import { useRangeSize } from './useRangeSize';
import { useI18n } from '../../i18n/useI18n';
import type { UnitSystem } from '../../utils/units';
import { convertHeightFromFeet, getHeightUnit } from '../../utils/units';
import { apexPoint, flightAnimationMs, flightTimeAt, flownBy, type FlightPoint } from './flightChart';
import { carryProvenance, isLoose } from './provenance';
import { canvasBox, paintBackdrop } from './rangeBackdrop';
import { sideText } from './shotReadout';
import {
  aboveView,
  drawFlight,
  liftToScale,
  project,
  rangeView,
  smoothFlight,
  straightFlight,
  toRangePoints,
} from './rangeDrawing';

interface RangeSceneProps {
  shot: Shot;
  /** Earlier shots with the same club: their landings stay on the turf, and from above their lines do. */
  earlierShots: Shot[];
  /** Whether the flight is drawn at all: an unsure read or a putt shows the empty range. */
  showFlight: boolean;
  /** Fly the ball once; otherwise its line is at rest from the start. */
  animate: boolean;
  unitSystem: UnitSystem;
  /** Look straight down on it instead of from behind the ball. */
  fromAbove?: boolean;
  /** A drill's target. */
  targetYards?: number;
  /** A later swing gave no shot (yet): the flight steps back, the range stays. */
  old?: boolean;
}

/** Used until the first measurement. */
const DEFAULT_SIZE: ChartSize = { width: 1024, height: 528, rem: 24 };
/** Keep in step with `--old-shot-opacity` in LivePanel.css. */
const OLD_SHOT_OPACITY = 0.55;
/** After landing, the bright tail takes this long to come to rest. */
const SETTLE_MS = 900;
/** How long the camera takes from one view to the other. */
const TURN_MS = 600;

const ease = (share: number) => share * share * (3 - 2 * share);

/** The latest flight over the driving range. The numbers beside it say the same in text. */
export function RangeScene({
  shot,
  earlierShots,
  showFlight,
  animate,
  unitSystem,
  fromAbove = false,
  targetYards,
  old = false,
}: RangeSceneProps) {
  const { t } = useI18n();
  const holderRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [playing] = useState(() => animate && !prefersReducedMotion());
  /** When the ball left, so that a resize or a new setting never starts the flight again. */
  const leftAt = useRef<number | null>(null);
  /** From 0 behind the ball to 1 straight above it; in between only while the camera turns. */
  const turned = useRef(fromAbove ? 1 : 0);
  const size = useRangeSize(holderRef, DEFAULT_SIZE);
  const yards =
    showFlight || targetYards ? Math.max(showFlight ? getDisplayCarryYards(shot) : 0, targetYards ?? 0) : undefined;
  const behind = useMemo(() => rangeView(size, yards), [size, yards]);
  const trajectory = showFlight && shot.trajectory && shot.trajectory.points.length >= 2 ? shot.trajectory : null;
  const points = useMemo(
    () => (trajectory ? liftToScale(smoothFlight(toRangePoints(trajectory)), behind, trajectory.apex_ft) : []),
    [trajectory, behind]
  );
  /** Only a spin axis says that a ball curved; without one the flight is drawn straight and nothing is compared. */
  const startDeg = shot.spin_axis_deg !== null && hasMeasuredStartLine(shot) ? shot.launch_angle_horizontal : null;
  const straight = useMemo(
    () => (startDeg === null ? undefined : straightFlight(points, startDeg)),
    [points, startDeg]
  );
  const earlier = useMemo(
    () =>
      earlierShots.flatMap((other) =>
        other.trajectory &&
        other.trajectory.points.length >= 2 &&
        other.ball_speed_source !== 'unsure' &&
        hasMeasuredStartLine(other)
          ? [toRangePoints(other.trajectory)]
          : []
      ),
    [earlierShots]
  );
  const above = useMemo(() => {
    const target: FlightPoint[] = targetYards ? [{ distance: targetYards, height: 0, lateral: 0, time: 0 }] : [];
    return aboveView(size, [points, straight ?? [], target, ...earlier]);
  }, [size, points, straight, earlier, targetYards]);
  const provenance = carryProvenance(shot);
  const broken = !hasMeasuredStartLine(shot) || isLoose(provenance);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) {
      return undefined;
    }
    const goal = fromAbove ? 1 : 0;
    const seconds = trajectory?.flight_time_s ?? 0;
    const flightMs = flightAnimationMs(seconds);
    // Drawn straight onto the canvas: a frame costs the screen nothing else.
    const paint = (elapsed: number) => {
      const rest = Math.min(1, Math.max(0, (elapsed - flightMs) / SETTLE_MS));
      const overhead = ease(turned.current);
      const view = overhead === 0 ? behind : overhead === 1 ? above : { ...above, from: behind, share: overhead };
      paintBackdrop(canvas, ctx, view, unitSystem);
      const time = flightTimeAt(elapsed, seconds);
      drawFlight(ctx, view, {
        flown: points.length > 0 ? flownBy(points, time) : [],
        straight: straight && flownBy(straight, time),
        settled: ease(rest),
        broken,
        earlier,
        overhead,
        targetYards,
        opacity: old ? OLD_SHOT_OPACITY : 1,
      });
    };
    const flies = playing && trajectory !== null;
    if (prefersReducedMotion()) turned.current = goal;
    let frame = 0;
    let last: number | null = null;
    const step = (now: number) => {
      if (flies) leftAt.current ??= now;
      const elapsed = flies ? now - (leftAt.current ?? now) : Infinity;
      const turn = (now - (last ?? now)) / TURN_MS;
      last = now;
      turned.current =
        goal > turned.current ? Math.min(goal, turned.current + turn) : Math.max(goal, turned.current - turn);
      paint(elapsed);
      if (elapsed < flightMs + SETTLE_MS || turned.current !== goal) {
        frame = requestAnimationFrame(step);
      }
    };
    if (!flies) paint(Infinity);
    else if (leftAt.current === null) paint(0);
    if (flies || turned.current !== goal) frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [playing, old, targetYards, behind, above, fromAbove, points, straight, trajectory, broken, earlier, unitSystem]);

  const [startedAbove] = useState(fromAbove);
  const [hasTurned, setHasTurned] = useState(false);
  if (fromAbove !== startedAbove && !hasTurned) setHasTurned(true);
  const word = isLoose(provenance) ? t(`shot.${provenance}`) : null;
  const landing = points[points.length - 1];
  const apex = apexPoint(points);
  // From behind the ball the picture lacks its height in words, from above how far off the line it came down.
  const label =
    !trajectory || !apex
      ? null
      : fromAbove
        ? {
            at: project(above, landing.distance, 0, landing.lateral),
            time: landing.time,
            words: [sideText(landing.lateral, unitSystem)],
          }
        : {
            at: project(behind, apex.distance, apex.height, apex.lateral),
            time: apex.time,
            words: [
              t('flight.apex'),
              convertHeightFromFeet(trajectory.apex_ft, unitSystem).toFixed(0),
              getHeightUnit(unitSystem),
            ],
          };
  return (
    <div ref={holderRef} className="shot-view__range">
      <canvas ref={canvasRef} style={canvasBox(behind)} aria-hidden="true" />
      {trajectory && label ? (
        <span
          key={String(fromAbove)}
          className={fromAbove ? 'shot-view__apex shot-view__apex--landing' : 'shot-view__apex'}
          style={{
            left: label.at.x,
            top: label.at.y,
            // It comes up as the ball gets there, or once the camera has turned.
            animationDelay: `${hasTurned ? TURN_MS * 0.7 : playing ? (flightAnimationMs(trajectory.flight_time_s) * label.time) / trajectory.flight_time_s : 0}ms`,
          }}
        >
          {[...label.words, word].filter(Boolean).join(' ')}
        </span>
      ) : null}
    </div>
  );
}
