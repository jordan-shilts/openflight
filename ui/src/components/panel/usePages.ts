import { useLayoutEffect, useState, useSyncExternalStore, type RefObject } from 'react';

export interface Pages<T> {
  shown: T[];
  /** From 0. */
  page: number;
  count: number;
  go: (page: number) => void;
}

/**
 * One page of a list that would otherwise scroll. A list that got shorter keeps to its last page.
 * It opens on the page that holds item `startAt`.
 */
export function usePages<T>(items: T[], perPage: number, startAt = 0): Pages<T> {
  const [asked, go] = useState<number | null>(null);
  const wanted = asked ?? Math.floor(startAt / perPage);
  const count = Math.max(1, Math.ceil(items.length / perPage));
  const page = Math.min(wanted, count - 1);
  return { shown: items.slice(page * perPage, (page + 1) * perPage), page, count, go };
}

/** An upright phone's page grows with its list, so its height says nothing. */
const UPRIGHT = '(orientation: portrait)';

/** An 800x400 kiosk. Matches the shortest-screen rules in picture.css. */
const SHORT = '(max-height: 440px) and (orientation: landscape)';

function onShortChange(changed: () => void): () => void {
  const query = window.matchMedia(SHORT);
  query.addEventListener('change', changed);
  return () => query.removeEventListener('change', changed);
}

/** On the shortest kiosk five rows of tiles are too low for a finger, so tiles go wider instead. */
export function useShortScreen(): boolean {
  return useSyncExternalStore(
    onShortChange,
    () => window.matchMedia(SHORT).matches,
    () => false
  );
}

/** What a finger needs, whatever the text size. */
const MIN_ROW_PX = 44;

/** How many rows of at least `rowRem` fit in the element; `fallback` before it is measured and on an upright phone. */
export function useRowsThatFit(ref: RefObject<HTMLElement | null>, rowRem: number, fallback: number): number {
  const [rows, setRows] = useState(fallback);
  const [element, setElement] = useState<HTMLElement | null>(null);
  // After every render: a list can appear later than its screen, or be replaced.
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a ref does not tell when it changes; the same element redraws nothing
  useLayoutEffect(() => setElement(ref.current));
  useLayoutEffect(() => {
    if (!element) return undefined;
    const measure = () => {
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
      const upright = window.matchMedia(UPRIGHT).matches;
      setRows(upright ? fallback : Math.max(1, Math.floor(element.clientHeight / Math.max(MIN_ROW_PX, rowRem * rem))));
    };
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [element, rowRem, fallback]);
  return rows;
}
