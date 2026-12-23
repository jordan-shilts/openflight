import { getClubName } from '../../data/clubs';
import { getActiveLocale, t } from '../../i18n';
import { useDrillStore, type Drill, type DrillChoice, type DrillStatus } from '../../stores/useDrillStore';
import { usePracticeStore } from '../../stores/usePracticeStore';
import { useProfileStore } from '../../stores/useProfileStore';
import { useShotStore } from '../../stores/useShotStore';
import { createSettle } from '../../utils/armed';
import type { Shot } from '../../types/shot';
import { localText, provingList } from './provingList';
import {
  ballInPlay,
  ballPlaces,
  currentRun,
  isFinished,
  LATE_MS,
  markEvent,
  provingShot,
  readRuns,
  shotEvent,
  undoEvent,
  unmarkedPlaces,
  type BallPlace,
  type BallResult,
  type ProvingEvent,
  type ProvingRun,
} from './provingRun';
import { isSimulatedShot } from './usualRange';

export const PROVING_DRILL = 'proving_run';

export function shotName(shot: { shot_number: number | null }): string {
  return shot.shot_number === null ? t('proving.shotNoNumber') : t('proving.shot', { number: shot.shot_number });
}

/** Counts at once on screen; the save follows. */
export function saveProvingEvent(profileId: string, event: ProvingEvent | null): void {
  if (event) {
    void usePracticeStore.getState().add(profileId, 'proving_run', { ...event });
  }
}

/** Marks a ball with its shot as it reads now. */
export function markBall(profileId: string, run: ProvingRun, place: BallPlace, result: Exclude<BallResult, 'skipped'>) {
  const { shot } = place.ball;
  const now = shot && useShotStore.getState().shots.find((entry) => entry.timestamp === shot.timestamp);
  saveProvingEvent(profileId, markEvent(run, place, result, now ? provingShot(now) : shot));
}

/** What the row over the range says, and which answers it offers. */
export function provingStatus(
  run: ProvingRun,
  answer: (result: 'right' | 'wrong' | 'missed') => void,
  undo: () => void
): DrillStatus {
  const locale = getActiveLocale();
  const place = ballInPlay(run);
  const later = unmarkedPlaces(run).filter(({ ball }) => ball !== run.asking).length;
  const laterNote = later > 0 ? [t('proving.toMarkLater', { count: later })] : [];
  const undoChoice: DrillChoice[] = run.lastMark ? [{ label: t('proving.undo'), quiet: true, onPress: undo }] : [];

  const falseHit = run.lastMark?.ball?.result === 'false_hit' ? [t('proving.falseHitSaved')] : [];

  if (!place) {
    return {
      caption: [localText(run.title, locale), ...falseHit, ...laterNote].join('. '),
      headline: t(later > 0 ? 'proving.allHit' : 'proving.allDone'),
      action: t('proving.close'),
      choices: undoChoice,
    };
  }

  const { step } = place.runStep;
  const progress = t('proving.progress', { number: place.number, total: ballPlaces(run).length });
  const { shot } = place.ball;
  if (shot) {
    const unsure = shot.unsure ? [t('proving.unsure')] : [];
    return {
      caption: [progress, `${shotName(shot)}, ${getClubName(shot.club)}`, ...unsure, ...laterNote].join('. '),
      headline: localText(step.check, locale),
      action: t('proving.stop'),
      choices: [
        { label: t('proving.right'), sign: 'check', onPress: () => answer('right') },
        { label: t('proving.wrong'), sign: 'cross', onPress: () => answer('wrong') },
      ],
    };
  }
  return {
    caption: [progress, ...falseHit, ...laterNote].join('. '),
    headline: localText(step.do, locale),
    action: t('proving.stop'),
    choices: [
      step.expect === 'nothing'
        ? { label: t('proving.nothingShowed'), onPress: () => answer('right') }
        : { label: t('proving.showedNothing'), onPress: () => answer('missed') },
      ...undoChoice,
    ],
  };
}

/** Closing the run right after the last practice swing must not hide a false hit that is still on its way. */
function hearLateShots(profileId: string, readRun: () => ProvingRun | null): void {
  const blankAt = readRun()?.lastMark?.ball?.blankAt ?? null;
  const left = blankAt === null ? 0 : blankAt + LATE_MS - Date.now();
  if (left <= 0) {
    return;
  }
  const stop = useShotStore.subscribe(({ shots }, previous) => {
    // The records on screen are another player's once the player changes.
    if (usePracticeStore.getState().profileId !== profileId) {
      return;
    }
    for (const shot of shots) {
      const run = previous.shots.includes(shot) || shot.profile_id !== profileId ? null : readRun();
      const event = run && !isSimulatedShot(shot) ? shotEvent(run, provingShot(shot)) : null;
      if (event && 'late' in event) {
        saveProvingEvent(profileId, event);
      }
    }
  });
  setTimeout(stop, left);
}

/** Puts the run on the Shot screen. Its state is always read back from the saved records. */
export function startProvingDrill(profileId: string): void {
  const { setDrill } = useDrillStore.getState();
  const readRun = () => currentRun(readRuns(usePracticeStore.getState().records), provingList);

  const show = () => {
    // A new object, so the Shot screen draws the next state.
    const run = readRun();
    setDrill({ ...drill, finished: run !== null && isFinished(run) });
  };
  // The buttons change place with each ball, also as a shot arrives.
  const settle = createSettle(() => {
    // Stopped or replaced meanwhile: stay away.
    if (useDrillStore.getState().drill?.describe === drill.describe) {
      show();
    }
  });
  const press = (act: (run: ProvingRun) => void) => {
    const run = readRun();
    if (!run || settle.isSettling()) {
      return;
    }
    act(run);
    settle.start();
    show();
  };
  const answer = (result: 'right' | 'wrong' | 'missed') =>
    press((run) => {
      const place = ballInPlay(run);
      if (place) {
        markBall(profileId, run, place, result);
      }
    });
  const undo = () => press((run) => saveProvingEvent(profileId, undoEvent(run)));

  const drill: Drill = {
    kind: PROVING_DRILL,
    profileId,
    describe: () => {
      const run = readRun();
      return run
        ? { ...provingStatus(run, answer, undo), settling: settle.isSettling() }
        : { caption: '', headline: t('proving.title'), action: t('proving.close') };
    },
    sentence: (shot: Shot) => {
      if (isSimulatedShot(shot)) {
        return t('proving.simulatedShot');
      }
      const last = readRun()?.lastMark?.ball;
      return last?.result === 'false_hit' && last.shot?.timestamp === shot.timestamp
        ? t('proving.falseHitDetail')
        : null;
    },
    onShot: (shot) => {
      const run = readRun();
      if (!run || isSimulatedShot(shot)) {
        return;
      }
      saveProvingEvent(profileId, shotEvent(run, provingShot(shot)));
      settle.start();
      show();
    },
    onAction: () => {
      if (!settle.isSettling()) {
        setDrill(null);
        hearLateShots(profileId, readRun);
      }
    },
  };
  setDrill(drill);
}

// The records on screen are the active player's, so the run pauses while someone
// else is up. Nothing is lost: Continue picks it up where it was.
useProfileStore.subscribe(({ activeProfileId }) => {
  const { drill, setDrill } = useDrillStore.getState();
  if (drill?.kind === PROVING_DRILL && drill.profileId !== activeProfileId) {
    setDrill(null);
  }
});
