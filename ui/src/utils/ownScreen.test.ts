import { describe, expect, it } from 'vitest';
import { isMonitorsOwnScreen } from './ownScreen';

describe('isMonitorsOwnScreen', () => {
  it.each(['localhost', '127.0.0.1', '[::1]'])('is the touchscreen at %s', (host) => {
    expect(isMonitorsOwnScreen(host)).toBe(true);
  });

  it.each(['192.168.1.23', '10.42.0.1', 'openflight.local'])('is another device at %s', (host) => {
    expect(isMonitorsOwnScreen(host)).toBe(false);
  });
});
