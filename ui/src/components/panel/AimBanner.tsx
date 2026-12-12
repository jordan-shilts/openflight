import { useI18n } from '../../i18n/useI18n';
import { useRigSetupStore } from '../../stores/useRigSetupStore';
import { useShotStore } from '../../stores/useShotStore';
import { currentAimStatus } from './squareLevel';
import './MeasuringBanner.css';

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
  if (status !== 'moved' && status !== 'unset') return null;
  const banner = BANNERS[status];
  return (
    <div className="measuring-banner measuring-banner--no-radar aim-banner" role="alert">
      <span className="measuring-banner__dot" aria-hidden="true" />
      <span className="measuring-banner__label">{t(banner.title)}</span>
      <span className="measuring-banner__detail">{t(banner.detail)}</span>
    </div>
  );
}

export function AimBanner() {
  const setupAim = useRigSetupStore((state) => state.snapshot?.camera_aim);
  const lastShotAim = useShotStore((state) => state.latestShot?.camera_launch?.aim_status);
  return <AimBannerView status={currentAimStatus(setupAim, lastShotAim)} />;
}
