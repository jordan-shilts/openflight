import { test, type Page } from '@playwright/test';
import { expect, gotoApp, KIOSK_VIEWPORTS, resetSession, setClub, withControlSocket } from './helpers';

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
  await page.locator('.panel-footer').getByRole('button', { name: 'Practice' }).click();
  await page.locator('.practice__card', { hasText: 'Proving run' }).click();
}

/** The run is kept on the server, so an earlier test's unfinished one is replaced. */
async function startRun(page: Page) {
  await expect(page.locator('.proving[aria-busy="false"]')).toBeVisible();
  const again = page.getByRole('button', { name: 'Start a new run' });
  if ((await again.count()) > 0) {
    await again.click();
    await page.locator('.proving__foot button').click();
  } else {
    await page.getByRole('button', { name: 'Start', exact: true }).click();
  }
  await expect(page.locator('.drill-banner')).toContainText('Ball 1 of');
}

/** Presses within the settle time after a change are ignored on purpose. */
const settle = (page: Page) => page.waitForTimeout(900);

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
      await hitBall(page);
      const banner = page.locator('.drill-banner');
      await expect(banner.getByRole('button', { name: 'Right' })).toBeVisible();

      const row = (await banner.boundingBox())!;
      for (const selector of ['.shot-view__scene', '.shot-view__big', '.shot-view__sentence']) {
        expect((await page.locator(selector).boundingBox())!.y).toBeGreaterThanOrEqual(row.y + row.height - 1);
      }
      await settle(page);
      await banner.getByRole('button', { name: 'Right' }).click();
      await expect(banner).toContainText('Ball 2 of');
    });
  });
}

test('goes on where it was after the page is opened again', async ({ page }) => {
  await openRun(page);
  await startRun(page);
  await settle(page);
  await page.getByRole('button', { name: 'It showed nothing' }).click();
  await expect(page.locator('.drill-banner')).toContainText('Ball 2 of');

  await openRun(page);
  await expect(page.locator('.proving__card')).toContainText('Ball 2 of');
  await expect(page.getByText('What went wrong')).toBeVisible();
  await page.getByRole('button', { name: 'Continue' }).click();
  await expect(page.locator('.drill-banner')).toContainText('Ball 2 of');
});

test('keeps a shot that came before the last one was marked', async ({ page }) => {
  await openRun(page);
  await startRun(page);
  await hitBall(page, 140);
  await expect(page.locator('.drill-banner').getByRole('button', { name: 'Right' })).toBeVisible();
  await hitBall(page, 143);
  await expect(page.locator('.drill-banner')).toContainText('Ball 2 of');

  await page.locator('.panel-footer').getByRole('button', { name: 'Practice' }).click();
  await expect(page.locator('.proving__item').first()).toContainText('140 mph');
  await page.locator('.proving__item').first().getByRole('button', { name: 'Right' }).click();
  await expect(page.locator('.proving__item').first()).toContainText('143 mph');
});
