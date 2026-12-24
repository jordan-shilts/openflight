import { useLayoutEffect, useState, type RefObject } from 'react';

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

/** What a finger needs, whatever the text size. */
const MIN_ROW_PX = 44;

/** How many rows of at least `rowRem` fit in the element; `fallback` before it is measured and on an upright phone. */
export function useRowsThatFit(ref: RefObject<HTMLElement | null>, rowRem: number, fallback: number): number {
  const [rows, setRows] = useState(fallback);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return undefined;
    const measure = () => {
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
      const upright = window.matchMedia(UPRIGHT).matches;
      setRows(upright ? fallback : Math.max(1, Math.floor(element.clientHeight / Math.max(MIN_ROW_PX, rowRem * rem))));
    };
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref, rowRem, fallback]);
  return rows;
}
