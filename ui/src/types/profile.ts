import { ALL_CLUBS, inBagOrder } from '../data/clubs';

/** One named context shots are attributed to: a person or a place. */
export interface Profile {
  id: string;
  name: string;
  created_at: string;
  /** Open bag the server round-trips untouched; later features claim keys here. */
  settings: Record<string, unknown>;
}

/** The clubs this player carries, longest first, or null when they never said. */
export function bagOf(profile: Pick<Profile, 'settings'> | null | undefined): string[] | null {
  const bag = profile?.settings.bag;
  const clubs = Array.isArray(bag) ? ALL_CLUBS.filter(({ id }) => bag.includes(id)).map(({ id }) => id) : [];
  return clubs.length > 0 ? inBagOrder(clubs) : null;
}

/**
 * A player name the simulator gave that the monitor did not follow: a stand-in
 * such as GSPro's range "Practice" or an empty name, or a name no profile has.
 * Shots stay with the active profile. A simulator never adds a profile.
 */
export interface SimPlayerHint {
  target: string;
  name: string;
  followed: false;
  reason: 'stand_in' | 'unknown';
}

/** The server's authoritative roster + selection, sent as one event. */
export interface ProfilesSnapshot {
  profiles: Profile[];
  active_profile_id: string;
  /** Only on the kiosk's socket; null or missing while the game's player is followed. */
  sim_player?: SimPlayerHint | null;
}

/** Mirrors MAX_PROFILES in src/openflight/profiles.py; the server ignores adds past it. */
export const MAX_PROFILES = 12;
