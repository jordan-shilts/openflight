import { useLayoutEffect, useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from 'react';
import { DEFAULT_BALL_DISTANCE_M, heightToShare, RANGES, roomLayout, shareToHeight, snapped } from './roomLayout';
import type { Room, RoomPart, RoomSize } from './roomLayout';

/** The kiosk's own size, until the box is measured. */
const KIOSK_SIZE: RoomSize = { width: 1024, height: 528, rem: 24, underSteps: true };
/** A tap wanders a little; past this it is a drag. */
const DRAG_STARTS_PX = 10;
const PARTS: RoomPart[] = ['height', 'ball', 'net'];

interface RoomPictureProps {
  room: Room;
  /** On the course a flag stands where the net would. */
  course: boolean;
  /** An inch, or a centimetre. */
  step: number;
  /** The part being set, or none. */
  selected: RoomPart | null;
  onSelect: (part: RoomPart | null) => void;
  /** Where the part is under the finger; null when the drag is called off. */
  onPreview: (part: RoomPart, metres: number | null) => void;
  onDrop: (part: RoomPart, metres: number) => void;
  /** What stands at each number's place. */
  number: (part: RoomPart) => ReactNode;
  children?: ReactNode;
}

interface Held {
  part: RoomPart;
  pointer: number;
  startX: number;
  startY: number;
  from: number;
  scale: number;
  to: number | null;
}

function useRoomSize() {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState(KIOSK_SIZE);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return undefined;
    const measure = () =>
      setSize({
        width: element.clientWidth,
        height: element.clientHeight,
        rem: parseFloat(getComputedStyle(document.documentElement).fontSize) || 16,
        underSteps: getComputedStyle(element).position === 'absolute',
      });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, size] as const;
}

/**
 * The room from the side: how high the radar is, and how far the ball and the
 * net are from the monitor. Take hold of any of them and drag.
 */
export function RoomPicture({
  room,
  course,
  step,
  selected,
  onSelect,
  onPreview,
  onDrop,
  number,
  children,
}: RoomPictureProps) {
  const [ref, size] = useRoomSize();
  const [held, setHeld] = useState<Held | null>(null);
  const { width, height, rem } = size;
  const layout = roomLayout(room, size, held?.scale);
  const { floor, top, front, ballX, endX, monitor, radar, heightX, lines, numbers } = layout;
  const tick = 0.35 * rem;

  const press = (part: RoomPart) => (event: PointerEvent<HTMLElement>) => {
    if (held) return;
    onSelect(part);
    const from = part === 'ball' ? (room.ball ?? DEFAULT_BALL_DISTANCE_M) : room[part];
    if (from === null) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    const { pointerId: pointer, clientX: startX, clientY: startY } = event;
    setHeld({ part, pointer, startX, startY, from, scale: layout.scale, to: null });
  };
  const move = (event: PointerEvent<HTMLElement>) => {
    if (held?.pointer !== event.pointerId) return;
    const { part, from, scale } = held;
    const { min, max } = RANGES[part];
    const moved = part === 'height' ? held.startY - event.clientY : event.clientX - held.startX;
    if (held.to === null && Math.abs(moved) < DRAG_STARTS_PX) return;
    const wanted =
      part === 'height' ? shareToHeight(heightToShare(from) + moved / (floor - top)) : from + moved / scale;
    // A net off the picture could not be seen moving; let go, and it is drawn to fit again.
    const edge = part === 'height' ? max : (width - rem - front) / scale;
    const onStep = (metres: number) => snapped(metres, step, min, Math.min(max, edge));
    // Back where it was is no move at all, also from a distance that is not a whole inch.
    const to = onStep(wanted) === onStep(from) ? from : onStep(wanted);
    setHeld({ ...held, to });
    onPreview(part, to);
  };
  const end = (keep: boolean) => (event: PointerEvent<HTMLElement>) => {
    if (held?.pointer !== event.pointerId) return;
    setHeld(null);
    if (held.to === null) return;
    if (keep && held.to !== held.from) onDrop(held.part, held.to);
    else onPreview(held.part, null);
  };

  /** What a finger takes hold of, much larger than the part. The numbers do the same for a keyboard. */
  const grip = (part: RoomPart, left: number, right: number, gripTop: number) => (
    <div
      className={`room__grip room__grip--${part}`}
      data-selected={selected === part || undefined}
      style={{ left, top: gripTop, width: Math.min(right, width) - left, height: floor + 2 * rem - gripTop }}
      onPointerDown={press(part)}
      onPointerMove={move}
      onPointerUp={end(true)}
      onPointerCancel={end(false)}
      aria-hidden="true"
    />
  );
  /** Yellow in hand, and the others step back. */
  const state = (part: RoomPart) => ({
    'data-selected': selected === part || undefined,
    'data-back': (selected !== null && selected !== part) || undefined,
  });
  const length = (part: 'ball' | 'net', to: number) => (
    <path
      className="room-picture__length"
      {...state(part)}
      d={`M${front} ${lines[part]}H${to}M${front} ${lines[part] - tick}v${2 * tick}M${to} ${lines[part] - tick}v${2 * tick}`}
    />
  );
  /** Which way the part in hand can go. */
  const arrows = (x: number, y: number, upright: boolean) => (
    <path
      className="room-picture__arrows"
      transform={`translate(${x} ${y}) rotate(${upright ? 90 : 0}) scale(${rem})`}
      d="M-1.1 -.4l-.4 .4l.4 .4M1.1 -.4l.4 .4l-.4 .4"
    />
  );

  const ballRadius = 0.5 * rem;
  const stand = monitor.x + monitor.width / 2;

  return (
    <div className="room" ref={ref} style={{ '--room-floor': `${floor}px` } as CSSProperties}>
      <svg
        className="setup-drawing room-picture"
        viewBox={`0 0 ${width} ${height}`}
        aria-hidden="true"
        onClick={() => onSelect(null)}
      >
        <rect className="room-picture__empty" width={width} height={height} />
        {room.net !== null ? (
          <path className="room-picture__net" {...state('net')} d={`M${endX} ${top + 0.6 * rem}V${floor}`} />
        ) : course ? (
          <g data-back={selected !== null || undefined}>
            <path className="room-picture__pole" d={`M${endX} ${top + 0.6 * rem}V${floor}`} />
            <path
              className="setup-drawing__flag"
              d={`M${endX} ${top + 0.6 * rem}l${-1.8 * rem} ${0.6 * rem}l${1.8 * rem} ${0.6 * rem}z`}
            />
          </g>
        ) : null}

        {monitor.bottom < floor ? (
          <path className="room-picture__pole" d={`M${stand} ${monitor.bottom}V${floor}`} />
        ) : null}
        <rect
          className="room-picture__monitor"
          x={monitor.x}
          y={monitor.top}
          width={monitor.width}
          height={monitor.bottom - monitor.top}
          rx={0.7 * rem}
        />
        <circle className="room-picture__radar" cx={radar.x} cy={radar.y} r={0.55 * rem} />
        <path
          className="room-picture__level"
          {...state('height')}
          d={`M${radar.x + 0.8 * rem} ${radar.y}H${heightX - tick}`}
        />
        <path
          className="room-picture__length room-picture__length--up"
          {...state('height')}
          d={`M${heightX} ${radar.y}V${floor - 2}M${heightX - tick} ${radar.y}h${2 * tick}M${heightX - tick} ${floor - 2}h${2 * tick}`}
        />

        <circle
          className="room-picture__ball"
          data-selected={selected === 'ball' || undefined}
          cx={ballX}
          cy={floor - ballRadius}
          r={ballRadius}
        />
        {length('ball', ballX)}
        {room.net !== null ? length('net', endX) : null}

        {selected === 'height' ? arrows(radar.x, radar.y, true) : null}
        {selected === 'ball' ? arrows(ballX, floor - ballRadius, false) : null}
        {selected === 'net' && room.net !== null ? arrows(endX, (top + floor) / 2, false) : null}
      </svg>

      {room.net !== null ? grip('net', endX - 3 * rem, endX + 3 * rem, top) : null}
      {grip('height', 0, heightX + 0.8 * rem, top)}
      {grip('ball', Math.max(front + 0.2 * rem, ballX - 3 * rem), ballX + 3 * rem, floor - 5 * rem)}

      {PARTS.map((part) => (
        <div
          key={part}
          className={`room__number room__number--${part}`}
          {...state(part)}
          style={{ left: numbers[part].x, top: numbers[part].y }}
        >
          {number(part)}
        </div>
      ))}
      {children}
    </div>
  );
}
