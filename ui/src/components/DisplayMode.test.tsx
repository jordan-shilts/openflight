import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { CameraCaptureSettings } from '../stores/useCameraStore';
import type { Shot } from '../types/shot';
import { DisplayMode } from './DisplayMode';

const captureSettings: CameraCaptureSettings = {
  available: true,
  enabled: true,
  running: true,
};

const shot: Shot = {
  ball_speed_mph: 151.2,
  club_speed_mph: 101.1,
  smash_factor: 1.5,
  estimated_carry_yards: 254,
  carry_range: [244, 264],
  club: 'driver',
  timestamp: '2026-05-18T12:00:00Z',
  peak_magnitude: 42,
  launch_angle_vertical: 13.4,
  launch_angle_horizontal: -1.2,
  launch_angle_confidence: 0.82,
  angle_source: 'radar',
  club_angle_deg: 1.1,
  club_path_deg: 2.5,
  spin_axis_deg: -3.1,
  spin_rpm: 2450,
  spin_confidence: 0.8,
  spin_quality: 'high',
  spin_source: 'calculated',
  carry_spin_adjusted: 261,
};

describe('DisplayMode', () => {
  it('renders latest shot metrics and recent shot strip', () => {
    const html = renderToString(
      <DisplayMode connected captureSettings={captureSettings} latestShot={shot} shots={[shot]} />
    );

    expect(html).toContain('OpenFlight Display');
    expect(html).toContain('151.2');
    expect(html).toContain('261');
    expect(html).toContain('Monitor connected');
    expect(html).toContain('display-shot-chip__number');
    expect(html).toContain('metric-card--emphasis');
    expect(html).not.toContain('display-metric');
  });

  it('shows a putt as a roll in feet, in the metric and the recent strip', () => {
    const putt: Shot = { ...shot, club: 'putter', ball_speed_mph: 6, carry_spin_adjusted: 0, roll_distance_ft: 19.7 };
    const html = renderToString(
      <DisplayMode connected captureSettings={captureSettings} latestShot={putt} shots={[putt]} />
    ).replace(/<!-- -->/g, '');

    expect(html).toContain('>Roll<');
    expect(html).toContain('20 ft');
    expect(html).not.toContain('0 yds');
  });

  it('says when a strike no radar read has an estimated ball speed', () => {
    const render = (s: Shot) =>
      renderToString(<DisplayMode connected captureSettings={captureSettings} latestShot={s} shots={[s]} />);
    const estimated = render({ ...shot, ball_speed_source: 'estimated', carry_spin_adjusted: null });
    const measured = render({ ...shot, ball_speed_source: 'radar', carry_spin_adjusted: null });

    expect(estimated).toContain('estimated: Speed not timed');
    expect(measured).not.toContain('Speed not timed');
  });

  it('waits for the first swing without empty numbers, and never looks ready when not connected', () => {
    const render = (connected: boolean) =>
      renderToString(
        <DisplayMode connected={connected} captureSettings={captureSettings} latestShot={null} shots={[]} />
      );

    expect(render(true)).toContain('Your first swing will show here');
    expect(render(true)).not.toContain('metric-card');
    expect(render(false)).not.toContain('Your first swing will show here');
    expect(render(false).match(/Monitor not connected/g)).toHaveLength(2);
  });

  it('does not request a preview when camera capture is unavailable', () => {
    const html = renderToString(
      <DisplayMode connected captureSettings={{ available: false }} latestShot={shot} shots={[shot]} />
    );

    expect(html).not.toContain('/api/camera/preview.jpg');
    expect(html).toContain('Camera unavailable');
  });

  it('says why a club angle the camera tried for is missing', () => {
    const rejectedShot: Shot = {
      ...shot,
      club_angle_deg: null,
      club_path_deg: null,
      experimental_attack_angle_status: 'rejected_no_club_track',
      experimental_club_path_status: 'rejected_no_pre_impact_frames',
    };

    const html = renderToString(
      <DisplayMode connected captureSettings={captureSettings} latestShot={rejectedShot} shots={[rejectedShot]} />
    );

    expect(html.match(/Club not clear enough/g)).toHaveLength(2);
  });
});
