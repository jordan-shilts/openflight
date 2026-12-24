import { test, type Page } from '@playwright/test';
import type { Socket } from 'socket.io-client';
import { BAG_CLUB_IDS } from '../../src/data/clubs';
import {
  aimPicture,
  aimReading,
  expect,
  gotoApp,
  KIOSK_VIEWPORTS,
  openDataView,
  openView,
  resetSession,
  setClub,
  textOnEveryPage,
  wholeList,
  waitForEvent,
  withControlSocket,
} from './helpers';

/** A long day at the range: 64 real balls with 16 clubs for the first player, and seven more players. */
const CLUBS = BAG_CLUB_IDS.slice(0, 16);
const SHOTS_PER_CLUB = 4;
const SHOT_COUNT = CLUBS.length * SHOTS_PER_CLUB;
const OTHER_PLAYERS = [
  'Morgan',
  'Taylor',
  'Parker',
  'Morgan Two',
  'Taylor Two',
  'Parker Two',
  'Parker of the Long Name',
];
/** Rounding at fractional rem sizes; a real overflow is a row, not a pixel. */
const SLACK_PX = 1;

/** Everything that would need scrolling, is cut off, or lies under something else. */
function overflowing(page: Page): Promise<string[]> {
  return page.evaluate((slack) => {
    // The one list that scrolls, by finger: nothing in it is lost, wholeList() gets to its end.
    const LIST = '.session__list';
    const name = (element: Element) => `${element.tagName.toLowerCase()}.${element.getAttribute('class') ?? ''}`;
    const found = new Set<string>();
    /** The box that cuts this off, if any. */
    const cutOffBy = (box: DOMRect, from: HTMLElement): HTMLElement | null => {
      let isFixed = false;
      for (let parent: HTMLElement | null = from; parent; parent = parent.parentElement) {
        const isBody = parent === document.body;
        const { overflow, position } = getComputedStyle(parent);
        // Only the window cuts off a dialog laid over it, wherever its button is.
        const escapes = isFixed;
        isFixed ||= position === 'fixed';
        if (!isBody && (escapes || overflow === 'visible')) continue;
        const edge = isBody
          ? { top: 0, left: 0, right: window.innerWidth, bottom: window.innerHeight }
          : parent.getBoundingClientRect();
        if (
          box.top < edge.top - slack ||
          box.bottom > edge.bottom + slack ||
          box.left < edge.left - slack ||
          box.right > edge.right + slack
        ) {
          return parent;
        }
      }
      return null;
    };
    // Whatever covers the whole screen on purpose; what is behind it is not for pressing.
    const dialogs = document.querySelectorAll<HTMLElement>(
      '[aria-modal="true"], .shot-view__room, .panel-header__status-menu'
    );
    const front = dialogs[dialogs.length - 1] ?? document.body;
    for (const element of document.querySelectorAll<HTMLElement>('body, body *')) {
      const style = getComputedStyle(element);
      if (!element.checkVisibility() || element instanceof SVGElement || element.tagName === 'SELECT') continue;
      const scrolls = /auto|scroll/;
      if (element.closest(LIST) && !element.matches(LIST)) continue;
      if (
        !element.matches(LIST) &&
        scrolls.test(style.overflowY) &&
        element.scrollHeight > element.clientHeight + slack
      ) {
        found.add(`${name(element)} scrolls down by ${element.scrollHeight - element.clientHeight}`);
      }
      if (scrolls.test(style.overflowX) && element.scrollWidth > element.clientWidth + slack) {
        found.add(`${name(element)} scrolls sideways by ${element.scrollWidth - element.clientWidth}`);
      }
      if (element.tagName !== 'BUTTON') continue;
      const box = element.getBoundingClientRect();
      const clip = cutOffBy(box, element);
      if (clip) found.add(`button "${element.textContent}" is cut off by ${name(clip)}`);
      if (!front.contains(element)) continue;
      const top = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
      if (top && !element.contains(top) && !top.contains(element)) {
        found.add(`button "${element.textContent}" lies under ${name(top)}`);
      }
    }
    const texts = document.createTreeWalker(front, NodeFilter.SHOW_TEXT);
    while (texts.nextNode()) {
      const parent = texts.currentNode.parentElement;
      const words = texts.currentNode.textContent?.trim();
      if (
        !parent ||
        !words ||
        parent.closest(`svg, select, [aria-hidden="true"], ${LIST}`) ||
        !parent.checkVisibility()
      )
        continue;
      // Shortened with dots on purpose, or for screen readers only.
      if (getComputedStyle(parent).textOverflow === 'ellipsis' || parent.clientWidth === 1) continue;
      const range = document.createRange();
      range.selectNodeContents(texts.currentNode);
      // A font's box is taller than its letters, by about a fifth above and below.
      const { x, y, width, height } = range.getBoundingClientRect();
      const clip = cutOffBy(new DOMRect(x, y + height / 5, width, height * 0.6), parent);
      if (clip) found.add(`"${words}" is cut off by ${name(clip)}`);
    }
    return [...found];
  }, SLACK_PX);
}

async function openSetupStep(page: Page, name: string) {
  await openView(page, 'Setup');
  await page.locator('.step-tile', { hasText: name }).click();
  await expect(page.locator('.step-tile[aria-current]')).toContainText(name);
}

/** Six finished target games, without hitting sixty balls. */
async function openPlayedGames(page: Page) {
  const balls = Array.from({ length: 10 }, (_, index) => ({
    target_yards: 100 + index * 15,
    carry_yards: 103 + index * 14,
    side_yards: index === 4 ? null : index - 5,
    points: 100 - index * 7,
    club: 'pw',
    shot_number: index,
  }));
  const records = Array.from({ length: 6 }, (_, index) => ({
    id: `game-${index}`,
    profile_id: 'any',
    kind: 'target_game',
    data: { balls: balls.map((ball) => ({ ...ball, points: ball.points - index })), min_yards: 100, max_yards: 235 },
    saved_at: '2026-12-24T10:00:00+00:00',
  }));
  await page.route('**/api/practice/**', (route) => route.fulfill({ json: { records } }));
  await openView(page, 'Practice');
  await page.getByRole('button', { name: /^Random targets/ }).click();
}

const SCREENS: Record<string, (page: Page) => Promise<void>> = {
  Shot: async () => {},
  Data: openDataView,
  'Club picker': (page) => page.getByRole('button', { name: 'Change club' }).click(),
  Practice: (page) => openView(page, 'Practice'),
  'Wedge chart': async (page) => {
    await openView(page, 'Practice');
    await page.getByRole('button', { name: /^Wedge chart/ }).click();
  },
  'Big number': (page) => page.locator('.shot-view__big').click(),
  'Switch player': (page) => page.getByRole('button', { name: 'Switch player' }).click(),
  'System status': (page) => page.getByLabel('Server connected').click(),
  'Random targets': async (page) => {
    await openView(page, 'Practice');
    await page.getByRole('button', { name: /^Random targets/ }).click();
  },
  'Proving run': async (page) => {
    await openView(page, 'Practice');
    await page.getByRole('button', { name: /^Proving run/ }).click();
  },
  'Swing speed training, explained': async (page) => {
    await openView(page, 'Practice');
    await page.getByRole('button', { name: 'About Swing speed training' }).click();
    await expect(page.getByRole('dialog')).toBeVisible();
  },
  'Random targets, the scoring': async (page) => {
    await openView(page, 'Practice');
    await page.getByRole('button', { name: /^Random targets/ }).click();
    await page.getByRole('button', { name: 'About Random targets' }).click();
    await expect(page.getByRole('dialog')).toBeVisible();
  },
  'Random targets, the last game': async (page) => {
    await openPlayedGames(page);
    await expect(page.locator('.targets__facts')).toBeVisible();
  },
  'Random targets, best games': async (page) => {
    await openPlayedGames(page);
    await page.getByRole('button', { name: 'Best games' }).click();
    await expect(page.locator('.targets__game').first()).toBeVisible();
  },
  Bag: (page) => openView(page, 'Bag'),
  'Bag, what counted': async (page) => {
    await openView(page, 'Bag');
    await page.getByRole('button', { name: 'About Bag' }).click();
    await expect(page.getByRole('dialog', { name: 'Bag' })).toBeVisible();
  },
  Session: (page) => openView(page, 'Session'),
  'Bag, picking the clubs': async (page) => {
    await openView(page, 'Bag');
    await page.getByRole('button', { name: /^Edit .* bag$/ }).click();
    await expect(page.locator('.bag-editor')).toBeVisible();
  },
  'Session clubs': async (page) => {
    await openView(page, 'Session');
    await page.getByRole('button', { name: 'Clubs', exact: true }).click();
    await expect(page.getByRole('group', { name: 'Filter by club' })).toBeVisible();
  },
  'Session, one club': async (page) => {
    await openView(page, 'Session');
    await page.getByRole('button', { name: 'Clubs', exact: true }).click();
    await page
      .getByRole('group', { name: 'Filter by club' })
      .getByRole('button', { name: /^Driver/ })
      .click();
    await expect(page.locator('.session__back')).toBeVisible();
  },
  'Session ball': async (page) => {
    await openView(page, 'Session');
    await page.locator('.session__shot').first().click();
    await expect(page.getByRole('dialog', { name: `Ball ${SHOT_COUNT}, ` })).toBeVisible();
  },
  'Session ball, about to delete': async (page) => {
    await openView(page, 'Session');
    await page.locator('.session__shot').first().click();
    await page.getByRole('button', { name: 'Delete' }).click();
    await expect(page.getByRole('button', { name: 'Keep it' })).toBeVisible();
  },
  'Session recap': async (page) => {
    await openView(page, 'Session');
    await page.getByRole('button', { name: 'Finish session' }).click();
    await expect(page.getByRole('dialog', { name: `Balls today: ${SHOT_COUNT}` })).toBeVisible();
  },
  More: (page) => page.locator('.panel-footer__tabs').getByRole('button', { name: 'More' }).click(),
  Troubleshooting: async (page) => {
    await openView(page, 'Troubleshooting');
    await expect(page.locator('.more__trouble')).toBeVisible();
  },
  'Phone link': async (page) => {
    await page.route('**/api/phone-link', (route) =>
      route.fulfill({
        json: {
          available: true,
          port: 8080,
          urls: [
            { kind: 'ipv4', host: '192.168.1.23', url: 'http://192.168.1.23:8080' },
            { kind: 'mdns', host: 'openflight.local', url: 'http://openflight.local:8080' },
          ],
        },
      })
    );
    await openView(page, 'Phone');
    await expect(page.locator('.qr-code')).toHaveCount(2);
  },
  Setup: (page) => openView(page, 'Setup'),
  'Setup with the live picture': async (page) => {
    await page.route('**/api/camera-aim', (route) => route.fulfill({ json: aimReading(344) }));
    await page.route('**/api/camera/preview.jpg**', (route) =>
      route.fulfill({ contentType: 'image/svg+xml', body: aimPicture(344) })
    );
    await openView(page, 'Setup');
    await expect(page.locator('.aim-picture__overlay')).toBeVisible();
  },
  'Setup, a distance in hand': async (page) => {
    await openSetupStep(page, 'Distances');
    await page.locator('.room__number--net button').first().click();
    await expect(page.locator('.stepper')).toBeVisible();
  },
  'Setup, place': (page) => openSetupStep(page, 'Place'),
  'Setup, level': (page) => openSetupStep(page, 'Level'),
  'Setup, distances': (page) => openSetupStep(page, 'Distances'),
  'Setup, straight line': (page) => openSetupStep(page, 'Straight line'),
  'Setup, more about a step': async (page) => {
    await openSetupStep(page, 'Distances');
    await page.getByRole('button', { name: 'About Distances' }).click();
    await expect(page.getByRole('dialog', { name: 'Distances' })).toBeVisible();
  },
  Players: (page) => openView(page, 'Players'),
  'Name keyboard': async (page) => {
    await openView(page, 'Players');
    await page.getByRole('button', { name: 'Add player' }).click();
    await expect(page.getByRole('group', { name: 'Keyboard' })).toBeVisible();
  },
  Shots: (page) => openView(page, 'Shots'),
  'Compare a shot': async (page) => {
    await openView(page, 'Shots');
    await page.locator('.shots-panel__row-main').first().click();
    await page.getByRole('button', { name: 'Compare' }).click();
    await expect(page.locator('.shots-panel__validation')).toBeVisible();
  },
  'Everybody’s shots': async (page) => {
    await openView(page, 'Shots');
    await page.getByRole('button', { name: /^Filter by player/ }).click();
    await page.getByRole('button', { name: /^Everyone, / }).click();
    await expect(page.locator('.shots-panel__cell--player').first()).toBeVisible();
  },
  'Shots, picking a club': async (page) => {
    await openView(page, 'Shots');
    await page.getByRole('button', { name: /^Filter by club/ }).click();
    await expect(page.getByRole('group', { name: 'Filter by club' })).toBeVisible();
  },
  Stats: (page) => openView(page, 'Stats'),
  Leaderboard: async (page) => {
    await openView(page, 'Stats');
    await page.getByRole('button', { name: 'Leaderboard' }).click();
    await expect(page.locator('.stats-leaderboard')).toBeVisible();
  },
  'Clear session dialog': async (page) => {
    await openView(page, 'Stats');
    await page.getByRole('button', { name: 'Clear session' }).click();
    await expect(page.getByRole('dialog')).toBeVisible();
  },
  Club: (page) => openView(page, 'Club'),
  'Club, how it is worked out': async (page) => {
    await openView(page, 'Club');
    await page.getByRole('button', { name: 'About Club' }).click();
    await expect(page.getByRole('dialog', { name: 'Club' })).toBeVisible();
  },
  Camera: (page) => openView(page, 'Camera'),
  Debug: (page) => openView(page, 'Debug'),
  'Debug tuning': async (page) => {
    await openView(page, 'Debug');
    await page.getByRole('button', { name: 'Tuning' }).click();
  },
  Settings: (page) => openView(page, 'Settings'),
  'Shutdown dialog': async (page) => {
    await page.locator('.panel-footer__power').click();
    await expect(page.getByRole('dialog', { name: 'Close OpenFlight?' })).toBeVisible();
  },
};

/** A ball the radar and camera both read, shorter with every club down the bag. */
async function hitBall(place: number, ball: number) {
  const response = await fetch('http://127.0.0.1:8080/api/shots/measured', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({
      ball_speed_mph: 150 - place * 5 + ball,
      ball_speed_source: 'ops243',
      club_speed_mph: 104 - place * 2,
      club_speed_source: 'ops243',
      launch_angle_vertical: 12 + place,
      launch_angle_vertical_source: 'camera',
      launch_angle_horizontal: ball - 1.5,
      launch_angle_horizontal_source: 'camera',
    }),
  });
  expect(response.status).toBe(201);
}

async function profilesAfter(socket: Socket, event: string, payload?: object) {
  const answer = waitForEvent<{ profiles: Array<{ id: string; name: string }> }>(socket, 'profiles');
  socket.emit(event, ...(payload ? [payload] : []));
  return (await answer).profiles;
}

test.beforeAll(async () => {
  await withControlSocket(async (socket) => {
    await resetSession(socket);
    for (const name of OTHER_PLAYERS) {
      await profilesAfter(socket, 'add_profile', { name });
      await hitBall(0, 0);
    }
    const [first] = await profilesAfter(socket, 'get_profiles');
    await profilesAfter(socket, 'set_active_profile', { profile_id: first.id });
    for (const [place, club] of CLUBS.entries()) {
      await setClub(socket, club);
      for (let ball = 0; ball < SHOTS_PER_CLUB; ball += 1) await hitBall(place, ball);
    }
  });
});

test.afterAll(async () => {
  await withControlSocket(resetSession);
});

for (const viewport of KIOSK_VIEWPORTS) {
  test.describe(`at ${viewport.width}×${viewport.height}`, () => {
    test.use({ viewport });
    for (const [name, open] of Object.entries(SCREENS)) {
      test(`${name} fits without scrolling`, async ({ page }) => {
        await gotoApp(page);
        await open(page);
        await page.waitForTimeout(300);
        expect(await overflowing(page)).toEqual([]);
      });
    }

    test('the Session list and the page buttons in Shots reach the last shot, and every player', async ({ page }) => {
      const everyNumber = Array.from({ length: SHOT_COUNT }, (_, index) => String(SHOT_COUNT - index));
      await gotoApp(page);

      await openView(page, 'Session');
      const side = page.locator('.picture-page__side');
      expect(await wholeList(page)).toBe(SHOT_COUNT);
      await expect(side.locator('.session__shot').last()).toHaveAttribute('aria-label', /^Ball 1, Driver/);

      await openView(page, 'Shots');
      const shots = page.locator('.shots-panel');
      expect(await textOnEveryPage(shots, shots.locator('.shots-panel__index'))).toEqual(everyNumber);

      await openView(page, 'Stats');
      await page.getByRole('button', { name: 'Leaderboard' }).click();
      const players = page.locator('.stats-panel__players');
      expect(await textOnEveryPage(players, players.locator('.stats-leaderboard__name'))).toEqual([
        'Profile 1',
        ...OTHER_PLAYERS,
      ]);
    });
  });
}
