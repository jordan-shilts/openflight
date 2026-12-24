import { test, type APIRequestContext } from '@playwright/test';
import { expect, gotoApp, KIOSK_VIEWPORTS, resetSession, setClub, simulateShot, withControlSocket } from './helpers';

/** What the recorder tells the monitor. */
async function recorderSays(request: APIRequestContext, state: string) {
  const response = await request.post('http://127.0.0.1:8080/api/shots/measuring', { data: { state } });
  expect(response.ok()).toBe(true);
}

test.afterEach(async ({ request }) => {
  await recorderSays(request, 'offline');
});

for (const viewport of [...KIOSK_VIEWPORTS, { width: 390, height: 844 }]) {
  test.describe(`rows over the shot at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    test('leave the big number whole with a missed shot, a waiting shot and a radar fault', async ({ page }) => {
      await withControlSocket(async (socket) => {
        await resetSession(socket);
        await setClub(socket, 'driver');
        await simulateShot(socket);
      });
      await gotoApp(page);
      await page.getByRole('button', { name: 'Close Select club' }).click();
      await recorderSays(page.request, 'no_radar');
      // No game runs here, so its trouble is put straight into the page's own store.
      await page.evaluate(async (path) => {
        const { useSimProblemStore } = await import(/* @vite-ignore */ path);
        const shot = { target: 'gspro', club: 'driver', ball_speed_mph: 91 };
        const { report } = useSimProblemStore.getState();
        report({ ...shot, shot_number: 1, problem: 'expired' });
        report({ ...shot, shot_number: 2, ball_speed_mph: 92, problem: 'replaced' });
        report({ ...shot, shot_number: 3, ball_speed_mph: 94, problem: 'waiting' });
      }, '/src/stores/useSimProblemStore.ts');

      // One line only: the worst, with a count of what waits behind it.
      await expect(page.locator('.sim-problem')).toHaveCount(1);
      await expect(page.locator('.sim-problem')).toContainText('1 more');
      await expect(page.locator('.measuring-banner--fault')).toContainText('Radar not answering');

      // The state row owns the large type and the color; these lines only add to it.
      const style = (selector: string) =>
        page
          .locator(selector)
          .first()
          .evaluate((element) => {
            const { fontSize, backgroundColor } = getComputedStyle(element);
            return { size: parseFloat(fontSize), ground: backgroundColor };
          });
      expect((await style('.sim-problem__label')).size).toBeLessThan(
        (await style('.measuring-banner__label')).size / 1.5
      );
      await recorderSays(page.request, 'ready');
      await expect(page.locator('.measuring-banner--ready')).toBeVisible();
      expect((await style('.sim-problem')).ground).not.toBe((await style('.measuring-banner--ready')).ground);
      await recorderSays(page.request, 'no_radar');
      await expect(page.locator('.measuring-banner--fault')).toBeVisible();

      const cutOff = await page.evaluate(() => {
        const scene = document.querySelector('.shot-view__scene')!.getBoundingClientRect();
        return ['.shot-view__big', '.shot-view__sentence', '.shot-view__replay'].filter((name) => {
          const box = document.querySelector(name)!.getBoundingClientRect();
          return box.top < scene.top - 1 || box.bottom > scene.bottom + 1 || box.right > scene.right + 1;
        });
      });
      expect(cutOff).toEqual([]);

      await page.locator('.sim-problem').tap();
      await expect(page.locator('.sim-problem')).toContainText('Waiting for GSPro');
      await page.locator('.sim-problem').tap();
      await expect(page.locator('.sim-problem')).toHaveCount(0);
    });
  });
}
