import { useEffect, useMemo, useRef } from 'react';
import type { Shot } from '../../types/shot';
import { getDisplayCarryYards, hasMeasuredStartLine } from '../../types/shot';
import { useChartSize, useFlightTime, type ChartSize } from '../../hooks/useFlightPlayback';
import type { UnitSystem } from '../../utils/units';
import { convertDistanceFromYards, formatDistance, getDistanceUnit } from '../../utils/units';
import { flownBy } from './flightChart';
import { carryProvenance, isLoose } from './provenance';
import { drawBackdrop, drawFlight, sceneView, toRangePoints, type SceneView } from './rangeScene';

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
}

/** Used until the first measurement. */
const DEFAULT_SIZE: ChartSize = { width: 1024, height: 340, rem: 24 };
const MAX_PIXEL_RATIO = 2;
/** Keep in step with `--old-shot-opacity` in LivePanel.css. */
const OLD_SHOT_OPACITY = 0.55;

let cachedBackdrop: { key: string; canvas: HTMLCanvasElement } | null = null;

/** The range without the ball, kept between shots: it only changes with the size, zoom or units. */
function backdrop(view: SceneView, ratio: number, unitSystem: UnitSystem): HTMLCanvasElement {
  const fontReady = document.fonts.check('600 16px Outfit');
  const key = [view.width, view.height, view.rem, view.scale, ratio, unitSystem, fontReady].join();
  if (cachedBackdrop?.key !== key) {
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(view.width * ratio);
    canvas.height = Math.round(view.height * ratio);
    const ctx = canvas.getContext('2d');
    if (ctx) {
      ctx.scale(ratio, ratio);
      drawBackdrop(ctx, view, 1 / convertDistanceFromYards(1, unitSystem));
    }
    cachedBackdrop = { key, canvas };
  }
  return cachedBackdrop.canvas;
}

/** The latest flight over a driving range. Decorative: the numbers beside it say the same in text. */
export function RangeScene({
  shot,
  earlierShots,
  showFlight,
  animate,
  unitSystem,
  targetYards,
  old = false,
}: RangeSceneProps) {
  const holderRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const size = useChartSize(holderRef, DEFAULT_SIZE);
  const trajectory = showFlight && shot.trajectory && shot.trajectory.points.length >= 2 ? shot.trajectory : null;
  const time = useFlightTime(trajectory?.flight_time_s ?? 0, animate);

  const points = useMemo(() => (trajectory ? toRangePoints(trajectory) : []), [trajectory]);
  const view = useMemo(
    () => sceneView(size, Math.max(showFlight ? getDisplayCarryYards(shot) : 0, targetYards ?? 0), points),
    [size, shot, showFlight, points, targetYards]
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
    const ratio = Math.min(MAX_PIXEL_RATIO, window.devicePixelRatio || 1);
    const width = Math.round(view.width * ratio);
    const height = Math.round(view.height * ratio);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.drawImage(backdrop(view, ratio, unitSystem), 0, 0);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    drawFlight(ctx, view, {
      flown: points.length > 0 ? flownBy(points, time) : [],
      landed: trajectory !== null && time >= trajectory.flight_time_s,
      directionKnown,
      earlier,
      landingLabel,
      targetYards,
      opacity: old ? OLD_SHOT_OPACITY : 1,
    });
  }, [old, targetYards, view, points, time, trajectory, directionKnown, earlier, landingLabel, unitSystem]);

  return (
    <div ref={holderRef} className="shot-view__range" aria-hidden="true">
      <canvas ref={canvasRef} />
    </div>
  );
}
