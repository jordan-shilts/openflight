import type { StorageStatus } from '../types/storage';

/** Dismissing holds until half of the space left at that moment is gone. */
export function showsStorageAlert(status: StorageStatus | null, dismissedAtGb: number | null): boolean {
  if (!status?.low) return false;
  return dismissedAtGb === null || status.free_gb <= dismissedAtGb / 2;
}
