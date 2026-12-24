import { create } from 'zustand';
import { isMonitorsOwnScreen } from '../utils/ownScreen';

/** `refused`: the server turned something down. `paired` and `badCode`: how "Make this my phone" went. */
export type AccessNotice = 'refused' | 'paired' | 'badCode';

interface AccessState {
  /** May clear, delete, change settings and shut down. The server decides; this only hides buttons. */
  owner: boolean;
  notice: AccessNotice | null;
  /** The server's `access` event: on every connect, and when the owner's phones change. */
  hear: (owner: boolean) => void;
  /** Turned down means not the owner, whatever this screen thought. */
  refused: () => void;
  notify: (notice: AccessNotice | null) => void;
}

export const useAccessStore = create<AccessState>((set) => ({
  // Until told: the monitor's own screen always is, so nothing there flickers. A
  // phone usually is a friend's, and a button that appears a moment late is
  // better than one that vanishes under a finger or gets refused.
  owner: isMonitorsOwnScreen(),
  notice: null,
  hear: (owner) => set({ owner }),
  refused: () => set({ owner: false, notice: 'refused' }),
  notify: (notice) => set({ notice }),
}));

/** Whether this screen is the monitor's own or the owner's phone. Hide the owner's buttons when false. */
export const useOwner = () => useAccessStore((state) => state.owner);
