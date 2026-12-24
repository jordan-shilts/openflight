import { useMeasuringStore } from '../../stores/useMeasuringStore';
import { useSimProblemStore } from '../../stores/useSimProblemStore';
import { AimBanner } from './AimBanner';
import { SimProblemBanner } from './SimProblemBanner';

/**
 * At most one line over the state row, so the shot keeps its room: a shot the
 * game did not get, because nothing says it later, else the aim. While the
 * monitor cannot measure at all, that fault goes first and the aim waits.
 */
export function LiveAlert() {
  const missedByGame = useSimProblemStore((store) => store.problems.length > 0);
  const cannotMeasure = useMeasuringStore(
    (store) => store.state === 'no_radar' || (store.state === 'offline' && store.recorderSeen)
  );
  if (missedByGame) return <SimProblemBanner />;
  return cannotMeasure ? null : <AimBanner />;
}
