import { describe, expect, it } from 'vitest';
import { t } from '../../i18n';
import type { AimVerdict, CameraAimReport, CameraAimState } from '../../services/cameraAim';
import type { RigSetupSnapshot } from '../../stores/useRigSetupStore';
import { firstStepNeeding, overviewKey, setIsNext, setupSteps, type SetupStepId } from './setupSteps';

const HOME = { auto_distance: false, net_enabled: true, net_distance_m: 4.6, ball_height_m: 0.04 };

function rig(overrides: Partial<RigSetupSnapshot> = {}): RigSetupSnapshot {
  return {
    active: 'simulator',
    setups: {
      simulator: { ...HOME, ball_distance_m: 1.4 },
      course: { ...HOME, ball_distance_m: null, auto_distance: true, net_enabled: false },
    },
    radar_height_m: 0.15,
    camera_ready: true,
    scale_samples_needed: 0,
    effective: { ball_distance_m: 1.4, distance_source: 'manual', net_distance_m: 4.6 },
    straight_line: { set: true, shots: 5, shots_needed: 0 },
    ...overrides,
  };
}

function aim(overrides: Partial<CameraAimReport> = {}): CameraAimState {
  return {
    kind: 'report',
    report: {
      status: 'set',
      verdict: 'behind_ball',
      usable: true,
      bump_deg: null,
      turn_deg: null,
      turn_direction: null,
      scene_match: null,
      target_yaw_deg: null,
      ball_line: { ball_seen: true, used: true },
      swings: { count: 0, needed: 3, median_hla_axis_deg: null, kept: 0 },
      level: { pitch_deg: -0.9, roll_deg: 0.3, pitch_change_deg: -0.9, roll_change_deg: 0.3, calibrated: true },
      ...overrides,
    },
  };
}

const NOTHING_KNOWN = { ball_distance_m: null, distance_source: 'none', net_distance_m: null } as const;
const UNSET = { set: false, shots: 0, shots_needed: 3 };

const steps = (snapshot = rig(), state = aim()) => setupSteps(snapshot, state, (metres) => `${metres} m`, t);
const step = (id: SetupStepId, snapshot = rig(), state = aim()) =>
  steps(snapshot, state).find((candidate) => candidate.id === id);

describe('setupSteps', () => {
  it('is all done with a level monitor behind a real ball', () => {
    expect(steps().map(({ status, value }) => [status, value])).toEqual([
      ['done', 'Simulator'],
      ['done', '0.9°'],
      ['done', 'Behind the ball'],
      ['done', '1.4 m'],
      ['done', 'Set'],
    ]);
    expect(firstStepNeeding(steps())).toBeNull();
    expect(overviewKey(steps(), aim())).toBe('setup.allSet');
  });

  it.each(['too_dark', 'no_ball', 'hold_still', 'level', 'slide', 'hidden', 'no_camera', 'off'] as AimVerdict[])(
    'never ticks the aim on %s',
    (verdict) => {
      expect(step('aim', rig(), aim({ verdict }))?.status).toBe('needs');
    }
  );

  it('never ticks an aim through a ball that was not seen', () => {
    const state = aim({ ball_line: { ball_seen: false, used: false } });
    expect(step('aim', rig(), state)).toMatchObject({ status: 'needs', value: 'No ball seen' });
  });

  it('starts with the level when the recorder refuses it', () => {
    const state = aim({ verdict: 'level', setup_check: { level: 'tilted', moving: false, ball: [] } });
    expect(firstStepNeeding(steps(rig(), state))).toBe('level');
    const unread = aim({ verdict: 'level', setup_check: { level: 'unreadable', moving: false, ball: [] } });
    expect(step('level', rig(), unread)).toMatchObject({ status: 'needs', value: 'No tilt reading' });
  });

  it('asks nothing for a part that is not there', () => {
    for (const reason of ['no_recorder', 'camera_launch_off']) {
      const state: CameraAimState = { kind: 'unavailable', reason };
      expect(step('level', rig(), state)?.status).toBe('off');
      expect(step('aim', rig(), state)?.status).toBe('off');
    }
    expect(step('aim', rig(), { kind: 'unavailable', reason: 'recorder_offline' })?.status).toBe('needs');
    expect(step('level', rig(), aim({ level: null }))?.status).toBe('off');
  });

  it('waits for what the next swing settles', () => {
    expect(overviewKey(steps(rig(), { kind: 'loading' }), { kind: 'loading' })).toBe('square.checking');
    const course = rig({ active: 'course', effective: NOTHING_KNOWN });
    expect(step('distances', course)).toMatchObject({ status: 'waiting', value: 'Waiting for a swing' });
    expect(overviewKey(steps(course), aim())).toBe('setup.readyToHit');
    expect(step('aim', rig(), aim({ verdict: 'unknown', ball_line: null }))?.status).toBe('waiting');
  });

  it('needs a ball distance nobody will measure', () => {
    expect(step('distances', rig({ effective: NOTHING_KNOWN }))?.status).toBe('needs');
    const untaught = rig({ active: 'course', camera_ready: false, effective: NOTHING_KNOWN });
    expect(step('distances', untaught)?.status).toBe('needs');
  });

  it('needs the straight line only while the ball does not give it', () => {
    const snapshot = rig({ straight_line: UNSET });
    expect(step('straight', snapshot)).toMatchObject({ status: 'off', value: 'Optional' });
    const byHand = aim({ verdict: 'unset', ball_line: null });
    expect(step('straight', snapshot, byHand)).toMatchObject({ status: 'needs', value: 'Hit 3 more' });
  });

  it('unticks a straight line the monitor turned away from', () => {
    const moved = aim({ verdict: 'moved', ball_line: null });
    expect(step('straight', rig(), moved)).toMatchObject({ status: 'needs', value: 'Press Set' });
    expect(setIsNext(rig(), moved)).toBe(true);
    expect(setIsNext(rig(), aim())).toBe(false);
  });
});
