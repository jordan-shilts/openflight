import { test } from '@playwright/test';
import { aimPicture, aimReading, expect, gotoApp, KIOSK_VIEWPORTS, openView } from './helpers';

/**
 * Setup's live camera picture. The mock server has no swing recorder, so the
 * recorder's two answers are stood in for: a drawn picture, and an aim reading
 * whose ball slides onto the guide as the monitor is moved.
 */
const PHONE_PORTRAIT = { width: 390, height: 844 };

for (const viewport of [...KIOSK_VIEWPORTS, PHONE_PORTRAIT]) {
  test.describe(`live picture at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    test('shows the ball coming onto the line, and stops asking when Setup closes', async ({ page }) => {
      let ballX = 344;
      let pictures = 0;
      await page.route('**/api/camera-aim', (route) => route.fulfill({ json: aimReading(ballX) }));
      await page.route('**/api/camera/preview.jpg**', (route) => {
        pictures += 1;
        return route.fulfill({ contentType: 'image/svg+xml', body: aimPicture(ballX) });
      });
      await gotoApp(page);
      await page.getByRole('button', { name: 'Close Select club' }).click();
      expect(pictures).toBe(0);
      await openView(page, 'Setup');

      // The ball is off the line, so Setup opens on Aim by itself.
      const card = page.locator('.setup-step--aim');
      const image = card.getByRole('img', { name: 'Live camera picture' });
      await expect(image).toBeVisible();
      await expect(card.locator('circle')).toHaveAttribute('cx', '344');
      const words = card.locator('.setup-step__text');
      await expect(words).toHaveText('Slide it 2.6 in right');
      await expect(card.locator('.setup-step__detail')).toBeVisible();

      // The whole picture is on screen without scrolling, with the lines exactly over it.
      const frame = await image.boundingBox();
      const overlay = await card.locator('.aim-picture__overlay').boundingBox();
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
      await expect(words).toHaveClass(/tone--good/);
      // It stays put when it comes good, and its tile gets the tick.
      await expect(page.locator('.step-tile--done').nth(2)).toHaveAttribute('aria-current', 'step');
      await expect(card.locator('circle')).toHaveAttribute('cx', '320');
      await expect(card.locator('.setup-step__detail')).toHaveCount(0);

      await openView(page, 'Live');
      await expect(card).toHaveCount(0);
      await page.waitForTimeout(400); // the request in flight, if any
      const after = pictures;
      await page.waitForTimeout(1000);
      expect(pictures).toBe(after);
    });

    test('walks through every step, and the aim is not ticked in the dark', async ({ page }) => {
      const dark = { ...aimReading(320), verdict: 'too_dark', view: null };
      await page.route('**/api/camera-aim', (route) => route.fulfill({ json: dark }));
      await page.route('**/api/camera/preview.jpg**', (route) =>
        route.fulfill({ contentType: 'image/svg+xml', body: aimPicture(320) })
      );
      await gotoApp(page);
      await page.getByRole('button', { name: 'Close Select club' }).click();
      await openView(page, 'Setup');

      const tiles = page.locator('.step-tile');
      const words = page.locator('.setup-step__text');
      await expect(words).toHaveText('Too dark');
      await expect(page.locator('.setup-step .tone--good')).toHaveCount(0);
      await expect(tiles.nth(2)).toHaveClass(/step-tile--needs/);

      await tiles.nth(0).click();
      await expect(page.getByRole('group', { name: 'Location' })).toBeVisible();
      for (const name of ['Level', 'Aim', 'Distances', 'Straight line']) {
        await page.getByRole('button', { name: 'Next' }).click();
        await expect(page.locator('.step-tile[aria-current]')).toContainText(name);
      }
      await page.getByRole('button', { name: 'Done', exact: true }).click();
      await expect(page.getByRole('heading', { name: 'Still to do' })).toBeVisible();
      await expect(tiles).toHaveCount(5);
    });
  });
}
