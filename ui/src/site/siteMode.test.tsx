import { renderToString } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { updatedText } from './updatedText';

async function screens(mode: string) {
  vi.stubEnv('MODE', mode);
  vi.resetModules();
  const { MAIN_VIEWS, PanelHeader, ShotsPanel, SettingsPanel, PanelFooter } = await import('../components/panel');
  const { storedShot } = await import('../components/panel/allShots');
  const row = { id: 'a', shot_number: 1, shot_at: '2026-12-20T10:00:00Z', club: '7-iron', profile_name: 'Morgan' };
  const numbers = { ball_speed_mph: 100, club_speed_mph: 75, launch_v_deg: 15, launch_h_deg: 0, carry_yards: 150 };
  const shot = storedShot({ ...row, ...numbers, profile_id: 'p1', source: 'measured', launch_source: 'camera' }, []);
  return {
    views: MAIN_VIEWS,
    header: renderToString(<PanelHeader title="Shots" />),
    footer: renderToString(
      <PanelFooter
        currentView="session"
        onChangeView={vi.fn()}
        shotCount={0}
        debugRecording={false}
        powerStatus={null}
      />
    ),
    shots: renderToString(
      <ShotsPanel
        shots={[shot]}
        profileId="p1"
        profileName="Morgan"
        practiceRecords={[]}
        onDeleteShot={vi.fn()}
        onReplay={vi.fn()}
      />
    ),
    settings: renderToString(
      <SettingsPanel shotCount={1} site={{ updated: 'Last updated today', onSignOut: vi.fn() }} />
    ),
  };
}

afterEach(() => vi.unstubAllEnvs());

describe('site mode', () => {
  it('has only the screens that look back, and nothing that reaches a monitor', async () => {
    const { views, header, footer, shots, settings } = await screens('site');

    expect(views).toEqual(['session', 'bag', 'shots', 'stats', 'more']);
    expect(header).not.toContain('<button');
    expect(footer).not.toContain('panel-footer__power');
    expect(shots).toContain('Export CSV');
    expect(shots).not.toContain('Upload cloud');
    expect(settings).toContain('Last updated today');
    expect(settings).toContain('Sign out');
    expect(settings).not.toContain('Shut down');
    expect(settings).not.toContain('Open on your phone');
  });

  it('leaves the monitor as it was', async () => {
    const { views, header, shots } = await screens('production');

    expect(views).toEqual(['live', 'practice', 'bag', 'session', 'more']);
    expect(header).toContain('panel-header__dot');
    expect(shots).toContain('Upload cloud');
  });
});

describe('when the shots were last updated', () => {
  const now = new Date('2026-12-24T12:00:00Z');

  it.each([
    ['2026-12-24T11:59:40Z', '(this minute)'],
    ['2026-12-24T11:15:00Z', '(45 minutes ago)'],
    ['2026-12-24T09:00:00Z', '(3 hours ago)'],
    ['2026-12-23T11:00:00Z', '(yesterday)'],
    ['2026-12-04T11:00:00Z', '(20 days ago)'],
    ['2026-12-24T12:05:00Z', '(this minute)'],
  ])('%s reads %s', (at, ago) => {
    expect(updatedText(at, now, 'en')).toContain(ago);
    expect(updatedText(at, now, 'en')).toContain('2026');
  });
});
