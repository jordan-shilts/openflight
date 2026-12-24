import { afterEach, describe, expect, it, vi } from 'vitest';

async function storeAt(hostname: string) {
  vi.resetModules();
  vi.stubGlobal('window', { location: { hostname } });
  return (await import('./useAccessStore')).useAccessStore;
}

afterEach(() => vi.unstubAllGlobals());

describe('useAccessStore', () => {
  it('is the owner on the monitor itself and a friend on a phone, until told', async () => {
    expect((await storeAt('localhost')).getState().owner).toBe(true);
    expect((await storeAt('192.168.1.23')).getState().owner).toBe(false);
  });

  it('believes the server', async () => {
    const store = await storeAt('192.168.1.23');
    store.getState().hear(true, true);
    expect(store.getState()).toMatchObject({ owner: true, site: true });

    store.getState().refused();
    expect(store.getState()).toMatchObject({ owner: false, site: false, notice: 'refused' });
  });
});
