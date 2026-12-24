import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { PanelFooter } from './PanelFooter';
import type { PanelView } from './views';
import type { PowerStatus } from '../../types/power';

function render(
  currentView: PanelView = 'live',
  shotCount = 0,
  powerStatus: PowerStatus | null | undefined = undefined
) {
  return renderToString(
    <PanelFooter
      currentView={currentView}
      onChangeView={() => {}}
      onShutdown={() => {}}
      shotCount={shotCount}
      debugRecording={false}
      powerStatus={powerStatus}
    />
  ).replace(/<!-- -->/g, '');
}

const batteryStatus = (overrides: Partial<PowerStatus> = {}): PowerStatus => ({
  available: true,
  provider: 'geekworm',
  state: 'on_battery',
  battery_percent: 64.2,
  battery_voltage_v: 3.81,
  external_power: false,
  updated_at: '2026-08-20T12:00:00+00:00',
  error: null,
  ...overrides,
});

describe('PanelFooter', () => {
  it('leaves units and the menu to Settings', () => {
    const html = render('live', 55);

    expect(html).not.toContain('mph / yds');
    expect(html.match(/<button/g)).toHaveLength(6);
    expect(html).toContain('nav__badge">55<');
  });

  it('ends with the power button on every screen', () => {
    for (const view of ['live', 'practice', 'bag', 'session', 'more', 'settings', 'camera'] as const) {
      expect(render(view, 0, batteryStatus())).toMatch(
        /<button[^>]*class="panel-footer__power"[^>]*aria-label="Shut down"[^>]*>(?:(?!<button).)*<\/button><\/div>$/
      );
    }
  });

  it('shows the battery on every screen, once there is one', () => {
    for (const view of ['live', 'camera', 'settings'] as const) {
      expect(render(view, 0, batteryStatus())).toContain('64%');
      expect(render(view, 0, null)).not.toContain('power-status');
    }
  });

  it('marks the active tab pressed', () => {
    const html = render('live');
    const liveButton = html.match(/<button[^>]*nav__button[^>]*>[\s\S]*?<span>Live<\/span>[\s\S]*?<\/button>/)?.[0];

    expect(liveButton).toBeDefined();
    expect(liveButton).toContain('nav__button--active');
    expect(liveButton).toContain('aria-pressed="true"');
  });

  it('marks More while one of its screens is open', () => {
    expect(render('stats')).toMatch(/nav__button--active"[^>]*aria-pressed="true"[^>]*><svg[\s\S]*?<\/svg><span>More</);
  });

  it('gives every tab a picture and a word', () => {
    const html = render('live');

    expect(html).toContain('aria-label="Panels"');
    expect(html.match(/<svg class="panel-icon"[\s\S]*?<\/svg><span>/g)).toHaveLength(5);
  });
});
