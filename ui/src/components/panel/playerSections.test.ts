import { describe, expect, it } from 'vitest';
import { MAX_PROFILES, type Profile } from '../../types/profile';
import type { Shot } from '../../types/shot';
import { ADD_PLAYER, playerSections } from './playerSections';

const profile = (id: string, name: string): Profile => ({ id, name, created_at: '', settings: {} });
const shot = (profileId: string) => ({ profile_id: profileId }) as Shot;

describe('playerSections', () => {
  it('has every player with their balls, then a way to add one', () => {
    const [{ options }] = playerSections(
      [profile('m', 'Morgan'), profile('t', 'Taylor')],
      [shot('m'), shot('m')],
      'Add profile'
    );

    expect(options).toEqual([
      { id: 'm', label: 'Morgan (2)' },
      { id: 't', label: 'Taylor (0)' },
      { id: ADD_PLAYER, label: '+ Add profile' },
    ]);
  });

  it('stops offering to add one at the most the monitor keeps', () => {
    const full = Array.from({ length: MAX_PROFILES }, (_, index) => profile(`p${index}`, `P${index}`));

    expect(playerSections(full, [], 'Add profile')[0].options).toHaveLength(MAX_PROFILES);
  });
});
