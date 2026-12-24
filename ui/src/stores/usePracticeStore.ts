import { create } from 'zustand';
import {
  fetchPracticeRecords,
  savePracticeRecord,
  type PracticeKind,
  type PracticeRecord,
} from '../services/practiceRecords';

const UNSAVED_KEY = 'openflight.practice-unsaved';

function isRecord(entry: unknown): entry is PracticeRecord {
  const { id, profile_id, kind, data } = (entry ?? {}) as Partial<Record<keyof PracticeRecord, unknown>>;
  return (
    [id, profile_id, kind].every((field) => typeof field === 'string') && typeof data === 'object' && data !== null
  );
}

/** A damaged entry is left out, so it cannot keep the good ones from loading. */
export function readUnsaved(): PracticeRecord[] {
  try {
    const stored: unknown = JSON.parse(window.localStorage.getItem(UNSAVED_KEY) ?? '[]');
    return Array.isArray(stored) ? stored.filter(isRecord) : [];
  } catch {
    return [];
  }
}

function keepUnsaved(records: PracticeRecord[]): void {
  try {
    window.localStorage.setItem(UNSAVED_KEY, JSON.stringify(records));
  } catch {
    // Storage can be unavailable; the records stay in memory until the page closes.
  }
}

/** crypto.randomUUID needs HTTPS, and the monitor serves phones over plain HTTP. */
function newId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
}

interface PracticeState {
  /** Whose records these are; empty until the first load. */
  profileId: string;
  /** Saved and not-yet-saved records together, oldest first. */
  records: PracticeRecord[];
  /** Waiting for the server: shown as such, and sent again on the next load or save. */
  unsaved: PracticeRecord[];
  /** The last load got no answer, so earlier records may be missing from the screen. */
  loadFailed: boolean;
  /** The server turned these down for good, so they are lost when this page closes. The screen says so. */
  refused: PracticeRecord[];
  load: (profileId: string) => Promise<void>;
  /** Counts at once on screen; the save follows. */
  add: (profileId: string, kind: PracticeKind, data: Record<string, unknown>) => Promise<void>;
}

function merge(saved: PracticeRecord[], waiting: PracticeRecord[], profileId: string): PracticeRecord[] {
  const known = new Set(saved.map((record) => record.id));
  return [...saved, ...waiting.filter((record) => record.profile_id === profileId && !known.has(record.id))];
}

export const usePracticeStore = create<PracticeState>((set, get) => {
  let sending: Promise<void> | null = null;

  const sendWaiting = async () => {
    for (const record of get().unsaved) {
      const outcome = await savePracticeRecord(record);
      if (outcome === 'failed') {
        return;
      }
      if (outcome === 'refused') {
        console.error('The server refused a practice record', record);
      }
      const unsaved = get().unsaved.filter((waiting) => waiting.id !== record.id);
      keepUnsaved(unsaved);
      set((state) => ({ unsaved, refused: outcome === 'refused' ? [...state.refused, record] : state.refused }));
    }
  };
  /** One sender at a time; a record added meanwhile goes out right after. */
  const send = async () => {
    while (sending) {
      await sending;
    }
    sending = sendWaiting();
    await sending.finally(() => {
      sending = null;
    });
  };

  return {
    profileId: '',
    records: [],
    unsaved: typeof window === 'undefined' ? [] : readUnsaved(),
    loadFailed: false,
    refused: [],
    load: async (profileId) => {
      if (get().profileId !== profileId) {
        set({ profileId, records: merge([], get().unsaved, profileId), loadFailed: false });
      }
      await send();
      const saved = await fetchPracticeRecords(profileId);
      // The player may have changed while the answer was on its way.
      if (get().profileId === profileId) {
        set(saved ? { records: merge(saved, get().records, profileId), loadFailed: false } : { loadFailed: true });
      }
    },
    add: async (profileId, kind, data) => {
      const record: PracticeRecord = { id: newId(), profile_id: profileId, kind, data };
      const unsaved = [...get().unsaved, record];
      keepUnsaved(unsaved);
      set((state) => ({
        unsaved,
        records: state.profileId === profileId ? [...state.records, record] : state.records,
      }));
      await send();
    },
  };
});
