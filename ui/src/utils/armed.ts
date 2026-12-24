/**
 * Buttons change place under the finger. A second tap of the same press, or one
 * meant for what stood there before, must not count.
 */
export const SETTLE_MS = 800;
/** How long a question waits for its second press. */
export const ASK_MS = 6000;

export interface Settle {
  /** What is on screen just changed: presses do not count for a moment. */
  start: () => void;
  isSettling: () => boolean;
  /** Ends it without another redraw. */
  cancel: () => void;
}

/** `onChange` runs when presses count again, so the buttons can be drawn active. */
export function createSettle(onChange: () => void): Settle {
  // A timer and not the clock: the Pi sets its clock once it finds the internet.
  let timer: ReturnType<typeof setTimeout> | null = null;
  const cancel = () => {
    if (timer !== null) clearTimeout(timer);
    timer = null;
  };
  return {
    start: () => {
      cancel();
      timer = setTimeout(() => {
        timer = null;
        onChange();
      }, SETTLE_MS);
    },
    isSettling: () => timer !== null,
    cancel,
  };
}

export interface Armed {
  isArmed: () => boolean;
  /** The question ran out unanswered, and was not asked again since. */
  ranOut: () => boolean;
  /** Just armed: the second press does not count yet. */
  isSettling: () => boolean;
  /** The first press asks, the second one acts. */
  press: (act: () => void) => void;
  /** Takes the question back. A bounce of the first press cannot. */
  keep: () => void;
  /** Ends the question without another redraw. */
  cancel: () => void;
}

/** A press that needs a second one. Left alone, it stops asking. */
export function createArmed(onChange: () => void): Armed {
  const settle = createSettle(onChange);
  let askTimer: ReturnType<typeof setTimeout> | null = null;
  let unanswered = false;
  const cancel = () => {
    settle.cancel();
    if (askTimer !== null) clearTimeout(askTimer);
    askTimer = null;
  };
  const disarm = () => {
    cancel();
    onChange();
  };
  return {
    isArmed: () => askTimer !== null,
    ranOut: () => unanswered,
    isSettling: settle.isSettling,
    press: (act) => {
      if (askTimer === null) {
        unanswered = false;
        askTimer = setTimeout(() => {
          unanswered = true;
          disarm();
        }, ASK_MS);
        settle.start();
        onChange();
      } else if (!settle.isSettling()) {
        disarm();
        act();
      }
    },
    keep: () => {
      if (askTimer !== null && !settle.isSettling()) disarm();
    },
    cancel,
  };
}
