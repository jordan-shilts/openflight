import { describe, expect, it } from 'vitest';
import { t } from '../../i18n';
import type { CameraAimLevel, CameraAimReport, CameraAimState } from '../../services/cameraAim';
import { cameraSetFailure, levelLine, squareLine } from './squareLevel';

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

  it('says why no ball can be seen before saying it cannot', () => {
    const ball_line = { ball_seen: false, used: false };
    const says = (verdict: CameraAimReport['verdict']) => squareLine(report({ verdict, ball_line }), t)?.text;

    expect(says('too_dark')).toBe('Too dark');
    expect(says('level')).toBe('Level the monitor');
    expect(says('hold_still')).toBe('Hold still');
    expect(says('square')).toBe("Can't see the ball");
  });

  it('says how far to slide the monitor to stand behind the ball', () => {
    const near = squareLine(
      report({
        verdict: 'slide',
        ball_line: { ball_seen: true, used: true, slide_in: 2.1, slide_direction: 'left' },
      }),
      t
    );
    expect(near).toEqual({ tone: 'warn', text: 'Behind the ball, 2.1 in off — slide it left' });
    const far = squareLine(
      report({
        verdict: 'slide',
        ball_line: { ball_seen: true, used: false, slide_in: 22, slide_direction: 'right' },
      }),
      t
    );
    expect(far).toEqual({ tone: 'bad', text: 'Not behind the ball — slide the monitor 22.0 in right' });
  });

  it('is green when square', () => {
    expect(squareLine(report(), t)).toEqual({ tone: 'good', text: 'Square ✓' });
  });

  it('says how far and which way it turned, amber up to 3 degrees', () => {
    expect(
      squareLine(report({ verdict: 'turned', bump_deg: -2.4, turn_deg: 2.4, turn_direction: 'right' }), t)
    ).toEqual({ tone: 'warn', text: 'Turned 2.4° right — turn it back or press Set' });
  });

  it('is red beyond 3 degrees', () => {
    const line = squareLine(report({ verdict: 'off', bump_deg: 4.1, turn_deg: 4.1, turn_direction: 'left' }), t);
    expect(line).toEqual({ tone: 'bad', text: 'Turned 4.1° left — turn it back or press Set' });
  });

  it('is red and says sideways is off when the monitor moved', () => {
    const measured = report({
      status: 'moved',
      verdict: 'moved',
      usable: false,
      turn_deg: 10.17,
      turn_direction: 'right',
    });
    expect(squareLine(measured, t)).toEqual({
      tone: 'bad',
      text: 'Turned 10.2° right — sideways is off. Turn it back or press Set',
    });
    const lost = report({ status: 'moved', verdict: 'moved', bump_deg: null, turn_deg: null, turn_direction: null });
    expect(squareLine(lost, t)?.text).toBe('Monitor moved — sideways is off. Press Set');
  });

  it('is red when the line was never set', () => {
    expect(squareLine(report({ status: 'unset', verdict: 'unset', turn_deg: null, turn_direction: null }), t)).toEqual({
      tone: 'bad',
      text: 'Straight line not set — press Set',
    });
  });

  it('is muted while the background is hidden, waiting, or without a picture', () => {
    expect(squareLine(report({ verdict: 'hidden' }), t)?.tone).toBe('muted');
    expect(squareLine(report({ verdict: 'unknown' }), t)?.text).toBe('Checked after your next swing');
    expect(squareLine(report({ verdict: 'no_camera' }), t)?.text).toBe('No camera picture');
    expect(squareLine({ kind: 'loading' }, t)?.text).toBe('Checking…');
  });

  it('says why there is no reading, and hides without a recorder', () => {
    expect(squareLine({ kind: 'unavailable', reason: 'recorder_offline' }, t)?.text).toBe(
      "The swing recorder isn't running"
    );
    expect(squareLine({ kind: 'unavailable', reason: 'camera_launch_off' }, t)?.text).toBe('The camera launch is off');
    expect(squareLine({ kind: 'unavailable', reason: 'whatever' }, t)?.text).toBe("Can't check the aim right now");
    expect(squareLine({ kind: 'unavailable', reason: 'no_recorder' }, t)).toBeNull();
  });
});

describe('levelLine', () => {
  it('gives the change since calibration in words', () => {
    expect(levelLine(LEVEL, t)).toBe('Level: 0.2° nose-up, 0.4° left side down');
    expect(levelLine({ ...LEVEL, pitch_change_deg: -0.3, roll_change_deg: -1.25 }, t)).toBe(
      'Level: 0.3° nose-down, 1.3° right side down'
    );
  });

  it('says level when there is no change', () => {
    expect(levelLine({ ...LEVEL, pitch_change_deg: 0.0, roll_change_deg: 0.01 }, t)).toBe(
      'Level: level front to back, level side to side'
    );
  });

  it('uses the reading itself before the camera is calibrated', () => {
    const raw = { ...LEVEL, pitch_change_deg: null, roll_change_deg: null, calibrated: false };
    expect(levelLine(raw, t)).toBe('Level: 1.2° nose-down, 2.8° left side down');
  });

  it('leaves out a roll the calibration never had', () => {
    expect(levelLine({ ...LEVEL, roll_change_deg: null }, t)).toBe('Level: 0.2° nose-up');
  });

  it('says when there is no tilt sensor', () => {
    expect(levelLine(null, t)).toBe('Level: no tilt sensor');
  });
});

describe('cameraSetFailure', () => {
  it('is silent when the camera line was set or not tried', () => {
    expect(cameraSetFailure(undefined, t)).toBeNull();
    expect(cameraSetFailure({ ok: true }, t)).toBeNull();
  });

  it('says what to do for each refusal', () => {
    expect(cameraSetFailure({ ok: false, reason: 'too_few_swings', needed: 2 }, t)).toBe(
      'Camera line not set: hit 2 more full swings at your target'
    );
    expect(cameraSetFailure({ ok: false, reason: 'moved_since_swings', needed: 3 }, t)).toContain('turned since');
    expect(cameraSetFailure({ ok: false, reason: 'moving' }, t)).toContain('something moved');
    expect(cameraSetFailure({ ok: false, reason: 'busy' }, t)).toContain('Press Set again');
    expect(cameraSetFailure({ ok: false, reason: 'no_camera' }, t)).toContain("camera isn't running");
    expect(cameraSetFailure({ ok: false, reason: 'recorder_offline' }, t)).toContain("recorder isn't running");
    expect(cameraSetFailure({ ok: false, reason: 'odd' }, t)).toBe('Camera line not set. Try again');
  });
});
