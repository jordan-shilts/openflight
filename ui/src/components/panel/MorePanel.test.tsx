import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { MorePanel } from './MorePanel';
import { MAIN_VIEWS, MORE_VIEWS, tabFor } from './views';

const render = (shotCount = 0, debugRecording = false) =>
  renderToString(
    <MorePanel
      profileName="Morgan"
      shotCount={shotCount}
      debugRecording={debugRecording}
      onOpen={() => {}}
      onOpenMenu={() => {}}
    />
  );

describe('More', () => {
  it('leads to every screen that is not a tab, and to the menu', () => {
    const html = render();
    for (const title of ['Shots', 'Stats', 'Club', 'Camera', 'Setup', 'Profiles', 'Debug', 'Units and language']) {
      expect(html).toContain(`<span class="page__title">${title}</span>`);
    }
    expect(html.match(/more__card/g)).toHaveLength(MORE_VIEWS.length + 1);
  });

  it('shows the shot count and a running recording', () => {
    expect(render(12)).toContain('nav__badge">12<');
    expect(render(0, true)).toContain('nav__recording-dot');
    expect(render()).not.toMatch(/nav__badge|nav__recording-dot/);
  });

  it('is the tab of the screens it holds', () => {
    expect(MORE_VIEWS.every((view) => tabFor(view) === 'more')).toBe(true);
    expect(MAIN_VIEWS.every((view) => tabFor(view) === view)).toBe(true);
  });
});
