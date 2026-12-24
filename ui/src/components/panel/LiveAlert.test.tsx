import { createElement } from 'react';
import { renderToString } from 'react-dom/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

// Server rendering reads a store's first state, so each case sets that.
const state = vi.hoisted(() => ({
  problems: [] as object[],
  state: 'ready',
  recorderSeen: true,
  snapshot: { camera_aim: 'moved' } as object | null,
  latestShot: null,
  simPlayerHint: null as object | null,
}));
vi.mock('../../stores/useSimProblemStore', () => ({
  useSimProblemStore: (pick: (store: typeof state) => unknown) => pick(state),
}));
vi.mock('../../stores/useMeasuringStore', () => ({
  useMeasuringStore: (pick: (store: typeof state) => unknown) => pick(state),
}));
vi.mock('../../stores/useProfileStore', () => ({
  useProfileStore: (pick: (store: typeof state) => unknown) => pick(state),
}));
vi.mock('../../stores/useRigSetupStore', () => ({
  useRigSetupStore: (pick: (store: typeof state) => unknown) => pick(state),
}));
vi.mock('../../stores/useShotStore', () => ({
  useShotStore: (pick: (store: typeof state) => unknown) => pick(state),
}));
vi.mock('./AimBanner', () => ({ AimBannerView: () => createElement('i', null, 'aim') }));
vi.mock('./SimPlayerBanner', () => ({
  SimPlayerBanner: () => (state.simPlayerHint ? createElement('i', null, 'player') : null),
}));
vi.mock('./SimProblemBanner', () => ({ SimProblemBanner: () => createElement('i', null, 'game') }));

import { LiveAlert } from './LiveAlert';

const shown = (changes: Partial<typeof state> = {}) => {
  Object.assign(state, changes);
  return renderToString(<LiveAlert profileName="Morgan" onAddProfile={() => {}} />).replace(/<[^>]+>/g, '');
};

describe('LiveAlert', () => {
  beforeEach(() =>
    Object.assign(state, {
      problems: [],
      state: 'ready',
      recorderSeen: true,
      snapshot: { camera_aim: 'moved' },
      simPlayerHint: null,
    })
  );

  it('shows the aim while nothing is more urgent', () => {
    expect(shown()).toBe('aim');
    expect(shown({ state: 'offline', recorderSeen: false })).toBe('aim');
  });

  it('puts a shot the game missed before the aim, also during a fault', () => {
    expect(shown({ problems: [{}] })).toBe('game');
    expect(shown({ problems: [{}], state: 'no_radar' })).toBe('game');
  });

  it('leaves the aim out while the monitor cannot measure', () => {
    expect(shown({ state: 'no_radar' })).toBe('');
    expect(shown({ state: 'offline' })).toBe('');
  });

  it('names a player without a profile before the aim, and a stand-in name after it', () => {
    expect(shown({ simPlayerHint: { target: 'gspro', name: 'Taylor', reason: 'unknown' } })).toBe('player');
    expect(shown({ simPlayerHint: { target: 'gspro', name: 'Morgan', reason: 'unknown' } })).toBe('aim');
    const standIn = { target: 'gspro', name: 'Practice', reason: 'stand_in' };
    expect(shown({ simPlayerHint: standIn })).toBe('aim');
    expect(shown({ simPlayerHint: standIn, snapshot: null })).toBe('player');
  });
});
