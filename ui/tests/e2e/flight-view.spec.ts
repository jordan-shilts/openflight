import { test } from '@playwright/test';
import { expect, gotoApp, KIOSK_VIEWPORTS, resetSession, setClub, simulateShot, withControlSocket } from './helpers';

const PHONE_PORTRAIT = { width: 390, height: 844 };

for (const viewport of [...KIOSK_VIEWPORTS, PHONE_PORTRAIT]) {
  test.describe(`flight card at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    test.beforeEach(async () => {
      await withControlSocket(async (socket) => {
        await resetSession(socket);
        await setClub(socket, '7-iron');
        await simulateShot(socket);
      });
    });

    test('shows the side and top views beside the big number, covering nothing', async ({ page }) => {
      await gotoApp(page);

      const card = page.locator('.flight-card');
      const top = page.locator('.flight-card__top');
      await expect(card).toBeVisible();
      await expect(top.getByRole('img')).toHaveAccessibleName(/^Top view of the flight: /);
      // The mock shot has a measured direction, so the strip says where it landed.
      await expect(top.locator('.flight-chart__offline')).toHaveText(/(yds (left|right)|On the target line)$/);
      await expect(card.getByRole('button', { name: 'Replay flight' })).toBeVisible();

      const box = async (selector: string) => {
        const found = await page.locator(selector).boundingBox();
        if (!found) throw new Error(`${selector} is not laid out`);
        return found;
      };
      const cardBox = await box('.flight-card');
      const sideBox = await box('.flight-card__side');
      const topBox = await box('.flight-card__top');
      const factsBox = await box('.flight-card__facts');
      expect(sideBox.height).toBeGreaterThanOrEqual(60);
      expect(topBox.height).toBeLessThan(sideBox.height);
      expect(topBox.width).toBe(sideBox.width);
      expect(Math.abs(topBox.y - (sideBox.y + sideBox.height))).toBeLessThanOrEqual(1);
      expect(factsBox.y + factsBox.height).toBeLessThanOrEqual(cardBox.y + cardBox.height + 1);

      for (const other of ['.shot-view__big', '.shot-view__sentence', '.shot-view__strip', '.panel-header__actions']) {
        const taken = await box(other);
        const apart =
          taken.x + taken.width <= cardBox.x + 1 ||
          cardBox.x + cardBox.width <= taken.x + 1 ||
          taken.y + taken.height <= cardBox.y + 1 ||
          cardBox.y + cardBox.height <= taken.y + 1;
        expect(apart, `${other} is clear of the flight card`).toBe(true);
      }
    });

    test('keeps an alert off the flight and off the buttons', async ({ page }) => {
      await gotoApp(page);
      await page.evaluate(async (path) => {
        const { useRigSetupStore } = await import(/* @vite-ignore */ path);
        useRigSetupStore.setState({ snapshot: { camera_aim: 'moved' } });
      }, '/src/stores/useRigSetupStore.ts');
      const alert = page.locator('.aim-banner');
      await expect(alert).toBeVisible();

      const overlaps = (selector: string) =>
        page.evaluate((name) => {
          const a = document.querySelector('.aim-banner')!.getBoundingClientRect();
          const b = document.querySelector(name)!.getBoundingClientRect();
          return a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
        }, selector);
      expect(await overlaps('.flight-card')).toBe(false);
      expect(await overlaps('.panel-header__actions')).toBe(false);

      await openDataView(page);
      await expect(alert).toBeVisible();
      expect(await overlaps('.panel-header__actions')).toBe(false);
    });
  });
}
