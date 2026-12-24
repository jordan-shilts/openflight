import { test, type Page } from '@playwright/test';
import { BAG_CLUB_IDS, getClubLabel } from '../../src/data/clubs';
import {
  expect,
  gotoApp,
  KIOSK_VIEWPORTS,
  resetSession,
  setClub,
  simulateShot,
  withControlSocket,
  openView,
  textOnEveryPage,
  wholeList,
  waitForEvent,
} from './helpers';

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
  await openView(page, tab);
}

const fitsSideways = (page: Page) =>
  page.evaluate(() =>
    [
      document.documentElement,
      ...document.querySelectorAll('.picture-page, .picture-page__side, .session-sheet__body'),
    ].every((element) => element.scrollWidth <= element.clientWidth + 1)
  );

for (const viewport of KIOSK_VIEWPORTS) {
  test.describe(`bag and session at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    test.beforeEach(async () => {
      await withControlSocket(async (socket) => {
        await resetSession(socket);
        await setClub(socket, '7-iron');
        for (let ball = 0; ball < 3; ball++) await simulateShot(socket);
      });
    });

    test('bag shows the gap and every club, opens a tapped club and says what counted', async ({ page }) => {
      await open(page, 'Bag');
      const tiles = page.locator('.club-tile');
      await expect(tiles).toHaveCount(11);
      for (const tile of await tiles.all()) {
        await expect(tile).toBeInViewport({ ratio: 0.99 });
        expect((await tile.boundingBox())!.height).toBeGreaterThanOrEqual(44);
      }
      expect(await fitsSideways(page)).toBe(true);

      await page.getByRole('button', { name: 'Pitching Wedge', exact: false }).tap();
      await expect(page.getByRole('region', { name: 'Pitching Wedge' })).toContainText(/\d+–\d+ yds/);
      await page.getByRole('button', { name: 'About Bag' }).tap();
      const counted = page.getByRole('dialog', { name: 'Bag' });
      await expect(counted).toBeInViewport({ ratio: 1 });
      await expect(counted).toContainText('Widest gap: 7i to 8i, 26 yds.');
      await expect(counted).toContainText('82 shots saved, all counted.');
      await expect(counted).toContainText('Shots counted: 8.');
      await counted.getByRole('button', { name: 'Close' }).tap();
      await expect(counted).toBeHidden();

      await page.getByRole('button', { name: 'Lob Wedge', exact: false }).tap();
      await expect(page.getByRole('region', { name: 'Lob Wedge' })).toContainText('2 of 5 shots');
    });

    test('bag reaches every club of a full bag with the page buttons, without picking one', async ({ page }) => {
      await open(
        page,
        'Bag',
        BAG_CLUB_IDS.flatMap((club, place) =>
          STORED_SHOTS.slice(0, 5).map((shot, index) => ({
            ...shot,
            shot_number: 9500 + place * 10 + index,
            club,
            carry_yards: 250 - place * 9 + index,
          }))
        )
      );
      const tiles = page.getByRole('group', { name: 'Bag', exact: true });
      const names = await textOnEveryPage(tiles, tiles.locator('.club-tile__name'));
      expect(names).toEqual(BAG_CLUB_IDS.map(getClubLabel));
      await expect(page.getByRole('region', { name: 'Driver' })).toBeVisible();

      await tiles.getByRole('button', { name: 'Lob Wedge', exact: false }).tap();
      await expect(page.getByRole('region', { name: 'Lob Wedge' })).toBeVisible();
    });

    test('a player’s own bag is picked by touch, and Change club offers the same clubs', async ({ page }) => {
      // A player of its own: the next test's reset takes the bag away with them.
      await withControlSocket(async (socket) => {
        const added = waitForEvent(socket, 'profiles');
        socket.emit('add_profile', { name: 'Morgan' });
        await added;
      });
      await open(
        page,
        'Bag',
        STORED_SHOTS.map((shot) => ({ ...shot, profile_name: 'Morgan' }))
      );
      await page.getByRole('button', { name: 'Edit Morgan’s bag' }).tap();
      const editor = page.getByRole('dialog', { name: 'Morgan’s bag' });
      await expect(editor).toBeInViewport({ ratio: 1 });
      for (const club of await editor.locator('.bag-editor button').all()) {
        await expect(club).toBeInViewport({ ratio: 0.99 });
        expect((await club.boundingBox())!.height).toBeGreaterThanOrEqual(44);
      }
      // The clubs already hit start switched on.
      await editor.getByRole('button', { name: '3 Wood' }).tap();
      await editor.getByRole('button', { name: '5 Wood' }).tap();
      await editor.getByRole('button', { name: 'Save' }).tap();
      await expect(editor).toBeHidden();

      const mine = ['DR', '5W', '5H', '5i', '6i', '7i', '8i', '9i', 'PW', '52°', '60°', 'PT'];
      await expect(page.locator('.club-tile__name')).toHaveText(mine);
      expect(await fitsSideways(page)).toBe(true);

      // The club left from before is not in this bag: Live asks for one, once.
      await withControlSocket((socket) => setClub(socket, '4-iron'));
      await openView(page, 'Live');
      const picks = page.locator('.picker-overlay__option');
      await expect(picks).toHaveText(mine);
      for (const pick of await picks.all()) await expect(pick).toBeInViewport({ ratio: 0.99 });
      await page.getByRole('button', { name: /^Close/ }).tap();
      await expect(picks).toHaveCount(0);

      await page.getByRole('button', { name: 'Change club: Pick a club' }).tap();
      await expect(picks).toHaveText(mine);
      await picks.filter({ hasText: '7i' }).tap();
      await expect(page.getByRole('button', { name: 'Change club: 7 Iron' })).toBeVisible();
      await expect(picks).toHaveCount(0);
    });

    test('session, shots and stats all show every saved shot', async ({ page }) => {
      const total = STORED_SHOTS.length;
      await open(page, 'Session');
      // Simulated balls step aside once real ones are stored.
      await expect(page.getByRole('button', { name: `All shots ${total}` })).toHaveAttribute('aria-pressed', 'true');
      expect(await fitsSideways(page)).toBe(true);
      const side = page.locator('.picture-page__side');
      const balls = await side.locator('.session__shot').first().getAttribute('aria-label');
      expect(balls).toContain(`Ball ${total}, `);
      expect(await wholeList(page)).toBe(total);
      await expect(side.getByRole('button', { name: 'Next page' })).toHaveCount(0);
      await expect(side.locator('.session__shot').last()).toHaveAttribute('aria-label', /^Ball 1, /);

      await page.getByRole('button', { name: 'Today 0' }).tap();
      await expect(page.getByText('No balls yet')).toBeVisible();
      await page.getByRole('button', { name: `All shots ${total}` }).tap();
      await expect(page.locator('.session__shot').first()).toHaveAttribute(
        'aria-label',
        new RegExp(`^Ball ${total}, `)
      );

      await openView(page, 'Shots');
      const numbers = await textOnEveryPage(page.locator('.shots-panel'), page.locator('.shots-panel__index'));
      expect(numbers).toEqual(Array.from({ length: total }, (_, index) => String(total - index)));
      await openView(page, 'Stats');
      await expect(page.getByRole('button', { name: `All (${total})` })).toBeVisible();
    });

    test('session goes back from one club’s balls to all clubs with one tap', async ({ page }) => {
      await open(page, 'Session');
      await page.getByRole('button', { name: 'Clubs', exact: true }).tap();
      await page
        .getByRole('group', { name: 'Filter by club' })
        .getByRole('button', { name: /^6 Iron/ })
        .tap();
      await expect(page.getByRole('region', { name: '6 Iron' })).toBeVisible();

      const back = page.locator('.session__back');
      await expect(back).toHaveText('‹ All clubs');
      await expect(back).toBeInViewport({ ratio: 1 });
      expect((await back.boundingBox())!.height).toBeGreaterThanOrEqual(44);
      await back.tap();
      await expect(page.getByRole('region', { name: 'All clubs' })).toBeVisible();
      await expect(back).toBeHidden();
      await expect(page.getByRole('group', { name: 'Filter by club' })).toBeVisible();

      // The switch is there all along, and goes back just as well.
      await page.getByRole('button', { name: /^6 Iron/ }).tap();
      await expect(page.locator('.session__shot')).toHaveCount(8);
      await page.getByRole('button', { name: 'Shots', exact: true }).tap();
      await expect(page.getByRole('region', { name: 'All clubs' })).toBeVisible();
      expect(await page.locator('.session__shot').count()).toBeGreaterThan(8);
    });

    test('a finger drags the session’s list, also when the screen calls it a mouse', async ({ page }) => {
      await open(page, 'Session');
      // The stored shots have arrived, so the list stays put.
      await expect(page.getByRole('button', { name: /^All shots/ })).toHaveAttribute('aria-pressed', 'true');
      const list = page.locator('.session__list');
      const box = (await list.boundingBox())!;
      const x = box.x + box.width / 2;
      await page.mouse.move(x, box.y + box.height - 20);
      await page.mouse.down();
      await page.mouse.move(x, box.y + 20, { steps: 8 });
      await page.mouse.up();
      expect(await list.evaluate((element) => element.scrollTop)).toBeGreaterThan(box.height - 60);
      // Letting go on a ball after a drag is no tap.
      await expect(page.getByRole('dialog')).toHaveCount(0);
    });

    test('an older ball can be deleted, and says so when the monitor could not', async ({ page }) => {
      // The test's monitor has never heard of this ball, so it refuses.
      await open(page, 'Session', [{ ...STORED_SHOTS[0], shot_at: '2026-01-02T12:00:00+00:00' }]);
      await page.getByRole('button', { name: /^All shots/ }).tap();
      await page.locator('.session__shot').last().tap();
      const ball = page.getByRole('dialog');
      await ball.getByRole('button', { name: 'Delete' }).tap();
      const confirm = ball.getByRole('button', { name: 'Delete this ball' });
      await expect(confirm).toBeInViewport({ ratio: 1 });
      await confirm.tap();
      await expect(page.getByText('This ball is still saved. Try again.')).toBeInViewport({ ratio: 1 });
      await expect(page.locator('.session__shot')).toHaveCount(1);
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
      // Left alone, the question goes away and Delete is back: nothing was deleted.
      const confirm = ball.getByRole('button', { name: 'Delete this ball' });
      await expect(confirm).toBeVisible();
      await expect(confirm).toBeHidden({ timeout: 8000 });
      await expect(ball.getByRole('status')).toHaveText('Not deleted');
      await expect(ball.getByRole('status')).toBeInViewport({ ratio: 1 });
      await expect(ball.getByRole('button', { name: 'Delete', exact: true })).toBeInViewport({ ratio: 1 });
      expect(await fitsSideways(page)).toBe(true);
      await expect(balls).toHaveCount(3);
      await ball.getByRole('button', { name: 'Delete', exact: true }).tap();
      const storedShotsReadAgain = page.waitForRequest('**/api/history');
      await ball.getByRole('button', { name: 'Delete this ball' }).tap();
      await storedShotsReadAgain;
      await expect(ball).toBeHidden();
      await expect(balls).toHaveCount(2);

      await page.getByRole('button', { name: 'Finish session' }).tap();
      const recap = page.getByRole('dialog', { name: 'Balls today: 2' });
      await expect(recap).toBeInViewport({ ratio: 1 });
      await expect(recap).toContainText('Needs 5 full balls with 2 clubs');
      await recap.getByRole('button', { name: 'Keep hitting' }).tap();
      await expect(balls).toHaveCount(2);
    });
  });
}
