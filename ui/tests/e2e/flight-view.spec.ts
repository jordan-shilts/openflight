import { test } from '@playwright/test';
import {
  expect,
  gotoApp,
  KIOSK_VIEWPORTS,
  openDataView,
  resetSession,
  setClub,
  simulateShot,
  withControlSocket,
} from './helpers';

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

    test('flies the ball over the range without covering a number', async ({ page }) => {
      await gotoApp(page);

      const card = page.locator('.flight-card');
      await expect(card.getByRole('button', { name: 'Replay flight' })).toBeVisible();
      await expect(page.locator('.shot-view__apex')).toHaveText(/^Apex \d+ ft$/);

      const layout = await page.evaluate(() => {
        const box = (selector: string) => document.querySelector(selector)!.getBoundingClientRect();
        const covers = (a: DOMRect, b: DOMRect) =>
          a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
        const flight = ['.shot-view__apex', '.flight-card'];
        const numbers = ['.shot-view__digits', '.shot-view__strip', '.panel-header__actions', '.panel-footer'];
        const root = document.documentElement;
        return {
          covered: flight.flatMap((name) => numbers.filter((number) => covers(box(name), box(number)))),
          scrolls: root.scrollWidth > root.clientWidth || root.scrollHeight > root.clientHeight,
        };
      });
      expect(layout.covered).toEqual([]);
      expect(layout.scrolls).toBe(false);
    });

    test('replays the flight on the picture and comes to rest on the same line', async ({ page }) => {
      await gotoApp(page);
      const picture = () =>
        page.locator('.shot-view__range canvas').evaluate((canvas: HTMLCanvasElement) => canvas.toDataURL());
      // The shot may still be on its way when the page opens.
      await expect.poll(async () => (await picture()) === (await picture()), { timeout: 8000 }).toBe(true);
      const atRest = await picture();

      await page.getByRole('button', { name: 'Replay flight' }).click();
      await page.waitForTimeout(400);
      expect(await picture()).not.toBe(atRest);
      await expect.poll(picture, { timeout: 8000 }).toBe(atRest);
    });

    test('draws the line at rest at once with reduced motion', async ({ page }) => {
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await gotoApp(page);
      const picture = () =>
        page.locator('.shot-view__range canvas').evaluate((canvas: HTMLCanvasElement) => canvas.toDataURL());
      await page.waitForTimeout(500);
      const atRest = await picture();
      await page.getByRole('button', { name: 'Replay flight' }).click();
      await page.waitForTimeout(300);
      expect(await picture()).toBe(atRest);
    });

    test('turns to the view from above and back with a tap on the flight', async ({ page }) => {
      await gotoApp(page);
      const apex = page.locator('.shot-view__apex');
      await expect(apex).toHaveText(/^Apex/);
      const tapFlight = async () => {
        const scene = (await page.locator('.shot-view__scene').boundingBox())!;
        await page.touchscreen.tap(scene.x + scene.width * 0.72, scene.y + scene.height * 0.68);
      };
      await tapFlight();
      await expect(apex).toHaveText(/(\d+ yds (left|right)|On the target line)$/);
      const layout = await page.evaluate(() => {
        const box = (selector: string) => document.querySelector(selector)!.getBoundingClientRect();
        const label = box('.shot-view__apex');
        // Only a phone has the sentence.
        const covered = [
          '.shot-view__sentence',
          '.shot-view__strip',
          '.panel-header__actions',
          '.flight-card dl',
        ].filter((name) => document.querySelector(name));
        const root = document.documentElement;
        return {
          covered: covered.filter((name) => {
            const b = box(name);
            return label.left < b.right && b.left < label.right && label.top < b.bottom && b.top < label.bottom;
          }),
          inside: label.left >= 0 && label.right <= innerWidth,
          scrolls: root.scrollHeight > root.clientHeight || root.scrollWidth > root.clientWidth,
        };
      });
      expect(layout).toEqual({ covered: [], inside: true, scrolls: false });
      await tapFlight();
      await expect(apex).toHaveText(/^Apex/);

      // The flight's touch area stays off everything else there is to tap.
      const blocked = await page.evaluate(() =>
        [...document.querySelectorAll('.panel button:not(.shot-view__turn-area), .panel-footer button')]
          .filter((button) => {
            const { left, top, width, height } = button.getBoundingClientRect();
            const hit = document.elementFromPoint(left + width / 2, top + height / 2);
            return width > 0 && hit?.classList.contains('shot-view__turn-area');
          })
          .map((button) => button.textContent)
      );
      expect(blocked).toEqual([]);
    });

    test('runs the picture to the bottom of the screen, under the tabs', async ({ page }) => {
      await gotoApp(page);
      const reach = (canvas: string) =>
        page.locator(canvas).evaluate((element) => element.getBoundingClientRect().bottom - innerHeight);

      await expect.poll(() => reach('.shot-view__range canvas')).toBeGreaterThanOrEqual(-1);
      await openDataView(page);
      await expect.poll(() => reach('.empty-range canvas')).toBeGreaterThanOrEqual(-1);
    });

    test('keeps an alert off the buttons on both views', async ({ page }) => {
      await gotoApp(page);
      await page.evaluate(async (path) => {
        const { useSimProblemStore } = await import(/* @vite-ignore */ path);
        useSimProblemStore.setState({
          problems: [{ target: 'gspro', shot_number: 900, club: '7-iron', ball_speed_mph: 119, problem: 'refused' }],
        });
      }, '/src/stores/useSimProblemStore.ts');

      const overlaps = () =>
        page.evaluate(() => {
          const a = document.querySelector('.sim-problem')!.getBoundingClientRect();
          return ['.panel-header__actions', '.shot-view__big', '.live-panel__grid'].filter((name) => {
            const b = document.querySelector(name)?.getBoundingClientRect();
            return b && a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
          });
        });
      await expect(page.locator('.sim-problem')).toBeVisible();
      expect(await overlaps()).toEqual([]);
      await openDataView(page);
      await expect(page.locator('.sim-problem')).toBeVisible();
      expect(await overlaps()).toEqual([]);
    });
  });
}
