import { isSignedIn, isSiteKey, mayUpload, NotSetUp, settings, signedInCookie, signedOutCookie } from './auth.js';
import { BadUpload, MAX_UPLOAD_BYTES, packUpload } from './shots.js';

const MAX_KEY_BODY = 2_000;

const PRIVATE = { 'Cache-Control': 'private, no-store', Vary: 'Cookie' };

const answer = (status, body, headers = {}) => Response.json(body, { status, headers: { ...PRIVATE, ...headers } });

/** Runs a handler with the settings; without them, or when it breaks, nobody gets anything. */
async function guarded(env, handle) {
  try {
    return await handle(settings(env));
  } catch (error) {
    if (error instanceof NotSetUp) {
      console.error(`[SHOTS] Not set up: ${error.message} is missing or malformed`);
      return answer(503, { error: 'not_set_up' });
    }
    if (error instanceof BadUpload) return answer(error.status, { error: error.message });
    console.error('[SHOTS] Failed:', error?.name, error?.message);
    return answer(500, { error: 'failed' });
  }
}

/** The body, or null once it is over the limit, without reading the rest of it. */
async function readUpTo(request, limit) {
  if (Number(request.headers.get('content-length') ?? 0) > limit) return null;
  const chunks = [];
  let size = 0;
  for await (const chunk of request.body ?? []) {
    size += chunk.length;
    if (size > limit) return null;
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

/** `store` keeps the one file; `env` holds the hashes and the cookie secret. */
export function createHandlers({ store, env = process.env }) {
  return {
    /** Sign in: the key for a cookie. */
    signIn: (request) =>
      guarded(env, async (config) => {
        // A form on another site can only send the simple types.
        if (!/^application\/json\b/i.test(request.headers.get('content-type') ?? '')) {
          return answer(415, { error: 'expected_json' });
        }
        const body = await readUpTo(request, MAX_KEY_BODY);
        let key;
        try {
          key = JSON.parse(body?.toString('utf8') ?? '')?.key;
        } catch {
          return answer(400, { error: 'expected_json' });
        }
        if (!isSiteKey(key, config)) return answer(401, { error: 'wrong_key' });
        return answer(200, { signed_in: true }, { 'Set-Cookie': signedInCookie(config) });
      }),

    /** Needs no settings and no session: signing out always works. */
    signOut: () => answer(200, { signed_in: false }, { 'Set-Cookie': signedOutCookie() }),

    history: (request) =>
      guarded(env, async (config) => {
        if (!isSignedIn(request, config)) return answer(401, { error: 'signed_out' });
        const packed = await store.read();
        if (!packed) return answer(404, { error: 'no_shots_yet' });
        return new Response(packed, {
          headers: { ...PRIVATE, 'Content-Type': 'application/json; charset=utf-8', 'Content-Encoding': 'gzip' },
        });
      }),

    upload: (request) =>
      guarded(env, async (config) => {
        if (!mayUpload(request, config)) return answer(401, { error: 'wrong_token' });
        const bytes = await readUpTo(request, MAX_UPLOAD_BYTES);
        if (!bytes) throw new BadUpload('too large', 413);
        const { packed, shots } = await packUpload(bytes);
        await store.write(packed);
        return answer(200, { shots });
      }),
  };
}
