import { renderToString } from 'react-dom/server';
import { beforeEach, describe, expect, it } from 'vitest';
import { useProfileStore } from '../../stores/useProfileStore';
import type { SimPlayerHint } from '../../types/profile';
import { SimPlayerBannerView } from './SimPlayerBanner';

const hint = (name: string, reason: SimPlayerHint['reason']): SimPlayerHint => ({
  target: 'gspro',
  name,
  followed: false,
  reason,
});

const render = (h: SimPlayerHint | null, onAdd?: (name: string) => void) =>
  renderToString(<SimPlayerBannerView hint={h} profileName="Morgan" onAdd={onAdd} />).replace(/<!-- -->/g, '');

describe('SimPlayerBannerView', () => {
  it('shows nothing while the game names a player the monitor follows', () => {
    expect(render(null)).toBe('');
  });

  it("says GSPro's range is saved under the real player", () => {
    const html = render(hint('Practice', 'stand_in'), () => {});
    expect(html).toContain('GSPro says Practice. Shots are saved as Morgan.');
    expect(html).not.toContain('<button');
  });

  it('names an empty player name', () => {
    expect(render(hint('', 'stand_in'))).toContain('GSPro says no player name.');
  });

  it('offers to add a real name nobody has, but never adds it by itself', () => {
    const html = render(hint('Riley', 'unknown'), () => {});
    expect(html).toContain('GSPro player Riley is not a profile here. Shots are saved as Morgan.');
    expect(html).toContain('Add Riley');
  });

  it('says nothing once the shots already go to that player', () => {
    const html = renderToString(<SimPlayerBannerView hint={hint('riley', 'unknown')} profileName="Riley" />);
    expect(html).toBe('');
  });
});

describe('useProfileStore sim player hint', () => {
  beforeEach(() => {
    useProfileStore.setState({ profiles: [], activeProfileId: '', loaded: false, simPlayerHint: null });
  });

  it('keeps the hint from the snapshot and clears it when the next one has none', () => {
    const profiles = [{ id: 'a', name: 'Morgan', created_at: '2026-12-23T00:00:00Z', settings: {} }];
    useProfileStore.getState().applySnapshot({
      profiles,
      active_profile_id: 'a',
      sim_player: hint('Practice', 'stand_in'),
    });
    expect(useProfileStore.getState().simPlayerHint?.name).toBe('Practice');

    useProfileStore.getState().applySnapshot({ profiles, active_profile_id: 'a' });
    expect(useProfileStore.getState().simPlayerHint).toBeNull();
  });
});
