import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { PanelFooter } from './PanelFooter';
import { tabOverflow } from './tabOverflow';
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
      onOpenMenu={() => {}}
      menuOpen={false}
      shotCount={shotCount}
      debugRecording={false}
      powerStatus={powerStatus}
      onShutdown={() => {}}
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
  it('puts units on the right of Live without a shot count', () => {
    const html = render('live', 55);

    expect(html).toContain('panel-footer__meta');
    expect(html).toContain('panel-footer__units');
    expect(html).toContain('mph / yds');
    expect(html).not.toContain('Shot 55');
    expect(html).toContain('nav__badge">55<');
  });

  it('puts units on Club, Stats and Shots without a footer shot count', () => {
    for (const view of ['club', 'stats', 'shots'] as const) {
      const html = render(view, 4);

      expect(html).toContain('mph / yds');
      expect(html).not.toContain('Shot 04');
      expect(html).toContain('nav__badge">4<');
    }
  });

  it('hides units and battery on Profiles, Camera, and Debug while keeping shutdown visible', () => {
    for (const view of ['profiles', 'camera', 'debug'] as const) {
      const html = render(view, 4, null);

      expect(html).toContain('panel-footer__meta');
      expect(html).not.toContain('mph / yds');
      expect(html).not.toContain('power-status');
      expect(html).toContain('panel-footer__power');
    }
  });

  it('hides the battery when telemetry is null', () => {
    const html = render('live', 0, null);

    expect(html).toContain('panel-footer__units');
    expect(html).not.toContain('power-status');
  });

  it('shows live battery percentage to the right of units', () => {
    const html = render('live', 0, batteryStatus());

    expect(html).toContain('panel-footer__units');
    expect(html).toContain('power-status--chrome');
    expect(html).toContain('64%');
    const unitsAt = html.indexOf('panel-footer__units');
    const batteryAt = html.indexOf('power-status--chrome');
    expect(unitsAt).toBeGreaterThan(-1);
    expect(batteryAt).toBeGreaterThan(unitsAt);
  });

  it('keeps the battery on Camera when telemetry is present', () => {
    const html = render('camera', 0, batteryStatus({ battery_percent: 41 }));

    expect(html).toContain('panel-footer__meta');
    expect(html).not.toContain('mph / yds');
    expect(html).toContain('41%');
  });

  it('keeps the shutdown power control visible on every panel without battery telemetry', () => {
    for (const view of ['live', 'club', 'stats', 'shots', 'camera', 'profiles', 'debug'] as const) {
      const html = render(view, 0, null);

      expect(html).toContain('panel-footer__power');
      expect(html).toContain('aria-label="Shut down"');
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
    expect(render('stats')).toMatch(/nav__button--active"[^>]*aria-pressed="true"[^>]*><span>More</);
  });

  it('separates tabs with the same hairline divider as the header', () => {
    const html = render('live');

    expect(html).toContain('panel-footer__nav');
    expect(html).toContain('panel-footer__tabs');
    expect(html).toContain('aria-label="Panels"');
    expect(html.match(/panel-header__divider/g)).toHaveLength(4);
  });
});

describe('tabOverflow', () => {
  it('reports no hidden tabs when the row fits', () => {
    expect(tabOverflow({ scrollLeft: 0, scrollWidth: 600, clientWidth: 600 })).toEqual({ left: false, right: false });
  });

  it('fades the right end at the start of an overflowing row', () => {
    expect(tabOverflow({ scrollLeft: 0, scrollWidth: 760, clientWidth: 600 })).toEqual({ left: false, right: true });
  });

  it('fades both ends mid-scroll and only the left at the end', () => {
    expect(tabOverflow({ scrollLeft: 80, scrollWidth: 760, clientWidth: 600 })).toEqual({ left: true, right: true });
    expect(tabOverflow({ scrollLeft: 160, scrollWidth: 760, clientWidth: 600 })).toEqual({ left: true, right: false });
  });

  it('ignores sub-pixel rounding', () => {
    expect(tabOverflow({ scrollLeft: 0.4, scrollWidth: 600.6, clientWidth: 600 })).toEqual({
      left: false,
      right: false,
    });
  });
});
