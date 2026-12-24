import type { ReactNode } from 'react';
import { TabBar } from '../ui/TabBar';
import { PanelIcon } from './icons';
import { MAIN_VIEWS, tabFor, type PanelView } from './views';
import { useI18n } from '../../i18n/useI18n';
import { useSystemStore } from '../../stores/useSystemStore';
import { useOwner } from '../../stores/useAccessStore';
import { usePhone } from '../../utils/phone';
import { PowerExperience } from '../PowerStatus';
import type { PowerStatus } from '../../types/power';

interface PanelFooterProps {
  currentView: PanelView;
  onChangeView: (view: PanelView) => void;
  /** Asks first: this only opens the confirmation. Omit where there is no monitor to shut down. */
  onShutdown?: () => void;
  shotCount: number;
  debugRecording: boolean;
  /** Before the tabs while Launch Daddy mode is active. */
  brand?: ReactNode;
  /**
   * Battery telemetry. Omit to read `useSystemStore`. Pass it in tests because
   * `renderToString` keeps the store's server snapshot at `null`.
   */
  powerStatus?: PowerStatus | null;
}

/**
 * Bottom bar: five tabs of the same width, the battery when there is one, and the power button.
 * A phone has that button on More: the tabs need the width, and a pocket could press it.
 * The other screens and units sit behind More, which also closes them.
 */
export function PanelFooter({
  currentView,
  onChangeView,
  onShutdown,
  shotCount,
  debugRecording,
  brand,
  powerStatus: powerStatusProp,
}: PanelFooterProps) {
  const { t } = useI18n();
  const phone = usePhone();
  const owner = useOwner();
  const storePowerStatus = useSystemStore((state) => state.powerStatus);
  const powerStatus = powerStatusProp !== undefined ? powerStatusProp : storePowerStatus;
  const options = MAIN_VIEWS.map((id) => {
    const label = t(`nav.${id}`);
    const icon = <PanelIcon name={id} />;
    switch (id) {
      case 'session':
        return { id, label, icon, badge: shotCount > 0 ? <span className="nav__badge">{shotCount}</span> : undefined };
      case 'more':
        return {
          id,
          label,
          icon,
          extraClassName: debugRecording ? 'nav__button--recording' : undefined,
          badge: debugRecording ? <span className="nav__recording-dot" /> : undefined,
        };
      default:
        return { id, label, icon };
    }
  });

  return (
    <div className="panel-footer">
      {brand ? <div className="panel-footer__brand">{brand}</div> : null}
      <TabBar
        className="panel-footer__tabs"
        ariaLabel={t('nav.panels')}
        value={tabFor(currentView)}
        onChange={onChangeView}
        options={options}
      />
      {powerStatus ? <PowerExperience status={powerStatus} variant="chrome" /> : null}
      {owner && !phone ? (
        <button type="button" className="panel-footer__power" onClick={onShutdown} aria-label={t('menu.shutdown')}>
          <PanelIcon name="power" />
        </button>
      ) : null}
    </div>
  );
}
