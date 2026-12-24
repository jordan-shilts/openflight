import type { UnitSystem } from '../../utils/units';
import { convertDistanceFromYards } from '../../utils/units';
import { drawBackdrop, type SceneView } from './rangeDrawing';

const MAX_PIXEL_RATIO = 2;

/** The scene, with what goes on above and below it. */
const pictureHeight = (view: SceneView) => view.head + view.height + view.foot;

/** Where the canvas stands, measured from the top of its scene. */
export const canvasBox = (view: SceneView) => ({ top: -view.head, height: pictureHeight(view) });

let cachedBackdrop: { key: string; canvas: HTMLCanvasElement } | null = null;

/** The range without the ball, kept between shots: it only changes with the size, zoom or units. */
function backdrop(view: SceneView, ratio: number, unitSystem: UnitSystem, labels: boolean): HTMLCanvasElement {
  const fontReady = document.fonts.check('600 16px Outfit');
  const key = [
    view.width,
    view.height,
    view.foot,
    view.head,
    view.rem,
    view.scale,
    ratio,
    unitSystem,
    labels,
    fontReady,
  ].join();
  if (cachedBackdrop?.key !== key) {
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(view.width * ratio);
    canvas.height = Math.round(pictureHeight(view) * ratio);
    const ctx = canvas.getContext('2d');
    if (ctx) {
      ctx.setTransform(ratio, 0, 0, ratio, 0, view.head * ratio);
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
  const height = Math.round(pictureHeight(view) * ratio);
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.drawImage(backdrop(view, ratio, unitSystem, labels), 0, 0);
  ctx.setTransform(ratio, 0, 0, ratio, 0, view.head * ratio);
}
