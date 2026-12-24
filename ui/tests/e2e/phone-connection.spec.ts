import { test, type Page } from '@playwright/test';
import { expect, gotoApp, KIOSK_VIEWPORTS, openView, resetSession, simulateShot, withControlSocket } from './helpers';

/** The same server under a name that is not the monitor's own, as a phone sees it. */
const AS_A_PHONE = 'http://phone.localhost:5173';
/** An iPhone with Safari's bars showing, which is what a scanned code opens. */
const SAFARI = { width: 390, height: 664 };
const LOST = 'Not connected to the monitor';

async function closePicker(page: Page) {
  const close = page.getByRole('button', { name: 'Close Select club' });
  if (await close.isVisible()) await close.click();
}

/** The app with a way to cut the phone off, and to see each time it connects. */
async function openOnPhone(page: Page) {
  const phone = { cutOff: false, connections: 0, drop: () => {} };
  await page.routeWebSocket(/socket\.io/, (socket) => {
    phone.connections += 1;
    if (phone.cutOff) {
      void socket.close();
      return;
    }
    socket.connectToServer();
    phone.drop = () => void socket.close();
  });
  await page.route(/socket\.io.*transport=polling/, (route) => (phone.cutOff ? route.abort() : route.continue()));
  await page.goto(AS_A_PHONE);
  await expect(page.locator('.panel-header__dot--connected')).toBeVisible();
  await closePicker(page);
  return phone;
}

const wake = (page: Page) => page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));

test.describe('a phone and its connection', () => {
  test.use({ hasTouch: true, viewport: SAFARI });

  test.beforeEach(async () => {
    await withControlSocket(async (socket) => {
      await resetSession(socket);
      await simulateShot(socket);
    });
  });

  test('keeps its shots, says it is cut off, and catches up as soon as it wakes', async ({ page }) => {
    const phone = await openOnPhone(page);
    await openView(page, 'Session');
    await expect(page.locator('.phone-shot')).toHaveCount(1);

    phone.cutOff = true;
    phone.drop();
    await expect(page.getByText(LOST)).toBeVisible({ timeout: 8000 });
    await expect(page.locator('.phone-shot')).toHaveCount(1);

    await withControlSocket((socket) => simulateShot(socket));
    phone.cutOff = false;
    await wake(page);
    await expect(page.locator('.phone-shot')).toHaveCount(2, { timeout: 1500 });
    await expect(page.getByText(LOST)).toBeHidden();
  });

  test('does not save up a tap made while cut off', async ({ page }) => {
    const phone = await openOnPhone(page);
    phone.cutOff = true;
    phone.drop();
    await expect(page.locator('.panel-header__dot--disconnected')).toBeVisible();
    const before = await page.locator('.phone-pill--club').innerText();

    await page.getByRole('button', { name: 'Change club' }).tap();
    await page.getByRole('button', { name: '2i', exact: true }).tap();
    await expect(page.locator('.phone-pill--club')).toHaveText(before);

    phone.cutOff = false;
    await wake(page);
    await expect(page.locator('.panel-header__dot--connected')).toBeVisible();
    await expect(page.locator('.phone-pill--club')).toHaveText(before);
  });

  test('waking with a working connection does not start another', async ({ page }) => {
    const phone = await openOnPhone(page);
    const before = phone.connections;
    const answered = page.waitForEvent('console', (message) => message.text().includes('Session state received'));
    await wake(page);
    await answered;
    expect(phone.connections).toBe(before);
  });

  test('More fits an iPhone with the bars of Safari showing', async ({ page }) => {
    await openOnPhone(page);
    await openView(page, 'More');
    await expect(page.locator('.more__card').last()).toBeInViewport({ ratio: 1 });
    const cutOff = await page
      .locator('.more__card')
      .evaluateAll((cards) => cards.filter((card) => card.scrollHeight > card.clientHeight + 1).length);
    expect(cutOff).toBe(0);
  });
});

for (const viewport of KIOSK_VIEWPORTS) {
  test(`shows its own Wi-Fi's code before the two for the page at ${viewport.width}×${viewport.height}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const url = 'http://10.42.0.1:8080';
    await page.route('**/api/phone-link', (route) =>
      route.fulfill({
        json: {
          available: true,
          port: 8080,
          urls: [{ kind: 'ipv4', host: '10.42.0.1', url }],
          wifi: { ssid: 'OpenFlight', password: 'stand-in' },
        },
      })
    );
    await gotoApp(page);
    await closePicker(page);
    await openView(page, 'Phone');

    const join = page.getByRole('img', { name: 'QR code to join the Wi-Fi OpenFlight' });
    const open = page.getByRole('img', { name: `QR code for ${url}` });
    const mine = page.getByRole('img', { name: 'QR code that makes a phone yours' });
    const codes = [join, mine, open];
    for (const code of codes) {
      await expect(code).toBeInViewport({ ratio: 1 });
      expect((await code.boundingBox())!.width).toBeGreaterThanOrEqual(180);
    }
    // Apart, so a camera takes in one at a time.
    const boxes = await Promise.all(codes.map(async (code) => (await code.boundingBox())!));
    for (const [at, box] of boxes.slice(1).entries()) {
      expect(box.x - (boxes[at].x + boxes[at].width)).toBeGreaterThanOrEqual(60);
    }
    await expect(page.getByText(url, { exact: true })).toBeInViewport({ ratio: 1 });
  });
}
