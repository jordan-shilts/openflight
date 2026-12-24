import { test, type Page } from '@playwright/test';
import { expect, gotoApp, KIOSK_VIEWPORTS, openView } from './helpers';

/** Setup's picture of the room: tap a part, drag it or use minus and plus, and take it back. */
const RIG = 'http://127.0.0.1:8080/api/rig-setup';
const INCH = 0.0254;
const START = {
  active: 'simulator',
  ball_distance_m: 62 * INCH,
  net_enabled: true,
  net_distance_m: 177 * INCH,
  radar_height_m: 6 * INCH,
};

async function save(change: object) {
  const response = await fetch(RIG, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(change),
  });
  expect(response.status).toBe(200);
}
const saved = async () => (await (await fetch(RIG)).json()).setups.simulator;

async function openDistances(page: Page) {
  await gotoApp(page);
  await openView(page, 'Setup');
  await page.locator('.step-tile', { hasText: 'Distances' }).click();
}

async function drag(page: Page, part: 'ball' | 'net', byPx: number, release = true) {
  const box = (await page.locator(`.room__grip--${part}`).boundingBox())!;
  const x = box.x + box.width / 2;
  const y = box.y + box.height - 12;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + byPx, y, { steps: 5 });
  if (release) await page.mouse.up();
}

let before: { ball_distance_m: number | null };
test.beforeAll(async () => {
  before = await saved();
});
test.beforeEach(() => save(START));
test.afterAll(async () => {
  if (before.ball_distance_m !== null) await save({ ball_distance_m: before.ball_distance_m });
});

for (const viewport of KIOSK_VIEWPORTS) {
  test.describe(`the room at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    test('dragging the ball saves once, on letting go, and Undo puts it back', async ({ page }) => {
      await openDistances(page);
      const posts: string[] = [];
      page.on('request', (request) => {
        if (request.method() === 'POST' && request.url().endsWith('/api/rig-setup')) posts.push(request.postData()!);
      });
      await drag(page, 'ball', 40, false);
      expect(posts).toHaveLength(0);
      await expect(page.locator('.room__tag', { hasText: 'Ball' })).not.toContainText('5 ft 2 in');
      await page.mouse.up();
      await expect(page.getByRole('button', { name: 'Undo' })).toBeEnabled();
      expect(posts).toHaveLength(1);
      const { ball_distance_m: moved, net_distance_m: net } = await saved();
      expect(moved).toBeGreaterThan(START.ball_distance_m + INCH);
      expect((moved / INCH) % 1).toBeCloseTo(0, 1);
      expect(net).toBeCloseTo(START.net_distance_m, 4);

      await page.getByRole('button', { name: 'Undo' }).click();
      await expect(page.locator('.room__tag', { hasText: 'Ball' })).toContainText('5 ft 2 in');
      expect((await saved()).ball_distance_m).toBeCloseTo(START.ball_distance_m, 4);
    });

    test('a part that is not in hand is only picked up, never moved', async ({ page }) => {
      await openDistances(page);
      await drag(page, 'net', -80);
      await expect(page.locator('.room__tag', { hasText: 'Net' })).toHaveAttribute('aria-pressed', 'true');
      expect((await saved()).net_distance_m).toBeCloseTo(START.net_distance_m, 4);

      await drag(page, 'net', -80);
      await expect(page.getByRole('button', { name: 'Undo' })).toBeEnabled();
      expect((await saved()).net_distance_m).toBeLessThan(START.net_distance_m);
    });

    test('a tap on the overview opens that part with minus and plus', async ({ page }) => {
      await gotoApp(page);
      await openView(page, 'Setup');
      await page.locator('.step-tile', { hasText: 'Straight line' }).click();
      await page.getByRole('button', { name: 'Done', exact: true }).click();
      await page.getByRole('button', { name: 'Net distance: 14 ft 9 in' }).click();
      await page.getByRole('button', { name: 'Increase Net distance' }).click();
      await expect(page.locator('.stepper__value')).toHaveText('14 ft 10 in');
      await page.getByRole('button', { name: 'Net', exact: true }).click();
      await expect(page.getByRole('button', { name: 'Net distance: Off' })).toBeVisible();
    });

    test('a net measured from the ball asks to be measured again', async ({ page }) => {
      await save({ net_distance_m: 81 * INCH });
      await openDistances(page);
      await expect(page.locator('.step-tile[aria-current]')).toContainText('Check the net');
      await expect(page.getByText('Net too close. Measure it from the monitor').locator('visible=true')).toHaveCount(1);
    });
  });
}
