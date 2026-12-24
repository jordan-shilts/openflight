import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { catchUp, onWake, type WakeableSocket } from './wakeUp';

function fakeSocket(connected: boolean, answer: 'answers' | 'silent' = 'answers') {
  const calls: string[] = [];
  const socket: WakeableSocket = {
    connected,
    connect: () => calls.push('connect'),
    disconnect: () => calls.push('disconnect'),
    timeout: () => ({
      emit: (event, reply) => {
        calls.push(event);
        reply(answer === 'silent' ? new Error('operation has timed out') : null);
      },
    }),
  };
  return { socket, calls };
}

describe('catchUp', () => {
  it('starts afresh at once when the phone knows it is cut off', () => {
    const { socket, calls } = fakeSocket(false);
    catchUp(socket);
    expect(calls).toEqual(['disconnect', 'connect']);
  });

  it('only asks for the session while the connection still works', () => {
    const { socket, calls } = fakeSocket(true);
    catchUp(socket);
    expect(calls).toEqual(['get_session']);
  });

  it('starts afresh when a connection that looks fine gives no answer', () => {
    const { socket, calls } = fakeSocket(true, 'silent');
    catchUp(socket);
    expect(calls).toEqual(['get_session', 'disconnect', 'connect']);
  });
});

describe('onWake', () => {
  const page = Object.assign(new EventTarget(), { visibilityState: 'visible' });
  const browser = new EventTarget();

  beforeEach(() => {
    vi.stubGlobal('document', page);
    vi.stubGlobal('window', browser);
  });
  afterEach(() => vi.unstubAllGlobals());

  const show = (visibilityState: string) => {
    page.visibilityState = visibilityState;
    page.dispatchEvent(new Event('visibilitychange'));
  };

  it('wakes on coming into view, back from memory and back online, until stopped', () => {
    const wake = vi.fn();
    const stop = onWake(wake);

    show('hidden');
    expect(wake).toHaveBeenCalledTimes(0);
    show('visible');
    expect(wake).toHaveBeenCalledTimes(1);
    browser.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: false }));
    expect(wake).toHaveBeenCalledTimes(1);
    browser.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: true }));
    browser.dispatchEvent(new Event('online'));
    expect(wake).toHaveBeenCalledTimes(3);

    stop();
    show('visible');
    browser.dispatchEvent(new Event('online'));
    expect(wake).toHaveBeenCalledTimes(3);
  });
});
