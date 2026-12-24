import { useEffect, useMemo, useRef } from 'react';
import type { Shot } from '../../types/shot';
import { getDisplayCarryYards, hasMeasuredStartLine } from '../../types/shot';
import { useChartSize, useFlightTime, type ChartSize } from '../../hooks/useFlightPlayback';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, getDistanceUnit } from '../../utils/units';
import { flownBy } from './flightChart';
import { carryProvenance, isLoose } from './provenance';
import { paintBackdrop } from './rangeBackdrop';
import { drawFlight, sceneView, toRangePoints } from './rangeDrawing';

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
  /** Where the target line stands, as a share of the width. */
  center?: number;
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
  center,
}: RangeSceneProps) {
  const holderRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const size = useChartSize(holderRef, DEFAULT_SIZE);
  const trajectory = showFlight && shot.trajectory && shot.trajectory.points.length >= 2 ? shot.trajectory : null;
  const time = useFlightTime(trajectory?.flight_time_s ?? 0, animate);

  const points = useMemo(() => (trajectory ? toRangePoints(trajectory) : []), [trajectory]);
  const view = useMemo(
    () => sceneView(size, Math.max(showFlight ? getDisplayCarryYards(shot) : 0, targetYards ?? 0), points, center),
    [size, shot, showFlight, points, targetYards, center]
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
  // An estimated carry is named where it has room for the word, not out on the grass.
  const landingLabel = isLoose(carryProvenance(shot))
    ? ''
    : `${formatDistance(getDisplayCarryYards(shot), unitSystem, 0)} ${getDistanceUnit(unitSystem)}`;
  const directionKnown = hasMeasuredStartLine(shot);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) {
      return;
    }
    paintBackdrop(canvas, ctx, view, unitSystem, center === undefined || view.portrait);
    drawFlight(ctx, view, {
      flown: points.length > 0 ? flownBy(points, time) : [],
      landed: trajectory !== null && time >= trajectory.flight_time_s,
      directionKnown,
      earlier,
      landingLabel,
      targetYards,
      opacity: old ? OLD_SHOT_OPACITY : 1,
    });
  }, [old, targetYards, view, points, time, trajectory, directionKnown, earlier, landingLabel, unitSystem, center]);

  return (
    <div ref={holderRef} className="shot-view__range" aria-hidden="true">
      <canvas ref={canvasRef} />
    </div>
  );
}
