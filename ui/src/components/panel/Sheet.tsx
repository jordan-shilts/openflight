import type { ReactNode } from 'react';
import { useI18n } from '../../i18n/useI18n';
import './Sheet.css';

/** Over the whole screen, tabs included. What goes in it has to fit: a kiosk does not scroll. */
export function Sheet({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const { t } = useI18n();
  return (
    <div className="session-sheet">
      <button type="button" className="session-sheet__scrim" aria-label={t('session.close')} onClick={onClose} />
      <div className="session-sheet__box" role="dialog" aria-modal="true" aria-label={title}>
        <h2 className="page__title">{title}</h2>
        <div className="session-sheet__body">{children}</div>
      </div>
    </div>
  );
}
