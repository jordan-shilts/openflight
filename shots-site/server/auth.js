import { createHash, createHmac, timingSafeEqual } from 'node:crypto';

/**
 * Who may read and who may send. Two separate secrets, neither of them kept
 * here: the environment holds only their SHA-256, so somebody who reads the
 * settings still cannot sign in. Anything missing or malformed refuses everybody.
 */

/** `__Host-`: browsers take it only over HTTPS, for this exact host. */
const COOKIE = '__Host-shots';
const YEAR_S = 365 * 24 * 60 * 60;
const MIN_COOKIE_SECRET = 32;

export class NotSetUp extends Error {}

function hashSetting(env, name) {
  const value = String(env[name] ?? '')
    .trim()
    .toLowerCase();
  if (!/^[0-9a-f]{64}$/.test(value)) throw new NotSetUp(name);
  return value;
}

/** The settings, or a NotSetUp that names what is missing (never its value). */
export function settings(env = process.env) {
  const keyHash = hashSetting(env, 'SITE_KEY_SHA256');
  const uploadHash = hashSetting(env, 'UPLOAD_TOKEN_SHA256');
  const cookieSecret = String(env.COOKIE_SECRET ?? '');
  if (cookieSecret.length < MIN_COOKIE_SECRET) throw new NotSetUp('COOKIE_SECRET');
  // One secret for both would let the monitor's token read everything.
  if (keyHash === uploadHash) throw new NotSetUp('UPLOAD_TOKEN_SHA256');
  return { keyHash, uploadHash, cookieSecret };
}

const sha256 = (text) => createHash('sha256').update(text, 'utf8').digest();

function matches(secret, hash) {
  return typeof secret === 'string' && secret.length > 0 && timingSafeEqual(sha256(secret), Buffer.from(hash, 'hex'));
}

export const isSiteKey = (key, { keyHash }) => matches(key, keyHash);

export function mayUpload(request, { uploadHash }) {
  const [, token] = /^Bearer (\S+)$/.exec(request.headers.get('authorization') ?? '') ?? [];
  return matches(token, uploadHash);
}

/** Signed over the key's hash too, so a new key signs everybody out as a new cookie secret does. */
function signature(expires, { cookieSecret, keyHash }) {
  return createHmac('sha256', cookieSecret).update(`shots-site:v1:${expires}:${keyHash}`).digest('base64url');
}

const cookie = (value, maxAge) => `${COOKIE}=${value}; Path=/; Max-Age=${maxAge}; HttpOnly; Secure; SameSite=Strict`;

export function signedInCookie(config, now = Date.now()) {
  const expires = Math.floor(now / 1000) + YEAR_S;
  return cookie(`${expires}.${signature(expires, config)}`, YEAR_S);
}

export const signedOutCookie = () => cookie('', 0);

export function isSignedIn(request, config, now = Date.now()) {
  const sent = (request.headers.get('cookie') ?? '')
    .split(';')
    .map((part) => part.trim())
    .find((part) => part.startsWith(`${COOKIE}=`));
  const [, expires, given] = /^(\d{1,12})\.([\w-]{43})$/.exec(sent?.slice(COOKIE.length + 1) ?? '') ?? [];
  if (!expires || Number(expires) * 1000 <= now) return false;
  return timingSafeEqual(Buffer.from(given), Buffer.from(signature(expires, config)));
}
