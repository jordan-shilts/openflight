import { useState } from 'react';
import { useArmed } from '../../hooks/useArmed';
import { useI18n } from '../../i18n/useI18n';
import { getEmptyValidationEntry, useValidationStore } from '../../stores/useValidationStore';
import { useOwner } from '../../stores/useAccessStore';
import { useUnitPreference } from '../../state/useUnitPreference';
import type { CameraReplay, Shot } from '../../types/shot';
import { comparatorDifference } from '../../utils/validationCsv';
import { PanelAction } from './PanelAction';
import { shotDetail, shotTime, whenText } from './shotWords';
import { Sheet } from './Sheet';
import { clubFullText } from './shotTable';
import { isSimulatedShot } from './usualRange';
import { whyDoubtful } from './whyMissing';

interface ShotSheetProps {
  shot: Shot;
  number: number;
  /** A half or three-quarter ball of the wedge chart. */
  partSwing: boolean;
  onDelete?: () => void;
  onReplay: (replay: CameraReplay) => void;
  onClose: () => void;
}

const COMPARATOR_DEVICES = ['Stack Radar', 'PRGR', 'TrackMan', 'Full Swing', 'Other'];

/** What another launch monitor made of the same shot; it goes into the exported file. */
function CompareFields({ shot }: { shot: Shot }) {
  const { t } = useI18n();
  const { entries, updateEntry } = useValidationStore();
  const entry = entries[shot.timestamp] ?? getEmptyValidationEntry();
  const difference = comparatorDifference(shot, entry);
  return (
    <div className="shots-panel__validation">
      <label className="shots-panel__field">
        <span>{t('shots.device')}</span>
        <select
          value={entry.comparatorDevice}
          onChange={(event) => updateEntry(shot.timestamp, { comparatorDevice: event.target.value })}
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
          onChange={(event) => updateEntry(shot.timestamp, { comparatorSpeed: event.target.value })}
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
          onChange={(event) => updateEntry(shot.timestamp, { notes: event.target.value })}
        />
      </label>
    </div>
  );
}

/** One ball: every number with how it was obtained or why it is missing, and what can be done with it. */
export function ShotSheet({ shot, number, partSwing, onDelete: remove, onReplay, onClose }: ShotSheetProps) {
  const { t } = useI18n();
  // The moment it was hit is what a deletion is remembered by.
  const deletable = !shot.stored || shotTime(shot) !== null;
  const onDelete = useOwner() && deletable ? remove : undefined;
  const { unitSystem } = useUnitPreference();
  const [comparing, setComparing] = useState(false);
  const deleting = useArmed();
  const settling = deleting.isSettling() || undefined;
  const remark = isSimulatedShot(shot)
    ? t('session.simulatedDetail')
    : (whyDoubtful(shot) ?? (partSwing ? t('session.partSwing') : null));
  const { camera_replay: replay } = shot;

  const actions = () => {
    if (onDelete && deleting.isArmed()) {
      return (
        <>
          <p className="page__note">{t('session.deleteDetail')}</p>
          <PanelAction variant="secondary" aria-disabled={settling} onClick={deleting.keep}>
            {t('session.keepShot')}
          </PanelAction>
          <PanelAction variant="danger" aria-disabled={settling} onClick={() => deleting.press(onDelete)}>
            {t('session.deleteConfirm')}
          </PanelAction>
        </>
      );
    }
    return (
      <>
        <PanelAction onClick={onClose}>{t('session.close')}</PanelAction>
        <PanelAction variant="secondary" onClick={() => setComparing(!comparing)}>
          {t(comparing ? 'shots.back' : 'shots.compare')}
        </PanelAction>
        {replay ? (
          <PanelAction variant="secondary" onClick={() => onReplay(replay)}>
            {t('replay.open')}
          </PanelAction>
        ) : null}
        {onDelete && deleting.ranOut() ? (
          <strong className="shot-sheet__not-deleted" role="status">
            {t('app.deletionFailed')}
          </strong>
        ) : null}
        {onDelete ? (
          <PanelAction variant="danger" className="shot-sheet__delete" onClick={() => deleting.press(onDelete)}>
            {t('session.delete')}
          </PanelAction>
        ) : null}
      </>
    );
  };

  return (
    <Sheet title={t('session.shotTitle', { number, club: clubFullText(shot) })} onClose={onClose}>
      <p className="page__note">
        {[shot.profile_name, whenText(shot)].filter(Boolean).join(' · ')}
        {remark ? <strong className="shot-sheet__remark">{remark}</strong> : null}
      </p>
      {comparing ? (
        <CompareFields shot={shot} />
      ) : (
        <dl className="session-sheet__values">
          {shotDetail(shot, unitSystem).map((row) => (
            <div key={row.id}>
              <dt>
                {row.label}
                {row.how ? <small>{[row.how, row.why].filter(Boolean).join(' · ')}</small> : null}
              </dt>
              <dd className={row.value === null ? 'session-sheet__missing' : undefined}>{row.value ?? row.why}</dd>
            </div>
          ))}
        </dl>
      )}
      <div className="session-sheet__actions">{actions()}</div>
    </Sheet>
  );
}
