import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { SimStatus } from '../../types/socket';
import { SettingsPanel } from './SettingsPanel';

const sim = (overrides: Partial<SimStatus> = {}) =>
  ({ target: 'gspro', state: 'connected', peer: 'GSPro', ...overrides }) as SimStatus;

const render = (simStatuses: Record<string, SimStatus> = {}, shotCount = 352) =>
  renderToString(
    <SettingsPanel shotCount={shotCount} onShutdown={() => {}} onOpenPhoneLink={() => {}} simStatuses={simStatuses} />
  ).replace(/<!-- -->/g, '');

describe('SettingsPanel', () => {
  it('has units, theme, language, sound, the phone link and shutting down on one screen', () => {
    const html = render();

    for (const name of ['Display units', 'Theme', 'Language', 'Speak shots here']) {
      expect(html).toContain(`aria-label="${name}"`);
    }
    expect(html).toContain('>Test sound<');
    expect(html).toContain('>Open on your phone<');
    expect(html).toContain('>Shut down<');
  });

  it('offers every shipped language by its own name', () => {
    const names = [...render().matchAll(/<option[^>]*>([^<]+)</g)].map(([, name]) => name);

    expect(names).toEqual(['English', 'Español', 'Français', 'Português']);
  });

  it('says in plain words what the monitor is connected to', () => {
    expect(render({ gspro: sim() })).toMatch(/<strong>GSPro<\/strong><span class="[^"]*--ok">Connected</);
    expect(render({ gspro: sim({ place: 'the Mac' }) })).toContain('<strong>GSPro on the Mac</strong>');
    expect(render({ gspro: sim({ state: 'reconnecting', away: true }) })).toMatch(/--off">Not running</);
    expect(render({ gspro: sim({ state: 'connecting' }) })).toMatch(/--waiting">Connecting</);
    expect(render()).toContain('No game set up');
  });

  it('counts the saved shots', () => {
    expect(render()).toMatch(/<strong>Shots saved<\/strong><span[^>]*>352</);
  });

  it('hides the phone link once the app is on the phone', () => {
    const css = readFileSync(fileURLToPath(new URL('./panel.css', import.meta.url)), 'utf8');

    expect(css).toMatch(
      /@media \(display-mode: standalone\) \{\n {2}\.phone-link-button \{\n {4}display: none;\n {2}\}\n\}/
    );
  });
});
