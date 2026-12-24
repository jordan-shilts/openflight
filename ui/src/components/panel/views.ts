export type PanelView =
  | 'live'
  | 'practice'
  | 'bag'
  | 'session'
  | 'more'
  | 'shots'
  | 'stats'
  | 'club'
  | 'camera'
  | 'setup'
  | 'profiles'
  | 'debug'
  | 'settings'
  | 'trouble';

/** Footer tabs, in order: what a player uses between shots. */
export const MAIN_VIEWS = ['live', 'practice', 'bag', 'session', 'more'] as const satisfies readonly PanelView[];

/** The other screens, one tap further, on the More page. */
export const MORE_VIEWS = [
  'setup',
  'settings',
  'profiles',
  'shots',
  'stats',
  'club',
] as const satisfies readonly PanelView[];

/** For finding a problem, behind one card on the More page. */
export const TROUBLE_VIEWS = ['camera', 'debug'] as const satisfies readonly PanelView[];

export type MainView = (typeof MAIN_VIEWS)[number];

/** The tab a screen belongs to. */
export function tabFor(view: PanelView): MainView {
  return MAIN_VIEWS.find((tab) => tab === view) ?? 'more';
}
