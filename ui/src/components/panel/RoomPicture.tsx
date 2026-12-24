import { useI18n } from '../../i18n/useI18n';

const GROUND = 170;
const MONITOR = { x: 58, width: 40, height: 74 };
const LENS_Y = GROUND - 32;
const BALL_X = 212;
const NET_X = 420;
const ARROWS_Y = 62;

interface RoomPictureProps {
  ballDistance: string | null;
  /** Null with the net off. */
  netDistance: string | null;
  radarHeight: string;
  /** Outside: a flag stands where the net would. */
  course: boolean;
}

/** A length between two places, with its number over the middle. */
function Distance({ from, to, children }: { from: number; to: number; children: string }) {
  return (
    <>
      <path
        className="room-picture__length"
        d={`M${from + 3} ${ARROWS_Y}H${to - 3}M${from + 3} ${ARROWS_Y - 7}v14M${to - 3} ${ARROWS_Y - 7}v14`}
      />
      <text className="room-picture__distance" x={(from + to) / 2} y={ARROWS_Y - 16}>
        {children}
      </text>
    </>
  );
}

/** The monitor, the ball and the net from the side, each length on it. Not to scale. */
export function RoomPicture({ ballDistance, netDistance, radarHeight, course }: RoomPictureProps) {
  const { t } = useI18n();
  const front = MONITOR.x + MONITOR.width;
  return (
    <svg className="setup-drawing room-picture" viewBox="0 0 470 236" aria-hidden="true">
      <rect className="setup-drawing__ground" x="-600" y={GROUND} width="1700" height="900" />
      <path className="setup-drawing__line" d={`M${BALL_X + 14} ${GROUND - 12}Q320 60 ${NET_X} 96`} />
      <rect
        className="setup-drawing__monitor"
        x={MONITOR.x}
        y={GROUND - MONITOR.height}
        width={MONITOR.width}
        height={MONITOR.height}
        rx="6"
      />
      <circle className="setup-drawing__lens" cx={front - 9} cy={LENS_Y} r="5" />
      <path className="room-picture__length" d={`M34 ${LENS_Y}V${GROUND}M27 ${LENS_Y}h14M27 ${GROUND}h14`} />
      <circle className="setup-drawing__ball" cx={BALL_X} cy={GROUND - 9} r="9" />
      <Distance from={front} to={BALL_X}>
        {ballDistance ?? '—'}
      </Distance>
      {netDistance !== null ? (
        <>
          <path className="room-picture__net" d={`M${NET_X} 34V${GROUND}`} />
          <Distance from={BALL_X} to={NET_X}>
            {netDistance}
          </Distance>
          <text x={NET_X} y={GROUND + 26}>
            {t('setup.net')}
          </text>
        </>
      ) : course ? (
        <>
          <path className="room-picture__pole" d={`M${NET_X} 60V${GROUND}`} />
          <path className="setup-drawing__flag" d={`M${NET_X} 60l-34 12l34 12z`} />
        </>
      ) : null}
      <text x={MONITOR.x + 20} y={GROUND + 26}>
        {t('setup.radar')}
      </text>
      <text className="room-picture__distance" x={MONITOR.x + 20} y={GROUND + 52}>
        {radarHeight}
      </text>
      <text x={BALL_X} y={GROUND + 26}>
        {t('shots.colBall')}
      </text>
    </svg>
  );
}
