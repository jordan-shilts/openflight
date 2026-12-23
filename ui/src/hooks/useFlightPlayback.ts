import { useEffect, useLayoutEffect, useState, type RefObject } from 'react';
import { flightTimeAt } from '../components/panel/flightChart';

export interface ChartSize {
  width: number;
  height: number;
  rem: number;
}

function prefersReducedMotion(): boolean {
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

/** Seconds of flight to draw: counts up once after mounting, or is the whole flight at once. */
export function useFlightTime(flightTimeS: number, animate: boolean): number {
  const [playing] = useState(() => animate && !prefersReducedMotion());
  const [time, setTime] = useState(0);

  useEffect(() => {
    if (!playing) {
      return undefined;
    }
    let frame = 0;
    let start: number | null = null;
    const step = (now: number) => {
      start ??= now;
      const shown = flightTimeAt(now - start, flightTimeS);
      setTime(shown);
      if (shown < flightTimeS) {
        frame = requestAnimationFrame(step);
      }
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [playing, flightTimeS]);

  return playing ? time : flightTimeS;
}
