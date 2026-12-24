import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { Shot } from '../../types/shot';
import { faceShare } from './clubDelivery';
import { ClubNotes, ClubPanel } from './ClubPanel';

/** React SSR splits interpolated text with comment markers; drop them. */
function text(html: string): string {
  return html.replace(/<!-- -->/g, '');
}

function makeShot(overrides: Partial<Shot> = {}): Shot {
  return {
    shot_number: 4,
    ball_speed_mph: 112,
    club_speed_mph: 84,
    smash_factor: 1.33,
    estimated_carry_yards: 160,
    carry_range: [155, 165],
    club: '7-iron',
    timestamp: '2026-11-07T22:00:00Z',
    peak_magnitude: 100,
    launch_angle_vertical: 16.4,
    launch_angle_horizontal: 1.5,
    launch_angle_confidence: 0.8,
    angle_source: 'radar',
    club_angle_deg: -4.0,
    club_path_deg: 2.5,
    spin_axis_deg: -1.0,
    spin_rpm: 6800,
    spin_confidence: 0.9,
    spin_quality: 'high',
    spin_source: 'measured',
    carry_spin_adjusted: 161,
    profile_id: 'jordan',
    profile_name: 'Jordan',
    ...overrides,
  };
}

function render(shots: Shot[], { profileId = 'jordan', angles = false } = {}): string {
  return text(
    renderToString(
      <ClubPanel shots={shots} profileId={profileId} profileName="Jordan" clubLabel="7 Iron" initialAngles={angles} />
    )
  );
}

/** The rendered reading cell for one data-reading id. */
function reading(html: string, id: string): string {
  const start = html.indexOf(`data-reading="${id}"`);
  expect(start, id).toBeGreaterThan(-1);
  return html.slice(
    start,
    html.indexOf('data-reading=', start + 1) === -1 ? undefined : html.indexOf('data-reading=', start + 1)
  );
}

describe('ClubPanel', () => {
  /** What this monitor reads: speeds, and no club angles. */
  const noAngles = { club_angle_deg: null, club_path_deg: null };

  it('leads with club speed, ball speed and smash', () => {
    const html = render([makeShot(noAngles)]);

    expect(reading(html, 'club_speed')).toContain('>84.0</strong> mph');
    expect(reading(html, 'ball_speed')).toContain('>112.0</strong> mph');
    expect(reading(html, 'smash')).toContain('>1.33</strong> calculated');
    expect(reading(html, 'smash')).toContain('A clean hit is about 1.34');
    expect(reading(html, 'club_speed')).toContain('Your usual shows after 5 full shots');
  });

  it('leaves out club angles nothing read, and says why behind the "i"', () => {
    const html = render([makeShot(noAngles)], { angles: true });

    expect(html).not.toContain('Face angle');
    expect(html).not.toContain('>Angles<');
    expect(html).not.toContain('No sensor for this');
    expect(html.match(/data-reading=/g)).toHaveLength(3);
    const missing = ['Face angle', 'Club path'].map((label) => ({
      id: label,
      label,
      value: '—',
      source: null,
      note: 'No sensor for this',
    }));
    expect(renderToString(<ClubNotes share={0.77} missing={missing} />)).toContain(
      'Face angle, Club path: No sensor for this'
    );
  });

  it('compares with the usual of earlier full swings, and pictures the last ten club speeds', () => {
    const earlier = Array.from({ length: 12 }, (_, index) =>
      makeShot({ ...noAngles, shot_number: index, timestamp: `earlier-${index}`, club_speed_mph: 80 })
    );
    const other = makeShot({ ...noAngles, club: 'driver', club_speed_mph: 105, timestamp: 'driver' });
    const html = render([...earlier, other, makeShot(noAngles)]);

    expect(reading(html, 'club_speed')).toContain('4 mph faster than usual');
    expect(reading(html, 'ball_speed')).toContain('Your usual speed');
    expect(html).toContain('Club speed, last\u00a010');
    expect(html).toContain('usual 80 mph');
    expect(html).not.toContain('>105<');
    const chip = render([...earlier, makeShot({ ...noAngles, ball_speed_mph: 40, club_speed_mph: 35 })]);
    expect(reading(chip, 'club_speed')).toContain('Short swing, not compared');
  });

  it('says why the club speed is missing', () => {
    const html = render([makeShot({ ...noAngles, club_speed_mph: null, smash_factor: null })]);

    expect(reading(html, 'club_speed')).toContain('—');
    expect(reading(html, 'club_speed')).toContain('Club not seen');
    expect(reading(html, 'smash')).toContain('Club not seen');
    expect(html).toContain('Club speeds show here as you hit');
  });

  it('offers the angles of a shot that has them', () => {
    expect(render([makeShot()])).toContain('>Angles<');
  });

  it('shows top view and side view for the latest shot, each value with its source', () => {
    const html = render([makeShot()], { angles: true });

    expect(html).toContain('Top at impact');
    expect(html).toContain('Side at impact');
    expect(html).toContain('>Speeds<');
    expect(reading(html, 'face_angle')).toContain('1.2<');
    expect(reading(html, 'face_angle')).toContain('° right');
    expect(reading(html, 'club_path')).toContain('2.5<');
    expect(reading(html, 'club_path')).toContain('Measured');
    expect(reading(html, 'face_to_path')).toContain('1.3<');
    expect(reading(html, 'face_to_path')).toContain('° left');
    expect(reading(html, 'face_to_path')).toContain('calculated');
    expect(reading(html, 'attack_angle')).toContain('4.0<');
    expect(reading(html, 'attack_angle')).toContain('° down');
    expect(reading(html, 'dynamic_loft')).toContain('22.5');
    expect(reading(html, 'dynamic_loft')).not.toContain('+22.5');
    expect(reading(html, 'spin_loft')).toContain('26.5');
  });

  it('names the shot and the D-plane share behind the calculated values', () => {
    const html = render([makeShot()]);

    expect(html).toContain('Shot 4 · 7 Iron');
    expect(html).toContain('aria-label="About Club"');
    const notes = renderToString(<ClubNotes share={faceShare('7-iron')} missing={[]} />);
    expect(notes).toContain('about 77% of the start line follows the face');
    expect(notes).toContain('drawn 3× larger');
    expect(notes).toContain('Where the ball met the face is not measured yet.');
    expect(renderToString(<ClubNotes share={faceShare('driver')} missing={[]} />)).toContain('about 85%');
  });

  it('marks camera-fused delivery experimental', () => {
    const html = render(
      [
        makeShot({
          club_path_deg: null,
          club_angle_deg: null,
          experimental_fused_status: 'fused',
          experimental_fused_club_path_deg: 3.1,
          experimental_fused_attack_angle_deg: -3.5,
          experimental_fused_club_path_confidence: 'medium',
          experimental_fused_attack_angle_confidence: 'medium',
        }),
      ],
      { angles: true }
    );

    expect(reading(html, 'club_path')).toContain('Experimental');
    expect(reading(html, 'club_path')).toContain('From the camera');
    expect(reading(html, 'attack_angle')).toContain('Experimental');
  });

  it('shows a dash and the missing input instead of guessing', () => {
    const html = render([makeShot({ angle_source: 'estimated' })], { angles: true });

    expect(reading(html, 'face_angle')).toContain('—');
    expect(reading(html, 'face_angle')).toContain('Direction not seen');
    expect(reading(html, 'face_angle')).not.toContain('°');
    expect(reading(html, 'club_path')).toContain('2.5<');
  });

  it('follows the active golfer and their latest shot', () => {
    const html = render(
      [
        makeShot({ shot_number: 1, club_path_deg: 1.0 }),
        makeShot({ shot_number: 2, club_path_deg: -2.0, profile_id: 'kid' }),
        makeShot({ shot_number: 3, club_path_deg: 0.5, timestamp: '2026-11-07T22:05:00Z' }),
      ],
      { angles: true }
    );

    expect(reading(html, 'club_path')).toContain('0.5<');
    expect(html).toContain('Shot 3');
  });

  it('shows an empty state before the golfer has hit a shot', () => {
    const html = render([makeShot({ profile_id: 'kid' })]);

    expect(html).toContain('No club data yet');
    expect(html).not.toContain('data-reading=');
  });

  it('draws a wood face for a driver and an iron face with grooves for an iron', () => {
    const driver = render([makeShot({ club: 'driver' })]);
    const iron = render([makeShot()]);

    expect(driver).not.toContain('club-panel__groove');
    expect(iron).toContain('club-panel__groove');
  });
});
