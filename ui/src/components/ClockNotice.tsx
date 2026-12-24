import { useEffect } from 'react';
import { useI18n } from '../i18n/useI18n';
import { useClockStore } from '../stores/useClockStore';
import './ClockNotice.css';

const SHOW_MS = 8000;

/** "Clock set from iPhone", once, after the Pi took its time from a device. */
export function ClockNotice() {
  const { t } = useI18n();
  const notice = useClockStore((state) => state.notice);
  const dismiss = useClockStore((state) => state.dismiss);

  useEffect(() => {
    if (!notice) return undefined;
    const timer = window.setTimeout(dismiss, SHOW_MS);
    return () => window.clearTimeout(timer);
  }, [notice, dismiss]);

  if (!notice) return null;
  return (
    <div className="clock-notice" role="status" onClick={dismiss}>
      {t('live.clockSet', { device: notice.source })}
    </div>
  );
}
