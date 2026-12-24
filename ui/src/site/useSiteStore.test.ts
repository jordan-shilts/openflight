import { beforeEach, describe, expect, it, vi } from 'vitest';
import { keyIn, type SiteShots } from './siteData';

const SHOTS: SiteShots = {
  shots: [],
  profiles: [{ id: 'p1', name: 'Morgan', created_at: '', settings: {} }],
  active_profile_id: 'p1',
  practice: {},
  updated_at: '2026-12-24T10:00:00.000Z',
};

/** What the website answers next, by "METHOD path". */
let answers: Record<string, () => Response | Promise<Response>>;
let asked: string[];
let kept: Map<string, Response>;
let stored: Map<string, string>;

const cache = {
  put: async (key: string, response: Response) => void kept.set(key, response),
  match: async (key: string) => kept.get(key)?.clone(),
};

/** A page just opened: the store starts over, what the device keeps does not. */
async function openPage() {
  vi.resetModules();
  return (await import('./useSiteStore')).useSiteStore;
}

const noSignal = () => {
  throw new TypeError('Failed to fetch');
};

beforeEach(() => {
  asked = [];
  kept = new Map();
  stored = new Map();
  answers = {
    'GET /api/history': () => Response.json(SHOTS),
    'POST /api/session': () => Response.json({}),
    'DELETE /api/session': () => Response.json({}),
  };
  vi.stubGlobal('fetch', async (path: string, init: RequestInit = {}) => {
    const call = `${init.method ?? 'GET'} ${path}`;
    asked.push(call);
    return answers[call]();
  });
  vi.stubGlobal('caches', { open: async () => cache, delete: async () => kept.clear() });
  vi.stubGlobal('window', {
    localStorage: {
      getItem: (name: string) => stored.get(name) ?? null,
      setItem: (name: string, value: string) => stored.set(name, value),
      removeItem: (name: string) => stored.delete(name),
    },
  });
});

describe('opening the shots website', () => {
  it('shows the shots and keeps them for later', async () => {
    const store = await openPage();
    await store.getState().start(null);

    expect(store.getState()).toMatchObject({ phase: 'open', data: SHOTS, offline: false });
    expect(kept.size).toBe(1);
  });

  it('shows the kept shots when there is no signal, and says so', async () => {
    await (await openPage()).getState().start(null);
    answers['GET /api/history'] = noSignal;
    const store = await openPage();
    await store.getState().start(null);

    expect(store.getState()).toMatchObject({ phase: 'open', data: SHOTS, offline: true });

    answers['GET /api/history'] = () => Response.json(SHOTS);
    await store.getState().refresh();
    expect(store.getState().offline).toBe(false);
  });

  it.each([
    ['an error', () => new Response('', { status: 500 })],
    ['a website not set up', () => new Response('', { status: 503 })],
    ['a page that is not the shots', () => new Response('<html>')],
  ])('keeps what it had after %s', async (_what, answer) => {
    await (await openPage()).getState().start(null);
    answers['GET /api/history'] = answer;
    const store = await openPage();
    await store.getState().start(null);

    expect(store.getState()).toMatchObject({ phase: 'open', data: SHOTS, offline: true });
  });

  it('does not call a missing signal signed out', async () => {
    answers['GET /api/history'] = noSignal;
    const store = await openPage();
    await store.getState().start(null);

    expect(store.getState().phase).toBe('unreachable');
  });

  it('opens empty before the monitor has sent anything', async () => {
    answers['GET /api/history'] = () => new Response('', { status: 404 });
    const store = await openPage();
    await store.getState().start(null);

    expect(store.getState()).toMatchObject({ phase: 'open', data: { shots: [], updated_at: null } });
  });

  it('deletes the kept shots once the website says signed out', async () => {
    await (await openPage()).getState().start(null);
    answers['GET /api/history'] = () => new Response('', { status: 401 });
    const store = await openPage();
    await store.getState().start(null);

    expect(store.getState()).toMatchObject({ phase: 'signed-out', data: null });
    expect(kept.size).toBe(0);
  });
});

describe('the key', () => {
  it('is found in what was pasted', () => {
    expect(keyIn('  abc-DEF_1\n')).toBe('abc-DEF_1');
    expect(keyIn('https://shots.example/#key=abc-DEF_1')).toBe('abc-DEF_1');
  });

  it('says a link with a wrong key is wrong, unless this device is signed in anyway', async () => {
    answers['POST /api/session'] = () => new Response('', { status: 401 });
    const signedIn = await openPage();
    await signedIn.getState().start('old');
    expect(signedIn.getState()).toMatchObject({ phase: 'open', keyProblem: null });

    answers['GET /api/history'] = () => new Response('', { status: 401 });
    const store = await openPage();
    await store.getState().start('old');
    expect(store.getState()).toMatchObject({ phase: 'signed-out', keyProblem: 'wrong' });
  });
});

describe('signing out', () => {
  it('ends the session and deletes the kept shots', async () => {
    const store = await openPage();
    await store.getState().start(null);
    await store.getState().signOut();

    expect(store.getState()).toMatchObject({ phase: 'signed-out', data: null });
    expect(kept.size).toBe(0);
    expect(asked).toContain('DELETE /api/session');
  });

  it('holds after the page is opened again, though the website never heard of it', async () => {
    const before = await openPage();
    await before.getState().start(null);
    answers['DELETE /api/session'] = noSignal;
    await before.getState().signOut();

    asked = [];
    const store = await openPage();
    await store.getState().start(null);
    expect(store.getState().phase).toBe('signed-out');
    expect(asked).toEqual(['DELETE /api/session']);

    await store.getState().signIn('the key');
    expect(store.getState().phase).toBe('open');
    asked = [];
    await (await openPage()).getState().start(null);
    expect(asked).toEqual(['GET /api/history']);
  });

  it('drops shots that were still on their way', async () => {
    const store = await openPage();
    await store.getState().start(null);
    let arrive: (response: Response) => void = () => undefined;
    answers['GET /api/history'] = () => new Promise<Response>((resolve) => (arrive = resolve));
    const reading = store.getState().refresh();
    await store.getState().signOut();
    arrive(Response.json(SHOTS));
    await reading;

    expect(store.getState()).toMatchObject({ phase: 'signed-out', data: null });
    expect(kept.size).toBe(0);
  });
});
