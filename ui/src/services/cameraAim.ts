import { useEffect, useState } from 'react';
import { getServerOrigin } from '../utils/serverOrigin';

/**
 * Setup's "Square & level": how square to the target line and how level the
 * monitor stands, read live by the swing recorder (`GET /api/camera-aim`).
 */
export type AimVerdict = 'square' | 'turned' | 'off' | 'moved' | 'unset' | 'hidden' | 'unknown' | 'no_camera';

export interface CameraAimLevel {
  /** + = tilted back (nose up). */
  pitch_deg: number;
  /** + = left side down, seen from behind facing the target. */
  roll_deg: number | null;
  /** Since the camera was calibrated; null when it never was. */
  pitch_change_deg: number | null;
  roll_change_deg: number | null;
  calibrated: boolean;
}

export interface CameraAimReport {
  status: string | null;
  verdict: AimVerdict;
  usable: boolean;
  /** Turn since the straight line was set; negative = the monitor turned right. */
  bump_deg: number | null;
  turn_deg: number | null;
  turn_direction: 'left' | 'right' | null;
  scene_match: number | null;
  target_yaw_deg: number | null;
  swings: { count: number; needed: number; median_hla_axis_deg: number | null; kept: number };
  level: CameraAimLevel | null;
  stale?: boolean;
}

export type CameraAimState =
  { kind: 'loading' } | { kind: 'report'; report: CameraAimReport } | { kind: 'unavailable'; reason: string };

const cameraAimUrl = () => `${getServerOrigin()}/api/camera-aim`;

/** One reading; never throws. */
export async function fetchCameraAim(fetcher: typeof fetch = fetch): Promise<CameraAimState> {
  try {
    const response = await fetcher(cameraAimUrl(), { cache: 'no-store' });
    const body = (await response.json()) as Partial<CameraAimReport> & { reason?: string };
    if (!response.ok || typeof body.verdict !== 'string') {
      return { kind: 'unavailable', reason: body.reason ?? 'unavailable' };
    }
    return { kind: 'report', report: body as CameraAimReport };
  } catch {
    return { kind: 'unavailable', reason: 'unavailable' };
  }
}

export const CAMERA_AIM_POLL_MS = 1000;

/**
 * The live reading while the calling panel is open: a new request a second
 * after the last answer (never two at once, so a slow recorder is not piled on).
 */
export function useCameraAim(intervalMs: number = CAMERA_AIM_POLL_MS): CameraAimState {
  const [state, setState] = useState<CameraAimState>({ kind: 'loading' });
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const poll = async () => {
      const next = await fetchCameraAim();
      if (stopped) return;
      setState(next);
      timer = setTimeout(() => void poll(), intervalMs);
    };
    void poll();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, [intervalMs]);
  return state;
}
