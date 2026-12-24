const OWN_ADDRESSES = new Set(['localhost', '127.0.0.1', '[::1]']);

/**
 * True on the monitor's own touchscreen, which reads the server on the same
 * device. A phone, tablet or laptop comes in by the monitor's address or name.
 */
export function isMonitorsOwnScreen(hostname = typeof window === 'undefined' ? 'localhost' : window.location.hostname) {
  return OWN_ADDRESSES.has(hostname);
}
