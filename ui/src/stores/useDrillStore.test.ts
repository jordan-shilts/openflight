import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Shot } from '../types/shot';
import { useDrillStore, type Drill } from './useDrillStore';
import { useShotStore } from './useShotStore';

const shot = (timestamp: string, profile_id = 'morgan') => ({ timestamp, profile_id }) as Shot;

function start(onShot: Drill['onShot']) {
  useDrillStore.getState().setDrill({
    kind: 'test',
    profileId: 'morgan',
    describe: () => ({ caption: '', headline: '', action: '' }),
    onShot,
    onAction: () => {},
  });
}

afterEach(() => {
  useDrillStore.getState().setDrill(null);
  useShotStore.getState().clearShots();
});

describe('a running drill', () => {
  it('hears each new shot of its player once', () => {
    const onShot = vi.fn();
    start(onShot);
    const { addShot, updateShot, setShots } = useShotStore.getState();

    addShot(shot('a'));
    updateShot(shot('a'));
    addShot(shot('b', 'taylor'));
    setShots([shot('a'), shot('c')]);
    addShot(shot('d'));

    expect(onShot.mock.calls.map(([heard]) => heard.timestamp)).toEqual(['a', 'd']);
  });

  it('hears nothing after it stops', () => {
    const onShot = vi.fn();
    start(onShot);
    useDrillStore.getState().setDrill(null);
    useShotStore.getState().addShot(shot('a'));
    expect(onShot).not.toHaveBeenCalled();
  });
});
