import { createHash } from 'node:crypto';

/** Made up for these tests, and good for nothing else. */
export const SITE_KEY = 'a-sign-in-key-for-tests-only';
export const UPLOAD_TOKEN = 'an-upload-token-for-tests-only';

const PORT = '8095';
/** `localhost` counts as secure, so the cookie and the service worker work without HTTPS. */
export const SITE_URL = `http://localhost:${PORT}`;

const sha256 = (text: string) => createHash('sha256').update(text).digest('hex');
export const SITE_ENV = {
  PORT,
  SITE_KEY_SHA256: sha256(SITE_KEY),
  UPLOAD_TOKEN_SHA256: sha256(UPLOAD_TOKEN),
  COOKIE_SECRET: 'a cookie secret for tests only, long enough',
};
