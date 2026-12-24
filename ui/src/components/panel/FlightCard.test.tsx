import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { Shot, ShotTrajectory } from '../../types/shot';
import { FlightCard } from './FlightCard';

function text(html: string): string {
  return html.replace(/<!-- -->/g, '');
}

function flightOf(carry: number, apexFt: number): ShotTrajectory {
  return {
    points: [
      [0, 0, 0, 0],
      [carry * 0.3, apexFt * 0.7, -0.5, 1.5],
      [carry * 0.55, apexFt, -1, 3],
      [carry * 0.8, apexFt * 0.6, -1.5, 4.5],
      [carry, 0, -2, 6],
    ],
    carry_yards: carry,
    apex_ft: apexFt,
    landing_angle_deg: 38.4,
    flight_time_s: 6,
  };
}

function makeShot(overrides: Partial<Shot> = {}): Shot {
  return {
    ball_speed_mph: 160,
    club_speed_mph: 110,
    smash_factor: 1.45,
    estimated_carry_yards: 250,
    carry_range: [240, 260],
    club: 'driver',
    timestamp: '2026-11-01T10:00:00Z',
    peak_magnitude: 100,
    launch_angle_vertical: 12,
    launch_angle_horizontal: 0,
    launch_angle_confidence: 0.8,
    angle_source: 'radar',
    club_angle_deg: null,
    club_path_deg: null,
    spin_axis_deg: null,
    spin_rpm: 2600,
    spin_confidence: 0.9,
    spin_quality: 'high',
    spin_source: 'measured',
    carry_spin_adjusted: 263,
    trajectory: flightOf(263.4, 92.6),
    profile_id: 'james',
    profile_name: 'James',
    ...overrides,
  };
}

const render = (shot: Shot) => text(renderToString(<FlightCard shot={shot} />));

describe('FlightCard', () => {
  it('stays away when there is no flight: a putt, an unsure read, or a shot flown nowhere', () => {
    const { points } = flightOf(263.4, 92.6);
    const onePoint = { ...flightOf(263.4, 92.6), points: points.slice(0, 1) };

    expect(render(makeShot({ club: 'putter', carry_spin_adjusted: 0, trajectory: null }))).toBe('');
    expect(render(makeShot({ ball_speed_source: 'unsure' }))).toBe('');
    expect(render(makeShot({ trajectory: null }))).toBe('');
    expect(render(makeShot({ trajectory: onePoint }))).toBe('');
  });

  it('gives the landing angle and hang time, beside whatever it is handed', () => {
    const html = text(
      renderToString(
        <FlightCard shot={makeShot()}>
          <button type="button">Replay flight</button>
        </FlightCard>
      )
    );

    expect(html).toContain('<dt>Landing angle</dt><dd>38.4°</dd>');
    expect(html).toContain('<dt>Hang time</dt><dd>6.0 s</dd>');
    expect(html).toMatch(/<\/dl><button type="button">Replay flight/);
  });

  it('names every number that rests on an estimate', () => {
    const html = render(makeShot({ angle_source: 'estimated' }));

    expect(html).toContain('38.4° estimated');
    expect(html).toContain('6.0 s estimated');
    expect(render(makeShot())).not.toContain('estimated');
  });
});
