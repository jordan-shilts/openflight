import { describe, expect, it } from 'vitest';
import { clientTimeMessage, deviceName } from './clientTime';

describe('clientTimeMessage', () => {
  it('sends the device clock and a short name', () => {
    const ua = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15';
    expect(clientTimeMessage(() => 1798044744123, ua)).toEqual({ epoch_ms: 1798044744123, device: 'iPhone' });
  });

  it('names common devices', () => {
    expect(deviceName('Mozilla/5.0 (Macintosh; Intel Mac OS X 15_2)')).toBe('Mac');
    expect(deviceName('Mozilla/5.0 (Linux; Android 15; Pixel 9) Mobile Safari')).toBe('Android phone');
    expect(deviceName('Mozilla/5.0 (X11; Linux aarch64) Electron/33')).toBe('Linux computer');
    expect(deviceName('')).toBe('a browser');
  });
});
