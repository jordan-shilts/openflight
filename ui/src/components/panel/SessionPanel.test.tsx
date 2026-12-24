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
  history: HistoryRow[] = [],
  clubs: { bag?: string[]; initialClubs?: boolean } = {}
) =>
  renderToString(
    <SessionPanel
      shots={allShots(shots, history, [{ id: 'morgan', name: 'Morgan', created_at: '', settings: {} }])}
      profileId="morgan"
      profileName="Morgan"
      practiceRecords={practiceRecords}
      onDeleteShot={() => {}}
      onReplay={() => {}}
      initialSheet={initialSheet}
      {...clubs}
    />
  ).replace(/<!-- -->/g, '');

const five = (club: string, overrides: Partial<Shot> = {}) =>
  Array.from({ length: 5 }, (_, index) => shot(`${club}-${index}`, { club, ...overrides }));

describe('SessionPanel', () => {
  it('takes the usual carry from full swings, and none from chips alone', () => {
    const chip = { ball_speed_mph: 40, carry_spin_adjusted: 30 };
    const chips = five('gw', chip).map((ball) => ({ ...ball, timestamp: `chip-${ball.timestamp}` }));
    const full = five('gw', { ball_speed_mph: 84, carry_spin_adjusted: 100 });
    expect(render([...full, ...chips])).toMatch(/usual carry<\/span>.*?>100</);
    expect(render(chips)).not.toContain('usual carry');
  });

  it('marks the usual carry as estimated when too few launches were read, as the Bag does', () => {
    const guessed = five('7-iron', { angle_source: 'estimated', launch_angle_vertical_source: 'estimated' });
    expect(render(guessed)).toMatch(/usual carry<\/span><strong class="page__number">~145<\/strong> <span>yds</);
    expect(render(five('7-iron'))).toMatch(/usual carry<\/span><strong class="page__number">145<\/strong> <span>yds</);
  });

  it('lists only this player’s balls, newest first, and pictures the same balls', () => {
    const html = render([
      shot('a'),
      shot('b', { club: 'pw' }),
      shot('c'),
      shot('d', { profile_id: 'taylor', profile_name: 'Taylor' }),
    ]);
    expect(html).toContain('Today <small>3</small>');
    const numbers = [...html.matchAll(/aria-label="Ball (\d+), /g)].map((match) => match[1]);
    expect(numbers).toEqual(['3', '2', '1']);
    expect(html).toContain('<h2 class="page__title">All clubs</h2>');
    expect(html).toMatch(/All clubs<\/h2><strong class="page__number">3</);
    expect(html.match(/class="dispersion__shot/g)).toHaveLength(3);
    // Several clubs have no pattern and no usual carry between them.
    expect(html).not.toContain('dispersion__pattern');
    expect(html).not.toContain('usual carry');
  });

  it('marks an estimated carry and an unread side instead of repeating why in every row', () => {
    const guessed = { angle_source: 'estimated', launch_angle_vertical_source: 'estimated' } as const;
    const html = render([
      shot('a', { ...guessed, launch_angle_horizontal: null, launch_angle_horizontal_source: null }),
    ]);
    const row = html.slice(html.indexOf('session__list')).replace(/aria-label="[^"]*"/g, '');
    expect(row).toContain('>~145<');
    expect(row.match(/>—</g)).toHaveLength(1);
    expect(row).not.toMatch(/estimated|seen/i);
  });

  it('keeps an unsure ball in the list, labelled, without a carry or a place in the pattern', () => {
    const html = render([
      shot('a'),
      shot('b', { ball_speed_source: 'unsure' }),
      shot('c', { launch_angle_horizontal: null }),
    ]);
    expect(html.match(/class="session__shot[ "]/g)).toHaveLength(3);
    expect(html.match(/>—</g)).toHaveLength(3);
    expect(html).toContain('Speed not confirmed');
    expect(html).toContain('Direction not seen');
    expect(html.match(/class="dispersion__shot/g)).toHaveLength(1);
    // Its side is unknown, its distance is not.
    expect(html.match(/<circle class="dispersion__distance"/g)).toHaveLength(1);
    expect(html.match(/<span class="page__number">145/g)).toHaveLength(2);
  });

  it('draws a ball with a guessed launch as an estimated distance, never as a straight one', () => {
    const html = render([
      shot('a'),
      shot('b', { angle_source: 'estimated', launch_angle_vertical_source: 'estimated' }),
    ]);
    expect(html).toContain('dispersion__distance dispersion__distance--estimated');
    expect(html.match(/class="dispersion__shot/g)).toHaveLength(1);
    expect(html).toContain('aria-label="About Balls without a landing spot"');
  });

  it('says when there is no pattern, with the reasons one tap away', () => {
    const html = render([shot('a', { ball_speed_source: 'unsure' })]);
    expect(html).toContain('No landing spots yet');
    expect(html).toContain('aria-label="About Balls without a landing spot"');
  });

  it('opens a ball with its values, a way to delete it, and marks it in the pattern', () => {
    const html = render([shot('a'), shot('b')], 'b');
    expect(html).toContain('role="dialog" aria-modal="true" aria-label="Ball 2, 7 Iron"');
    expect(html).toContain('Smash<small>calculated</small>');
    expect(html).toContain('>Delete</button>');
    expect(html.match(/dispersion__shot--selected/g)).toHaveLength(1);
  });

  it('explains balls that count nowhere', () => {
    expect(render([shot('a', { ball_speed_source: 'unsure' })], 'a')).toContain('Speed not confirmed</strong>');
    expect(render([shot('a', { launch_angle_vertical_source: 'mock' })], 'a')).toContain('Simulated, not counted');
    const record: PracticeRecord = { id: 'r', profile_id: 'morgan', kind: 'wedge_ball', data: { shot_timestamp: 'a' } };
    expect(render([shot('a')], 'a', [record])).toContain('Wedge chart part swing, not counted');
  });

  it('shows the clubs of the bag that were hit, each with its usual carry and no other words', () => {
    const guessed = { angle_source: 'estimated', launch_angle_vertical_source: 'estimated' } as const;
    const shots = [...five('7-iron'), ...five('pw', guessed), shot('w', { club: '3-wood' })];
    const tiles = (bag?: string[]) => {
      const html = render(shots, null, [], [], { bag, initialClubs: true });
      expect(html).not.toContain('club-tile__track');
      expect(html).not.toContain('Previous page');
      return [...html.matchAll(/club-tile__name">([^<]*)<.*?page__number">([^<]*)</g)].map((match) => match.slice(1));
    };
    expect(tiles(['driver', '7-iron', 'pw'])).toEqual([
      ['7i', '145'],
      ['PW', '~145'],
    ]);
    expect(tiles().map(([name]) => name)).toEqual(['3W', '7i', 'PW']);
    // None of the bag's clubs were hit: better the others than nothing.
    expect(tiles(['driver'])).toHaveLength(3);
    // The ball with a club outside the bag is still in the list.
    const list = render(shots, null, [], [], { bag: ['7-iron'] });
    expect(list.match(/class="session__shot"/g)).toHaveLength(11);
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
    expect(html).toContain('Usually 6 yds right');
    expect(html).toContain('Keep hitting');
    expect(html).toContain('aria-label="About Balls today: 10"');
  });

  it('admits it when there is too little to say', () => {
    const html = render([shot('a')], 'recap');
    expect(html).toContain('Needs 5 full balls with 2 clubs');
    expect(html).toContain('Needs 5 directions with one club');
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
    expect(html).toContain('Wedge chart balls left out: 5');
    expect(html).toContain('Needs 5 full balls with 2 clubs');
    expect(html).toContain('No club misses to one side');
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
    expect(html.match(/class="dispersion__shot/g)).toHaveLength(3);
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
    expect(html).toContain('>2 R<');
    expect(html).toContain('role="dialog"');
    expect(html).not.toContain('>Delete</button>');
  });

  it('has an empty state, and one for no player', () => {
    expect(render([])).toContain('No balls yet');
    expect(
      renderToString(
        <SessionPanel
          shots={[shot('a')]}
          profileId=""
          profileName=""
          practiceRecords={[]}
          onDeleteShot={() => {}}
          onReplay={() => {}}
        />
      )
    ).toContain('No player picked');
  });
});
