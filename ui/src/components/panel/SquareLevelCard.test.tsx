import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { AimVerdict, CameraAimState, CameraAimView } from '../../services/cameraAim';
import { SquareLevelCard } from './SquareLevelCard';

const VIEW: CameraAimView = {
  width: 640,
  height: 400,
  guide: [
    [320, 10],
    [320, 390],
  ],
  line: [
    [361, 10],
    [360, 390],
  ],
  ball: { x: 360.5, y: 230, diameter: 14 },
};

function aim(verdict: AimVerdict, view: CameraAimView | null | undefined = VIEW): CameraAimState {
  return {
    kind: 'report',
    report: {
      status: 'set',
      verdict,
      usable: true,
      bump_deg: 0,
      turn_deg: 0,
      turn_direction: 'left',
      scene_match: 0.9,
      target_yaw_deg: 0,
      ball_line: { ball_seen: true, used: true, slide_in: 4.3, slide_direction: 'right' },
      swings: { count: 0, needed: 3, median_hla_axis_deg: null, kept: 0 },
      level: null,
      view,
    },
  };
}

const render = (state: CameraAimState, picture: string | null = 'blob:1') =>
  renderToString(<SquareLevelCard aim={state} picture={picture} />);

describe('SquareLevelCard live picture', () => {
  it('draws the guide, the line and the ball over the picture', () => {
    const html = render(aim('slide'));
    expect(html).toContain('src="blob:1"');
    expect(html).toContain('viewBox="0 0 640 400"');
    expect(html).toContain('points="320,10 320,390"');
    expect(html).toContain('points="361,10 360,390"');
    expect(html).toContain('cx="360.5"');
    expect(html).toContain('aim-picture__overlay square-level__line--warn');
    expect(html).toContain('Slide the monitor until the ball sits on the dashed line');
  });

  it('turns green and stops asking once lined up', () => {
    const html = render(aim('behind_ball'));
    expect(html).toContain('aim-picture__overlay square-level__line--good');
    expect(html).not.toContain('aim-picture__hint');
  });

  it('says so when the ball cannot be found', () => {
    expect(render(aim('unknown', { ...VIEW, line: null, ball: null }))).toContain('find the ball');
  });

  it('asks for a turn when the straight line was set by hand', () => {
    expect(render(aim('off', { ...VIEW, ball: null }))).toContain('Turn the monitor until');
  });

  it('shows the plain picture from a recorder that sends no lines', () => {
    const html = render(aim('square', undefined));
    expect(html).toContain('src="blob:1"');
  });

  it('keeps the words alone without a picture or a recorder', () => {
    expect(render(aim('slide'), null)).not.toContain('aim-picture');
    expect(render({ kind: 'unavailable', reason: 'recorder_offline' })).not.toContain('aim-picture');
  });
});
