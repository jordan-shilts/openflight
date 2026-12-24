import { test, type Page } from '@playwright/test';
import { expect, gotoApp, KIOSK_VIEWPORTS, resetSession, setClub, withControlSocket, openView } from './helpers';

const SHOTS_URL = 'http://127.0.0.1:8080/api/shots/measured';

/** A ball the camera and radar both read; simulated shots do not count in practice. */
async function hitBall(page: Page) {
  const response = await page.request.post(SHOTS_URL, {
    data: {
      ball_speed_mph: 60,
      ball_speed_source: 'ops243',
      launch_angle_vertical: 30,
      launch_angle_vertical_source: 'camera',
      launch_angle_horizontal: 1,
      launch_angle_horizontal_source: 'camera',
    },
  });
  expect(response.status()).toBe(201);
}

async function openCard(page: Page, title: string) {
  await gotoApp(page);
  await page.getByRole('button', { name: 'Close Select club' }).click();
  await openView(page, 'Practice');
  await page.locator('.practice__card', { hasText: title }).click();
}

test.beforeEach(async () => {
  await withControlSocket(async (socket) => {
    await resetSession(socket);
    await setClub(socket, '7-iron');
  });
});

/** Each size fills a wedge square of its own: the balls stay on the server, also when a test fails. */
const WEDGE_SQUARES = [
  { nth: 9, name: '60° half' },
  { nth: 10, name: '60° three-quarter' },
  { nth: 11, name: '60° full' },
  { nth: 6, name: '56° half' },
];

for (const [place, viewport] of [...KIOSK_VIEWPORTS, { width: 390, height: 844 }].entries()) {
  const wedge = WEDGE_SQUARES[place];
  test.describe(`practice at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    test('hits a wedge ball on the Shot screen and takes a deleted one out again', async ({ page }) => {
      await openCard(page, 'Wedge chart');
      const square = page.locator('.wedge__square').nth(wedge.nth);
      await square.click();
      const before = await square.getAttribute('aria-label');
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);

      await page.getByRole('button', { name: `Hit ${wedge.name}` }).click();
      await expect(page.locator('.drill-banner')).toContainText('Ball 1 of 3');
      await hitBall(page);
      await expect(page.locator('.shot-view__sentence')).toContainText('Counted.');
      await expect(page.locator('.drill-banner')).toContainText('Ball 2 of 3');

      await page.locator('.drill-banner button').click();
      await expect(square).not.toHaveAttribute('aria-label', before!);

      await openView(page, 'Shots');
      await page.locator('.shots-panel__row-main').first().click();
      await page.getByRole('button', { name: 'Delete' }).click();
      await page.getByRole('button', { name: 'Delete this ball' }).click();
      await openView(page, 'Practice');
      await expect(square).toHaveAttribute('aria-label', before!);
    });
  });
}

for (const viewport of [...KIOSK_VIEWPORTS, { width: 390, height: 844 }]) {
  test.describe(`a target at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    test('is the number that stands out, clear of the last shot', async ({ page }) => {
      await gotoApp(page);
      await hitBall(page);
      await openCard(page, 'Random targets');
      await page.locator('.practice__start').click();
      await expect(page.locator('.drill-banner')).toContainText('yds target');
      await expect(page.locator('.shot-view--old')).toBeVisible();

      const card = (await page.locator('.drill-banner').boundingBox())!;
      const digits = (await page.locator('.shot-view__big .shot-view__digits').boundingBox())!;
      const scene = (await page.locator('.shot-view__scene').boundingBox())!;
      const beside = digits.x + digits.width <= card.x;
      expect(beside || digits.y >= card.y + card.height).toBe(true);
      expect(card.y + card.height).toBeLessThanOrEqual(scene.y + scene.height);
    });
  });
}

test('scores a target ball, and warns before a started game is dropped', async ({ page }) => {
  await openCard(page, 'Random targets');
  await page.getByRole('button', { name: 'Start 10 balls' }).click();
  await expect(page.locator('.drill-banner')).toContainText('Ball 1 of 10');
  await hitBall(page);
  await expect(page.locator('.shot-view__sentence')).toContainText('points.');

  const banner = page.locator('.drill-banner');
  const stop = (await banner.getByRole('button', { name: 'Stop' }).boundingBox())!;
  const underTheFinger = [stop.x + stop.width / 2, stop.y + stop.height / 2] as const;
  await page.mouse.dblclick(...underTheFinger);
  await expect(banner).toContainText('Nothing is saved if you stop now');
  const keep = (await banner.getByRole('button', { name: 'Keep playing' }).boundingBox())!;
  expect(underTheFinger[0]).toBeGreaterThan(keep.x);
  expect(underTheFinger[1]).toBeLessThan(keep.y + keep.height);
  await banner.getByRole('button', { name: 'Yes, stop' }).click();
  await expect(page.getByText('Stopped after 1 ball. Not saved.')).toBeVisible();
});

test('keeps the scoring behind the "i"', async ({ page }) => {
  await openCard(page, 'Random targets');
  await expect(page.getByText('On the flag is 100 points')).toHaveCount(0);
  await page.getByRole('button', { name: 'About Random targets' }).click();
  await expect(page.getByRole('dialog', { name: 'Random targets' })).toContainText('On the flag is 100 points');
});
