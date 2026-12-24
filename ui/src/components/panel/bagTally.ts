import { BAG_CLUB_IDS } from '../../data/clubs';
import type { useI18n } from '../../i18n/useI18n';
import type { HistoryRow } from '../../services/shotHistory';
import { isPlayersRow } from './usualRange';
import type { LeftOutReason, Player, SortedShot } from './shotPool';

type Translate = ReturnType<typeof useI18n>['t'];

/** `noClub`: nobody said which club. `notInBag`: a club this player does not carry. */
export type BagReason = Exclude<LeftOutReason, 'simulated' | 'deleted'> | 'noClub' | 'notInBag';

/** In the order they are listed. */
export const BAG_REASONS: readonly BagReason[] = [
  'noCarry',
  'unsure',
  'estimated',
  'partSwing',
  'notInBag',
  'noClub',
  'putt',
];

export interface Tally {
  /** Every shot saved, whether it counts or not. Simulated ones were not hit, and deleted ones are gone. */
  hit: number;
  counted: number;
  leftOut: Partial<Record<BagReason, number>>;
}

export function tallyShots(shots: SortedShot[], bag: readonly string[] | null = null): Tally {
  const tally: Tally = { hit: 0, counted: 0, leftOut: {} };
  for (const { club, leftOut } of shots) {
    if (leftOut === 'simulated' || leftOut === 'deleted') continue;
    tally.hit += 1;
    const known = BAG_CLUB_IDS.includes(club);
    const reason =
      known && bag && !bag.includes(club)
        ? 'notInBag'
        : (leftOut ?? (known ? null : club === 'putter' ? 'putt' : 'noClub'));
    if (reason === null) tally.counted += 1;
    else tally.leftOut[reason] = (tally.leftOut[reason] ?? 0) + 1;
  }
  return tally;
}

/** Shots saved under each other player's name, most first. */
export function otherPlayers(player: Player, history: HistoryRow[]): Array<{ name: string; count: number }> {
  const counts = new Map<string, number>();
  for (const row of history) {
    if (row.deleted || row.source === 'simulated' || isPlayersRow(row, player.id, player.name)) continue;
    const name = row.profile_name ?? '';
    counts.set(name, (counts.get(name) ?? 0) + 1);
  }
  return [...counts].map(([name, count]) => ({ name, count })).sort((a, b) => b.count - a.count);
}

/** "3 launch not read, 1 unsure" */
export function leftOutText({ leftOut }: Tally, t: Translate): string {
  return BAG_REASONS.flatMap((reason) => {
    const count = leftOut[reason];
    return count ? [`${t(`bag.why.${reason}`)} (${count})`] : [];
  }).join(', ');
}
