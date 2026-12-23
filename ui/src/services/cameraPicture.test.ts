import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchCameraPicture, startCameraPicture } from './cameraPicture';

const picture = new Blob(['jpeg']);

describe('fetchCameraPicture', () => {
  it('asks for a fresh picture', async () => {
    const fetcher = vi.fn(async () => ({ ok: true, blob: async () => picture }) as Response);
    await expect(fetchCameraPicture(fetcher)).resolves.toBe(picture);
    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain('/api/camera/preview.jpg?t=');
    expect(init.cache).toBe('no-store');
  });

  it('is null when there is no picture or no server', async () => {
    await expect(fetchCameraPicture(vi.fn(async () => ({ ok: false }) as Response))).resolves.toBeNull();
    await expect(fetchCameraPicture(vi.fn(async () => Promise.reject(new Error('down'))))).resolves.toBeNull();
  });
});

describe('startCameraPicture', () => {
  let made = 0;
  const revoke = vi.fn();

  beforeEach(() => {
    vi.useFakeTimers();
    made = 0;
    revoke.mockClear();
    vi.spyOn(URL, 'createObjectURL').mockImplementation(() => `blob:${++made}`);
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(revoke);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('shows each new picture and releases the one it replaced', async () => {
    const show = vi.fn();
    const stop = startCameraPicture(show, { load: async () => picture, intervalMs: 300 });
    await vi.advanceTimersByTimeAsync(0);
    expect(show).toHaveBeenLastCalledWith('blob:1');
    expect(revoke).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(300);
    expect(show).toHaveBeenLastCalledWith('blob:2');
    expect(revoke).toHaveBeenCalledWith('blob:1');
    stop();
    expect(revoke).toHaveBeenCalledWith('blob:2');
    // The released picture is taken down, so it is not shown when watching resumes.
    expect(show).toHaveBeenLastCalledWith(null);
    await vi.advanceTimersByTimeAsync(3000);
    expect(show).toHaveBeenCalledTimes(3);
  });

  it('waits for a slow answer instead of piling on requests', async () => {
    const load = vi.fn(() => new Promise<Blob | null>(() => {}));
    const stop = startCameraPicture(vi.fn(), { load, intervalMs: 300 });
    await vi.advanceTimersByTimeAsync(5000);
    expect(load).toHaveBeenCalledTimes(1);
    stop();
  });

  it('drops an old picture when the camera stops answering', async () => {
    const answers = [picture, null];
    const show = vi.fn();
    const stop = startCameraPicture(show, { load: async () => answers.shift() ?? null, intervalMs: 300 });
    await vi.advanceTimersByTimeAsync(300);
    expect(show).toHaveBeenLastCalledWith(null);
    expect(revoke).toHaveBeenCalledWith('blob:1');
    stop();
  });

  it('does not show an answer that comes after Setup closed', async () => {
    let answer: (blob: Blob) => void = () => {};
    const show = vi.fn();
    const stop = startCameraPicture(show, { load: () => new Promise<Blob | null>((resolve) => (answer = resolve)) });
    stop();
    answer(picture);
    await vi.advanceTimersByTimeAsync(1000);
    expect(show).not.toHaveBeenCalled();
    expect(made).toBe(0);
  });
});
