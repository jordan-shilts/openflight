import { test, type Page } from '@playwright/test';
import { expect, gotoApp, KIOSK_VIEWPORTS, openView } from './helpers';

/** Setup's picture of the room: drag a part, or tap it for minus and plus, and take it back. */
const RIG = 'http://127.0.0.1:8080/api/rig-setup';
const INCH = 0.0254;
type Part = 'ball' | 'net' | 'height';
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

const numberOf = (page: Page, part: Part) => page.locator(`.room__number--${part}`);

/** Takes hold of a part well away from its middle, as a thumb would. */
async function drag(page: Page, part: Part, byX: number, byY = 0, release = true) {
  const box = (await page.locator(`.room__grip--${part}`).boundingBox())!;
  const x = part === 'height' ? box.x + 20 : box.x + box.width / 2 + 25;
  const y = part === 'height' ? box.y + box.height / 2 : box.y + box.height - 12;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + byX, y + byY, { steps: 5 });
  if (release) await page.mouse.up();
}

let before: { ball_distance_m: number | null; net_distance_m: number };
test.beforeAll(async () => {
  before = await saved();
});
test.beforeEach(() => save(START));
test.afterAll(async () => {
  await save({ net_distance_m: before.net_distance_m });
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
      await drag(page, 'ball', 40, 0, false);
      expect(posts).toHaveLength(0);
      await expect(numberOf(page, 'ball')).not.toContainText('5 ft 2 in');
      await page.mouse.up();
      await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible();
      expect(posts).toHaveLength(1);
      const { ball_distance_m: moved, net_distance_m: net } = await saved();
      expect(moved).toBeGreaterThan(START.ball_distance_m + INCH);
      expect((moved / INCH) % 1).toBeCloseTo(0, 1);
      expect(net).toBeCloseTo(START.net_distance_m, 4);

      await page.getByRole('button', { name: 'Undo' }).click();
      await expect(numberOf(page, 'ball')).toContainText('5 ft 2 in');
      expect((await saved()).ball_distance_m).toBeCloseTo(START.ball_distance_m, 4);
    });

    test('Undo brings back what the camera learned, and a drag back to the start keeps it', async ({ page }) => {
      // Not a whole inch, as a distance typed in centimetres is.
      await save({ ball_distance_m: 1.58 });
      const needed = async () => (await (await fetch(RIG)).json()).scale_samples_needed;
      for (let swing = await needed(); swing > 0; swing -= 1) {
        await fetch(`${RIG}/observation`, {
          method: 'POST',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ diameter_px: 15 }),
        });
      }
      expect(await needed()).toBe(0);
      await openDistances(page);

      await drag(page, 'ball', 40, 0, false);
      await expect(numberOf(page, 'ball')).toContainText('the camera will relearn');
      await page.mouse.up();
      await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible();
      expect(await needed()).toBe(3);
      await page.getByRole('button', { name: 'Undo' }).click();
      await expect(page.getByRole('button', { name: 'Undo' })).toHaveCount(0);
      expect(await needed()).toBe(0);
      expect((await saved()).ball_distance_m).toBeCloseTo(1.58, 4);

      const box = (await page.locator('.room__grip--ball').boundingBox())!;
      const [x, y] = [box.x + box.width / 2, box.y + box.height - 12];
      await page.mouse.move(x, y);
      await page.mouse.down();
      await page.mouse.move(x + 40, y, { steps: 5 });
      await page.mouse.move(x, y, { steps: 5 });
      await page.mouse.up();
      await expect(page.getByRole('button', { name: 'Undo' })).toHaveCount(0);
      expect(await needed()).toBe(0);
      expect((await saved()).ball_distance_m).toBeCloseTo(1.58, 4);
    });

    test('the radar is dragged up and down in one touch, and its height saved', async ({ page }) => {
      await openDistances(page);
      const height = async () => (await (await fetch(RIG)).json()).radar_height_m;
      const top = async () => Number(await page.locator('.room-picture__radar').getAttribute('cy'));
      const lowest = await top();

      await drag(page, 'height', 0, -30);
      await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible();
      const raised = await height();
      expect(raised).toBeGreaterThan(START.radar_height_m + INCH);
      expect((raised / INCH) % 1).toBeCloseTo(0, 1);
      expect(await top()).toBeLessThan(lowest - 20);

      await page.getByRole('button', { name: 'Undo' }).click();
      await expect(numberOf(page, 'height')).toContainText('6 in');
      expect(await height()).toBeCloseTo(START.radar_height_m, 4);
    });

    test('the net is dragged in one touch, and a tap alone moves nothing', async ({ page }) => {
      await openDistances(page);
      await drag(page, 'net', 4);
      await expect(page.getByRole('group', { name: 'Net distance' })).toBeVisible();
      await expect(page.getByRole('button', { name: 'Undo' })).toHaveCount(0);
      expect((await saved()).net_distance_m).toBeCloseTo(START.net_distance_m, 4);

      await drag(page, 'net', -80);
      await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible();
      expect((await saved()).net_distance_m).toBeLessThan(START.net_distance_m);
    });

    test('a tap on a number brings minus and plus, and turns the net off', async ({ page }) => {
      await openDistances(page);
      await page.getByRole('button', { name: 'Net distance: 14 ft 9 in' }).click();
      await page.getByRole('button', { name: 'Increase Net distance' }).click();
      await expect(page.locator('.stepper__value')).toHaveText('14 ft 10 in');
      await page.getByRole('button', { name: 'Net', exact: true }).click();
      await expect(numberOf(page, 'net')).toContainText('Off');
      // The step's own tile puts it down again.
      await page.locator('.step-tile', { hasText: 'Distances' }).click();
      await expect(page.getByRole('button', { name: 'Net distance: Off' })).toBeVisible();
    });

    test('every button is big enough for a thumb, and none lies on another', async ({ page }) => {
      await openDistances(page);
      for (const part of ['height', 'ball', 'net'] as const) {
        await numberOf(page, part).getByRole('button').first().click();
        const boxes = [];
        for (const button of await page.locator('.setup button').all()) {
          const box = (await button.boundingBox())!;
          expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(44);
          boxes.push(box);
        }
        for (const button of await page.locator('.stepper__button').all()) {
          const { width, height } = (await button.boundingBox())!;
          expect(Math.min(width, height)).toBeGreaterThanOrEqual(55);
        }
        boxes.forEach((a, index) => {
          for (const b of boxes.slice(index + 1)) {
            const apart =
              a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y;
            expect(apart, JSON.stringify([part, a, b])).toBe(true);
          }
        });
      }
    });

    test('a net measured from the ball asks to be measured again', async ({ page }) => {
      await save({ net_distance_m: 81 * INCH });
      await openDistances(page);
      await expect(page.locator('.step-tile[aria-current]')).toContainText('Check the net');
      await expect(page.getByText('Too close. Measure from the monitor').locator('visible=true')).toHaveCount(1);
    });
  });
}
