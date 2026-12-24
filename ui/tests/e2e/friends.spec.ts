import { createServer, request as httpRequest, type Server } from 'node:http';
import { connect, type AddressInfo } from 'node:net';
import { test, type Browser, type Page } from '@playwright/test';
import { io, type Socket } from 'socket.io-client';
import { expect, gotoApp, KIOSK_VIEWPORTS, openView, resetSession, waitForEvent, withControlSocket } from './helpers';

const MONITOR = 8080;
const PAGES = 5173;

/**
 * The monitor as phones on the Wi-Fi see it: page and server at one address.
 * Everything here runs on one computer, so the server is told of a phone by the
 * header a proxy adds; without it each caller would be the monitor's own screen.
 */
function wifi(): Server {
  const toMonitor = (path = '') => /^\/(api|socket\.io)\//.test(path);
  const server = createServer((asked, answer) => {
    const monitor = toMonitor(asked.url);
    const headers = monitor ? { ...asked.headers, 'x-forwarded-for': '192.168.1.50' } : asked.headers;
    const port = monitor ? MONITOR : PAGES;
    const passed = httpRequest({ host: '127.0.0.1', port, path: asked.url, method: asked.method, headers }, (reply) => {
      answer.writeHead(reply.statusCode ?? 502, reply.headers);
      reply.pipe(answer);
    });
    passed.on('error', () => answer.destroy());
    asked.pipe(passed);
  });
  server.on('upgrade', (asked, phone, head) => {
    const monitor = toMonitor(asked.url);
    const passed = connect(monitor ? MONITOR : PAGES, '127.0.0.1', () => {
      const lines = asked.rawHeaders.flatMap((name, at, all) => (at % 2 ? [] : [`${name}: ${all[at + 1]}`]));
      if (monitor) lines.push('X-Forwarded-For: 192.168.1.50');
      passed.write(`GET ${asked.url} HTTP/1.1\r\n${lines.join('\r\n')}\r\n\r\n`);
      passed.write(head);
      passed.pipe(phone).pipe(passed);
    });
    passed.on('error', () => phone.destroy());
    phone.on('error', () => passed.destroy());
  });
  return server;
}

let server: Server;
let address: string;

test.beforeAll(async () => {
  server = wifi();
  await new Promise<void>((ready) => server.listen(0, '127.0.0.1', ready));
  address = `http://phone.localhost:${(server.address() as AddressInfo).port}`;
});

test.afterAll(() => {
  server.closeAllConnections();
  server.close();
});

test.beforeEach(() => withControlSocket((socket) => resetSession(socket)));

async function closePicker(page: Page) {
  const close = page.getByRole('button', { name: 'Close Select club' });
  if (await close.isVisible()) await close.click();
}

async function openPhone(browser: Browser, url = address) {
  const context = await browser.newContext({ hasTouch: true, viewport: { width: 390, height: 664 } });
  const page = await context.newPage();
  const roles: boolean[] = [];
  page.on('websocket', (socket) =>
    socket.on('framereceived', ({ payload }) => {
      const role = /\["access",\{"owner":(true|false)[^}]*\}\]/.exec(String(payload));
      if (role) roles.push(role[1] === 'true');
    })
  );
  await page.goto(url);
  await expect.poll(() => roles.length).toBeGreaterThan(0);
  await closePicker(page);
  return { context, page, roles };
}

/** The pairing screen on the monitor, for a phone at the address above. */
async function openPairing(page: Page) {
  await page.route('**/api/phone-link', (route) =>
    route.fulfill({ json: { available: true, port: 8080, urls: [{ kind: 'ipv4', host: 'phone', url: address }] } })
  );
  await gotoApp(page);
  await closePicker(page);
  await openView(page, 'Phone');
  await expect(page.getByRole('img', { name: 'QR code that makes a phone yours' })).toBeVisible();
}

test('two friends and the monitor always show the same club', async ({ page, browser }) => {
  await gotoApp(page);
  await closePicker(page);
  const phones = [await openPhone(browser), await openPhone(browser)];
  expect(phones.map((phone) => phone.roles.at(-1))).toEqual([false, false]);

  // Node does not know names under localhost, as a browser does.
  const friend: Socket = io(address.replace('phone.localhost', '127.0.0.1'), { transports: ['websocket'] });
  await waitForEvent(friend, 'access');
  friend.emit('set_club', { club: '7-iron' });
  for (const screen of [page, ...phones.map((phone) => phone.page)]) {
    await expect(screen.getByText('7 Iron').first()).toBeVisible();
  }

  const refused = waitForEvent(friend, 'not_allowed');
  friend.emit('simulate_shot');
  expect(await refused).toEqual({ event: 'simulate_shot' });
  friend.close();
  for (const phone of phones) await phone.context.close();
});

test('the owner pairs a phone once, and forgets it again', async ({ page, browser }) => {
  await openPairing(page);
  const link = await page.locator('.phone-link__link').first().innerText();

  const mine = await openPhone(browser, link);
  await expect(mine.page.getByText('This is your phone now')).toBeVisible();
  await expect.poll(() => mine.roles.at(-1)).toBe(true);
  expect(mine.page.url()).toBe(`${address}/`);
  const [cookie] = await mine.context.cookies(address);
  expect(cookie).toMatchObject({ name: 'openflight_owner', httpOnly: true, sameSite: 'Strict' });

  // Opened again another day, it is still the owner's.
  await mine.page.reload();
  await expect.poll(() => mine.roles.at(-1)).toBe(true);

  const late = await openPhone(browser, link);
  await expect(late.page.getByText('That code did not work')).toBeVisible();
  expect(late.roles.at(-1)).toBe(false);

  // The monitor counts it, shows a fresh code, and can forget it while it is connected.
  await expect(page.getByText('Your phones: 1')).toBeVisible({ timeout: 8000 });
  expect(await page.locator('.phone-link__link').first().innerText()).not.toBe(link);
  await page.getByRole('button', { name: 'Forget all phones' }).click();
  await expect(page.getByText('Your phones: 1')).toBeHidden();
  await expect.poll(() => mine.roles.at(-1)).toBe(false);
  await mine.context.close();
  await late.context.close();
});

test('one scan also signs the phone in to the private website', async ({ page, browser }) => {
  await openPairing(page);
  const link = await page.locator('.phone-link__link').first().innerText();
  const context = await browser.newContext({ hasTouch: true, viewport: { width: 390, height: 664 } });
  const phone = await context.newPage();
  await phone.route('**/api/my-phone/site', (route) =>
    route.fulfill({ json: { url: 'https://shots.example/#phone=abc' } })
  );
  await phone.route('https://shots.example/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: '<h1>The website</h1>' })
  );

  await phone.goto(link);
  await expect(phone.getByText('The website')).toBeVisible();
  expect(phone.url()).toBe(`https://shots.example/#phone=abc&home=${encodeURIComponent(address)}`);
  // Paired at home as well.
  expect(await context.cookies(address)).toHaveLength(1);
  await context.close();
});

for (const viewport of KIOSK_VIEWPORTS) {
  test(`the pairing screen fits at ${viewport.width}×${viewport.height}`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await page.route('**/api/my-phone/code', (route) =>
      route.fulfill({ json: { code: 'ABCD2345', expires_in_s: 300, count: 2 } })
    );
    await openPairing(page);

    const code = page.getByRole('img', { name: 'QR code that makes a phone yours' });
    const friends = page.getByRole('img', { name: `QR code for ${address}` });
    const mine = (await code.boundingBox())!;
    expect((await friends.boundingBox())!.x - (mine.x + mine.width)).toBeGreaterThanOrEqual(80);
    expect((await code.boundingBox())!.width).toBeGreaterThanOrEqual(180);
    for (const part of [
      code,
      friends,
      page.getByText('Your phone', { exact: true }),
      page.getByText("A friend's phone"),
      page.locator('.phone-link__link').first(),
      page.getByRole('button', { name: 'Forget all phones' }),
      page.getByRole('button', { name: 'Close Open on your phone' }),
    ]) {
      await expect(part).toBeInViewport({ ratio: 1 });
    }
    await page.screenshot({ path: test.info().outputPath('pairing.png') });
  });
}
