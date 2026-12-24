import { useRigSetupStore } from '../../stores/useRigSetupStore';
import { useShotStore } from '../../stores/useShotStore';
import { currentAimStatus } from './squareLevel';

/** Whether the camera cannot aim sideways, which the Live screen says in a line. */
export function isAimFault(status: string | null): status is 'moved' | 'unset' {
  return status === 'moved' || status === 'unset';
}

export function useAimStatus(): string | null {
  const setupAim = useRigSetupStore((state) => state.snapshot?.camera_aim);
  const lastShotAim = useShotStore((state) => state.latestShot?.camera_launch?.aim_status);
  return currentAimStatus(setupAim, lastShotAim);
}
