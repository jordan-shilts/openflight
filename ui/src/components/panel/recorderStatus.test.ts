import { describe, expect, it } from 'vitest';
import { unheardWord } from './recorderStatus';

describe('unheardWord', () => {
  it('never says Ready before the page has reached the monitor', () => {
    expect(unheardWord(false, false)).toBe('settings.connecting');
    expect(unheardWord(false, true)).toBe('settings.connecting');
  });

  it('never says Ready for a swing recorder that has not reported yet', () => {
    expect(unheardWord(true, true)).toBe('measuring.firstSwing');
  });

  it('says Ready when the monitor itself takes the swings', () => {
    expect(unheardWord(true, false)).toBe('live.ready');
  });
});
