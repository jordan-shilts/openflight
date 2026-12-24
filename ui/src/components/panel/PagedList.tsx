import { useRef, type CSSProperties, type ReactNode } from 'react';
import { Pager } from './Pager';
import { usePages, useRowsThatFit } from './usePages';

interface PagedListProps<T> {
  items: T[];
  /** Least height of a row; as many as fit share the space evenly. */
  rowRem: number;
  /** Rows on an upright phone, and before the space is measured. */
  rows: number;
  /** The item to open on. */
  startAt?: number;
  ariaLabel: string;
  /** One <li>. */
  children: (item: T) => ReactNode;
}

/** A list that turns pages instead of scrolling. */
export function PagedList<T>({ items, rowRem, rows, startAt, ariaLabel, children }: PagedListProps<T>) {
  const listRef = useRef<HTMLUListElement>(null);
  const fit = useRowsThatFit(listRef, rowRem, rows);
  const pages = usePages(items, fit, startAt);
  return (
    <>
      <ul className="paged-list" ref={listRef} style={{ '--rows': fit } as CSSProperties} aria-label={ariaLabel}>
        {pages.shown.map(children)}
      </ul>
      {pages.count > 1 ? <Pager pages={pages} /> : null}
    </>
  );
}
