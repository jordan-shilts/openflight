import { useMemo, type ReactNode } from 'react';
import type { HistoryRow } from '../../services/shotHistory';
import type { Shot } from '../../types/shot';
import { computeSwingSpeedStats, filterShotsByProfile, isRadarOnlyShot, isSwingSpeedShot } from '../../types/shot';
import { useUnitPreference } from '../../state/useUnitPreference';
import { useI18n } from '../../i18n/useI18n';
import { useSharedFitFontSize } from '../../hooks/useFitFontSize';
import { usePhone } from '../../utils/phone';
import { MetricCard } from '../ui/MetricCard';
import { useDrillStore } from '../../stores/useDrillStore';
import { DrillBanner } from './DrillBanner';
import { EmptyRange } from './EmptyRange';
import { FlightView } from './FlightView';
import { PanelHeader } from './PanelHeader';
import { ShotView } from './ShotView';
import { buildLiveMetrics, leadMetricIds, metricCardProps, neverRead, pinSelectedMetric } from './liveMetrics';
import type { LiveView } from './liveView';
import type { RecorderStatus } from './recorderStatus';
import './LivePanel.css';

interface LivePanelProps {
  shot: Shot | null;
  shots: Shot[];
  profileId: string;
  profileName: string;
  clubLabel: string;
  /** Undefined outside swing-speed mode. Scopes the swing stats to one implement. */
  activeTrainingImplement?: string;
  /** Metric pinned top-left while the full table remains visible. */
  selectedMetricId?: string | null;
  onSelectMetric?: (id: string) => void;
  /** True for a freshly captured shot (not a restored session). */
  isNewShot?: boolean;
  /** Pinned header control, e.g. Change club. */
  headerAction?: ReactNode;
  /** Below the body on a phone: the switch between the three views. */
  footer?: ReactNode;
  /** On a phone the player's name is the button that changes it. */
  playerButton?: ReactNode;
  /** Ready / measuring line for the camera-triggered radar recorder. */
  statusBanner?: ReactNode;
  /** How that recorder is doing; null when none ever reported. */
  recorder?: RecorderStatus | null;
  /** A swing came after the shown shot and gave none (yet): the shot is marked as the last one. */
  shotIsOld?: boolean;
  view?: LiveView;
  /** Stored shots from earlier sessions, for the Shot screen's usual ranges. */
  history?: HistoryRow[];
  bigNumber?: boolean;
  onBigNumberChange?: (big: boolean) => void;
}

const NO_HISTORY: HistoryRow[] = [];

/**
 * Ten-metric table. Tapping a tile selects it: the title turns accent yellow
 * and the tile moves to the top-left without hiding the remaining metrics.
 */
export function LivePanel({
  shot,
  shots,
  profileId,
  profileName,
  clubLabel,
  activeTrainingImplement,
  selectedMetricId = null,
  onSelectMetric,
  isNewShot = false,
  headerAction,
  footer,
  playerButton,
  statusBanner,
  recorder = null,
  shotIsOld = false,
  view = 'metrics',
  history = NO_HISTORY,
  bigNumber = false,
  onBigNumberChange,
}: LivePanelProps) {
  const { locale, t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const phone = usePhone();
  const drill = useDrillStore((state) => state.drill);
  const profileShots = useMemo(() => filterShotsByProfile(shots, profileId), [shots, profileId]);
  const displayedShot = profileShots[profileShots.length - 1] ?? null;
  const earlierShots = useMemo(() => profileShots.slice(0, -1), [profileShots]);
  const isProfileNewShot = Boolean(isNewShot && shot && displayedShot && shot.timestamp === displayedShot.timestamp);

  const swingStats = useMemo(
    () => computeSwingSpeedStats(profileShots, { profileId, trainingImplement: activeTrainingImplement }),
    [profileShots, profileId, activeTrainingImplement]
  );
  // Once this session has shown club data, a swing without it keeps the full
  // grid (dashes for the club numbers) instead of jumping to one row.
  const clubDataSeen = useMemo(
    () => profileShots.some((s) => !isSwingSpeedShot(s) && !isRadarOnlyShot(s)),
    [profileShots]
  );
  const { metrics, unread } = useMemo(
    () => {
      if (!displayedShot) return { metrics: [], unread: [] };
      const built = buildLiveMetrics(displayedShot, unitSystem, swingStats, { fullGrid: clubDataSeen });
      const never = neverRead(built, profileShots);
      return {
        metrics: pinSelectedMetric(
          built.filter((metric) => !never.includes(metric)),
          selectedMetricId
        ),
        unread: never,
      };
    },
    // locale is not read in the factory; t() is a stable import. Without it,
    // changing language would keep stale metric labels.
    // eslint-disable-next-line react-hooks/exhaustive-deps -- see above
    [displayedShot, profileShots, unitSystem, swingStats, selectedMetricId, locale, clubDataSeen]
  );
  const selected = metrics[0] ?? null;
  const leadIds = leadMetricIds(metrics);
  const gridRef = useSharedFitFontSize(
    // A phone's tiles are the same width whatever they hold; phone.css sizes them.
    metrics.length > 0 && view === 'metrics' && !phone,
    metrics.map((metric) => `${metric.value}:${metric.unit ?? ''}`).join('|')
  );
  const header = (
    <PanelHeader
      title={t('nav.live')}
      subtitle={playerButton ?? (profileName || undefined)}
      // The phone's club button says it.
      club={playerButton ? undefined : clubLabel}
      actions={headerAction}
    />
  );

  if (!selected) {
    // The row above says how the monitor is doing; without one the picture says Ready itself.
    const words = recorder ? (recorder.fault ? null : t('measuring.firstSwing')) : t('live.ready');
    return (
      <div className="panel">
        {header}
        {statusBanner}
        <div className="panel__body live-panel__body live-panel__body--shot">
          <div className="live-panel__empty">
            <EmptyRange />
            {drill ? <DrillBanner drill={drill} /> : null}
            {words ? <span className="live-panel__empty-title">{words}</span> : null}
          </div>
        </div>
        {footer}
      </div>
    );
  }

  if (view === 'shot' && displayedShot && !isSwingSpeedShot(displayedShot)) {
    return (
      <div className="panel">
        {header}
        {bigNumber ? null : statusBanner}
        <div className="panel__body live-panel__body live-panel__body--shot">
          <ShotView
            key={displayedShot.timestamp}
            shot={displayedShot}
            earlierShots={earlierShots}
            history={history}
            animate={isProfileNewShot}
            unitSystem={unitSystem}
            selectedMetricId={selectedMetricId}
            onSelectMetric={onSelectMetric}
            bigNumber={bigNumber}
            onBigNumberChange={onBigNumberChange}
            statusBanner={statusBanner}
            old={shotIsOld}
          />
        </div>
        {footer}
      </div>
    );
  }

  // Always there with a recorder, so the numbers do not jump when a swing starts.
  const shotLine =
    recorder === null || !displayedShot ? null : (
      <div className="live-panel__shot-line">
        {shotIsOld ? <strong>{t('shot.last')}</strong> : null}
        {displayedShot.shot_number == null ? null : (
          <span>{t('shot.number', { number: displayedShot.shot_number })}</span>
        )}
        {displayedShot.ball_speed_source === 'unsure' ? <span>{t('metric.unsure')}</span> : null}
      </div>
    );
  const bodyClass = `panel__body live-panel__body${shotIsOld ? ' live-panel__body--old' : ''}`;

  if (view === 'flight' && displayedShot) {
    return (
      <div className="panel">
        {header}
        {statusBanner}
        {shotLine}
        <div className={`${bodyClass} live-panel__body--flight`}>
          <FlightView
            key={displayedShot.timestamp}
            shot={displayedShot}
            earlierShots={earlierShots}
            animate={isProfileNewShot}
            unitSystem={unitSystem}
          />
        </div>
        {footer}
      </div>
    );
  }

  return (
    <div className="panel">
      {header}
      {statusBanner}
      {shotLine}
      <div className={bodyClass}>
        {isProfileNewShot ? <div className="shot-flash" /> : null}
        <div
          ref={gridRef}
          className={`live-panel__grid live-panel__grid--of-${metrics.length + (unread.length > 0 ? 1 : 0)}`}
        >
          {metrics.map((metric) => (
            <MetricCard
              key={metric.id}
              {...metricCardProps(metric)}
              labelPosition="above"
              selected={metric.id === selected.id}
              className={leadIds.includes(metric.id) ? 'live-panel__lead' : undefined}
              onClick={onSelectMetric ? () => onSelectMetric(metric.id) : undefined}
            />
          ))}
          {unread.length > 0 ? (
            <div className="live-panel__unread">
              <span>{t('live.notMeasured')}</span>
              {unread.map(({ id, label }) => (
                <strong key={id}>{label}</strong>
              ))}
            </div>
          ) : null}
        </div>
      </div>
      {footer}
    </div>
  );
}
