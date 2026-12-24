import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { MorePanel } from './MorePanel';
import { MAIN_VIEWS, MORE_VIEWS, TROUBLE_VIEWS, tabFor } from './views';

const render = (shotCount = 0, debugRecording = false, troubleOpen = false) =>
  renderToString(
    <MorePanel
      troubleOpen={troubleOpen}
      shotCount={shotCount}
      debugRecording={debugRecording}
      onOpen={() => {}}
      onOpenPhoneLink={() => {}}
    />
  );

const titles = (html: string) => [...html.matchAll(/page__title">([^<]+)/g)].map(([, title]) => title);

describe('More', () => {
  it('has every other screen as a card', () => {
    expect(titles(render())).toEqual([
      'Setup',
      'Settings',
      'Profiles',
      'Shots',
      'Stats',
      'Club',
      'Phone',
      'Troubleshooting',
    ]);
  });

  it('keeps the camera and the readings one step further, with a way back', () => {
    expect(titles(render(0, false, true))).toEqual(['Camera', 'Debug', 'Back']);
  });

  it('shows the shot count and a running recording', () => {
    expect(render(12)).toContain('nav__badge">12<');
    expect(render(0, true)).toContain('nav__recording-dot');
    expect(render()).not.toMatch(/nav__badge|nav__recording-dot/);
  });

  it('is the tab of the screens it holds', () => {
    expect([...MORE_VIEWS, ...TROUBLE_VIEWS].every((view) => tabFor(view) === 'more')).toBe(true);
    expect(MAIN_VIEWS.every((view) => tabFor(view) === view)).toBe(true);
  });
});
