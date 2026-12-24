import { MAX_PROFILES, type Profile } from '../../types/profile';
import { countShotsByProfile, type Shot } from '../../types/shot';
import type { PickerSection } from './pickerSections';

/** The tile that adds a player instead of picking one. */
export const ADD_PLAYER = 'add-player';

/** Every player with the balls they have here, and a way to add one while there is room. */
export function playerSections(profiles: Profile[], shots: Shot[], addLabel: string): PickerSection[] {
  const counts = countShotsByProfile(shots);
  const options = profiles.map(({ id, name }) => ({ id, label: `${name} (${counts[id] ?? 0})` }));
  if (profiles.length < MAX_PROFILES) options.push({ id: ADD_PLAYER, label: `+ ${addLabel}` });
  return [{ name: 'players', options }];
}
