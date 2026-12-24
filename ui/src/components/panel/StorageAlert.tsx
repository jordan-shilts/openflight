import { useI18n } from '../../i18n/useI18n';
import { useSystemStore } from '../../stores/useSystemStore';
import type { StorageStatus } from '../../types/storage';
import { showsStorageAlert } from '../../utils/storageAlert';
import './SimPlayerBanner.css';
import './StorageAlert.css';

interface StorageAlertViewProps {
  status: StorageStatus | null;
  /** Space left when the line was last dismissed. */
  dismissedAtGb: number | null;
  onDismiss?: () => void;
}

/** Says how many more swings the card can record, in the same small line as the game's player. */
export function StorageAlertView({ status, dismissedAtGb, onDismiss }: StorageAlertViewProps) {
  const { t } = useI18n();
  if (!showsStorageAlert(status, dismissedAtGb)) return null;
  return (
    <div className="sim-player storage-alert" role="status">
      <span className="storage-alert__dot" aria-hidden="true" />
      <span className="sim-player__text">{t('storage.low', { swings: status.swings_left })}</span>
      <button type="button" className="page__button sim-player__add" onClick={onDismiss}>
        {t('live.dismiss')}
      </button>
    </div>
  );
}

export function StorageAlert() {
  const status = useSystemStore((state) => state.storageStatus);
  const dismissedAtGb = useSystemStore((state) => state.storageDismissedAtGb);
  const dismiss = useSystemStore((state) => state.dismissStorageAlert);
  return <StorageAlertView status={status} dismissedAtGb={dismissedAtGb} onDismiss={dismiss} />;
}
