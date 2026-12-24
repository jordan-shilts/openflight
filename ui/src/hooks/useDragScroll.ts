import { useState, type RefObject } from 'react';
import { prefersReducedMotion } from './useFlightPlayback';

/** How far the pointer moves before a press counts as a drag, not a tap. */
const DRAG_THRESHOLD_PX = 8;
/** Only movement this recent counts towards the speed at release, so a drag that stops first does not coast. */
const VELOCITY_WINDOW_MS = 100;
const MAX_VELOCITY = 3; // px per ms
const MIN_VELOCITY = 0.02; // px per ms
/** The time constant of the slowdown after release. Smaller stops sooner. */
const MOMENTUM_DECAY_MS = 200;
/** On window before anything else sees the event. */
const CAPTURE = { capture: true };
/** These use a mouse drag themselves. */
const OWN_DRAG_SELECTOR = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';

interface Press {
  pointerId: number;
  startX: number;
  startY: number;
  lastY: number;
  dragging: boolean;
  samples: { time: number; y: number }[];
}

function preventDefault(event: Event): void {
  event.preventDefault();
}

/** Make vertical mouse drags scroll `element`. Returns the cleanup. */
export function attachDragScroll(element: HTMLElement): () => void {
  let press: Press | null = null;
  // Kept here because the browser may round scrollTop, which would lose slow movement.
  let position = 0;
  let frame = 0;
  let clickTimer = 0;

  const maxScroll = () => Math.max(0, element.scrollHeight - element.clientHeight);

  /** Scroll by `delta` px. False at either end. */
  const scrollBy = (delta: number): boolean => {
    const wanted = position + delta;
    position = Math.min(maxScroll(), Math.max(0, wanted));
    element.scrollTop = position;
    return position === wanted;
  };

  const stopMomentum = () => {
    cancelAnimationFrame(frame);
    frame = 0;
  };

  const startMomentum = (initialVelocity: number) => {
    let velocity = Math.min(MAX_VELOCITY, Math.max(-MAX_VELOCITY, initialVelocity));
    let lastTime: number | null = null;
    let lastTop = element.scrollTop;
    const step = (time: number) => {
      frame = 0;
      // Something else scrolled the list (a reset, a key): let it win.
      if (Math.abs(element.scrollTop - lastTop) > 1) {
        return;
      }
      const elapsed = lastTime === null ? 0 : time - lastTime;
      lastTime = time;
      const moved = scrollBy(velocity * elapsed);
      lastTop = element.scrollTop;
      velocity *= Math.exp(-elapsed / MOMENTUM_DECAY_MS);
      if (moved && Math.abs(velocity) >= MIN_VELOCITY) {
        frame = requestAnimationFrame(step);
      }
    };
    if (Math.abs(velocity) >= MIN_VELOCITY) {
      frame = requestAnimationFrame(step);
    }
  };

  const suppressClick = (event: Event) => {
    event.preventDefault();
    event.stopImmediatePropagation();
    allowClicks();
  };
  const allowClicks = () => {
    window.clearTimeout(clickTimer);
    window.removeEventListener('click', suppressClick, CAPTURE);
  };
  const suppressNextClick = () => {
    window.addEventListener('click', suppressClick, CAPTURE);
    // The browser sends a drag's own click right after pointerup, before any timer. Any later click is a new one.
    clickTimer = window.setTimeout(allowClicks, 0);
  };

  const endPress = () => {
    press = null;
    window.removeEventListener('pointermove', onPointerMove, CAPTURE);
    window.removeEventListener('pointerup', onPointerUp, CAPTURE);
    window.removeEventListener('pointercancel', onPointerCancel, CAPTURE);
    window.removeEventListener('selectstart', preventDefault, CAPTURE);
    window.removeEventListener('dragstart', preventDefault, CAPTURE);
  };

  const release = (released: Press, time: number) => {
    endPress();
    if (!released.dragging) {
      return;
    }
    suppressNextClick();
    const recent = released.samples.filter((sample) => time - sample.time <= VELOCITY_WINDOW_MS);
    if (recent.length < 2 || prefersReducedMotion()) {
      return;
    }
    const elapsed = time - recent[0].time;
    if (elapsed > 0) {
      startMomentum((recent[0].y - released.lastY) / elapsed);
    }
  };

  const onPointerMove = (event: PointerEvent) => {
    if (!press || event.pointerId !== press.pointerId) {
      return;
    }
    // The button came up where this page could not see it.
    if ((event.buttons & 1) === 0) {
      release(press, event.timeStamp);
      return;
    }
    if (!press.dragging) {
      const dx = event.clientX - press.startX;
      const dy = event.clientY - press.startY;
      if (Math.max(Math.abs(dx), Math.abs(dy)) < DRAG_THRESHOLD_PX) {
        return;
      }
      // A sideways drag, or a list with nothing to scroll, is not ours.
      if (Math.abs(dx) > Math.abs(dy) || maxScroll() === 0) {
        endPress();
        return;
      }
      press.dragging = true;
      position = element.scrollTop;
      // Start from the edge of the threshold, so the list does not jump.
      press.lastY = press.startY + Math.sign(dy) * DRAG_THRESHOLD_PX;
    }
    scrollBy(press.lastY - event.clientY);
    press.lastY = event.clientY;
    press.samples = press.samples.filter((sample) => event.timeStamp - sample.time <= VELOCITY_WINDOW_MS);
    press.samples.push({ time: event.timeStamp, y: event.clientY });
  };

  const onPointerUp = (event: PointerEvent) => {
    if (press && event.pointerId === press.pointerId) {
      release(press, event.timeStamp);
    }
  };

  const onPointerCancel = (event: PointerEvent) => {
    if (press && event.pointerId === press.pointerId) {
      endPress();
    }
  };

  const onPointerDown = (event: PointerEvent) => {
    stopMomentum();
    allowClicks();
    // Touch and pen scroll natively; doing it here too would scroll twice.
    if (event.pointerType !== 'mouse' || event.button !== 0 || event.defaultPrevented) {
      return;
    }
    if ((event.target as Element | null)?.closest?.(OWN_DRAG_SELECTOR)) {
      return;
    }
    // A press on the scrollbar already scrolls.
    if (event.clientX >= element.getBoundingClientRect().left + element.clientLeft + element.clientWidth) {
      return;
    }
    endPress();
    press = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      lastY: event.clientY,
      dragging: false,
      samples: [{ time: event.timeStamp, y: event.clientY }],
    };
    // On window, so a drag that leaves the list keeps scrolling and still ends.
    window.addEventListener('pointermove', onPointerMove, CAPTURE);
    window.addEventListener('pointerup', onPointerUp, CAPTURE);
    window.addEventListener('pointercancel', onPointerCancel, CAPTURE);
    // Text selection and picture dragging start before the threshold, so stop them from the press on.
    window.addEventListener('selectstart', preventDefault, CAPTURE);
    window.addEventListener('dragstart', preventDefault, CAPTURE);
  };

  element.addEventListener('pointerdown', onPointerDown);
  element.addEventListener('wheel', stopMomentum, { passive: true });
  return () => {
    element.removeEventListener('pointerdown', onPointerDown);
    element.removeEventListener('wheel', stopMomentum);
    endPress();
    stopMomentum();
    allowClicks();
  };
}

/**
 * A ref that attaches drag scrolling when React sets it and detaches it when
 * React clears it. An effect would miss an element that mounts or is swapped
 * without the hook's own component rendering again.
 */
export function createDragScrollRef<T extends HTMLElement>(): RefObject<T | null> {
  let current: T | null = null;
  let detach: (() => void) | null = null;
  return {
    get current() {
      return current;
    },
    set current(element: T | null) {
      if (element === current) {
        return;
      }
      detach?.();
      current = element;
      detach = element ? attachDragScroll(element) : null;
    },
  };
}

/**
 * Put the returned ref on an element with `overflow-y: auto`. The Pi's
 * touchscreen reports a finger as a mouse, so the browser does not scroll it.
 */
export function useDragScroll<T extends HTMLElement>(): RefObject<T | null> {
  const [ref] = useState(() => createDragScrollRef<T>());
  return ref;
}
