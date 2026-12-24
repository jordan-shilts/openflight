import { useLayoutEffect, useState, type RefObject } from 'react';
import type { ChartSize } from '../../hooks/useFlightPlayback';

export interface RangeSize extends ChartSize {
  /** From the bottom of the scene to the bottom of the screen on Live, where the range runs on under all of it. */
  foot: number;
  /** On a phone's Live, from the scene up to the top of the page: the sky runs on behind the names and alerts. */
  head: number;
}

/** The scene's size, and how far the picture goes on below it. */
export function useRangeSize(ref: RefObject<HTMLDivElement | null>, initial: ChartSize): RangeSize {
  const [size, setSize] = useState<RangeSize>({ ...initial, foot: 0, head: 0 });

  useLayoutEffect(() => {
    const element = ref.current;
    const screen = element?.closest('.panel-app');
    if (!element || !screen) {
      return undefined;
    }
    const observer = new ResizeObserver(() => {
      if (element.clientWidth === 0 || element.clientHeight === 0) {
        return;
      }
      // Only Live has see-through tabs; on More the range stays above them.
      const live = screen.querySelector('.live-panel__body') !== null;
      const foot = live ? screen.getBoundingClientRect().bottom - element.getBoundingClientRect().bottom : 0;
      const page = document.documentElement.dataset.phone && live ? element.closest('.panel') : null;
      const head = page ? element.getBoundingClientRect().top - page.getBoundingClientRect().top : 0;
      setSize({
        width: element.clientWidth,
        height: element.clientHeight,
        rem: parseFloat(getComputedStyle(document.documentElement).fontSize) || initial.rem,
        foot: Math.max(0, Math.round(foot)),
        head: Math.max(0, Math.round(head)),
      });
    });
    observer.observe(element);
    observer.observe(screen);
    return () => observer.disconnect();
  }, [ref, initial.rem]);

  return size;
}
