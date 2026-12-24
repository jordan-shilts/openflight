import { beforeEach, describe, expect, it } from 'vitest';
import { useClockStore } from './useClockStore';

describe('useClockStore', () => {
  beforeEach(() => useClockStore.setState({ notice: null, lastKey: null }));

  it('shows a clock notice once, even when a reconnect repeats it', () => {
    const message = { source: 'iPhone', offset_s: 258989.5 };
    useClockStore.getState().ingest(message);
    expect(useClockStore.getState().notice).toEqual(message);
    useClockStore.getState().dismiss();
    useClockStore.getState().ingest(message);
    expect(useClockStore.getState().notice).toBeNull();
  });
});
