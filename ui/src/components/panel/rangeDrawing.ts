import type { ShotTrajectory } from '../../types/shot';
import { toFlightPoints, type FlightPoint } from './flightChart';

/**
 * The Shot screen's driving range, seen from behind the ball. A plain pinhole
 * projection: every distance, height and sideways yard on it is to scale, so
 * the tracer, the yardage lines and earlier landings compare honestly.
 */
export interface SceneView {
  width: number;
  height: number;
  rem: number;
  /** Grows the camera's distance and height with the shot, so chips and drives both fill the scene. */
  scale: number;
  horizon: number;
  /** Where the target line stands across the scene. */
  centerX: number;
  focal: number;
  /** Widens sideways yards where the camera stands low, so a miss still shows. */
  spread: number;
  portrait: boolean;
  /** How far the grass runs on below the scene, under the numbers and the tabs. */
  foot: number;
}

export interface ScreenPoint {
  x: number;
  y: number;
}

/** The camera stands this far behind and above the ball, in yards at scale 1. */
const CAMERA_BACK = 28;
const CAMERA_UP = 8;
const FEET_PER_YARD = 3;
const REFERENCE_CARRY = 150;
const MIN_SCALE = 0.3;
const MAX_CARRY_SCALE = 1.55;
/** A very high shot steps the camera further back, up to here, until its top is in view. */
const MAX_SCALE = 3;
const SCALE_STEP = 0.05;
const TOP_MARGIN = 0.05;

/** The flight in yards all three ways, whatever units the numbers are shown in. */
export function toRangePoints(trajectory: ShotTrajectory): FlightPoint[] {
  return toFlightPoints(trajectory, 'imperial').map((point) => ({ ...point, height: point.height / FEET_PER_YARD }));
}

export function project(view: SceneView, distance: number, height: number, lateral: number): ScreenPoint {
  const ratio = view.focal / (distance + CAMERA_BACK * view.scale);
  return {
    x: view.centerX + lateral * ratio * view.spread,
    y: view.horizon - (height - CAMERA_UP * view.scale) * ratio,
  };
}

export interface SceneSize {
  width: number;
  height: number;
  rem: number;
  foot?: number;
}

function viewAt(size: SceneSize, scale: number): SceneView {
  // A phone stays one when its range is cut short: nothing else is this narrow in its own type size.
  const portrait = size.width < size.height * 1.4 || size.width < size.rem * 28;
  const horizon = size.height * (portrait ? 0.64 : 0.6);
  const ball = size.height * 0.94;
  return {
    ...size,
    scale,
    horizon,
    // The big number sits on the left, so the range opens up to its right.
    centerX: size.width * (portrait ? 0.74 : 0.645),
    focal: ((ball - horizon) * CAMERA_BACK) / CAMERA_UP,
    spread: 1,
    portrait,
    foot: size.foot ?? 0,
  };
}

/** The camera for a shot: framed by its carry, then backed off until the whole flight is in view. */
export function sceneView(size: SceneSize, carryYards: number, points: FlightPoint[] = []): SceneView {
  const wanted = Math.min(MAX_CARRY_SCALE, Math.max(MIN_SCALE, (carryYards || REFERENCE_CARRY) / REFERENCE_CARRY));
  let steps = Math.round(wanted / SCALE_STEP);
  const maxSteps = Math.round(MAX_SCALE / SCALE_STEP);
  const top = size.height * TOP_MARGIN;
  const fits = (view: SceneView) =>
    points.every((point) => project(view, point.distance, point.height, point.lateral).y >= top);
  let view = viewAt(size, steps * SCALE_STEP);
  while (steps < maxSteps && !fits(view)) {
    steps += 1;
    view = viewAt(size, steps * SCALE_STEP);
  }
  return view;
}

/** Ground under both lines, up from the bottom of the scene; the facts stand in it. Keep in step with FlightCard.css. */
const LEVEL_GROUND_REM = 2.6;
/** What the flight may climb to: below the header's buttons, and on an upright phone below the big number. */
const LEVEL_TOP_REM = 3.6;
const LEVEL_TOP_PORTRAIT_REM = 9;
/** As high as nearly any shot goes, in feet: this one just reaches the top. */
const LEVEL_TOP_FT = 160;

/**
 * The camera beside the side view: always in the same place and close to the
 * ground, so that every shot's height is to one scale and starts on one line.
 */
export function levelView(size: SceneSize): SceneView {
  const portrait = viewAt(size, 1).portrait;
  const ball = size.height - LEVEL_GROUND_REM * size.rem;
  const rise = size.height * 0.12;
  return {
    ...size,
    scale: 1,
    horizon: ball - rise,
    centerX: size.width * (portrait ? 0.82 : 0.415),
    focal: (rise * CAMERA_BACK) / CAMERA_UP,
    spread: 2.2,
    portrait,
    foot: size.foot ?? 0,
  };
}

/** Pixels a foot of height takes, the same for every shot; only one that would leave the picture is drawn smaller. */
export function pixelsPerFoot(view: SceneView, apexFt: number): number {
  const room = project(view, 0, 0, 0).y - view.rem * (view.portrait ? LEVEL_TOP_PORTRAIT_REM : LEVEL_TOP_REM);
  return Math.max(0, room) / Math.max(LEVEL_TOP_FT, apexFt);
}

/** A flight this far up the range still leaves the ground it flies over. */
const MIN_LIFT = 0.35;

/**
 * Raises the flight so that its top stands as high on the screen as the side
 * view's: apex times the one scale, up from the ball. Where it lands stays put.
 */
export function liftToScale(points: FlightPoint[], view: SceneView, apexFt: number): FlightPoint[] {
  const top = project(view, 0, 0, 0).y - apexFt * pixelsPerFoot(view, apexFt);
  let lift = Infinity;
  for (const point of points) {
    if (point.height <= 0) continue;
    const ground = project(view, point.distance, 0, 0).y;
    const climb = ground - project(view, point.distance, point.height, 0).y;
    lift = Math.min(lift, (ground - top) / climb);
  }
  const factor = Number.isFinite(lift) ? Math.max(MIN_LIFT, lift) : 1;
  return points.map((point) => ({ ...point, height: point.height * factor }));
}

/** Spacing of the yardage lines, in display units. */
export function yardageStep(scale: number): number {
  if (scale < 0.55) return 20;
  return scale < 0.9 ? 25 : 50;
}

type Rgb = readonly [number, number, number];

function mix(from: Rgb, to: Rgb, fraction: number): string {
  return `rgb(${from.map((value, index) => Math.round(value + (to[index] - value) * fraction)).join(',')})`;
}

/** The same trees and hills every time: a small seeded generator, not Math.random. */
function seeded(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state * 16807) % 2147483647;
    return state / 2147483647;
  };
}

function trace(ctx: CanvasRenderingContext2D, points: ScreenPoint[]): void {
  ctx.beginPath();
  points.forEach((point, index) => (index === 0 ? ctx.moveTo(point.x, point.y) : ctx.lineTo(point.x, point.y)));
}

/** The same path rounded through its midpoints: a chip's few samples are stored to the tenth of a yard. */
function traceSmooth(ctx: CanvasRenderingContext2D, points: ScreenPoint[]): void {
  if (points.length < 3) {
    trace(ctx, points);
    return;
  }
  ctx.beginPath();
  ctx.moveTo(points[0].x, points[0].y);
  for (let index = 1; index < points.length - 1; index += 1) {
    const point = points[index];
    const next = points[index + 1];
    ctx.quadraticCurveTo(point.x, point.y, (point.x + next.x) / 2, (point.y + next.y) / 2);
  }
  const end = points[points.length - 1];
  ctx.lineTo(end.x, end.y);
}

function drawSky(ctx: CanvasRenderingContext2D, view: SceneView): void {
  const { width, height, horizon } = view;
  const sky = ctx.createLinearGradient(0, 0, 0, horizon);
  sky.addColorStop(0, '#1b4350');
  sky.addColorStop(0.55, '#4f7b80');
  sky.addColorStop(0.86, '#dca27c');
  sky.addColorStop(1, '#f6c793');
  ctx.fillStyle = sky;
  ctx.fillRect(0, 0, width, horizon + 2);

  const sunX = view.centerX + width * 0.15;
  const glow = ctx.createRadialGradient(sunX, horizon, 4, sunX, horizon, height * 0.5);
  glow.addColorStop(0, 'rgba(255,232,190,0.85)');
  glow.addColorStop(1, 'rgba(255,220,170,0)');
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, width, horizon);

  const random = seeded(5);
  const ridge = (rise: number, lift: number, color: string, steps: number) => {
    const points: ScreenPoint[] = [{ x: 0, y: horizon + 3 }];
    for (let index = 0; index <= steps; index += 1) {
      const wave = 0.5 + 0.5 * Math.sin(index * 0.7 + lift) + random() * 0.5;
      points.push({ x: (width * index) / steps, y: horizon - (lift + rise * wave) * (height / 536) });
    }
    points.push({ x: width, y: horizon + 3 });
    ctx.fillStyle = color;
    trace(ctx, points);
    ctx.fill();
  };
  ridge(16, 12, '#8d8f83', 34);
  ridge(9, 5, '#4d6f66', 90);
}

function drawTurf(ctx: CanvasRenderingContext2D, view: SceneView): void {
  const { width, height, horizon, scale } = view;
  const turf = ctx.createLinearGradient(0, horizon, 0, height);
  turf.addColorStop(0, '#6f9a63');
  turf.addColorStop(0.3, '#3f7a50');
  turf.addColorStop(1, '#1f4f3b');
  ctx.fillStyle = turf;
  ctx.fillRect(0, horizon, width, height + view.foot - horizon);

  // Mowing stripes run to the horizon and carry the perspective.
  ctx.fillStyle = 'rgba(255,245,200,0.07)';
  for (let stripe = -88; stripe < 88; stripe += 22) {
    trace(ctx, [
      project(view, -22 * scale, 0, stripe * scale),
      project(view, 1500 * scale, 0, stripe * scale),
      project(view, 1500 * scale, 0, (stripe + 11) * scale),
      project(view, -22 * scale, 0, (stripe + 11) * scale),
    ]);
    ctx.fill();
  }
}

function drawPine(
  ctx: CanvasRenderingContext2D,
  view: SceneView,
  distance: number,
  lateral: number,
  tall: number
): void {
  const base = project(view, distance, 0, lateral);
  const top = project(view, distance, tall * view.spread, lateral).y;
  const drop = base.y - top;
  const half = drop * 0.3;
  const haze = Math.min(1, distance / (400 * view.scale));
  ctx.fillStyle = 'rgba(10,35,30,0.28)';
  ctx.beginPath();
  ctx.ellipse(base.x - half * 0.7, base.y, half * 1.5, half * 0.22, 0, 0, Math.PI * 2);
  ctx.fill();
  for (let tier = 0; tier < 3; tier += 1) {
    const peak = top + drop * tier * 0.24;
    const skirt = top + drop * (0.42 + tier * 0.28);
    const reach = half * (0.5 + tier * 0.28);
    const sag = skirt - half * 0.29;
    ctx.fillStyle = mix([24, 62, 52], [98, 122, 103], haze);
    ctx.beginPath();
    ctx.moveTo(base.x, peak);
    ctx.quadraticCurveTo(base.x - reach * 0.3, sag, base.x - reach, skirt);
    ctx.lineTo(base.x + reach, skirt);
    ctx.quadraticCurveTo(base.x + reach * 0.3, sag, base.x, peak);
    ctx.fill();
    // The low sun is on the right.
    ctx.fillStyle = mix([76, 112, 74], [170, 160, 118], haze);
    ctx.beginPath();
    ctx.moveTo(base.x, peak);
    ctx.quadraticCurveTo(base.x + reach * 0.3, sag, base.x + reach, skirt);
    ctx.lineTo(base.x + reach * 0.35, skirt);
    ctx.fill();
  }
}

function drawPines(ctx: CanvasRenderingContext2D, view: SceneView): void {
  const random = seeded(9);
  const pines = Array.from({ length: 54 }, () => ({
    distance: (60 + random() * 340) * view.scale,
    lateral: (random() < 0.5 ? -1 : 1) * (48 + random() * 70) * view.scale,
    tall: (9 + random() * 9) * view.scale,
  }));
  pines.sort((a, b) => b.distance - a.distance);
  for (const pine of pines) {
    drawPine(ctx, view, pine.distance, pine.lateral, pine.tall);
  }
}

function drawYardages(ctx: CanvasRenderingContext2D, view: SceneView, yardsPerUnit: number, labels: boolean): void {
  const text = view.rem * 0.62;
  const step = yardageStep(view.scale);
  ctx.font = `600 ${text}px Outfit, sans-serif`;
  let last: ScreenPoint | null = null;
  for (let mark = step; mark <= step * 9; mark += step) {
    const left = project(view, mark * yardsPerUnit, 0, -44 * view.scale);
    const right = project(view, mark * yardsPerUnit, 0, 44 * view.scale);
    // On an upright phone the right end runs off the screen.
    const offscreen = right.x + text * 2.4 > view.width;
    const label: ScreenPoint = { x: offscreen ? view.width - text * 2.4 : right.x, y: right.y };
    // Lines crowd together toward the horizon; past the first label that will not fit, none do.
    const clash = last !== null && last.y - label.y < text && last.x - label.x < text * 2.2;
    if (right.y < view.horizon + text * 0.6 || clash) {
      break;
    }
    last = label;
    ctx.strokeStyle = 'rgba(255,250,230,0.38)';
    ctx.lineWidth = 1.2;
    trace(ctx, [left, right]);
    ctx.stroke();
    if (!labels) continue;
    ctx.fillStyle = '#fff8e6';
    ctx.textAlign = offscreen ? 'right' : 'left';
    ctx.fillText(
      String(mark),
      offscreen ? view.width - text * 0.5 : right.x + text * 0.4,
      offscreen ? right.y - text * 0.25 : right.y + text * 0.35
    );
  }
  ctx.textAlign = 'left';
}

/** Everything that stays put during a flight. */
export function drawBackdrop(
  ctx: CanvasRenderingContext2D,
  view: SceneView,
  yardsPerUnit: number,
  labels = true
): void {
  drawSky(ctx, view);
  drawTurf(ctx, view);
  drawPines(ctx, view);
  drawYardages(ctx, view, yardsPerUnit, labels);
  // Darkens the side the big number stands on.
  const shade = ctx.createLinearGradient(0, 0, view.width * (view.portrait ? 0.85 : 0.55), 0);
  shade.addColorStop(0, 'rgba(11,32,39,0.72)');
  shade.addColorStop(1, 'rgba(11,32,39,0)');
  ctx.fillStyle = shade;
  ctx.fillRect(0, 0, view.width, view.height + view.foot);
  if (view.foot > 0) {
    // Dusk settles over the near grass, where the small numbers and the tabs stand.
    const from = view.height - view.foot * 0.35;
    const dusk = ctx.createLinearGradient(0, from, 0, view.height + view.foot);
    dusk.addColorStop(0, 'rgba(11,24,19,0)');
    dusk.addColorStop(0.3, 'rgba(11,24,19,0.55)');
    dusk.addColorStop(1, 'rgba(11,24,19,0.9)');
    ctx.fillStyle = dusk;
    ctx.fillRect(0, from, view.width, view.height + view.foot - from);
  }
}

export interface FlightDrawing {
  /** What has been flown so far; empty for a shot without a flight. */
  flown: FlightPoint[];
  landed: boolean;
  /** False draws a dotted line straight ahead: nobody read the direction. */
  directionKnown: boolean;
  /** Where earlier shots with this club came down. */
  earlier: Array<{ distance: number; lateral: number }>;
  landingLabel: string;
  /** A drill's target, drawn as a green with a flag. */
  targetYards?: number;
  /** 1 for the shot just hit, less for one a later swing has put in the past. */
  opacity: number;
}

const GREEN_RADIUS_SHARE = 0.06;

function drawTarget(ctx: CanvasRenderingContext2D, view: SceneView, targetYards: number): void {
  const unit = view.rem / 24;
  const radius = targetYards * GREEN_RADIUS_SHARE;
  const edge = Array.from({ length: 33 }, (_, index) => {
    const angle = (index / 32) * Math.PI * 2;
    return project(view, targetYards + Math.sin(angle) * radius, 0, Math.cos(angle) * radius);
  });
  ctx.fillStyle = 'rgba(190,226,150,0.75)';
  trace(ctx, edge);
  ctx.fill();
  const base = project(view, targetYards, 0, 0);
  // Taller than life, or a flag at 200 yards would be a speck.
  const top = base.y - 46 * unit;
  ctx.strokeStyle = '#ffffff';
  ctx.lineWidth = 2.5 * unit;
  trace(ctx, [base, { x: base.x, y: top }]);
  ctx.stroke();
  ctx.fillStyle = '#ff7352';
  trace(ctx, [
    { x: base.x, y: top },
    { x: base.x + 26 * unit, y: top + 8 * unit },
    { x: base.x, y: top + 17 * unit },
  ]);
  ctx.fill();
}

export function drawFlight(ctx: CanvasRenderingContext2D, view: SceneView, drawing: FlightDrawing): void {
  const unit = view.rem / 24;
  if (drawing.targetYards !== undefined) {
    drawTarget(ctx, view, drawing.targetYards);
  }
  ctx.fillStyle = 'rgba(255,250,235,0.75)';
  for (const landing of drawing.earlier) {
    const spot = project(view, landing.distance, 0, landing.lateral);
    ctx.beginPath();
    ctx.ellipse(spot.x, spot.y, 4.5 * unit, 2.6 * unit, 0, 0, Math.PI * 2);
    ctx.fill();
  }

  ctx.save();
  ctx.globalAlpha = drawing.opacity;
  drawBall(ctx, view, drawing);
  ctx.restore();
}

/** The latest ball: its path, where it is and how far it carried. */
function drawBall(ctx: CanvasRenderingContext2D, view: SceneView, drawing: FlightDrawing): void {
  const unit = view.rem / 24;
  const tee = project(view, 0, 0, 0);
  ctx.fillStyle = 'rgba(8,30,24,0.5)';
  ctx.beginPath();
  ctx.ellipse(tee.x - 5 * unit, tee.y + 4 * unit, 10 * unit, 3.5 * unit, 0, 0, Math.PI * 2);
  ctx.fill();

  const { flown } = drawing;
  const dot = (at: ScreenPoint, radius: number) => {
    ctx.fillStyle = '#fffdf4';
    ctx.beginPath();
    ctx.arc(at.x, at.y, radius, 0, Math.PI * 2);
    ctx.fill();
  };
  if (flown.length === 0) {
    dot({ x: tee.x, y: tee.y - 2 * unit }, 7 * unit);
    return;
  }

  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  const shadow = flown.map((point) => project(view, point.distance, 0, point.lateral));
  const flight = flown.map((point) => project(view, point.distance, point.height, point.lateral));
  const stroke = (points: ScreenPoint[], color: string, lineWidth: number) => {
    ctx.strokeStyle = color;
    ctx.lineWidth = lineWidth * unit;
    traceSmooth(ctx, points);
    ctx.stroke();
  };
  stroke(shadow, 'rgba(8,30,24,0.42)', 3);
  if (!drawing.directionKnown) {
    ctx.setLineDash([3 * unit, 11 * unit]);
  }
  stroke(flight, 'rgba(120,28,10,0.4)', 9);
  stroke(flight, '#ff7352', 5);
  ctx.setLineDash([]);

  const ball = flight[flight.length - 1];
  dot(ball, 6 * unit);
  if (!drawing.landed) {
    return;
  }
  const text = view.rem * 0.72;
  ctx.font = `600 ${text}px Outfit, sans-serif`;
  const labelWidth = ctx.measureText(drawing.landingLabel).width;
  const gap = text * 0.7;
  const fitsRight = !view.portrait && ball.x + gap + labelWidth <= view.width - gap;
  const x = Math.min(
    view.width - labelWidth - gap,
    Math.max(gap, fitsRight ? ball.x + gap : ball.x - gap - labelWidth)
  );
  ctx.lineWidth = 4 * unit;
  ctx.strokeStyle = 'rgba(15,45,38,0.85)';
  ctx.strokeText(drawing.landingLabel, x, ball.y + text);
  ctx.fillStyle = '#fffdf4';
  ctx.fillText(drawing.landingLabel, x, ball.y + text);
}
