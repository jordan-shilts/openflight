import { getServerOrigin } from '../utils/serverOrigin';

export type PracticeKind = 'wedge_ball' | 'wedge_reset' | 'target_game' | 'proving_run';

/** One saved practice result. The server keeps `data` as it was sent; its shape belongs to the screen. */
export interface PracticeRecord {
  id: string;
  profile_id: string;
  kind: PracticeKind;
  data: Record<string, unknown>;
  saved_at?: string;
}

const url = (profileId: string) => `${getServerOrigin()}/api/practice/${encodeURIComponent(profileId)}`;

/** This player's records, oldest first, or null when the server cannot say. Never throws. */
export async function fetchPracticeRecords(
  profileId: string,
  fetcher: typeof fetch = fetch
): Promise<PracticeRecord[] | null> {
  try {
    const response = await fetcher(url(profileId), { cache: 'no-store' });
    if (!response.ok) {
      return null;
    }
    const body = (await response.json()) as { records?: unknown };
    return Array.isArray(body.records) ? (body.records as PracticeRecord[]) : null;
  } catch {
    return null;
  }
}

/**
 * `refused` means sending it again cannot help; `failed` is worth another try.
 * The record's id makes a second send harmless. Never throws.
 */
export async function savePracticeRecord(
  record: PracticeRecord,
  fetcher: typeof fetch = fetch
): Promise<'saved' | 'refused' | 'failed'> {
  try {
    const response = await fetcher(url(record.profile_id), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: record.id, kind: record.kind, data: record.data }),
    });
    if (response.ok) {
      return 'saved';
    }
    return response.status >= 400 && response.status < 500 ? 'refused' : 'failed';
  } catch {
    return 'failed';
  }
}
