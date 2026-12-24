import { io, type Socket } from 'socket.io-client';
import { useAccessStore } from '../stores/useAccessStore';
import { useSimProblemStore } from '../stores/useSimProblemStore';
import { useSystemStore } from '../stores/useSystemStore';
import { useShotStore } from '../stores/useShotStore';
import { useCameraStore, type CameraCaptureSettings } from '../stores/useCameraStore';
import { useRigSetupStore, type RigSetupSnapshot } from '../stores/useRigSetupStore';
import { useMeasuringStore, type MeasuringStatusMessage } from '../stores/useMeasuringStore';
import { useDebugStore } from '../stores/useDebugStore';
import { useClockStore, type ClockSetMessage } from '../stores/useClockStore';
import { clientTimeMessage } from '../utils/clientTime';
import {
  type Shot,
  type SessionState,
  type TriggerDiagnostic,
  type TriggerDiagnosticUpdate,
  type TriggerStatus,
} from '../types/shot';
import type { DebugReading, RadarConfig, DebugShotLog, SimProblem, SimShotInfo, SimStatus } from '../types/socket';
import type { PowerStatus } from '../types/power';
import type { StorageStatus } from '../types/storage';
import { isMonitorsOwnScreen } from '../utils/ownScreen';
import { getServerOrigin } from '../utils/serverOrigin';
import { handleShotMessage, handleShotUpdate, type ShotMessage, type ShotUpdateMessage } from './handleShotMessage';
import { ingestSessionClub } from './sessionClubSync';
import { remainingShotsAfterClear } from './sessionClear';
import { catchUp, onWake } from './wakeUp';
import { useProfileStore } from '../stores/useProfileStore';
import type { ProfilesSnapshot } from '../types/profile';

const SOCKET_URL = getServerOrigin();

class SocketService {
  private socket: Socket | null = null;
  private sessionClearedListeners = new Set<() => void>();
  private shotDeletedListeners = new Set<(timestamp?: string) => void>();
  private stopWaking: (() => void) | null = null;

  connect() {
    if (this.socket) return;

    this.socket = io(SOCKET_URL, {
      transports: ['websocket', 'polling'],
    });

    this.setupListeners();
    const { socket } = this;
    // The monitor's own screen never sleeps away from its server.
    if (!isMonitorsOwnScreen()) this.stopWaking = onWake(() => catchUp(socket));
  }

  /** Start the connection over, so that it carries the cookies this phone has now. */
  reconnect() {
    this.socket?.disconnect().connect();
  }

  disconnect() {
    this.stopWaking?.();
    this.stopWaking = null;
    if (this.socket) {
      this.socket.close();
      this.socket = null;
    }
  }

  private setupListeners() {
    if (!this.socket) return;

    this.socket.on('connect', () => {
      console.log('Connected to server');
      useSystemStore.getState().setConnected(true);
      this.socket?.emit('get_session');
      this.socket?.emit('get_trigger_status');
      this.socket?.emit('get_radar_config');
      this.socket?.emit('get_camera_capture_settings');
      this.socket?.emit('get_profiles');
      // The Pi has no clock battery: offer this device's time (it is used only
      // when the Pi has no internet time and is more than 2 minutes off).
      this.socket?.emit('client_time', clientTimeMessage());
    });

    this.socket.on('clock_set', (data: ClockSetMessage) => {
      useClockStore.getState().ingest(data);
    });

    this.socket.on('disconnect', () => {
      console.log('Disconnected from server');
      useSystemStore.getState().setConnected(false);
      useShotStore.getState().finishShotProcessing();
      // Without the server there is no telling whether the radar is ready.
      useMeasuringStore.getState().goOffline();
    });

    this.socket.on('access', (data: { owner: boolean; site?: boolean }) => {
      useAccessStore.getState().hear(data.owner, data.site);
    });

    this.socket.on('not_allowed', (data: { event: string }) => {
      useAccessStore.getState().refused();
      // It was marked as running when asked; nothing else will end it.
      if (data.event === 'upload_cloud') useSystemStore.getState().setCloudUploadStatus('idle', '');
    });

    this.socket.on('measuring_status', (data: MeasuringStatusMessage) => {
      useMeasuringStore.getState().ingest(data);
    });

    this.socket.on('shot_processing', (data: { state: 'capturing' | 'calculating' | 'failed' }) => {
      const shotStore = useShotStore.getState();
      if (data.state === 'failed') {
        shotStore.finishShotProcessing();
      } else {
        shotStore.startShotProcessing(data.state);
      }
    });

    this.socket.on('shot', (data: ShotMessage) => {
      handleShotMessage(data);
    });

    this.socket.on('shot_update', (data: ShotUpdateMessage) => {
      handleShotUpdate(data);
    });

    // Swing-speed mode also emits a normal `shot` event, handled above, so the
    // rep is already recorded. This listener is registered without a payload to
    // document that `swing_speed` is deliberately ignored here rather than
    // forgotten -- handling it too would double-count the rep.
    this.socket.on('swing_speed', () => {});

    this.socket.on('sim_status', (data: SimStatus) => {
      useSystemStore.getState().setSimStatus(data);
    });

    this.socket.on('power_status', (data: PowerStatus) => {
      useSystemStore.getState().setPowerStatus(data);
    });

    this.socket.on('storage_status', (data: StorageStatus) => {
      useSystemStore.getState().setStorageStatus(data);
    });

    this.socket.on('sim_shot', (data: SimShotInfo) => {
      useSystemStore.getState().setLatestSimShot(data);
      useSimProblemStore.getState().sent(data.target, data.shot_number);
    });

    this.socket.on('sim_problem', (data: SimProblem) => {
      useSimProblemStore.getState().report(data);
    });

    this.socket.on('sim_send_failed', (data: { target: string; reason: string }) => {
      console.warn(`Sim send failed (${data.target}): ${data.reason}`);
    });

    this.socket.on('sim_shot_dropped', (data: { reason: string }) => {
      console.warn(`Sim shot dropped: ${data.reason}`);
    });

    this.socket.on('club_changed', (data: { club: string; from_sim?: boolean }) => {
      ingestSessionClub(data.club, data.from_sim);
    });

    this.socket.on('profiles', (data: ProfilesSnapshot) => {
      useProfileStore.getState().applySnapshot(data);
    });

    this.socket.on('session_state', (data: SessionState & { mock_mode?: boolean; debug_mode?: boolean }) => {
      console.log('Session state received:', data);
      // Need to get latest state of setShots
      useShotStore.getState().setShots(data.shots);
      useMeasuringStore.getState().sessionRead();

      const systemStore = useSystemStore.getState();
      if (data.mock_mode !== undefined) {
        systemStore.setMockMode(data.mock_mode);
      }
      if (data.debug_mode !== undefined) {
        systemStore.setDebugMode(data.debug_mode);
      }
      ingestSessionClub(data.club, data.club_from_sim);
    });

    this.socket.on('debug_toggled', (data: { enabled: boolean }) => {
      useSystemStore.getState().setDebugMode(data.enabled);
      if (!data.enabled) {
        useDebugStore.getState().clearDebugData();
      }
    });

    this.socket.on('debug_shot', (data: DebugShotLog) => {
      useDebugStore.getState().addDebugShotLog(data);
    });

    this.socket.on('debug_reading', (data: DebugReading) => {
      useDebugStore.getState().addDebugReading(data);
    });

    this.socket.on('radar_config', (data: RadarConfig) => {
      useDebugStore.getState().setRadarConfig(data);
    });

    this.socket.on('rig_setup', (data: RigSetupSnapshot) => {
      useRigSetupStore.getState().setSnapshot(data);
    });

    this.socket.on('camera_capture_settings', (data: CameraCaptureSettings) => {
      useCameraStore.getState().setCaptureSettings(data);
    });

    this.socket.on('camera_capture_settings_error', (data: { error: string }) => {
      useCameraStore.getState().setCaptureSettingsError(data.error);
    });

    this.socket.on('session_cleared', (data?: { profile_id?: string; shots?: Shot[] }) => {
      const remaining = remainingShotsAfterClear(useShotStore.getState().shots, data);
      if (remaining.length === 0) {
        useShotStore.getState().clearShots();
      } else {
        useShotStore.getState().setShots(remaining);
      }
      this.sessionClearedListeners.forEach((listener) => listener());
    });

    this.socket.on('delete_shot_error', () => useSystemStore.getState().setDeletionFailed(true));

    this.socket.on('shot_deleted', (data?: { timestamp?: string; remembered?: boolean }) => {
      useSystemStore.getState().setDeletionFailed(false);
      useSystemStore.getState().setDeletionNotSaved(data?.remembered === false);
      this.shotDeletedListeners.forEach((listener) => listener(data?.timestamp));
    });

    this.socket.on('trigger_diagnostic', (data: TriggerDiagnostic) => {
      const debugStore = useDebugStore.getState();
      debugStore.addTriggerDiagnostic(data);
      debugStore.updateTriggerStatusStats(data.accepted);
    });

    this.socket.on('trigger_diagnostic_update', (data: TriggerDiagnosticUpdate) => {
      useDebugStore.getState().updateTriggerDiagnostic(data);
    });

    this.socket.on('trigger_status', (data: TriggerStatus) => {
      useDebugStore.getState().setTriggerStatus(data);
    });

    this.socket.on(
      'cloud_upload_status',
      (data: { state: 'idle' | 'running' | 'complete' | 'error'; message: string }) => {
        useSystemStore.getState().setCloudUploadStatus(data.state, data.message);
      }
    );
  }

  /**
   * Ask the monitor to do something; false when it was not sent. socket.io
   * would hold a tap made on an unconnected phone and carry it out whenever the
   * phone is back, which may be in the middle of somebody's round. The
   * monitor's own screen only loses its server for a restart, so there it waits.
   */
  private send(event: string, payload?: object): boolean {
    if (!this.socket || (!this.socket.connected && !isMonitorsOwnScreen())) return false;
    if (payload === undefined) this.socket.emit(event);
    else this.socket.emit(event, payload);
    return true;
  }

  // Emitters
  onSessionCleared(listener: () => void) {
    this.sessionClearedListeners.add(listener);
    return () => {
      this.sessionClearedListeners.delete(listener);
    };
  }

  /** Runs once the stored shots say the shot was deleted. */
  onShotDeleted(listener: (timestamp?: string) => void) {
    this.shotDeletedListeners.add(listener);
    return () => {
      this.shotDeletedListeners.delete(listener);
    };
  }

  clearSession(profileId: string) {
    this.send('clear_session', { profile_id: profileId });
  }

  setActiveProfile(profileId: string) {
    this.send('set_active_profile', { profile_id: profileId });
  }

  addProfile(name: string) {
    this.send('add_profile', { name });
  }

  renameProfile(profileId: string, name: string) {
    this.send('rename_profile', { profile_id: profileId, name });
  }

  setProfileBag(profileId: string, clubs: string[]) {
    this.send('set_profile_bag', { profile_id: profileId, clubs });
  }

  removeProfile(profileId: string) {
    this.send('remove_profile', { profile_id: profileId });
  }

  uploadCloud() {
    if (this.send('upload_cloud')) useSystemStore.getState().setCloudUploadStatus('running', 'Uploading...');
  }

  setClub(club: string): boolean {
    return this.send('set_club', { club });
  }

  setTrainingImplement(implement: string): boolean {
    return this.send('set_training_implement', { implement });
  }

  simulateShot() {
    this.send('simulate_shot');
  }

  deleteShot(timestamp: string): boolean {
    return this.send('delete_shot', { timestamp });
  }

  toggleDebug() {
    this.send('toggle_debug');
  }

  reinitializeRadar(): Promise<{ ok: boolean; message: string }> {
    return new Promise((resolve) => {
      if (!this.socket?.connected) {
        resolve({ ok: false, message: 'Not connected to OpenFlight server' });
        return;
      }
      this.socket
        .timeout(15000)
        .emit('reinitialize_radar', (error: Error | null, response: { ok: boolean; message: string } | undefined) => {
          if (error || !response) {
            resolve({ ok: false, message: 'Recovery timed out or server disconnected' });
            return;
          }
          resolve(response);
        });
    });
  }

  setRadarConfig(config: Partial<RadarConfig>) {
    this.send('set_radar_config', config);
  }

  setCameraCaptureSettings(settings: Partial<CameraCaptureSettings>) {
    this.send('set_camera_capture_settings', settings);
  }
}

export const socketService = new SocketService();
