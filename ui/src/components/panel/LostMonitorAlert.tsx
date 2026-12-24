import { useEffect, useState } from 'react';
import { useI18n } from '../../i18n/useI18n';
import { useSystemStore } from '../../stores/useSystemStore';
import { isMonitorsOwnScreen } from '../../utils/ownScreen';
import { AppAlert } from './AppAlert';

/** Longer than a phone takes to reconnect after waking, so that alone never shows it. */
export const LOST_AFTER_MS = 4000;

/** On a phone that cannot reach the monitor: what is on screen is from before. */
export function LostMonitorAlert() {
  const connected = useSystemStore((state) => state.connected);
  return connected || isMonitorsOwnScreen() ? null : <Lost />;
}

/** Mounted anew each time the monitor goes, so the wait and the dismissal start over. */
function Lost() {
  const { t } = useI18n();
  const [shown, setShown] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => setShown(true), LOST_AFTER_MS);
    return () => clearTimeout(timer);
  }, []);

  return shown ? (
    <AppAlert
      kind="warning"
      title={t('phone.lostMonitor')}
      detail={t('phone.lostMonitorDetail')}
      onDismiss={() => setShown(false)}
    />
  ) : null;
}
