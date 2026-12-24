import { createElement } from 'react';
import { renderToString } from 'react-dom/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

// Server rendering reads a store's first state, so each case sets that.
const state = vi.hoisted(() => ({
  problems: [] as object[],
  state: 'ready',
  recorderSeen: true,
  aim: 'unset' as string | null,
}));
vi.mock('../../stores/useSimProblemStore', () => ({
  useSimProblemStore: (pick: (store: typeof state) => unknown) => pick(state),
}));
vi.mock('../../stores/useMeasuringStore', () => ({
  useMeasuringStore: (pick: (store: typeof state) => unknown) => pick(state),
}));
vi.mock('./AimBanner', () => ({ AimBanner: () => createElement('i', null, 'aim') }));
vi.mock('./useAimStatus', async (original) => ({
  ...(await original<typeof import('./useAimStatus')>()),
  useAimStatus: () => state.aim,
}));
vi.mock('./SimPlayerBanner', () => ({
  SimPlayerBanner: ({ profileName }: { profileName: string }) => createElement('i', null, `player ${profileName}`),
}));
vi.mock('./SimProblemBanner', () => ({ SimProblemBanner: () => createElement('i', null, 'game') }));

import { LiveAlert } from './LiveAlert';

const shown = (changes: Partial<typeof state> = {}) => {
  Object.assign(state, changes);
  return renderToString(<LiveAlert profileName="Morgan" onAddPlayer={() => {}} />).replace(/<[^>]+>/g, '');
};

describe('LiveAlert', () => {
  beforeEach(() => Object.assign(state, { problems: [], state: 'ready', recorderSeen: true, aim: 'unset' }));

  it('shows the aim while nothing is more urgent', () => {
    expect(shown()).toBe('aim');
    expect(shown({ state: 'offline', recorderSeen: false })).toBe('aim');
  });

  it('puts a shot the game missed before the aim, also during a fault', () => {
    expect(shown({ problems: [{}] })).toBe('game');
    expect(shown({ problems: [{}], state: 'no_radar' })).toBe('game');
  });

  it('says whose shots they are only when nothing else needs the line', () => {
    expect(shown({ aim: null })).toBe('player Morgan');
    expect(shown({ aim: 'level' })).toBe('player Morgan');
    expect(shown({ problems: [{}] })).toBe('game');
    expect(shown({ problems: [], state: 'no_radar' })).toBe('');
  });

  it('leaves the aim out while the monitor cannot measure', () => {
    expect(shown({ state: 'no_radar' })).toBe('');
    expect(shown({ state: 'offline' })).toBe('');
  });
});
