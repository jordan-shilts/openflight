import { renderToString } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Shot, ShotTrajectory } from '../../types/shot';
import type { UnitSystem } from '../../utils/units';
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

function render(shot: Shot, animate = false, unitSystem: UnitSystem = 'imperial'): string {
  return text(renderToString(<FlightCard shot={shot} animate={animate} unitSystem={unitSystem} />));
}

function drawnPoints(html: string): string[] {
  return html.match(/class="flight-chart__flight[^"]*" points="([^"]*)"/)?.[1].split(' ') ?? [];
}

describe('FlightCard', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('stays away when there is no flight to draw: a putt, an unsure read, or a shot flown nowhere', () => {
    const { points } = flightOf(263.4, 92.6);
    const onePoint = { ...flightOf(263.4, 92.6), points: points.slice(0, 1) };

    expect(render(makeShot({ club: 'putter', carry_spin_adjusted: 0, trajectory: null }))).toBe('');
    expect(render(makeShot({ ball_speed_source: 'unsure' }))).toBe('');
    expect(render(makeShot({ trajectory: null }))).toBe('');
    expect(render(makeShot({ trajectory: onePoint }))).toBe('');
  });

  it('draws the landed flight as one line with its height in words', () => {
    const html = render(makeShot());

    expect(drawnPoints(html)).toHaveLength(5);
    expect(html).toContain('Apex 93 ft');
    expect(html.match(/<text/g)).toHaveLength(1);
    expect(html).toContain('aria-label="Side view of the flight: carry 263 yds, apex 93 ft"');
  });

  it('draws a low flight lower than a high one', () => {
    const top = (apexFt: number) =>
      Math.min(...drawnPoints(render(makeShot({ trajectory: flightOf(150, apexFt) }))).map((p) => +p.split(',')[1]));

    expect(top(40)).toBeGreaterThan(top(100) + 20);
  });

  it('gives the landing angle and hang time underneath, beside whatever it is handed', () => {
    const html = text(
      renderToString(
        <FlightCard shot={makeShot()} animate={false} unitSystem="imperial">
          <button type="button">Replay flight</button>
        </FlightCard>
      )
    );

    expect(html).toContain('<dt>Landing angle</dt><dd>38.4°</dd>');
    expect(html).toContain('<dt>Hang time</dt><dd>6.0 s</dd>');
    expect(html).toMatch(/<\/dl><button type="button">Replay flight/);
  });

  it('switches to meters for metric units', () => {
    const html = render(makeShot(), false, 'metric');

    expect(html).toContain('Apex 28 m');
    expect(html).toContain('carry 240 m');
  });

  it('starts an arriving shot at launch, with its height still hidden', () => {
    const html = render(makeShot(), true);

    expect(drawnPoints(html)).toHaveLength(2);
    expect(html).not.toContain('Apex 93 ft');
  });

  it('skips the animation when the viewer prefers reduced motion', () => {
    vi.stubGlobal('window', { matchMedia: (query: string) => ({ matches: query.includes('reduce') }) });

    const html = render(makeShot(), true);

    expect(drawnPoints(html)).toHaveLength(5);
    expect(html).toContain('Apex 93 ft');
  });

  it('breaks the line of an estimated flight and names every number that rests on it', () => {
    const html = render(makeShot({ angle_source: 'estimated' }));

    expect(html).toContain('flight-chart__flight--estimated');
    expect(html).toContain('Apex 93 ft estimated');
    expect(html).toContain('38.4° estimated');
    expect(html).toContain('6.0 s estimated');
    expect(render(makeShot())).not.toContain('estimated');
  });
});
