import { useState } from 'react';
import { useI18n } from '../i18n/useI18n';
import type { StorageStatus } from '../types/storage';
import { showsStorageAlert } from '../utils/storageAlert';
import { AppAlert } from './panel/AppAlert';

export function StorageAlert({ status }: { status: StorageStatus | null }) {
  const { t } = useI18n();
  const [dismissedAtGb, setDismissedAtGb] = useState<number | null>(null);
  if (!status || !showsStorageAlert(status, dismissedAtGb)) return null;

  return (
    <AppAlert
      kind="warning"
      title={t('storage.low')}
      detail={t('storage.lowDetail', { swings: status.swings_left })}
      onDismiss={() => setDismissedAtGb(status.free_gb)}
    />
  );
}
