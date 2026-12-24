import { renderToString } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { setActiveLocale } from '../../i18n';
import type { HistoryRow } from '../../services/shotHistory';
import type { Drill } from '../../stores/useDrillStore';
import type { Shot } from '../../types/shot';
import type { UnitSystem } from '../../utils/units';
import { ShotView } from './ShotView';

const held = vi.hoisted(() => ({ phone: null as 'upright' | null }));
vi.mock('../../utils/phone', () => ({ usePhone: () => held.phone }));

function makeShot(overrides: Partial<Shot> = {}): Shot {
  return {
    shot_number: 50,
    ball_speed_mph: 107.4,
    ball_speed_source: 'ops243',
    club_speed_mph: 79.2,
    smash_factor: 1.36,
    estimated_carry_yards: 150,
    carry_range: [140, 150],
    club: '7-iron',
    timestamp: '2026-12-20T10:00:00',
    peak_magnitude: null,
    launch_angle_vertical: 17.8,
    launch_angle_horizontal: 2.6,
    launch_angle_horizontal_source: 'camera',
    launch_angle_confidence: 0.8,
    angle_source: 'camera',
    club_angle_deg: null,
    club_path_deg: null,
    spin_axis_deg: null,
    spin_rpm: 6100,
    spin_confidence: null,
    spin_quality: null,
    spin_source: 'calculated',
    carry_spin_adjusted: 145.2,
    trajectory: {
      points: [
        [0, 0, 0, 0],
        [80, 88, 3, 2.5],
        [145.2, 0, 6.6, 5.6],
      ],
      carry_yards: 145.2,
      apex_ft: 88,
      landing_angle_deg: 45,
      flight_time_s: 5.6,
    },
    profile_id: 'morgan',
    profile_name: 'Morgan',
    ...overrides,
  };
}

const HISTORY: HistoryRow[] = Array.from({ length: 9 }, (_, index) => ({
  shot_number: index + 1,
  club: '7-iron',
  profile_name: 'Morgan',
  ball_speed_mph: 100 + index,
  club_speed_mph: 74 + index,
  launch_v_deg: 15 + index,
  launch_h_deg: index - 4,
  carry_yards: 134 + index,
  source: 'measured',
  launch_source: 'camera',
}));

interface Options {
  animate?: boolean;
  history?: HistoryRow[];
  pinned?: string | null;
  units?: UnitSystem;
  big?: boolean;
  drill?: Drill | null;
  status?: string;
  old?: boolean;
  above?: boolean;
  phone?: boolean;
}

function render(
  shot: Shot,
  {
    history = HISTORY,
    pinned = null,
    units = 'imperial',
    big = false,
    drill = null,
    status,
    old,
    animate = false,
    above = false,
    phone = false,
  }: Options = {}
) {
  held.phone = phone ? 'upright' : null;
  return renderToString(
    <ShotView
      shot={shot}
      earlierShots={[]}
      history={history}
      animate={animate}
      unitSystem={units}
      selectedMetricId={pinned}
      bigNumber={big}
      fromAbove={above}
      drill={drill}
      statusBanner={status}
      old={old}
    />
  ).replace(/<!-- -->/g, '');
}

const plain = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
const hero = (html: string) => html.match(/class="shot-view__big".*?<\/button>/s)?.[0] ?? '';
const stat = (html: string, label: string) =>
  [...html.matchAll(/class="shot-view__stat".*?<\/button>/gs)]
    .map((match) => match[0])
    .find((s) => s.includes(label)) ?? '';
const sentence = (html: string) => html.match(/shot-view__sentence">([^<]*)</)?.[1];

afterEach(() => {
  setActiveLocale('en');
});

describe('ShotView', () => {
  it('leads with carry and the average it is held against, and no other words', () => {
    const html = render(makeShot());

    expect(plain(hero(html)).trim()).toMatch(/145 yds carry Average 138$/);
    expect(html).not.toContain('shot-view__sentence');
    expect(plain(hero(render(makeShot(), { phone: true })))).toContain('145 yds carry calculated');
    expect(hero(html)).not.toContain('outlined');
    expect(html.match(/class="shot-view__stat"/g)).toHaveLength(5);
  });

  it('puts the pinned number up instead, and carry back in the row', () => {
    const html = render(makeShot(), { pinned: 'ball_speed' });

    expect(plain(hero(html))).toContain('107.4 mph ball speed Average 104.0');
    expect(plain(stat(html, 'Carry'))).toMatch(/145 yds Average 138/);
  });

  it('puts carry where the pinned number was, and moves no other', () => {
    const labels = [...render(makeShot(), { pinned: 'launch_v' }).matchAll(/shot-view__label">([^<]+)/g)];
    expect(labels.map(([, label]) => label)).toEqual(['Ball speed', 'Club speed', 'Carry', 'Direction', 'Spin']);
  });

  it('sets this shot on a slider around each average, and none for direction or spin', () => {
    const html = render(makeShot());

    expect(plain(stat(html, 'Ball speed'))).toContain('107.4 mph Average 104.0');
    expect(plain(stat(html, 'Launch'))).toContain('Average 19.0°');
    for (const label of ['Direction', 'Spin']) expect(stat(html, label)).not.toContain('shot-view__average');
    expect(hero(render(makeShot(), { pinned: 'launch_h' }))).not.toContain('shot-view__average');
    expect(plain(stat(render(makeShot(), { units: 'metric' }), 'Ball speed'))).toContain('Average 167.4');
    expect(stat(html, 'Ball speed')).toContain('shot-view__average-dot');
    // A missing number and a guess leave the average, without a dot on it.
    const partly = render(makeShot({ club_speed_mph: null, angle_source: 'estimated' }));
    for (const label of ['Club speed', 'Launch']) {
      expect(plain(stat(partly, label))).toMatch(/Average (78|19)\.0/);
      expect(stat(partly, label)).not.toContain('shot-view__average-dot');
    }
    expect(render(makeShot({ ball_speed_source: 'unsure' }))).not.toContain('shot-view__average');
  });

  it('compares with the player’s usual and says where it finished, on a phone', () => {
    const phone = true;
    expect(sentence(render(makeShot(), { phone }))).toBe('7 yds longer than your usual. Finished 7 yds right.');
    expect(sentence(render(makeShot({ carry_spin_adjusted: 130 }), { phone }))).toMatch(
      /^8 yds shorter than your usual\./
    );
    expect(sentence(render(makeShot({ carry_spin_adjusted: 139 }), { phone }))).toMatch(/^Right on your usual carry\./);
    expect(sentence(render(makeShot(), { phone, units: 'metric' }))).toMatch(
      /^7 m longer than your usual\. Finished 6 m right/
    );
  });

  it('claims nothing usual until there are enough shots', () => {
    const history = HISTORY.slice(0, 4);
    const html = render(makeShot(), { history, phone: true });

    expect(sentence(html)).toBe('Finished 7 yds right.');
    expect(html).not.toContain('shot-view__usual');
    expect(render(makeShot(), { history })).not.toContain('shot-view__average');
  });

  it('draws the usual band under measured numbers on a phone and says it in words', () => {
    const html = render(makeShot(), { phone: true });

    expect(plain(stat(html, 'Ball speed'))).toContain('Your usual: 101 to 107');
    expect(plain(stat(html, 'Direction'))).toContain('Your usual: 3.2° left to 3.2° right');
    expect(stat(html, 'Spin')).not.toContain('shot-view__usual');
    expect(html).not.toContain('shot-view__average');
    expect(render(makeShot())).not.toContain('shot-view__usual');
  });

  it('outlines an estimated number on a phone, steps it back on the big screen, and names it', () => {
    expect(stat(render(makeShot(), { phone: true }), 'Spin')).toMatch(/estimated.*shot-view__digits--outlined/s);
    const guess = makeShot({ angle_source: 'estimated', launch_angle_horizontal: null });
    const html = render(guess);

    expect(hero(html)).toContain('shot-view__digits--faint');
    expect(plain(hero(html))).toContain('yds carry estimated');
    expect(stat(html, 'Launch')).toMatch(/estimated.*shot-view__digits--faint/s);
    // An estimated carry is not compared with real ones.
    expect(sentence(render(guess, { phone: true }))).toBe('Direction was not read.');
  });

  it('keeps the big screen’s spin solid, called estimated and never measured', () => {
    const spin = stat(render(makeShot()), 'Spin');
    expect(plain(spin)).toContain('Spin estimated 6,100 rpm');
    expect(spin).not.toMatch(/outlined|faint/);
    expect(plain(hero(render(makeShot(), { pinned: 'spin' })))).toContain('estimated · Spin not measured');
    expect(plain(stat(render(makeShot({ spin_rpm: null })), 'Spin'))).toContain('Spin not measured');
  });

  it('says why under the big number when that one is missing', () => {
    const html = render(makeShot({ club_speed_mph: null }), { pinned: 'club_speed' });
    expect(plain(hero(html))).toContain('Club not seen');
  });

  it('says what was not read instead of showing a zero', () => {
    const shot = makeShot({ launch_angle_horizontal: null, club_speed_mph: null });
    const html = render(shot, { history: [] });

    expect(plain(stat(html, 'Club speed'))).toContain('Club not seen');
    expect(plain(stat(html, 'Direction'))).toContain('Direction not seen');
    expect(plain(stat(html, 'Direction'))).not.toMatch(/\d/);
    expect(render(makeShot())).not.toContain('Club not seen');
    expect(sentence(render(shot, { phone: true }))).toContain('Direction was not read.');
  });

  it('keeps a direction the recorder has doubts about, with the reason under its name', () => {
    const doubtful = [{ field: 'direction' as const, code: 'aim_held', text: 'x' }];
    const direction = plain(stat(render(makeShot({ doubtful })), 'Direction'));

    expect(direction).toMatch(/\d/);
    expect(direction).toContain('Aim line carried over');
  });

  it('shows an unsure hit on a phone as unsure: kept, no carry headline, no comparison, no flight', () => {
    const html = render(makeShot({ ball_speed_source: 'unsure' }), { phone: true });

    expect(hero(html)).toContain('Unsure read');
    expect(hero(html)).not.toContain('145');
    expect(sentence(html)).toContain('Speed not confirmed. Saved here, not sent to the game.');
    expect(plain(stat(html, 'Ball speed'))).toContain('unsure 107.4');
    expect(html).not.toContain('shot-view__usual');
    expect(html).not.toContain('Replay flight');
  });

  it('lays an unsure hit out like any other on the big screen: every number faint, one tag, no text', () => {
    const html = render(makeShot({ ball_speed_source: 'unsure' }));

    expect(plain(hero(html))).toMatch(/145 yds carry unsure/);
    expect(html.match(/shot-view__unsure/g)).toHaveLength(1);
    expect(html.match(/shot-view__digits--faint/g)).toHaveLength(html.match(/shot-view__digits[ "]/g)!.length);
    expect(html).not.toMatch(/shot-view__(sentence|why|reason|usual|average)"/);
    expect(html).not.toContain('Replay flight');
    // From across the room it stays a word: a number there would pass for a sure one.
    expect(render(makeShot({ ball_speed_source: 'unsure' }), { big: true })).toContain('Unsure read');
  });

  it('leads an unsure hit without a carry with the ball speed', () => {
    const html = render(
      makeShot({ ball_speed_source: 'unsure', carry_spin_adjusted: NaN, estimated_carry_yards: NaN })
    );
    expect(plain(hero(html))).toContain('107.4 mph ball speed');
  });

  it('keeps the reason behind a dash for the tap that asks, on the big screen', () => {
    const missing = stat(render(makeShot({ club_speed_mph: null })), 'Club speed');
    expect(missing).toContain('aria-expanded="false"');
    expect(missing).toContain('shot-view__info');
    expect(missing).toContain('shot-view__sr">Club not seen');
    expect(stat(render(makeShot()), 'Club speed')).not.toContain('shot-view__info');
  });

  it('flies the shot over the range with its height, its facts and one replay button', () => {
    const html = render(makeShot());

    expect(plain(html)).toMatch(/Apex \d+ ft/);
    expect(html).toMatch(/class="flight-card".*Replay flight/s);
    expect(html.match(/Replay flight/g)).toHaveLength(1);
    expect(plain(render(makeShot({ angle_source: 'estimated' })))).toMatch(/Apex \d+ ft estimated/);
  });

  it('says from above how far off the line the ball came down, in place of its height', () => {
    const html = render(makeShot(), { above: true });

    expect(html).toMatch(/shot-view__apex--landing"[^>]*>(\d+ yds (left|right)|On the target line)</);
    expect(plain(html)).not.toContain('Apex');
    expect(html).toMatch(/aria-pressed="true"[^>]*>.*See the flight from above/s);
    expect(render(makeShot(), { above: true, units: 'metric' })).toMatch(/--landing"[^>]*>(\d+ m |On the)/);
    expect(render(makeShot())).toMatch(/aria-pressed="false"[^>]*>.*See the flight from above/s);
  });

  it('offers the view from above only when the direction was measured, or a spin axis curved the flight', () => {
    const undirected = { angle_source: 'estimated', launch_angle_horizontal_source: 'estimated' } as const;

    const html = render(makeShot(undirected), { above: true });
    expect(html).not.toContain('See the flight from above');
    expect(plain(html)).toContain('Apex');
    expect(render(makeShot({ ...undirected, spin_axis_deg: 6 }))).toContain('See the flight from above');
    expect(render(makeShot({ ball_speed_source: 'unsure' }), { above: true })).not.toContain('from above');
  });

  it('keeps the flight during a drill, and draws none for a shot without one', () => {
    const drill: Drill = {
      kind: 'test',
      profileId: 'morgan',
      targetYards: 150,
      describe: () => ({ caption: 'Ball 3 of 10', headline: '150 yds target', action: 'Stop' }),
      onShot: () => {},
      onAction: () => {},
    };
    expect(render(makeShot(), { drill })).toContain('Replay flight');
    for (const html of [
      render(makeShot({ ball_speed_source: 'unsure' })),
      render(makeShot({ club: 'putter', roll_distance_ft: 11.1, carry_spin_adjusted: 0, trajectory: null })),
      render(makeShot({ trajectory: null })),
    ]) {
      expect(html).not.toContain('flight-card');
      expect(html).not.toContain('shot-view__apex');
    }
  });

  it('shows every number at once while the ball is still in the air', () => {
    const flying = render(makeShot(), { animate: true });

    expect(plain(hero(flying))).toContain('145');
    expect(plain(stat(flying, 'Ball speed'))).toContain('107.4');
    // Only the height waits, for the ball to reach it.
    expect(flying).toMatch(/shot-view__apex"[^>]*animation-delay:[1-9]/);
    expect(render(makeShot())).toMatch(/shot-view__apex"[^>]*animation-delay:0ms/);
  });

  it('shows how far a putt rolled, with no flight to replay', () => {
    const html = render(makeShot({ club: 'putter', roll_distance_ft: 11.1, carry_spin_adjusted: 0, trajectory: null }));

    expect(plain(hero(html))).toContain('11 ft roll');
    expect(sentence(html)).toBe('It rolled 11 ft along the green');
    expect(html).not.toContain('Replay flight');
  });

  it('repeats the big number across the whole screen when asked', () => {
    expect(render(makeShot())).not.toContain('shot-view__room');
    const html = render(makeShot(), { big: true });

    expect(plain(html.slice(html.indexOf('shot-view__room')))).toContain('145 Shot 50 yds carry Finished 7 yds right.');
    const unsure = render(makeShot({ ball_speed_source: 'unsure' }), { big: true });
    expect(unsure).not.toContain('shot-view__finish');
  });

  it('marks a shot that a later swing did not replace, and keeps its number', () => {
    expect(render(makeShot())).not.toContain('Last shot');
    const html = render(makeShot(), { old: true, big: true });

    expect(html).toContain('shot-view--old');
    expect(plain(hero(html))).toContain('145 Last shot yds carry');
    expect(plain(html.split('shot-view__room"')[1])).toContain('145 Last shot Shot 50 yds carry');
  });

  it('shows a running drill, and lets it say how the ball went', () => {
    const drill: Drill = {
      kind: 'test',
      profileId: 'morgan',
      targetYards: 120,
      describe: () => ({ caption: 'Ball 3 of 10', headline: '120 yds target', action: 'Stop' }),
      sentence: (shot) => (shot.timestamp === makeShot().timestamp ? '25 yds long.' : null),
      onShot: () => {},
      onAction: () => {},
    };
    const html = render(makeShot(), { drill });

    expect(plain(html)).toContain('Ball 3 of 10 120 yds target Stop');
    expect(sentence(html)).toBe('25 yds long.');
    // A shot from before the drill keeps its own line, or none.
    const earlier = makeShot({ timestamp: 'earlier' });
    expect(sentence(render(earlier, { drill, phone: true }))).toContain('longer than your usual');
    expect(sentence(render(earlier, { drill }))).toBeUndefined();
  });

  it('steps back while a drill has a number out to play', () => {
    const drill = (waiting: boolean): Drill => ({
      kind: 'test',
      profileId: 'morgan',
      describe: () => ({ caption: 'Ball 3 of 10', headline: 'yds target', action: 'Stop', waiting }),
      onShot: () => {},
      onAction: () => {},
    });
    expect(render(makeShot(), { drill: drill(true) })).toContain('shot-view--old');
    expect(render(makeShot(), { drill: drill(false) })).not.toContain('shot-view--old');
  });

  it('gives a drill with answers its own row above the range', () => {
    const drill: Drill = {
      kind: 'test',
      profileId: 'morgan',
      describe: () => ({
        caption: 'Ball 1 of 18',
        headline: 'Driver',
        action: 'Stop',
        choices: [
          { label: 'Right', onPress: () => {} },
          { label: 'Wrong', onPress: () => {} },
        ],
      }),
      onShot: () => {},
      onAction: () => {},
    };
    const html = render(makeShot(), { drill });

    expect(plain(html)).toContain('Ball 1 of 18 Driver Right Wrong Stop');
    expect(html.indexOf('drill-banner--choices')).toBeLessThan(html.indexOf('shot-view__scene'));
    expect(html.match(/class="drill-banner /g)).toHaveLength(1);
    expect(render(makeShot(), { drill, big: true }).split('shot-view__room"')[1]).toContain('Right');
    // Its question may be about the height, which the view from above does not show.
    expect(plain(render(makeShot(), { drill, above: true }))).toMatch(/Apex \d+ ft/);
  });

  it('trusts a camera direction whose height had to be estimated', () => {
    const html = render(makeShot({ angle_source: 'estimated', launch_angle_vertical_source: 'estimated' }), {
      phone: true,
    });
    expect(sentence(html)).toContain('Finished 7 yds right.');
    expect(stat(html, 'Direction')).not.toContain('estimated');
    expect(stat(html, 'Launch')).toContain('estimated');
  });

  it('never passes off a direction read before the monitor was aimed', () => {
    const unaimed = makeShot({ camera_launch: { aim_status: 'unset' } });
    expect(stat(render(unaimed), 'Direction')).toMatch(/not aimed.*shot-view__digits--faint/s);
    const html = render(unaimed, { phone: true });
    expect(sentence(html)).toContain('Left or right not known: camera not aimed.');
    expect(sentence(html)).not.toContain('Finished');
    expect(stat(html, 'Direction')).toMatch(/not aimed.*shot-view__digits--outlined/s);
    const turned = render(makeShot({ camera_launch: { aim_status: 'moved' }, launch_angle_horizontal: null }), {
      phone: true,
    });
    expect(sentence(turned)).toContain('camera not aimed');
  });

  it('names an experimental club path and a simulated shot for what they are', () => {
    const path = makeShot({
      club_path_deg: null,
      experimental_fused_club_path_deg: 2.1,
      experimental_fused_status: 'candidate_available',
      experimental_fused_club_path_confidence: 'low',
    });
    expect(plain(render(path, { pinned: 'club_path' }))).toContain('estimated');
    const simulated = plain(render(makeShot({ mode: 'mock' }), { pinned: 'ball_speed' }));
    expect(simulated).toContain('simulated');
    expect(simulated).not.toContain('measured');
  });

  it('keeps the status line in view over the full screen number', () => {
    const room = render(makeShot(), { big: true, status: 'No ball seen' }).split('shot-view__room"')[1];
    expect(room).toContain('No ball seen');
  });

  it('speaks every language it is offered in', () => {
    setActiveLocale('fr');
    expect(plain(hero(render(makeShot())))).toContain('Moyenne 138');
    expect(sentence(render(makeShot(), { phone: true }))).toBe('7 yds de plus que d’habitude. Arrivée 7 yds à droite.');
  });
});
