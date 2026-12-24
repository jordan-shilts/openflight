import { useEffect, useMemo, useRef } from 'react';
import type { Shot } from '../../types/shot';
import { getDisplayCarryYards, hasMeasuredStartLine } from '../../types/shot';
import { useFlightTime, type ChartSize } from '../../hooks/useFlightPlayback';
import { useRangeSize } from './useRangeSize';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, getDistanceUnit } from '../../utils/units';
import { flownBy } from './flightChart';
import { carryProvenance, isLoose } from './provenance';
import { paintBackdrop } from './rangeBackdrop';
import { drawFlight, levelView, liftToScale, sceneView, toRangePoints } from './rangeDrawing';

interface RangeSceneProps {
  shot: Shot;
  /** Earlier shots with the same club; their landings stay on the turf. */
  earlierShots: Shot[];
  /** Whether the flight is drawn at all: an unsure read or a putt shows the empty range. */
  showFlight: boolean;
  animate: boolean;
  unitSystem: UnitSystem;
  /** A drill's target; the range is framed to hold it. */
  targetYards?: number;
  /** A later swing gave no shot (yet): the flight steps back, the range stays. */
  old?: boolean;
  /** The side view stands beside it: both start on one line and share one height scale. */
  level?: boolean;
}

/** Used until the first measurement. */
const DEFAULT_SIZE: ChartSize = { width: 1024, height: 340, rem: 24 };
/** Keep in step with `--old-shot-opacity` in LivePanel.css. */
const OLD_SHOT_OPACITY = 0.55;

/** The latest flight over a driving range. Decorative: the numbers beside it say the same in text. */
export function RangeScene({
  shot,
  earlierShots,
  showFlight,
  animate,
  unitSystem,
  targetYards,
  old = false,
  level = false,
}: RangeSceneProps) {
  const holderRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const size = useRangeSize(holderRef, DEFAULT_SIZE);
  const trajectory = showFlight && shot.trajectory && shot.trajectory.points.length >= 2 ? shot.trajectory : null;
  const time = useFlightTime(trajectory?.flight_time_s ?? 0, animate);

  const flight = useMemo(() => (trajectory ? toRangePoints(trajectory) : []), [trajectory]);
  const view = useMemo(
    () =>
      level
        ? levelView(size)
        : sceneView(size, Math.max(showFlight ? getDisplayCarryYards(shot) : 0, targetYards ?? 0), flight),
    [size, shot, showFlight, flight, targetYards, level]
  );
  const points = useMemo(
    () => (level && trajectory ? liftToScale(flight, view, trajectory.apex_ft) : flight),
    [flight, view, level, trajectory]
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
  // An estimated carry is named where it has room for the word, not out on the grass; beside the side view it would only repeat the big number.
  const landingLabel =
    level || isLoose(carryProvenance(shot))
      ? ''
      : `${formatDistance(getDisplayCarryYards(shot), unitSystem, 0)} ${getDistanceUnit(unitSystem)}`;
  const directionKnown = hasMeasuredStartLine(shot);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) {
      return;
    }
    paintBackdrop(canvas, ctx, view, unitSystem, !level);
    drawFlight(ctx, view, {
      flown: points.length > 0 ? flownBy(points, time) : [],
      landed: trajectory !== null && time >= trajectory.flight_time_s,
      directionKnown,
      earlier,
      landingLabel,
      targetYards,
      opacity: old ? OLD_SHOT_OPACITY : 1,
    });
  }, [old, targetYards, view, points, time, trajectory, directionKnown, earlier, landingLabel, unitSystem, level]);

  return (
    <div ref={holderRef} className="shot-view__range" aria-hidden="true">
      <canvas ref={canvasRef} style={{ height: view.height + view.foot }} />
    </div>
  );
}
