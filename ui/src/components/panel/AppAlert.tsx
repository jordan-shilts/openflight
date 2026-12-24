import { useI18n } from '../../i18n/useI18n';
import './AppAlert.css';

interface AppAlertProps {
  title: string;
  detail: string;
  /** Says which alert closes, when "Dismiss" alone would not. */
  dismissLabel?: string;
  onDismiss: () => void;
}

/** Something went wrong that no single screen owns. It lies over any screen until it is put away. */
export function AppAlert({ title, detail, dismissLabel, onDismiss }: AppAlertProps) {
  const { t } = useI18n();
  return (
    <div className="app-alert" role="alert">
      <div className="app-alert__text">
        <strong>{title}</strong>
        <span>{detail}</span>
      </div>
      <button type="button" className="page__button" onClick={onDismiss} aria-label={dismissLabel}>
        {t('live.dismiss')}
      </button>
    </div>
  );
}
