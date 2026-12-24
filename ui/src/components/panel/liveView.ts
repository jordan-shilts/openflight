/** What the Live body shows: the Picture with its big number and flight, or the metric table. */
export type LiveView = 'shot' | 'metrics';

/** In the order of the switch. */
export const LIVE_VIEWS: readonly LiveView[] = ['shot', 'metrics'];

/** The view after this one; it comes back to the first. */
export function nextLiveView(view: LiveView): LiveView {
  return LIVE_VIEWS[(LIVE_VIEWS.indexOf(view) + 1) % LIVE_VIEWS.length];
}
