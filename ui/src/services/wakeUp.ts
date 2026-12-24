/** The one part of a socket.io socket this needs, so tests can stand one in. */
export interface WakeableSocket {
  connected: boolean;
  connect: () => unknown;
  disconnect: () => unknown;
  timeout: (ms: number) => { emit: (event: string, answer: (error: Error | null) => void) => unknown };
}

/** A monitor on the same Wi-Fi answers in well under this. */
export const WAKE_ANSWER_MS = 1500;

/**
 * Catch up right after a phone wakes, comes back to the tab or rejoins Wi-Fi.
 *
 * A sleeping phone drops the connection without telling the page, which would
 * otherwise notice only after up to 45 s, and then wait again before retrying.
 * Asking for the session doubles as the test: an answer brings the shots hit
 * meanwhile, and no answer means the connection is dead, so it starts afresh.
 */
export function catchUp(socket: WakeableSocket): void {
  const startAfresh = () => {
    // Closing first also ends any wait between retries.
    socket.disconnect();
    socket.connect();
  };
  if (!socket.connected) {
    startAfresh();
    return;
  }
  socket.timeout(WAKE_ANSWER_MS).emit('get_session', (error) => {
    if (error) startAfresh();
  });
}

/** Call `wake` each time the page comes back into view or the phone back online. */
export function onWake(wake: () => void): () => void {
  const whenVisible = () => {
    if (document.visibilityState === 'visible') wake();
  };
  // Safari restores a page from memory without a visibility change.
  const whenRestored = (event: PageTransitionEvent) => {
    if (event.persisted) wake();
  };
  document.addEventListener('visibilitychange', whenVisible);
  window.addEventListener('pageshow', whenRestored);
  window.addEventListener('online', wake);
  return () => {
    document.removeEventListener('visibilitychange', whenVisible);
    window.removeEventListener('pageshow', whenRestored);
    window.removeEventListener('online', wake);
  };
}
