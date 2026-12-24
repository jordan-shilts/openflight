import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { CameraAimReport, CameraAimState } from '../../services/cameraAim';
import type { RigSetupSnapshot, StraightResult } from '../../stores/useRigSetupStore';
import { formatRigDistance, rigDistanceStepMeters, type UnitSystem } from '../../utils/units';
import { SetupPanelView } from './SetupPanel';

function snapshot(overrides: Partial<RigSetupSnapshot> = {}): RigSetupSnapshot {
  return {
    active: 'simulator',
    setups: {
      simulator: {
        ball_distance_m: 1.4,
        auto_distance: false,
        net_enabled: true,
        net_distance_m: 4.6,
        ball_height_m: 0.04,
      },
      course: {
        ball_distance_m: null,
        auto_distance: true,
        net_enabled: false,
        net_distance_m: 4.6,
        ball_height_m: 0.021,
      },
    },
    radar_height_m: 0.1524,
    camera_ready: true,
    scale_samples_needed: 0,
    effective: { ball_distance_m: 1.4, distance_source: 'manual', net_distance_m: 4.6 },
    straight_line: { set: false, shots: 0, shots_needed: 3 },
    ...overrides,
  };
}

function render(state: RigSetupSnapshot | null, saveFailed = false, unitSystem: UnitSystem = 'imperial') {
  return renderToString(<SetupPanelView snapshot={state} saveFailed={saveFailed} unitSystem={unitSystem} />);
}

describe('SetupPanelView', () => {
  it('shows the simulator with its taped distance, in feet and inches', () => {
    const html = render(snapshot());

    expect(html).toContain('Simulator');
    expect(html).toContain('Ball distance');
    expect(html).toContain('Set by you');
    expect(html).toContain('4 ft 7 in');
    expect(html).toContain('Radar height');
    expect(html).toContain('6 in');
  });

  it('shows metres when that is the chosen unit', () => {
    expect(render(snapshot(), false, 'metric')).toContain('1.40 m');
  });

  it('offers Auto only on the course', () => {
    expect(render(snapshot())).not.toContain('>Auto<');

    const html = render(snapshot({ active: 'course' }));
    expect(html).toContain('setup-panel__auto setup-panel__auto--on');
    expect(html).toContain('>Auto<');
  });

  it('shows a camera-measured distance as coming from the camera', () => {
    const html = render(
      snapshot({
        active: 'course',
        effective: { ball_distance_m: 2.1, distance_source: 'camera', net_distance_m: null },
      })
    );

    expect(html).toContain('From camera');
    expect(html).toContain('6 ft 11 in');
  });

  it('says when Auto is on and waiting for a swing', () => {
    const html = render(
      snapshot({
        active: 'course',
        effective: { ball_distance_m: null, distance_source: 'none', net_distance_m: null },
      })
    );

    expect(html).toContain('Waiting for a swing');
    expect(html).not.toContain('Not set');
  });

  it('shows a dash when no distance is known yet', () => {
    const html = render(
      snapshot({
        active: 'course',
        effective: { ball_distance_m: null, distance_source: 'none', net_distance_m: null },
      })
    );

    expect(html).toContain('Waiting for a swing');
    expect(html).toContain('—');
  });

  it('hides the net distance when the net is off', () => {
    const on = render(snapshot());
    const off = render(snapshot({ active: 'course' }));

    expect(on).toContain('role="group" aria-label="Net"');
    expect(on).toMatch(/aria-label="Net" aria-pressed="true">On</);
    expect(off).not.toContain('role="group" aria-label="Net"');
    expect(off).toMatch(/aria-label="Net" aria-pressed="false">Off</);
  });

  it('asks for the tape measure only before the simulator is measured', () => {
    const base = snapshot();
    const unmeasured = snapshot({
      setups: { ...base.setups, simulator: { ...base.setups.simulator, ball_distance_m: null } },
      camera_ready: false,
      scale_samples_needed: 3,
    });

    expect(render(unmeasured)).toContain('Measure this once with a tape');
    expect(render(base)).not.toContain('Measure this once');
  });

  it('says how many swings the camera still needs', () => {
    expect(render(snapshot({ camera_ready: false, scale_samples_needed: 2 }))).toContain('to teach the camera: 2');
    expect(render(snapshot({ active: 'course', camera_ready: false, scale_samples_needed: 3 }))).toContain(
      'to teach the camera: 3'
    );
  });

  it('does not nag about the camera on a course setup adjusted by hand', () => {
    const base = snapshot();
    const html = render(
      snapshot({
        active: 'course',
        camera_ready: false,
        scale_samples_needed: 3,
        setups: { ...base.setups, course: { ...base.setups.course, auto_distance: false } },
      })
    );

    expect(html).not.toContain('teach the camera');
  });

  describe('straight line', () => {
    const straight = (overrides: Partial<RigSetupSnapshot['straight_line']>) =>
      snapshot({ straight_line: { set: false, shots: 0, shots_needed: 3, ...overrides } });
    const setButton = (html: string) => html.match(/<button[^>]*setup-panel__button[^>]*>Set</)?.[0] ?? '';

    it('asks for shots at the target before it can be set', () => {
      const html = render(straight({ shots: 1, shots_needed: 2 }));

      expect(html).toContain('Straight line');
      expect(html).toContain('Hit 2 more at your target');
      expect(setButton(html)).toContain('disabled');
      expect(html).not.toContain('>Clear<');
    });

    it('lets Set be pressed once enough shots are in', () => {
      const html = render(straight({ shots: 3, shots_needed: 0 }));

      expect(html).toContain('Press Set after shots hit straight');
      expect(setButton(html)).not.toContain('disabled');
    });

    it('says when it is set and offers Clear', () => {
      const html = render(straight({ set: true, shots: 5, shots_needed: 0 }));

      expect(html).toContain('Set from your shots');
      expect(html).toContain('>Clear<');
      expect(setButton(html)).not.toContain('disabled');
    });

    it('keeps Set disabled after a restart until new shots arrive', () => {
      const html = render(straight({ set: true, shots: 0, shots_needed: 3 }));

      expect(html).toContain('Set from your shots');
      expect(setButton(html)).toContain('disabled');
      expect(html).toContain('>Clear<');
    });
  });

  describe('square & level', () => {
    const aim = (overrides: Partial<CameraAimReport> = {}): CameraAimState => ({
      kind: 'report',
      report: {
        status: 'set',
        verdict: 'turned',
        usable: true,
        bump_deg: -2.4,
        turn_deg: 2.4,
        turn_direction: 'right',
        scene_match: 0.9,
        target_yaw_deg: 1.66,
        swings: { count: 1, needed: 2, median_hla_axis_deg: 2.5, kept: 1 },
        level: { pitch_deg: -1.2, roll_deg: 3.61, pitch_change_deg: 0.2, roll_change_deg: 0.4, calibrated: true },
        ...overrides,
      },
    });
    const view = (state: CameraAimState, straightResult: StraightResult | null = null) =>
      renderToString(
        <SetupPanelView
          snapshot={snapshot()}
          saveFailed={false}
          unitSystem="imperial"
          aim={state}
          straightResult={straightResult}
        />
      );
    const setButton = (html: string) => html.match(/<button[^>]*setup-panel__button[^>]*>Set</)?.[0] ?? '';

    it('shows the turn and the level in one card, first', () => {
      const html = view(aim());

      expect(html).toContain('Square &amp; level');
      expect(html).toContain('square-level__line--warn');
      expect(html).toContain('Turned 2.4° right — turn it back or press Set');
      expect(html).toContain('Level: 0.2° nose-up, 0.4° left side down');
      expect(html.indexOf('square-level')).toBeLessThan(html.indexOf('Ball distance'));
    });

    it('shows no card without a swing recorder', () => {
      expect(render(snapshot())).not.toContain('square-level');
    });

    it('lets Set be pressed once the camera has its swings, before the radar has its shots', () => {
      const waiting = view(aim());
      expect(waiting).toContain('Hit 2 more full swings at your target');
      expect(setButton(waiting)).toContain('disabled');

      const ready = view(aim({ swings: { count: 3, needed: 0, median_hla_axis_deg: 2.5, kept: 3 } }));
      expect(ready).toContain('Press Set after shots hit straight');
      expect(setButton(ready)).not.toContain('disabled');
    });

    it('says why the camera line was not set', () => {
      const html = view(aim(), { radar: { ok: true }, camera: { ok: false, reason: 'moving' } });
      expect(html).toContain('setup-panel__hint--error');
      expect(html).toContain('something moved in view');
    });
  });

  it('says so when a change did not save', () => {
    expect(render(snapshot(), true)).toContain('That change didn&#x27;t save');
  });

  it('shows a loading state, then an unavailable state', () => {
    expect(render(null)).toContain('Loading setup');
    expect(render(null, true)).toContain('available right now');
  });
});

describe('rig setup units', () => {
  it('formats feet and inches', () => {
    expect(formatRigDistance(1.4, 'imperial')).toBe('4 ft 7 in');
    expect(formatRigDistance(0.1524, 'imperial')).toBe('6 in');
    expect(formatRigDistance(0.3048, 'imperial')).toBe('1 ft 0 in');
  });

  it('rolls 12 inches over to the next foot', () => {
    expect(formatRigDistance(0.6096, 'imperial')).toBe('2 ft 0 in');
  });

  it('formats metres to the centimetre', () => {
    expect(formatRigDistance(1.4, 'metric')).toBe('1.40 m');
  });

  it('steps by an inch or a centimetre', () => {
    expect(rigDistanceStepMeters('imperial')).toBeCloseTo(0.0254);
    expect(rigDistanceStepMeters('metric')).toBeCloseTo(0.01);
  });
});
