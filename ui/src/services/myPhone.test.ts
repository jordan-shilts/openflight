import { afterEach, describe, expect, it, vi } from 'vitest';
import { useAccessStore } from '../stores/useAccessStore';
import { claimMyPhone, fetchPairingCode, forgetAllPhones, leaveFor, pairingUrl, takePairingCode } from './myPhone';
import { socketService } from './socketService';

const at = (hash: string) => ({ hash, pathname: '/', search: '' });

function answer(ok: boolean, body: unknown = {}) {
  const fetchMock = vi.fn(async () => ({ ok, json: async () => body }) as Response);
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  useAccessStore.setState({ owner: false, notice: null });
});

describe('the code in the address', () => {
  it('is taken from the address the QR code holds, which is left clean', () => {
    const url = pairingUrl('http://192.168.1.23:8080', 'ABCD2345');
    expect(url).toBe('http://192.168.1.23:8080/#my-phone=ABCD2345');
    const history = { replaceState: vi.fn() };

    expect(takePairingCode(at(new URL(url).hash), history)).toBe('ABCD2345');
    expect(history.replaceState).toHaveBeenCalledWith(null, '', '/');
  });

  it.each(['', '#', '#other=1'])('leaves an address without one alone: "%s"', (hash) => {
    const history = { replaceState: vi.fn() };
    expect(takePairingCode(at(hash), history)).toBeNull();
    expect(history.replaceState).not.toHaveBeenCalled();
  });
});

describe('claimMyPhone', () => {
  it('goes on to the website, signed in there too', async () => {
    vi.stubGlobal('window', { location: { origin: 'http://192.168.1.23:8080' } });
    const fetchMock = answer(true, { url: 'https://shots.example/#phone=abc' });
    vi.spyOn(socketService, 'reconnect').mockImplementation(() => {});
    const open = vi.spyOn(leaveFor, 'open').mockImplementation(() => {});

    await claimMyPhone('ABCD2345');

    expect(fetchMock.mock.calls.map(([path]: unknown[]) => path)).toEqual(['/api/my-phone', '/api/my-phone/site']);
    expect(open).toHaveBeenCalledExactlyOnceWith(
      'https://shots.example/#phone=abc&home=http%3A%2F%2F192.168.1.23%3A8080'
    );
    expect(useAccessStore.getState().notice).toBeNull();
  });

  it('stays with the monitor when there is no website, connects again and says so', async () => {
    const fetchMock = vi.fn(
      async (path: string) => ({ ok: path === '/api/my-phone', json: async () => ({ owner: true }) }) as Response
    );
    vi.stubGlobal('fetch', fetchMock);
    const reconnect = vi.spyOn(socketService, 'reconnect').mockImplementation(() => {});

    await claimMyPhone('ABCD2345');

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/my-phone');
    expect(init.body).toBe('{"code":"ABCD2345"}');
    expect(reconnect).toHaveBeenCalledOnce();
    expect(useAccessStore.getState().notice).toBe('paired');
  });

  it('says that a spent code did not work', async () => {
    answer(false);
    const reconnect = vi.spyOn(socketService, 'reconnect').mockImplementation(() => {});

    await claimMyPhone('ABCD2345');

    expect(reconnect).not.toHaveBeenCalled();
    expect(useAccessStore.getState().notice).toBe('badCode');
  });
});

it('asks for codes one at a time, so the last one to arrive is the one that works', async () => {
  const waiting: Array<() => void> = [];
  const fetchMock = vi.fn(
    () =>
      new Promise<Response>((resolve) => {
        const code = `CODE${waiting.length}`;
        waiting.push(() => resolve({ ok: true, json: async () => ({ code }) } as Response));
      })
  );
  vi.stubGlobal('fetch', fetchMock);

  const [first, second] = [fetchPairingCode(), fetchPairingCode()];
  await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
  waiting[0]();
  await expect(first).resolves.toMatchObject({ code: 'CODE0' });
  await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
  waiting[1]();
  await expect(second).resolves.toMatchObject({ code: 'CODE1' });
});

it('gives nothing when the monitor does not answer', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Promise.reject(new Error('down')))
  );
  await expect(fetchPairingCode()).resolves.toBeNull();
  await expect(forgetAllPhones()).resolves.toBe(false);
});
