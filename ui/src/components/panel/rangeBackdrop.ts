import { t } from '../../i18n';
import type { UnitSystem } from '../../utils/units';
import { convertDistanceFromYards } from '../../utils/units';
import { drawBackdrop, type SceneView, type TurningView } from './rangeDrawing';

const MAX_PIXEL_RATIO = 2;

/** The scene, with what goes on above and below it. */
const pictureHeight = (view: SceneView) => view.head + view.height + view.foot;

/** Where the canvas stands, measured from the top of its scene. */
export const canvasBox = (view: SceneView) => ({ top: -view.head, height: pictureHeight(view) });

/** Both views of the range, so that turning between them draws neither again. */
const MAX_BACKDROPS = 2;
const backdrops = new Map<string, HTMLCanvasElement>();

/** The range without the ball, kept between shots: it only changes with the size, view or units. */
function backdrop(view: SceneView, ratio: number, unitSystem: UnitSystem, labels: boolean): HTMLCanvasElement {
  const fontReady = document.fonts.check('600 16px Outfit');
  const { width, height, foot, head, rem, scale, above } = view;
  const key = [
    width,
    height,
    foot,
    head,
    rem,
    scale,
    above?.along,
    above?.across,
    above && t('flight.leftShort'),
    ratio,
    unitSystem,
    labels,
    fontReady,
  ].join();
  let canvas = backdrops.get(key);
  // Put back last, so the one dropped is the one longest unused.
  backdrops.delete(key);
  if (!canvas) {
    canvas = document.createElement('canvas');
    canvas.width = Math.round(view.width * ratio);
    canvas.height = Math.round(pictureHeight(view) * ratio);
    const ctx = canvas.getContext('2d');
    if (ctx) {
      ctx.setTransform(ratio, 0, 0, ratio, 0, view.head * ratio);
      drawBackdrop(ctx, view, 1 / convertDistanceFromYards(1, unitSystem), labels);
    }
    for (const oldest of backdrops.keys()) {
      if (backdrops.size < MAX_BACKDROPS) break;
      backdrops.delete(oldest);
    }
  }
  backdrops.set(key, canvas);
  return canvas;
}

/** Sizes the canvas and paints the empty range on it, ready to draw a flight in CSS pixels. */
export function paintBackdrop(
  canvas: HTMLCanvasElement,
  ctx: CanvasRenderingContext2D,
  view: SceneView | TurningView,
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
  if ('from' in view) {
    ctx.drawImage(backdrop(view.from, ratio, unitSystem, labels), 0, 0);
    ctx.globalAlpha = view.share;
  }
  ctx.drawImage(backdrop(view, ratio, unitSystem, labels), 0, 0);
  ctx.globalAlpha = 1;
  ctx.setTransform(ratio, 0, 0, ratio, 0, view.head * ratio);
}
