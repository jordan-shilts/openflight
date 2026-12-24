/** The parts of the room whose place Setup keeps. */
export type RoomPart = 'ball' | 'net' | 'height';

export interface Room {
  /** Null before it is known: it is drawn at the usual place. */
  ball: number | null;
  /** Null with the net off. Measured from the monitor, as the ball is. */
  net: number | null;
  height: number;
}

export interface RoomSize {
  width: number;
  height: number;
  /** One rem in pixels. */
  rem: number;
  /** The steps lie over the top of the picture. */
  underSteps: boolean;
}

/** Friendly limits. The server has the final say on what it accepts. */
export const RANGES: Record<RoomPart, { min: number; max: number }> = {
  ball: { min: 0.6, max: 6 },
  net: { min: 1, max: 15 },
  height: { min: 0.02, max: 1.5 },
};
/** OpenFlight's default, where the ball is drawn and minus and plus begin before it is set. */
export const DEFAULT_BALL_DISTANCE_M = 1.575;
/** The recorder ignores a net nearer than this past the ball: no ball flies into it. */
export const MIN_NET_PAST_BALL_M = 1.5;

export interface RoomLayout {
  /** Pixels to a metre along the floor. */
  scale: number;
  floor: number;
  /** The highest anything is drawn. */
  top: number;
  /** The monitor's front, where both distances start. */
  front: number;
  ballX: number;
  /** The net, or the flag that stands there with the net off. */
  endX: number;
  monitor: { x: number; width: number; top: number; bottom: number };
  radar: { x: number; y: number };
  /** The line from the floor up to the radar. */
  heightX: number;
  /** The two lengths, one under the other. */
  lines: { ball: number; net: number };
  /** Where each number stands: the middle of its top edge, or its left end for the height. */
  numbers: Record<RoomPart, { x: number; y: number }>;
}

const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), Math.max(min, max));

/** How many metres the floor in the picture is long. */
function spanOf({ ball, net }: Room): number {
  const shownBall = ball ?? DEFAULT_BALL_DISTANCE_M;
  return net === null ? shownBall * 2.4 : Math.max(net, shownBall * 1.15);
}

/*
 * To the floor's scale the radar's 6 inches would be a few pixels. Its height
 * is drawn larger, on a scale of its own that spreads the low heights out: it
 * still goes up and down with the number, as far as the picture has room.
 */
const LOWEST = 0.12;
const HIGHEST = 0.76;
const HEIGHT_SPAN = Math.log(RANGES.height.max / RANGES.height.min);

/** How far up the wall a height is drawn, from 0 to 1. */
export function heightToShare(metres: number): number {
  const share = Math.log(clamp(metres, RANGES.height.min, RANGES.height.max) / RANGES.height.min) / HEIGHT_SPAN;
  return LOWEST + (HIGHEST - LOWEST) * share;
}

export function shareToHeight(share: number): number {
  return RANGES.height.min * Math.exp(((share - LOWEST) / (HIGHEST - LOWEST)) * HEIGHT_SPAN);
}

/** An upright phone: its two distances stand one under the other. */
const NARROW_REM = 34;

/** Where everything goes. `fixedScale` holds the floor still while a finger drags a part along it. */
export function roomLayout(room: Room, { width, height, rem, underSteps }: RoomSize, fixedScale?: number): RoomLayout {
  const narrow = width < NARROW_REM * rem;
  const floor = height - (narrow ? 11.6 : 7) * rem;
  const top = (underSteps ? 4.8 : 1) * rem;
  const wall = floor - top;

  const monitorWidth = (narrow ? 3.2 : 5.5) * rem;
  const x = (narrow ? 0.8 : 3) * rem;
  const front = x + monitorWidth;
  const farthest = width - (narrow ? 1.6 : 4.5) * rem;
  const scale = fixedScale ?? (farthest - front) / spanOf(room);
  const at = (metres: number) => front + metres * scale;

  const radarY = floor - heightToShare(room.height) * wall;
  const monitor = {
    x,
    width: monitorWidth,
    top: radarY - 0.24 * wall,
    // Resting on the floor, or up on a stand.
    bottom: Math.min(floor, radarY + 0.44 * wall),
  };
  const heightX = front + 1.3 * rem;
  const firstNumber = floor + 2.1 * rem;

  return {
    scale,
    floor,
    top,
    front,
    ballX: at(room.ball ?? DEFAULT_BALL_DISTANCE_M),
    endX: room.net === null ? farthest : at(room.net),
    monitor,
    radar: { x: front - 1.3 * rem, y: radarY },
    heightX,
    lines: { ball: floor + 0.8 * rem, net: floor + 1.6 * rem },
    numbers: {
      height: { x: heightX + 0.9 * rem, y: floor - 5.6 * rem },
      ball: { x: narrow ? width / 2 : Math.max(0.32 * width, 8 * rem), y: firstNumber },
      net: narrow ? { x: width / 2, y: firstNumber + 4.7 * rem } : { x: 0.75 * width, y: firstNumber },
    },
  };
}

/** A place on a whole inch or centimetre, inside the limits. */
export function snapped(metres: number, step: number, min: number, max: number): number {
  const steps = (value: number, round: (steps: number) => number) => round(Number((value / step).toFixed(6)));
  return Number((clamp(steps(metres, Math.round), steps(min, Math.ceil), steps(max, Math.floor)) * step).toFixed(4));
}

/** A net nearer than any ball could be hit into: most likely measured from the ball. */
export function netTooClose({ ball, net }: Pick<Room, 'ball' | 'net'>): boolean {
  return ball !== null && net !== null && net < ball + MIN_NET_PAST_BALL_M;
}
