import type { PracticeRecord } from '../services/practiceRecords';
import type { HistoryRow } from '../services/shotHistory';
import type { Profile } from '../types/profile';

/** What the monitor last sent: its own finished history, so the numbers match its screens. */
export interface SiteShots {
  shots: HistoryRow[];
  profiles: Profile[];
  active_profile_id: string;
  /** Per player id; the Bag leaves out the chips named here, as on the monitor. */
  practice: Record<string, PracticeRecord[]>;
  /** When the monitor sent it, by the website's clock; null before the first time. */
  updated_at: string | null;
}

export type Reading = SiteShots | 'signed-out' | 'unreachable';

/** A weak signal can leave a request hanging; the kept copy is better than waiting on. */
const GIVE_UP_MS = 10_000;
const inTime = () => AbortSignal.timeout(GIVE_UP_MS);

const NO_SHOTS: SiteShots = { shots: [], profiles: [], active_profile_id: '', practice: {}, updated_at: null };

function asShots(body: unknown): SiteShots | null {
  const given = (body ?? {}) as Partial<SiteShots>;
  return Array.isArray(given.shots) && Array.isArray(given.profiles) ? { ...NO_SHOTS, ...given } : null;
}

/** The shots, or why there are none. Never throws. */
export async function readShots(fetcher: typeof fetch = fetch): Promise<Reading> {
  try {
    const response = await fetcher('/api/history', { cache: 'no-store', signal: inTime() });
    if (response.status === 401) return 'signed-out';
    if (response.status === 404) return NO_SHOTS;
    return (response.ok && asShots(await response.json())) || 'unreachable';
  } catch {
    return 'unreachable';
  }
}

/** What signs a device in: the long key, or a single-use code from the monitor. */
export type Pass = { key: string } | { code: string };

/** Signed in, with a code for this browser's home-screen icon; or why not. */
export type SignedIn = { iconCode: string | null } | 'wrong' | 'unreachable';

export async function sendPass(pass: Pass, fetcher: typeof fetch = fetch): Promise<SignedIn> {
  try {
    const response = await fetcher('/api/session', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(pass),
      signal: inTime(),
    });
    if (response.ok) {
      const { icon_code: iconCode } = (await response.json()) as { icon_code?: string };
      return { iconCode: iconCode ?? null };
    }
    return response.status === 401 ? 'wrong' : 'unreachable';
  } catch {
    return 'unreachable';
  }
}

/** Ends the cookie. False when the website could not be told. */
export async function endSession(fetcher: typeof fetch = fetch): Promise<boolean> {
  try {
    return (await fetcher('/api/session', { method: 'DELETE', signal: inTime() })).ok;
  } catch {
    return false;
  }
}

/** The key out of what was pasted: the key itself, or the whole sign-in link. */
export function keyIn(text: string): string {
  const trimmed = text.trim();
  return /#(?:.*&)?key=([^&\s]+)/.exec(trimmed)?.[1] ?? trimmed;
}

export const clearAddress = () =>
  window.history.replaceState(null, '', window.location.pathname + window.location.search);

/** Takes the key out of the address, so it is not left on screen, in a bookmark or on the home screen. */
export function takeKeyFromAddress(): string | null {
  const { hash } = window.location;
  if (!hash.includes('key=')) return null;
  clearAddress();
  return keyIn(hash);
}

const HOME_HOSTS = /^(10|192\.168|172\.(1[6-9]|2\d|3[01])|169\.254)\.[\d.]+$|(^|\.)(local|localhost)$/;

/** The monitor's page, if that is what it is: an address on a home network, never one out on the internet. */
export function homeAddress(text: string | null): string | null {
  try {
    const { protocol, hostname, origin } = new URL(text ?? '');
    return protocol === 'http:' && HOME_HOSTS.test(hostname) ? origin : null;
  } catch {
    return null;
  }
}

/** The monitor's code this page was opened with, and where the monitor is. */
export function codeInAddress(hash = window.location.hash): { code: string; home: string | null } | null {
  const given = new URLSearchParams(hash.replace(/^#/, ''));
  const code = given.get('phone');
  return code ? { code, home: homeAddress(given.get('home')) } : null;
}

const isIcon = () =>
  window.matchMedia('(display-mode: standalone)').matches ||
  (navigator as Navigator & { standalone?: boolean }).standalone === true;

/**
 * Leaves a fresh code in the address, for an icon made from this page: an iPhone
 * can keep the icon's cookies apart, and it opens the address it was made from.
 * The code works once and only for minutes. The icon itself needs none.
 */
export function keepIconCode(code: string | null, home: string | null): void {
  if (!code || isIcon()) return clearAddress();
  const hash = new URLSearchParams({ phone: code, ...(home ? { home } : {}) });
  window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}#${hash}`);
}

/** Kept apart from the app's own files, which the service worker replaces with each version. */
const KEPT = 'shots-kept';
const KEPT_AT = '/kept-shots.json';

/** Storage can be off or full; then the shots just need a signal. */
export async function keepShots(shots: SiteShots): Promise<void> {
  try {
    await (await caches.open(KEPT)).put(KEPT_AT, Response.json(shots));
  } catch {
    // Nothing kept.
  }
}

export async function readKeptShots(): Promise<SiteShots | null> {
  try {
    const found = await (await caches.open(KEPT)).match(KEPT_AT);
    return found ? asShots(await found.json()) : null;
  } catch {
    return null;
  }
}

export async function forgetKeptShots(): Promise<void> {
  try {
    await caches.delete(KEPT);
  } catch {
    // Nothing was kept.
  }
}
