import { afterEach, describe, expect, it, vi } from 'vitest';
import { phoneShape } from './phone';

/** A screen of this size, as far as the two questions phone.ts asks go. */
function screen(width: number, height: number) {
  vi.stubGlobal('window', {
    matchMedia: (query: string) => ({
      matches:
        width <= Number(/max-width: (\d+)px/.exec(query)![1]) &&
        height <= Number(/max-height: (\d+)px/.exec(query)?.[1] ?? Infinity) &&
        query.includes(width > height ? 'landscape' : 'portrait'),
    }),
  });
}

describe('phoneShape', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('knows a phone held upright and sideways', () => {
    screen(390, 664);
    expect(phoneShape(false)).toBe('upright');
    screen(844, 390);
    expect(phoneShape(false)).toBe('sideways');
  });

  it('never takes the monitor for a phone, whatever its size', () => {
    for (const [width, height] of [
      [1024, 600],
      [800, 480],
      [800, 400],
    ]) {
      screen(width, height);
      expect(phoneShape(true)).toBeNull();
    }
  });

  it('leaves a tablet and a computer with the wide layout', () => {
    screen(820, 1180);
    expect(phoneShape(false)).toBeNull();
    screen(1440, 900);
    expect(phoneShape(false)).toBeNull();
  });
});
