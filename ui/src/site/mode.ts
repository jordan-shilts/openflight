/**
 * True in the build behind the private shots website: the same screens over a
 * copy of the shots, with no monitor to talk to. `vite build --mode site` sets it.
 */
export const SITE_MODE = import.meta.env.MODE === 'site';
