import { useI18n } from '../../i18n/useI18n';
import { isAimFault, useAimStatus } from './useAimStatus';
import './AimBanner.css';

const BANNERS = {
  moved: { title: 'aim.movedTitle', detail: 'aim.movedDetail' },
  unset: { title: 'aim.unsetTitle', detail: 'aim.unsetDetail' },
} as const;

/**
 * A red line across the Live screen while the camera cannot aim sideways:
 * the monitor turned ("moved") or its straight line was never set ("unset").
 * The shot then has no measured sideways, which must not pass for straight.
 */
export function AimBannerView({ status }: { status: string | null }) {
  const { t } = useI18n();
  if (!isAimFault(status)) return null;
  const banner = BANNERS[status];
  return (
    <div className="aim-banner" role="alert">
      <span className="aim-banner__dot" aria-hidden="true" />
      <span className="aim-banner__label">{t(banner.title)}</span>
      <span className="aim-banner__detail">{t(banner.detail)}</span>
    </div>
  );
}

export function AimBanner() {
  return <AimBannerView status={useAimStatus()} />;
}
