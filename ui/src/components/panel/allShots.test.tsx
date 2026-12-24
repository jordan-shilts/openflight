import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { HistoryRow } from '../../services/shotHistory';
import type { Profile } from '../../types/profile';
import type { Shot } from '../../types/shot';
import { computeStats, countShotsByProfile, filterShotsByProfile } from '../../types/shot';
import { allShots, storedShot } from './allShots';
import { BagPanel } from './BagPanel';
import { SessionPanel } from './SessionPanel';
import { ShotsPanel } from './ShotsPanel';
import { StatsPanel } from './StatsPanel';

const profile = (id: string, name: string): Profile => ({ id, name, created_at: '', settings: {} });
const PLAYERS = [profile('morgan', 'Morgan'), profile('taylor', 'Taylor')];

let number = 0;
const row = (overrides: Partial<HistoryRow> = {}): HistoryRow => {
  number += 1;
  return {
    id: `row-${number}`,
    shot_number: number,
    shot_at: new Date(Date.UTC(2026, 10, 1, 12, number)).toISOString(),
    club: '7-iron',
    profile_name: 'Morgan',
    ball_speed_mph: 100,
    club_speed_mph: 75,
    launch_v_deg: 18,
    launch_h_deg: 2,
    carry_yards: 140,
    source: 'measured',
    launch_source: 'camera',
    ...overrides,
  };
};

const onScreen = (overrides: Partial<Shot> = {}): Shot => ({
  ...storedShot(row(), PLAYERS),
  stored: undefined,
  timestamp: new Date().toISOString(),
  shot_number: 500,
  ball_speed_mph: 120,
  ...overrides,
});

const HISTORY = [
  row(),
  row({ ball_speed_source: 'unsure', ball_speed_mph: 170, carry_yards: 260 }),
  row({ ball_speed_source: 'estimated' }),
  row({ launch_source: 'estimated', carry_yards: 90 }),
  row({ launch_v_deg: null, launch_h_deg: null, carry_yards: null }),
  row({ ball_speed_source: null, launch_source: 'radar', club: 'pw' }),
  row({ club: null }),
  row({ shot_number: 500, ball_speed_mph: 120.02, shot_at: new Date().toISOString() }), // on screen too
  row({ deleted: true }),
  row({ source: 'simulated' }),
  row({ profile_name: 'Taylor' }),
];
const SESSION = [onScreen(), onScreen({ timestamp: 'button', shot_number: 501, angle_source: 'mock' as never })];
/** Seven stored that were hit and kept, and the one on screen. */
const SAVED = 8;

describe('all shots', () => {
  const shots = allShots(SESSION, HISTORY, PLAYERS);

  it('has each real shot once, oldest first, under its player', () => {
    expect(countShotsByProfile(shots)).toEqual({ morgan: SAVED, taylor: 1 });
    expect(shots.at(-1)?.stored).toBeUndefined();
  });

  it('keeps a renamed player’s shots, and those of a player who is gone', () => {
    const [renamed, gone] = allShots(
      [],
      [row({ profile_id: 'morgan', profile_name: 'Old name' }), row({ profile_id: 'x', profile_name: 'Parker' })],
      PLAYERS
    );
    expect([renamed.profile_id, renamed.profile_name]).toEqual(['morgan', 'Morgan']);
    expect([gone.profile_id, gone.profile_name]).toEqual(['x', 'Parker']);
  });

  it('shows simulated shots only until a real one is hit', () => {
    const [, simulated] = SESSION;
    expect(allShots([simulated], [], PLAYERS)).toEqual([simulated]);
    expect(allShots(SESSION, [], PLAYERS)).toEqual([SESSION[0]]);
  });

  it('gives every screen the same total', () => {
    const player = { profileId: 'morgan', profileName: 'Morgan' };
    const text = (element: React.ReactElement) => renderToString(element).replace(/<!-- -->/g, '');

    const list = text(
      <ShotsPanel {...player} shots={shots} practiceRecords={[]} onDeleteShot={() => {}} onReplay={() => {}} />
    );
    expect(list).toContain(`<span role="status">${SAVED}</span>`);
    expect(list).toContain('Page 1 of 2');
    expect(
      text(<SessionPanel {...player} shots={shots} practiceRecords={[]} onDeleteShot={() => {}} onReplay={() => {}} />)
    ).toContain(`All shots <small>${SAVED}</small>`);
    expect(
      text(
        <StatsPanel {...player} shots={shots} activeClub="none" profiles={PLAYERS} view="me" onChangeView={() => {}} />
      )
    ).toContain(`All (${SAVED})`);
    expect(
      text(
        <BagPanel
          {...player}
          shots={SESSION.map((shot) => ({ ...shot, profile_id: 'morgan' }))}
          history={HISTORY}
          historyStatus="ready"
          practiceRecords={[]}
          onRetryHistory={() => {}}
          initialSheet
        />
      )
    ).toContain(`${SAVED} shots saved:`);
  });

  it('marks a shot whose numbers are in doubt, and averages none of them', () => {
    const mine = filterShotsByProfile(shots, 'morgan');
    const list = renderToString(
      <ShotsPanel
        profileId="morgan"
        profileName="Morgan"
        shots={mine.slice(0, 6)}
        practiceRecords={[]}
        onDeleteShot={() => {}}
        onReplay={() => {}}
      />
    ).replace(/<!-- -->/g, '');
    expect(list).toContain('170.0</span><small>not confirmed</small>');
    expect(list).toContain('260</span><small>unsure</small>');
    expect(list).toContain('90</span><small>estimated</small>');
    expect(list).toContain('Launch not seen');
    expect(list).not.toContain('NaN');

    const stats = computeStats(mine);
    expect(stats).toMatchObject({ shot_count: SAVED, max_ball_speed: 120, avg_carry_est: 140 });
    expect(computeStats([mine[1]])).toMatchObject({ shot_count: 1, avg_ball_speed: null, avg_carry_est: null });
  });
});
