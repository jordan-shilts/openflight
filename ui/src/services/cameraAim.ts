import { useEffect, useState } from 'react';
import { getServerOrigin } from '../utils/serverOrigin';

/**
 * Setup's "Square & level": how square to the target line and how level the
 * monitor stands, read live by the swing recorder (`GET /api/camera-aim`).
 */
export type AimVerdict =
  | 'square'
  | 'turned'
  | 'off'
  | 'moved'
  | 'unset'
  | 'hidden'
  | 'unknown'
  | 'no_camera'
  | 'behind_ball'
  | 'slide'
  // in place of any of the above while the monitor is not level, not still,
  // or (ball line on) no real ball is in view
  | 'level'
  | 'hold_still'
  | 'too_dark'
  | 'no_ball';

/**
 * The ball line: with the monitor directly behind the ball, the line from the
 * camera through the ball is straight however the monitor is turned. Null
 * when it is off.
 */
export interface CameraAimBallLine {
  ball_seen: boolean;
  /** Whether shots use it now (the ball is within ~3 in of the camera's line). */
  used: boolean;
  bearing_deg?: number;
  /** How far to slide the monitor, and which way (from behind it, facing the target). */
  slide_in?: number;
  slide_direction?: 'left' | 'right';
}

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

/** What to draw over the live picture, in that picture's pixels. */
export interface CameraAimView {
  width: number;
  height: number;
  /** Where the line belongs, top to bottom. */
  guide: [number, number][] | null;
  /** Where it is now; lined up when it lies on the guide. */
  line: [number, number][] | null;
  /** The spot taken for the ball (ball line only). */
  ball: { x: number; y: number; diameter: number } | null;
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
  ball_line?: CameraAimBallLine | null;
  /** Why Setup is not green: the level, whether it moved, the ball checks failed. */
  setup_check?: {
    level: 'tilted' | 'unreadable' | null;
    moving: boolean;
    dark?: boolean;
    ball: string[];
  } | null;
  swings: { count: number; needed: number; median_hla_axis_deg: number | null; kept: number };
  level: CameraAimLevel | null;
  /** Absent from a recorder older than the live picture. */
  view?: CameraAimView | null;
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

/** Turn the ball line on or off; true when the recorder took it. Never throws. */
export async function setBallLine(on: boolean, fetcher: typeof fetch = fetch): Promise<boolean> {
  try {
    const response = await fetcher(`${cameraAimUrl()}/ball-line`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ on }),
    });
    return response.ok;
  } catch {
    return false;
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
