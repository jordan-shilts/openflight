import { describe, expect, it } from 'vitest';
import type { Shot, SwingSpeedStats } from '../../types/shot';
import {
  buildLiveMetrics,
  leadMetricIds,
  LIVE_METRIC_COUNT,
  neverRead,
  NO_VALUE,
  pinSelectedMetric,
  RADAR_ONLY_METRIC_IDS,
  SWING_METRIC_COUNT,
  type LiveMetric,
} from './liveMetrics';

const emptySwingStats: SwingSpeedStats = {
  count: 0,
  last_speed_mph: 0,
  best_speed_mph: 0,
  avg_speed_mph: 0,
};

function makeShot(overrides: Partial<Shot> = {}): Shot {
  return {
    ball_speed_mph: 92,
    club_speed_mph: 68,
    smash_factor: 1.35,
    estimated_carry_yards: 210,
    carry_range: [205, 215],
    club: 'driver',
    timestamp: '2026-08-19T10:00:00Z',
    peak_magnitude: 100,
    launch_angle_vertical: 13.4,
    launch_angle_horizontal: -1.2,
    launch_angle_confidence: 0.8,
    angle_source: 'radar',
    club_angle_deg: 2.1,
    club_path_deg: -0.6,
    spin_axis_deg: 3.4,
    spin_rpm: 2650,
    spin_confidence: 0.9,
    spin_quality: 'high',
    spin_source: 'measured',
    spin_method: null,
    carry_spin_adjusted: 214,
    ...overrides,
  };
}

function byId(metrics: LiveMetric[], id: string): LiveMetric {
  const metric = metrics.find((m) => m.id === id);
  if (!metric) throw new Error(`no metric ${id}`);
  return metric;
}

describe('neverRead', () => {
  const bare = makeShot({ spin_axis_deg: null, club_path_deg: null, club_angle_deg: null });
  const ids = (shots: Shot[], shown = bare) =>
    neverRead(buildLiveMetrics(shown, 'imperial', emptySwingStats), shots).map(({ id }) => id);

  it('names what this monitor has no sensor for', () => {
    expect(ids([bare, bare])).toEqual(['spin_axis', 'club_path', 'club_aoa']);
  });

  it('keeps every tile once any shot had one of them, so the grid stays put', () => {
    expect(ids([makeShot(), bare])).toEqual([]);
  });

  it('adds nothing to a radar-only shot, which leaves them out itself', () => {
    const radarOnly = buildLiveMetrics(bare, 'imperial', emptySwingStats).filter(({ id }) =>
      RADAR_ONLY_METRIC_IDS.includes(id)
    );
    expect(neverRead(radarOnly, [bare])).toEqual([]);
  });
});

describe('buildLiveMetrics', () => {
  it('returns a fixed ten metrics for a ball-strike shot, including club AoA', () => {
    const metrics = buildLiveMetrics(makeShot(), 'imperial', emptySwingStats);

    expect(metrics).toHaveLength(LIVE_METRIC_COUNT);
    expect(new Set(metrics.map((m) => m.id)).size).toBe(LIVE_METRIC_COUNT);
    expect(metrics.map((m) => m.id)).toEqual([
      'ball_speed',
      'carry',
      'club_speed',
      'smash',
      'launch_v',
      'launch_h',
      'spin',
      'spin_axis',
      'club_path',
      'club_aoa',
    ]);
    expect(byId(metrics, 'club_aoa')).toMatchObject({ value: '2.1', unit: '° up', label: 'Attack angle' });
  });

  it('keeps the same ten metrics in the same order when values are missing', () => {
    const full = buildLiveMetrics(makeShot(), 'imperial', emptySwingStats);
    const sparse = buildLiveMetrics(
      makeShot({
        club_speed_mph: null,
        smash_factor: null,
        launch_angle_vertical: null,
        launch_angle_horizontal: null,
        launch_angle_confidence: null,
        club_path_deg: null,
        spin_axis_deg: null,
        spin_rpm: null,
        spin_quality: null,
        spin_source: null,
        carry_spin_adjusted: null,
      }),
      'imperial',
      emptySwingStats
    );

    // The grid must not reflow between shots.
    expect(sparse.map((m) => m.id)).toEqual(full.map((m) => m.id));
    expect(byId(sparse, 'club_speed').value).toBe(NO_VALUE);
    expect(byId(sparse, 'spin').value).toBe(NO_VALUE);
    expect(byId(sparse, 'spin').confidence).toBeNull();
    // No stale unit hanging off a placeholder.
    expect(byId(sparse, 'club_speed').unit).toBeUndefined();
  });

  it('formats ball speed and carry in the selected unit system', () => {
    const imperial = buildLiveMetrics(makeShot(), 'imperial', emptySwingStats);
    const metric = buildLiveMetrics(makeShot(), 'metric', emptySwingStats);

    expect(byId(imperial, 'ball_speed')).toMatchObject({ value: '92.0', unit: 'mph' });
    expect(byId(metric, 'ball_speed')).toMatchObject({ value: '148.1', unit: 'km/h' });
    expect(byId(imperial, 'carry')).toMatchObject({ value: '214', unit: 'yds' });
    expect(byId(metric, 'carry')).toMatchObject({ value: '196', unit: 'm' });
  });

  it('marks a ball speed no radar read as estimated', () => {
    const estimated = byId(
      buildLiveMetrics(makeShot({ ball_speed_source: 'estimated' }), 'imperial', emptySwingStats),
      'ball_speed'
    );
    expect(estimated.value).toBe('92.0');
    expect(estimated.loose).toBe('estimated');

    for (const source of ['radar', 'ops243', null, undefined] as const) {
      const measured = byId(
        buildLiveMetrics(makeShot({ ball_speed_source: source }), 'imperial', emptySwingStats),
        'ball_speed'
      );
      expect(measured.loose).toBeUndefined();
    }
  });

  it('prefers the spin-adjusted carry and marks model carry as estimated', () => {
    const adjusted = byId(buildLiveMetrics(makeShot(), 'imperial', emptySwingStats), 'carry');
    expect(adjusted.value).toBe('214');
    expect(adjusted.subtext).toBe('Spin-adjusted');
    expect(adjusted.loose).toBeUndefined();

    const estimated = byId(
      buildLiveMetrics(makeShot({ carry_spin_adjusted: null }), 'imperial', emptySwingStats),
      'carry'
    );
    expect(estimated.value).toBe('210');
    expect(estimated.subtext).toBeUndefined();
    expect(estimated.loose).toBe('estimated');
  });

  it('claims a spin adjustment only when the spin was read', () => {
    const carry = (overrides: Partial<Shot>) =>
      byId(buildLiveMetrics(makeShot(overrides), 'imperial', emptySwingStats), 'carry');

    expect(carry({ spin_source: 'calculated' }).subtext).toBe('calculated');
    expect(carry({ spin_source: null, spin_rpm: null }).subtext).toBe('calculated');
    expect(carry({ angle_source: 'estimated' })).toMatchObject({ loose: 'estimated', subtext: undefined });
  });

  it('marks an unsure speed and everything worked out from it', () => {
    const metrics = buildLiveMetrics(makeShot({ ball_speed_source: 'unsure' }), 'imperial', emptySwingStats);

    for (const id of ['ball_speed', 'carry', 'smash']) expect(byId(metrics, id).loose, id).toBe('unsure');
    expect(byId(metrics, 'club_speed').loose).toBeUndefined();
    expect(byId(metrics, 'launch_v').loose).toBeUndefined();
  });

  it('turns the carry tile into a roll in feet for a putt, keeping its id and slot', () => {
    const putt = makeShot({ club: 'putter', carry_spin_adjusted: 0, roll_distance_ft: 19.7, ball_speed_mph: 6 });
    const metrics = buildLiveMetrics(putt, 'imperial', emptySwingStats);
    const roll = byId(metrics, 'carry');

    expect(metrics).toHaveLength(LIVE_METRIC_COUNT);
    expect(metrics[1]).toBe(roll);
    expect(roll).toEqual({ id: 'carry', label: 'Roll', value: '20', unit: 'ft' });
    expect(byId(buildLiveMetrics(putt, 'metric', emptySwingStats), 'carry')).toMatchObject({
      value: '6.0',
      unit: 'm',
    });
  });

  it('gives the directional angles a side and labels the shot shape', () => {
    const metrics = buildLiveMetrics(makeShot(), 'imperial', emptySwingStats);

    expect(byId(metrics, 'launch_h')).toMatchObject({ value: '1.2', unit: '° left' });
    expect(byId(metrics, 'club_path')).toMatchObject({ value: '0.6', unit: '° left' });
    expect(byId(metrics, 'club_aoa')).toMatchObject({ value: '2.1', unit: '° up' });

    const negativeAoa = buildLiveMetrics(makeShot({ club_angle_deg: -3.2 }), 'imperial', emptySwingStats);
    expect(byId(negativeAoa, 'club_aoa')).toMatchObject({ value: '3.2', unit: '° down' });
    expect(byId(metrics, 'spin_axis')).toMatchObject({ value: '3.4', unit: '° right', subtext: 'Fade' });

    const draw = buildLiveMetrics(makeShot({ spin_axis_deg: -4 }), 'imperial', emptySwingStats);
    expect(byId(draw, 'spin_axis').subtext).toBe('Draw');

    const straight = buildLiveMetrics(makeShot({ spin_axis_deg: 0.5 }), 'imperial', emptySwingStats);
    expect(byId(straight, 'spin_axis').subtext).toBe('Straight');
  });

  it('maps launch-angle confidence onto the dot scale', () => {
    const high = buildLiveMetrics(makeShot({ launch_angle_confidence: 0.9 }), 'imperial', emptySwingStats);
    const medium = buildLiveMetrics(makeShot({ launch_angle_confidence: 0.5 }), 'imperial', emptySwingStats);
    const low = buildLiveMetrics(makeShot({ launch_angle_confidence: 0.1 }), 'imperial', emptySwingStats);

    expect(byId(high, 'launch_v').confidence).toBe('high');
    expect(byId(medium, 'launch_v').confidence).toBe('medium');
    expect(byId(low, 'launch_v').confidence).toBe('low');
  });

  it('preserves camera-fused club delivery values and confidence', () => {
    const metrics = buildLiveMetrics(
      makeShot({
        club_angle_deg: null,
        club_path_deg: null,
        experimental_fused_attack_angle_deg: -4.2,
        experimental_fused_attack_angle_confidence: 'medium',
        experimental_fused_club_path_deg: 3.1,
        experimental_fused_club_path_confidence: 'high',
        experimental_fused_status: 'approach_mixed',
      }),
      'imperial',
      emptySwingStats
    );

    expect(byId(metrics, 'club_aoa')).toMatchObject({
      value: '4.2',
      unit: '° down',
      subtext: 'From the camera',
      confidence: 'medium',
      confidenceLabel: 'Experimental',
    });
    expect(byId(metrics, 'club_path')).toMatchObject({
      value: '3.1',
      unit: '° right',
      subtext: 'From the camera',
      confidence: 'high',
      confidenceLabel: 'Experimental',
    });
  });

  it('says the club was not clear when camera fusion was rejected, and hides superseded radar candidates', () => {
    const metrics = buildLiveMetrics(
      makeShot({
        club_angle_deg: null,
        club_path_deg: null,
        experimental_attack_angle_deg: -32.2,
        experimental_club_path_deg: 130.9,
        experimental_fused_status: 'rejected_no_impact',
      }),
      'imperial',
      emptySwingStats
    );

    expect(byId(metrics, 'club_aoa')).toMatchObject({
      value: NO_VALUE,
      reason: 'Club not clear enough',
      confidence: null,
    });
    expect(byId(metrics, 'club_path')).toMatchObject({
      value: NO_VALUE,
      reason: 'Club not clear enough',
      confidence: null,
    });
  });

  it('labels camera-assisted horizontal launch', () => {
    const metrics = buildLiveMetrics(
      makeShot({ launch_angle_horizontal_source: 'camera_assisted_experimental' }),
      'imperial',
      emptySwingStats
    );

    expect(byId(metrics, 'launch_h')).toMatchObject({
      subtext: 'From the camera',
      confidenceLabel: 'Experimental',
    });
  });

  it('marks estimated launch and spin as loose, not in the subtext', () => {
    const measured = buildLiveMetrics(makeShot(), 'imperial', emptySwingStats);
    expect(byId(measured, 'launch_v').subtext).toBeUndefined();
    expect(byId(measured, 'launch_v').loose).toBeUndefined();
    expect(byId(measured, 'launch_h').loose).toBeUndefined();
    expect(byId(measured, 'spin').subtext).toBeUndefined();
    expect(byId(measured, 'spin').loose).toBeUndefined();

    const estimated = buildLiveMetrics(
      makeShot({ angle_source: 'estimated', spin_source: 'calculated' }),
      'imperial',
      emptySwingStats
    );
    expect(byId(estimated, 'launch_v').loose).toBe('estimated');
    expect(byId(estimated, 'launch_h').loose).toBe('estimated');
    expect(byId(estimated, 'spin').loose).toBe('estimated');
    expect(byId(estimated, 'launch_v').subtext).toBeUndefined();
    expect(byId(estimated, 'spin').subtext).toBeUndefined();
  });

  it('returns the swing-speed set, with ids that never collide with ball-strike ids', () => {
    const stats: SwingSpeedStats = { count: 12, last_speed_mph: 101, best_speed_mph: 108, avg_speed_mph: 99 };
    const swing = buildLiveMetrics(
      makeShot({ mode: 'swing-speed', training_implement_label: 'Stack 100g', swing_speed_reading_count: 7 }),
      'imperial',
      stats
    );
    const ballStrike = buildLiveMetrics(makeShot(), 'imperial', emptySwingStats);

    expect(swing).toHaveLength(SWING_METRIC_COUNT);
    expect(byId(swing, 'swing_best').value).toBe('108.0');
    expect(byId(swing, 'swing_implement').value).toBe('Stack 100g');

    const shared = swing.map((m) => m.id).filter((id) => ballStrike.some((m) => m.id === id));
    expect(shared).toEqual([]);
  });

  describe('radar-only shots', () => {
    const radarOnly = makeShot({
      mode: 'radar-only',
      club_speed_mph: null,
      smash_factor: null,
      club_angle_deg: null,
      club_path_deg: null,
      spin_axis_deg: null,
    });

    it('shows only what the TI radar measures, in the usual order', () => {
      const metrics = buildLiveMetrics(radarOnly, 'imperial', emptySwingStats);

      expect(metrics.map((m) => m.id)).toEqual(['ball_speed', 'carry', 'launch_v', 'launch_h', 'spin']);
      expect(metrics.map((m) => m.id)).toEqual([...RADAR_ONLY_METRIC_IDS]);
      expect(metrics.every((m) => m.value !== NO_VALUE)).toBe(true);
    });

    it('fills one five-tile row, like a swing-speed session', () => {
      expect(buildLiveMetrics(radarOnly, 'imperial', emptySwingStats)).toHaveLength(SWING_METRIC_COUNT);
    });

    it('keeps the same five tiles when a swing has no horizontal launch or spin', () => {
      const sparse = buildLiveMetrics(
        { ...radarOnly, launch_angle_horizontal: null, spin_rpm: null },
        'imperial',
        emptySwingStats
      );

      expect(sparse.map((m) => m.id)).toEqual([...RADAR_ONLY_METRIC_IDS]);
      expect(byId(sparse, 'launch_h').value).toBe(NO_VALUE);
      expect(byId(sparse, 'spin').value).toBe(NO_VALUE);
    });

    it('still turns carry into roll for a putt', () => {
      const putt = buildLiveMetrics({ ...radarOnly, roll_distance_ft: 12 }, 'imperial', emptySwingStats);

      expect(byId(putt, 'carry').label).toBe('Roll');
    });

    it('shows the full ten when asked to keep the grid steady', () => {
      const metrics = buildLiveMetrics(radarOnly, 'imperial', emptySwingStats, { fullGrid: true });

      expect(metrics).toHaveLength(LIVE_METRIC_COUNT);
      expect(byId(metrics, 'club_speed').value).toBe(NO_VALUE);
    });

    it('leaves every other mode on the full ten', () => {
      for (const mode of ['rolling-buffer', 'mock', undefined] as const) {
        expect(buildLiveMetrics(makeShot({ mode }), 'imperial', emptySwingStats)).toHaveLength(LIVE_METRIC_COUNT);
      }
    });

    it('falls back to ball speed when the pinned tile is one it leaves out', () => {
      const metrics = buildLiveMetrics(radarOnly, 'imperial', emptySwingStats);

      expect(pinSelectedMetric(metrics, 'smash')[0].id).toBe('ball_speed');
      expect(pinSelectedMetric(metrics, 'spin')[0].id).toBe('spin');
    });
  });
});

describe('pinSelectedMetric', () => {
  const metrics = buildLiveMetrics(makeShot(), 'imperial', emptySwingStats);

  it('moves the selected metric to the front and keeps the rest in order', () => {
    const pinned = pinSelectedMetric(metrics, 'spin');

    expect(pinned.map((m) => m.id)).toEqual([
      'spin',
      'ball_speed',
      'carry',
      'club_speed',
      'smash',
      'launch_v',
      'launch_h',
      'spin_axis',
      'club_path',
      'club_aoa',
    ]);
  });

  it('falls back to the first metric when the stored id is absent', () => {
    expect(pinSelectedMetric(metrics, 'swing_best')[0]?.id).toBe('ball_speed');
    expect(pinSelectedMetric(metrics, null)[0]?.id).toBe('ball_speed');
    expect(pinSelectedMetric(metrics, 'nonsense')).toHaveLength(LIVE_METRIC_COUNT);
  });

  it('handles an empty metric list', () => {
    expect(pinSelectedMetric([], 'ball_speed')).toEqual([]);
  });
});

describe('leadMetricIds', () => {
  const metrics = buildLiveMetrics(makeShot(), 'imperial', emptySwingStats);

  it('leads with the default pin, ball speed, and carry', () => {
    expect(leadMetricIds(pinSelectedMetric(metrics, null))).toEqual(['ball_speed', 'carry']);
  });

  it('pairs any other pinned metric with carry', () => {
    expect(leadMetricIds(pinSelectedMetric(metrics, 'spin'))).toEqual(['spin', 'carry']);
    expect(leadMetricIds(pinSelectedMetric(metrics, 'club_aoa'))).toEqual(['club_aoa', 'carry']);
  });

  it('pairs a pinned carry with the next metric', () => {
    expect(leadMetricIds(pinSelectedMetric(metrics, 'carry'))).toEqual(['carry', 'ball_speed']);
  });

  it('uses the first two tiles of a swing-speed set, which has no carry', () => {
    const swing = buildLiveMetrics(makeShot({ mode: 'swing-speed', club: 'Swing Speed' }), 'imperial', emptySwingStats);

    expect(leadMetricIds(pinSelectedMetric(swing, 'swing_avg'))).toEqual(['swing_avg', 'swing_last']);
  });

  it('handles one metric or none', () => {
    expect(leadMetricIds(metrics.slice(0, 1))).toEqual(['ball_speed']);
    expect(leadMetricIds([])).toEqual([]);
  });
});
