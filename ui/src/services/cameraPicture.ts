import { useEffect, useState } from 'react';
import { previewUrl } from '../utils/cameraPreview';

/** Fast enough to follow the monitor as it is slid, about three pictures a second. */
export const CAMERA_PICTURE_POLL_MS = 300;

/** The camera's picture now, or null when there is none. Never throws. */
export async function fetchCameraPicture(fetcher: typeof fetch = fetch): Promise<Blob | null> {
  try {
    const response = await fetcher(previewUrl(), { cache: 'no-store' });
    return response.ok ? await response.blob() : null;
  } catch {
    return null;
  }
}

/**
 * Keeps showing the newest picture until stopped: a new request a moment after
 * the last answer (never two at once, so a slow recorder is not piled on). A
 * failed request shows null, not an old picture that looks live. Each object
 * URL is released once the next one has replaced it, or on stopping.
 */
export function startCameraPicture(
  show: (src: string | null) => void,
  { load = fetchCameraPicture, intervalMs = CAMERA_PICTURE_POLL_MS } = {}
): () => void {
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let shown: string | null = null;
  const poll = async () => {
    const blob = await load();
    if (stopped) return;
    const last = shown;
    shown = blob === null ? null : URL.createObjectURL(blob);
    show(shown);
    if (last !== null) URL.revokeObjectURL(last);
    timer = setTimeout(() => void poll(), intervalMs);
  };
  void poll();
  return () => {
    stopped = true;
    if (timer) clearTimeout(timer);
    if (shown !== null) {
      show(null);
      URL.revokeObjectURL(shown);
    }
  };
}

/** The live picture while `on`; null while off or when the camera has none. */
export function useCameraPicture(on: boolean): string | null {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => (on ? startCameraPicture(setSrc) : undefined), [on]);
  return on ? src : null;
}
