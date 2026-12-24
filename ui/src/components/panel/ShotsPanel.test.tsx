import type { ComponentProps } from 'react';
import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { Shot } from '../../types/shot';
import { ShotsPanel } from './ShotsPanel';

function text(html: string): string {
  return html.replace(/<!-- -->/g, '');
}

function makeShot(overrides: Partial<Shot> = {}): Shot {
  return {
    ball_speed_mph: 92,
    club_speed_mph: 68,
    smash_factor: 1.35,
    estimated_carry_yards: 210,
    carry_range: [205, 215],
    club: 'driver',
    profile_id: 'james',
    profile_name: 'James',
    timestamp: '2026-08-19T10:00:00Z',
    peak_magnitude: 100,
    launch_angle_vertical: 13.4,
    launch_angle_horizontal: null,
    launch_angle_confidence: 0.8,
    angle_source: 'radar',
    club_angle_deg: null,
    club_path_deg: null,
    spin_axis_deg: null,
    spin_rpm: 2650,
    spin_confidence: 0.9,
    spin_quality: 'high',
    spin_source: 'measured',
    spin_method: null,
    carry_spin_adjusted: null,
    ...overrides,
  };
}

const render = (shots: Shot[], props: Partial<ComponentProps<typeof ShotsPanel>> = {}) =>
  text(
    renderToString(
      <ShotsPanel
        shots={shots}
        profileId="james"
        profileName="James"
        practiceRecords={[]}
        onDeleteShot={() => {}}
        onReplay={() => {}}
        {...props}
      />
    )
  );

const alex = (overrides: Partial<Shot> = {}) =>
  makeShot({ profile_id: 'alex', profile_name: 'Alex', timestamp: 'x', ...overrides });
const numbers = (html: string) => [...html.matchAll(/shots-panel__index">(\d+)</g)].map((m) => m[1]);
const headings = (html: string) =>
  [...html.matchAll(/role="columnheader"[^>]*><button[^>]*><span>([^<]+)</g)].map((m) => m[1]);

describe('ShotsPanel', () => {
  it('shows an empty state before any shots', () => {
    const html = render([]);

    expect(html).toContain('No shots yet');
    expect(html).not.toContain('shots-panel__row-main');
  });

  it('lists the current player newest first, says how many, and marks the sorted heading', () => {
    const html = render([
      makeShot({ timestamp: 'a' }),
      alex(),
      makeShot({ timestamp: 'b' }),
      makeShot({ timestamp: 'c' }),
    ]);

    expect(numbers(html)).toEqual(['3', '2', '1']);
    expect(html).toContain('<span role="status">3</span>');
    expect(html).not.toContain('Alex');
    expect(html.match(/aria-sort="descending"/g)).toHaveLength(1);
    expect(headings(html)).toEqual([
      'No.',
      'Club',
      'Ball speed',
      'Club speed',
      'Launch',
      'Direction',
      'Spin',
      'Carry',
      'When',
    ]);
  });

  it('names the player of each shot once everybody is shown', () => {
    const html = render([makeShot({ timestamp: 'a' }), alex()], { initialFilter: { player: null } });

    expect(headings(html)[1]).toBe('Player');
    expect(html).toContain('role="cell">Alex</div>');
    expect(html).toContain('role="cell">James</div>');
    expect(html).toContain('Clear');
  });

  it('counts what the filters leave', () => {
    const html = render([makeShot({ timestamp: 'a' }), makeShot({ timestamp: 'b', club: 'pw' })], {
      initialFilter: { club: 'pw' },
    });

    expect(html).toContain('<span role="status">1 of 2</span>');
    expect(html).toContain('aria-label="Filter by club: PW"');
    expect(numbers(html)).toEqual(['2']);
  });

  it('offers every player as a tile with a count', () => {
    const html = render([makeShot({ timestamp: 'a' }), alex(), alex({ timestamp: 'y' })], { initialPicking: 'player' });

    expect(html).toContain('aria-label="Everyone, 3"');
    expect(html).toContain('aria-label="Alex, 2"');
    expect(html).toMatch(/aria-pressed="true" aria-label="James, 1"/);
  });

  it('offers everybody’s shots to a player without any', () => {
    const html = render([alex()]);

    expect(html).toContain('No shots here');
    expect(html).toContain('Show every shot');
  });

  it('shows each number, and the carry Live shows', () => {
    const html = render([
      makeShot({ estimated_carry_yards: 119, carry_spin_adjusted: 143, launch_angle_horizontal: -2.6 }),
    ]);

    for (const value of ['92.0', '68.0', '13.4', '2.6 L', '2,650', '143']) {
      expect(html).toContain(`<span class="page__number">${value}</span>`);
    }
    expect(html).not.toContain('>119<');
  });

  it('says once in the heading that every spin is estimated', () => {
    expect(render([makeShot({ spin_source: 'calculated' })]).match(/<small>estimated/g)).toHaveLength(2);
    expect(
      render([makeShot({ spin_source: 'calculated', carry_spin_adjusted: 143 })]).match(/<small>estimated/g)
    ).toHaveLength(1);
  });

  it('gives the reason in place of a missing number', () => {
    const html = render([makeShot({ club_speed_mph: null, launch_angle_vertical: null, spin_rpm: null })]);

    expect(html).toContain('>Club not seen<');
    expect(html).toContain('>Launch not seen<');
    expect(html).toContain('>Direction not seen<');
    expect(html).not.toContain('—');
  });

  it('shows a putt with its roll and no flight', () => {
    const html = render([makeShot({ club: 'putter', carry_spin_adjusted: 0, roll_distance_ft: 19.7 })]);

    expect(html).toContain('>20 ft<');
    expect(html).toContain('Putt: it rolled, no flight');
  });

  it('shows a swing-speed rep with its implement and its readings', () => {
    const html = render([
      makeShot({
        mode: 'swing-speed',
        club: 'Swing Speed',
        training_implement_label: 'Stack 100g',
        swing_speed_reading_count: 7,
        swing_speed_trigger_mph: 60,
        swing_speed_duration_ms: 120,
      }),
    ]);

    expect(html).toContain('>Stack 100g<');
    expect(html).toContain('7 readings · 60.0 mph trigger · 120 ms');
    expect(html).toContain('>Swing only<');
  });

  it('opens a shot with everything that can be done with it', () => {
    const camera_replay = {
      id: 'replay-123',
      frame_count: 99,
      trigger_frame: 73,
      playback_fps: 60,
      duration_seconds: 1.65,
      display_mirror_horizontal: true,
    };
    const html = render([makeShot({ timestamp: 'a', camera_replay })], { initialOpen: 'a' });

    expect(html).toContain('role="dialog" aria-modal="true" aria-label="Ball 1, Driver"');
    for (const button of ['Close', 'Compare', 'Replay', 'Delete']) {
      expect(html).toContain(`>${button}</button>`);
    }
  });

  it('deletes a stored shot too, but not one whose time was not kept, and replays neither', () => {
    const at = '2026-01-01T12:00:00Z';
    expect(render([makeShot({ timestamp: at, stored: true })], { initialOpen: at })).toContain('>Delete</button>');
    const html = render([makeShot({ timestamp: 'stored-9', stored: true })], { initialOpen: 'stored-9' });

    expect(html).toContain('role="dialog"');
    expect(html).not.toContain('>Replay</button>');
    expect(html).not.toContain('>Delete</button>');
  });
});
