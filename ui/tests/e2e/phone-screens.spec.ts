import { test, type Locator, type Page } from '@playwright/test';
import { BAG_CLUB_IDS } from '../../src/data/clubs';
import { expect, openView, resetSession, setClub, simulateShot, withControlSocket } from './helpers';

/** The same server under a name that is not the monitor's own, as a phone sees it. */
const AS_A_PHONE = 'http://phone.localhost:5173';
/** What is left of a small and a usual iPhone with Safari's bars showing. */
const PHONES = {
  'a small phone upright': { width: 375, height: 553 },
  'a phone upright': { width: 390, height: 664 },
  'a small phone sideways': { width: 568, height: 320 },
  'a phone sideways': { width: 750, height: 342 },
};
const FINGER = 44;

const storedShots = (clubs: readonly string[], each: number) =>
  clubs.flatMap((club, place) =>
    Array.from({ length: each }, (_, index) => ({
      shot_number: 9000 + place * 20 + index,
      shot_at: new Date(Date.UTC(2026, 10, 1, 12, place * each + index)).toISOString(),
      club,
      profile_name: 'Profile 1',
      ball_speed_mph: 140 - place * 4,
      club_speed_mph: 90,
      launch_v_deg: 18,
      launch_h_deg: index - 4,
      carry_yards: 240 - place * 9 + index,
      source: 'measured',
      launch_source: 'camera',
      ball_speed_source: 'ops243',
      launch_angle_horizontal_source: 'camera',
    }))
  );

async function open(page: Page, shots: unknown[] = []) {
  await page.route('**/api/history', (route) =>
    route.fulfill({ json: { shots, sessions: [] }, headers: { 'access-control-allow-origin': '*' } })
  );
  await page.goto(AS_A_PHONE);
  await expect(page.locator('.panel-header__dot--connected')).toBeVisible();
}

/** Buttons too small for a finger, by their words. */
const smallButtons = (scope: Locator) =>
  scope.locator('button:visible, select:visible').evaluateAll(
    (all, finger) =>
      all
        .filter((control) => {
          // A listed ball opens from anywhere on its row.
          const { width, height } = (control.closest('.phone-shot') ?? control).getBoundingClientRect();
          return width > 1 && (height < finger - 0.5 || width < finger - 0.5);
        })
        .map((control) => {
          const { width, height } = control.getBoundingClientRect();
          return `${control.getAttribute('aria-label') ?? control.textContent} ${width}×${height}`;
        }),
    FINGER
  );

const slidesSideways = (page: Page) =>
  page.evaluate(() =>
    [document.documentElement, ...document.querySelectorAll('.panel, .phone-page__scroll, .picture-page__side')]
      .filter((element) => element.scrollWidth > element.clientWidth + 1)
      .map((element) => element.className || element.tagName)
  );

for (const [name, viewport] of Object.entries(PHONES)) {
  test.describe(name, () => {
    test.use({ hasTouch: true, viewport });

    test.beforeEach(async () => {
      await withControlSocket(async (socket) => {
        await resetSession(socket);
        await setClub(socket, '7-iron');
        for (let ball = 0; ball < 3; ball++) await simulateShot(socket);
      });
    });

    test('every screen fits its width and has buttons for a finger', async ({ page }) => {
      await open(page, storedShots(['driver', '7-iron', 'pw'], 8));
      for (const view of ['Live', 'Practice', 'Bag', 'Session', 'More', 'Shots', 'Stats', 'Players', 'Settings']) {
        await openView(page, view);
        expect(await slidesSideways(page), view).toEqual([]);
        const strip = view === 'Live' ? await smallButtons(page.locator('.shot-view__strip')) : [];
        // An "i" is a small sign with a full-size area around it, checked on its own.
        const small = (await smallButtons(page.locator('.panel-app')))
          .filter((text) => !/^(About|Info)/.test(text))
          // Held sideways the five numbers share the height of one column; a tap only swaps one with the big one.
          .filter((text) => !(viewport.width > viewport.height && view === 'Live' && strip.includes(text)));
        expect(small, view).toEqual([]);
        for (const tab of await page.locator('.panel-footer__tabs button').all()) {
          await expect(tab).toBeInViewport({ ratio: 1 });
        }
      }
    });

    /** The parts of Live that lie over each other, by their class. */
    const covered = (page: Page) =>
      page.evaluate(() => {
        const names = [
          '.phone-pill',
          '.measuring-banner',
          '.sim-problem',
          '.drill-banner',
          '.shot-view__big',
          '.shot-view__strip',
          '.phone-pill--club',
          '.live-view-toggle',
          '.panel-footer',
        ].filter((selector) => document.querySelector(selector));
        const boxes = names.map((selector) => document.querySelector(selector)!.getBoundingClientRect());
        return names.flatMap((first, at) =>
          names
            .slice(at + 1)
            .filter((_, offset) => {
              const [a, b] = [boxes[at], boxes[at + 1 + offset]];
              return a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
            })
            .map((second) => `${first} and ${second}`)
        );
      });

    test('Live shows the number, the others and the switch without covering one with another', async ({ page }) => {
      await open(page);
      expect(await covered(page)).toEqual([]);
      await page.locator('.live-view-toggle').getByRole('button', { name: 'Data' }).tap();
      await expect(page.locator('.live-panel__grid .metric-card').first()).toBeInViewport({ ratio: 1 });
    });

    test('Live keeps the recorder state, an alert and a drill in sight', async ({ page }) => {
      await open(page);
      // Straight into the stores: the recorder and GSPro have no stand-in here.
      const recorder = (state: string) =>
        page.evaluate(async (state) => {
          const path = '/src/stores/useMeasuringStore.ts';
          const { useMeasuringStore } = await import(/* @vite-ignore */ path);
          useMeasuringStore.setState({ state, recorderSeen: true });
        }, state);
      const banner = page.locator('.measuring-banner');
      const inSight = async (part: Locator) => {
        await expect(part).toBeInViewport({ ratio: 1 });
        const box = (await part.boundingBox())!;
        // The topmost thing in its middle is the part itself, not the picture.
        const onTop = await part.evaluate((element, [x, y]) => element.contains(document.elementFromPoint(x, y)), [
          box.x + box.width / 2,
          box.y + box.height / 2,
        ] as const);
        expect(onTop).toBe(true);
      };
      for (const [state, words] of [
        ['ready', 'Ready'],
        ['no_radar', 'Radar not answering'],
      ]) {
        await recorder(state);
        await expect(banner).toContainText(words, { ignoreCase: true });
        await inSight(banner);
        expect(await covered(page), state).toEqual([]);
      }
      await page.evaluate(async () => {
        const path = '/src/stores/useSimProblemStore.ts';
        const { useSimProblemStore } = await import(/* @vite-ignore */ path);
        const problem = { target: 'gspro', shot_number: 900, club: '7-iron', ball_speed_mph: 119, problem: 'refused' };
        useSimProblemStore.setState({ problems: [problem] });
      });
      await inSight(page.locator('.sim-problem'));
      await inSight(banner);
      expect(await covered(page), 'alert').toEqual([]);

      await recorder('ready');
      await openView(page, 'Practice');
      await page.locator('.practice__card').filter({ hasText: 'Random targets' }).tap();
      await page.locator('.practice__start').tap();
      const drill = page.locator('.drill-banner');
      await inSight(drill);
      await inSight(drill.getByRole('button', { name: 'Stop' }));
      expect(await covered(page), 'drill').toEqual([]);
    });

    test('Bag lists every club of a full bag and opens a tapped one', async ({ page }) => {
      await open(page, storedShots(BAG_CLUB_IDS, 5));
      await openView(page, 'Bag');
      await expect(page.locator('.club-tile')).toHaveCount(BAG_CLUB_IDS.length);
      await page.getByRole('button', { name: 'Lob Wedge', exact: false }).tap();
      await expect(page.getByRole('region', { name: 'Lob Wedge' })).toBeVisible();
      await page.getByRole('button', { name: 'About Bag' }).tap();
      await expect(page.locator('.session-sheet__box').getByRole('button', { name: 'Close' })).toBeInViewport({
        ratio: 1,
      });
    });

    test('Session and Shots reach every saved shot by scrolling', async ({ page }) => {
      const shots = storedShots(['driver', '7-iron', 'pw'], 40);
      await open(page, shots);
      for (const view of ['Session', 'Shots']) {
        await openView(page, view);
        const rows = page.locator('.phone-shot');
        await expect(rows.first()).toBeAttached();
        await expect(async () => {
          await rows.last().scrollIntoViewIfNeeded();
          expect(await rows.count()).toBe(shots.length);
        }).toPass();
        await expect(rows.last().getByRole('button')).toHaveAttribute('aria-label', /\b1\b/);
      }
    });

    test('Session opens a ball, deletes it only after a second tap, and recaps', async ({ page }) => {
      await open(page);
      await openView(page, 'Session');
      const balls = page.locator('.phone-shot');
      await expect(balls).toHaveCount(3);
      await balls.first().getByRole('button').tap();
      const ball = page
        .locator('.session-sheet')
        .getByRole('dialog')
        .or(page.getByRole('dialog', { name: 'Ball 3' }));
      await ball.getByRole('button', { name: 'Delete' }).tap();
      await expect(balls).toHaveCount(3);
      await ball.getByRole('button', { name: 'Delete this ball' }).tap();
      await expect(balls).toHaveCount(2);
      await page.getByRole('button', { name: 'Finish session' }).tap();
      const recap = page.getByRole('dialog', { name: 'Balls today: 2' });
      await expect(recap.getByRole('button', { name: 'Keep hitting' })).toBeInViewport({ ratio: 1 });
      await recap.getByRole('button', { name: 'Keep hitting' }).tap();
      await expect(balls).toHaveCount(2);
    });

    test('a page inside More has a way back', async ({ page }) => {
      await open(page);
      for (const view of ['Shots', 'Settings', 'Setup']) {
        await openView(page, view);
        await page.locator('.phone-back').tap();
        await expect(page.locator('.more__card').first()).toBeVisible();
      }
    });
  });
}

test.describe('turning the phone', () => {
  test.use({ hasTouch: true, viewport: PHONES['a phone upright'] });

  test('moves the tabs to the side and back, on the same screen', async ({ page }) => {
    await withControlSocket(async (socket) => {
      await resetSession(socket);
      await simulateShot(socket);
    });
    await open(page);
    await openView(page, 'Session');
    const tabs = async () => (await page.locator('.panel-footer').boundingBox())!;
    expect((await tabs()).width).toBe(390);
    await page.setViewportSize(PHONES['a phone sideways']);
    await expect.poll(async () => (await tabs()).height).toBe(342);
    await expect(page.locator('.phone-session')).toBeVisible();
    await page.setViewportSize(PHONES['a phone upright']);
    await expect.poll(async () => (await tabs()).width).toBe(390);
  });
});
