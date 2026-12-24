import { useState, type ReactNode } from 'react';
import { useI18n } from '../../i18n/useI18n';
import { Sheet } from './Sheet';
import './InfoButton.css';

/** A small round "i": the detail a screen has no room for opens in a sheet. */
export function InfoButton({
  title,
  children,
  initialOpen = false,
}: {
  title: string;
  children: ReactNode;
  /** For tests, which cannot tap. */
  initialOpen?: boolean;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(initialOpen);
  const close = () => setOpen(false);
  return (
    <>
      <button
        type="button"
        className="info-button"
        aria-label={t('info.about', { name: title })}
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        <span aria-hidden="true">i</span>
      </button>
      {open ? (
        <Sheet title={title} onClose={close}>
          <div className="info-button__detail">{children}</div>
          <div className="session-sheet__actions">
            <button type="button" className="page__button page__button--primary" onClick={close}>
              {t('session.close')}
            </button>
          </div>
        </Sheet>
      ) : null}
    </>
  );
}
