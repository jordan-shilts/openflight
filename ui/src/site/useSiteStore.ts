import { create } from 'zustand';
import {
  clearAddress,
  endSession,
  forgetKeptShots,
  keepIconCode,
  keepShots,
  keyIn,
  readKeptShots,
  readShots,
  sendPass,
  type Pass,
  type SiteShots,
} from './siteData';

/** Set while this device wants to be signed out, in case the website could not be told. */
const SIGNED_OUT = 'openflight.site-signed-out';
const PLAYER = 'openflight.site-player';
/** The monitor's page at home. */
const HOME = 'openflight.site-home';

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

export type KeyProblem = 'wrong' | 'oldCode' | 'unreachable';

/** How this page was opened: with the long key, or with the monitor's code. */
export interface Opening {
  key?: string | null;
  code?: string | null;
  home?: string | null;
}

interface SiteState {
  /** `unreachable`: no signal and nothing kept, so it is not known whether this device is signed in. */
  phase: 'opening' | 'signed-out' | 'unreachable' | 'open';
  data: SiteShots | null;
  /** What is shown is the copy kept on this device. */
  offline: boolean;
  keyProblem: KeyProblem | null;
  /** The player picked on this device; null follows the monitor's. */
  playerId: string | null;
  /** The monitor's page, for the way to Live; null until a code from the monitor named it. */
  home: string | null;
  /** This browser was just signed in: the moment to add it to the home screen. */
  justSignedIn: boolean;
  start: (opening?: Opening) => Promise<void>;
  /** With what was typed or pasted. */
  signIn: (text: string) => Promise<void>;
  /** With a code scanned while the page was already open. */
  scan: (opening: Opening) => Promise<void>;
  dismissReady: () => void;
  refresh: () => Promise<void>;
  signOut: () => Promise<void>;
  pickPlayer: (id: string) => void;
}

export const useSiteStore = create<SiteState>((set, get) => {
  /** Counts sign-ins and sign-outs, so an answer from before one is not used after it. */
  let turn = 0;
  /** From the address, and not needed yet: a device that is signed in keeps it unused. */
  let code: string | null = null;

  const close = async (keyProblem: KeyProblem | null = null) => {
    turn += 1;
    set({ phase: 'signed-out', data: null, offline: false, keyProblem, justSignedIn: false });
    await forgetKeptShots();
  };

  const tryPass = async (pass: Pass): Promise<KeyProblem | null> => {
    const result = await sendPass(pass);
    if (result === 'wrong') return 'code' in pass ? 'oldCode' : 'wrong';
    if (result === 'unreachable') return result;
    turn += 1;
    remember(SIGNED_OUT, null);
    keepIconCode(result.iconCode, get().home);
    set({ justSignedIn: result.iconCode !== null });
    return null;
  };

  const tryCode = async (): Promise<KeyProblem | null> => {
    const taken = code;
    if (!taken) return null;
    code = null;
    const problem = await tryPass({ code: taken });
    if (problem === 'unreachable') code = taken;
    return problem;
  };

  const hear = (opening: Opening) => {
    code = opening.code ?? null;
    if (!opening.home) return;
    remember(HOME, opening.home);
    set({ home: opening.home });
  };

  const refresh = async (keyProblem: KeyProblem | null = null) => {
    const asked = turn;
    const reading = await readShots();
    if (asked !== turn) return;
    if (reading === 'signed-out') {
      const hadCode = code !== null;
      const problem = await tryCode();
      if (problem === 'unreachable') set({ phase: 'unreachable' });
      else if (hadCode && !problem) await refresh();
      else await close(problem ?? keyProblem);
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
    home: remembered(HOME),
    justSignedIn: false,

    start: async (opening = {}) => {
      hear(opening);
      let keyProblem = opening.key ? await tryPass({ key: opening.key }) : null;
      // Signed out here on purpose; only a code that still works undoes that.
      if (remembered(SIGNED_OUT)) keyProblem = (await tryCode()) ?? keyProblem;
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
      const keyProblem = await tryPass({ key: keyIn(text) });
      set({ keyProblem });
      if (!keyProblem) await refresh();
    },

    scan: async (opening) => {
      hear(opening);
      const keyProblem = get().phase === 'signed-out' ? await tryCode() : null;
      set({ keyProblem });
      if (!keyProblem) await refresh();
    },

    dismissReady: () => set({ justSignedIn: false }),

    refresh: async () => {
      if (get().phase !== 'signed-out') await refresh();
    },

    signOut: async () => {
      remember(SIGNED_OUT, '1');
      code = null;
      clearAddress();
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
