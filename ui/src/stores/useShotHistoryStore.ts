import { create } from 'zustand';
import { fetchShotHistory, type HistoryRow } from '../services/shotHistory';

interface ShotHistoryState {
  /** Shots stored before now; empty until they load, or when they cannot. */
  rows: HistoryRow[];
  /** `failed`: the last read did, so `rows` may be missing shots. */
  status: 'loading' | 'ready' | 'failed';
  /**
   * Read the stored shots. The server may go through every session log for it,
   * so this runs when the app connects and after a session is cleared or a
   * shot deleted, not on each swing: today's shots are already in the shot store.
   */
  load: (fetchRows?: () => Promise<HistoryRow[] | null>) => Promise<void>;
}

export const useShotHistoryStore = create<ShotHistoryState>((set) => ({
  rows: [],
  status: 'loading',
  load: async (fetchRows = fetchShotHistory) => {
    const rows = await fetchRows();
    set(rows ? { rows, status: 'ready' } : { status: 'failed' });
  },
}));
