import type { StorageStatus } from '../types/storage';

/** Dismissing holds until half of the space left at that moment is gone; on a full card, until space is freed. */
export function showsStorageAlert(status: StorageStatus | null, dismissedAtGb: number | null): status is StorageStatus {
  if (!status?.low) return false;
  return dismissedAtGb === null || (status.free_gb < dismissedAtGb && status.free_gb <= dismissedAtGb / 2);
}
