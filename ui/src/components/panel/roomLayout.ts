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
}

/** OpenFlight's default, where the ball is drawn and minus and plus begin before it is set. */
export const DEFAULT_BALL_DISTANCE_M = 1.575;
/** The recorder ignores a net nearer than this past the ball: no ball flies into it. */
export const MIN_NET_PAST_BALL_M = 1.5;

const GOLFER_M = 1.75;
const NET_M = 2.5;
const MONITOR_M = 0.28;
/** What a finger needs, whatever the text size. */
const MIN_TAG_PX = 44;
const TAG_WIDTHS_REM: Record<RoomPart, number> = { ball: 7.6, net: 7.6, height: 6.6 };

export interface TagBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface RoomLayout {
  /** Too low for the words over the picture: they go beside minus and plus. */
  compact: boolean;
  /** Pixels to a metre along the floor: ball, net and golfer are to one scale. */
  scale: number;
  ground: number;
  front: number;
  ballX: number;
  /** The net, or the flag that stands there with the net off. */
  endX: number;
  monitor: { x: number; top: number; bottom: number; width: number };
  lensY: number;
  golfer: number;
  netTop: number;
  /** The top of the ball's flight. */
  apex: number;
  /** The two lengths, each with its own row under the floor line. */
  rows: { ball: number; net: number };
  tags: Record<RoomPart, TagBox>;
  /** The middle of the free stretch from ball to net, when its length can be written there. */
  gapX: number | null;
}

const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), Math.max(min, max));

/** How many metres the floor in the picture is long. */
function spanOf({ ball, net }: Room): number {
  const shownBall = ball ?? DEFAULT_BALL_DISTANCE_M;
  return net === null ? shownBall * 2.4 : Math.max(net, shownBall * 1.15);
}

/** Where everything goes. `fixedScale` holds the floor still while a finger drags a part along it. */
export function roomLayout(room: Room, { width, height, rem }: RoomSize, fixedScale?: number): RoomLayout {
  const pad = 0.6 * rem;
  const tagHeight = Math.max(MIN_TAG_PX, 2.1 * rem);
  const ground = height - 2 * tagHeight - 3 * pad;
  const compact = ground < 5.5 * rem;
  /** The headline's line stays clear. */
  const sky = Math.max(0, ground - (compact ? 0.6 : 2.4) * rem);

  const front = 4.2 * rem;
  // Room for the arrow beside the net, and on a low picture for the round "i" too.
  const farthest = width - (compact ? 4.6 : 2.4) * rem;
  const scale = fixedScale ?? (farthest - front) / spanOf(room);
  // Too tall for the picture, golfer and net shrink together.
  const upScale = Math.min(scale, sky / NET_M);
  const at = (metres: number) => front + metres * scale;
  const ballX = at(room.ball ?? DEFAULT_BALL_DISTANCE_M);
  const endX = room.net === null ? farthest : at(room.net);

  const monitorHeight = clamp(MONITOR_M * scale, 2 * rem, 3 * rem);
  // High on a stand, the lens still stays in the picture.
  const lensY = ground - clamp(room.height * scale, 0.5 * rem, sky - monitorHeight / 2);
  const bottom = Math.min(ground, lensY + monitorHeight / 2);
  const monitor = { x: front - 1.7 * rem, width: 1.7 * rem, top: bottom - monitorHeight, bottom };

  const tag = (part: RoomPart, centre: number, y: number, minX = pad): TagBox => {
    const tagWidth = TAG_WIDTHS_REM[part] * rem;
    return { x: clamp(centre - tagWidth / 2, minX, width - pad - tagWidth), y, width: tagWidth, height: tagHeight };
  };
  const ballRow = ground + pad;
  const netRow = ballRow + tagHeight + pad;
  const above = monitor.top - tagHeight - pad / 2;
  const tags = {
    // The monitor's name stands to the left of its row.
    ball: tag('ball', (front + ballX) / 2, ballRow, front),
    net: tag('net', (front + endX) / 2, netRow),
    // Over the monitor, or beside it when that would reach the headline.
    height:
      above >= (compact ? pad : 2.4 * rem)
        ? tag('height', front, above)
        : tag('height', front + pad + (TAG_WIDTHS_REM.height * rem) / 2, ground - tagHeight - pad / 2),
  };

  const gapFrom = Math.max(ballX, tags.ball.x + tags.ball.width) + pad;
  const gapX = room.net !== null && room.ball !== null && endX - gapFrom > 5 * rem ? (gapFrom + endX) / 2 : null;

  return {
    compact,
    scale,
    ground,
    front,
    ballX,
    endX,
    monitor,
    lensY,
    golfer: GOLFER_M * upScale,
    netTop: ground - NET_M * upScale,
    apex: ground - 2 * upScale,
    rows: { ball: ballRow + tagHeight / 2, net: netRow + tagHeight / 2 },
    tags,
    gapX,
  };
}

export interface DragOptions {
  /** The part's place when the finger came down. */
  from: number;
  /** How far the finger has gone since, to the right. */
  movedPx: number;
  scale: number;
  /** An inch, or a centimetre. */
  step: number;
  min: number;
  max: number;
}

/** The place a drag has come to, on a whole inch or centimetre. */
export function draggedTo({ from, movedPx, scale, step, min, max }: DragOptions): number {
  const steps = (metres: number, round: (value: number) => number) => round(Number((metres / step).toFixed(6)));
  const wanted = steps(from + movedPx / scale, Math.round);
  return Number((clamp(wanted, steps(min, Math.ceil), steps(max, Math.floor)) * step).toFixed(4));
}

/** A net nearer than any ball could be hit into: most likely measured from the ball. */
export function netTooClose({ ball, net }: Pick<Room, 'ball' | 'net'>): boolean {
  return ball !== null && net !== null && net < ball + MIN_NET_PAST_BALL_M;
}
