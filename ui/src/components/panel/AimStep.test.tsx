import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { AimVerdict, CameraAimBallLine, CameraAimState, CameraAimView } from '../../services/cameraAim';
import { AimStep } from './AimStep';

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

const SLIDE: CameraAimBallLine = { ball_seen: true, used: true, slide_in: 4.3, slide_direction: 'right' };

function aim(
  verdict: AimVerdict,
  view: CameraAimView | null | undefined = VIEW,
  ballLine: CameraAimBallLine | null = SLIDE
): CameraAimState {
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
      ball_line: ballLine,
      swings: { count: 0, needed: 3, median_hla_axis_deg: null, kept: 0 },
      level: null,
      view,
    },
  };
}

const render = (state: CameraAimState, picture: string | null = 'blob:1') =>
  renderToString(<AimStep aim={state} picture={picture} error={null} foot={null} onNewLine={() => {}} />);

describe('AimStep live picture', () => {
  it('draws the guide, the line and the ball over the picture', () => {
    const html = render(aim('slide'));
    expect(html).toContain('src="blob:1"');
    expect(html).toContain('viewBox="0 0 640 400"');
    expect(html).toContain('points="320,10 320,390"');
    expect(html).toContain('points="361,10 360,390"');
    expect(html).toContain('cx="360.5"');
    expect(html).toContain('aim-picture__overlay tone--warn');
    expect(html).toContain('Until the ball is on the dashed line');
  });

  it('turns green and stops asking once lined up', () => {
    const html = render(aim('behind_ball'));
    expect(html).toContain('aim-picture__overlay tone--good');
    expect(html).not.toContain('setup-step__detail');
  });

  it.each(['square', 'unknown', 'turned', 'hidden'] as const)(
    'is never green while the ball line has no ball (%s)',
    (verdict) => {
      const html = render(aim(verdict, { ...VIEW, line: null, ball: null }, { ball_seen: false, used: false }));
      expect(html).toContain('No ball seen');
      expect(html).toContain('Put a ball on the dashed line');
      expect(html).toContain('tone--bad');
      expect(html).not.toContain('tone--good');
    }
  );

  it('still says there is no camera picture when that is why there is no ball', () => {
    expect(render(aim('no_camera', null, { ball_seen: false, used: false }))).toContain('No camera picture');
  });

  it('does not ask for a ball when the ball line is off', () => {
    const html = render(aim('hidden', { ...VIEW, line: null, ball: null }, null));
    expect(html).toContain('Step out of the picture');
    expect(html).not.toContain('No ball seen');
  });

  it('asks for a turn when the straight line was set by hand', () => {
    expect(render(aim('off', { ...VIEW, ball: null }, null))).toContain('Turn it until the lines meet');
  });

  it('shows the plain picture from a recorder that sends no lines', () => {
    const html = render(aim('square', undefined));
    expect(html).toContain('src="blob:1"');
  });

  it.each(['too_dark', 'no_ball', 'level', 'hold_still'] as const)('is never green on %s', (verdict) => {
    const html = render(aim(verdict, { ...VIEW, line: null, ball: null }));
    expect(html).not.toContain('tone--good');
    expect(html).toContain('src="blob:1"');
  });

  it('offers a new line only when the set one is the problem', () => {
    expect(render(aim('moved', VIEW, null))).toContain('Set a new line');
    expect(render(aim('unset', VIEW, null))).toContain('Set a new line');
    expect(render(aim('slide'))).not.toContain('Set a new line');
  });

  it('turns the line through the ball on and off while the recorder answers', () => {
    expect(render(aim('slide'))).toMatch(/aria-pressed="true"><span>Aim: line through the ball/);
    expect(render(aim('square', VIEW, null))).toMatch(/aria-pressed="false"><span>Aim: line through the ball/);
    expect(render({ kind: 'unavailable', reason: 'recorder_offline' })).not.toContain('aria-pressed');
  });

  it('keeps the words alone without a picture or a recorder', () => {
    expect(render(aim('slide'), null)).not.toContain('aim-picture');
    expect(render({ kind: 'unavailable', reason: 'recorder_offline' })).not.toContain('aim-picture');
  });
});
