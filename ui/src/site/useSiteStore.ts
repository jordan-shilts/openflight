import { create } from 'zustand';
import {
  endSession,
  forgetKeptShots,
  keepShots,
  keyIn,
  readKeptShots,
  readShots,
  sendKey,
  type SiteShots,
} from './siteData';

/** Set while this device wants to be signed out, in case the website could not be told. */
const SIGNED_OUT = 'openflight.site-signed-out';
const PLAYER = 'openflight.site-player';

function remember(name: string, value: string | null): void {
  try {
    if (value === null) window.localStorage.removeItem(name);
    else window.localStorage.setItem(name, value);
  } catch {
    // Storage can be unavailable; it holds until the page closes.
  }
}

function remembered(name: string): string | null {
  try {
    return window.localStorage.getItem(name);
  } catch {
    return null;
  }
}

export type KeyProblem = 'wrong' | 'unreachable';

interface SiteState {
  /** `unreachable`: no signal and nothing kept, so it is not known whether this device is signed in. */
  phase: 'opening' | 'signed-out' | 'unreachable' | 'open';
  data: SiteShots | null;
  /** What is shown is the copy kept on this device. */
  offline: boolean;
  keyProblem: KeyProblem | null;
  /** The player picked on this device; null follows the monitor's. */
  playerId: string | null;
  start: (key: string | null) => Promise<void>;
  signIn: (text: string) => Promise<void>;
  refresh: () => Promise<void>;
  signOut: () => Promise<void>;
  pickPlayer: (id: string) => void;
}

export const useSiteStore = create<SiteState>((set, get) => {
  /** Counts sign-ins and sign-outs, so an answer from before one is not used after it. */
  let turn = 0;

  const close = async (keyProblem: KeyProblem | null = null) => {
    turn += 1;
    set({ phase: 'signed-out', data: null, offline: false, keyProblem });
    await forgetKeptShots();
  };

  const tryKey = async (key: string): Promise<KeyProblem | null> => {
    const result = await sendKey(key);
    if (result !== 'ok') return result;
    turn += 1;
    remember(SIGNED_OUT, null);
    return null;
  };

  const refresh = async (keyProblem: KeyProblem | null = null) => {
    const asked = turn;
    const reading = await readShots();
    if (asked !== turn) return;
    if (reading === 'signed-out') {
      await close(keyProblem);
    } else if (reading === 'unreachable') {
      set((state) => (state.data ? { offline: true } : { phase: 'unreachable' }));
    } else {
      set({ phase: 'open', data: reading, offline: false, keyProblem: null });
      await keepShots(reading);
      // Signed out while it was being written.
      if (asked !== turn) await forgetKeptShots();
    }
  };

  return {
    phase: 'opening',
    data: null,
    offline: false,
    keyProblem: null,
    playerId: remembered(PLAYER),

    start: async (key) => {
      const keyProblem = key ? await tryKey(key) : null;
      if (remembered(SIGNED_OUT)) {
        // The last sign-out may not have reached the website.
        await close(keyProblem);
        await endSession();
        return;
      }
      const kept = await readKeptShots();
      if (kept) set({ phase: 'open', data: kept });
      await refresh(keyProblem);
    },

    signIn: async (text) => {
      const keyProblem = await tryKey(keyIn(text));
      set({ keyProblem });
      if (!keyProblem) await refresh();
    },

    refresh: async () => {
      if (get().phase !== 'signed-out') await refresh();
    },

    signOut: async () => {
      remember(SIGNED_OUT, '1');
      remember(PLAYER, null);
      set({ playerId: null });
      await close();
      await endSession();
    },

    pickPlayer: (id) => {
      remember(PLAYER, id);
      set({ playerId: id });
    },
  };
});
