import { test } from '@playwright/test';
import { expect, gotoApp, KIOSK_VIEWPORTS, resetSession, setClub, simulateShot, withControlSocket } from './helpers';

const PHONE_PORTRAIT = { width: 390, height: 844 };

/** Twenty stored 7 irons for the seeded profile, spread over a believable range. */
const STORED_SHOTS = Array.from({ length: 20 }, (_, index) => ({
  shot_number: 900 + index,
  club: '7-iron',
  profile_name: 'Profile 1',
  ball_speed_mph: 98 + index * 0.6,
  club_speed_mph: 74 + index * 0.4,
  launch_v_deg: 16 + index * 0.3,
  launch_h_deg: -3 + index * 0.3,
  carry_yards: 130 + index,
  source: 'measured',
  launch_source: 'camera',
  ball_speed_source: 'ops243',
  launch_angle_horizontal_source: 'camera',
}));

async function openLive(page: import('@playwright/test').Page) {
  await page.route('**/api/history', (route) =>
    route.fulfill({
      json: { shots: STORED_SHOTS, sessions: [] },
      headers: { 'access-control-allow-origin': '*' },
    })
  );
  await gotoApp(page);
}

for (const viewport of [...KIOSK_VIEWPORTS, PHONE_PORTRAIT]) {
  test.describe(`shot screen at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    test.beforeEach(async () => {
      await withControlSocket(async (socket) => {
        await resetSession(socket);
        await setClub(socket, '7-iron');
        await simulateShot(socket);
      });
    });

    test('fits the big number, the range and every other number without overlap', async ({ page }) => {
      await openLive(page);

      await expect(page.locator('.shot-view__big')).toContainText('yds carry');
      await expect(page.locator('.shot-view__stat')).toHaveCount(5);
      // A slider for the carry and each number under it but direction and spin; a phone has bars, and a sentence for the carry.
      const phone = viewport === PHONE_PORTRAIT;
      await expect(page.locator('.shot-view__average')).toHaveCount(phone ? 0 : 4);
      await expect(page.locator('.shot-view__usual')).toHaveCount(phone ? 4 : 0);
      await expect(page.locator('.shot-view__sentence')).toHaveCount(phone ? 1 : 0);

      // The widest number the screen can show is a wedge's spin, in any spot.
      await page.locator('.shot-view__stat', { hasText: 'Spin' }).click();
      await expect(page.locator('.shot-view__big')).toContainText('rpm spin');
      await page.locator('.shot-view__stat .shot-view__digits').evaluateAll((all) => {
        for (const digits of all) digits.textContent = '10,000';
      });
      await page.locator('.shot-view__big .shot-view__digits').evaluate((digits) => {
        digits.textContent = '10,000';
      });
      const problems = await page.evaluate(() => {
        const found: string[] = [];
        const tooWide = (element: Element) => element.scrollWidth > element.clientWidth + 1;
        for (const stat of document.querySelectorAll('.shot-view__stat')) {
          if (tooWide(stat)) found.push(`${stat.textContent} does not fit`);
        }
        const scene = document.querySelector('.shot-view__scene')!.getBoundingClientRect();
        for (const name of ['.shot-view__big', '.shot-view__replay']) {
          const box = document.querySelector(name)!.getBoundingClientRect();
          if (box.top < scene.top - 1 || box.bottom > scene.bottom + 1 || box.right > scene.right + 1) {
            found.push(`${name} leaves the scene`);
          }
        }
        const strip = document.querySelector('.shot-view__strip')!.getBoundingClientRect();
        for (const slider of document.querySelectorAll('.shot-view__stat .shot-view__average')) {
          const box = slider.getBoundingClientRect();
          const unit = slider.parentElement!.querySelector('.shot-view__unit')?.getBoundingClientRect();
          if (box.width < 40 || box.right > strip.right + 1) found.push('a slider leaves its column');
          if (unit && unit.right > box.left) found.push('a slider runs into its number');
        }
        if (tooWide(document.documentElement)) found.push('the page scrolls sideways');
        return found;
      });
      expect(problems).toEqual([]);

      await page.locator('.shot-view__big').click();
      const room = page.locator('.shot-view__room .shot-view__digits');
      await room.evaluate((digits) => {
        digits.textContent = '10,000';
      });
      const digits = await room.boundingBox();
      expect(digits!.x).toBeGreaterThanOrEqual(0);
      expect(digits!.x + digits!.width).toBeLessThanOrEqual(viewport.width);
    });

    test('fills the screen with one number and keeps it there for the next shot', async ({ page }) => {
      await openLive(page);
      await page.locator('.shot-view__big').click();

      const room = page.locator('.shot-view__room');
      await expect(room).toBeVisible();
      expect(await room.boundingBox()).toEqual({ x: 0, y: 0, ...viewport });
      const digits = await room.locator('.shot-view__digits').boundingBox();
      expect(digits!.width).toBeLessThanOrEqual(viewport.width);

      await withControlSocket(async (socket) => {
        await simulateShot(socket);
      });
      await expect(page.locator('.shot-view__stat')).toHaveCount(5);
      await expect(room).toBeVisible();

      await room.click();
      await expect(room).toHaveCount(0);
    });
  });
}

test.describe('shot screen', () => {
  test.use({ viewport: { width: 1024, height: 600 } });

  test('swaps a tapped number into the big spot and remembers it', async ({ page }) => {
    await withControlSocket(async (socket) => {
      await resetSession(socket);
      await setClub(socket, '7-iron');
      await simulateShot(socket);
    });
    await openLive(page);

    await page.locator('.shot-view__stat', { hasText: 'Club speed' }).click();

    await expect(page.locator('.shot-view__big')).toContainText('mph club speed');
    const tiles = page.locator('.shot-view__stat');
    await expect(tiles.first()).toContainText('Ball speed');
    await expect(tiles.nth(1)).toContainText('Carry');

    // A bounce of the same tap does not swap them back.
    await page.waitForTimeout(450);
    await tiles.nth(2).dblclick();
    await expect(page.locator('.shot-view__big')).toContainText('launch');
    await expect(tiles.nth(1)).toContainText('Carry');
    await expect(tiles.nth(2)).toContainText('Club speed');
    await page.waitForTimeout(450);
    await tiles.nth(2).click();

    await page.reload();
    await expect(page.locator('.shot-view__big')).toContainText('mph club speed');
  });

  test('still shows the shot when the stored shots cannot be read', async ({ page }) => {
    await withControlSocket(async (socket) => {
      await resetSession(socket);
      await simulateShot(socket);
    });
    await page.route('**/api/history', (route) => route.fulfill({ status: 500, body: 'no' }));
    await gotoApp(page);

    await expect(page.locator('.shot-view__stat')).toHaveCount(5);
    await expect(page.locator('.shot-view__average')).toHaveCount(0);
  });
});

test.describe('the top bar and the reasons', () => {
  for (const viewport of KIOSK_VIEWPORTS) {
    test(`keep one line and explain on a tap at ${viewport.width}×${viewport.height}`, async ({ page }) => {
      await page.setViewportSize(viewport);
      await withControlSocket(async (socket) => {
        await resetSession(socket);
        await setClub(socket, '7-iron');
        await simulateShot(socket);
      });
      await openLive(page);
      const measuring = (state: object) =>
        page.evaluate(async (next) => {
          const path = '/src/stores/useMeasuringStore.ts';
          (await import(/* @vite-ignore */ path)).useMeasuringStore.setState({ recorderSeen: true, ...next });
        }, state);
      const line = (selector: string) =>
        page.locator(selector).evaluate((element) => {
          const { top, bottom } = element.getBoundingClientRect();
          return [Math.round(top), Math.round(bottom)];
        });
      const club = page.getByRole('button', { name: 'Change club: 7 Iron' });
      for (const state of [
        { state: 'ready' },
        { state: 'measuring', expectedS: 60 },
        { state: 'ready', tiRadar: 'needs_reset', notice: 'no_ball' },
      ]) {
        await measuring(state);
        await expect(club).toContainText('7 Iron');
        const buttons = await line('.live-view-toggle');
        expect(await line('.panel-header__actions > .panel-action--primary')).toEqual(buttons);
        expect(await line('.measuring-banner')).toEqual(buttons);
      }
      const spilled = await page.locator('.measuring-banner').evaluate((row) => {
        const box = row.getBoundingClientRect();
        return [...row.children].filter((child) => {
          const { top, right, bottom } = child.getBoundingClientRect();
          return top < box.top - 1 || bottom > box.bottom + 1 || right > box.right;
        }).length;
      });
      expect(spilled).toBe(0);

      await page.evaluate(async () => {
        const path = '/src/stores/useShotStore.ts';
        const { useShotStore } = await import(/* @vite-ignore */ path);
        const { shots } = useShotStore.getState();
        useShotStore.setState({
          shots: [
            {
              ...shots.at(-1),
              // Not a simulated shot, which has no reasons to give.
              mode: 'rolling-buffer',
              angle_source: 'camera',
              launch_angle_vertical_source: 'camera',
              ball_speed_source: 'unsure',
              club_speed_mph: null,
            },
          ],
        });
      });
      await expect(page.locator('.shot-view__unsure')).toBeVisible();
      await expect(page.locator('.shot-view__why, .shot-view__reason')).toHaveCount(0);
      await page.locator('.shot-view__stat', { hasText: 'Club speed' }).click();
      await expect(page.locator('.shot-view__why')).toHaveCount(1);
      await page.locator('.shot-view__big').click();
      await expect(page.locator('.shot-view__reason')).toContainText('not sent to the game');
      await expect(page.locator('.shot-view__reason')).toBeInViewport({ ratio: 1 });
    });
  }
});
