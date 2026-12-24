import { renderToString } from 'react-dom/server';
import { beforeEach, describe, expect, it } from 'vitest';
import App from './App';
import { MAIN_VIEWS, MORE_VIEWS, TROUBLE_VIEWS } from './components/panel';
import { useSystemStore } from './stores/useSystemStore';

describe('App shell', () => {
  beforeEach(() => {
    useSystemStore.setState({ serverClub: null });
  });

  it('renders the bottom bar instead of the old top header', () => {
    const html = renderToString(<App />);

    expect(html).toContain('panel-footer');
    expect(html).toContain('aria-label="Open menu"');
    // The 6a chrome replaced the header entirely; nothing from it should survive.
    expect(html).not.toContain('class="header"');
    expect(html).not.toContain('header__secret-tap');
    expect(html).not.toContain('unit-toggle');
  });

  it('has five tabs, with the other screens behind More', () => {
    const html = renderToString(<App />);

    for (const label of ['Live', 'Practice', 'Bag', 'Session', 'More']) {
      expect(html).toContain(`<span>${label}</span>`);
    }
    expect(html.match(/class="nav__button[ "]/g)).toHaveLength(5);
    // Nothing the tab row used to hold is lost.
    expect([...MAIN_VIEWS, ...MORE_VIEWS, ...TROUBLE_VIEWS].sort()).toEqual([
      'bag',
      'camera',
      'club',
      'debug',
      'live',
      'more',
      'practice',
      'profiles',
      'session',
      'setup',
      'shots',
      'stats',
    ]);
  });

  it('marks the Live tab pressed and shows the Live panel', () => {
    const html = renderToString(<App />);
    const liveButton = html.match(/<button[^>]*nav__button[^>]*>[\s\S]*?<span>Live<\/span>[\s\S]*?<\/button>/)?.[0];

    expect(liveButton).toBeDefined();
    expect(liveButton).toContain('aria-pressed="true"');
    expect(html).toContain('panel-header__title">Live<');
  });

  it('offers the next Live view from the header, leaving the footer tabs as they were', () => {
    const html = renderToString(<App />);

    expect(html).toMatch(/panel-header__actions">[^]*?aria-label="Data"[^]*?Change club/);
    expect(html.match(/class="nav__button[ "]/g)).toHaveLength(MAIN_VIEWS.length);
  });

  it('opens on the club picker so the club is confirmed before the first shot', () => {
    const html = renderToString(<App />);

    expect(html).toContain('aria-label="Select club"');
    // Driver is the default and is pre-selected.
    expect(html).toMatch(/picker-overlay__option--selected[^>]*aria-pressed="true"[^>]*>DR</);
    // ...and it is dismissible, so skipping keeps the default.
    expect(html).toContain('aria-label="Close Select club"');
  });

  it('offers the club change action in the Live header', () => {
    const html = renderToString(<App />);

    expect(html).toContain('Change club');
    expect(html).not.toContain('panel-footer__action');
    expect(html).not.toContain('panel-action__value');
    expect(html).toContain('panel-header__club">Driver<');
  });

  it('puts units in the Live footer', () => {
    const html = renderToString(<App />);

    expect(html).toContain('panel-footer__units');
    expect(html).toContain('mph / yds');
    expect(html).not.toContain('Shot 00');
    expect(html).not.toContain('panel-footer__count');
  });

  it('keeps the shutdown power control in the footer', () => {
    const html = renderToString(<App />);

    expect(html).toContain('panel-footer__power');
    expect(html).toContain('aria-label="Shut down"');
  });

  it('does not ask to clear a session until the stats action is used', () => {
    const html = renderToString(<App />);

    expect(html).not.toContain("Clear Profile 1's session?");
    expect(html).not.toContain('Clear Profile 1&#x27;s session?');
    expect(html).not.toContain('clear-session-title');
  });
});
