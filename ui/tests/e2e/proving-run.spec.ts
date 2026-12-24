import { test, type Page } from '@playwright/test';
import { expect, gotoApp, KIOSK_VIEWPORTS, resetSession, setClub, withControlSocket, openView } from './helpers';

/** A drive the camera and radar both read; simulated shots do not count here. */
async function hitBall(page: Page, ballSpeed = 140) {
  const response = await page.request.post('http://127.0.0.1:8080/api/shots/measured', {
    data: {
      ball_speed_mph: ballSpeed,
      ball_speed_source: 'ops243',
      launch_angle_vertical: 12,
      launch_angle_vertical_source: 'camera',
      launch_angle_horizontal: 1,
      launch_angle_horizontal_source: 'camera',
    },
  });
  expect(response.status()).toBe(201);
}

async function openRun(page: Page) {
  await gotoApp(page);
  await page.getByRole('button', { name: 'Close Select club' }).click();
  await openView(page, 'Practice');
  await page.locator('.practice__card', { hasText: 'Proving run' }).click();
}

/** The run is kept on the server, so an earlier test's unfinished one is replaced. */
async function startRun(page: Page) {
  await expect(page.locator('.proving[aria-busy="false"]')).toBeVisible();
  const unfinished = page.locator('.proving__foot button');
  if ((await unfinished.count()) > 0) {
    await unfinished.click();
    await unfinished.click();
  } else {
    await page.locator('.proving__card .page__button--primary').click();
  }
  await expect(page.locator('.drill-banner')).toContainText('1 of');
}

/** Presses within the settle time after a change are ignored on purpose. */
const settle = (page: Page) => page.waitForTimeout(900);

const banner = (page: Page) => page.locator('.drill-banner');
const position = async (page: Page) => Number(/(\d+) of/.exec((await banner(page).textContent())!)![1]);

const LATE_MS = 10_000;

/** Passes the steps before the first ball, whatever the list starts with, and returns its number. */
async function toFirstBall(page: Page): Promise<number> {
  const waitsForBall = banner(page).getByRole('button', { name: 'It showed nothing' });
  while ((await waitsForBall.count()) === 0) {
    const number = await position(page);
    await settle(page);
    const swing = (await banner(page).getByRole('button', { name: 'Nothing showed' }).count()) > 0;
    await banner(page)
      .getByRole('button', { name: /^(Right|Nothing showed)$/ })
      .click();
    await expect(banner(page)).toContainText(`${number + 1} of`);
    if (swing) {
      // A shot this soon after a practice swing would count as its false hit.
      await page.waitForTimeout(LATE_MS);
    }
  }
  await settle(page);
  return position(page);
}

test.beforeEach(async () => {
  await withControlSocket(async (socket) => {
    await resetSession(socket);
    await setClub(socket, 'driver');
  });
});

for (const viewport of [...KIOSK_VIEWPORTS, { width: 390, height: 844 }]) {
  test.describe(`proving run at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    test('asks about each ball without covering the shot', async ({ page }) => {
      await openRun(page);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
      await startRun(page);
      const number = await toFirstBall(page);
      await hitBall(page);
      const row = banner(page);
      await expect(row.getByRole('button', { name: 'Right' })).toBeVisible();

      const box = (await row.boundingBox())!;
      for (const selector of ['.shot-view__scene', '.shot-view__big', '.shot-view__sentence']) {
        expect((await page.locator(selector).boundingBox())!.y).toBeGreaterThanOrEqual(box.y + box.height - 1);
      }
      await settle(page);
      await row.getByRole('button', { name: 'Right' }).click();
      await expect(row).toContainText(`${number + 1} of`);
    });
  });
}

test('comes back by itself after a reload, with every mark', async ({ page }) => {
  await openRun(page);
  await startRun(page);
  const number = await toFirstBall(page);
  await page.getByRole('button', { name: 'It showed nothing' }).click();
  await expect(banner(page)).toContainText(`${number + 1} of`);

  await page.reload();
  await expect(banner(page)).toContainText(`${number + 1} of`);
  await page.getByRole('button', { name: 'Close Select club' }).click();
  await openView(page, 'Practice');
  await page.locator('.practice__card', { hasText: 'Proving run' }).click();
  await expect(page.getByText('What went wrong')).toBeVisible();
});

test('goes on where it was after the monitor was shut down', async ({ page, browser }) => {
  await openRun(page);
  await startRun(page);
  const number = await toFirstBall(page);

  const next = await browser.newPage();
  await openRun(next);
  await expect(next.locator('.proving__card')).toContainText(`${number} of`);
  await next.getByRole('button', { name: 'Continue' }).click();
  await expect(banner(next)).toContainText(`${number} of`);
  await next.close();
});

test('does not wait for a shot in a step without a swing', async ({ page }) => {
  await openRun(page);
  await startRun(page);
  test.skip((await banner(page).getByRole('button', { name: 'Right' }).count()) === 0, 'The list starts with a ball');
  await hitBall(page);
  await expect(page.locator('.shot-view__sentence')).toContainText('does not count in the run');
  await expect(banner(page)).toContainText('1 of');
  await settle(page);
  await banner(page).getByRole('button', { name: 'Right' }).click();
  await expect(banner(page)).toContainText('2 of');
});

test('keeps a shot that came before the last one was marked', async ({ page }) => {
  await openRun(page);
  await startRun(page);
  await toFirstBall(page);
  await hitBall(page, 140);
  await expect(banner(page).getByRole('button', { name: 'Right' })).toBeVisible();
  await hitBall(page, 143);
  await expect(page.locator('.shot-view')).toContainText('143');

  await openView(page, 'Practice');
  await page.getByRole('button', { name: 'Still to mark 2' }).click();
  const waiting = page.locator('.proving__item', { hasText: 'mph' });
  await expect(waiting.first()).toContainText('140 mph');
  await waiting.first().getByRole('button', { name: 'Right' }).click();
  await expect(waiting.first()).toContainText('143 mph');
});
