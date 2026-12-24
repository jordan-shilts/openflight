import type { ReactNode } from 'react';
import type { MessageKey } from '../../i18n';
import { useI18n } from '../../i18n/useI18n';
import { LIVE_VIEWS, nextLiveView, type LiveView } from './liveView';

interface LiveViewToggleProps {
  view: LiveView;
  onChange: (view: LiveView) => void;
}

const LABELS: Record<LiveView, MessageKey> = {
  shot: 'live.showShot',
  metrics: 'live.showData',
  flight: 'live.showFlight',
};

const ICONS: Record<LiveView, ReactNode> = {
  shot: (
    <>
      <circle cx="12" cy="9" r="5.5" />
      <path d="M8 18h8M12 18v3" />
    </>
  ),
  metrics: (
    <>
      <rect x="3.5" y="3.5" width="7" height="7" />
      <rect x="13.5" y="3.5" width="7" height="7" />
      <rect x="3.5" y="13.5" width="7" height="7" />
      <rect x="13.5" y="13.5" width="7" height="7" />
    </>
  ),
  flight: (
    <>
      <path d="M3 19c3-11 12-13 17-3" />
      <circle cx="20" cy="16" r="1.6" />
      <path d="M2 21h20" />
    </>
  ),
};

/**
 * Live's three views side by side with the one on screen filled in. An upright
 * phone has room for one button, so it keeps only the next view's icon.
 */
export function LiveViewToggle({ view, onChange }: LiveViewToggleProps) {
  const { t } = useI18n();
  const next = nextLiveView(view);

  return (
    <div className="segments live-view-toggle" role="group" aria-label={t('live.view')}>
      {LIVE_VIEWS.map((option) => (
        <button
          key={option}
          type="button"
          className={`page__button${option === next ? ' live-view-toggle__next' : ''}`}
          aria-label={t(LABELS[option])}
          aria-pressed={option === view}
          onClick={() => onChange(option)}
        >
          <svg className="live-view-toggle__icon" viewBox="0 0 24 24" aria-hidden="true">
            {ICONS[option]}
          </svg>
          <span className="live-view-toggle__label">{t(LABELS[option])}</span>
        </button>
      ))}
    </div>
  );
}
