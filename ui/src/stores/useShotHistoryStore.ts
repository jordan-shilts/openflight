import { create } from 'zustand';
import { fetchShotHistory, type HistoryRow } from '../services/shotHistory';

interface ShotHistoryState {
  /** Shots stored before now; empty until they load, or when they cannot. */
  rows: HistoryRow[];
  /**
   * Read the stored shots. The server may go through every session log for it,
   * so this runs when the app connects and after a session is cleared, not on each
   * swing: today's shots are already in the shot store.
   */
  load: (fetchRows?: () => Promise<HistoryRow[] | null>) => Promise<void>;
}

export const useShotHistoryStore = create<ShotHistoryState>((set) => ({
  rows: [],
  load: async (fetchRows = fetchShotHistory) => {
    const rows = await fetchRows();
    if (rows) {
      set({ rows });
    }
  },
}));
