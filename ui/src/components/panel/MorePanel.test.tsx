import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { MorePanel } from './MorePanel';
import type { SystemCheck } from './systemChecks';
import { MAIN_VIEWS, MORE_VIEWS, TROUBLE_VIEWS, tabFor } from './views';

const render = (shotCount = 0, debugRecording = false, troubleOpen = false, checks?: SystemCheck[]) =>
  renderToString(
    <MorePanel
      troubleOpen={troubleOpen}
      shotCount={shotCount}
      playerCount={3}
      checks={checks}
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
      'Players',
      'Shots',
      'Stats',
      'Club',
      'Phone',
      'Troubleshooting',
    ]);
  });

  it('keeps the camera and the readings one step further, with a way back', () => {
    expect(titles(render(0, false, true))).toEqual(['Checks', 'Camera', 'Debug', 'Back']);
  });

  it('shows live values and a running recording', () => {
    expect(render(12)).toContain('>12 shots<');
    expect(render(1)).toContain('>1 shot<');
    expect(render()).toContain('>3 players<');
    expect(render(0, true)).toContain('nav__recording-dot');
    expect(render()).not.toMatch(/nav__recording-dot/);
  });

  it('names a fault on the Troubleshooting card, and never says all is well over an unknown', () => {
    const working: SystemCheck = { name: 'checks.monitor', tone: 'ok', words: 'checks.working' };
    const fault: SystemCheck = { name: 'checks.radar', tone: 'fault', words: 'checks.pressReset' };
    const unknown: SystemCheck = { name: 'checks.recorder', tone: 'off', words: 'checks.notSeen' };
    expect(render(0, false, false, [working, fault])).toContain('Launch radar: Press RESET on the red board');
    expect(render(0, false, false, [working])).toContain('All working');
    expect(render(0, false, false, [working, unknown])).toContain('No problems seen');
    expect(render(0, false, true, [working, fault])).toContain('more__check--fault');
  });

  it('is the tab of the screens it holds', () => {
    expect([...MORE_VIEWS, ...TROUBLE_VIEWS].every((view) => tabFor(view) === 'more')).toBe(true);
    expect(MAIN_VIEWS.every((view) => tabFor(view) === view)).toBe(true);
  });
});
