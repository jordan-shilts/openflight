/** What the Live body shows: the Picture with its big number, the metric table or the flight charts. */
export type LiveView = 'shot' | 'metrics' | 'flight';

/** In the order of the switch. */
export const LIVE_VIEWS: readonly LiveView[] = ['shot', 'metrics', 'flight'];

/** The view after this one; three steps come back to the start. */
export function nextLiveView(view: LiveView): LiveView {
  return LIVE_VIEWS[(LIVE_VIEWS.indexOf(view) + 1) % LIVE_VIEWS.length];
}
