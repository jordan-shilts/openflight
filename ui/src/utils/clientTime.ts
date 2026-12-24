/** What a browser tells the Pi about itself when it connects: its clock and a short device name. */
export interface ClientTimeMessage {
  epoch_ms: number;
  device: string;
}

export function deviceName(userAgent: string): string {
  if (/iPhone/.test(userAgent)) return 'iPhone';
  if (/iPad/.test(userAgent)) return 'iPad';
  if (/Android/.test(userAgent)) return /Mobile/.test(userAgent) ? 'Android phone' : 'Android tablet';
  if (/Macintosh|Mac OS X/.test(userAgent)) return 'Mac';
  if (/Windows/.test(userAgent)) return 'Windows PC';
  if (/CrOS/.test(userAgent)) return 'Chromebook';
  if (/Linux/.test(userAgent)) return 'Linux computer';
  return 'a browser';
}

export function clientTimeMessage(now: () => number = Date.now, userAgent?: string): ClientTimeMessage {
  const agent = userAgent ?? (typeof navigator === 'undefined' ? '' : navigator.userAgent);
  return { epoch_ms: now(), device: deviceName(agent) };
}
