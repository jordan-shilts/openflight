import { expect, type Locator, type Page } from '@playwright/test';
import { io, type Socket } from 'socket.io-client';

const UI_URL = 'http://127.0.0.1:5173';
const SOCKET_URL = 'http://127.0.0.1:8080';

function connectSocket(): Promise<Socket> {
  return new Promise((resolve, reject) => {
    const socket = io(SOCKET_URL, {
      transports: ['websocket', 'polling'],
    });

    const onConnect = () => {
      socket.off('connect_error', onError);
      resolve(socket);
    };

    const onError = (error: Error) => {
      socket.off('connect', onConnect);
      socket.close();
      reject(error);
    };

    socket.once('connect', onConnect);
    socket.once('connect_error', onError);
  });
}

export async function withControlSocket<T>(run: (socket: Socket) => Promise<T>): Promise<T> {
  const socket = await connectSocket();

  try {
    return await run(socket);
  } finally {
    socket.close();
  }
}

export async function setClub(socket: Socket, club: string) {
  socket.emit('set_club', { club });
  await waitForEvent(socket, 'club_changed');
}

export async function simulateShot(socket: Socket) {
  socket.emit('simulate_shot');
  return waitForEvent(socket, 'shot');
}

export async function waitForEvent<T>(socket: Socket, event: string, timeoutMs = 5000): Promise<T> {
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => {
      socket.off(event, onEvent);
      reject(new Error(`Timed out waiting for ${event}`));
    }, timeoutMs);

    const onEvent = (payload: T) => {
      clearTimeout(timeout);
      socket.off(event, onEvent);
      resolve(payload);
    };

    socket.on(event, onEvent);
  });
}

/** Roster + shot state the mock server hands back from a `profiles` snapshot. */
interface ProfilesSnapshot {
  profiles: Array<{ id: string; name: string }>;
  active_profile_id: string;
}

/**
 * Resets the shared session between tests: clears every profile's shots, then
 * switches back to the seeded default profile and removes every other profile
 * (the backend keeps state across connections, so profiles added by one test
 * would otherwise leak into the next and collide on name). Removal is refused
 * while a profile still has session rows, so shots must be cleared first.
 */
export async function resetSession(socket: Socket) {
  const snapshotPromise = waitForEvent<ProfilesSnapshot>(socket, 'profiles');
  socket.emit('get_profiles');
  const { profiles } = await snapshotPromise;

  const defaultProfile = profiles.find((profile) => profile.name === 'Profile 1') ?? profiles[0];
  if (!defaultProfile) return;

  for (const profile of profiles) {
    const cleared = waitForEvent(socket, 'session_cleared');
    socket.emit('clear_session', { profile_id: profile.id });
    await cleared;
  }

  if (profiles.length > 1) {
    const activated = waitForEvent(socket, 'profiles');
    socket.emit('set_active_profile', { profile_id: defaultProfile.id });
    await activated;

    for (const profile of profiles) {
      if (profile.id === defaultProfile.id) continue;
      const removed = waitForEvent(socket, 'profiles');
      socket.emit('remove_profile', { profile_id: profile.id });
      await removed;
    }
  }
}

export async function gotoApp(page: Page, path = '/') {
  await page.goto(`${UI_URL}${path}`);
}

/** Opens a screen by name: a footer tab, or a card on the More page. */
export async function openView(page: Page, name: string) {
  const tabs = page.locator('.panel-footer__tabs');
  const tab = tabs.getByRole('button', { name: new RegExp(`^${name}`) });
  if ((await tab.count()) > 0) {
    await tab.click();
    return;
  }
  await tabs.getByRole('button', { name: 'More' }).click();
  const card = (title: string) =>
    page.locator('.more__card').filter({ has: page.locator('.page__title', { hasText: new RegExp(`^${title}`) }) });
  if (name === 'Camera' || name === 'Debug') {
    await card('Troubleshooting').click();
  }
  await card(name).click();
}

/** Turns every page with the page buttons, as a finger would, and returns the text of each item in order. */
export async function textOnEveryPage(scope: Locator, items: Locator): Promise<string[]> {
  const next = scope.getByRole('button', { name: 'Next page' });
  const previous = scope.getByRole('button', { name: 'Previous page' });
  await expect(previous).toBeDisabled();
  const found: string[] = [];
  for (let page = 1; ; page += 1) {
    await expect(scope.locator('.pager__place')).toHaveText(new RegExp(`^Page ${page} of `));
    for (const item of await items.all()) await expect(item).toBeInViewport({ ratio: 0.99 });
    found.push(...(await items.allTextContents()));
    if (await next.isDisabled()) return found;
    await next.click();
  }
}

/** Scrolls the Session page's list to its end; how many balls it then holds. */
export async function wholeList(page: Page): Promise<number> {
  const list = page.locator('.session__list');
  await expect(async () => {
    await list.evaluate((element) => element.scrollTo(0, element.scrollHeight));
    await expect(list.locator('.session__more')).toHaveCount(0, { timeout: 100 });
    await expect(list.locator('.session__shot').last()).toBeInViewport({ ratio: 0.99, timeout: 100 });
  }).toPass();
  return list.locator('.session__shot').count();
}

/** Live opens on the Shot screen; the ten-tile table is one tap away. */
export async function openDataView(page: Page) {
  await page.locator('.live-view-toggle').getByRole('button', { name: 'Data', exact: true }).click();
}

/** Production kiosk sizes the Live grid must fit. */
export const KIOSK_VIEWPORTS = [
  { width: 800, height: 400 },
  { width: 800, height: 480 },
  { width: 1024, height: 600 },
] as const;

/**
 * Widest Live value we format (wedge spin with a thousands separator).
 * Applied after a real shot so units, estimated marks, and captions stay.
 */
export const WIDEST_LIVE_METRIC_VALUE = '10,000';

export async function liveMetricValueFontSizes(page: Page): Promise<number[]> {
  await page.evaluate(() => document.fonts.ready);
  return page
    .locator('.live-panel__grid .metric-card__value')
    .evaluateAll((values) => values.map((value) => parseFloat(getComputedStyle(value).fontSize)));
}

export async function overflowingLiveMetricValues(page: Page): Promise<string[]> {
  await page.evaluate(() => document.fonts.ready);

  return page.locator('.live-panel__grid .metric-card').evaluateAll((cards) => {
    const slop = 2;
    const overflows: string[] = [];

    for (const card of cards) {
      const value = card.querySelector('.metric-card__value');
      const row = card.querySelector('.metric-card__value-row');
      if (!(value instanceof HTMLElement) || !(row instanceof HTMLElement)) {
        continue;
      }

      const cardRect = card.getBoundingClientRect();
      const rowRect = row.getBoundingClientRect();
      const label = card.querySelector('.metric-card__label');
      const meta = card.querySelector('.metric-card__meta');
      const range = document.createRange();
      range.selectNodeContents(value);
      const textRect = range.getBoundingClientRect();
      const unit = card.querySelector('.metric-card__unit');
      const unitOverlapsValue =
        unit instanceof HTMLElement &&
        (() => {
          const unitRange = document.createRange();
          unitRange.selectNodeContents(unit);
          return textRect.right > unitRange.getBoundingClientRect().left + slop;
        })();
      const unitOverflowsCard =
        unit instanceof HTMLElement &&
        (() => {
          const unitRange = document.createRange();
          unitRange.selectNodeContents(unit);
          const unitInk = unitRange.getBoundingClientRect();
          return (
            unitInk.right > cardRect.right + slop ||
            unitInk.left < cardRect.left - slop ||
            unit.scrollWidth > unit.clientWidth + slop
          );
        })();
      const valueOverflowsCard =
        textRect.right > cardRect.right + slop ||
        textRect.left < cardRect.left - slop ||
        textRect.bottom > cardRect.bottom + slop ||
        textRect.top < cardRect.top - slop;
      const rowOverflowsCard = rowRect.right > cardRect.right + slop || row.scrollWidth > row.clientWidth + slop;
      const overlapsLabel = label instanceof HTMLElement && rowRect.top < label.getBoundingClientRect().bottom - slop;
      const overlapsMeta = meta instanceof HTMLElement && rowRect.bottom > meta.getBoundingClientRect().top + slop;

      if (
        valueOverflowsCard ||
        rowOverflowsCard ||
        overlapsLabel ||
        overlapsMeta ||
        unitOverlapsValue ||
        unitOverflowsCard
      ) {
        const labelText = card.querySelector('.metric-card__label')?.textContent?.trim() ?? 'unknown';
        overflows.push(`${labelText} (${value.textContent?.trim() ?? ''})`);
      }
    }

    return overflows;
  });
}

export async function overflowingLiveMetricMetadata(page: Page): Promise<string[]> {
  await page.evaluate(() => document.fonts.ready);

  return page.locator('.live-panel__grid .metric-card').evaluateAll((cards) => {
    const slop = 2;
    const overflows: string[] = [];

    for (const card of cards) {
      const cardRect = card.getBoundingClientRect();
      const meta = card.querySelector('.metric-card__meta');
      if (!(meta instanceof HTMLElement)) {
        continue;
      }

      const overflowingText = [...meta.querySelectorAll('.metric-card__confidence-label')].find((label) => {
        if (!(label instanceof HTMLElement)) {
          return false;
        }
        const range = document.createRange();
        range.selectNodeContents(label);
        const textRects = [...range.getClientRects()];
        return (
          label.scrollWidth > label.clientWidth + slop ||
          textRects.some(
            (rect) =>
              rect.left < cardRect.left - slop ||
              rect.right > cardRect.right + slop ||
              rect.top < cardRect.top - slop ||
              rect.bottom > cardRect.bottom + slop
          )
        );
      });

      if (overflowingText) {
        const labelText = card.querySelector('.metric-card__label')?.textContent?.trim() ?? 'unknown';
        overflows.push(`${labelText} (${overflowingText.textContent?.trim() ?? ''})`);
      }
    }

    return overflows;
  });
}

/** A stand-in for the recorder's camera picture, with the ball at `ballX`. */
export const aimPicture = (ballX: number) =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="400"><rect width="640" height="400" fill="#444"/>` +
  `<rect y="190" width="640" height="210" fill="#5c5c5c"/><circle cx="${ballX}" cy="230" r="7" fill="#fff"/></svg>`;

/** The aim reading that goes with it: lined up when the ball is at 320. */
export const aimReading = (ballX: number) => ({
  status: 'set',
  verdict: ballX === 320 ? 'behind_ball' : 'slide',
  usable: true,
  bump_deg: 0,
  turn_deg: 0,
  turn_direction: 'left',
  scene_match: null,
  target_yaw_deg: null,
  ball_line: { ball_seen: true, used: true, slide_in: 2.6, slide_direction: 'right' },
  swings: { count: 0, needed: 3, median_hla_axis_deg: null, kept: 0 },
  level: { pitch_deg: 0, roll_deg: 0, pitch_change_deg: 0.1, roll_change_deg: 0, calibrated: true },
  view: {
    width: 640,
    height: 400,
    guide: [
      [320, 5],
      [320, 395],
    ],
    line: [
      [ballX, 5],
      [ballX, 395],
    ],
    ball: { x: ballX, y: 230, diameter: 14 },
  },
});

export { expect };
