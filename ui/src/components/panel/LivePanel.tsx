import { useMemo, type ReactNode } from 'react';
import type { HistoryRow } from '../../services/shotHistory';
import type { Shot } from '../../types/shot';
import { computeSwingSpeedStats, filterShotsByProfile, isRadarOnlyShot, isSwingSpeedShot } from '../../types/shot';
import { useUnitPreference } from '../../state/useUnitPreference';
import { useI18n } from '../../i18n/useI18n';
import { useSharedFitFontSize } from '../../hooks/useFitFontSize';
import { MetricCard } from '../ui/MetricCard';
import { useDrillStore } from '../../stores/useDrillStore';
import { DrillBanner } from './DrillBanner';
import { FlightView } from './FlightView';
import { PanelHeader } from './PanelHeader';
import { ShotView } from './ShotView';
import { buildLiveMetrics, leadMetricIds, pinSelectedMetric } from './liveMetrics';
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
  playerStrip?: ReactNode;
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
  playerStrip,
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
  const metrics = useMemo(
    () =>
      displayedShot
        ? pinSelectedMetric(
            buildLiveMetrics(displayedShot, unitSystem, swingStats, { fullGrid: clubDataSeen }),
            selectedMetricId
          )
        : [],
    // locale is not read in the factory; t() is a stable import. Without it,
    // changing language would keep stale metric labels.
    // eslint-disable-next-line react-hooks/exhaustive-deps -- see above
    [displayedShot, unitSystem, swingStats, selectedMetricId, locale, clubDataSeen]
  );
  const selected = metrics[0] ?? null;
  const leadIds = leadMetricIds(metrics);
  const gridRef = useSharedFitFontSize(
    metrics.length > 0 && view === 'metrics',
    metrics.map((metric) => `${metric.value}:${metric.unit ?? ''}`).join('|')
  );
  const header = (
    <PanelHeader
      title={t('nav.live')}
      subtitle={
        profileName ? (
          <>
            {/* The name comes last in every language, so a phone can drop the words and keep it. */}
            <span className="live-panel__saving">{t('live.savingAs', { name: '' })}</span>
            {profileName}
          </>
        ) : undefined
      }
      club={clubLabel}
      actions={headerAction}
      toolbar={playerStrip}
    />
  );

  if (!selected) {
    return (
      <div className="panel">
        {header}
        {statusBanner}
        <div className="panel__body panel__body--empty live-panel__empty">
          {drill ? <DrillBanner drill={drill} /> : null}
          <span className="panel__empty-title live-panel__empty-title">{t(recorder?.word ?? 'live.ready')}</span>
          {recorder?.fault ? null : (
            <span className="panel__empty-detail live-panel__empty-detail">
              {t(recorder ? 'measuring.firstSwing' : 'live.readyDetail')}
            </span>
          )}
        </div>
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
        <div ref={gridRef} className={`live-panel__grid live-panel__grid--of-${metrics.length}`}>
          {metrics.map((metric) => (
            <MetricCard
              key={metric.id}
              label={metric.label}
              value={metric.value}
              unit={metric.unit}
              subtext={metric.subtext}
              loose={metric.loose}
              confidence={metric.confidence}
              confidenceLabel={metric.confidenceLabel}
              labelPosition="above"
              selected={metric.id === selected.id}
              className={leadIds.includes(metric.id) ? 'live-panel__lead' : undefined}
              onClick={onSelectMetric ? () => onSelectMetric(metric.id) : undefined}
            />
          ))}
        </div>
      </div>
    </div>
  );
}
