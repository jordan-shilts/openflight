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

/** Null when no recorder reported since the page loaded: then the screen speaks for itself. */
export function recorderStatus(state: MeasuringState, recorderSeen: boolean): RecorderStatus | null {
  return recorderSeen ? STATUS[state] : null;
}
