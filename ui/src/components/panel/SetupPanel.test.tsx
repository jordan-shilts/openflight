import type { ComponentProps } from 'react';
import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { CameraAimReport, CameraAimState } from '../../services/cameraAim';
import type { RigSetupSnapshot } from '../../stores/useRigSetupStore';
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

type Open = ComponentProps<typeof SetupPanelView>['open'];

function render(
  state: RigSetupSnapshot | null,
  saveFailed = false,
  unitSystem: UnitSystem = 'imperial',
  open: Open = 'distances',
  openPart?: ComponentProps<typeof SetupPanelView>['openPart']
) {
  return renderToString(
    <SetupPanelView snapshot={state} saveFailed={saveFailed} unitSystem={unitSystem} open={open} openPart={openPart} />
  );
}

describe('SetupPanelView', () => {
  it('shows the simulator with its taped distance, in feet and inches', () => {
    const html = render(snapshot(), false, 'imperial', 'distances', 'ball');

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
    const ballInHand = (state: RigSetupSnapshot) => render(state, false, 'imperial', 'distances', 'ball');
    expect(ballInHand(snapshot())).not.toContain('>Auto<');
    expect(ballInHand(snapshot({ active: 'course' }))).toMatch(/aria-pressed="true">Auto</);
  });

  it('shows a camera-measured distance as coming from the camera', () => {
    const html = render(
      snapshot({
        active: 'course',
        effective: { ball_distance_m: 2.1, distance_source: 'camera', net_distance_m: null },
      }),
      false,
      'imperial',
      'distances',
      'ball'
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

    expect(on).toContain('aria-label="Net distance: 15 ft 1 in"');
    expect(off).toContain('aria-label="Net distance: Off"');
  });

  it('shows three numbers with nothing in hand, and minus and plus only for the one that is', () => {
    const resting = render(snapshot());
    for (const label of ['Ball distance: 4 ft 7 in', 'Net distance: 15 ft 1 in', 'Radar height: 6 in']) {
      expect(resting).toContain(`aria-label="${label}"`);
    }
    expect(resting).not.toContain('stepper__button');

    const height = render(snapshot(), false, 'imperial', 'distances', 'height');
    expect(height.match(/stepper__button/g)).toHaveLength(2);
    expect(height).toContain('role="group" aria-label="Radar height"');
    expect(height).toContain('aria-label="Ball distance: 4 ft 7 in"');
  });

  it('does not tick a net too close to the ball to be hit into, and opens on it', () => {
    const base = snapshot();
    const close = snapshot({
      setups: { ...base.setups, simulator: { ...base.setups.simulator, net_distance_m: 2 } },
    });
    const html = render(close);
    expect(html).toContain('Check the net');
    expect(html).toContain('Too close. Measure from the monitor');
    expect(html).toMatch(/aria-pressed="true">Net</);
    expect(html).toContain('role="group" aria-label="Net distance"');
  });

  it('asks for the tape measure only before the simulator is measured', () => {
    const base = snapshot();
    const unmeasured = snapshot({
      setups: { ...base.setups, simulator: { ...base.setups.simulator, ball_distance_m: null } },
      camera_ready: false,
      scale_samples_needed: 3,
    });

    expect(render(unmeasured)).toContain('Tape the ball distance once');
    expect(render(base)).not.toContain('Tape the ball distance');
  });

  it('says how many swings the camera still needs', () => {
    const ballInHand = (state: RigSetupSnapshot) => render(state, false, 'imperial', 'distances', 'ball');
    expect(ballInHand(snapshot({ camera_ready: false, scale_samples_needed: 2 }))).toContain('to teach the camera: 2');
    expect(ballInHand(snapshot({ active: 'course', camera_ready: false, scale_samples_needed: 3 }))).toContain(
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
      }),
      false,
      'imperial',
      'distances',
      'ball'
    );

    expect(html).not.toContain('teach the camera');
  });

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
  const view = (props: Partial<ComponentProps<typeof SetupPanelView>>) =>
    renderToString(<SetupPanelView snapshot={snapshot()} saveFailed={false} unitSystem="imperial" {...props} />);

  describe('straight line', () => {
    const straight = (overrides: Partial<RigSetupSnapshot['straight_line']>) =>
      render(
        snapshot({ straight_line: { set: false, shots: 0, shots_needed: 3, ...overrides } }),
        false,
        'imperial',
        'straight'
      );
    const setButton = (html: string) => html.match(/<button[^>]*page__button[^>]*>Set</)?.[0] ?? '';

    it('asks for shots at the target before it can be set', () => {
      const html = straight({ shots: 1, shots_needed: 2 });

      expect(html).toContain('Straight line');
      expect(html).toContain('Hit 2 more');
      expect(html).toContain('Shots at your target');
      expect(html).toContain('aria-label="1 of 3"');
      expect(setButton(html)).toContain('disabled');
      expect(html).not.toContain('>Clear<');
    });

    it('lets Set be pressed once enough shots are in, as the one yellow button', () => {
      const html = straight({ shots: 3, shots_needed: 0 });

      expect(html).toContain('Press Set');
      expect(html).toContain('If they flew straight');
      expect(setButton(html)).not.toContain('disabled');
      expect(html.match(/page__button--primary/g)).toHaveLength(1);
      expect(setButton(html)).toContain('page__button--primary');
    });

    it('says when it is set and offers Clear', () => {
      const html = straight({ set: true, shots: 5, shots_needed: 0 });

      expect(html).toContain('From your shots');
      expect(html).toContain('>Clear<');
      expect(setButton(html)).not.toContain('disabled');
    });

    it('keeps Set disabled after a restart until new shots arrive', () => {
      const html = straight({ set: true, shots: 0, shots_needed: 3 });

      expect(html).toContain('From your shots');
      expect(setButton(html)).toContain('disabled');
      expect(html).toContain('>Clear<');
    });

    it('lets Set be pressed once the camera has its swings, before the radar has its shots', () => {
      const waiting = view({ aim: aim(), open: 'straight' });
      expect(waiting).toContain('Full swings at your target');
      expect(setButton(waiting)).toContain('disabled');

      const swings = { count: 3, needed: 0, median_hla_axis_deg: 2.5, kept: 3 };
      const ready = view({ aim: aim({ swings }), open: 'straight' });
      expect(ready).toContain('Press Set');
      expect(setButton(ready)).not.toContain('disabled');
    });

    it('says why the camera line was not set', () => {
      const html = view({
        aim: aim(),
        open: 'straight',
        straightResult: { radar: { ok: true }, camera: { ok: false, reason: 'moving' } },
      });
      expect(html).toContain('Camera line not set');
      expect(html).toContain('Something moved in view');
    });
  });

  describe('where it opens', () => {
    const current = (html: string) => html.match(/aria-current="step".*?<strong>([^<]*)</)?.[1];
    const set = snapshot({ straight_line: { set: true, shots: 5, shots_needed: 0 } });

    it('goes to the first step that needs the player', () => {
      expect(current(view({ snapshot: set, aim: aim() }))).toBe('Aim');
      const level = { pitch_deg: 12, roll_deg: 0, pitch_change_deg: 12, roll_change_deg: 0, calibrated: true };
      expect(current(view({ snapshot: set, aim: aim({ verdict: 'level', level }) }))).toBe('Level');
    });

    it('shows every value at a glance once all is done', () => {
      const html = view({ snapshot: set, aim: aim({ verdict: 'square' }) });
      expect(current(html)).toBe('Distances');
      expect(html).toContain('All set');
      expect(html.match(/step-tile--done/g)).toHaveLength(5);
      for (const value of ['Simulator', '0.4°', 'Square', '4 ft 7 in', '15 ft 1 in', '6 in']) {
        expect(html).toContain(value);
      }
    });

    it('waits for the first reading, then says why a part is not measured', () => {
      expect(view({ snapshot: set, aim: { kind: 'loading' } })).toContain('Checking');
      const html = view({ snapshot: set });
      expect(html.match(/No swing recorder/g)).toHaveLength(2);
      expect(html.match(/step-tile--done/g)).toHaveLength(3);
    });
  });

  it('shows the level with what to raise', () => {
    const level = { pitch_deg: -3, roll_deg: 0, pitch_change_deg: -3, roll_change_deg: 0, calibrated: true };
    const html = view({ aim: aim({ level }), open: 'level' });
    expect(html).toContain('Almost level');
    expect(html).toContain('Raise the front');
    expect(html).toContain('level-picture__raise');
  });

  it('says so when a change did not save', () => {
    for (const open of ['place', 'level', 'aim', 'distances', 'straight'] as const) {
      expect(render(snapshot(), true, 'imperial', open)).toContain('That change didn&#x27;t save');
    }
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
