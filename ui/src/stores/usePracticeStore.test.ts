import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { readUnsaved, usePracticeStore } from './usePracticeStore';

/** A server that can go away and come back. */
function server() {
  const saved: Array<{ id: string; kind: string; data: unknown }> = [];
  const state = { up: true, refuse: false, saved };
  vi.stubGlobal('fetch', async (_url: string, init?: RequestInit) => {
    if (!state.up) throw new TypeError('Failed to fetch');
    if (init?.method !== 'POST') {
      return new Response(JSON.stringify({ records: saved.map((r) => ({ ...r, profile_id: 'morgan' })) }));
    }
    if (state.refuse) return new Response('{}', { status: 400 });
    const record = JSON.parse(String(init.body));
    if (!saved.some((known) => known.id === record.id)) saved.push(record);
    return new Response('{}', { status: 201 });
  });
  return state;
}

beforeEach(() => usePracticeStore.setState({ profileId: '', records: [], unsaved: [], refused: [] }));
afterEach(() => vi.unstubAllGlobals());

describe('practice results', () => {
  it('counts at once and reaches the server', async () => {
    const { saved } = server();
    await usePracticeStore.getState().load('morgan');
    const adding = usePracticeStore.getState().add('morgan', 'wedge_ball', { carry_yards: 40 });
    expect(usePracticeStore.getState().records).toHaveLength(1);
    await adding;
    expect(saved).toHaveLength(1);
    expect(usePracticeStore.getState().unsaved).toEqual([]);
  });

  it('says when the saved records could not be read, until they can', async () => {
    const remote = server();
    remote.up = false;
    await usePracticeStore.getState().load('morgan');
    expect(usePracticeStore.getState().loadFailed).toBe(true);
    remote.up = true;
    await usePracticeStore.getState().load('morgan');
    expect(usePracticeStore.getState().loadFailed).toBe(false);
  });

  it('keeps what it could not save, and sends it once the server is back', async () => {
    const remote = server();
    const { load, add } = usePracticeStore.getState();
    await load('morgan');
    remote.up = false;
    await add('morgan', 'wedge_ball', { carry_yards: 40 });
    await add('morgan', 'wedge_ball', { carry_yards: 42 });
    expect(usePracticeStore.getState().unsaved).toHaveLength(2);

    remote.up = true;
    await load('morgan');
    expect(remote.saved).toHaveLength(2);
    expect(usePracticeStore.getState().records).toHaveLength(2);
    expect(usePracticeStore.getState().unsaved).toEqual([]);
  });

  it('sends two quick balls once each', async () => {
    const { saved } = server();
    const { load, add } = usePracticeStore.getState();
    await load('morgan');
    await Promise.all([add('morgan', 'wedge_ball', { n: 1 }), add('morgan', 'wedge_ball', { n: 2 })]);
    expect(saved).toHaveLength(2);
  });

  it('does not let one refused record block the rest', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const remote = server();
    const { load, add } = usePracticeStore.getState();
    await load('morgan');
    remote.refuse = true;
    await add('morgan', 'wedge_ball', { n: 1 });
    remote.refuse = false;
    await add('morgan', 'wedge_ball', { n: 2 });
    expect(remote.saved).toHaveLength(1);
    // Kept, so the screen can say that it is not saved.
    expect(usePracticeStore.getState().refused.map((record) => record.data)).toEqual([{ n: 1 }]);
  });

  it('keeps the good records of a damaged waiting list', () => {
    const good = { id: 'a', profile_id: 'morgan', kind: 'wedge_ball', data: { carry_yards: 40 } };
    const stored = JSON.stringify([null, 'x', { id: 'b' }, { ...good, data: null }, good]);
    vi.stubGlobal('window', { localStorage: { getItem: () => stored } });
    expect(readUnsaved()).toEqual([good]);
  });

  it('shows only the new player’s records after a switch', async () => {
    server();
    const { load, add } = usePracticeStore.getState();
    await load('morgan');
    await add('morgan', 'wedge_ball', { n: 1 });
    const switching = load('taylor');
    expect(usePracticeStore.getState().records).toEqual([]);
    await switching;
  });
});
