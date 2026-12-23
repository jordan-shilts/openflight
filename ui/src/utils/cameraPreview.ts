import { getServerOrigin } from './serverOrigin';

// How the Camera tab and Setup's live picture ask for a preview and read the answer.

/** The camera's picture now; the time keeps a browser from showing an old one. */
export function previewUrl(now: number = Date.now()): string {
  return `${getServerOrigin()}/api/camera/preview.jpg?t=${now}`;
}

/** Who serves the picture: this server's own capture runtime, or the swing recorder. */
export function previewSource(header: string | null): 'server' | 'recorder' {
  return header === 'recorder' ? 'recorder' : 'server';
}

/** The words to show when the server could not send a picture, or null to keep waiting quietly. */
export function previewFailureMessage(status: number, body: unknown): string | null {
  if (status !== 503 || !body || typeof body !== 'object') return null;
  const error = (body as { error?: unknown }).error;
  return typeof error === 'string' && error.trim() ? error : null;
}
