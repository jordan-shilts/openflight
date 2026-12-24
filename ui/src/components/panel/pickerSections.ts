import { CLUBS_BY_TYPE, getClubLabel, inBagOrder } from '../../data/clubs';
import { getTrainingImplementsByGroup } from '../../data/trainingImplements';

export interface PickerOption {
  id: string;
  label: string;
}

export interface PickerSection {
  name: string;
  options: ReadonlyArray<PickerOption>;
}

/**
 * The clubs to pick from: the player's own bag on one page, longest first, or
 * without one every club by type, in the order `clubs.ts` declares them. A club
 * in play that is not in the bag, picked in the game, stays in sight.
 */
export function clubSections(bag: string[] | null = null, inPlay?: string): PickerSection[] {
  if (bag) {
    const ids = inBagOrder(new Set(inPlay ? [...bag, inPlay] : bag));
    return [{ name: 'Bag', options: ids.map((id) => ({ id, label: getClubLabel(id) })) }];
  }
  return Object.entries(CLUBS_BY_TYPE).map(([name, clubs]) => ({ name, options: clubs }));
}

/** Training-implement sections, used in place of clubs during swing-speed mode. */
export function trainingImplementSections(): PickerSection[] {
  return Object.entries(getTrainingImplementsByGroup()).map(([name, items]) => ({
    name,
    options: items.map((item) => ({ id: item.id, label: item.label })),
  }));
}

/** Open on the family that already contains the selection (driver → Woods). */
export function initialPickerSection(sections: ReadonlyArray<PickerSection>, selectedId: string): string {
  const match = sections.find((section) => section.options.some((option) => option.id === selectedId));
  return match?.name ?? sections[0]?.name ?? '';
}

/**
 * The tab to show: the one the user tapped, else the selection's family.
 *
 * Following the selection (rather than fixing the tab when the picker opens)
 * matters at launch: the picker is on screen before the server says which club
 * was saved, and it should land on that club's tab when the answer arrives.
 */
export function resolvePickerSection(
  sections: ReadonlyArray<PickerSection>,
  selectedId: string,
  tappedSection: string | null
): string {
  if (tappedSection !== null && sections.some((section) => section.name === tappedSection)) {
    return tappedSection;
  }
  return initialPickerSection(sections, selectedId);
}

export const PICKER_COLUMNS = 4;

/** Rows needed to show the densest tab at `PICKER_COLUMNS` across, so tile size stays stable. */
export function pickerGridRows(sections: ReadonlyArray<PickerSection>, columns = PICKER_COLUMNS): number {
  let maxRows = 1;
  for (const section of sections) {
    const rows = Math.ceil(section.options.length / columns);
    if (rows > maxRows) {
      maxRows = rows;
    }
  }
  return maxRows;
}
