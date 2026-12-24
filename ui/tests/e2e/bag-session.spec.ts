import { test, type Page } from '@playwright/test';
import {
  expect,
  gotoApp,
  KIOSK_VIEWPORTS,
  resetSession,
  setClub,
  simulateShot,
  withControlSocket,
  openView,
} from './helpers';

const PHONE_PORTRAIT = { width: 390, height: 844 };

/** Eight stored shots with each of ten clubs for the seeded profile, plus two with the lob wedge. */
const CLUBS = ['driver', '3-wood', '5-hybrid', '5-iron', '6-iron', '7-iron', '8-iron', '9-iron', 'pw', 'gw'];
const STORED_SHOTS = [...CLUBS, 'lw'].flatMap((club, place) =>
  Array.from({ length: club === 'lw' ? 2 : 8 }, (_, index) => ({
    // Far above the live shots' numbers, so none can pass for a stored one.
    shot_number: 9000 + place * 10 + index,
    club,
    profile_name: 'Profile 1',
    ball_speed_mph: 140 - place * 6,
    club_speed_mph: 90,
    launch_v_deg: 18,
    launch_h_deg: index - 4,
    carry_yards: 230 - place * 14 - (place > 5 ? 12 : 0) + index,
    source: 'measured',
    launch_source: 'camera',
    ball_speed_source: 'ops243',
    launch_angle_horizontal_source: 'camera',
  }))
);

async function open(page: Page, tab: string, shots: unknown[] = STORED_SHOTS) {
  await page.route('**/api/history', (route) =>
    route.fulfill({
      json: { shots, sessions: [] },
      headers: { 'access-control-allow-origin': '*' },
    })
  );
  await gotoApp(page);
  await page.getByRole('button', { name: 'Close Select club' }).click();
  await openView(page, tab);
}

const fitsSideways = (page: Page) =>
  page.evaluate(() =>
    [document.documentElement, ...document.querySelectorAll('.page, .session-sheet__body')].every(
      (element) => element.scrollWidth <= element.clientWidth + 1
    )
  );

for (const viewport of [...KIOSK_VIEWPORTS, PHONE_PORTRAIT]) {
  test.describe(`bag and session at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    test.beforeEach(async () => {
      await withControlSocket(async (socket) => {
        await resetSession(socket);
        await setClub(socket, '7-iron');
        for (let ball = 0; ball < 3; ball++) await simulateShot(socket);
      });
    });

    test('bag shows the gap, drags without picking, and opens a tapped club', async ({ page }) => {
      await open(page, 'Bag');
      await expect(page.getByText('Widest gap: 26 yds between 7 Iron and 8 Iron.')).toBeVisible();
      await expect(page.locator('.bag__club')).toHaveCount(11);
      expect(await fitsSideways(page)).toBe(true);

      const row = await page.locator('.bag__club').nth(2).boundingBox();
      expect(row!.height).toBeGreaterThanOrEqual(44);
      await page.mouse.move(row!.x + 40, row!.y + 20);
      await page.mouse.down();
      await page.mouse.move(row!.x + 40, row!.y - 80, { steps: 6 });
      await page.mouse.up();
      expect(await page.locator('.page').evaluate((element) => element.scrollTop)).toBeGreaterThan(20);
      await expect(page.locator('.bag__club').nth(2)).toHaveAttribute('aria-pressed', 'false');

      await page.getByRole('button', { name: 'Pitching Wedge', exact: false }).tap();
      await expect(page.getByRole('region', { name: 'Pitching Wedge' })).toContainText('Shots counted: 8.');
      await page.getByRole('button', { name: 'Lob Wedge', exact: false }).tap();
      await expect(page.getByRole('region', { name: 'Lob Wedge' })).toContainText('5 shots are needed');
    });

    test('session, shots and stats all show every saved shot', async ({ page }) => {
      await open(page, 'Session');
      // Simulated balls step aside once real ones are stored.
      await expect(page.getByRole('heading', { name: `Balls saved: ${STORED_SHOTS.length}` })).toBeVisible();
      expect(await fitsSideways(page)).toBe(true);
      await page.getByRole('button', { name: 'Today' }).tap();
      await expect(page.getByText('No balls yet')).toBeVisible();
      await page.getByRole('button', { name: 'All shots' }).tap();
      await expect(page.locator('.session__shot')).toHaveCount(8);

      await openView(page, 'Shots');
      await expect(page.locator('.shots-panel__row')).toHaveCount(STORED_SHOTS.length);
      await openView(page, 'Stats');
      await expect(page.getByRole('button', { name: `All (${STORED_SHOTS.length})` })).toBeVisible();
    });

    test('session opens a ball, deletes it only after a second tap, and recaps without clearing', async ({ page }) => {
      await open(page, 'Session', []);
      const balls = page.locator('.session__shot');
      await expect(balls).toHaveCount(3);

      await balls.first().tap();
      const ball = page.getByRole('dialog', { name: 'Ball 3, 7 Iron' });
      await expect(ball).toBeInViewport({ ratio: 1 });
      expect(await fitsSideways(page)).toBe(true);
      await ball.getByRole('button', { name: 'Delete' }).tap();
      await expect(balls).toHaveCount(3);
      const storedShotsReadAgain = page.waitForRequest('**/api/history');
      await ball.getByRole('button', { name: 'Delete this ball' }).tap();
      await storedShotsReadAgain;
      await expect(ball).toBeHidden();
      await expect(balls).toHaveCount(2);

      await page.getByRole('button', { name: 'Finish session' }).tap();
      const recap = page.getByRole('dialog', { name: 'Balls today: 2' });
      await expect(recap).toBeInViewport({ ratio: 1 });
      await expect(recap).toContainText('Too few balls to say.');
      await recap.getByRole('button', { name: 'Keep hitting' }).tap();
      await expect(balls).toHaveCount(2);
    });
  });
}
