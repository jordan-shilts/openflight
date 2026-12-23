/** What the Live body shows: the big-number Shot screen, the metric table or the flight charts. */
export type LiveView = 'shot' | 'metrics' | 'flight';

const NEXT_VIEW: Record<LiveView, LiveView> = { shot: 'metrics', metrics: 'flight', flight: 'shot' };

/** The view the header button opens next; three taps come back to the start. */
export function nextLiveView(view: LiveView): LiveView {
  return NEXT_VIEW[view];
}
