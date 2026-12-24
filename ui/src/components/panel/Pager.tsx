import type { ReactNode } from 'react';
import { useI18n } from '../../i18n/useI18n';
import type { Pages } from './usePages';

/** Back and on through a list's pages. Keeps its place on a single page, so nothing else moves. */
export function Pager({
  pages: { page, count, go },
  children,
}: {
  pages: Pick<Pages<unknown>, 'page' | 'count' | 'go'>;
  /** A button at the end of the row. */
  children?: ReactNode;
}) {
  const { t } = useI18n();
  return (
    <div className="pager">
      <button
        type="button"
        className="page__button pager__step"
        aria-label={t('pager.previous')}
        disabled={page === 0}
        onClick={() => go(page - 1)}
      >
        ‹
      </button>
      <span className="pager__place" role="status">
        {t('pager.place', { page: page + 1, count })}
      </span>
      <button
        type="button"
        className="page__button pager__step"
        aria-label={t('pager.next')}
        disabled={page === count - 1}
        onClick={() => go(page + 1)}
      >
        ›
      </button>
      {children}
    </div>
  );
}
