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

    test('draws both flights from one ground line to one height, covering nothing', async ({ page }) => {
      await gotoApp(page);

      const card = page.locator('.flight-card');
      await expect(card.getByRole('img')).toHaveAccessibleName(/^Side view of the flight: /);
      await expect(card.getByRole('button', { name: 'Replay flight' })).toBeVisible();
      await expect(card.locator('.flight-chart__label')).toHaveText(/^Apex \d+ ft$/);

      const layout = await page.evaluate(() => {
        const box = (selector: string) => {
          const { left, right, top, bottom } = document.querySelector(selector)!.getBoundingClientRect();
          return { left, right, top, bottom };
        };
        const facts = box('.flight-card__facts');
        const line = box('.flight-chart__flight');
        const ground = box('.flight-chart__ground');
        const names = ['.shot-view__big', '.shot-view__sentence', '.shot-view__strip', '.panel-header__actions'];
        const covers = (a: typeof line, b: typeof line) =>
          a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
        const root = document.documentElement;
        return {
          covered: names.filter((name) => covers(facts, box(name)) || covers(line, box(name))),
          startsOnGround: Math.abs(line.bottom - ground.bottom),
          factsUnderGround: facts.top - ground.bottom,
          scrolls: root.scrollWidth > root.clientWidth || root.scrollHeight > root.clientHeight,
        };
      });
      expect(layout.covered).toEqual([]);
      expect(layout.startsOnGround).toBeLessThan(3);
      expect(layout.factsUnderGround).toBeGreaterThanOrEqual(-1);
      expect(layout.scrolls).toBe(false);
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
