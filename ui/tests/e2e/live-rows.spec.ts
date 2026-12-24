import { test, type APIRequestContext } from '@playwright/test';
import {
  expect,
  gotoApp,
  KIOSK_VIEWPORTS,
  openView,
  resetSession,
  setClub,
  simulateShot,
  withControlSocket,
} from './helpers';

/** What the recorder tells the monitor. */
async function recorderSays(request: APIRequestContext, state: string) {
  const response = await request.post('http://127.0.0.1:8080/api/shots/measuring', { data: { state } });
  expect(response.ok()).toBe(true);
}

test.afterEach(async ({ request }) => {
  await recorderSays(request, 'offline');
});

for (const viewport of [...KIOSK_VIEWPORTS, { width: 390, height: 844 }]) {
  for (const locale of ['en', 'fr', 'es', 'pt']) {
    test(`measuring keeps its words and every button on the screen at ${viewport.width}×${viewport.height} in ${locale}`, async ({
      page,
    }) => {
      await page.setViewportSize(viewport);
      await page.addInitScript((value) => localStorage.setItem('openflight.locale:v1', value), locale);
      await gotoApp(page);
      await recorderSays(page.request, 'measuring');
      await expect(page.locator('.measuring-banner--measuring')).toBeVisible();

      const cutOff = await page.evaluate(() => {
        const row = document.querySelector('.measuring-banner')!.getBoundingClientRect();
        const outside = (selector: string, box: { left: number; right: number; top: number; bottom: number }) =>
          [...document.querySelectorAll(selector)].filter((element) => {
            const { left, right, top, bottom } = element.getBoundingClientRect();
            return left < box.left - 1 || right > box.right + 1 || top < box.top - 1 || bottom > box.bottom + 1;
          });
        const screen = { left: 0, top: 0, right: innerWidth, bottom: innerHeight };
        return [
          ...outside('.panel-header__actions button', screen),
          ...outside('.measuring-banner__label, .measuring-banner__detail', row),
        ].map((element) => element.textContent);
      });
      expect(cutOff).toEqual([]);
    });
  }

  test.describe(`why a swing gave no shot at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    for (const locale of ['en', 'fr', 'es', 'pt']) {
      test(`fits beside the header's buttons in ${locale}`, async ({ page }) => {
        await withControlSocket(async (socket) => {
          await resetSession(socket);
          await setClub(socket, '7-iron');
          await simulateShot(socket);
        });
        await page.addInitScript((value) => localStorage.setItem('openflight.locale:v1', value), locale);
        await gotoApp(page);
        await recorderSays(page.request, 'ready');
        await expect(page.locator('.measuring-banner--ready')).toBeVisible();

        for (const [notice, code] of [
          ['no_ball', 'no_ball_stayed'],
          ['no_ball', 'no_ball_not_seen_leaving'],
          ['no_ball', 'no_ball_not_timed'],
          ['no_ball', 'no_ball_weak_reading'],
          ['failed', 'failed_capture'],
          ['failed', 'failed_analysis'],
          ['failed', 'failed_stuck'],
          ['missed', 'missed_radar_busy'],
        ]) {
          await page.evaluate(
            async ([path, notice, code]) => {
              const { useMeasuringStore } = await import(/* @vite-ignore */ path);
              useMeasuringStore.setState({ notice, noticeReason: { code, text: code }, shotIsOld: true });
            },
            ['/src/stores/useMeasuringStore.ts', notice, code]
          );
          await expect(page.locator('.measuring-banner__notice')).toBeVisible();
          const wrong = await page.evaluate(() => {
            const row = document.querySelector('.measuring-banner')!.getBoundingClientRect();
            const buttons = document.querySelector('.panel-header__actions')!.getBoundingClientRect();
            const words = [...document.querySelectorAll<HTMLElement>('.measuring-banner > span')];
            const boxes = words.map((element) => element.getBoundingClientRect());
            const cover = (a: DOMRect, b: DOMRect) =>
              a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
            return words
              .filter((element, index) => {
                const box = boxes[index];
                return (
                  box.top < row.top - 1 ||
                  box.bottom > row.bottom + 1 ||
                  element.scrollWidth > element.clientWidth + 1 ||
                  cover(box, buttons) ||
                  boxes.some((other, at) => at > index && cover(box, other))
                );
              })
              .map((element) => element.textContent);
          });
          expect(wrong, code).toEqual([]);
        }
      });
    }
  });

  test.describe(`rows over the shot at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    test('leave the big number whole with a missed shot, a waiting shot and a radar fault', async ({ page }) => {
      await withControlSocket(async (socket) => {
        await resetSession(socket);
        await setClub(socket, 'driver');
        await simulateShot(socket);
      });
      await gotoApp(page);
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
        (await style('.measuring-banner__label')).size / 1.25
      );
      await recorderSays(page.request, 'ready');
      await expect(page.locator('.measuring-banner--ready')).toBeVisible();
      expect((await style('.sim-problem')).ground).not.toBe((await style('.measuring-banner--ready')).ground);
      await recorderSays(page.request, 'no_radar');
      await expect(page.locator('.measuring-banner--fault')).toBeVisible();

      const cutOff = await page.evaluate(() => {
        const scene = document.querySelector('.shot-view__scene')!.getBoundingClientRect();
        // Only a phone has the sentence.
        return ['.shot-view__big', '.shot-view__sentence', '.shot-view__replay'].filter((name) => {
          const box = document.querySelector(name)?.getBoundingClientRect();
          if (!box) return false;
          return box.top < scene.top - 1 || box.bottom > scene.bottom + 1 || box.right > scene.right + 1;
        });
      });
      expect(cutOff).toEqual([]);

      await page.locator('.sim-problem').tap();
      await expect(page.locator('.sim-problem')).toContainText('Waiting for GSPro');
      await page.locator('.sim-problem').tap();
      await expect(page.locator('.sim-problem')).toHaveCount(0);
    });

    test('leave the shot whole with a filling card, and keep a dismissal across tabs', async ({ page }) => {
      await withControlSocket(async (socket) => {
        await resetSession(socket);
        await setClub(socket, 'driver');
        await simulateShot(socket);
      });
      await gotoApp(page);
      const line = page.locator('.storage-alert');
      // Whatever room the machine running this has, nothing shows by itself.
      await expect(line).toHaveCount(0);
      await page.evaluate(async (path) => {
        const { useSystemStore } = await import(/* @vite-ignore */ path);
        useSystemStore.getState().setStorageStatus({ low: true, free_gb: 18, swings_left: 1104 });
      }, '/src/stores/useSystemStore.ts');
      await expect(line).toContainText('Room for about 1104 swings');
      await expect(page.locator('.shot-view__scene')).toBeVisible();

      const layout = await page.evaluate(() => {
        const text = document.querySelector('.storage-alert .sim-player__text')!;
        const scene = document.querySelector('.shot-view__scene')!.getBoundingClientRect();
        const big = document.querySelector('.shot-view__big')!.getBoundingClientRect();
        const root = document.documentElement;
        return {
          lines: Math.round(text.getBoundingClientRect().height / parseFloat(getComputedStyle(text).lineHeight)),
          bigWhole: big.top >= scene.top - 1 && big.bottom <= scene.bottom + 1 && big.right <= scene.right + 1,
          scrolls: root.scrollWidth > root.clientWidth || root.scrollHeight > root.clientHeight,
        };
      });
      expect(layout.lines).toBeLessThanOrEqual(viewport.width < 640 ? 2 : 1);
      expect(layout.bigWhole).toBe(true);
      expect(layout.scrolls).toBe(false);

      await line.getByRole('button', { name: 'Dismiss' }).tap();
      await expect(line).toHaveCount(0);
      await openView(page, 'Session');
      await expect(page.locator('.shot-view__scene')).toHaveCount(0);
      await openView(page, 'Live');
      await expect(page.locator('.shot-view__scene')).toBeVisible();
      await expect(line).toHaveCount(0);
    });
  });
}
