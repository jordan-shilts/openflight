import { useEffect, useCallback } from 'react';
import { socketService } from '../services/socketService';

/** `system` powers the monitor off; `app` stops the OpenFlight server only. */
export type ShutdownMode = 'system' | 'app';

export interface ShutdownInfo {
  mode: ShutdownMode;
  /** The recorder is still measuring a swing; the server refuses until it is done. */
  swing_in_progress: boolean;
}

export class ShutdownRequestError extends Error {
  readonly status: number;
  /** The server's error code, e.g. `swing_in_progress` or `power_off_not_allowed`. */
  readonly code?: string;

  constructor(status: number, code?: string) {
    super(`Shutdown request failed (${status}${code ? `: ${code}` : ''})`);
    this.status = status;
    this.code = code;
  }
}

export function useSocket() {
  useEffect(() => {
    socketService.connect();
  }, []);

  const getShutdownInfo = useCallback(async (): Promise<ShutdownInfo> => {
    try {
      const response = await fetch('/api/shutdown', { method: 'GET' });
      if (!response.ok) return { mode: 'app', swing_in_progress: false };
      const body = (await response.json()) as Partial<ShutdownInfo>;
      return {
        mode: body.mode === 'system' ? 'system' : 'app',
        swing_in_progress: body.swing_in_progress === true,
      };
    } catch {
      // An older server has no GET; its Shut down closes the app only.
      return { mode: 'app', swing_in_progress: false };
    }
  }, []);

  const shutdown = useCallback(async (target?: ShutdownMode) => {
    const response = await fetch('/api/shutdown', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(target ? { target } : {}),
    });
    if (!response.ok) {
      let code: string | undefined;
      try {
        code = ((await response.json()) as { error?: string }).error;
      } catch {
        code = undefined;
      }
      throw new ShutdownRequestError(response.status, code);
    }
  }, []);

  const sleepScreen = useCallback(async () => {
    const response = await fetch('/api/screen/sleep', { method: 'POST' });
    if (!response.ok) {
      throw new Error(`Screen sleep request failed (${response.status})`);
    }
  }, []);

  return { shutdown, getShutdownInfo, sleepScreen };
}
