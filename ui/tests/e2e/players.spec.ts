import { test, type Page } from '@playwright/test';
import type { Socket } from 'socket.io-client';
import { MAX_PROFILES } from '../../src/types/profile';
import {
  expect,
  gotoApp,
  openDataView,
  KIOSK_VIEWPORTS,
  overflowingLiveMetricMetadata,
  overflowingLiveMetricValues,
  resetSession,
  setClub,
  simulateShot,
  waitForEvent,
  withControlSocket,
  openView,
  textOnEveryPage,
} from './helpers';

interface ProfilesSnapshot {
  profiles: Array<{ id: string; name: string }>;
  active_profile_id: string;
}

async function dismissPicker(page: Page) {
  await page.getByRole('button', { name: 'Close Select club' }).click();
}

/** The server makes a new profile active, as the UI's add dialog does. */
async function addProfile(socket: Socket, name: string): Promise<ProfilesSnapshot> {
  const snapshot = waitForEvent<ProfilesSnapshot>(socket, 'profiles');
  socket.emit('add_profile', { name });
  return snapshot;
}

async function activate(socket: Socket, name: string) {
  const current = waitForEvent<ProfilesSnapshot>(socket, 'profiles');
  socket.emit('get_profiles');
  const { profiles } = await current;
  const target = profiles.find((profile) => profile.name === name);
  expect(target).toBeTruthy();

  const switched = waitForEvent<ProfilesSnapshot>(socket, 'profiles');
  socket.emit('set_active_profile', { profile_id: target!.id });
  await switched;
}

test.beforeEach(async () => {
  await withControlSocket(async (socket) => {
    await resetSession(socket);
    await setClub(socket, 'driver');
  });
});

const switchButton = (page: Page) =>
  page.locator('.panel-header').getByRole('button', { name: 'Switch profile', exact: true });
const savingAs = (page: Page) => page.locator('.panel-header__subtitle');

/** Opens the player picker from the Live header. */
async function openPlayers(page: Page) {
  await switchButton(page).click();
  const picker = page.getByRole('dialog', { name: 'Switch profile' });
  await expect(picker).toBeVisible();
  return picker;
}

test.describe('switching players', () => {
  test.use({ viewport: { width: 1024, height: 600 } });

  test('is not offered with a single profile', async ({ page }) => {
    await withControlSocket(async (socket) => {
      await simulateShot(socket);
    });

    await gotoApp(page);
    await dismissPicker(page);

    await openDataView(page);
    await expect(page.locator('.live-panel__grid .metric-card')).toHaveCount(10);
    await expect(switchButton(page)).toHaveCount(0);
  });

  test('switches the active profile and stays on Live', async ({ page }) => {
    await withControlSocket(async (socket) => {
      await addProfile(socket, 'Morgan');
      await simulateShot(socket);
      await activate(socket, 'Profile 1');
    });

    await gotoApp(page);
    await dismissPicker(page);

    await expect(savingAs(page)).toHaveText('Saving as Profile 1');
    let picker = await openPlayers(page);
    await expect(picker.getByRole('button', { name: 'Profile 1 (0)' })).toHaveAttribute('aria-pressed', 'true');
    await picker.getByRole('button', { name: 'Morgan (1)' }).click();
    await expect(picker).toBeHidden();

    await expect(page.locator('.panel-header__title')).toHaveText('Live');
    await expect(savingAs(page)).toHaveText('Saving as Morgan');
    await openDataView(page);
    await expect(page.locator('.live-panel__grid .metric-card')).toHaveCount(10);

    picker = await openPlayers(page);
    await expect(picker.getByRole('button', { name: 'Morgan (1)' })).toHaveAttribute('aria-pressed', 'true');
    await expect(picker.getByRole('button', { name: 'Profile 1 (0)' })).toHaveAttribute('aria-pressed', 'false');
  });

  test('opens the add-profile dialog from the picker', async ({ page }) => {
    await withControlSocket(async (socket) => {
      await addProfile(socket, 'Morgan');
    });

    await gotoApp(page);
    await dismissPicker(page);
    await (await openPlayers(page)).getByRole('button', { name: '+ Add profile' }).click();

    await expect(page.getByRole('dialog', { name: 'Switch profile' })).toBeHidden();
    await expect(page.getByRole('dialog', { name: 'Add profile' })).toBeVisible();
  });

  test('keeps the player when the picker is closed', async ({ page }) => {
    await withControlSocket(async (socket) => {
      await addProfile(socket, 'Morgan');
      await activate(socket, 'Profile 1');
    });

    await gotoApp(page);
    await dismissPicker(page);
    const picker = await openPlayers(page);
    await picker.getByRole('button', { name: 'Close Switch profile' }).click();
    await expect(picker).toBeHidden();
    await expect(savingAs(page)).toHaveText('Saving as Profile 1');
  });
});

for (const viewport of KIOSK_VIEWPORTS) {
  test.describe(`players at ${viewport.width}×${viewport.height}`, () => {
    test.use({ hasTouch: true, viewport });

    test('the switch button leaves every live tile readable', async ({ page }) => {
      await withControlSocket(async (socket) => {
        await addProfile(socket, 'Morgan');
        await simulateShot(socket);
      });

      await gotoApp(page);
      await dismissPicker(page);

      await expect(switchButton(page)).toBeInViewport({ ratio: 1 });
      await openDataView(page);
      await expect(page.locator('.live-panel__grid .metric-card')).toHaveCount(10);
      expect(await overflowingLiveMetricValues(page)).toEqual([]);
      expect(await overflowingLiveMetricMetadata(page)).toEqual([]);

      const title = (await page.locator('.panel-header__title').boundingBox())!;
      const button = (await switchButton(page).boundingBox())!;
      expect(button.y).toBeLessThan(title.y + title.height);
      expect(button.height).toBeGreaterThanOrEqual(44);
    });

    test('a full roster is in reach in the picker and on the pages of Profiles', async ({ page }) => {
      const names = Array.from({ length: MAX_PROFILES - 1 }, (_, index) => `Taylor ${index + 1}`);
      await withControlSocket(async (socket) => {
        for (const name of names) await addProfile(socket, name);
        await activate(socket, 'Profile 1');
      });

      await gotoApp(page);
      await dismissPicker(page);
      const picker = await openPlayers(page);
      const options = picker.locator('.picker-overlay__option');
      await expect(options).toHaveCount(MAX_PROFILES); // no room to add another
      for (const option of await options.all()) await expect(option).toBeInViewport({ ratio: 1 });
      await options.last().tap();
      await expect(savingAs(page)).toHaveText(`Saving as ${names[names.length - 1]}`);

      await openView(page, 'Profiles');
      const panel = page.locator('.panel');
      expect(await textOnEveryPage(panel, panel.locator('.profiles-panel__name'))).toEqual(['Profile 1', ...names]);
    });
  });
}

test.describe('stats leaderboard', () => {
  test.use({ viewport: { width: 1024, height: 600 } });

  test('compares every profile and returns to Just me', async ({ page }) => {
    await withControlSocket(async (socket) => {
      await simulateShot(socket);
      await addProfile(socket, 'Morgan');
      await simulateShot(socket);
      await addProfile(socket, 'Guest');
      await activate(socket, 'Profile 1');
    });

    await gotoApp(page);
    await dismissPicker(page);
    await openView(page, 'Stats');
    await expect(page.locator('.stats-panel__grid .metric-card')).toHaveCount(6);

    await page.getByRole('button', { name: 'Leaderboard' }).click();

    const rows = page.locator('.stats-leaderboard__row');
    await expect(rows).toHaveCount(3);
    await expect(rows.filter({ hasText: 'Profile 1' })).toHaveAttribute('aria-current', 'true');
    await expect(rows.filter({ hasText: 'Guest' })).toHaveClass(/stats-leaderboard__row--empty/);
    await expect(page.locator('.stats-leaderboard__best')).not.toHaveCount(0);

    await page.getByRole('button', { name: 'Just me' }).click();
    await expect(page.locator('.stats-leaderboard')).toHaveCount(0);
    await expect(page.locator('.stats-panel__grid .metric-card')).toHaveCount(6);
  });
});
