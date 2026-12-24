import { useAccessStore } from '../stores/useAccessStore';
import { socketService } from './socketService';

/**
 * Relative, as /api/shutdown is: the cookie belongs to the address the page came
 * from. In development Vite passes it on.
 */
const MY_PHONE = '/api/my-phone';
const FRAGMENT = 'my-phone';

export interface PairingCode {
  code: string;
  expires_in_s: number;
  /** Phones paired so far. */
  count: number;
}

async function ask<T>(path: string, init?: RequestInit): Promise<T | null> {
  try {
    const response = await fetch(path, { cache: 'no-store', ...init });
    return response.ok ? ((await response.json()) as T) : null;
  } catch {
    return null;
  }
}

let asked: Promise<PairingCode | null> = Promise.resolve(null);

/**
 * The monitor's own screen only; null when the server gave none. Each code ends
 * the one before, so they are asked for one at a time: the last answer works.
 */
export function fetchPairingCode(): Promise<PairingCode | null> {
  asked = asked.then(() => ask<PairingCode>(`${MY_PHONE}/code`, { method: 'POST' }));
  return asked;
}
export const fetchPhoneCount = async () => (await ask<{ count: number }>(MY_PHONE))?.count ?? null;
export const forgetAllPhones = async () => (await ask(MY_PHONE, { method: 'DELETE' })) !== null;

/** The page's address with the code after the #, which a browser never sends over the network. */
export const pairingUrl = (pageUrl: string, code: string) => `${pageUrl.replace(/\/$/, '')}/#${FRAGMENT}=${code}`;

/** The code this page was opened with, if any. Leaves the address bar without it. */
export function takePairingCode(
  location: Pick<Location, 'hash' | 'pathname' | 'search'> = window.location,
  history: Pick<History, 'replaceState'> = window.history
): string | null {
  const code = new URLSearchParams(location.hash.replace(/^#/, '')).get(FRAGMENT);
  if (code === null) return null;
  history.replaceState(null, '', `${location.pathname}${location.search}`);
  return code;
}

/** Make this phone the owner's, then connect again: a connection keeps the cookies it started with. */
export async function claimMyPhone(code: string): Promise<void> {
  const claimed = await ask(MY_PHONE, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code }),
  });
  useAccessStore.getState().notify(claimed === null ? 'badCode' : 'paired');
  if (claimed !== null) socketService.reconnect();
}

/** Watches for a scanned code, also one opened while the page was already there. */
export function watchForPairing(): void {
  const look = () => {
    const code = takePairingCode();
    if (code !== null) void claimMyPhone(code);
  };
  look();
  window.addEventListener('hashchange', look);
}
