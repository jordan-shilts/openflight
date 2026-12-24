import { createHash } from 'node:crypto';
import { gunzipSync, gzipSync } from 'node:zlib';
import { beforeEach, describe, expect, it, vi } from 'vitest';
// @ts-expect-error plain JavaScript, as Vercel runs it
import { createHandlers } from '../../shots-site/server/handlers.js';
// @ts-expect-error plain JavaScript, as Vercel runs it
import { signedInCookie } from '../../shots-site/server/auth.js';

const KEY = 'site-key-for-tests-only-0123456789abcdef';
const TOKEN = 'upload-token-for-tests-only-0123456789';
const sha256 = (text: string) => createHash('sha256').update(text).digest('hex');
const ENV = {
  SITE_KEY_SHA256: sha256(KEY),
  UPLOAD_TOKEN_SHA256: sha256(TOKEN),
  COOKIE_SECRET: 'c'.repeat(43),
};
const SHOT = {
  id: 'a',
  shot_at: '2026-12-20T10:00:00+00:00',
  club: '7-iron',
  ball_speed_mph: 101.25,
  source: 'measured',
};
const UPLOAD = {
  version: 1,
  shots: [SHOT],
  profiles: [{ id: 'p1', name: 'Morgan' }],
  active_profile_id: 'p1',
  practice: { p1: [{ id: 'r1', kind: 'wedge_ball', data: {} }] },
};

let kept: Buffer | null;
const store = {
  read: vi.fn(async () => kept),
  write: vi.fn(async (bytes: Buffer) => {
    kept = bytes;
  }),
};
const handlers = (env: Record<string, string> = ENV) => createHandlers({ store, env });
const call = (method: string, headers: Record<string, string> = {}, body?: BodyInit) =>
  new Request('https://shots.example/api', { method, headers, body });

const signIn = (key: unknown, env = ENV): Promise<Response> =>
  handlers(env).signIn(call('POST', { 'Content-Type': 'application/json' }, JSON.stringify({ key })));
const read = (cookie: string, env = ENV): Promise<Response> =>
  handlers(env).history(call('GET', cookie ? { cookie } : {}));
const send = (body: unknown, token = TOKEN, env = ENV): Promise<Response> =>
  handlers(env).upload(
    call(
      'PUT',
      { Authorization: `Bearer ${token}` },
      new Uint8Array(Buffer.isBuffer(body) ? body : gzipSync(JSON.stringify(body)))
    )
  );
const cookieOf = (response: Response) => (response.headers.get('set-cookie') ?? '').split(';')[0];

beforeEach(() => {
  kept = null;
  vi.clearAllMocks();
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
});

describe('signing in', () => {
  it('gives the right key a year-long cookie that scripts and other sites cannot use', async () => {
    const response = await signIn(KEY);

    expect(response.status).toBe(200);
    const cookie = response.headers.get('set-cookie') ?? '';
    expect(cookie).toMatch(/^__Host-shots=/);
    for (const rule of ['Path=/', 'Max-Age=31536000', 'HttpOnly', 'Secure', 'SameSite=Strict']) {
      expect(cookie).toContain(rule);
    }
    expect(cookie).not.toContain('Domain');
    expect(cookie).not.toContain(KEY);
  });

  it.each([['wrong'], [''], [null], [42], [{ $ne: '' }], [TOKEN], [ENV.SITE_KEY_SHA256]])('refuses %j', async (key) => {
    const response = await signIn(key);

    expect(response.status).toBe(401);
    expect(response.headers.get('set-cookie')).toBeNull();
  });

  it('refuses a body that is not JSON, and one far too long for a key', async () => {
    const json = { 'Content-Type': 'application/json' };

    expect((await handlers().signIn(call('POST', json, 'nope'))).status).toBe(400);
    expect((await handlers().signIn(call('POST', json, JSON.stringify({ key: 'x'.repeat(9999) })))).status).toBe(400);
    expect((await handlers().signIn(call('POST', { 'Content-Type': 'text/plain' }, `{"key":"${KEY}"}`))).status).toBe(
      415
    );
  });

  it('signs out by ending the cookie, even when nothing is set up', async () => {
    const response = await createHandlers({ store, env: {} }).signOut();

    expect(response.status).toBe(200);
    expect(response.headers.get('set-cookie')).toMatch(/^__Host-shots=; .*Max-Age=0/);
  });
});

describe('reading the shots', () => {
  it('gives a signed-in reader what the monitor sent, unchanged', async () => {
    await send(UPLOAD);
    const response = await read(cookieOf(await signIn(KEY)));

    expect(response.status).toBe(200);
    expect(response.headers.get('cache-control')).toBe('private, no-store');
    expect(response.headers.get('content-encoding')).toBe('gzip');
    const body = JSON.parse(gunzipSync(Buffer.from(await response.arrayBuffer())).toString());
    expect(body).toEqual({ ...UPLOAD, updated_at: expect.stringMatching(/^\d{4}-\d\d-\d\dT.*Z$/) });
  });

  it('says so when the monitor has sent nothing yet', async () => {
    expect((await read(cookieOf(await signIn(KEY)))).status).toBe(404);
  });

  it('gives nothing without a valid cookie, and does not even open the file', async () => {
    await send(UPLOAD);
    const good = cookieOf(await signIn(KEY));
    const [name, value] = good.split('=');
    const [expires, signature] = value.split('.');
    const flipped = (signature[0] === 'A' ? 'B' : 'A') + signature.slice(1);
    const old = cookieOf(
      new Response(null, {
        headers: {
          'Set-Cookie': signedInCookie(
            { cookieSecret: ENV.COOKIE_SECRET, keyHash: ENV.SITE_KEY_SHA256 },
            Date.now() - 366 * 24 * 3600 * 1000
          ),
        },
      })
    );

    for (const cookie of [
      '',
      `${name}=`,
      `${name}=${expires}.${flipped}`,
      `${name}=${Number(expires) + 1}.${signature}`,
      `${name}=${expires}`,
      `shots=${value}`,
      old,
    ]) {
      const response = await read(cookie);
      expect(response.status, cookie).toBe(401);
      expect(await response.text(), cookie).not.toContain('Morgan');
    }
    expect(store.read).not.toHaveBeenCalled();
    expect((await read(`other=1; ${good}; more=2`)).status).toBe(200);
  });

  it('signs everybody out when the key or the cookie secret changes', async () => {
    const cookie = cookieOf(await signIn(KEY));

    expect((await read(cookie, { ...ENV, SITE_KEY_SHA256: sha256('another key') })).status).toBe(401);
    expect((await read(cookie, { ...ENV, COOKIE_SECRET: 'd'.repeat(43) })).status).toBe(401);
    expect((await read(cookie)).status).toBe(404);
  });

  it('is closed to the upload token', async () => {
    await send(UPLOAD);
    const response = await handlers().history(call('GET', { Authorization: `Bearer ${TOKEN}` }));

    expect(response.status).toBe(401);
    expect(store.read).not.toHaveBeenCalled();
  });
});

describe('sending the shots', () => {
  it.each([['wrong'], [KEY], [ENV.UPLOAD_TOKEN_SHA256]])('refuses the token %s', async (token) => {
    expect((await send(UPLOAD, token)).status).toBe(401);
    expect(store.write).not.toHaveBeenCalled();
  });

  it('refuses a signed-in reader, who may only read', async () => {
    const cookie = cookieOf(await signIn(KEY));
    const response = await handlers().upload(call('PUT', { cookie }, gzipSync(JSON.stringify(UPLOAD)) as BodyInit));

    expect(response.status).toBe(401);
  });

  it.each([
    ['not gzip', Buffer.from(JSON.stringify(UPLOAD)), 400],
    ['cut short', gzipSync(JSON.stringify(UPLOAD)).subarray(0, 40), 400],
    ['not JSON', gzipSync('hello'), 400],
    ['too large as sent', Buffer.alloc(4_000_001), 413],
    ['too large unpacked', gzipSync(Buffer.alloc(40_000_001, ' ')), 413],
    ['a list', [], 400],
    ['another version', { ...UPLOAD, version: 2 }, 400],
    ['no shots', { ...UPLOAD, shots: undefined }, 400],
    ['a shot with no id', { ...UPLOAD, shots: [{ ...SHOT, id: undefined }] }, 400],
    ['a speed in words', { ...UPLOAD, shots: [{ ...SHOT, ball_speed_mph: '101' }] }, 400],
    ['a player with no name', { ...UPLOAD, profiles: [{ id: 'p1' }] }, 400],
    ['practice that is no list', { ...UPLOAD, practice: { p1: {} } }, 400],
  ])('refuses %s and keeps the shots it had', async (_what, body, status) => {
    await send(UPLOAD);
    const before = kept;

    expect((await send(body)).status).toBe(status);
    expect(kept).toBe(before);
  });

  it('keeps nothing it was not asked to', async () => {
    await send({ ...UPLOAD, wifi: 'home' });

    expect(gunzipSync(kept!).toString()).not.toContain('wifi');
  });
});

describe('when it is not set up', () => {
  it.each([
    ['no key', { SITE_KEY_SHA256: '' }],
    ['a key in place of its hash', { SITE_KEY_SHA256: KEY }],
    ['no upload token', { UPLOAD_TOKEN_SHA256: '' }],
    ['no cookie secret', { COOKIE_SECRET: '' }],
    ['a short cookie secret', { COOKIE_SECRET: 'short' }],
    ['one secret for both jobs', { UPLOAD_TOKEN_SHA256: ENV.SITE_KEY_SHA256 }],
  ])('refuses everybody with %s', async (_what, broken) => {
    const cookie = cookieOf(await signIn(KEY));
    const env = { ...ENV, ...broken };

    for (const response of [
      await signIn(KEY, env),
      await signIn('', env),
      await read(cookie, env),
      await send(UPLOAD, TOKEN, env),
    ]) {
      expect(response.status).toBe(503);
      expect(response.headers.get('set-cookie')).toBeNull();
    }
    expect(store.read).not.toHaveBeenCalled();
    expect(store.write).not.toHaveBeenCalled();
  });

  it('answers a failing store without saying what went wrong', async () => {
    const cookie = cookieOf(await signIn(KEY));
    store.read.mockRejectedValueOnce(new Error('secret detail'));
    const response = await read(cookie);

    expect(response.status).toBe(500);
    expect(await response.text()).toBe('{"error":"failed"}');
  });
});
