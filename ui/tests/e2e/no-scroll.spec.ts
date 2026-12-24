import { test, type Page } from '@playwright/test';
import {
  expect,
  gotoApp,
  KIOSK_VIEWPORTS,
  openDataView,
  openView,
  resetSession,
  setClub,
  simulateShot,
  withControlSocket,
} from './helpers';

const CLUBS = ['driver', '3-wood', '5-wood', '4-iron', '5-iron', '6-iron', '7-iron', '8-iron', '9-iron', 'pw'];
const SHOTS_PER_CLUB = 3;
/** Rounding at fractional rem sizes; a real overflow is a row, not a pixel. */
const SLACK_PX = 1;

/** Everything that would need scrolling, or is cut off so that it can't even be scrolled to. */
function overflowing(page: Page): Promise<string[]> {
  return page.evaluate((slack) => {
    const name = (element: Element) => `${element.tagName.toLowerCase()}.${element.getAttribute('class') ?? ''}`;
    const found = new Set<string>();
    for (const element of document.querySelectorAll<HTMLElement>('body, body *')) {
      const style = getComputedStyle(element);
      if (!element.checkVisibility() || element instanceof SVGElement || element.tagName === 'SELECT') continue;
      const scrolls = /auto|scroll/;
      if (scrolls.test(style.overflowY) && element.scrollHeight > element.clientHeight + slack) {
        found.add(`${name(element)} scrolls down by ${element.scrollHeight - element.clientHeight}`);
      }
      if (scrolls.test(style.overflowX) && element.scrollWidth > element.clientWidth + slack) {
        found.add(`${name(element)} scrolls sideways by ${element.scrollWidth - element.clientWidth}`);
      }
      if (element.tagName !== 'BUTTON') continue;
      const box = element.getBoundingClientRect();
      for (let parent: HTMLElement | null = element; parent; parent = parent.parentElement) {
        const edge =
          parent === document.body
            ? { top: 0, left: 0, right: window.innerWidth, bottom: window.innerHeight }
            : parent.getBoundingClientRect();
        const clips = parent === document.body || getComputedStyle(parent).overflow !== 'visible';
        if (
          clips &&
          (box.top < edge.top - slack ||
            box.bottom > edge.bottom + slack ||
            box.left < edge.left - slack ||
            box.right > edge.right + slack)
        ) {
          found.add(`button "${element.textContent}" is cut off by ${name(parent)}`);
          break;
        }
      }
    }
    return [...found];
  }, SLACK_PX);
}

const SCREENS: Record<string, (page: Page) => Promise<void>> = {
  Shot: async () => {},
  Data: openDataView,
  Flight: async (page) => {
    await openDataView(page);
    await page.locator('.panel-header').getByRole('button', { name: 'Flight', exact: true }).click();
  },
  'Club picker': (page) => page.getByRole('button', { name: 'Change club' }).click(),
  Practice: (page) => openView(page, 'Practice'),
  'Wedge chart': async (page) => {
    await openView(page, 'Practice');
    await page.getByRole('button', { name: /^Wedge chart/ }).click();
  },
  'Random targets': async (page) => {
    await openView(page, 'Practice');
    await page.getByRole('button', { name: /^Random targets/ }).click();
  },
  'Proving run': async (page) => {
    await openView(page, 'Practice');
    await page.getByRole('button', { name: /^Proving run/ }).click();
  },
  Bag: (page) => openView(page, 'Bag'),
  Session: (page) => openView(page, 'Session'),
  More: (page) => page.locator('.panel-footer__tabs').getByRole('button', { name: 'More' }).click(),
  Setup: (page) => openView(page, 'Setup'),
  Profiles: (page) => openView(page, 'Profiles'),
  Shots: (page) => openView(page, 'Shots'),
  Stats: (page) => openView(page, 'Stats'),
  Club: (page) => openView(page, 'Club'),
  Camera: (page) => openView(page, 'Camera'),
  Debug: (page) => openView(page, 'Debug'),
  Settings: (page) => openView(page, 'Units and language'),
};

test.beforeAll(async () => {
  await withControlSocket(async (socket) => {
    await resetSession(socket);
    for (const club of CLUBS) {
      await setClub(socket, club);
      for (let shot = 0; shot < SHOTS_PER_CLUB; shot += 1) await simulateShot(socket);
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
        await page.getByRole('button', { name: 'Close Select club' }).click();
        await open(page);
        await page.waitForTimeout(300);
        expect(await overflowing(page)).toEqual([]);
      });
    }
  });
}
