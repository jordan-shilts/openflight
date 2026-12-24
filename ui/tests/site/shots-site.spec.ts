import { gzipSync } from 'node:zlib';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { SITE_KEY, UPLOAD_TOKEN } from './secrets';

const PLAYERS = [
  { id: 'p-morgan', name: 'Morgan', created_at: '2026-12-01T10:00:00Z', settings: {} },
  { id: 'p-taylor', name: 'Taylor', created_at: '2026-12-01T10:00:00Z', settings: {} },
];
const MORGANS = 24;
const TAYLORS = 8;

function shot(index: number, player: (typeof PLAYERS)[number]) {
  const club = ['driver', '7-iron', 'pw'][index % 3];
  const ball = { driver: 150, '7-iron': 112, pw: 92 }[club]! + (index % 5);
  return {
    id: `${player.id}-${index}`,
    shot_number: index + 1,
    shot_at: new Date(Date.UTC(2026, 11, 10 + (index % 6), 18, index)).toISOString(),
    club,
    profile_id: player.id,
    profile_name: player.name,
    ball_speed_mph: ball,
    club_speed_mph: Math.round(ball / 1.4),
    launch_v_deg: 14 + (index % 4),
    launch_h_deg: (index % 5) - 2,
    smash_factor: 1.4,
    spin_rpm: 3000,
    carry_yards: Math.round(ball * 1.5),
    source: 'measured',
    launch_source: 'camera',
    deleted: false,
  };
}

const UPLOAD = {
  version: 1,
  shots: [
    ...Array.from({ length: MORGANS }, (_, index) => shot(index, PLAYERS[0])),
    ...Array.from({ length: TAYLORS }, (_, index) => shot(index, PLAYERS[1])),
  ],
  profiles: PLAYERS,
  active_profile_id: 'p-morgan',
  practice: {},
};

const send = (request: APIRequestContext) =>
  request.put('/api/upload', {
    headers: { Authorization: `Bearer ${UPLOAD_TOKEN}` },
    data: gzipSync(JSON.stringify(UPLOAD)),
  });

const tab = (page: Page, name: string) =>
  page.locator('.panel-footer__tabs').getByRole('button', { name: new RegExp(`^${name}`) });
const keyBox = (page: Page) => page.getByLabel('Sign-in key');

async function openSettings(page: Page) {
  await tab(page, 'More').click();
  await page.getByRole('button', { name: /^Settings/ }).click();
}

async function signInByLink(page: Page) {
  await page.goto(`/#key=${SITE_KEY}`);
  await expect(tab(page, 'Session')).toBeVisible();
}

/** Until then the page would not open with no signal. */
async function appFilesKept(page: Page) {
  await page.evaluate(() => navigator.serviceWorker.ready);
  await expect
    .poll(() => page.evaluate(async () => Boolean(await (await caches.open('shots-kept')).match('/kept-shots.json'))))
    .toBe(true);
}

let problems: string[];
test.beforeEach(async ({ page, request }) => {
  problems = [];
  page.on('console', (message) => {
    if (/Content Security Policy|socket/i.test(message.text())) problems.push(message.text());
  });
  page.on('pageerror', (error) => problems.push(String(error)));
  page.on('request', (request) => {
    if (request.url().includes('socket.io')) problems.push(request.url());
  });
  expect((await send(request)).ok()).toBe(true);
});

test.afterEach(() => expect(problems).toEqual([]));

test('someone signed out sees the sign-in page and nothing else', async ({ page, request }) => {
  await page.goto('/');

  await expect(keyBox(page)).toBeVisible();
  await expect(page.locator('body')).not.toContainText('Morgan');
  await expect(page.locator('.panel-footer')).toHaveCount(0);
  for (const headers of [{}, { Authorization: `Bearer ${UPLOAD_TOKEN}` }]) {
    const refused = await request.get('/api/history', { headers });
    expect(refused.status()).toBe(401);
    expect(await refused.text()).not.toContain('Morgan');
  }
  expect((await request.put('/api/upload', { data: gzipSync('{}') })).status()).toBe(401);
});

test('the sign-in link opens the shots and leaves the address bar', async ({ page, context }) => {
  await signInByLink(page);

  expect(page.url()).not.toContain(SITE_KEY);
  expect(await page.evaluate(() => document.cookie)).toBe('');
  const [cookie] = await context.cookies();
  expect(cookie).toMatchObject({ name: '__Host-shots', httpOnly: true, secure: true, sameSite: 'Strict' });
  await expect(tab(page, 'Session')).toContainText(String(MORGANS));

  await page.reload();
  await expect(tab(page, 'Session')).toContainText(String(MORGANS));
});

test('the key can be pasted, alone or as the whole link, and a wrong one says so', async ({ page, baseURL }) => {
  await page.goto('/');
  await keyBox(page).fill('not the key');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('alert')).toContainText('not right');

  await keyBox(page).fill(` ${baseURL}/#key=${SITE_KEY}\n`);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(tab(page, 'Session')).toBeVisible();
});

test('every screen looks back, and none acts on the monitor', async ({ page }) => {
  await signInByLink(page);

  for (const name of ['Session', 'Bag', 'Shots', 'Stats', 'More']) {
    await tab(page, name).click();
    await expect(tab(page, name)).toHaveAttribute('aria-pressed', 'true');
    await expect(
      page.getByRole('button', { name: /shut down|clear session|change club|upload|delete|open on your phone|record/i })
    ).toHaveCount(0);
  }
  await expect(page.locator('.panel-header')).toContainText('More');
  await page.getByRole('button', { name: /^Club/ }).click();
  await expect(page.locator('.club-panel')).toBeVisible();
  await page.getByRole('button', { name: 'Back' }).click();
  await expect(page.locator('.panel-header')).toContainText('More');

  await openSettings(page);
  await expect(page.getByText(/^Last updated .*\(.*\)$/)).toBeVisible();
  await expect(page.getByRole('button', { name: /shut down|open on your phone|test/i })).toHaveCount(0);
});

test('another player can be looked at, and stays picked', async ({ page }) => {
  await signInByLink(page);
  await tab(page, 'More').click();
  await page.getByRole('button', { name: /^Switch player/ }).click();
  await page.getByRole('button', { name: `Taylor (${TAYLORS})` }).click();

  await expect(tab(page, 'Session')).toContainText(String(TAYLORS));
  await page.reload();
  await expect(tab(page, 'Session')).toContainText(String(TAYLORS));
});

test('it opens with no signal and says how old the shots are', async ({ page, context }) => {
  await signInByLink(page);
  await appFilesKept(page);
  await context.setOffline(true);
  await page.reload();

  await expect(tab(page, 'Session')).toContainText(String(MORGANS));
  await expect(page.getByRole('alert')).toContainText('No connection');
  await expect(page.getByRole('alert')).toContainText(/Last updated .*\(.*\)/);

  await context.setOffline(false);
  await expect(page.getByRole('alert')).toHaveCount(0);
});

test('signing out deletes the kept shots, even with no signal', async ({ page, context }) => {
  await signInByLink(page);
  await appFilesKept(page);
  await context.setOffline(true);
  await openSettings(page);
  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(keyBox(page)).toBeVisible();
  expect(await page.evaluate(() => caches.has('shots-kept'))).toBe(false);

  // The website never heard of it, so the cookie is still there until the next visit.
  await context.setOffline(false);
  await page.reload();
  await expect(keyBox(page)).toBeVisible();
  await expect.poll(async () => (await context.cookies()).length).toBe(0);
});

test('a session the website no longer takes deletes the kept shots', async ({ page, context }) => {
  await signInByLink(page);
  await appFilesKept(page);
  await context.clearCookies();
  await page.reload();

  await expect(keyBox(page)).toBeVisible();
  expect(await page.evaluate(() => caches.has('shots-kept'))).toBe(false);
});

test('the page carries the headers that keep it private', async ({ request }) => {
  const headers = (await request.get('/')).headers();

  expect(headers['x-robots-tag']).toContain('noindex');
  expect(headers['referrer-policy']).toBe('no-referrer');
  expect(headers['x-content-type-options']).toBe('nosniff');
  expect(headers['content-security-policy']).toContain("frame-ancestors 'none'");
  expect(headers['content-security-policy']).not.toContain('unsafe');
});
