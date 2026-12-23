import { create } from 'zustand';
import type { Shot } from '../types/shot';
import { useShotStore } from './useShotStore';

/** What the Shot screen shows of a drill in progress. */
export interface DrillStatus {
  /** Small line, e.g. "Ball 3 of 10". */
  caption: string;
  /** Large line, e.g. "120 yds target". */
  headline: string;
  /** The button beside it, e.g. "Stop" or "Done". */
  action: string;
  /** Answers to tap for this ball. Even an empty list gives the drill its own large row, clear of the range. */
  choices?: DrillChoice[];
}

export interface DrillChoice {
  label: string;
  /** Less in the way than an answer, e.g. Undo. */
  quiet?: boolean;
  onPress: () => void;
}

/**
 * A drill hits real shots, so it runs on the Shot screen: that screen knows
 * drills only through this. Text comes from functions, so a language or unit
 * change shows at once.
 */
export interface Drill {
  kind: string;
  /** Another player's shots do not count towards it. */
  profileId: string;
  /** Draws a flag and frames the range around it. */
  targetYards?: number;
  describe: () => DrillStatus;
  /** Replaces the line under the big number, e.g. with the score for this ball. */
  sentence?: (shot: Shot) => string | null;
  /** Every new shot of this player, unsure and simulated ones included: the drill decides what counts. */
  onShot: (shot: Shot) => void;
  onAction: () => void;
  /** Its result is in: another drill may replace it without losing anything. */
  finished?: boolean;
}

interface DrillState {
  drill: Drill | null;
  /** Starts a drill, or replaces the running one with its next state. */
  setDrill: (drill: Drill | null) => void;
}

export const useDrillStore = create<DrillState>((set) => ({
  drill: null,
  setDrill: (drill) => set({ drill }),
}));

// Lives outside any component: the Live screen is rebuilt on every shot, and a
// drill must keep counting while another tab is open.
useShotStore.subscribe((state, previous) => {
  if (state.shotVersion === previous.shotVersion || !state.latestShot) {
    return;
  }
  const { drill } = useDrillStore.getState();
  if (drill && drill.profileId === state.latestShot.profile_id) {
    drill.onShot(state.latestShot);
  }
});
