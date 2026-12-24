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

/** Null when no recorder reported since the page loaded: then the screen speaks for itself. */
export function recorderStatus(
  state: MeasuringState,
  recorderSeen: boolean,
  speedRadarArming = false
): RecorderStatus | null {
  if (!recorderSeen) return null;
  return state === 'ready' && speedRadarArming ? SPEED_RADAR_ARMING : STATUS[state];
}
