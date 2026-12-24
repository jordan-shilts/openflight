import type { CSSProperties, ReactNode } from 'react';
import { useI18n } from '../../i18n/useI18n';
import {
  useMeasuringStore,
  type MeasuringNotice,
  type MeasuringState,
  type NoticeReason,
  type TiRadarState,
} from '../../stores/useMeasuringStore';
import { useSystemStore } from '../../stores/useSystemStore';
import { simsReceiving } from '../../utils/simTarget';
import { recorderWords } from './whyMissing';
import './MeasuringBanner.css';

/** Used when the recorder did not say how long the radar read takes. */
const DEFAULT_WAIT_S = 7.3;

export interface MeasuringBannerViewProps {
  state: MeasuringState;
  /** A recorder reported since the page loaded; only then is its silence a fault. */
  recorderSeen?: boolean;
  /** This screen still hears the server. */
  connected?: boolean;
  expectedS: number | null;
  elapsedS: number;
  waitId: number;
  notice: MeasuringNotice | null;
  /** The recorder's reason for that miss. */
  noticeReason?: NoticeReason | null;
  /** Where shots are going ("Mac", "Mac + Pi"); '' with a simulator set up but none connected; null with none set up. */
  game?: string | null;
  /** The OPS243 speed radar does not answer. */
  speedRadarOff?: boolean;
  /** A setup problem the recorder found (e.g. Setup's Net cuts the TI ball line). */
  radarNotice?: string | null;
  /** The TI radar is still starting; swings record with the camera and speed radar meanwhile. */
  tiRadar?: TiRadarState;
  /** The OPS243 has not re-armed after the last swing yet. */
  speedRadarArming?: boolean;
}

const NOTICE_KEYS = {
  no_ball: 'measuring.noBall',
  failed: 'measuring.failed',
  missed: 'measuring.missed',
  not_shown: 'measuring.notShown',
} as const;

/** What the TI radar is doing while it cannot take a swing, and what to do about it. */
const TI_RADAR_KEYS = {
  needs_reset: ['measuring.tiNeedsReset', 'measuring.tiNeedsResetDetail'],
  starting: ['measuring.tiStarting', 'measuring.tiStartingDetail'],
  restarting: ['measuring.tiRestarting', 'measuring.tiRestartingDetail'],
} as const;

function FaultRow({
  word,
  notice,
  detail,
  game,
  urgent = true,
}: {
  word: string;
  notice?: ReactNode;
  detail: string;
  game?: ReactNode;
  /** False for one that mends itself: announced politely. */
  urgent?: boolean;
}) {
  return (
    <div className="measuring-banner measuring-banner--fault" role={urgent ? 'alert' : 'status'}>
      <span className="measuring-banner__label">{word}</span>
      {notice}
      <span className="measuring-banner__detail">{detail}</span>
      {game}
    </div>
  );
}

/**
 * One row across the Live screen, coloured whole so it reads from the ball:
 * green when the radar can take a swing, filling amber while it reads the last
 * one, red when it cannot measure. Renders nothing when no recorder ever reported.
 */
export function MeasuringBannerView({
  state,
  recorderSeen = state !== 'offline',
  connected = true,
  expectedS,
  elapsedS,
  waitId,
  notice,
  noticeReason = null,
  game,
  speedRadarOff = false,
  radarNotice = null,
  tiRadar = 'ok',
  speedRadarArming = false,
}: MeasuringBannerViewProps) {
  const { t } = useI18n();
  if (state === 'offline') {
    return recorderSeen ? (
      <FaultRow
        word={t('measuring.notMeasuring')}
        detail={t(connected ? 'measuring.recorderStopped' : 'measuring.lostMonitor')}
      />
    ) : null;
  }
  // Which game is getting the shots (the Mac's, the Pi's own): the same from the mat otherwise.
  const gameTag =
    game == null ? null : (
      <span className={`measuring-banner__game${game ? '' : ' measuring-banner__game--none'}`}>
        {game ? `${t('measuring.game')} ${game}` : t('measuring.noGame')}
      </span>
    );

  if (state === 'no_radar') {
    return <FaultRow word={t('measuring.noRadar')} detail={t('measuring.noRadarDetail')} />;
  }

  if (state === 'measuring') {
    const total = expectedS && expectedS > 0 ? expectedS : DEFAULT_WAIT_S;
    const done = Math.min(Math.max(elapsedS / total, 0), 1);
    const fill = {
      '--measuring-from': done.toFixed(3),
      '--measuring-duration': `${Math.max(total - elapsedS, 0).toFixed(2)}s`,
    } as CSSProperties;
    return (
      <div className="measuring-banner measuring-banner--measuring" role="status" aria-live="polite">
        <span key={waitId} className="measuring-banner__fill" style={fill} aria-hidden="true" />
        <span className="measuring-banner__label">{t('measuring.busy')}</span>
        <span className="measuring-banner__detail">{t('measuring.busyDetail')}</span>
        {gameTag}
      </div>
    );
  }

  const missed = notice && t(NOTICE_KEYS[notice]);
  const because = noticeReason && recorderWords('reason', noticeReason.code, noticeReason.text);
  const noticeTag = notice ? (
    <span className={`measuring-banner__notice measuring-banner__notice--${notice}`}>{missed}</span>
  ) : null;

  // Takes the place of Ready: swings still go in, from the camera and the speed radar.
  // With the speed radar down too, both rows show: each needs its own fix.
  if (tiRadar !== 'ok') {
    const [word, detail] = TI_RADAR_KEYS[tiRadar];
    return (
      <>
        <FaultRow
          word={t(word)}
          notice={noticeTag}
          detail={t(detail)}
          game={gameTag}
          urgent={tiRadar === 'needs_reset'}
        />
        {speedRadarOff ? (
          <FaultRow word={t('measuring.noSpeedRadar')} detail={t('measuring.noSpeedRadarDetail')} />
        ) : speedRadarArming ? (
          <FaultRow word={t('measuring.speedRadarNotReady')} detail={t('measuring.speedRadarNotReadyDetail')} />
        ) : null}
      </>
    );
  }

  // Swings still go in, but soft hits are missed without it. A miss is told first; the radar then moves to the detail.
  if (speedRadarOff) {
    return (
      <FaultRow
        word={t(notice ? 'live.ready' : 'measuring.noSpeedRadar')}
        notice={noticeTag}
        detail={t(notice ? 'measuring.noSpeedRadar' : 'measuring.noSpeedRadarDetail')}
        game={gameTag}
      />
    );
  }

  // Not a plain Ready: a swing now still gets the camera and the TI, but no club speed.
  if (speedRadarArming) {
    return (
      <FaultRow
        word={t('measuring.speedRadarNotReady')}
        notice={noticeTag}
        detail={t('measuring.speedRadarNotReadyDetail')}
        game={gameTag}
      />
    );
  }

  // The radar's own notice may say that swings are not being measured, so nothing takes its place.
  const detail = radarNotice || (missed && because !== missed ? because : null);
  return (
    <div className="measuring-banner measuring-banner--ready" role="status" aria-live="polite">
      <span className="measuring-banner__label">{t('live.ready')}</span>
      {noticeTag}
      {detail ? <span className="measuring-banner__detail">{detail}</span> : null}
      {gameTag}
    </div>
  );
}

export function MeasuringBanner() {
  const state = useMeasuringStore((store) => store.state);
  const recorderSeen = useMeasuringStore((store) => store.recorderSeen);
  const expectedS = useMeasuringStore((store) => store.expectedS);
  const elapsedS = useMeasuringStore((store) => store.elapsedS);
  const waitId = useMeasuringStore((store) => store.waitId);
  const notice = useMeasuringStore((store) => store.notice);
  const noticeReason = useMeasuringStore((store) => store.noticeReason);
  const speedRadarOff = useMeasuringStore((store) => store.speedRadarOff);
  const radarNotice = useMeasuringStore((store) => store.radarNotice);
  const tiRadar = useMeasuringStore((store) => store.tiRadar);
  const speedRadarArming = useMeasuringStore((store) => store.speedRadarArming);
  const connected = useSystemStore((store) => store.connected);
  const simStatuses = useSystemStore((store) => store.simStatuses);
  const sims = Object.values(simStatuses);
  const game = sims.length ? simsReceiving(sims) : null;
  return (
    <MeasuringBannerView
      state={state}
      recorderSeen={recorderSeen}
      connected={connected}
      expectedS={expectedS}
      elapsedS={elapsedS}
      waitId={waitId}
      notice={notice}
      noticeReason={noticeReason}
      game={game}
      speedRadarOff={speedRadarOff}
      radarNotice={radarNotice}
      tiRadar={tiRadar}
      speedRadarArming={speedRadarArming}
    />
  );
}
