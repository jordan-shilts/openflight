import type { MessageKey } from '../../i18n';
import type { SimStatus } from '../../types/socket';

export type LinkTone = 'ok' | 'waiting' | 'off';

/** The connection in one or two plain words. A game that is not running is no fault. */
export function simLink({ state, away }: SimStatus): { tone: LinkTone; words: MessageKey } {
  if (state === 'connected') return { tone: 'ok', words: 'settings.connected' };
  if (away || state === 'disabled') return { tone: 'off', words: 'settings.notRunning' };
  if (state === 'connecting' || state === 'reconnecting') return { tone: 'waiting', words: 'settings.connecting' };
  return { tone: 'waiting', words: 'settings.notConnected' };
}
