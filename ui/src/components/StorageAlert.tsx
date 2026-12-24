import { useState } from 'react';
import { useI18n } from '../i18n/useI18n';
import type { StorageStatus } from '../types/storage';
import { showsStorageAlert } from '../utils/storageAlert';
import './StorageAlert.css';

export function StorageAlert({ status }: { status: StorageStatus | null }) {
  const { t } = useI18n();
  const [dismissedAtGb, setDismissedAtGb] = useState<number | null>(null);
  if (!status || !showsStorageAlert(status, dismissedAtGb)) return null;

  return (
    <div className="storage-alert" role="alert">
      <div>
        <strong>{t('storage.low')}</strong>
        <span>{t('storage.lowDetail', { swings: status.swings_left })}</span>
      </div>
      <button type="button" onClick={() => setDismissedAtGb(status.free_gb)}>
        {t('live.dismiss')}
      </button>
    </div>
  );
}
