import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { PracticeRecord } from '../../services/practiceRecords';
import type { HistoryRow } from '../../services/shotHistory';
import type { Shot } from '../../types/shot';
import { allShots } from './allShots';
import { SessionPanel } from './SessionPanel';

const shot = (id: string, overrides: Partial<Shot> = {}) =>
  ({
    timestamp: id,
    shot_number: 1,
    profile_id: 'morgan',
    profile_name: 'Morgan',
    club: '7-iron',
    ball_speed_mph: 104,
    ball_speed_source: 'ops243',
    club_speed_mph: 78,
    smash_factor: 1.33,
    launch_angle_vertical: 18,
    launch_angle_horizontal: 2,
    launch_angle_confidence: 0.8,
    launch_angle_vertical_source: 'camera',
    launch_angle_horizontal_source: 'camera',
    angle_source: 'camera',
    club_angle_deg: null,
    club_path_deg: null,
    spin_axis_deg: null,
    spin_rpm: 6100,
    spin_source: 'calculated',
    carry_spin_adjusted: 145,
    estimated_carry_yards: 140,
    trajectory: {
      points: [
        [0, 0, 0, 0],
        [145, 0, 6, 5],
      ],
      carry_yards: 145,
      apex_ft: 84,
      landing_angle_deg: 46,
      flight_time_s: 5.1,
    },
    ...overrides,
  }) as Shot;

const render = (
  shots: Shot[],
  initialSheet: string | null = null,
  practiceRecords: PracticeRecord[] = [],
  history: HistoryRow[] = []
) =>
  renderToString(
    <SessionPanel
      shots={allShots(shots, history, [{ id: 'morgan', name: 'Morgan', created_at: '', settings: {} }])}
      profileId="morgan"
      profileName="Morgan"
      practiceRecords={practiceRecords}
      onDeleteShot={() => {}}
      initialSheet={initialSheet}
    />
  ).replace(/<!-- -->/g, '');

const five = (club: string, overrides: Partial<Shot> = {}) =>
  Array.from({ length: 5 }, (_, index) => shot(`${club}-${index}`, { club, ...overrides }));

describe('SessionPanel', () => {
  it('lists only this player’s balls, newest first, and pictures the most hit club', () => {
    const html = render([
      shot('a'),
      shot('b', { club: 'pw' }),
      shot('c'),
      shot('d', { profile_id: 'taylor', profile_name: 'Taylor' }),
    ]);
    expect(html).toContain('Today <small>3</small>');
    const numbers = [...html.matchAll(/aria-label="Ball (\d+), /g)].map((match) => match[1]);
    expect(numbers).toEqual(['3', '2', '1']);
    expect(html).toContain('<h2 class="page__title">7 Iron</h2>');
    expect(html).toMatch(/picture-facts__main"><strong class="page__number">2</);
  });

  it('keeps an unsure ball in the list, labelled, without a carry or a place in the pattern', () => {
    const html = render([
      shot('a'),
      shot('b', { ball_speed_source: 'unsure' }),
      shot('c', { launch_angle_horizontal: null }),
    ]);
    expect(html.match(/class="session__shot"/g)).toHaveLength(3);
    expect(html).toContain('Unsure read');
    expect(html).toContain('Not read');
    expect(html.match(/class="dispersion__shot/g)).toHaveLength(1);
    expect(html).toContain('In the pattern: 1 of 3.');
    expect(html.match(/<strong class="page__number">145/g)).toHaveLength(2);
  });

  it('says why there is no pattern', () => {
    expect(render([shot('a', { ball_speed_source: 'unsure' })])).toContain('No pattern yet.');
  });

  it('opens a ball with its values, a way to delete it, and marks it in the pattern', () => {
    const html = render([shot('a'), shot('b')], 'b');
    expect(html).toContain('role="dialog" aria-modal="true" aria-label="Ball 2, 7 Iron"');
    expect(html).toContain('Smash<small>calculated</small>');
    expect(html).toContain('>Delete</button>');
    expect(html.match(/dispersion__shot--selected/g)).toHaveLength(1);
  });

  it('explains balls that count nowhere', () => {
    expect(render([shot('a', { ball_speed_source: 'unsure' })], 'a')).toContain('Saved here, not sent to the game.');
    expect(render([shot('a', { launch_angle_vertical_source: 'mock' })], 'a')).toContain('came from the test button');
    const record: PracticeRecord = { id: 'r', profile_id: 'morgan', kind: 'wedge_ball', data: { shot_timestamp: 'a' } };
    expect(render([shot('a')], 'a', [record])).toContain('A wedge chart ball with a part swing.');
  });

  it('closes the sheet of a ball that is gone', () => {
    expect(render([shot('a')], 'gone')).not.toContain('role="dialog"');
  });

  it('recaps the steadiest club and the one to work on, and clears nothing', () => {
    const wild = [120, 135, 145, 155, 170].map((carry, index) =>
      shot(`w${index}`, { club: '7-iron', carry_spin_adjusted: carry })
    );
    const steady = five('pw', { carry_spin_adjusted: 110, launch_angle_horizontal: 0, trajectory: null });
    const html = render([...wild, ...steady], 'recap');
    expect(html).toMatch(/Steadiest club<\/h3><strong class="page__number">PW</);
    expect(html).toMatch(/Work on next<\/h3><strong class="page__number">7i</);
    expect(html).toContain('Its middle shot finished 6 yds right.');
    expect(html).toContain('Keep hitting');
    expect(html).toContain('Nothing was cleared.');
  });

  it('admits it when there is too little to say', () => {
    const html = render([shot('a')], 'recap');
    expect(html).toContain('Too few balls to say.');
    expect(html).toContain('Too few directions read to say.');
  });

  it('leaves wedge chart balls out of the recap, and names no club for balls on line', () => {
    const records = five('lw').map((ball, index): PracticeRecord => ({
      id: `r${index}`,
      profile_id: 'morgan',
      kind: 'wedge_ball',
      data: { shot_timestamp: ball.timestamp },
    }));
    const straight = {
      points: [
        [0, 0, 0, 0],
        [145, 0, 0.2, 5],
      ],
    } as Shot['trajectory'];
    const html = render([...five('lw'), ...five('7-iron', { trajectory: straight })], 'recap', records);
    expect(html).toContain('left out too: 5.');
    expect(html).toContain('Too few balls to say.');
    expect(html).toContain('No club misses to one side.');
  });

  it('still counts the balls hit before the monitor restarted', () => {
    const stored = (overrides: Partial<HistoryRow> = {}) =>
      ({
        shot_number: 7,
        shot_at: new Date().toISOString(),
        club: '7-iron',
        profile_id: 'morgan',
        profile_name: 'Morgan',
        ball_speed_mph: 101,
        club_speed_mph: 76,
        launch_v_deg: 17,
        launch_h_deg: 1,
        carry_yards: 141,
        source: 'measured',
        launch_source: 'camera',
        ...overrides,
      }) as HistoryRow;
    const history = [
      stored(),
      stored({ shot_number: 8, club: 'pw' }),
      // Not today's, not this player's, not hit, and on screen already.
      stored({ shot_at: '2020-01-01T12:00:00Z' }),
      stored({ shot_at: null }),
      stored({ profile_id: 'taylor', profile_name: 'Taylor' }),
      stored({ source: 'simulated' }),
      stored({ deleted: true }),
      stored({ shot_number: 1, ball_speed_mph: 104.02 }),
    ];
    const html = render([shot('a')], null, [], history);
    expect(html).toContain('Today <small>3</small>');
    expect(html.match(/class="session__shot"/g)).toHaveLength(3);
    expect(html.match(/class="dispersion__shot/g)).toHaveLength(2);
    // Everything saved is one tap away, those of other days included.
    expect(html).toContain('All shots <small>5</small>');
    // Right after the restart nothing is on screen yet.
    expect(render([], null, [], history.slice(0, 2))).toContain('Today <small>2</small>');
  });

  it('shows every saved ball on a day without any, and cannot delete those', () => {
    const old = {
      shot_number: 7,
      shot_at: '2026-01-01T12:00:00Z',
      club: '7-iron',
      profile_name: 'Morgan',
      ball_speed_mph: 101,
      club_speed_mph: null,
      launch_v_deg: 17,
      launch_h_deg: 1,
      carry_yards: 141,
      launch_source: 'camera',
    } as HistoryRow;
    const html = render([], old.shot_at, [], [old]);
    expect(html).toContain('All shots <small>1</small>');
    expect(html).toContain('Today <small>0</small>');
    expect(html).toContain('2 yds right');
    expect(html).toContain('role="dialog"');
    expect(html).not.toContain('>Delete</button>');
  });

  it('has an empty state, and one for no player', () => {
    expect(render([])).toContain('No balls yet');
    expect(
      renderToString(
        <SessionPanel shots={[shot('a')]} profileId="" profileName="" practiceRecords={[]} onDeleteShot={() => {}} />
      )
    ).toContain('No player picked');
  });
});
