import { describe, expect, it } from 'vitest';
import { t } from '../../i18n';
import type { CameraAimLevel, CameraAimReport, CameraAimState } from '../../services/cameraAim';
import { bubbleOffset, cameraSetFailure, levelReading, squareDetail, squareLine } from './squareLevel';

function report(overrides: Partial<CameraAimReport> = {}): CameraAimState {
  return {
    kind: 'report',
    report: {
      status: 'set',
      verdict: 'square',
      usable: true,
      bump_deg: 0.4,
      turn_deg: 0.4,
      turn_direction: 'left',
      scene_match: 0.93,
      target_yaw_deg: 1.66,
      swings: { count: 0, needed: 3, median_hla_axis_deg: null, kept: 0 },
      level: null,
      ...overrides,
    },
  };
}

const LEVEL: CameraAimLevel = {
  pitch_deg: -1.196,
  roll_deg: 2.81,
  pitch_change_deg: 0.2,
  roll_change_deg: 0.4,
  calibrated: true,
};

describe('squareLine', () => {
  it('is green when the monitor stands behind the ball', () => {
    const line = squareLine(report({ verdict: 'behind_ball', ball_line: { ball_seen: true, used: true } }), t);
    expect(line).toEqual({ tone: 'good', text: 'Behind the ball ✓' });
  });

  it('is never green held in the air, moving, or with no ball in view', () => {
    // 24.7 deg nose up, 5.1 deg left side down, a bright spot taken for the ball
    const tilted = squareLine(
      report({
        verdict: 'level',
        ball_line: { ball_seen: true, used: true, slide_in: 0.2, slide_direction: 'left' },
        setup_check: { level: 'tilted', moving: false, ball: [] },
        level: { ...LEVEL, pitch_deg: 24.7, roll_deg: 5.1 },
      }),
      t
    );
    expect(tilted).toEqual({ tone: 'bad', text: 'Level the monitor' });
    expect(squareLine(report({ verdict: 'hold_still' }), t)).toEqual({ tone: 'warn', text: 'Hold still' });
    expect(squareLine(report({ verdict: 'no_ball' }), t)).toEqual({ tone: 'bad', text: 'No ball seen' });
    // level on a dark floor, nothing in view
    expect(squareLine(report({ verdict: 'too_dark' }), t)).toEqual({ tone: 'bad', text: 'Too dark' });
  });

  it('keeps the reason in front of the missing ball it causes', () => {
    const lost = { ball_seen: false, used: false };
    expect(squareLine(report({ verdict: 'too_dark', ball_line: lost }), t).text).toBe('Too dark');
    expect(squareLine(report({ verdict: 'level', ball_line: lost }), t).text).toBe('Level the monitor');
    expect(squareLine(report({ verdict: 'no_camera', ball_line: lost }), t).text).toBe('No camera picture');
    for (const verdict of ['behind_ball', 'square', 'unknown', 'turned', 'hidden'] as const) {
      expect(squareLine(report({ verdict, ball_line: lost }), t)).toEqual({ tone: 'bad', text: 'No ball seen' });
    }
    // no ball reading at all is not a ball either
    expect(squareLine(report({ verdict: 'behind_ball' }), t).tone).toBe('bad');
  });

  it('says how far to slide the monitor to stand behind the ball', () => {
    const near = report({
      verdict: 'slide',
      ball_line: { ball_seen: true, used: true, slide_in: 2.1, slide_direction: 'left' },
    });
    expect(squareLine(near, t)).toEqual({ tone: 'warn', text: 'Slide it 2.1 in left' });
    expect(squareDetail(near, t)).toBe('Until the ball is on the dashed line');
    const far = report({
      verdict: 'slide',
      ball_line: { ball_seen: true, used: false, slide_in: 22, slide_direction: 'right' },
    });
    expect(squareLine(far, t)).toEqual({ tone: 'bad', text: 'Slide it 22.0 in right' });
    expect(squareDetail(far, t)).toContain('Not behind the ball');
  });

  it('is green when square', () => {
    expect(squareLine(report(), t)).toEqual({ tone: 'good', text: 'Square ✓' });
    expect(squareDetail(report(), t)).toBeNull();
  });

  it('says how far and which way it turned: amber up to 3 degrees, red beyond', () => {
    const little = report({ verdict: 'turned', bump_deg: -2.4, turn_deg: 2.4, turn_direction: 'right' });
    expect(squareLine(little, t)).toEqual({ tone: 'warn', text: 'Turned 2.4° right' });
    expect(squareDetail(little, t)).toBe('Turn it until the lines meet, or set a new line');
    const far = report({ verdict: 'off', bump_deg: 4.1, turn_deg: 4.1, turn_direction: 'left' });
    expect(squareLine(far, t)).toEqual({ tone: 'bad', text: 'Turned 4.1° left' });
  });

  it('is red and says sideways is off when the monitor moved', () => {
    const measured = report({ status: 'moved', verdict: 'moved', turn_deg: 10.17, turn_direction: 'right' });
    expect(squareLine(measured, t)).toEqual({ tone: 'bad', text: 'Turned 10.2° right' });
    expect(squareDetail(measured, t)).toContain('Sideways is off');
    const lost = report({ status: 'moved', verdict: 'moved', bump_deg: null, turn_deg: null, turn_direction: null });
    expect(squareLine(lost, t).text).toBe('Monitor moved');
  });

  it('is red when the line was never set', () => {
    const unset = report({ status: 'unset', verdict: 'unset', turn_deg: null, turn_direction: null });
    expect(squareLine(unset, t)).toEqual({ tone: 'bad', text: 'No straight line' });
    expect(squareDetail(unset, t)).toContain('Sideways is off');
  });

  it('is muted while the background is hidden, waiting, or without a picture', () => {
    expect(squareLine(report({ verdict: 'hidden' }), t).tone).toBe('muted');
    expect(squareDetail(report({ verdict: 'hidden' }), t)).toBe('Step out of the picture');
    expect(squareDetail(report({ verdict: 'unknown' }), t)).toBe('Checked after your next swing');
    expect(squareLine(report({ verdict: 'no_camera' }), t).text).toBe('No camera picture');
    expect(squareLine({ kind: 'loading' }, t).text).toBe('Checking…');
  });

  it('says why there is no reading', () => {
    const text = (reason: string) => squareLine({ kind: 'unavailable', reason }, t).text;
    expect(text('recorder_offline')).toBe('Recorder not running');
    expect(text('radar_not_answering')).toBe('Recorder not running');
    expect(text('camera_launch_off')).toBe('Camera launch is off');
    expect(text('no_recorder')).toBe('No swing recorder');
    expect(text('whatever')).toBe("Can't check right now");
  });

  it('names the light, the ball and the corner to see to', () => {
    expect(squareDetail(report({ verdict: 'too_dark' }), t)).toBe('Turn on a light');
    expect(squareDetail(report({ verdict: 'no_ball' }), t)).toBe('Put a ball on the dashed line');
    const tilted = { ...LEVEL, pitch_change_deg: -9, roll_change_deg: 0 };
    expect(squareDetail(report({ verdict: 'level', level: tilted }), t)).toBe('Raise the front');
  });
});

describe('levelReading', () => {
  const read = (level: CameraAimLevel | null, extra: Partial<CameraAimReport> = {}) => {
    const state = report({ level, ...extra });
    if (state.kind !== 'report') throw new Error('not a report');
    return levelReading(state.report, t);
  };
  const tilted = (pitch: number, roll: number) => read({ ...LEVEL, pitch_change_deg: pitch, roll_change_deg: roll });

  it('gives the change since calibration in words', () => {
    expect(read(LEVEL)).toMatchObject({ tone: 'good', text: 'Level', raise: null });
    expect(read(LEVEL).parts).toEqual(['Front 0.2° up', 'Left side 0.4° down']);
    expect(tilted(-0.3, -1.25).parts).toEqual(['Front 0.3° down', 'Right side 1.3° down']);
    expect(tilted(0, 0.01).parts).toEqual(['Front to back level', 'Side to side level']);
  });

  it('uses the reading itself before the camera is calibrated', () => {
    const raw = { ...LEVEL, pitch_change_deg: null, roll_change_deg: null, calibrated: false };
    expect(read(raw).parts).toEqual(['Front 1.2° down', 'Left side 2.8° down']);
  });

  it('leaves out a roll the calibration never had', () => {
    expect(read({ ...LEVEL, roll_change_deg: null }).parts).toEqual(['Front 0.2° up']);
  });

  it.each([
    [-3, 0, 'Raise the front'],
    [3, 0, 'Raise the back'],
    [0, 3, 'Raise the left side'],
    [0, -3, 'Raise the right side'],
    [-3, 3, 'Raise the front left corner'],
    [-3, -3, 'Raise the front right corner'],
    [3, 3, 'Raise the back left corner'],
    [3, -3, 'Raise the back right corner'],
  ])('names the low edge or corner to raise (%s, %s)', (pitch, roll, raise) => {
    expect(tilted(pitch, roll)).toMatchObject({ tone: 'warn', text: 'Almost level', raise });
  });

  it('is red past what the recorder accepts, and goes by its word when it gives one', () => {
    expect(tilted(8.5, 0)).toMatchObject({ tone: 'bad', text: 'Level the monitor' });
    const check = (level: 'tilted' | 'unreadable' | null) =>
      read({ ...LEVEL, pitch_change_deg: 5 }, { setup_check: { level, moving: false, ball: [] } });
    expect(check('tilted').tone).toBe('bad');
    expect(check(null).tone).toBe('warn');
    expect(check('unreadable')).toMatchObject({ tone: 'muted', text: 'No tilt reading', tilt: null });
  });

  it('says when there is no tilt sensor', () => {
    expect(read(null)).toMatchObject({ tone: 'muted', text: 'No tilt sensor', tilt: null, parts: [] });
  });
});

describe('bubbleOffset', () => {
  it('floats to the high side and never leaves the glass', () => {
    expect(bubbleOffset({ pitch: 4, roll: 0 }).y).toBeCloseTo(-0.5);
    expect(bubbleOffset({ pitch: 0, roll: 4 }).x).toBeCloseTo(0.5);
    const far = bubbleOffset({ pitch: 24.7, roll: 5.1 });
    expect(Math.hypot(far.x, far.y)).toBeCloseTo(1);
  });
});

describe('cameraSetFailure', () => {
  it('is silent when the camera line was set or not tried', () => {
    expect(cameraSetFailure(undefined, t)).toBeNull();
    expect(cameraSetFailure({ ok: true }, t)).toBeNull();
  });

  it('says what to do for each refusal', () => {
    expect(cameraSetFailure({ ok: false, reason: 'too_few_swings', needed: 2 }, t)).toBe(
      'Hit 2 more full swings at your target'
    );
    expect(cameraSetFailure({ ok: false, reason: 'moved_since_swings', needed: 3 }, t)).toContain('turned since');
    expect(cameraSetFailure({ ok: false, reason: 'moving' }, t)).toContain('Something moved');
    expect(cameraSetFailure({ ok: false, reason: 'busy' }, t)).toContain('Press Set again');
    expect(cameraSetFailure({ ok: false, reason: 'no_camera' }, t)).toContain("camera isn't running");
    expect(cameraSetFailure({ ok: false, reason: 'recorder_offline' }, t)).toContain("recorder isn't running");
    expect(cameraSetFailure({ ok: false, reason: 'odd' }, t)).toBe('Try again');
  });
});
