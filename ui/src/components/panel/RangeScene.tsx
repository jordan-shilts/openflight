import { useEffect, useMemo, useRef, useState } from 'react';
import type { Shot } from '../../types/shot';
import { getDisplayCarryYards, hasMeasuredStartLine } from '../../types/shot';
import { prefersReducedMotion, type ChartSize } from '../../hooks/useFlightPlayback';
import { useRangeSize } from './useRangeSize';
import { useI18n } from '../../i18n/useI18n';
import type { UnitSystem } from '../../utils/units';
import { convertHeightFromFeet, getHeightUnit } from '../../utils/units';
import { apexPoint, flightAnimationMs, flightTimeAt, flownBy } from './flightChart';
import { carryProvenance, isLoose } from './provenance';
import { paintBackdrop } from './rangeBackdrop';
import { drawFlight, liftToScale, project, rangeView, smoothFlight, toRangePoints } from './rangeDrawing';

interface RangeSceneProps {
  shot: Shot;
  /** Earlier shots with the same club; their landings stay on the turf. */
  earlierShots: Shot[];
  /** Whether the flight is drawn at all: an unsure read or a putt shows the empty range. */
  showFlight: boolean;
  /** Fly the ball once; otherwise its line is at rest from the start. */
  animate: boolean;
  unitSystem: UnitSystem;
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

/** The latest flight over the driving range. The numbers beside it say the same in text. */
export function RangeScene({
  shot,
  earlierShots,
  showFlight,
  animate,
  unitSystem,
  targetYards,
  old = false,
}: RangeSceneProps) {
  const { t } = useI18n();
  const holderRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [playing] = useState(() => animate && !prefersReducedMotion());
  /** When the ball left, so that a resize or a new setting never starts the flight again. */
  const leftAt = useRef<number | null>(null);
  const size = useRangeSize(holderRef, DEFAULT_SIZE);
  const yards =
    showFlight || targetYards ? Math.max(showFlight ? getDisplayCarryYards(shot) : 0, targetYards ?? 0) : undefined;
  const view = useMemo(() => rangeView(size, yards), [size, yards]);
  const trajectory = showFlight && shot.trajectory && shot.trajectory.points.length >= 2 ? shot.trajectory : null;
  const points = useMemo(
    () => (trajectory ? liftToScale(smoothFlight(toRangePoints(trajectory)), view, trajectory.apex_ft) : []),
    [trajectory, view]
  );
  const earlier = useMemo(
    () =>
      earlierShots.flatMap((other) => {
        const landing = other.trajectory?.points.at(-1);
        return landing && other.ball_speed_source !== 'unsure' && hasMeasuredStartLine(other)
          ? [{ distance: landing[0], lateral: landing[2] }]
          : [];
      }),
    [earlierShots]
  );
  const provenance = carryProvenance(shot);
  const broken = !hasMeasuredStartLine(shot) || isLoose(provenance);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) {
      return undefined;
    }
    const seconds = trajectory?.flight_time_s ?? 0;
    const flightMs = flightAnimationMs(seconds);
    // Drawn straight onto the canvas: a frame costs the screen nothing else.
    const paint = (elapsed: number) => {
      const rest = Math.min(1, Math.max(0, (elapsed - flightMs) / SETTLE_MS));
      paintBackdrop(canvas, ctx, view, unitSystem);
      drawFlight(ctx, view, {
        flown: points.length > 0 ? flownBy(points, flightTimeAt(elapsed, seconds)) : [],
        settled: rest * rest * (3 - 2 * rest),
        broken,
        earlier,
        targetYards,
        opacity: old ? OLD_SHOT_OPACITY : 1,
      });
    };
    if (!playing || !trajectory) {
      paint(Infinity);
      return undefined;
    }
    let frame = 0;
    const step = (now: number) => {
      leftAt.current ??= now;
      const elapsed = now - leftAt.current;
      paint(elapsed);
      if (elapsed < flightMs + SETTLE_MS) {
        frame = requestAnimationFrame(step);
      }
    };
    if (leftAt.current === null) paint(0);
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [playing, old, targetYards, view, points, trajectory, broken, earlier, unitSystem]);

  const apex = apexPoint(points);
  const top = apex && project(view, apex.distance, apex.height, apex.lateral);
  return (
    <div ref={holderRef} className="shot-view__range">
      <canvas ref={canvasRef} style={{ height: view.height + view.foot }} aria-hidden="true" />
      {trajectory && apex && top ? (
        <span
          className="shot-view__apex"
          style={{
            left: top.x,
            top: top.y,
            // It comes up as the ball goes over the top.
            animationDelay: `${playing ? (flightAnimationMs(trajectory.flight_time_s) * apex.time) / trajectory.flight_time_s : 0}ms`,
          }}
        >
          {[
            t('flight.apex'),
            convertHeightFromFeet(trajectory.apex_ft, unitSystem).toFixed(0),
            getHeightUnit(unitSystem),
            isLoose(provenance) ? t(`shot.${provenance}`) : null,
          ]
            .filter(Boolean)
            .join(' ')}
        </span>
      ) : null}
    </div>
  );
}
