import { test } from '@playwright/test';
import { BAG_CLUB_IDS, getClubLabel } from '../../src/data/clubs';
import {
  expect,
  gotoApp,
  openDataView,
  KIOSK_VIEWPORTS,
  resetSession,
  setClub,
  simulateShot,
  waitForEvent,
  withControlSocket,
  openView,
  textOnEveryPage,
} from './helpers';

test.beforeEach(async () => {
  await withControlSocket(async (socket) => {
    await resetSession(socket);
    await setClub(socket, 'driver');
  });
});

test('stays usable when websocket upgrade fails and socket.io falls back to polling', async ({ page }) => {
  await gotoApp(page);

  // Nothing covers Live when the page opens.
  await expect(page.getByLabel('Server connected')).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0);

  await page.getByLabel('Server connected').click();
  const statusMenu = page.getByRole('dialog', { name: 'System status' });
  await expect(statusMenu).toBeVisible();
  await expect(statusMenu.getByText('Server', { exact: true })).toBeVisible();
  await expect(statusMenu.getByText('Radar', { exact: true })).toBeVisible();
  await expect(statusMenu.getByText('Connected', { exact: true }).first()).toBeVisible();

  await page.getByLabel('Close status').click();
  await expect(statusMenu).toBeHidden();

  await openView(page, 'Shots');
  await page.getByLabel('Server connected').click();
  await expect(page.getByRole('dialog', { name: 'System status' })).toBeVisible();
});

test('supports club selection choose and dismiss flows against mock backend', async ({ page }) => {
  await gotoApp(page);

  await page.getByRole('button', { name: 'Change club' }).click();
  await page.getByRole('button', { name: 'Close Select club' }).click();
  await expect(page.getByRole('button', { name: 'Change club: Driver' })).toBeVisible();

  await page.getByRole('button', { name: 'Change club' }).click();
  await page.getByRole('button', { name: 'Irons' }).click();
  await page.getByRole('button', { name: '7i', exact: true }).click();
  await expect(page.getByRole('dialog', { name: 'Select club' })).toBeHidden();
  await expect(page.locator('.panel-header').getByRole('button', { name: 'Change club' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Change club: 7 Iron' })).toBeVisible();

  await withControlSocket(async (socket) => {
    await simulateShot(socket);
  });

  await openView(page, 'Shots');
  await expect(page.locator('.shots-panel__row')).toHaveCount(1);
  await expect(page.locator('.shots-panel__cell--club')).toContainText(['7i']);

  await page.reload();
  // A reload keeps whatever the server last reported, not a reset to driver.
  await expect(page.locator('.panel-header').getByRole('button', { name: 'Change club' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Change club: 7 Iron' })).toBeVisible();
});

test('never says Ready on a page that has not reached the monitor', async ({ page }) => {
  await page.route('**/socket.io/**', (route) => route.abort());
  await page.routeWebSocket('**/socket.io/**', (socket) => socket.close());
  await page.goto('/');

  await expect(page.locator('.live-panel__empty-title')).toHaveText('Connecting');
  await expect(page.getByText('Ready', { exact: true })).toHaveCount(0);
});

test('renders live shot data and mock-mode simulate flow', async ({ page }) => {
  await gotoApp(page);
  await openDataView(page);

  await expect(page.getByRole('button', { name: 'Simulate shot' })).toBeVisible();
  await expect(page.getByText('Your first swing will show here')).toBeVisible();

  await page.getByRole('button', { name: 'Simulate shot' }).click();

  await expect(page.getByText('Your first swing will show here')).toBeHidden();
  await expect(page.locator('.live-panel__grid .metric-card')).toHaveCount(10);
  await expect(page.locator('.live-panel__spotlight')).toHaveCount(0);
});

test('shuts down from any main screen, after asking', async ({ page }) => {
  let asked = 0;
  await page.route('**/api/shutdown', (route) => {
    // The dialog first reads which kind of shutdown there is; only a POST shuts down.
    if (route.request().method() !== 'POST') return route.fallback();
    asked += 1;
    return route.fulfill({ status: 200, json: { status: 'ok' } });
  });
  await gotoApp(page);
  const power = page.locator('.panel-footer').getByRole('button', { name: 'Shut down' });
  const dialog = page.getByRole('dialog', { name: 'Close OpenFlight?' });

  for (const view of ['Live', 'Practice', 'Bag', 'Session', 'More', 'Settings']) {
    await openView(page, view);
    await expect(power).toBeInViewport({ ratio: 1 });
    const button = (await power.boundingBox())!;
    await power.click();
    await expect(dialog).toBeVisible();
    // A second tap on the same spot must not confirm.
    await page.mouse.click(button.x + button.width / 2, button.y + button.height / 2);
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(dialog).toBeHidden();
  }
  expect(asked).toBe(0);

  // Settings keeps its own button.
  await page.locator('.panel').getByRole('button', { name: 'Shut down' }).click();
  await dialog.getByRole('button', { name: 'Close app', exact: true }).click();
  await expect.poll(() => asked).toBe(1);
});

test('does not keep the previous metric title yellow after selecting a new hero', async ({ page }) => {
  await withControlSocket(async (socket) => {
    await simulateShot(socket);
  });

  await gotoApp(page);
  await openDataView(page);

  await page.locator('.metric-card--interactive').filter({ hasText: 'Club speed' }).click();

  await expect(page.locator('.metric-card--selected')).toContainText('Club speed');
  await expect(page.locator('.metric-card--selected .metric-card__label')).toHaveCSS('color', 'rgb(255, 212, 0)');
  await expect(
    page.locator('.metric-card--interactive').filter({ hasText: 'Ball speed' }).locator('.metric-card__label')
  ).not.toHaveCSS('color', 'rgb(255, 212, 0)');
});

test('pins a tapped metric top-left and remembers it', async ({ page }) => {
  await withControlSocket(async (socket) => {
    await simulateShot(socket);
  });

  await gotoApp(page);
  await openDataView(page);

  await expect(page.locator('.metric-card--selected')).toContainText('Ball speed');
  await expect(page.locator('.live-panel__spotlight')).toHaveCount(0);

  await page.locator('.metric-card--interactive').filter({ hasText: 'Club speed' }).click();

  await expect(page.locator('.metric-card--selected')).toContainText('Club speed');
  await expect(page.locator('.live-panel__grid .metric-card').first()).toContainText('Club speed');
  await expect(page.locator('.live-panel__grid .metric-card')).toHaveCount(10);
  await expect(page.locator('.live-panel__grid')).toContainText('Ball speed');

  await page.reload();
  await openDataView(page);
  await expect(page.locator('.metric-card--selected')).toContainText('Club speed');
  await expect(page.locator('.live-panel__grid .metric-card').first()).toContainText('Club speed');
});

test('switches between primary navigation views', async ({ page }) => {
  await withControlSocket(async (socket) => {
    await simulateShot(socket);
    await setClub(socket, '7-iron');
    await simulateShot(socket);
  });

  await gotoApp(page);

  const tabs = page.locator('.panel-footer__tabs').getByRole('button');
  await expect(tabs).toHaveText([/^Live$/, /^Practice$/, /^Bag$/, /^Session2$/, /^More$/]);
  await expect(tabs.first()).toHaveAttribute('aria-pressed', 'true');

  await openView(page, 'Players');
  await expect(page.getByRole('region', { name: 'Players' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Add player' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Simulate shot' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Change club' })).toHaveCount(0);

  await openView(page, 'Stats');
  await expect(page.getByText('Average ball speed')).toBeVisible();
  await expect(page.locator('.panel-header').getByRole('button', { name: 'Clear session' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Simulate shot' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Change club' })).toHaveCount(0);

  await openView(page, 'Shots');
  await expect(page.locator('.shots-panel__row')).toHaveCount(2);
  await expect(page.locator('.shots-panel__cell--club')).toContainText(['7i']);
  await expect(page.getByRole('button', { name: 'Simulate shot' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Change club' })).toHaveCount(0);

  await openView(page, 'Camera');
  await expect(page.getByRole('heading', { name: 'No camera picture' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Simulate shot' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Change club' })).toHaveCount(0);

  await openView(page, 'Settings');
  await expect(page.getByRole('group', { name: 'Display units' })).toBeVisible();
  await expect(tabs.last()).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('button', { name: 'Simulate shot' })).toHaveCount(0);

  await openView(page, 'Debug');
  await expect(page.getByRole('heading', { name: 'System status' })).toBeVisible();
  await expect(page.getByText('mock', { exact: true })).toBeVisible();
  await expect(page.locator('.panel-header').getByRole('button', { name: 'Record' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Simulate shot' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Change club' })).toHaveCount(0);

  await openView(page, 'Live');
  await expect(page.getByRole('button', { name: 'Simulate shot' })).toBeVisible();
  await expect(page.locator('.panel-header').getByRole('button', { name: 'Change club' })).toBeVisible();
  await expect(page.locator('.panel-footer').getByRole('button', { name: 'Change club' })).toHaveCount(0);
});

test('selecting a profile opens Live and does not offer delete on the active profile', async ({ page }) => {
  await gotoApp(page);

  await openView(page, 'Players');
  await page.getByRole('button', { name: 'Add player' }).click();
  await page.getByPlaceholder('Name').fill('Alex');
  await page.getByRole('dialog', { name: 'Add player' }).getByRole('button', { name: 'Add player' }).click();

  await expect(page.getByLabel('Remove Profile 1')).toBeVisible();
  await expect(page.getByLabel('Remove Alex')).toHaveCount(0);

  await page.locator('.profiles-panel__card').filter({ hasText: 'Profile 1' }).click();
  await expect(page.locator('.panel-header__title')).toHaveText('Live');
  await expect(page.locator('.panel-header__subtitle')).toHaveText('Profile 1');
});

test('does not allow deleting a profile that still has shots', async ({ page }) => {
  await gotoApp(page);

  await openView(page, 'Players');
  await page.getByRole('button', { name: 'Add player' }).click();
  await page.getByPlaceholder('Name').fill('Alex');
  await page.getByRole('dialog', { name: 'Add player' }).getByRole('button', { name: 'Add player' }).click();

  await withControlSocket(async (socket) => {
    await simulateShot(socket);
  });

  await page.locator('.profiles-panel__card').filter({ hasText: 'Profile 1' }).click();
  await openView(page, 'Players');

  await expect(page.getByLabel('Remove Alex')).toHaveCount(0);

  await withControlSocket(async (socket) => {
    const snapshotPromise = waitForEvent<{ profiles: Array<{ id: string; name: string }> }>(socket, 'profiles');
    socket.emit('get_profiles');
    const { profiles } = await snapshotPromise;
    const alex = profiles.find((profile) => profile.name === 'Alex');
    expect(alex).toBeTruthy();

    const afterPromise = waitForEvent<{ profiles: Array<{ name: string }> }>(socket, 'profiles');
    socket.emit('remove_profile', { profile_id: alex!.id });
    const after = await afterPromise;
    expect(after.profiles.map((profile) => profile.name)).toContain('Alex');
  });

  await expect(page.locator('.profiles-panel__card').filter({ hasText: 'Alex' })).toBeVisible();
  await page.locator('.profiles-panel__card').filter({ hasText: 'Alex' }).click();
  await openView(page, 'Shots');
  await expect(page.locator('.shots-panel__row')).toHaveCount(1);
  await expect(page.getByRole('button', { name: 'Filter by player: Alex' })).toBeVisible();
});

test('confirms before clearing and only removes that profile, then returns to Live', async ({ page }) => {
  await withControlSocket(async (socket) => {
    await simulateShot(socket);
  });

  await gotoApp(page);

  await openView(page, 'Players');
  await page.getByRole('button', { name: 'Add player' }).click();
  await page.getByPlaceholder('Name').fill('Alex');
  await page.getByRole('dialog', { name: 'Add player' }).getByRole('button', { name: 'Add player' }).click();
  await expect(page.getByLabel('Remove Alex')).toHaveCount(0);

  await withControlSocket(async (socket) => {
    await simulateShot(socket);
  });

  await openView(page, 'Stats');
  await page.locator('.panel-header').getByRole('button', { name: 'Clear session' }).click();

  const dialog = page.getByRole('dialog', { name: "Clear Alex's session?" });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText('Saved shots stay in Bag.');

  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.locator('.panel-header__title')).toHaveText('Stats');

  await page.locator('.panel-header').getByRole('button', { name: 'Clear session' }).click();
  await page
    .getByRole('dialog', { name: "Clear Alex's session?" })
    .getByRole('button', { name: 'Clear session' })
    .click();

  await expect(page.locator('.panel-header__title')).toHaveText('Live');
  await expect(page.locator('.panel-header__subtitle')).toHaveText('Alex');
  await expect(page.getByText('Your first swing will show here')).toBeVisible();

  await openView(page, 'Players');
  await page.locator('.profiles-panel__card').filter({ hasText: 'Profile 1' }).click();
  await openView(page, 'Shots');
  await expect(page.locator('.shots-panel__row')).toHaveCount(1);
});

test('clear-session confirmation is a centered overlay at 800×480', async ({ page }) => {
  await page.setViewportSize({ width: 800, height: 480 });

  await withControlSocket(async (socket) => {
    await simulateShot(socket);
  });

  await gotoApp(page);

  await openView(page, 'Stats');
  await page.locator('.panel-header').getByRole('button', { name: 'Clear session' }).click();

  const dialog = page.getByRole('dialog', { name: "Clear Profile 1's session?" });
  await expect(dialog).toBeVisible();

  const layout = await page.evaluate(() => {
    const modal = document.querySelector('.clear-session-modal');
    const scrim = document.querySelector('.clear-session-modal__scrim');
    const box = document.querySelector('.clear-session-modal__dialog');
    if (!(modal instanceof HTMLElement) || !(scrim instanceof HTMLElement) || !(box instanceof HTMLElement)) {
      return null;
    }

    const modalStyle = getComputedStyle(modal);
    const scrimStyle = getComputedStyle(scrim);
    const modalRect = modal.getBoundingClientRect();
    const scrimRect = scrim.getBoundingClientRect();
    const dialogRect = box.getBoundingClientRect();
    const dialogCenterX = (dialogRect.left + dialogRect.right) / 2;
    const dialogCenterY = (dialogRect.top + dialogRect.bottom) / 2;

    return {
      modalPosition: modalStyle.position,
      modalCoversViewport:
        Math.abs(modalRect.width - window.innerWidth) < 4 && Math.abs(modalRect.height - window.innerHeight) < 4,
      scrimPosition: scrimStyle.position,
      scrimCoversModal:
        Math.abs(scrimRect.width - modalRect.width) < 4 && Math.abs(scrimRect.height - modalRect.height) < 4,
      dialogCentered:
        Math.abs(dialogCenterX - window.innerWidth / 2) < 48 && Math.abs(dialogCenterY - window.innerHeight / 2) < 48,
    };
  });

  expect(layout).not.toBeNull();
  expect(layout?.modalPosition).toMatch(/^(absolute|fixed)$/);
  expect(layout?.modalCoversViewport).toBe(true);
  expect(layout?.scrimPosition).toMatch(/^(absolute|fixed)$/);
  expect(layout?.scrimCoversModal).toBe(true);
  expect(layout?.dialogCentered).toBe(true);

  await page.locator('.clear-session-modal__scrim').click({ position: { x: 8, y: 8 } });
  await expect(dialog).toHaveCount(0);
  await expect(page.locator('.panel-header__title')).toHaveText('Stats');

  await openView(page, 'Shots');
  await expect(page.locator('.shots-panel__row')).toHaveCount(1);
});

test('clicking the rename control opens the rename dialog and renames the profile', async ({ page }) => {
  await gotoApp(page);

  await openView(page, 'Players');
  await page.getByRole('button', { name: 'Add player' }).click();
  await page.getByRole('textbox').fill('Rnage');
  await page.getByRole('button', { name: 'Add player' }).last().click();

  await page.getByLabel('Rename Rnage').click();
  const dialog = page.getByRole('dialog', { name: 'Rename player' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('textbox')).toHaveValue('Rnage');

  await dialog.getByRole('textbox').fill('Range');
  await dialog.getByRole('button', { name: 'Rename player' }).click();

  await expect(dialog).toHaveCount(0);
  await expect(page.locator('.profiles-panel__card').filter({ hasText: 'Range' })).toBeVisible();
  await expect(page.locator('.profiles-panel__card').filter({ hasText: 'Rnage' })).toHaveCount(0);
});

test('types a new profile name with the on-screen keyboard', async ({ page }) => {
  await page.setViewportSize({ width: 800, height: 400 });
  await gotoApp(page);

  await openView(page, 'Players');
  await page.getByRole('button', { name: 'Add player' }).click();

  const dialog = page.getByRole('dialog', { name: 'Add player' });
  await expect(dialog.getByRole('group', { name: 'Keyboard' })).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Q', exact: true })).toBeInViewport();
  await expect(dialog.getByRole('button', { name: 'Add player', exact: true })).toBeInViewport();
  await dialog.getByRole('button', { name: 'A', exact: true }).click();
  await dialog.getByRole('button', { name: 'L', exact: true }).click();
  await dialog.getByRole('button', { name: 'E', exact: true }).click();
  await dialog.getByRole('button', { name: 'X', exact: true }).click();
  await expect(dialog.getByRole('textbox')).toHaveValue('Alex');

  await dialog.getByRole('button', { name: 'Add player', exact: true }).click();
  await expect(page.locator('.profiles-panel__card').filter({ hasText: 'Alex' })).toBeVisible();
});

test('pressing Enter in the name dialog confirms the rename', async ({ page }) => {
  await gotoApp(page);

  await openView(page, 'Players');
  await page.getByRole('button', { name: 'Add player' }).click();
  await page.getByRole('textbox').fill('Rnage');
  await page.getByRole('button', { name: 'Add player' }).last().click();

  await page.getByLabel('Rename Rnage').click();
  await page.getByRole('textbox').fill('Range');
  await page.getByRole('textbox').press('Enter');

  await expect(page.getByRole('dialog', { name: 'Rename player' })).toHaveCount(0);
  await expect(page.locator('.profiles-panel__card').filter({ hasText: 'Range' })).toBeVisible();
});

test('renaming a profile keeps its shots', async ({ page }) => {
  await gotoApp(page);

  await openView(page, 'Players');
  await page.getByRole('button', { name: 'Add player' }).click();
  await page.getByRole('textbox').fill('Rnage');
  await page.getByRole('button', { name: 'Add player' }).last().click();

  // The server makes the new profile active as soon as it's created.
  await withControlSocket(async (socket) => {
    await simulateShot(socket);
  });

  await page.getByLabel('Rename Rnage').click();
  await page.getByRole('textbox').fill('Range');
  await page.getByRole('button', { name: 'Rename player' }).last().click();

  // The header subtitle also renders the active profile's name, so scope to
  // the roster card to avoid an ambiguous match.
  const renamedCard = page.locator('.profiles-panel__card').filter({ hasText: 'Range' });
  await expect(renamedCard).toBeVisible();
  await expect(page.locator('.profiles-panel__card').filter({ hasText: 'Rnage' })).toHaveCount(0);

  await renamedCard.click();
  await openView(page, 'Shots');
  await expect(page.locator('.shots-panel__row')).toHaveCount(1);
  await expect(page.getByRole('button', { name: 'Filter by player: Range' })).toBeVisible();
});

test('reaches every shot in the list with the page buttons', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 600 });

  await withControlSocket(async (socket) => {
    for (let i = 0; i < 16; i += 1) {
      await simulateShot(socket);
    }
  });

  await gotoApp(page);
  await openView(page, 'Shots');

  const list = page.getByRole('table', { name: 'Recorded shots' });
  const numbers = await textOnEveryPage(page.locator('.shots-panel'), list.locator('.shots-panel__index'));
  expect(numbers).toEqual(Array.from({ length: 16 }, (_, index) => String(16 - index)));
  // Turning pages opens nothing.
  await expect(page.getByRole('dialog')).toHaveCount(0);

  await page.getByRole('button', { name: 'Previous page' }).click();
  await expect(list.locator('.shots-panel__index').last()).not.toHaveText('1');
});

test('reaches every stats club with the page buttons without changing the filter', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 600 });

  const clubs = BAG_CLUB_IDS.slice(0, 16);
  await withControlSocket(async (socket) => {
    for (const club of clubs) {
      await setClub(socket, club);
      await simulateShot(socket);
    }
  });

  await gotoApp(page);
  await openView(page, 'Stats');

  const tiles = page.getByRole('group', { name: 'Filter by club' });
  const shots = page.locator('.stats-panel__grid .metric-card').first();
  await expect(shots).toContainText('1');
  const names = await textOnEveryPage(tiles, tiles.locator('.club-tile__name'));
  expect([...names].sort()).toEqual(['All', ...clubs.map(getClubLabel)].sort());
  await expect(shots.locator('.metric-card__value')).toHaveText('1');

  await tiles.getByRole('button', { name: 'Previous page' }).click();
  await tiles.getByRole('button', { name: 'All (16)' }).click();
  await expect(shots.locator('.metric-card__value')).toHaveText('16');
});

test('compares a shot with another monitor from its sheet', async ({ page }) => {
  await withControlSocket(async (socket) => {
    await simulateShot(socket);
  });

  await gotoApp(page);
  await openView(page, 'Shots');

  await page.locator('.shots-panel__row-main').first().click();
  await expect(page.locator('.shots-panel__validation')).toHaveCount(0);
  await page.getByRole('button', { name: 'Compare' }).click();

  await expect(page.locator('.shots-panel__validation')).toBeVisible();
  await expect(page.getByPlaceholder('mph')).toBeVisible();
  await expect(page.getByPlaceholder('notes…')).toBeVisible();
});

test.describe('shots list on a touchscreen', () => {
  test.use({ hasTouch: true, viewport: { width: 1024, height: 600 } });

  test('taps a row to open details', async ({ page }) => {
    await withControlSocket(async (socket) => {
      await simulateShot(socket);
    });

    await gotoApp(page);
    await openView(page, 'Shots');

    // Anywhere on the row, not only its number.
    await page.locator('.shots-panel__row').first().tap();
    const sheet = page.getByRole('dialog', { name: /^Ball 1, / });
    await expect(sheet).toBeVisible();
    await sheet.getByRole('button', { name: 'Delete' }).tap();
    await sheet.getByRole('button', { name: 'Delete this ball' }).tap();
    await expect(sheet).toBeHidden();
    await expect(page.getByText('No shots yet')).toBeVisible();
  });

  test('sorts by a tap on a heading and filters by club and player', async ({ page }) => {
    await withControlSocket(async (socket) => {
      for (const club of ['driver', 'pw', '7-iron']) {
        await setClub(socket, club);
        await simulateShot(socket);
      }
    });
    await gotoApp(page);
    await openView(page, 'Shots');

    const clubs = page.locator('.shots-panel__row .shots-panel__cell--club');
    await expect(clubs).toHaveText(['7i', 'PW', 'DR']);
    const heading = page.getByRole('columnheader', { name: 'Club', exact: true });
    await heading.getByRole('button').tap();
    await expect(clubs).toHaveText(['DR', '7i', 'PW']);
    await expect(heading).toHaveAttribute('aria-sort', 'ascending');
    await heading.getByRole('button').tap();
    await expect(clubs).toHaveText(['PW', '7i', 'DR']);

    await page.getByRole('button', { name: 'Filter by club: All clubs' }).tap();
    await page.getByRole('button', { name: 'Pitching Wedge, 1' }).tap();
    await expect(clubs).toHaveText(['PW']);
    await expect(page.locator('.panel-header__subtitle')).toHaveText('1 of 3');
    await page.getByRole('button', { name: 'Clear' }).tap();
    await expect(clubs).toHaveCount(3);

    await page.getByRole('button', { name: /^Filter by player/ }).tap();
    await page.getByRole('button', { name: 'Everyone, 3' }).tap();
    await expect(page.locator('.shots-panel__row .shots-panel__cell--player')).toHaveCount(3);
  });
});

test.describe('stats club tiles on a touchscreen', () => {
  test.use({ hasTouch: true, viewport: { width: 1024, height: 600 } });

  test('taps a club tile to filter', async ({ page }) => {
    await withControlSocket(async (socket) => {
      await setClub(socket, 'driver');
      await simulateShot(socket);
      await setClub(socket, '7-iron');
      await simulateShot(socket);
    });

    await gotoApp(page);
    await openView(page, 'Stats');

    await expect(page.getByRole('button', { name: '7 Iron, 1' })).toHaveAttribute('aria-pressed', 'true');
    await page.getByRole('button', { name: 'Driver, 1' }).tap();
    await expect(page.getByRole('button', { name: 'Driver, 1' })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByRole('button', { name: '7 Iron, 1' })).toHaveAttribute('aria-pressed', 'false');
    await expect(page.locator('.stats-panel__grid .metric-card').first()).toContainText('1');
  });
});

test('display route shows latest shot and recent shots from mock backend session', async ({ page }) => {
  await withControlSocket(async (socket) => {
    await setClub(socket, 'driver');
    await simulateShot(socket);
    await setClub(socket, '7-iron');
    await simulateShot(socket);
    await setClub(socket, 'pw');
    await simulateShot(socket);
  });

  await gotoApp(page, '/display');

  await expect(page.getByText('OpenFlight Display')).toBeVisible();
  await expect(page.getByText('Monitor connected')).toBeVisible();
  await expect(page.getByLabel('Recent shots').locator('.display-shot-chip')).toHaveCount(3);
  await expect(page.getByLabel('Recent shots')).toContainText('Pitching Wedge');
  await expect(page.getByLabel('Recent shots')).toContainText('7 Iron');
});

test('refreshes the display camera preview at supported kiosk sizes', async ({ page }) => {
  let previewRequests = 0;
  await page.route('**/api/camera/preview.jpg*', async (route) => {
    previewRequests += 1;
    await route.fulfill({
      status: 200,
      contentType: 'image/png',
      body: Buffer.from(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
        'base64'
      ),
    });
  });

  await gotoApp(page, '/display');
  await expect
    .poll(() =>
      page.evaluate(
        "import('/src/stores/useCameraStore.ts').then(({ useCameraStore }) => " +
          'useCameraStore.getState().captureSettings.enabled)'
      )
    )
    .toBe(false);
  await page.evaluate(
    "import('/src/stores/useCameraStore.ts').then(({ useCameraStore }) => " +
      'useCameraStore.getState().setCaptureSettings({ available: true, enabled: true, running: true }))'
  );
  const preview = page.getByRole('img', { name: 'Camera stream' });
  for (const viewport of [
    { width: 800, height: 400 },
    { width: 800, height: 480 },
    { width: 1024, height: 600 },
  ]) {
    await page.setViewportSize(viewport);
    await expect(preview).toBeVisible();
    const bounds = await preview.boundingBox();
    expect(bounds).not.toBeNull();
    expect(bounds!.x).toBeGreaterThanOrEqual(0);
    expect(bounds!.y).toBeGreaterThanOrEqual(0);
    expect(bounds!.y).toBeLessThan(viewport.height);
    expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(viewport.width);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(viewport.width);
  }
  await page.waitForTimeout(5_500);

  expect(previewRequests).toBeGreaterThanOrEqual(2);
});

test('unit switch on the Settings page updates displayed units', async ({ page }) => {
  await withControlSocket(async (socket) => {
    await simulateShot(socket);
  });

  await gotoApp(page);
  await openDataView(page);

  await expect(page.locator('.metric-card--selected .metric-card__unit')).toHaveText('mph');
  await expect(page.locator('.metric-card').filter({ hasText: 'Carry' }).locator('.metric-card__unit')).toHaveText(
    'yds'
  );

  const imperialSpeed = await page.locator('.metric-card--selected .metric-card__value').textContent();

  await openView(page, 'Settings');
  await page.getByRole('button', { name: 'Meters, km/h' }).click();
  await openView(page, 'Live');

  await expect(page.locator('.metric-card--selected .metric-card__unit')).toHaveText('km/h');
  await expect(page.locator('.metric-card').filter({ hasText: 'Carry' }).locator('.metric-card__unit')).toHaveText('m');
  await expect(page.locator('.metric-card--selected .metric-card__value')).not.toHaveText(imperialSpeed ?? '');
});

test('tabbing to a Settings switch shows a real keyboard focus ring, not a tap ring', async ({ page }) => {
  await gotoApp(page);
  await page.setViewportSize(KIOSK_VIEWPORTS[0]); // 800x400 — the tightest kiosk height

  await openView(page, 'Settings');

  const unitsGroup = page.getByRole('group', { name: 'Display units' });
  const imperialButton = unitsGroup.getByRole('button', { name: 'Yards, mph' });
  const metricButton = unitsGroup.getByRole('button', { name: 'Meters, km/h' });

  // Bonus, near-zero-cost confirmation of the touch-target fix in a real
  // browser, reusing this test's setup instead of a dedicated spec.
  const box = await metricButton.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.height).toBeGreaterThanOrEqual(44);

  // A tap focuses the button but must NOT show the ring — this is a touch
  // kiosk, and a ring on every tap would be noise, not signal.
  await imperialButton.click();
  await expect(unitsGroup).toHaveCSS('outline-style', 'none');

  // Real keyboard navigation between the two options must show the ring.
  await page.keyboard.press('Tab');
  await expect(metricButton).toBeFocused();
  await expect(unitsGroup).toHaveCSS('outline-color', 'rgb(255, 212, 0)');
  await expect(unitsGroup).toHaveCSS('outline-style', 'solid');
  await expect(unitsGroup).toHaveCSS('outline-width', '2px');
  await expect(unitsGroup).toHaveCSS('outline-offset', '2px');

  // The individual button's own outline stays suppressed — no double ring.
  await expect(metricButton).toHaveCSS('outline-style', 'none');
});
