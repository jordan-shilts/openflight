import { create } from 'zustand';
import { SHOT_STAT_IDS } from './shotReadout';

/** A second tap this soon is a bounce; it would swap the numbers straight back. */
export const SWAP_PAUSE_MS = 400;

/** The big spot first, then the row. Kept here because every shot draws the screen anew. */
export const useStatOrder = create<{ order: readonly string[] }>(() => ({ order: SHOT_STAT_IDS }));

/** Puts a metric in the big spot. The one that was there takes its place; nothing else moves. */
export function withHero(order: readonly string[], heroId: string): readonly string[] {
  return order.includes(heroId)
    ? order.map((id, index) => (index === 0 ? heroId : id === heroId ? order[0] : id))
    : order;
}
