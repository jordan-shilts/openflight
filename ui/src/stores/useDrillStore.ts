import { create } from 'zustand';
import type { Shot } from '../types/shot';
import { useShotStore } from './useShotStore';

/** What the Shot screen shows of a drill in progress. */
export interface DrillStatus {
  /** Small line, e.g. "Ball 3 of 10". */
  caption: string;
  /** Large line, e.g. "Ball 2 of 3". */
  headline: string;
  /** Set huge before the headline, which then only says what it is, e.g. "105" and "yds target". */
  number?: string;
  /** The headline has to be read from the ball, so it is set larger too. */
  large?: boolean;
  /** The number to play is out, so the shot before it steps back. */
  waiting?: boolean;
  /** The buttons just changed: presses do not count yet, and they look it. */
  settling?: boolean;
  /** The button beside it, e.g. "Stop" or "Done". */
  action: string;
  /** Beside the action while the drill asks to be stopped, e.g. "Yes, stop". */
  confirm?: DrillChoice;
  /** Answers to tap for this ball. Even an empty list gives the drill its own large row, clear of the range. */
  choices?: DrillChoice[];
}

export interface DrillChoice {
  label: string;
  /** Tells two answers apart at a glance. */
  sign?: 'check' | 'cross';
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

/** Shots already heard of, so a list that is sent again reports only the new ones. */
const heard = new Set<string>();

// Lives outside any component: the Live screen is rebuilt on every shot, and a
// drill must keep counting while another tab is open. It goes by the list and
// not by the newest shot, because shots hit while this screen was asleep or
// disconnected arrive all at once with the next full list.
useShotStore.subscribe((state, previous) => {
  if (state.shots === previous.shots) {
    return;
  }
  if (state.shots.length === 0) {
    // Cleared, or the monitor restarted: none of the old ones can come back.
    heard.clear();
  }
  const fresh = state.shots.filter((shot) => !heard.has(shot.timestamp));
  fresh.forEach((shot) => heard.add(shot.timestamp));
  for (const shot of fresh) {
    // Read again each time: a shot can end the drill or replace it with its next state.
    const { drill } = useDrillStore.getState();
    if (drill && drill.profileId === shot.profile_id) {
      drill.onShot(shot);
    }
  }
});
