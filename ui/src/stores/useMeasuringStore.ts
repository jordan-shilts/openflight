import { create } from 'zustand';
import { useShotStore } from './useShotStore';

/**
 * Whether the camera-triggered radar recorder can take a swing. `offline`
 * means no recorder is reporting; `no_radar` means the recorder runs but the
 * TI radar does not answer (it needs its RESET button after some power-ons).
 */
export type MeasuringState = 'offline' | 'ready' | 'measuring' | 'no_radar';

/**
 * The TI radar's start while the recorder already records camera + speed-radar
 * swings without it: `restarting` while it re-sends the config or power-cycles
 * the TI, `needs_reset` once only the RESET button is left, `starting` from the
 * moment it answers again while its config goes out (RESET must not be pressed
 * again then: it would wipe the config being sent).
 */
export type TiRadarState = 'ok' | 'restarting' | 'needs_reset' | 'starting';

/**
 * What the recorder says when a wait gave no shot. `missed`: a swing came while
 * the radars were still reading out the one before, and nothing could measure it.
 */
type MeasuringMiss = 'no_ball' | 'failed' | 'missed';

/** How the last wait ended, when that is worth telling the golfer. `not_shown` is this screen's own finding. */
export type MeasuringNotice = MeasuringMiss | 'not_shown';

/** The server's `measuring_status` event. */
export interface MeasuringStatusMessage {
  state: MeasuringState;
  /** Seconds the radar read is expected to take; only with `measuring`. */
  expected_s?: number | null;
  /** Seconds already gone when this was sent; non-zero for a screen that joined mid-wait. */
  elapsed_s?: number;
  result?: 'shot' | MeasuringMiss;
  /** Why a swing was missed, in the recorder's words (kept in the session log). */
  reason?: string;
  /** Ready before the last swing's result: the wait's outcome is still to come. */
  pending?: boolean;
  /** Why the wait gave no shot (a `reason.<code>` i18n key's code), and its English text. */
  result_reason?: string;
  result_reason_text?: string;
  /** Sent as false while the OPS243 speed radar does not answer. */
  speed_radar_ok?: boolean;
  /** A setup problem the recorder found on its own (e.g. Setup's Net cuts the TI ball line). */
  radar_notice?: string | null;
  /** Sent while the TI radar is not capturing yet; absent means ok. */
  ti_radar?: TiRadarState;
  /** Sent as false on Ready while the OPS243 has not re-armed after the last swing. */
  speed_radar_ready?: boolean;
}

/** The recorder posts a shot before it reports ready; this is slack for a late event. */
export const SHOT_GRACE_MS = 1500;

/** `reason.<code>` translates it; `text` is the recorder's own English. */
export interface NoticeReason {
  code: string;
  text: string;
}

interface MeasuringStoreState {
  state: MeasuringState;
  /** A recorder has reported since the page loaded, so its silence is worth showing. */
  recorderSeen: boolean;
  expectedS: number | null;
  /** Seconds of the wait already gone when this screen heard about it. */
  elapsedS: number;
  /** Changes on every new wait, so the progress bar restarts. */
  waitId: number;
  /** How the last wait ended; stays until the next one starts or a shot arrives. */
  notice: MeasuringNotice | null;
  /** Why that wait gave no shot, when the recorder said. */
  noticeReason: NoticeReason | null;
  /** A swing came after the shot on screen and gave no shot (yet). */
  shotIsOld: boolean;
  /** The speed radar does not answer: hits can be missed until it does. */
  speedRadarOff: boolean;
  /** The recorder's setup notice, shown under Ready until it is fixed. */
  radarNotice: string | null;
  /** The TI radar is still being brought up; swings record without it. */
  tiRadar: TiRadarState;
  /** Ready, but the speed radar has not re-armed: a swing now gets no club speed. */
  speedRadarArming: boolean;
  /** Ready came before the last swing's result, which is still being measured. */
  resultPending: boolean;
  ingest: (message: MeasuringStatusMessage) => void;
  /** A shot reached this screen. */
  shotArrived: () => void;
  /** The session was read again: it may hold a shot this screen missed. */
  sessionRead: () => void;
  goOffline: () => void;
}

const latestShotAt = () => useShotStore.getState().latestShot?.timestamp ?? null;

export const useMeasuringStore = create<MeasuringStoreState>((set, get) => {
  let graceTimer: ReturnType<typeof setTimeout> | null = null;
  // Joining mid-wait, this screen cannot know whether the shot already came.
  let sawWaitStart = false;
  let shotThisWait = false;
  let shotBeforeWait: string | null = null;
  // The recorder went away in the middle of a wait: it may come back without that swing.
  let waitCutOff = false;
  // Ready came before the last swing's result, which is still to come.
  let resultDue = false;

  const clearGraceTimer = () => {
    if (graceTimer) clearTimeout(graceTimer);
    graceTimer = null;
  };

  const startWait = (previous: MeasuringState) => {
    sawWaitStart = previous !== 'offline';
    shotThisWait = false;
    shotBeforeWait = latestShotAt();
    set({ shotIsOld: true, notice: null, noticeReason: null });
  };

  const endWait = (result: 'shot' | MeasuringMiss, noticeReason: NoticeReason | null = null) => {
    if (result === 'missed') {
      // Another swing, made during a readout: told even with this wait's shot on screen.
      // With no shot from this wait, the one on screen is from before the missed swing.
      set({ notice: 'missed', noticeReason, ...(shotThisWait ? {} : { shotIsOld: true }) });
    } else if (shotThisWait) {
      // The shot is on screen: whatever failed after it is not the golfer's news.
      shotThisWait = false;
    } else if (result !== 'shot') {
      set({ shotIsOld: true, notice: result, noticeReason });
    } else if (sawWaitStart) {
      graceTimer = setTimeout(() => {
        graceTimer = null;
        set({ notice: 'not_shown', noticeReason: null });
      }, SHOT_GRACE_MS);
    } else {
      set({ shotIsOld: false });
    }
  };

  return {
    state: 'offline',
    recorderSeen: false,
    expectedS: null,
    elapsedS: 0,
    waitId: 0,
    notice: null,
    noticeReason: null,
    shotIsOld: false,
    speedRadarOff: false,
    speedRadarArming: false,
    resultPending: false,
    radarNotice: null,
    tiRadar: 'ok',
    ingest: (message) => {
      const previous = get().state;
      if (message.state === 'offline') {
        const cutOff = previous === 'measuring' || resultDue;
        get().goOffline();
        waitCutOff = cutOff;
        return;
      }
      set({
        recorderSeen: true,
        speedRadarOff: message.speed_radar_ok === false,
        speedRadarArming: message.state === 'ready' && message.speed_radar_ready === false,
        radarNotice: message.radar_notice ?? null,
        tiRadar: message.ti_radar ?? 'ok',
      });
      if (message.state === 'measuring') {
        clearGraceTimer();
        // The server repeats the current state to every screen whenever one
        // connects: a second Measuring in a row is the same wait.
        waitCutOff = false;
        resultDue = false;
        if (previous !== 'measuring') startWait(previous);
        set((current) => ({
          state: 'measuring',
          resultPending: false,
          expectedS: message.expected_s ?? null,
          elapsedS: message.elapsed_s ?? 0,
          waitId: current.waitId + 1,
        }));
        return;
      }
      set({ state: message.state, expectedS: null, elapsedS: 0 });
      if (message.result) {
        clearGraceTimer();
        const { result_reason: code, result_reason_text: text } = message;
        endWait(message.result, code && text ? { code, text } : null);
      } else if (message.pending) {
        // Ready for the next swing; how this one ended is still to come.
      } else if (waitCutOff || previous === 'measuring') {
        // No word on how the wait ended: the recorder restarted, and the swing is lost.
        endWait('failed');
      }
      waitCutOff = false;
      resultDue = message.pending === true;
      set({ resultPending: resultDue });
    },
    shotArrived: () => {
      clearGraceTimer();
      shotThisWait = true;
      set({ shotIsOld: false, notice: null, noticeReason: null });
    },
    sessionRead: () => {
      const latest = latestShotAt();
      if (latest === null) return;
      if (shotBeforeWait === null ? sawWaitStart : latest > shotBeforeWait) get().shotArrived();
    },
    goOffline: () => {
      clearGraceTimer();
      waitCutOff = false;
      resultDue = false;
      set({
        state: 'offline',
        expectedS: null,
        elapsedS: 0,
        notice: null,
        noticeReason: null,
        speedRadarOff: false,
        speedRadarArming: false,
        resultPending: false,
        radarNotice: null,
        tiRadar: 'ok',
      });
    },
  };
});
