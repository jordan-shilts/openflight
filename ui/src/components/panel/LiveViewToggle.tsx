import type { ReactNode } from 'react';
import type { MessageKey } from '../../i18n';
import { useI18n } from '../../i18n/useI18n';
import { nextLiveView, type LiveView } from './liveView';
import { PanelAction } from './PanelAction';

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

/** Steps Live through its views and names the next one; upright phones show only the icon. */
export function LiveViewToggle({ view, onChange }: LiveViewToggleProps) {
  const { t } = useI18n();
  const next = nextLiveView(view);
  const label = t(LABELS[next]);

  return (
    <PanelAction variant="secondary" className="live-view-toggle" aria-label={label} onClick={() => onChange(next)}>
      <svg className="live-view-toggle__icon" viewBox="0 0 24 24" aria-hidden="true">
        {ICONS[next]}
      </svg>
      <span className="live-view-toggle__label">{label}</span>
    </PanelAction>
  );
}
