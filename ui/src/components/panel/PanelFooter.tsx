import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import Logo from '../../logo/Logo';
import { useDragScroll } from '../../hooks/useDragScroll';
import { tabOverflow, type TabOverflow } from './tabOverflow';
import { TabBar } from '../ui/TabBar';
import type { PanelView } from './views';
import { PANEL_VIEWS } from './views';
import { useI18n } from '../../i18n/useI18n';
import type { MessageKey } from '../../i18n';
import { useUnitPreference } from '../../state/useUnitPreference';
import { getUnitsLabel } from '../../utils/units';
import { useSystemStore } from '../../stores/useSystemStore';
import { PowerExperience } from '../PowerStatus';
import type { PowerStatus } from '../../types/power';

interface PanelFooterProps {
  currentView: PanelView;
  onChangeView: (view: PanelView) => void;
  onOpenMenu: () => void;
  onShutdown: () => void;
  menuOpen: boolean;
  shotCount: number;
  debugRecording: boolean;
  /** Replaces the logo when Launch Daddy mode is active. */
  brand?: ReactNode;
  /**
   * Battery telemetry. Omit to read `useSystemStore`. Pass it in tests because
   * `renderToString` keeps the store's server snapshot at `null`.
   */
  powerStatus?: PowerStatus | null;
}

const VIEWS_WITH_UNITS: ReadonlySet<PanelView> = new Set([
  'live',
  'practice',
  'club',
  'stats',
  'shots',
  'bag',
  'session',
]);

/**
 * Bottom bar: menu button, divider-separated panel tabs, and view meta on the
 * right. Panel actions live in `PanelHeader`.
 *
 * The mockup footer shows four tabs; Club, Profiles and Debug are extra working
 * screens. On a narrow kiosk the row overflows: it scrolls by dragging (native
 * touch scrolling often doesn't on the Pi) and fades at whichever end has more.
 */
export function PanelFooter({
  currentView,
  onChangeView,
  onOpenMenu,
  onShutdown,
  menuOpen,
  shotCount,
  debugRecording,
  brand,
  powerStatus: powerStatusProp,
}: PanelFooterProps) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const unitsLabel = getUnitsLabel(unitSystem);
  const showUnits = VIEWS_WITH_UNITS.has(currentView);
  const storePowerStatus = useSystemStore((state) => state.powerStatus);
  const powerStatus = powerStatusProp !== undefined ? powerStatusProp : storePowerStatus;
  const tabsRef = useRef<HTMLElement>(null);
  const dragScroll = useDragScroll(tabsRef, 'x');
  const [overflow, setOverflow] = useState<TabOverflow>({ left: false, right: false });
  const measureOverflow = useCallback(() => {
    const element = tabsRef.current;
    if (!element) return;
    const next = tabOverflow(element);
    setOverflow((current) => (current.left === next.left && current.right === next.right ? current : next));
  }, []);
  useEffect(() => {
    measureOverflow();
    if (typeof ResizeObserver === 'undefined' || !tabsRef.current) return undefined;
    const observer = new ResizeObserver(measureOverflow);
    observer.observe(tabsRef.current);
    return () => observer.disconnect();
  }, [measureOverflow, shotCount, debugRecording]);
  const tabsClassName = [
    'panel-footer__tabs',
    overflow.left ? 'panel-footer__tabs--more-left' : '',
    overflow.right ? 'panel-footer__tabs--more-right' : '',
  ]
    .filter(Boolean)
    .join(' ');
  const options = PANEL_VIEWS.map((view) => {
    const label = t(`nav.${view.id}` as MessageKey);
    switch (view.id) {
      case 'shots':
        return {
          ...view,
          label,
          badge: shotCount > 0 ? <span className="nav__badge">{shotCount}</span> : undefined,
        };
      case 'debug':
        return {
          ...view,
          label,
          extraClassName: debugRecording ? 'nav__button--recording' : undefined,
          badge: debugRecording ? <span className="nav__recording-dot" /> : undefined,
        };
      default:
        return { ...view, label };
    }
  });

  return (
    <div className="panel-footer">
      <button
        type="button"
        className="panel-footer__menu"
        style={{ border: 'none' }}
        onClick={onOpenMenu}
        aria-expanded={menuOpen}
        aria-label={t('nav.openMenu')}
      >
        {brand ?? <Logo size="small" variant="mono" />}
      </button>

      <div className="panel-footer__nav">
        <TabBar
          className={tabsClassName}
          ariaLabel={t('nav.panels')}
          value={currentView}
          onChange={onChangeView}
          options={options}
          separator={<span className="panel-header__divider" aria-hidden="true" />}
          navProps={{
            ref: tabsRef,
            onScroll: measureOverflow,
            onPointerDown: dragScroll.onPointerDown,
            onPointerMove: dragScroll.onPointerMove,
            onPointerUp: dragScroll.onPointerUp,
            onPointerCancel: dragScroll.onPointerCancel,
            onClickCapture: dragScroll.onClickCapture,
          }}
        />
      </div>

      <div className="panel-footer__meta">
        {showUnits ? <span className="panel-footer__units">{unitsLabel}</span> : null}
        {powerStatus ? <PowerExperience status={powerStatus} variant="chrome" /> : null}
        <button
          type="button"
          className="panel-footer__power"
          onClick={onShutdown}
          aria-label={t('menu.shutdown')}
          title={t('menu.shutdown')}
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" aria-hidden="true">
            <path d="M18.36 6.64a9 9 0 1 1-12.73 0" />
            <line x1="12" y1="2" x2="12" y2="12" />
          </svg>
        </button>
      </div>
    </div>
  );
}
