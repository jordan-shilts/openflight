import type { Shot } from '../../types/shot';
import { t, type MessageKey } from '../../i18n';
import { useDrillStore, type Drill } from '../../stores/useDrillStore';
import { useMeasuringStore } from '../../stores/useMeasuringStore';
import { usePracticeStore } from '../../stores/usePracticeStore';
import { useProfileStore } from '../../stores/useProfileStore';
import { useShotStore } from '../../stores/useShotStore';
import type { BallProblem } from './practiceShot';

const NOTICE_TEXT = {
  no_ball: 'practice.noBall',
  failed: 'practice.readFailed',
  missed: 'practice.missed',
  not_shown: 'practice.notShown',
} as const;

const WHY_AGAIN: Record<BallProblem | 'other_club', MessageKey> = {
  unsure: 'practice.why.unsure',
  simulated: 'practice.why.simulated',
  no_flight: 'practice.why.noFlight',
  not_read: 'practice.why.notRead',
  other_club: 'practice.why.otherClub',
};

/** Why this ball has to be hit again, or null when nothing went wrong with the last swing. */
export function againText(problem: BallProblem | 'other_club' | null, ball: number): string | null {
  const { notice } = useMeasuringStore.getState();
  const why = notice ? NOTICE_TEXT[notice] : problem && WHY_AGAIN[problem];
  return why && `${t(why)} ${t('practice.again', { ball })}`;
}

export interface RunningDrill {
  /** Builds the drill again from its current state. */
  refresh: () => void;
  stop: () => void;
  isRunning: () => boolean;
}

/**
 * Runs a drill until it is stopped or replaced. `build` gets the player's name
 * while someone else is up: the drill then waits, and goes on when they return.
 */
export function runDrill(
  profileId: string,
  build: (waitingFor: string | null) => Omit<Drill, 'profileId'>
): RunningDrill {
  let current: Drill | null = null;
  const isRunning = () => current !== null && useDrillStore.getState().drill === current;

  const refresh = () => {
    if (current && !isRunning()) return;
    const { activeProfileId, profiles } = useProfileStore.getState();
    const name = profiles.find((profile) => profile.id === profileId)?.name ?? '';
    current = { profileId, ...build(activeProfileId === profileId ? null : name) };
    useDrillStore.getState().setDrill(current);
  };
  const stop = () => {
    if (isRunning()) useDrillStore.getState().setDrill(null);
  };

  refresh();

  const unsubscribe = [
    useProfileStore.subscribe((state, previous) => {
      if (state.activeProfileId === previous.activeProfileId) return;
      if (!state.profiles.some((profile) => profile.id === profileId)) {
        stop();
        return;
      }
      if (state.activeProfileId === profileId) void usePracticeStore.getState().load(profileId);
      refresh();
    }),
    usePracticeStore.subscribe((state, previous) => {
      if (state.records !== previous.records) refresh();
    }),
    useMeasuringStore.subscribe((state, previous) => {
      if (state.notice !== previous.notice) refresh();
    }),
    useDrillStore.subscribe(() => {
      // refresh() sets `current` before the store hears of it, so a mismatch means the end.
      if (!isRunning()) unsubscribe.forEach((end) => end());
    }),
  ];
  return { refresh, stop, isRunning };
}

/**
 * Calls back once with the shot's final numbers. Mostly that is right away;
 * with sensors that report later, a shot arrives without its launch and is
 * updated, and judging the first version would turn a good ball down. A shot
 * deleted meanwhile is never reported.
 */
export function whenFinal(timestamp: string, done: (shot: Shot) => void): void {
  const waiting = () => useShotStore.getState().shotProcessingShotTimestamp === timestamp;
  const finish = () => {
    const shot = useShotStore.getState().shots.find((candidate) => candidate.timestamp === timestamp);
    if (shot) done(shot);
  };
  // The store learns that more is coming just after it learns of the shot.
  queueMicrotask(() => {
    if (!waiting()) {
      finish();
      return;
    }
    const unsubscribe = useShotStore.subscribe(() => {
      if (waiting()) return;
      unsubscribe();
      finish();
    });
  });
}
