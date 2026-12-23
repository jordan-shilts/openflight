import { test, type Page } from '@playwright/test';
import { expect, gotoApp, KIOSK_VIEWPORTS } from './helpers';

/**
 * Setup's live camera picture. The mock server has no swing recorder, so the
 * recorder's two answers are stood in for: a drawn picture, and an aim reading
 * whose ball slides onto the guide as the monitor is moved.
 */
const PHONE_PORTRAIT = { width: 390, height: 844 };

async function openTab(page: Page, label: string) {
  const tab = page.locator('.panel-footer').getByRole('button', { name: label, exact: true });
  await tab.scrollIntoViewIfNeeded();
  await tab.tap();
}

const picture = (ballX: number) =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="400"><rect width="640" height="400" fill="#444"/>` +
  `<rect y="190" width="640" height="210" fill="#5c5c5c"/><circle cx="${ballX}" cy="230" r="7" fill="#fff"/></svg>`;

const reading = (ballX: number) => ({
  status: 'set',
  verdict: ballX === 320 ? 'behind_ball' : 'slide',
  usable: true,
  bump_deg: 0,
  turn_deg: 0,
  turn_direction: 'left',
  scene_match: null,
  target_yaw_deg: null,
  ball_line: { ball_seen: true, used: true, slide_in: 2.6, slide_direction: 'right' },
  swings: { count: 0, needed: 3, median_hla_axis_deg: null, kept: 0 },
  level: { pitch_deg: 0, roll_deg: 0, pitch_change_deg: 0.1, roll_change_deg: 0, calibrated: true },
  view: {
    width: 640,
    height: 400,
    guide: [
      [320, 5],
      [320, 395],
    ],
    line: [
      [ballX, 5],
      [ballX, 395],
    ],
    ball: { x: ballX, y: 230, diameter: 14 },
  },
});

for (const viewport of [...KIOSK_VIEWPORTS, PHONE_PORTRAIT]) {
  test.describe(`live picture at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    test('shows the ball coming onto the line, and stops asking when Setup closes', async ({ page }) => {
      let ballX = 344;
      let pictures = 0;
      await page.route('**/api/camera-aim', (route) => route.fulfill({ json: reading(ballX) }));
      await page.route('**/api/camera/preview.jpg**', (route) => {
        pictures += 1;
        return route.fulfill({ contentType: 'image/svg+xml', body: picture(ballX) });
      });
      await gotoApp(page);
      await page.getByRole('button', { name: 'Close Select club' }).click();
      expect(pictures).toBe(0);
      await openTab(page, 'Setup');

      const card = page.locator('.square-level');
      const image = card.getByRole('img', { name: 'Live camera picture' });
      await expect(image).toBeVisible();
      await expect(card.locator('circle')).toHaveAttribute('cx', '344');
      await expect(card.locator('.aim-picture__hint')).toBeVisible();

      // The whole picture is on screen without scrolling, with the lines exactly over it.
      const frame = await image.boundingBox();
      const overlay = await card.locator('svg').boundingBox();
      if (!frame || !overlay) throw new Error('the picture is not laid out');
      expect(Math.abs(frame.width / frame.height - 1.6)).toBeLessThan(0.02);
      expect(Math.abs(frame.width - overlay.width)).toBeLessThanOrEqual(1);
      expect(Math.abs(frame.height - overlay.height)).toBeLessThanOrEqual(1);
      expect(frame.width).toBeGreaterThanOrEqual(250);
      expect(frame.y + frame.height).toBeLessThanOrEqual(viewport.height);
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth
      );
      expect(overflow).toBe(0);

      ballX = 320;
      await expect(card.locator('.square-level__line--good').first()).toBeVisible();
      await expect(card.locator('circle')).toHaveAttribute('cx', '320');
      await expect(card.locator('.aim-picture__hint')).toHaveCount(0);

      await openTab(page, 'Live');
      await expect(card).toHaveCount(0);
      await page.waitForTimeout(400); // the request in flight, if any
      const after = pictures;
      await page.waitForTimeout(1000);
      expect(pictures).toBe(after);
    });
  });
}
