import { useEffect, useState } from 'react';

const STEP = 40;

/**
 * The first rows of a long list, with more added as its end comes into view, so
 * a season of shots opens as fast as a day of them. Put `endRef` below the last row.
 */
export function useGrowingList<T>(items: T[]): { shown: T[]; endRef: (element: HTMLElement | null) => void } {
  const [count, setCount] = useState(STEP);
  const [end, endRef] = useState<HTMLElement | null>(null);
  const more = count < items.length;
  useEffect(() => {
    if (!end || !more) return undefined;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some(({ isIntersecting }) => isIntersecting)) setCount((shown) => shown + STEP);
      },
      { rootMargin: '600px' }
    );
    observer.observe(end);
    return () => observer.disconnect();
    // `count`: an end still in view after a step has to be seen again.
  }, [end, more, count]);
  return { shown: items.slice(0, count), endRef };
}
