import { useSyncExternalStore } from 'react';
import { isMonitorsOwnScreen } from './ownScreen';

/** How a phone is held; null on the monitor's touchscreen, a tablet or a computer. */
export type PhoneShape = 'upright' | 'sideways' | null;

const UPRIGHT = '(max-width: 640px) and (orientation: portrait)';
/** The monitor can be this low too, so its own screen is told apart by its address. */
const SIDEWAYS = '(max-width: 960px) and (max-height: 480px) and (orientation: landscape)';

export function phoneShape(ownScreen = isMonitorsOwnScreen()): PhoneShape {
  if (typeof window === 'undefined' || !window.matchMedia) return null;
  if (window.matchMedia(UPRIGHT).matches) return 'upright';
  return !ownScreen && window.matchMedia(SIDEWAYS).matches ? 'sideways' : null;
}

function onTurn(changed: () => void): () => void {
  const queries = [UPRIGHT, SIDEWAYS].map((query) => window.matchMedia(query));
  queries.forEach((query) => query.addEventListener('change', changed));
  return () => queries.forEach((query) => query.removeEventListener('change', changed));
}

export function usePhone(): PhoneShape {
  return useSyncExternalStore(onTurn, phoneShape, () => null);
}

/** Marks the page for phone.css, and keeps the mark right when the phone is turned. */
export function markPhone(): void {
  const mark = () => {
    const shape = phoneShape();
    if (shape) document.documentElement.dataset.phone = shape;
    else delete document.documentElement.dataset.phone;
  };
  mark();
  onTurn(mark);
}
