import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { PracticeRecord } from '../../services/practiceRecords';
import type { HistoryRow } from '../../services/shotHistory';
import { BagPanel } from './BagPanel';

const rows = (club: string, carry: number, count = 5, overrides: Partial<HistoryRow> = {}): HistoryRow[] =>
  Array.from({ length: count }, (_, index) => ({
    shot_number: carry * 10 + index,
    club,
    profile_name: 'Morgan',
    ball_speed_mph: 100,
    club_speed_mph: 75,
    launch_v_deg: 18,
    launch_h_deg: 2,
    carry_yards: carry,
    source: 'measured',
    launch_source: 'camera',
    ...overrides,
  }));

const render = (history: HistoryRow[], props: Partial<Parameters<typeof BagPanel>[0]> = {}) =>
  renderToString(
    <BagPanel
      shots={[]}
      profileId="morgan"
      profileName="Morgan"
      history={history}
      historyStatus="ready"
      practiceRecords={[]}
      onRetryHistory={() => {}}
      {...props}
    />
  ).replace(/<!-- -->/g, '');

describe('BagPanel', () => {
  it('shows a band and median per club, and the widest gap in words', () => {
    const html = render([...rows('7-iron', 150), ...rows('8-iron', 138), ...rows('pw', 110)]);
    expect(html.match(/class="bag__band"/g)).toHaveLength(3);
    expect(html).toContain('Widest gap: 28 yds between 8 Iron and Pitching Wedge.');
    expect(html.match(/class="bag__hole"/g)).toHaveLength(1);
  });

  it('describes the most hit club: middle, spread, side and count', () => {
    const html = render([...rows('7-iron', 150), ...rows('8-iron', 140, 7)]);
    expect(html).toContain('<h2 class="page__title">8 Iron</h2>');
    expect(html).toContain('<dd>140 yds</dd>');
    expect(html).toContain('<dd>140 to 140 yds</dd>');
    expect(html).toContain('<dd>5 yds right</dd>');
    expect(html).toContain('Shots counted: 7.');
    expect(html).toContain('Unsure, estimated and simulated shots are left out.');
  });

  it('makes no claim from two shots', () => {
    const html = render([...rows('7-iron', 150), ...rows('8-iron', 120, 2)]);
    expect(html).toContain('2 of 5 shots so far');
    expect(html).toContain('Hit 5 shots with two neighbouring clubs');
    expect(html).not.toContain('Widest gap');
  });

  it('names overlapping clubs', () => {
    expect(render([...rows('7-iron', 150), ...rows('8-iron', 148)])).toContain(
      '7 Iron and 8 Iron carry about the same distance.'
    );
    expect(render([...rows('7-iron', 140), ...rows('8-iron', 150)])).toContain(
      '8 Iron carries 10 yds farther than 7 Iron.'
    );
  });

  it('explains a club whose directions were not read, or only some', () => {
    const none = render(rows('7-iron', 150, 5, { launch_h_deg: null }));
    expect(none).toContain('the direction of these shots was not read');
    expect(none).not.toContain('class="dispersion"');
    const some = render([...rows('7-iron', 150), ...rows('7-iron', 151, 2, { launch_h_deg: null })]);
    expect(some).toContain('Direction was read on 5 of them');
  });

  it('leaves out wedge chart balls, and says so', () => {
    const record: PracticeRecord = {
      id: 'r',
      profile_id: 'morgan',
      kind: 'wedge_ball',
      data: { shot_timestamp: 'x', shot_number: 600, ball_speed_mph: 100 },
    };
    const html = render(rows('lw', 60, 6), { practiceRecords: [record] });
    expect(html).toContain('Shots counted: 5.');
    expect(html).toContain('Wedge chart balls are part swings, so they are left out too: 1.');
  });

  it('counts shots without a known club instead of dropping them silently', () => {
    expect(render([...rows('7-iron', 150), ...rows('unknown', 100, 2)])).toContain('no known club, not shown: 2.');
  });

  it('tells no player, still reading, unreadable and empty apart', () => {
    expect(render([], { profileId: '', profileName: '' })).toContain('No player picked');
    expect(render([], { historyStatus: 'loading' })).toContain('Reading your earlier shots');
    expect(render([])).toContain('No shots to show yet');
    const failed = render([], { historyStatus: 'failed' });
    expect(failed).toContain('could not be read');
    expect(failed).toContain('Try again');
    expect(render(rows('7-iron', 150), { historyStatus: 'failed' })).toContain('some may be missing here');
  });
});
