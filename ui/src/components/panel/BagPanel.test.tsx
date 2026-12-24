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
  it('shows clubs and carries without sentences, and keeps the widest gap behind the "i"', () => {
    const shots = [...rows('7-iron', 150), ...rows('8-iron', 138), ...rows('pw', 110)];
    expect(render(shots)).not.toMatch(/Widest gap|shots saved|estimated|of 5/);
    const html = render(shots, { initialSheet: true });
    expect(html).toContain('Widest gap: 8i to PW, 28 yds.');
  });

  it('describes the most hit club: middle, spread, side and count', () => {
    const html = render([...rows('7-iron', 150), ...rows('8-iron', 140, 7)]);
    expect(html).toContain('<h2 class="page__title">8 Iron</h2>');
    expect(html).toContain('<strong class="page__number">140</strong> yds');
    expect(html).toContain('<span>140–140 yds</span><span>5 yds right</span>');
    const notes = render([...rows('7-iron', 150), ...rows('8-iron', 140, 7)], { initialSheet: true });
    expect(notes).toContain('12 shots saved, all counted.');
    expect(notes).toContain('Shots counted: 7.');
  });

  it('makes no claim from two shots', () => {
    const html = render([...rows('7-iron', 150), ...rows('8-iron', 120, 2)], { initialSheet: true });
    expect(html).toContain('8 Iron. 2 of 5 shots');
    expect(html).toContain('Gaps show after 5 shots with two clubs.');
    expect(html).not.toContain('Widest gap');
  });

  it('names overlapping clubs', () => {
    expect(render([...rows('7-iron', 150), ...rows('8-iron', 148)], { initialSheet: true })).toContain(
      '7i and 8i carry the same.'
    );
    expect(render([...rows('7-iron', 140), ...rows('8-iron', 150)], { initialSheet: true })).toContain(
      '8i carries 10 yds farther than 7i.'
    );
  });

  it('explains a club whose directions were not read, or only some', () => {
    const none = render(rows('7-iron', 150, 5, { launch_h_deg: null }));
    expect(none).toContain('No direction read');
    expect(none).not.toContain('class="dispersion"');
    const some = render([...rows('7-iron', 150), ...rows('7-iron', 151, 2, { launch_h_deg: null })], {
      initialSheet: true,
    });
    expect(some).toContain('Direction was read on 5 of them');
  });

  it('leaves out wedge chart balls, and says so', () => {
    const record: PracticeRecord = {
      id: 'r',
      profile_id: 'morgan',
      kind: 'wedge_ball',
      data: { shot_timestamp: 'x', shot_number: 600, ball_speed_mph: 100 },
    };
    const html = render(rows('lw', 60, 6), { practiceRecords: [record], initialSheet: true });
    expect(html).toContain('Shots counted: 5.');
    expect(html).toContain('Left out: part swings (1).');
  });

  it('leaves chips out of the usual carry, but counts and names them', () => {
    const chips = rows('7-iron', 30, 6, { ball_speed_mph: 40 });
    const html = render([...rows('7-iron', 150), ...chips], { initialSheet: true });
    expect(html).toContain('<strong class="page__number">150</strong> yds');
    expect(html).toContain('11 shots saved: 5 counted, 6 left out.');
    expect(html).toContain('Left out: part swings (6).');
  });

  it('counts shots without a known club instead of dropping them silently', () => {
    expect(render([...rows('7-iron', 150), ...rows('unknown', 100, 2)], { initialSheet: true })).toContain(
      'Left out: no bag club (2).'
    );
  });

  it('says how many of a club’s shots are left out, and why', () => {
    const html = render(
      [
        ...rows('7-iron', 150),
        ...rows('7-iron', 149, 3, { launch_source: 'estimated' }),
        ...rows('7-iron', 148, 1, { ball_speed_source: 'unsure' }),
        ...rows('8-iron', 140, 2, { launch_v_deg: null }),
      ],
      { initialSheet: true }
    );
    expect(html).toContain('Shots counted: 5. Left out: launch not read (3), unsure (1).');
    // A club with nothing to count still shows that it was hit.
    expect(html).toContain('0 of 5 shots, 2 left out');
    expect(html).toContain('11 shots saved: 5 counted, 6 left out.');
  });

  it('uses the ball speeds of shots whose launch was not read, and calls their carry estimated', () => {
    const html = render(
      [...rows('driver', 250, 6, { launch_source: 'estimated', ball_speed_mph: 160 }), ...rows('driver', 260, 1)],
      { initialSheet: true }
    );
    expect(html).toContain('About 250 yds, estimated (7 shots)');
    expect(html).toContain('<dt>Median ball speed</dt><dd>160 mph</dd>');
    expect(html).toContain('<strong class="page__number">~250</strong> yds');
    expect(html).toContain('~ is estimated');
  });

  it('shows the player’s own clubs, hit or not, and counts the others as not in the bag', () => {
    const bag = ['driver', '7-iron', 'pw', 'putter'];
    const shots = [...rows('7-iron', 150), ...rows('3-iron', 180, 6), ...rows('putter', 3, 2, { launch_v_deg: 1 })];
    const html = render(shots, { bag, initialSheet: true });
    const tiles = [...html.matchAll(/class="club-tile__name">([^<]+)</g)].map((match) => match[1]);
    expect(tiles).toEqual(['DR', '7i', 'PW', 'PT']);
    expect(html).toContain('<h2 class="page__title">7 Iron</h2>');
    expect(html).toContain('13 shots saved: 5 counted, 8 left out. Left out: not in the bag (6), putts (2).');
    expect(html).toContain('Putter. Putts have no carry');
  });

  it('shows a new player’s bag before the first ball', () => {
    const html = render([], { bag: ['driver', 'pw'] });
    expect(html).toContain('Driver. 0 of 5 shots');
    expect(html).not.toContain('No shots to show yet');
  });

  it('offers to edit the bag only where that is allowed', () => {
    expect(render(rows('7-iron', 150))).not.toContain('Edit Morgan’s bag');
    expect(render(rows('7-iron', 150), { onSaveBag: () => {} })).toContain('Edit Morgan’s bag');
    expect(render([], { onSaveBag: () => {} })).toContain('Edit Morgan’s bag');
  });

  it('says where other shots are when they are saved under another player', () => {
    const others = [
      ...rows('7-iron', 150, 4, { profile_name: 'Taylor' }),
      ...rows('7-iron', 1, 1, { profile_name: null }),
    ];
    expect(render([...rows('7-iron', 150), ...others], { initialSheet: true })).toContain(
      'Saved under other players: Taylor 4, no name 1.'
    );
    expect(render(others)).toContain('Saved under other players: Taylor 4, no name 1.');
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
