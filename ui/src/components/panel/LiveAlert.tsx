import { useMeasuringStore } from '../../stores/useMeasuringStore';
import { useProfileStore } from '../../stores/useProfileStore';
import { useRigSetupStore } from '../../stores/useRigSetupStore';
import { useShotStore } from '../../stores/useShotStore';
import { useSimProblemStore } from '../../stores/useSimProblemStore';
import { AimBannerView } from './AimBanner';
import { SimPlayerBanner } from './SimPlayerBanner';
import { SimProblemBanner } from './SimProblemBanner';
import { currentAimStatus } from './squareLevel';

interface LiveAlertProps {
  /** Who the next shot is saved under. */
  profileName: string;
  onAddProfile: (name: string) => void;
}

/**
 * At most one line over the state row, so the shot keeps its room. First a shot
 * the game did not get, because nothing says it later. Then a player it named
 * who has no profile, because their shots go to someone else. Then the aim, and
 * last a stand-in name. While the monitor cannot measure at all, that fault
 * goes first and the aim waits.
 */
export function LiveAlert({ profileName, onAddProfile }: LiveAlertProps) {
  const missedByGame = useSimProblemStore((store) => store.problems.length > 0);
  const cannotMeasure = useMeasuringStore(
    (store) => store.state === 'no_radar' || (store.state === 'offline' && store.recorderSeen)
  );
  const hint = useProfileStore((store) => store.simPlayerHint);
  const setupAim = useRigSetupStore((store) => store.snapshot?.camera_aim);
  const lastShotAim = useShotStore((store) => store.latestShot?.camera_launch?.aim_status);
  const aim = currentAimStatus(setupAim, lastShotAim);

  if (missedByGame) return <SimProblemBanner />;
  const player = <SimPlayerBanner profileName={profileName} onAdd={onAddProfile} />;
  const stranger = hint?.reason === 'unknown' && hint.name.toLowerCase() !== profileName.toLowerCase();
  if (stranger) return player;
  if (!cannotMeasure && (aim === 'moved' || aim === 'unset')) return <AimBannerView status={aim} />;
  return player;
}
