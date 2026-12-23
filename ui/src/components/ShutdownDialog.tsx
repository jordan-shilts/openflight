import { ProgressIndicator } from './ProgressIndicator';
import { useI18n } from '../i18n/useI18n';
import type { ShutdownMode } from '../hooks/useSocket';

export type ShutdownState = 'confirm' | 'pending' | 'error';

interface ShutdownDialogProps {
  state: ShutdownState;
  /**
   * `system`: the Pi kiosk, where the button powers the whole monitor off.
   * `app`: a development machine, where it stops the OpenFlight server only.
   */
  mode?: ShutdownMode;
  /** The recorder is still measuring a swing; turning off now would lose it. */
  swingInProgress?: boolean;
  /** The server's error code after a refused request. */
  errorCode?: string;
  onConfirm: () => void;
  onCancel: () => void;
  onSleep?: () => void;
  /** Close the app only; offered when this monitor cannot power itself off. */
  onCloseApp?: () => void;
}

export function ShutdownDialog({
  state,
  mode = 'app',
  swingInProgress = false,
  errorCode,
  onConfirm,
  onCancel,
  onSleep,
  onCloseApp,
}: ShutdownDialogProps) {
  const { t } = useI18n();
  const system = mode === 'system';

  if (state === 'pending') {
    return (
      <div className="shutdown-overlay">
        <div
          className="shutdown-dialog shutdown-dialog--pending"
          role="dialog"
          aria-modal="true"
          aria-label={system ? t('shutdown.systemPendingAria') : t('shutdown.pendingAria')}
        >
          <ProgressIndicator
            variant="dialog"
            title={system ? t('shutdown.systemPendingTitle') : t('shutdown.pendingTitle')}
            detail={system ? t('shutdown.systemPendingDetail') : t('shutdown.pendingDetail')}
          />
        </div>
      </div>
    );
  }

  const hasError = state === 'error';
  const title = hasError
    ? t('shutdown.error')
    : system
      ? t('shutdown.systemConfirm')
      : t('shutdown.confirm');
  const detail = hasError
    ? errorCode === 'swing_in_progress'
      ? t('shutdown.swingInProgress')
      : errorCode === 'power_off_not_allowed'
        ? t('shutdown.notAllowed')
        : t('shutdown.errorDetail')
    : system
      ? t('shutdown.systemConfirmDetail')
      : t('shutdown.confirmDetail');
  const blocked = swingInProgress && !hasError;
  const offerCloseApp = hasError && errorCode === 'power_off_not_allowed' && onCloseApp;

  return (
    <div className="shutdown-overlay">
      <div
        className="shutdown-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="shutdown-dialog-title"
        aria-describedby="shutdown-dialog-detail"
      >
        <p id="shutdown-dialog-title">{title}</p>
        <span
          id="shutdown-dialog-detail"
          className={hasError ? 'shutdown-dialog__error' : 'shutdown-dialog__detail'}
        >
          {detail}
        </span>
        {blocked ? (
          <span className="shutdown-dialog__error" role="status">
            {t('shutdown.swingInProgress')}
          </span>
        ) : null}

        <div className="shutdown-dialog__buttons">
          <button type="button" className="shutdown-dialog__cancel" onClick={onSleep} disabled={hasError}>
            Sleep Screen
          </button>

          {offerCloseApp ? (
            <button type="button" className="shutdown-dialog__cancel" onClick={onCloseApp}>
              {t('shutdown.closeApp')}
            </button>
          ) : null}

          <button
            type="button"
            className="shutdown-dialog__confirm"
            onClick={onConfirm}
            disabled={blocked}
            autoFocus={!blocked}
          >
            {hasError ? t('shutdown.tryAgain') : system ? t('shutdown.turnOff') : t('shutdown.closeApp')}
          </button>

          <button type="button" className="shutdown-dialog__cancel" onClick={onCancel}>
            {t('shutdown.cancel')}
          </button>
        </div>
      </div>
    </div>
  );
}
