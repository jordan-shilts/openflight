import { useMeasuringStore } from '../../stores/useMeasuringStore';
import { useSimProblemStore } from '../../stores/useSimProblemStore';
import { AimBanner } from './AimBanner';
import { SimPlayerBanner } from './SimPlayerBanner';
import { SimProblemBanner } from './SimProblemBanner';
import { isAimFault, useAimStatus } from './useAimStatus';

interface LiveAlertProps {
  /** Who the next shot is saved under. */
  profileName: string;
  onAddPlayer: (name: string) => void;
}

/**
 * At most one line over the state row, so the shot keeps its room: a shot the
 * game did not get, because nothing says it later, else the aim, else a player
 * the game named that the monitor did not follow: the header names who the shots
 * go to either way. While the monitor cannot measure at all, only that fault and
 * the missed shots show.
 */
export function LiveAlert({ profileName, onAddPlayer }: LiveAlertProps) {
  const missedByGame = useSimProblemStore((store) => store.problems.length > 0);
  const cannotMeasure = useMeasuringStore(
    (store) => store.state === 'no_radar' || (store.state === 'offline' && store.recorderSeen)
  );
  const aimFault = isAimFault(useAimStatus());
  if (missedByGame) return <SimProblemBanner />;
  if (cannotMeasure) return null;
  return aimFault ? <AimBanner /> : <SimPlayerBanner profileName={profileName} onAdd={onAddPlayer} />;
}
