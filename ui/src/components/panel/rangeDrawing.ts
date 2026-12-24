import type { ShotTrajectory } from '../../types/shot';
import { t } from '../../i18n';
import { niceStep, toFlightPoints, type FlightPoint } from './flightChart';

/**
 * Live's driving range, seen from behind the ball and a little to its left, so
 * that one line shows how high, how far and to which side a shot flew. The
 * camera stays put, so two shots on it compare honestly; only for chips does it
 * step in, or they would be a speck at its feet.
 */
export interface SceneView {
  width: number;
  height: number;
  rem: number;
  horizon: number;
  /** The middle of what the camera sees, across the scene. */
  centerX: number;
  focal: number;
  /** How far the camera looks to the right of the target line's own direction, in radians; negative is left. */
  turn: number;
  /** Where the camera stands, in yards from the ball. */
  eye: { distance: number; height: number; lateral: number };
  /** 1, or less when the camera has stepped in for a chip. */
  scale: number;
  portrait: boolean;
  /** How far the grass runs on below the scene, under the numbers and the tabs. */
  foot: number;
  /** How far the sky runs on above the scene, behind a phone's names and alerts. */
  head: number;
  /** Set when the camera hangs straight over the range instead: up the picture is away, left is left. */
  above?: AboveCamera;
}

export interface AboveCamera {
  tee: ScreenPoint;
  /** Pixels a yard takes down the range. */
  along: number;
  /** And to the side: more, or a few yards off the line would not show. The marks along both say how far. */
  across: number;
}

/** A view on its way from another one: the same picture, `share` of the way there. */
export interface TurningView extends SceneView {
  from: SceneView;
  share: number;
}

export interface ScreenPoint {
  x: number;
  y: number;
}

export interface SceneSize {
  width: number;
  height: number;
  rem: number;
  foot?: number;
  head?: number;
}

const FEET_PER_YARD = 3;
/** How deep in the picture the ball lies, in yards from the camera. */
const BALL_DEPTH = 45;
const TURN = -0.36;
/** Nothing this close to the camera is drawn. */
const NEAREST = 0.6;

/** The flight in yards all three ways, whatever units the numbers are shown in. */
export function toRangePoints(trajectory: ShotTrajectory): FlightPoint[] {
  return toFlightPoints(trajectory, 'imperial').map((point) => ({ ...point, height: point.height / FEET_PER_YARD }));
}

function depthOf(view: SceneView, distance: number, lateral: number): number {
  return (lateral - view.eye.lateral) * Math.sin(view.turn) + (distance - view.eye.distance) * Math.cos(view.turn);
}

export function project(view: SceneView | TurningView, distance: number, height: number, lateral: number): ScreenPoint {
  if ('from' in view) {
    const start = project(view.from, distance, height, lateral);
    const end = projectAt(view, distance, height, lateral);
    return { x: start.x + (end.x - start.x) * view.share, y: start.y + (end.y - start.y) * view.share };
  }
  return projectAt(view, distance, height, lateral);
}

function projectAt(view: SceneView, distance: number, height: number, lateral: number): ScreenPoint {
  if (view.above) {
    const { tee, along, across } = view.above;
    return { x: tee.x + lateral * across, y: tee.y - distance * along };
  }
  const ratio = view.focal / depthOf(view, distance, lateral);
  const across =
    (lateral - view.eye.lateral) * Math.cos(view.turn) - (distance - view.eye.distance) * Math.sin(view.turn);
  return { x: view.centerX + across * ratio, y: view.horizon - (height - view.eye.height) * ratio };
}

/** Shots shorter than this, in yards, are chips to the camera. */
const CHIP_YARDS = 40;
const CHIP_SCALE = 1 / 3;

/** The camera for a screen: the ball at the foot of the picture, clear of the numbers on its left. */
export function rangeView(size: SceneSize, yards = Infinity): SceneView {
  const scale = yards < CHIP_YARDS ? CHIP_SCALE : 1;
  const { width, height } = size;
  // A phone stays one when its range is cut short: nothing else is this narrow in its own type size.
  const portrait = width < height * 1.4 || width < size.rem * 28;
  const horizon = height * (portrait ? 0.62 : 0.5);
  const centerX = width * (portrait ? 0.5 : 0.64);
  // Upright, the width decides how much of the range fits; on a wide screen the height does.
  const focal = portrait ? width * 1.15 : Math.min(height * 1.32, width * 0.8);
  const ball: ScreenPoint = portrait
    ? { x: width * 0.2, y: height * 0.92 }
    : { x: centerX - focal * 0.2, y: height * 0.86 };
  // Stand where the ball lands on that spot of the picture.
  const depth = BALL_DEPTH * scale;
  const across = ((ball.x - centerX) / focal) * depth;
  return {
    width,
    height,
    rem: size.rem,
    horizon,
    centerX,
    focal,
    turn: TURN,
    eye: {
      distance: across * Math.sin(TURN) - depth * Math.cos(TURN),
      height: ((ball.y - horizon) * depth) / focal,
      lateral: -(across * Math.cos(TURN) + depth * Math.sin(TURN)),
    },
    scale,
    portrait,
    foot: size.foot ?? 0,
    head: size.head ?? 0,
  };
}

/** What a flight may climb to: below the header's buttons, and on an upright phone below the big number.
 * In rem, and as a share of a picture cut short by a drill's question. */
const TOP = [5.1, 0.44];
const TOP_PORTRAIT = [8.5, 0.35];
/** The height in feet that just reaches the top. On a wide screen a higher one stops there too: few go that high,
 * and room kept for them made every other flight a low one. */
const TOP_FT = 100;
const TOP_FT_PORTRAIT = 130;
/** Halfway up the range, where most flights are highest. */
const TOP_AT_YARDS = 80;

function topOf(view: SceneView): number {
  const [rem, share] = view.portrait ? TOP_PORTRAIT : TOP;
  return Math.min(view.rem * rem, view.height * share);
}

/** Pixels a foot of height takes, the same for every shot; only one that would leave the picture is drawn smaller. */
export function pixelsPerFoot(view: SceneView, apexFt: number): number {
  const room = project(view, TOP_AT_YARDS * view.scale, 0, 0).y - topOf(view);
  return Math.max(0, room) / Math.max((view.portrait ? TOP_FT_PORTRAIT : TOP_FT) * view.scale, apexFt);
}

/** Sets the flight to the one height scale: its top stands apex times that scale over the ground it flies above. */
export function liftToScale(points: FlightPoint[], view: SceneView, apexFt: number): FlightPoint[] {
  const climbs = points.map(({ distance, height, lateral }) => {
    const ground = project(view, distance, 0, lateral).y;
    return { ground, climb: ground - project(view, distance, height, lateral).y };
  });
  const climb = Math.max(0, ...climbs.map((point) => point.climb));
  if (climb === 0) return points;
  // Far out the ground is higher up the picture, so a long and high one reaches the top sooner.
  const room = climbs.filter((point) => point.climb > 0).map((point) => (point.ground - topOf(view)) / point.climb);
  const factor = Math.max(0, Math.min((apexFt * pixelsPerFoot(view, apexFt)) / climb, ...room));
  return points.map((point) => ({ ...point, height: point.height * factor }));
}

/** Beside the landing and above it, in rem: the words that say how far off the line it is. */
const LANDING_ROOM = 1.6;
/** The camera never comes closer than this, in yards, so a chip still looks like one. */
const LEAST_ABOVE = 20;
/** Upright, a flight to the side would run under the sentence below the big number. */
const ABOVE_TOP_PORTRAIT = [15, 0.47];
/** How much wider than long the picture may be stretched. */
const MOST_STRETCH = 3;

/** Straight down on the same spot of the picture, high enough to see every given flight whole. */
export function aboveView(size: SceneSize, flights: FlightPoint[][]): SceneView {
  const behind = rangeView(size);
  const { width, height, rem, portrait } = behind;
  const centerX = width * (portrait ? 0.5 : 0.7);
  const tee: ScreenPoint = { x: centerX, y: height * (portrait ? 0.92 : 0.86) };
  const [topRem, topShare] = portrait ? ABOVE_TOP_PORTRAIT : TOP;
  const up = tee.y - Math.min(rem * topRem, height * topShare) - rem * LANDING_ROOM;
  const aside = width * (portrait ? 0.42 : 0.25);
  let far = LEAST_ABOVE;
  let wide = 0;
  for (const point of flights.flat()) {
    far = Math.max(far, point.distance);
    wide = Math.max(wide, Math.abs(point.lateral));
  }
  const fits = wide > 0 ? aside / wide : Infinity;
  const along = Math.max(0, Math.min(up / far, fits));
  return { ...behind, centerX, above: { tee, along, across: Math.min(along * MOST_STRETCH, fits) } };
}

const SMOOTH_POINTS = 60;

/** Cuts the corners of a path with few samples: a chip's are stored to the tenth of a yard. Its ends stay put. */
export function smoothFlight(points: FlightPoint[]): FlightPoint[] {
  let path = points;
  while (path.length > 2 && path.length < SMOOTH_POINTS) {
    const cut: FlightPoint[] = [path[0]];
    for (let index = 0; index < path.length - 1; index += 1) {
      const from = path[index];
      const to = path[index + 1];
      const between = (share: number): FlightPoint => ({
        distance: from.distance + (to.distance - from.distance) * share,
        height: from.height + (to.height - from.height) * share,
        lateral: from.lateral + (to.lateral - from.lateral) * share,
        time: from.time + (to.time - from.time) * share,
      });
      if (index > 0) cut.push(between(0.25));
      if (index < path.length - 2) cut.push(between(0.75));
    }
    cut.push(path[path.length - 1]);
    path = cut;
  }
  return path;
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

function drawSky(ctx: CanvasRenderingContext2D, view: SceneView): void {
  const { width, height, horizon } = view;
  const sky = ctx.createLinearGradient(0, 0, 0, horizon);
  sky.addColorStop(0, '#1b4350');
  sky.addColorStop(0.55, '#4f7b80');
  sky.addColorStop(0.86, '#dca27c');
  sky.addColorStop(1, '#f6c793');
  ctx.fillStyle = sky;
  ctx.fillRect(0, -view.head, width, view.head + horizon + 2);

  const sunX = view.centerX + width * 0.06;
  const glow = ctx.createRadialGradient(sunX, horizon, 4, sunX, horizon, height * 0.5);
  glow.addColorStop(0, 'rgba(255,232,190,0.85)');
  glow.addColorStop(1, 'rgba(255,220,170,0)');
  ctx.fillStyle = glow;
  ctx.fillRect(0, -view.head, width, view.head + horizon);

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

/** Close together near the camera, where a straight edge covers the most screen. */
const STRIPE_YARDS = [...Array.from({ length: 66 }, (_, index) => index * 4 - 60), 260, 360, 520, 900];

function drawTurf(ctx: CanvasRenderingContext2D, view: SceneView): void {
  const { width, height, horizon } = view;
  const turf = ctx.createLinearGradient(0, horizon, 0, height);
  turf.addColorStop(0, '#6f9a63');
  turf.addColorStop(0.3, '#3f7a50');
  turf.addColorStop(1, '#1f4f3b');
  ctx.fillStyle = turf;
  ctx.fillRect(0, horizon, width, height + view.foot - horizon);

  // Mowing stripes run to the horizon and carry the perspective.
  ctx.fillStyle = 'rgba(255,245,200,0.055)';
  for (let stripe = -286; stripe < 286; stripe += 22) {
    const edge = (lateral: number) =>
      STRIPE_YARDS.map((yards) => yards * view.scale)
        .filter((yards) => depthOf(view, yards, lateral * view.scale) > NEAREST)
        .map((yards) => project(view, yards, 0, lateral * view.scale));
    trace(ctx, [...edge(stripe), ...edge(stripe + 11).reverse()]);
    ctx.fill();
  }
}

/** Placed by where it stands in the picture, so the camera's angle leaves no gap in the woods. */
function drawPine(ctx: CanvasRenderingContext2D, view: SceneView, depth: number, across: number, tall: number): void {
  const ratio = view.focal / depth;
  // The woods stay as far off as ever when the camera steps in.
  const base = { x: view.centerX + across * ratio, y: view.horizon + (view.eye.height / view.scale) * ratio };
  const top = base.y - tall * ratio;
  const drop = base.y - top;
  const half = drop * 0.3;
  const haze = Math.min(1, depth / FARTHEST_PINE);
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

const NEAREST_PINE = 190;
const FARTHEST_PINE = 560;

function drawPines(ctx: CanvasRenderingContext2D, view: SceneView): void {
  const random = seeded(9);
  const pines = Array.from({ length: 50 }, () => {
    const depth = NEAREST_PINE + random() * (FARTHEST_PINE - NEAREST_PINE);
    const reach = (depth * view.width) / view.focal;
    return { depth, across: random() * 1.05 * reach - (view.centerX / view.width) * reach, tall: 9 + random() * 9 };
  });
  pines.sort((a, b) => b.depth - a.depth);
  for (const pine of pines) {
    drawPine(ctx, view, pine.depth, pine.across, pine.tall);
  }
}

/** Between the yardage lines, in display units, and how far they reach to each side. */
const YARDAGE_STEP = 50;
const CHIP_YARDAGE_STEP = 10;
const YARDAGE_HALF_WIDTH = 26;

function drawYardages(ctx: CanvasRenderingContext2D, view: SceneView, yardsPerUnit: number, labels: boolean): void {
  const text = view.rem * 0.58;
  ctx.font = `500 ${text}px Outfit, sans-serif`;
  ctx.textAlign = 'left';
  const step = view.scale < 1 ? CHIP_YARDAGE_STEP : YARDAGE_STEP;
  const reach = YARDAGE_HALF_WIDTH * view.scale;
  let last = Infinity;
  for (let mark = step; mark <= step * 6; mark += step) {
    const left = project(view, mark * yardsPerUnit, 0, -reach);
    const right = project(view, mark * yardsPerUnit, 0, reach);
    // They crowd together toward the horizon; past the first that will not fit, none do.
    if (last - right.y < text) break;
    last = right.y;
    ctx.strokeStyle = 'rgba(255,250,235,0.28)';
    ctx.lineWidth = 1.2;
    trace(ctx, [left, right]);
    ctx.stroke();
    if (labels && right.x + text * 2.4 < view.width) {
      const at = [right.x + text * 0.5, right.y + text * 0.35] as const;
      ctx.strokeStyle = 'rgba(11,24,19,0.4)';
      ctx.lineWidth = text * 0.3;
      ctx.lineJoin = 'round';
      ctx.strokeText(String(mark), ...at);
      ctx.fillStyle = 'rgba(255,250,235,0.85)';
      ctx.fillText(String(mark), ...at);
    }
  }
}

const ABOVE_MARKS = 5;
const STRIPE_WIDTH_YARDS = 11;

/** The range from straight over it: mown stripes, the target line and the distances. */
function drawFromAbove(
  ctx: CanvasRenderingContext2D,
  view: SceneView,
  { tee, along, across }: AboveCamera,
  yardsPerUnit: number,
  labels: boolean
): void {
  const { width, rem } = view;
  const bottom = view.height + view.foot;
  const turf = ctx.createLinearGradient(0, 0, width, bottom);
  // The low sun comes from the same side as in the other view.
  turf.addColorStop(0, '#2c6049');
  turf.addColorStop(1, '#4b8257');
  ctx.fillStyle = turf;
  ctx.fillRect(0, -view.head, width, view.head + bottom);

  const stripe = Math.max(STRIPE_WIDTH_YARDS * along, rem * 0.8);
  ctx.fillStyle = 'rgba(255,245,200,0.05)';
  for (let x = tee.x - stripe / 2 - Math.ceil(tee.x / stripe / 2) * stripe * 2; x < width; x += stripe * 2) {
    ctx.fillRect(x, -view.head, stripe, view.head + bottom);
  }
  // As dark behind the header's buttons as the evening sky is.
  const dusk = ctx.createLinearGradient(0, 0, 0, view.height * 0.45);
  dusk.addColorStop(0, 'rgba(11,32,39,0.6)');
  dusk.addColorStop(1, 'rgba(11,32,39,0)');
  ctx.fillStyle = dusk;
  ctx.fillRect(0, -view.head, width, view.head + view.height * 0.45);

  const text = rem * 0.58;
  const reach = width * (view.portrait ? 0.36 : 0.19);
  const top = view.portrait ? Math.min(rem * ABOVE_TOP_PORTRAIT[0], view.height * ABOVE_TOP_PORTRAIT[1]) : rem * 3.6;
  ctx.font = `500 ${text}px Outfit, sans-serif`;
  ctx.textAlign = 'left';
  ctx.lineWidth = 1.2;
  const pixelsPerUnit = along * yardsPerUnit;
  const step = niceStep((tee.y - top) / pixelsPerUnit, ABOVE_MARKS);
  for (let mark = step; tee.y - mark * pixelsPerUnit > top; mark += step) {
    const y = tee.y - mark * pixelsPerUnit;
    ctx.strokeStyle = 'rgba(255,250,235,0.22)';
    trace(ctx, [
      { x: tee.x - reach, y },
      { x: tee.x + reach, y },
    ]);
    ctx.stroke();
    if (labels) {
      ctx.fillStyle = 'rgba(255,250,235,0.8)';
      ctx.fillText(String(Number(mark.toFixed(1))), tee.x + reach + text * 0.5, y + text * 0.35);
    }
  }
  const aside = niceStep(reach / (across * yardsPerUnit), 2);
  for (const side of [-1, 1]) {
    const x = tee.x + side * aside * across * yardsPerUnit;
    ctx.strokeStyle = 'rgba(255,250,235,0.14)';
    trace(ctx, [
      { x, y: tee.y },
      { x, y: top },
    ]);
    ctx.stroke();
    if (labels) {
      const letter = t(side < 0 ? 'flight.leftShort' : 'flight.rightShort');
      ctx.fillStyle = 'rgba(255,250,235,0.7)';
      ctx.fillText(`${Number(aside.toFixed(1))} ${letter}`, x + text * 0.4, tee.y - text * 0.4);
    }
  }
  ctx.strokeStyle = 'rgba(255,250,235,0.5)';
  ctx.setLineDash([rem * 0.25, rem * 0.3]);
  trace(ctx, [tee, { x: tee.x, y: top }]);
  ctx.stroke();
  ctx.setLineDash([]);
}

/** Everything that stays put during a flight. */
export function drawBackdrop(
  ctx: CanvasRenderingContext2D,
  view: SceneView,
  yardsPerUnit: number,
  labels = true
): void {
  if (view.above) {
    drawFromAbove(ctx, view, view.above, yardsPerUnit, labels);
  } else {
    drawSky(ctx, view);
    drawTurf(ctx, view);
    drawPines(ctx, view);
    drawYardages(ctx, view, yardsPerUnit, labels);
  }
  // Darkens the side the big number stands on.
  const shade = ctx.createLinearGradient(0, 0, view.width * (view.portrait ? 0.85 : 0.56), 0);
  shade.addColorStop(0, 'rgba(11,32,39,0.84)');
  shade.addColorStop(1, 'rgba(11,32,39,0)');
  ctx.fillStyle = shade;
  ctx.fillRect(0, -view.head, view.width, view.head + view.height + view.foot);
  if (view.foot > 0) {
    // Dusk settles over the near grass, where the small numbers and the tabs stand.
    const from = view.height * (view.portrait ? 1 : 0.8) - (view.portrait ? view.foot * 0.2 : 0);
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
  /** The same ball had it kept its first direction, as far as it has flown; absent when its curve is not known. */
  straight?: FlightPoint[];
  /** From 0 while the ball is in the air to 1 once its line has come to rest. */
  settled: number;
  /** Broken: nobody read the direction, or the launch or speed is a guess. */
  broken: boolean;
  /** Earlier shots with this club: where they came down, and from above how they got there. */
  earlier: FlightPoint[][];
  /** How much of the way to the view from above the camera is; the earlier lines come up with it. */
  overhead: number;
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

const EARLIER_STRENGTH = 0.24;
/** The latest of them; more lines than this run together into one shape. */
const EARLIER_LINES = 20;

export function drawFlight(ctx: CanvasRenderingContext2D, view: SceneView, drawing: FlightDrawing): void {
  const unit = view.rem / 24;
  if (drawing.targetYards !== undefined) {
    drawTarget(ctx, view, drawing.targetYards);
  }
  if (drawing.overhead > 0) {
    ctx.strokeStyle = `rgba(255,250,235,${EARLIER_STRENGTH * drawing.overhead})`;
    ctx.lineWidth = 1.6 * unit;
    ctx.lineJoin = 'round';
    for (const flight of drawing.earlier.slice(-EARLIER_LINES)) {
      trace(
        ctx,
        flight.map((point) => project(view, point.distance, 0, point.lateral))
      );
      ctx.stroke();
    }
  }
  ctx.fillStyle = 'rgba(255,250,235,0.5)';
  for (const flight of drawing.earlier) {
    const landing = flight[flight.length - 1];
    const spot = project(view, landing.distance, 0, landing.lateral);
    ctx.beginPath();
    ctx.ellipse(spot.x, spot.y, 3.4 * unit, (1.8 + 1.2 * drawing.overhead) * unit, 0, 0, Math.PI * 2);
    ctx.fill();
  }

  // A ball alone on the grass would look like one waiting to be hit.
  if (drawing.flown.length === 0) return;
  ctx.save();
  ctx.globalAlpha = drawing.opacity;
  drawBall(ctx, view, drawing);
  ctx.restore();
}

/** The line at the tee, halfway and at the ball: in the air a tail behind the ball, at rest one solid line. */
const TAIL = [0.05, 1];
const MIDDLE = [0.42, 1];
const HEAD = [1, 1];
const HEAD_WIDTH = [6, 4.6];
const TAIL_WIDTH = [1.2, 4.6];

/** A curve smaller than this, in yards, is not told apart from a straight ball. */
const LEAST_CURVE = 1;

/** The flight had it never curved: where the ball started, for the real one to bend away from. */
export function straightFlight(points: FlightPoint[], startDeg: number): FlightPoint[] | undefined {
  const slope = Math.tan((startDeg * Math.PI) / 180);
  const straight = points.map((point) => ({ ...point, lateral: point.distance * slope }));
  const end = points.length - 1;
  const curves = end > 0 && Math.abs(points[end].lateral - straight[end].lateral) >= LEAST_CURVE;
  return curves ? straight : undefined;
}

/** On the grass: the straight line in dashes, the way the ball really went, and the ground between them lit up. */
function drawCurve(
  ctx: CanvasRenderingContext2D,
  view: SceneView,
  flown: FlightPoint[],
  straight: FlightPoint[]
): void {
  const unit = view.rem / 24;
  const onGrass = (point: FlightPoint) => project(view, point.distance, 0, point.lateral);
  const start = straight.map(onGrass);
  const real = flown.map(onGrass);
  ctx.fillStyle = 'rgba(255,212,0,0.42)';
  trace(ctx, [...real, ...[...start].reverse()]);
  ctx.fill();
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.strokeStyle = 'rgba(255,253,244,0.9)';
  ctx.lineWidth = 2 * unit;
  ctx.setLineDash([7 * unit, 6 * unit]);
  trace(ctx, start);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.strokeStyle = 'rgba(255,253,244,0.95)';
  ctx.lineWidth = 2.6 * unit;
  trace(ctx, real);
  ctx.stroke();
}

type Fade = (color: string, strength: number) => CanvasGradient | string;

/** A line that thickens toward the ball: one filled shape, so that nothing overlaps while it fades. */
function traceTapered(ctx: CanvasRenderingContext2D, points: ScreenPoint[], from: number, to: number): void {
  const last = points.length - 1;
  const side = points.map((point, index) => {
    const before = points[Math.max(0, index - 1)];
    const after = points[Math.min(last, index + 1)];
    const length = Math.hypot(after.x - before.x, after.y - before.y) || 1;
    const half = (from + ((to - from) * index) / last) / 2;
    return { x: (-(after.y - before.y) / length) * half, y: ((after.x - before.x) / length) * half, point };
  });
  trace(ctx, [
    ...side.map(({ x, y, point }) => ({ x: point.x + x, y: point.y + y })),
    ...side.reverse().map(({ x, y, point }) => ({ x: point.x - x, y: point.y - y })),
  ]);
}

/** The latest ball: its path, its shadow on the grass and where it is. */
function drawBall(ctx: CanvasRenderingContext2D, view: SceneView, drawing: FlightDrawing): void {
  const unit = view.rem / 24;
  const { flown, broken, settled } = drawing;
  const tee = project(view, 0, 0, 0);
  ctx.fillStyle = 'rgba(8,30,24,0.45)';
  ctx.beginPath();
  ctx.ellipse(tee.x - 4 * unit, tee.y + 4 * unit, 10 * unit, 3.4 * unit, 0, 0, Math.PI * 2);
  ctx.fill();

  const dot = (at: ScreenPoint, radius: number) => {
    ctx.fillStyle = '#fffdf4';
    ctx.beginPath();
    ctx.arc(at.x, at.y, radius, 0, Math.PI * 2);
    ctx.fill();
  };
  if (flown.length < 2) {
    dot({ x: tee.x, y: tee.y - 2 * unit }, 6.5 * unit);
    return;
  }

  const rest = ([flying, still]: number[]) => flying + (still - flying) * settled;
  const shadow = flown.map((point) => project(view, point.distance, 0, point.lateral));
  const flight = flown.map((point) => project(view, point.distance, point.height, point.lateral));
  const ball = flight[flight.length - 1];
  const under = shadow[shadow.length - 1];
  // Both lines fade along the ground, so the shadow is as faint as the flight above it.
  const fade: Fade = (color, strength) => {
    const gradient = ctx.createLinearGradient(tee.x, tee.y, under.x, under.y);
    gradient.addColorStop(0, `rgba(${color},${rest(TAIL) * strength})`);
    gradient.addColorStop(0.5, `rgba(${color},${rest(MIDDLE) * strength})`);
    gradient.addColorStop(1, `rgba(${color},${rest(HEAD) * strength})`);
    return gradient;
  };
  const line = (points: ScreenPoint[], color: string, strength: number, extra: number) => {
    const width = rest(HEAD_WIDTH);
    if (broken) {
      ctx.strokeStyle = fade(color, strength);
      ctx.lineWidth = (width * 0.75 + extra) * unit;
      trace(ctx, points);
      ctx.stroke();
      return;
    }
    ctx.fillStyle = fade(color, strength);
    traceTapered(ctx, points, Math.max(0.6, rest(TAIL_WIDTH) + extra) * unit, (width + extra) * unit);
    ctx.fill();
  };
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  if (broken) ctx.setLineDash([3 * unit, 10 * unit]);
  if (!broken && drawing.straight && drawing.straight.length > 1) {
    drawCurve(ctx, view, flown, drawing.straight);
  } else {
    line(shadow, '8,30,24', 0.42, -1.6);
  }
  line(flight, '120,28,10', 0.4, 3.4);
  line(flight, '255,115,82', 1, 0);
  ctx.setLineDash([]);

  // In the air the ball has a soft glow, gone once it lies still.
  const glow = 0.5 * (1 - settled);
  if (glow > 0) {
    const reach = 20 * unit;
    const light = ctx.createRadialGradient(ball.x, ball.y, 0, ball.x, ball.y, reach);
    light.addColorStop(0, `rgba(255,214,180,${glow})`);
    light.addColorStop(1, 'rgba(255,214,180,0)');
    ctx.fillStyle = light;
    ctx.fillRect(ball.x - reach, ball.y - reach, reach * 2, reach * 2);
  }
  dot(ball, 6.5 * unit);
}
