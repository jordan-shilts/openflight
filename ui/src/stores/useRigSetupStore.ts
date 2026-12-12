import { create } from 'zustand';

export type RigSetupId = 'simulator' | 'course';
export type RigDistanceSource = 'camera' | 'manual' | 'none';

export interface RigSetupValues {
  ball_distance_m: number | null;
  auto_distance: boolean;
  net_enabled: boolean;
  net_distance_m: number;
  ball_height_m: number;
}

export interface RigSetupSnapshot {
  active: RigSetupId;
  setups: Record<RigSetupId, RigSetupValues>;
  radar_height_m: number;
  camera_ready: boolean;
  scale_samples_needed: number;
  effective: {
    ball_distance_m: number | null;
    distance_source: RigDistanceSource;
    net_distance_m: number | null;
  };
  /** The zero for sideways launch: set once from shots hit at the target. */
  straight_line: {
    set: boolean;
    /** Recent shots with a start line, up to five. */
    shots: number;
    shots_needed: number;
  };
  /**
   * The camera's straight line as the last swing reported it ("moved": the
   * monitor turned, sideways is off until Set). Null until a swing reports.
   */
  camera_aim?: CameraAimStatus | null;
}

export type CameraAimStatus = 'set' | 'followed' | 'unverified' | 'unset' | 'moved' | 'scene_lost';

/** How each half of "Set straight line" went (the camera's when a recorder runs). */
export interface StraightResult {
  radar: { ok: boolean; error?: string };
  camera: { ok: boolean; reason?: string; needed?: number; error?: string };
}

interface RigSetupState {
  snapshot: RigSetupSnapshot | null;
  saveFailed: boolean;
  setSnapshot: (snapshot: RigSetupSnapshot) => void;
  setSaveFailed: (saveFailed: boolean) => void;
}

export const useRigSetupStore = create<RigSetupState>((set) => ({
  snapshot: null,
  saveFailed: false,
  setSnapshot: (snapshot) => set({ snapshot, saveFailed: false }),
  setSaveFailed: (saveFailed) => set({ saveFailed }),
}));
