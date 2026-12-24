import { useMemo, useRef, useState, type CSSProperties } from 'react';
import { useShallow } from 'zustand/react/shallow';
import type { Shot } from '../../types/shot';
import {
  filterShotsByProfile,
  getDisplayCarryYards,
  getSwingSpeedMph,
  hasMeasuredLaunch,
  isPuttShot,
  isSwingSpeedShot,
} from '../../types/shot';
import { useUnitPreference } from '../../state/useUnitPreference';
import { useSystemStore } from '../../stores/useSystemStore';
import { getEmptyValidationEntry, useValidationStore, type ValidationEntry } from '../../stores/useValidationStore';
import { socketService } from '../../services/socketService';
import { getClubName } from '../../data/clubs';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, formatRollDistance, formatSpeed, getRollDistanceUnit } from '../../utils/units';
import { buildValidationCsv, comparatorDifference, downloadCsv } from '../../utils/validationCsv';
import type { BagReason } from './bagTally';
import { Pager } from './Pager';
import { PanelHeader } from './PanelHeader';
import { PanelAction } from './PanelAction';
import { Sheet } from './Sheet';
import { usePages, useRowsThatFit } from './usePages';
import { getHtmlLang } from '../../i18n';
import { useI18n } from '../../i18n/useI18n';

interface ShotsPanelProps {
  /** Every shot, from `allShots`. */
  shots: Shot[];
  profileId: string;
  profileName: string;
  clubLabel?: string;
  onDeleteShot: (timestamp: string) => void;
  onReplayShot?: (shot: Shot) => void;
}

/** Room for a finger, and the rows on a screen nobody measured. */
const SHOT_ROW_REM = 2.2;
const SHOT_ROWS = 6;

const COMPARATOR_DEVICES = ['Stack Radar', 'PRGR', 'TrackMan', 'Full Swing', 'Other'];

/** What to say beside a shot whose numbers cannot all be trusted; null when they can. */
function doubt(shot: Shot): BagReason | null {
  if (isSwingSpeedShot(shot) || isPuttShot(shot)) return null;
  if (shot.ball_speed_source === 'unsure' || shot.ball_speed_source === 'estimated') return shot.ball_speed_source;
  return hasMeasuredLaunch(shot) ? null : 'noCarry';
}

function optionalNumber(value: number | null | undefined, digits = 1, signed = false): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  const prefix = signed && value >= 0 ? '+' : '';
  return `${prefix}${value.toFixed(digits)}`;
}

/** The five numeric columns of a row, in the order design doc 7b draws them. */
function rowValues(shot: Shot, unitSystem: UnitSystem): string[] {
  if (isSwingSpeedShot(shot)) {
    // A swing-speed shot has no ball flight; reuse the columns for its own data
    // so the grid stays aligned with ball-strike rows.
    return [
      formatSpeed(getSwingSpeedMph(shot), unitSystem, 1),
      '—',
      optionalNumber(shot.swing_speed_reading_count, 0),
      optionalNumber(shot.swing_speed_trigger_mph),
      optionalNumber(shot.swing_speed_duration_ms, 0),
    ];
  }

  return [
    Number.isFinite(shot.ball_speed_mph) ? formatSpeed(shot.ball_speed_mph, unitSystem, 1) : '—',
    shot.club_speed_mph === null ? '—' : formatSpeed(shot.club_speed_mph, unitSystem, 1),
    optionalNumber(shot.launch_angle_vertical),
    shot.spin_rpm === null ? '—' : shot.spin_rpm.toLocaleString(getHtmlLang(), { maximumFractionDigits: 0 }),
    isPuttShot(shot)
      ? `${formatRollDistance(shot.roll_distance_ft, unitSystem)} ${getRollDistanceUnit(unitSystem)}`
      : Number.isFinite(getDisplayCarryYards(shot))
        ? formatDistance(getDisplayCarryYards(shot), unitSystem, 0)
        : '—',
  ];
}

function ValidationEditor({
  shot,
  entry,
  onUpdate,
}: {
  shot: Shot;
  entry: ValidationEntry;
  onUpdate: (timestamp: string, patch: Partial<ValidationEntry>) => void;
}) {
  const { t } = useI18n();
  const difference = comparatorDifference(shot, entry);

  return (
    <div className="shots-panel__validation">
      <label className="shots-panel__field">
        <span>{t('shots.device')}</span>
        <select
          value={entry.comparatorDevice}
          onChange={(event) => onUpdate(shot.timestamp, { comparatorDevice: event.target.value })}
        >
          <option value="">{t('shots.device')}</option>
          {COMPARATOR_DEVICES.map((device) => (
            <option key={device} value={device}>
              {device}
            </option>
          ))}
        </select>
      </label>
      <label className="shots-panel__field">
        <span>{t('shots.comparator')}</span>
        <input
          type="number"
          inputMode="decimal"
          min="0"
          step="0.1"
          placeholder="mph"
          value={entry.comparatorSpeed}
          onChange={(event) => onUpdate(shot.timestamp, { comparatorSpeed: event.target.value })}
        />
      </label>
      <div className="shots-panel__field shots-panel__field--diff">
        <span>{t('shots.diff')}</span>
        <strong>{difference === null ? '—' : `${difference >= 0 ? '+' : ''}${difference.toFixed(1)}`}</strong>
      </div>
      <label className="shots-panel__field shots-panel__field--notes">
        <span>{t('shots.notes')}</span>
        <input
          type="text"
          placeholder={t('shots.notesPlaceholder')}
          value={entry.notes}
          onChange={(event) => onUpdate(shot.timestamp, { notes: event.target.value })}
        />
      </label>
    </div>
  );
}

/**
 * Every shot as a table, in pages, with Upload / Export in the header. A tap on
 * a row opens the fields that compare it with another launch monitor.
 */
export function ShotsPanel({ shots, profileId, profileName, clubLabel, onDeleteShot, onReplayShot }: ShotsPanelProps) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const { entries, updateEntry } = useValidationStore();
  const [expanded, setExpanded] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const { cloudUploadState, cloudUploadMessage } = useSystemStore(
    useShallow((state) => ({
      cloudUploadState: state.cloudUploadState,
      cloudUploadMessage: state.cloudUploadMessage,
    }))
  );

  const profileShots = useMemo(() => filterShotsByProfile(shots, profileId), [shots, profileId]);
  const visibleShots = useMemo(() => [...profileShots].reverse(), [profileShots]);
  const rows = useMemo(
    () => visibleShots.map((shot, index) => ({ shot, shotNumber: visibleShots.length - index })),
    [visibleShots]
  );
  const rowsThatFit = useRowsThatFit(listRef, SHOT_ROW_REM, SHOT_ROWS);
  const pages = usePages(rows, rowsThatFit);
  const open = rows.find(({ shot }) => shot.timestamp === expanded);
  const validatedCount = useMemo(
    () => profileShots.filter((shot) => entries[shot.timestamp]?.comparatorSpeed).length,
    [entries, profileShots]
  );

  const handleExport = () => {
    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    downloadCsv(`openflight-validation-${stamp}.csv`, buildValidationCsv(profileShots, entries));
  };

  const header = (
    <PanelHeader
      title={t('nav.shots')}
      subtitle={
        profileShots.length === 0
          ? profileName
          : cloudUploadMessage ||
            t('shots.recorded', {
              count: profileShots.length,
              validated: validatedCount,
              total: profileShots.length,
            })
      }
      club={clubLabel}
      actions={
        <>
          <PanelAction
            variant="secondary"
            disabled={cloudUploadState === 'running' || profileShots.length === 0}
            onClick={() => socketService.uploadCloud()}
          >
            {cloudUploadState === 'running' ? t('shots.uploading') : t('shots.uploadCloud')}
          </PanelAction>
          <PanelAction variant="primary" disabled={profileShots.length === 0} onClick={handleExport}>
            {t('shots.exportCsv')}
          </PanelAction>
        </>
      }
    />
  );

  if (profileShots.length === 0) {
    return (
      <div className="panel shots-panel">
        {header}
        <div className="panel__body panel__body--empty">
          <span className="panel__empty-title">{t('shots.noShots')}</span>
          <span className="panel__empty-detail">{t('shots.noShotsDetail')}</span>
        </div>
      </div>
    );
  }

  return (
    <div className="panel shots-panel">
      {header}
      <div className="shots-panel__columns" role="presentation">
        <span>{t('shots.colShot')}</span>
        <span>{t('shots.colProfile')}</span>
        <span className="shots-panel__num">{t('shots.colBall')}</span>
        <span className="shots-panel__num">{t('shots.colClub')}</span>
        <span className="shots-panel__num">{t('shots.colLaunch')}</span>
        <span className="shots-panel__num">{t('shots.colSpin')}</span>
        <span className="shots-panel__num">{t('shots.colCarry')}</span>
        <span />
      </div>
      <div
        className="panel__body shots-panel__rows"
        style={{ '--rows': rowsThatFit } as CSSProperties}
        role="region"
        aria-label={t('shots.recordedAria')}
        ref={listRef}
      >
        {pages.shown.map(({ shot, shotNumber }) => {
          const why = doubt(shot);
          const [ball, club, launch, spin, carry] = rowValues(shot, unitSystem);

          return (
            <div className="shots-panel__row-group" key={shot.timestamp}>
              <div className="shots-panel__row">
                <button
                  type="button"
                  className="shots-panel__row-main"
                  aria-haspopup="dialog"
                  onClick={() => setExpanded(shot.timestamp)}
                >
                  <span className="shots-panel__index">{shotNumber}</span>
                  <span className="shots-panel__profile">
                    <span className="shots-panel__profile-name">{profileName}</span>
                    <span className="shots-panel__profile-club">
                      {shot.training_implement_label ?? shot.club}
                      {why ? ` · ${t(`bag.why.${why}`)}` : null}
                    </span>
                  </span>
                  <span className="shots-panel__num shots-panel__value">{ball}</span>
                  <span className="shots-panel__num shots-panel__value">{club}</span>
                  <span className="shots-panel__num shots-panel__value">{launch}</span>
                  <span className="shots-panel__num shots-panel__value">{spin}</span>
                  <span className="shots-panel__num shots-panel__value shots-panel__value--accent">{carry}</span>
                </button>
                <div className="shots-panel__actions">
                  {shot.camera_replay && onReplayShot ? (
                    <button
                      type="button"
                      className="shots-panel__replay"
                      aria-label={t('replay.shot', { n: shotNumber })}
                      onClick={() => onReplayShot(shot)}
                    >
                      <span aria-hidden="true">▶</span>
                    </button>
                  ) : null}
                  {shot.stored ? null : (
                    <button
                      type="button"
                      className="shots-panel__delete"
                      aria-label={t('shots.delete', { n: shotNumber })}
                      onClick={() => onDeleteShot(shot.timestamp)}
                    >
                      {t('shots.deleteShort')}
                    </button>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>
      <Pager pages={pages} />
      {open ? (
        <Sheet
          title={t('session.shotTitle', { number: open.shotNumber, club: getClubName(open.shot.club) })}
          onClose={() => setExpanded(null)}
        >
          <p className="page__note">{t('shots.compare')}</p>
          <ValidationEditor
            shot={open.shot}
            entry={entries[open.shot.timestamp] ?? getEmptyValidationEntry()}
            onUpdate={updateEntry}
          />
          <div className="session-sheet__actions">
            <PanelAction onClick={() => setExpanded(null)}>{t('session.close')}</PanelAction>
          </div>
        </Sheet>
      ) : null}
    </div>
  );
}
