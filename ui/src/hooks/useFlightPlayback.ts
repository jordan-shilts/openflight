import { useLayoutEffect, useState, type RefObject } from 'react';

export interface ChartSize {
  width: number;
  height: number;
  rem: number;
}

export function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true;
}

/** The element's size in px, following every resize. */
export function useChartSize(ref: RefObject<HTMLDivElement | null>, initial: ChartSize): ChartSize {
  const [size, setSize] = useState(initial);

  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) {
      return undefined;
    }
    // ResizeObserver also reports the initial size right after observe().
    const observer = new ResizeObserver(() => {
      if (element.clientWidth === 0 || element.clientHeight === 0) {
        return;
      }
      setSize({
        width: element.clientWidth,
        height: element.clientHeight,
        rem: parseFloat(getComputedStyle(document.documentElement).fontSize) || initial.rem,
      });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref, initial.rem]);

  return size;
}
