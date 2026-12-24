import { create } from 'zustand';

/** The server moved the Pi's clock (no RTC battery) and says who gave the time. */
export interface ClockSetMessage {
  source: string;
  offset_s: number;
}

interface ClockState {
  /** What to show, until dismissed or it times out. */
  notice: ClockSetMessage | null;
  /** Shown once per jump: a reconnect replaying the same notice is ignored. */
  lastKey: string | null;
  ingest: (message: ClockSetMessage) => void;
  dismiss: () => void;
}

export const useClockStore = create<ClockState>((set, get) => ({
  notice: null,
  lastKey: null,
  ingest: (message) => {
    const key = `${message.source}|${message.offset_s}`;
    if (get().lastKey === key) return;
    set({ notice: message, lastKey: key });
  },
  dismiss: () => set({ notice: null }),
}));
