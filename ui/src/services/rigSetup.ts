import {
  useRigSetupStore,
  type RigSetupId,
  type RigSetupSnapshot,
  type StraightResult,
} from '../stores/useRigSetupStore';
import { getServerOrigin } from '../utils/serverOrigin';

export interface RigSetupChange {
  active?: RigSetupId;
  setup?: RigSetupId;
  /** Null: not measured yet. */
  ball_distance_m?: number | null;
  auto_distance?: boolean;
  net_enabled?: boolean;
  net_distance_m?: number;
  radar_height_m?: number;
  straight_line?: 'set' | 'clear';
}

const rigSetupUrl = () => `${getServerOrigin()}/api/rig-setup`;

async function requestSnapshot(init?: RequestInit): Promise<boolean> {
  const store = useRigSetupStore.getState();
  try {
    const response = await fetch(rigSetupUrl(), { cache: 'no-store', ...init });
    if (!response.ok) {
      store.setSaveFailed(true);
      return false;
    }
    store.setSnapshot((await response.json()) as RigSetupSnapshot);
    return true;
  } catch {
    store.setSaveFailed(true);
    return false;
  }
}

/** Load the saved setups when the panel opens. */
export function refreshRigSetup(): Promise<boolean> {
  return requestSnapshot();
}

/** Send one change; the store updates from the server's answer. */
export function changeRigSetup(change: RigSetupChange): Promise<boolean> {
  return requestSnapshot({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(change),
  });
}

/**
 * Setup's "Set straight line": the radar's zero and, with a swing recorder,
 * the camera's line too. Either may be set without the other; the answer
 * says how each went (null when the kiosk did not answer).
 */
export async function setStraightLine(): Promise<StraightResult | null> {
  const store = useRigSetupStore.getState();
  try {
    const response = await fetch(rigSetupUrl(), {
      method: 'POST',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ straight_line: 'set' } satisfies RigSetupChange),
    });
    const body = (await response.json()) as Partial<RigSetupSnapshot> & {
      straight_result?: StraightResult;
      error?: string;
    };
    if (response.ok) {
      const { straight_result: result, ...snapshot } = body;
      store.setSnapshot(snapshot as RigSetupSnapshot);
      return result ?? { radar: { ok: true }, camera: { ok: true } };
    }
    if (body.straight_result) return body.straight_result;
    store.setSaveFailed(true);
    return null;
  } catch {
    store.setSaveFailed(true);
    return null;
  }
}
