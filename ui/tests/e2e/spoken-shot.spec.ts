import { test, type Page } from '@playwright/test';
import { expect, gotoApp, resetSession, setClub, withControlSocket } from './helpers';

/** A browser voice that writes down what it says; the test browser has none of its own. */
async function giveVoice(page: Page, voices: number) {
  await page.addInitScript((count) => {
    const said: string[] = [];
    Object.assign(window, { said });
    Object.defineProperty(window, 'speechSynthesis', {
      value: {
        speaking: false,
        getVoices: () => Array.from({ length: count }, () => ({})),
        cancel: () => {},
        speak: (utterance: SpeechSynthesisUtterance) => utterance.text.trim() && said.push(utterance.text),
        addEventListener: () => {},
        removeEventListener: () => {},
      },
    });
  }, voices);
}

const said = (page: Page) => page.evaluate(() => (window as unknown as { said: string[] }).said);

async function openSound(page: Page) {
  await gotoApp(page);
  await page.getByRole('button', { name: 'Close Select club' }).click();
  await page.locator('.panel-footer__tabs').getByRole('button', { name: 'More' }).click();
  await page.locator('.more__card').last().click();
}

test('says each shot once it is switched on, also after a reload', async ({ page }) => {
  await withControlSocket(async (socket) => {
    await resetSession(socket);
    await setClub(socket, '7-iron');
  });
  await giveVoice(page, 1);
  await openSound(page);
  await page.getByRole('group', { name: 'Speak shots here' }).getByRole('button', { name: 'On' }).click();
  expect(await said(page)).toEqual(['Shots will be spoken here.']);

  await page.reload();
  await page.getByRole('button', { name: 'Close Select club' }).click();
  const response = await page.request.post('http://127.0.0.1:8080/api/shots/measured', {
    data: {
      ball_speed_mph: 112,
      ball_speed_source: 'ops243',
      launch_angle_vertical: 17,
      launch_angle_vertical_source: 'camera',
      launch_angle_horizontal: -1.5,
      launch_angle_horizontal_source: 'camera',
    },
  });
  expect(response.status()).toBe(201);
  await expect.poll(() => said(page)).toHaveLength(1);
  // The same number as on screen.
  const carry = await page.locator('.shot-view__big .shot-view__digits').textContent();
  expect((await said(page))[0]).toMatch(new RegExp(`^${carry}, \\d+ left$`));
});

test('sends a screen without a voice to the phone or Mac, with a sound to try', async ({ page }) => {
  await giveVoice(page, 0);
  await openSound(page);
  await expect(page.getByText('This screen has no voice.')).toBeVisible();
  await expect(page.getByRole('group', { name: 'Speak shots here' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Test sound' })).toBeVisible();
});

for (const [name, width, height] of [
  ['on a phone', 390, 844],
  ['on the smallest kiosk', 800, 400],
] as const) {
  test(`keeps the sound switch and its test button in sight ${name}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await giveVoice(page, 1);
    await openSound(page);
    await expect(page.getByRole('group', { name: 'Speak shots here' })).toBeInViewport({ ratio: 1 });
    await expect(page.getByRole('button', { name: 'Test sound' })).toBeInViewport({ ratio: 1 });
  });
}
