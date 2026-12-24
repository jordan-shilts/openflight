import { useLayoutEffect, useRef, useState, type PointerEvent, type ReactNode } from 'react';
import { useI18n } from '../../i18n/useI18n';
import { draggedTo, roomLayout, type Room, type RoomPart, type RoomSize } from './roomLayout';

/** The kiosk's own size, until the box is measured. */
const KIOSK_SIZE: RoomSize = { width: 976, height: 330, rem: 24 };
/** A finger resting on a part is not yet dragging it. */
const DRAG_STARTS_PX = 8;

export interface RoomDrag {
  step: number;
  ranges: Record<'ball' | 'net', { min: number; max: number }>;
  /** Where the part is under the finger; null when it is let go or the drag is called off. */
  onPreview: (part: RoomPart, metres: number | null) => void;
  onDrop: (part: 'ball' | 'net', metres: number) => void;
}

interface RoomPictureProps {
  room: Room;
  /** On the course a flag stands where the net would. */
  course: boolean;
  format: (metres: number) => string;
  /** The part being set, or none. */
  selected: RoomPart | null;
  onSelect: (part: RoomPart) => void;
  drag?: RoomDrag;
  /** The words over the picture. */
  children?: ReactNode;
}

interface Held {
  part: 'ball' | 'net';
  pointer: number;
  startX: number;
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
      });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, size] as const;
}

/** Someone about to swing, `height` tall, feet at 0,0: gives the room its size and its direction. */
function Golfer({ x, ground, height }: { x: number; ground: number; height: number }) {
  return (
    <g className="room-picture__golfer" transform={`translate(${x} ${ground}) scale(${height / 100})`}>
      <circle cx="0" cy="-91" r="7" />
      <path className="room-picture__body" d="M-9 -78Q0 -85 9 -78L7 -47H-7Z" />
      <path className="room-picture__limb" d="M-3 -48L-8 -25L-10 -3M3 -48L8 -25L10 -3" />
      <path className="room-picture__arm" d="M-10 -76L-11 -61L0 -46M10 -76L11 -61L0 -46" />
      <path className="room-picture__club" d="M0 -46V-3" />
    </g>
  );
}

/**
 * The room from the side, to scale: monitor, golfer, ball and net, with each
 * length drawn from where it is measured. Tap a part to set it; then drag it.
 */
export function RoomPicture({ room, course, format, selected, onSelect, drag, children }: RoomPictureProps) {
  const { t } = useI18n();
  const [ref, size] = useRoomSize();
  const [held, setHeld] = useState<Held | null>(null);
  const { width, height, rem } = size;
  const layout = roomLayout(room, size, held?.scale);
  const { ground, front, ballX, endX, monitor, lensY, rows, tags, gapX, apex } = layout;
  const tick = 0.35 * rem;

  const press = (part: RoomPart) => (event: PointerEvent<HTMLElement>) => {
    if (selected !== part) {
      onSelect(part);
      return;
    }
    const from = part === 'height' ? null : room[part];
    if (!drag || part === 'height' || from === null) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    setHeld({ part, pointer: event.pointerId, startX: event.clientX, from, scale: layout.scale, to: null });
  };
  const move = (event: PointerEvent<HTMLElement>) => {
    if (!drag || held?.pointer !== event.pointerId) return;
    const movedPx = event.clientX - held.startX;
    if (held.to === null && Math.abs(movedPx) < DRAG_STARTS_PX) return;
    const { min, max } = drag.ranges[held.part];
    const edge = (width - 0.9 * rem - front) / held.scale;
    const { from, scale } = held;
    const to = draggedTo({ from, movedPx, scale, step: drag.step, min, max: Math.min(max, edge) });
    setHeld({ ...held, to });
    drag.onPreview(held.part, to);
  };
  const end = (keep: boolean) => (event: PointerEvent<HTMLElement>) => {
    if (!drag || held?.pointer !== event.pointerId) return;
    setHeld(null);
    if (held.to === null) return;
    if (keep && held.to !== held.from) drag.onDrop(held.part, held.to);
    else drag.onPreview(held.part, null);
  };

  /** What a finger takes hold of. The buttons with the lengths do the same for a keyboard. */
  const grip = (part: RoomPart, x: number, top: number, gripWidth: number) => (
    <div
      className={`room__grip room__grip--${part}`}
      data-selected={selected === part || undefined}
      style={{ left: x - gripWidth / 2, top, width: gripWidth, height: ground + 0.5 * rem - top }}
      onPointerDown={press(part)}
      onPointerMove={move}
      onPointerUp={end(true)}
      onPointerCancel={end(false)}
      aria-hidden="true"
    />
  );

  const tag = (part: RoomPart, name: string, fullName: string, value: string) => {
    const box = tags[part];
    return (
      <button
        type="button"
        className="room__tag"
        aria-label={`${fullName}: ${value}`}
        aria-pressed={selected === part}
        style={{ left: box.x, top: box.y, width: box.width, height: box.height }}
        onClick={() => onSelect(part)}
      >
        <span>{name}</span>
        <strong>{value}</strong>
      </button>
    );
  };

  const length = (part: 'ball' | 'net', to: number) => (
    <path
      className="room-picture__length"
      data-selected={selected === part || undefined}
      d={`M${front} ${rows[part]}H${to}M${front} ${rows[part] - tick}v${2 * tick}M${to} ${rows[part] - tick}v${2 * tick}`}
    />
  );
  /** Left and right arrows on the part that can be dragged. */
  const arrows = (x: number, y: number) => (
    <path
      className="room-picture__arrows"
      d={`M${x - 1.1 * rem} ${y - 0.4 * rem}l${-0.45 * rem} ${0.4 * rem}l${0.45 * rem} ${0.4 * rem}M${x + 1.1 * rem} ${y - 0.4 * rem}l${0.45 * rem} ${0.4 * rem}l${-0.45 * rem} ${0.4 * rem}`}
    />
  );

  const ballRadius = 0.4 * rem;
  const ballY = ground - ballRadius;
  const canDrag = drag !== undefined;

  return (
    <div className="room" ref={ref} data-compact={layout.compact || undefined}>
      <svg className="setup-drawing room-picture" viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
        <rect className="setup-drawing__ground" y={ground} width={width} height={Math.max(0, height - ground)} />
        <Golfer x={ballX} ground={ground} height={layout.golfer} />
        <path
          className="setup-drawing__line"
          d={`M${ballX + 2 * ballRadius} ${ballY}Q${(ballX + endX) / 2} ${apex} ${endX} ${room.net === null ? ballY : apex + (ground - apex) / 5}`}
        />
        <path
          className="room-picture__drop"
          d={`M${front} ${ground}V${rows.net}M${ballX} ${ground}V${rows.ball}${room.net === null ? '' : `M${endX} ${ground}V${rows.net}`}`}
        />

        {monitor.bottom < ground ? (
          <path className="room-picture__stand" d={`M${monitor.x + monitor.width / 2} ${monitor.bottom}V${ground}`} />
        ) : null}
        <rect
          className="setup-drawing__monitor"
          data-selected={selected === 'height' || undefined}
          x={monitor.x}
          y={monitor.top}
          width={monitor.width}
          height={monitor.bottom - monitor.top}
          rx={0.25 * rem}
        />
        <circle className="setup-drawing__lens" cx={front - 0.45 * rem} cy={lensY} r={0.25 * rem} />
        <path
          className="room-picture__length room-picture__length--up"
          data-selected={selected === 'height' || undefined}
          d={`M${1.6 * rem} ${lensY}V${ground}M${1.6 * rem - tick} ${lensY}h${2 * tick}M${1.6 * rem - tick} ${ground}h${2 * tick}`}
        />

        <text className="room-picture__name" x={front - 0.4 * rem} y={ground + 1.1 * rem}>
          {t('setup.monitor')}
        </text>

        <circle
          className="setup-drawing__ball"
          data-selected={selected === 'ball' || undefined}
          cx={ballX}
          cy={ballY}
          r={ballRadius}
        />
        {canDrag && selected === 'ball' && room.ball !== null ? arrows(ballX, ballY) : null}
        {length('ball', ballX)}

        {room.net !== null ? (
          <>
            <path
              className="room-picture__net"
              data-selected={selected === 'net' || undefined}
              d={`M${endX} ${layout.netTop}V${ground}`}
            />
            {canDrag && selected === 'net' ? arrows(endX, (layout.netTop + ground) / 2) : null}
            {length('net', endX)}
            {gapX !== null ? (
              <>
                <path className="room-picture__gap" d={`M${ballX} ${rows.ball}H${endX}`} />
                <text className="room-picture__gap-length" x={gapX} y={rows.ball - 0.35 * rem}>
                  {format(room.net - (room.ball ?? 0))}
                </text>
              </>
            ) : null}
          </>
        ) : course ? (
          <>
            <path className="room-picture__pole" d={`M${endX} ${layout.netTop}V${ground}`} />
            <path
              className="setup-drawing__flag"
              d={`M${endX} ${layout.netTop}l${-1.6 * rem} ${0.55 * rem}l${1.6 * rem} ${0.55 * rem}z`}
            />
          </>
        ) : null}
      </svg>

      {grip('height', monitor.x + monitor.width / 2, monitor.top - 0.3 * rem, Math.max(44, 2.4 * rem))}
      {room.net !== null ? grip('net', endX, layout.netTop, Math.max(48, 3 * rem)) : null}
      {grip('ball', ballX, ground - layout.golfer, Math.max(48, 3 * rem))}

      {tag('height', t('setup.height'), t('setup.radarHeight'), format(room.height))}
      {tag('ball', t('shots.colBall'), t('setup.ballDistance'), room.ball === null ? '—' : format(room.ball))}
      {tag('net', t('setup.net'), t('setup.netDistance'), room.net === null ? t('setup.off') : format(room.net))}
      {children}
    </div>
  );
}
