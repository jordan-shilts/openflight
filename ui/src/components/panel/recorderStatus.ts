import type { MessageKey } from '../../i18n';
import type { MeasuringState } from '../../stores/useMeasuringStore';

export interface RecorderStatus {
  /** The state in a word, big enough for the empty screen. */
  word: MessageKey;
  /** It cannot take a swing at all. */
  fault: boolean;
}

const STATUS: Record<MeasuringState, RecorderStatus> = {
  ready: { word: 'live.ready', fault: false },
  measuring: { word: 'measuring.busy', fault: false },
  no_radar: { word: 'measuring.notMeasuring', fault: true },
  offline: { word: 'measuring.notMeasuring', fault: true },
};

/** Ready, but the speed radar has not re-armed: a swing now gets no club speed. */
const SPEED_RADAR_ARMING: RecorderStatus = { word: 'measuring.speedRadarNotReady', fault: false };

/** Null when no recorder reported since the page loaded: then `unheardWord` is on the empty screen. */
export function recorderStatus(
  state: MeasuringState,
  recorderSeen: boolean,
  speedRadarArming = false
): RecorderStatus | null {
  if (!recorderSeen) return null;
  return state === 'ready' && speedRadarArming ? SPEED_RADAR_ARMING : STATUS[state];
}

/**
 * The empty screen's words while no recorder has reported. Ready only when it is
 * known: the page has reached the monitor, and the monitor measures the swings
 * itself. A mock-mode monitor leaves that to a recorder, which may not be ready.
 */
export function unheardWord(connected: boolean, mockMode: boolean): MessageKey {
  if (!connected) return 'settings.connecting';
  return mockMode ? 'measuring.firstSwing' : 'live.ready';
}
