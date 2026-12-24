import type { UnitSystem } from '../../utils/units';
import { convertDistanceFromYards } from '../../utils/units';
import { drawBackdrop, type SceneView } from './rangeDrawing';

const MAX_PIXEL_RATIO = 2;

let cachedBackdrop: { key: string; canvas: HTMLCanvasElement } | null = null;

/** The range without the ball, kept between shots: it only changes with the size, zoom or units. */
function backdrop(view: SceneView, ratio: number, unitSystem: UnitSystem, labels: boolean): HTMLCanvasElement {
  const fontReady = document.fonts.check('600 16px Outfit');
  const key = [
    view.width,
    view.height,
    view.foot,
    view.rem,
    view.scale,
    view.centerX,
    view.horizon,
    ratio,
    unitSystem,
    labels,
    fontReady,
  ].join();
  if (cachedBackdrop?.key !== key) {
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(view.width * ratio);
    canvas.height = Math.round((view.height + view.foot) * ratio);
    const ctx = canvas.getContext('2d');
    if (ctx) {
      ctx.scale(ratio, ratio);
      drawBackdrop(ctx, view, 1 / convertDistanceFromYards(1, unitSystem), labels);
    }
    cachedBackdrop = { key, canvas };
  }
  return cachedBackdrop.canvas;
}

/** Sizes the canvas and paints the empty range on it, ready to draw a flight in CSS pixels. */
export function paintBackdrop(
  canvas: HTMLCanvasElement,
  ctx: CanvasRenderingContext2D,
  view: SceneView,
  unitSystem: UnitSystem,
  /** Off where tiles or a chart lie over the numbers on the grass. */
  labels = true
) {
  const ratio = Math.min(MAX_PIXEL_RATIO, window.devicePixelRatio || 1);
  const width = Math.round(view.width * ratio);
  const height = Math.round((view.height + view.foot) * ratio);
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.drawImage(backdrop(view, ratio, unitSystem, labels), 0, 0);
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
}
