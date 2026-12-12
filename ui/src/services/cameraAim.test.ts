import { describe, expect, it, vi } from 'vitest';
import { fetchCameraAim } from './cameraAim';

const REPORT = {
  status: 'set',
  verdict: 'turned',
  usable: true,
  bump_deg: -2.4,
  turn_deg: 2.4,
  turn_direction: 'right',
  scene_match: 0.9,
  target_yaw_deg: 1.66,
  swings: { count: 3, needed: 0, median_hla_axis_deg: 2.5, kept: 3 },
  level: null,
};

function answering(ok: boolean, body: unknown) {
  return vi.fn(async () => ({ ok, json: async () => body }) as Response);
}

describe('fetchCameraAim', () => {
  it('returns the recorder reading', async () => {
    const fetcher = answering(true, REPORT);
    await expect(fetchCameraAim(fetcher)).resolves.toEqual({ kind: 'report', report: REPORT });
    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain('/api/camera-aim');
    expect(init.cache).toBe('no-store');
  });

  it('passes on why there is no reading', async () => {
    await expect(fetchCameraAim(answering(false, { reason: 'recorder_offline' }))).resolves.toEqual({
      kind: 'unavailable',
      reason: 'recorder_offline',
    });
  });

  it('never throws when the kiosk is down or answers nonsense', async () => {
    const down = vi.fn(async () => Promise.reject(new Error('down')));
    await expect(fetchCameraAim(down)).resolves.toEqual({ kind: 'unavailable', reason: 'unavailable' });
    await expect(fetchCameraAim(answering(true, { hello: 1 }))).resolves.toEqual({
      kind: 'unavailable',
      reason: 'unavailable',
    });
  });
});
