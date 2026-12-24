import { useI18n } from '../../i18n/useI18n';
import './AppAlert.css';

interface AppAlertProps {
  /** A warning has time; a fault already cost something; `done` is good news. */
  kind?: 'fault' | 'warning' | 'done';
  title: string;
  detail: string;
  /** Says which alert closes, when "Dismiss" alone would not. */
  dismissLabel?: string;
  onDismiss: () => void;
}

/** Something went wrong that no single screen owns. It lies over any screen until it is put away. */
export function AppAlert({ kind = 'fault', title, detail, dismissLabel, onDismiss }: AppAlertProps) {
  const { t } = useI18n();
  return (
    <div className={`app-alert app-alert--${kind}`} role="alert">
      <div className="app-alert__text">
        <strong>{title}</strong>
        <span>{detail}</span>
      </div>
      <button type="button" className="app-alert__button" onClick={onDismiss} aria-label={dismissLabel}>
        {t('live.dismiss')}
      </button>
    </div>
  );
}
