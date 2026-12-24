import type { CSSProperties } from 'react';
import { useI18n } from '../../i18n/useI18n';
import {
  useMeasuringStore,
  type MeasuringNotice,
  type MeasuringState,
  type TiRadarState,
} from '../../stores/useMeasuringStore';
import { useSystemStore } from '../../stores/useSystemStore';
import { simsReceiving } from '../../utils/simTarget';
import './MeasuringBanner.css';

/** Used when the recorder did not say how long the radar read takes. */
const DEFAULT_WAIT_S = 7.3;

export interface MeasuringBannerViewProps {
  state: MeasuringState;
  expectedS: number | null;
  elapsedS: number;
  waitId: number;
  notice: MeasuringNotice | null;
  /** Where shots are going ("Mac", "Mac + Pi"); '' with a simulator set up but none connected; null with none set up. */
  game?: string | null;
  /** The OPS243 speed radar does not answer. */
  speedRadarOff?: boolean;
  /** A setup problem the recorder found (e.g. Setup's Net cuts the TI ball line). */
  radarNotice?: string | null;
  /** The TI radar is still starting; swings record with the camera and speed radar meanwhile. */
  tiRadar?: TiRadarState;
}

const NOTICE_KEYS = {
  no_ball: 'measuring.noBall',
  failed: 'measuring.failed',
} as const;

/**
 * One line across the Live screen: green when the radar can take a swing,
 * filling amber while it reads the last one. A swing made during the read is
 * not measured, so the wait has to be readable from the mat. Renders nothing
 * when no recorder is reporting.
 */
export function MeasuringBannerView({
  state,
  expectedS,
  elapsedS,
  waitId,
  notice,
  game,
  speedRadarOff = false,
  radarNotice = null,
  tiRadar = 'ok',
}: MeasuringBannerViewProps) {
  const { t } = useI18n();
  if (state === 'offline') return null;
  // Which game is getting the shots (the Mac's, the Pi's own): the same from the mat otherwise.
  const gameTag =
    game == null ? null : (
      <span className={`measuring-banner__game${game ? '' : ' measuring-banner__game--none'}`}>
        {game ? `${t('measuring.game')} ${game}` : t('measuring.noGame')}
      </span>
    );

  if (state === 'no_radar') {
    return (
      <div className="measuring-banner measuring-banner--no-radar" role="alert">
        <span className="measuring-banner__dot" aria-hidden="true" />
        <span className="measuring-banner__label">{t('measuring.noRadar')}</span>
        <span className="measuring-banner__detail">{t('measuring.noRadarDetail')}</span>
      </div>
    );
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

  // Takes the place of Ready: swings still go in, but soft hits are missed without it.
  const speedRadarBanner = speedRadarOff ? (
    <div className="measuring-banner measuring-banner--no-radar" role="alert">
      <span className="measuring-banner__dot" aria-hidden="true" />
      <span className="measuring-banner__label">{t('measuring.noSpeedRadar')}</span>
      <span className="measuring-banner__detail">{t('measuring.noSpeedRadarDetail')}</span>
      {gameTag}
    </div>
  ) : null;

  // Takes the place of Ready: swings still go in, from the camera and the speed radar.
  // With the speed radar down too, both lines show: each needs its own fix.
  if (tiRadar !== 'ok') {
    const reset = tiRadar === 'needs_reset';
    const [label, detail] = reset
      ? (['measuring.tiNeedsReset', 'measuring.tiNeedsResetDetail'] as const)
      : tiRadar === 'starting'
        ? (['measuring.tiStarting', 'measuring.tiStartingDetail'] as const)
        : (['measuring.tiRestarting', 'measuring.tiRestartingDetail'] as const);
    return (
      <>
        <div
          className="measuring-banner measuring-banner--no-radar"
          role={reset ? 'alert' : 'status'}
          aria-live={reset ? undefined : 'polite'}
        >
          <span className="measuring-banner__dot" aria-hidden="true" />
          <span className="measuring-banner__label">{t(label)}</span>
          <span className="measuring-banner__detail">{t(detail)}</span>
          {speedRadarBanner ? null : gameTag}
        </div>
        {speedRadarBanner}
      </>
    );
  }

  if (speedRadarBanner) return speedRadarBanner;

  return (
    <div className="measuring-banner measuring-banner--ready" role="status" aria-live="polite">
      <span className="measuring-banner__dot" aria-hidden="true" />
      <span className="measuring-banner__label">{t('live.ready')}</span>
      <span className="measuring-banner__detail">
        {notice ? t(NOTICE_KEYS[notice]) : (radarNotice ?? t('measuring.readyDetail'))}
      </span>
      {gameTag}
    </div>
  );
}

export function MeasuringBanner() {
  const state = useMeasuringStore((store) => store.state);
  const expectedS = useMeasuringStore((store) => store.expectedS);
  const elapsedS = useMeasuringStore((store) => store.elapsedS);
  const waitId = useMeasuringStore((store) => store.waitId);
  const notice = useMeasuringStore((store) => store.notice);
  const speedRadarOff = useMeasuringStore((store) => store.speedRadarOff);
  const radarNotice = useMeasuringStore((store) => store.radarNotice);
  const tiRadar = useMeasuringStore((store) => store.tiRadar);
  const simStatuses = useSystemStore((store) => store.simStatuses);
  const sims = Object.values(simStatuses);
  const game = sims.length ? simsReceiving(sims) : null;
  return (
    <MeasuringBannerView
      state={state}
      expectedS={expectedS}
      elapsedS={elapsedS}
      waitId={waitId}
      notice={notice}
      game={game}
      speedRadarOff={speedRadarOff}
      radarNotice={radarNotice}
      tiRadar={tiRadar}
    />
  );
}
