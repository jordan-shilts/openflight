// How the Camera tab reads the server's answer to a preview request.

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
