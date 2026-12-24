import { create } from 'zustand';
import type { PowerStatus } from '../types/power';
import type { SimShotInfo, SimStatus } from '../types/socket';
import type { StorageStatus } from '../types/storage';

interface SystemState {
  connected: boolean;
  mockMode: boolean;
  debugMode: boolean;
  cloudUploadState: 'idle' | 'running' | 'complete' | 'error';
  cloudUploadMessage: string;
  simStatuses: Record<string, SimStatus>;
  latestSimShots: Record<string, SimShotInfo>;
  serverClub: string | null;
  /** The simulator named that club; nobody picked it here. */
  serverClubFromSim: boolean;
  powerStatus: PowerStatus | null;
  storageStatus: StorageStatus | null;
  /** Space left when the low-space line was dismissed; null once space is freed. */
  storageDismissedAtGb: number | null;
  /** The last deleted shot is off the list, but the monitor could not mark its stored copy. */
  deletionNotSaved: boolean;
  /** The last shot asked to be deleted is still saved. */
  deletionFailed: boolean;
  setConnected: (connected: boolean) => void;
  setMockMode: (mockMode: boolean) => void;
  setDebugMode: (debugMode: boolean) => void;
  setCloudUploadStatus: (state: SystemState['cloudUploadState'], message: string) => void;
  setSimStatus: (status: SimStatus) => void;
  setLatestSimShot: (shot: SimShotInfo) => void;
  setServerClub: (club: string | null, fromSim?: boolean) => void;
  setPowerStatus: (status: PowerStatus) => void;
  setStorageStatus: (status: StorageStatus) => void;
  dismissStorageAlert: () => void;
  setDeletionNotSaved: (deletionNotSaved: boolean) => void;
  setDeletionFailed: (deletionFailed: boolean) => void;
}

export const useSystemStore = create<SystemState>((set) => ({
  connected: false,
  mockMode: false,
  debugMode: false,
  cloudUploadState: 'idle',
  cloudUploadMessage: '',
  simStatuses: {},
  latestSimShots: {},
  serverClub: null,
  serverClubFromSim: false,
  powerStatus: null,
  storageStatus: null,
  storageDismissedAtGb: null,
  deletionNotSaved: false,
  deletionFailed: false,
  setConnected: (connected) => set({ connected }),
  setMockMode: (mockMode) => set({ mockMode }),
  setDebugMode: (debugMode) => set({ debugMode }),
  setCloudUploadStatus: (cloudUploadState, cloudUploadMessage) => set({ cloudUploadState, cloudUploadMessage }),
  setSimStatus: (status) =>
    set((state) => ({
      simStatuses: { ...state.simStatuses, [status.target]: status },
    })),
  setLatestSimShot: (shot) =>
    set((state) => ({
      latestSimShots: { ...state.latestSimShots, [shot.target]: shot },
    })),
  setServerClub: (serverClub, serverClubFromSim = false) => set({ serverClub, serverClubFromSim }),
  setPowerStatus: (status) => set({ powerStatus: status }),
  setStorageStatus: (storageStatus) =>
    set((state) => ({
      storageStatus,
      storageDismissedAtGb: storageStatus.low ? state.storageDismissedAtGb : null,
    })),
  dismissStorageAlert: () => set((state) => ({ storageDismissedAtGb: state.storageStatus?.free_gb ?? null })),
  setDeletionNotSaved: (deletionNotSaved) => set({ deletionNotSaved }),
  setDeletionFailed: (deletionFailed) => set({ deletionFailed }),
}));
