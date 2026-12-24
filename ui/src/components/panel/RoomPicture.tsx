import { useI18n } from '../../i18n/useI18n';

const MIDDLE = 110;
const MONITOR_X = 46;
const BALL_X = 128;
const NET_X = 286;

/** The monitor, the ball and the net from above, with the distances set beside it. Not to scale. */
export function RoomPicture({
  ballDistance,
  netDistance,
}: {
  ballDistance: string | null;
  netDistance: string | null;
}) {
  const { t } = useI18n();
  const end = netDistance === null ? NET_X + 24 : NET_X;
  return (
    <svg className="room-picture" viewBox="0 0 330 220" aria-hidden="true">
      <rect className="room-picture__mat" x={BALL_X - 38} y={MIDDLE - 38} width="76" height="76" rx="5" />
      <path className="room-picture__line" d={`M${MONITOR_X} ${MIDDLE}H${end}`} />
      <rect className="room-picture__monitor" x={MONITOR_X - 13} y={MIDDLE - 23} width="26" height="46" rx="5" />
      <circle className="room-picture__lens" cx={MONITOR_X + 5} cy={MIDDLE} r="4" />
      <circle className="room-picture__ball" cx={BALL_X} cy={MIDDLE} r="7" />
      <text x={MONITOR_X} y={MIDDLE + 62}>
        {t('setup.monitor')}
      </text>
      <text x={BALL_X} y={MIDDLE + 62}>
        {t('shots.colBall')}
      </text>
      <text className="room-picture__distance" x={(MONITOR_X + BALL_X) / 2} y={MIDDLE - 52}>
        {ballDistance ?? '—'}
      </text>
      {netDistance === null ? null : (
        <>
          <path className="room-picture__net" d={`M${NET_X} ${MIDDLE - 78}V${MIDDLE + 78}`} />
          <text x={NET_X} y={MIDDLE + 98}>
            {t('setup.net')}
          </text>
          <text className="room-picture__distance" x={(BALL_X + NET_X) / 2} y={MIDDLE - 52}>
            {netDistance}
          </text>
        </>
      )}
    </svg>
  );
}
