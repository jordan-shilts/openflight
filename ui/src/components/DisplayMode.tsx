import { useEffect, useState } from 'react';
import type { CameraCaptureSettings } from '../stores/useCameraStore';
import type { Shot } from '../types/shot';
import { computeSwingSpeedStats, getSwingSpeedMph, isPuttShot, isSwingSpeedShot } from '../types/shot';
import { useUnitPreference } from '../state/useUnitPreference';
import {
  formatDistance,
  formatRollDistance,
  formatSpeed,
  getDistanceUnit,
  getRollDistanceUnit,
  getSpeedUnit,
} from '../utils/units';
import { getServerOrigin } from '../utils/serverOrigin';
import { getClubName } from '../data/clubs';
import { MetricCard } from './ui/MetricCard';
import { buildLiveMetrics, metricCardProps, NO_VALUE, type LiveMetric } from './panel/liveMetrics';
import type { MessageKey } from '../i18n';
import { useI18n } from '../i18n/useI18n';
import './DisplayMode.css';

interface DisplayModeProps {
  connected: boolean;
  captureSettings: CameraCaptureSettings;
  latestShot: Shot | null;
  shots: Shot[];
}

const CAMERA_PREVIEW_URL = `${getServerOrigin()}/api/camera/preview.jpg`;
const CAMERA_PREVIEW_REFRESH_MS = 5_000;
const RECENT_SHOT_COUNT = 5;

const EMPTY_LABELS: readonly MessageKey[] = [
  'metric.ballSpeed',
  'metric.carry',
  'metric.clubSpeed',
  'metric.smash',
  'shot.launch',
  'shot.direction',
];

function toMetricCard(metric: Omit<LiveMetric, 'id'>, featured = false) {
  return <MetricCard key={metric.label} {...metricCardProps(metric)} variant={featured ? 'emphasis' : 'default'} />;
}

export function DisplayMode({ connected, captureSettings, latestShot, shots }: DisplayModeProps) {
  const { t } = useI18n();
  const [failedCameraKey, setFailedCameraKey] = useState<string | null>(null);
  const [cameraRefresh, setCameraRefresh] = useState(0);
  const cameraAvailable = Boolean(captureSettings.available && captureSettings.running);
  useEffect(() => {
    if (!cameraAvailable) return undefined;
    const timer = window.setInterval(() => {
      setFailedCameraKey(null);
      setCameraRefresh((value) => value + 1);
    }, CAMERA_PREVIEW_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [cameraAvailable]);
  const { unitSystem } = useUnitPreference();
  const isSwingSpeedSession = latestShot ? isSwingSpeedShot(latestShot) : false;
  const metrics: Array<Omit<LiveMetric, 'id'>> = latestShot
    ? buildLiveMetrics(latestShot, unitSystem, computeSwingSpeedStats(shots), { fullGrid: true })
    : EMPTY_LABELS.map((key) => ({ label: t(key), value: NO_VALUE }));
  const recentShots = shots.slice(-RECENT_SHOT_COUNT).reverse();
  const cameraKey = `${captureSettings.available}-${captureSettings.running}`;
  const cameraError = failedCameraKey === cameraKey;

  return (
    <main className="display-mode">
      <section className="display-mode__hero" aria-label={t('display.tvAria')}>
        <div className="display-mode__camera">
          {!cameraAvailable || cameraError ? (
            <div className="display-mode__camera-placeholder">
              <span>{t('display.streamUnavailable')}</span>
            </div>
          ) : (
            <img
              src={`${CAMERA_PREVIEW_URL}?refresh=${cameraRefresh}`}
              alt={t('display.streamAlt')}
              className="display-mode__camera-image"
              onError={() => setFailedCameraKey(cameraKey)}
              onLoad={() => setFailedCameraKey(null)}
            />
          )}
          <div className="display-mode__status-row">
            <span
              className={`display-mode__status ${connected ? 'display-mode__status--online' : 'display-mode__status--offline'}`}
            >
              {connected ? t('display.socketOn') : t('display.socketOff')}
            </span>
            <span
              className={`display-mode__status ${cameraAvailable && !cameraError ? 'display-mode__status--online' : 'display-mode__status--offline'}`}
            >
              {cameraAvailable && !cameraError ? t('display.streamActive') : t('display.cameraUnavailable')}
            </span>
          </div>
        </div>

        <div className="display-mode__shot-panel">
          <div className="display-mode__eyebrow">{t('display.eyebrow')}</div>
          <h1 className="display-mode__title">
            {isSwingSpeedSession
              ? t('display.swingSpeed')
              : latestShot
                ? getClubName(latestShot.club)
                : t('live.ready')}
          </h1>
          <div className="display-mode__primary-grid">
            {toMetricCard(metrics[0], true)}
            {toMetricCard(metrics[1], true)}
          </div>
          <div className="display-mode__metrics-grid">{metrics.slice(2).map((metric) => toMetricCard(metric))}</div>
        </div>
      </section>

      <section className="display-mode__recent" aria-label={t('display.recentAria')}>
        {recentShots.length === 0 ? (
          <div className="display-mode__empty-strip">{t('display.recentEmpty')}</div>
        ) : (
          recentShots.map((shot, index) => (
            <div className="display-shot-chip" key={shot.timestamp}>
              <span className="display-shot-chip__number">#{shots.length - index}</span>
              <span className="display-shot-chip__club">
                {isSwingSpeedShot(shot) ? (shot.training_implement_label ?? shot.club) : getClubName(shot.club)}
              </span>
              <span className="display-shot-chip__stat">
                {formatSpeed(isSwingSpeedShot(shot) ? getSwingSpeedMph(shot) : shot.ball_speed_mph, unitSystem, 0)}{' '}
                {getSpeedUnit(unitSystem)}
              </span>
              {isPuttShot(shot) ? (
                <span className="display-shot-chip__stat">
                  {formatRollDistance(shot.roll_distance_ft, unitSystem)} {getRollDistanceUnit(unitSystem)}
                </span>
              ) : (
                !isSwingSpeedShot(shot) && (
                  <span className="display-shot-chip__stat">
                    {formatDistance(shot.carry_spin_adjusted ?? shot.estimated_carry_yards, unitSystem, 0)}{' '}
                    {getDistanceUnit(unitSystem)}
                  </span>
                )
              )}
            </div>
          ))
        )}
      </section>
    </main>
  );
}
