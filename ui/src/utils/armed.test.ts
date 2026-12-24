import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ASK_MS, createArmed, createSettle, SETTLE_MS } from './armed';

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

describe('settling', () => {
  it('lasts a moment after the latest change, then asks for a redraw', () => {
    const redraw = vi.fn();
    const settle = createSettle(redraw);
    expect(settle.isSettling()).toBe(false);
    settle.start();
    vi.advanceTimersByTime(SETTLE_MS - 1);
    settle.start();
    vi.advanceTimersByTime(SETTLE_MS - 1);
    expect(settle.isSettling()).toBe(true);
    expect(redraw).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(settle.isSettling()).toBe(false);
    expect(redraw).toHaveBeenCalledOnce();
  });
});

describe('a press that needs a second one', () => {
  const setUp = () => ({ act: vi.fn(), redraw: vi.fn() });

  it('ignores a bounce, then acts once', () => {
    const { act, redraw } = setUp();
    const armed = createArmed(redraw);
    armed.press(act);
    armed.press(act);
    expect(armed.isArmed()).toBe(true);
    expect(armed.isSettling()).toBe(true);
    expect(act).not.toHaveBeenCalled();

    vi.advanceTimersByTime(SETTLE_MS);
    armed.press(act);
    expect(act).toHaveBeenCalledOnce();
    expect(armed.isArmed()).toBe(false);
  });

  it('stops asking when it is left alone', () => {
    const { act, redraw } = setUp();
    const armed = createArmed(redraw);
    armed.press(act);
    expect(armed.ranOut()).toBe(false);
    vi.advanceTimersByTime(ASK_MS);
    expect(armed.isArmed()).toBe(false);
    expect(armed.ranOut()).toBe(true);
    armed.press(act);
    expect(act).not.toHaveBeenCalled();
    expect(armed.isArmed()).toBe(true);
    expect(armed.ranOut()).toBe(false);
  });

  it('can be taken back, but not by a bounce of the first press', () => {
    const { act, redraw } = setUp();
    const armed = createArmed(redraw);
    armed.press(act);
    armed.keep();
    expect(armed.isArmed()).toBe(true);
    vi.advanceTimersByTime(SETTLE_MS);
    armed.keep();
    expect(armed.isArmed()).toBe(false);
    expect(armed.ranOut()).toBe(false);
  });

  it('draws nothing after it was cancelled', () => {
    const { act, redraw } = setUp();
    const armed = createArmed(redraw);
    armed.press(act);
    redraw.mockClear();
    armed.cancel();
    vi.advanceTimersByTime(ASK_MS);
    expect(redraw).not.toHaveBeenCalled();
    expect(armed.isArmed()).toBe(false);
  });
});
