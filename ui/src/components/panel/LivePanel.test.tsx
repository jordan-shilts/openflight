import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import type { ReactNode } from 'react';
import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { Shot } from '../../types/shot';
import type { MeasuringState } from '../../stores/useMeasuringStore';
import { LivePanel } from './LivePanel';
import { recorderStatus } from './recorderStatus';

/** React SSR splits interpolated text with comment markers; drop them. */
function text(html: string): string {
  return html.replace(/<!-- -->/g, '');
}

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
    profile_id: 'james',
    profile_name: 'James',
    ...overrides,
  };
}

function render(
  shot: Shot | null,
  shots: Shot[] = shot ? [shot] : [],
  selectedMetricId: string | null = null,
  isNewShot = false
) {
  return text(
    renderToString(
      <LivePanel
        shot={shot}
        shots={shots}
        profileId="james"
        profileName="James"
        clubLabel="DR"
        selectedMetricId={selectedMetricId}
        onSelectMetric={() => {}}
        isNewShot={isNewShot}
      />
    )
  );
}

function tileLabels(html: string): string[] {
  return [...html.matchAll(/metric-card__label[^>]*>([^<]+)/g)].map((match) => match[1]);
}

describe('LivePanel', () => {
  it('sizes live metric numbers in rem that follow the screen', () => {
    const css = readFileSync(fileURLToPath(new URL('./panel.css', import.meta.url)), 'utf8');
    const rootCss = readFileSync(fileURLToPath(new URL('../../index.css', import.meta.url)), 'utf8');

    expect(rootCss).toMatch(/html \{[^}]*font-size: clamp\([^)]*vw[^)]*150%/);
    expect(css).toMatch(
      /\.live-panel__grid \.metric-card__value-row \{[^}]*font-size: clamp\([\d.]+rem, min\([^)]*vw[^)]*vh[^)]*cqi[^)]*cqb\), [\d.]+rem\)/
    );
    expect(css).toMatch(/\.live-panel__grid \.metric-card__value \{[^}]*font-size: 1em/);
    expect(css).toMatch(/\.live-panel__grid \.metric-card__value \{[^}]*flex-shrink: 0/);
    expect(css).toMatch(/\.live-panel__grid \.metric-card__unit \{[^}]*font-size: 0\.42em/);
    expect(css).toMatch(/\.live-panel__grid \.metric-card__value \{[^}]*letter-spacing: 0/);
    expect(css).toMatch(/\.live-panel__grid \.metric-card__value-row \{[^}]*gap: 0\.12em/);
    expect(css).toMatch(/\.live-panel__grid \.metric-card__value-row \{[^}]*overflow: hidden/);
    expect(css).not.toMatch(/\.live-panel__grid \.metric-card__value \{[^}]*font-size: clamp\(\d+px/);
  });

  it('shares one live number size across tiles instead of shrinking per card', () => {
    const liveSrc = readFileSync(fileURLToPath(new URL('./LivePanel.tsx', import.meta.url)), 'utf8');
    const cardSrc = readFileSync(fileURLToPath(new URL('../ui/MetricCard.tsx', import.meta.url)), 'utf8');

    expect(liveSrc).toContain('useSharedFitFontSize');
    expect(cardSrc).not.toContain('useFitFontSize');
    expect(cardSrc).not.toContain('useSharedFitFontSize');
  });

  it('shows the ready state before the first shot', () => {
    const html = render(null);

    expect(html).toContain('Ready');
    expect(html).toContain('live-panel__empty-title');
    expect(html).not.toContain('live-panel__spotlight');
    expect(html).not.toContain('metric-card--interactive');
  });

  it('renders all ten metrics in a table with no hero slot', () => {
    const html = render(makeShot());

    expect(html).not.toContain('live-panel__hero');
    expect(html).toContain('live-panel__grid--of-10');
    expect(html.match(/metric-card--interactive/g)).toHaveLength(10);
    expect(html).toContain('>Club AoA<');
    expect(tileLabels(html)[0]).toBe('Ball speed');
  });

  it('pins the selected metric to the top left and marks its title selected', () => {
    const html = render(makeShot(), undefined, 'spin');

    expect(tileLabels(html)[0]).toBe('Spin');
    expect(html).toContain('metric-card--selected');
    expect(html).toMatch(/metric-card--selected[\s\S]*?>Spin</);
    expect(html).toContain('>Ball speed<');
    expect(html.match(/metric-card--interactive/g)).toHaveLength(10);
  });

  it('falls back to ball speed when the selected metric is not in this set', () => {
    const html = render(makeShot(), undefined, 'swing_best');

    expect(tileLabels(html)[0]).toBe('Ball speed');
    expect(html).toMatch(/metric-card--selected[\s\S]*?>Ball speed</);
  });

  it('keeps every metric visible after a new shot', () => {
    const html = render(makeShot(), undefined, 'spin', true);

    expect(html).not.toContain('live-panel__spotlight');
    expect(html).toContain('live-panel__grid--of-10');
    expect(html.match(/metric-card--interactive/g)).toHaveLength(10);
    expect(html).toContain('shot-flash');
  });

  it('does not show the spotlight for a restored session shot', () => {
    const html = render(makeShot(), undefined, null, false);

    expect(html).not.toContain('live-panel__spotlight');
    expect(html).not.toContain('shot-flash');
  });

  it('outlines estimated tiles and says so', () => {
    const html = render(makeShot({ angle_source: 'estimated', spin_source: 'calculated' }));

    expect(html.match(/metric-card__value--outlined/g)?.length).toBeGreaterThanOrEqual(3);
    expect(html).toContain('>estimated<');
    expect(html).not.toContain('>radar<');
  });

  it('makes every tile a pressable button so it can be selected', () => {
    const html = render(makeShot());

    expect(html.match(/<button[^>]*metric-card--interactive/g)).toHaveLength(10);
    expect(html).toContain('aria-pressed="true"');
  });

  it('shows the profile and club in the header', () => {
    const html = render(makeShot(), [makeShot(), makeShot(), makeShot()]);

    expect(html).toContain('panel-header__subtitle"><span class="live-panel__saving">Saving as </span>James<');
    expect(html).toContain('panel-header__club">DR<');
    expect(html).not.toContain('mph / yds');
    expect(html).not.toContain('Shot 03');
  });

  it('places Change club in the header actions', () => {
    const html = text(
      renderToString(
        <LivePanel
          shot={null}
          shots={[]}
          profileId="james"
          profileName="James"
          clubLabel="DR"
          headerAction={
            <button type="button" className="panel-action">
              Change club
            </button>
          }
        />
      )
    );
    const header = html.match(/<header class="panel-header">[\s\S]*?<\/header>/)?.[0] ?? '';

    expect(header).toContain('Change club');
    expect(header).toContain('panel-action');
  });

  it('marks the pinned metric and carry as the phone lead tiles, and only those', () => {
    const leadLabels = (html: string) =>
      [...html.matchAll(/class="metric-card[^"]*live-panel__lead"[^>]*>[\s\S]*?metric-card__label[^>]*>([^<]+)/g)].map(
        (match) => match[1]
      );

    expect(leadLabels(render(makeShot()))).toEqual(['Ball speed', 'Carry']);
    expect(leadLabels(render(makeShot(), undefined, 'spin'))).toEqual(['Spin', 'Carry']);
    expect(leadLabels(render(makeShot(), undefined, 'carry'))).toEqual(['Carry', 'Ball speed']);
  });

  it('stacks the phone layout under a portrait-only query, leaving the kiosk grid alone', () => {
    const css = readFileSync(fileURLToPath(new URL('./panel.css', import.meta.url)), 'utf8');
    const phone = css.match(/@media \(max-width: 640px\) and \(orientation: portrait\) \{([\s\S]*)\n\}/)?.[1] ?? '';

    expect(phone).toMatch(/\.live-panel__grid \{[^}]*grid-template-columns: repeat\(2, minmax\(0, 1fr\)\)/);
    expect(phone).toMatch(/\.live-panel__grid \.live-panel__lead \{[^}]*order: -1/);
    expect(phone).toMatch(/\.live-panel__lead \.metric-card__value \{[^}]*font-size: [\d.]+em/);
    expect(phone).not.toMatch(/font-size: [\d.]+px/);
    expect(css).toMatch(/\.live-panel__grid \{[^}]*grid-template-columns: repeat\(5, 1fr\)/);
    expect(css.indexOf('live-panel__lead')).toBeGreaterThan(css.indexOf('@media (max-width: 640px)'));
  });

  it('puts the player strip in the header, after the title and before the actions, with or without a shot', () => {
    const renderWithStrip = (shot: Shot | null) =>
      text(
        renderToString(
          <LivePanel
            shot={shot}
            shots={shot ? [shot] : []}
            profileId="james"
            profileName="James"
            clubLabel="DR"
            headerAction={<button type="button">Change club</button>}
            playerStrip={<div className="player-strip">strip</div>}
          />
        )
      );

    for (const html of [renderWithStrip(makeShot()), renderWithStrip(null)]) {
      const header = html.match(/<header class="panel-header">[\s\S]*?<\/header>/)?.[0] ?? '';
      const strip = header.indexOf('class="player-strip"');
      expect(strip).toBeGreaterThan(header.indexOf('panel-header__identity'));
      expect(strip).toBeLessThan(header.indexOf('panel-header__actions'));
    }
  });

  it("shows the current profile's last shot, not the previous profile's", () => {
    const james = makeShot({ ball_speed_mph: 90, timestamp: 'a' });
    const alex = makeShot({ profile_id: 'alex', profile_name: 'Alex', ball_speed_mph: 150, timestamp: 'b' });
    const html = render(alex, [james, alex]);

    expect(html).toContain('>90.0<');
    expect(html).not.toContain('>150.0<');
    expect(html).not.toContain('Ready');
  });

  it('returns to ready when the current profile has no shots', () => {
    const alex = makeShot({ profile_id: 'alex', profile_name: 'Alex', ball_speed_mph: 150, timestamp: 'b' });
    const html = render(alex, [alex]);

    expect(html).toContain('Ready');
    expect(html).not.toContain('metric-card--interactive');
  });

  it('renders the five-tile grid for a swing-speed shot', () => {
    const swing = makeShot({
      mode: 'swing-speed',
      training_implement: 'stack-100g',
      training_implement_label: 'Stack 100g',
      profile_id: 'james',
      profile_name: 'James',
    });
    const html = text(
      renderToString(
        <LivePanel
          shot={swing}
          shots={[swing]}
          profileId="james"
          profileName="James"
          clubLabel="Stack 100g"
          activeTrainingImplement="stack-100g"
          onSelectMetric={() => {}}
        />
      )
    );

    expect(html).not.toContain('live-panel__hero');
    expect(html).toContain('live-panel__grid--of-5');
    expect(html.match(/metric-card--interactive/g)).toHaveLength(5);
    expect(tileLabels(html)[0]).toBe('Last swing');
  });

  it('renders one row of five tiles for a radar-only shot, with no empty club tiles', () => {
    const radarOnly = makeShot({ mode: 'radar-only', club_speed_mph: null, smash_factor: null });
    const html = render(radarOnly);

    expect(html).toContain('live-panel__grid--of-5');
    expect(tileLabels(html)).toEqual(['Ball speed', 'Carry', 'V. launch', 'H. launch', 'Spin']);
    expect(html).not.toContain('Club speed');
  });

  // Garage 2026-11-29: club speed came on six of nine swings, and Live jumped
  // between two rows and one with every swing ("now it's just on one row when
  // there used to be 2 rows"). Once the session has shown club data, a swing
  // without it keeps the full grid, with dashes where the club numbers go.
  it('keeps both rows for a radar-only shot once the session has had club data', () => {
    const withClub = makeShot({ timestamp: '2026-11-29T13:43:36Z', club_speed_mph: 99.4 });
    const radarOnly = makeShot({
      timestamp: '2026-11-29T13:44:22Z',
      mode: 'radar-only',
      club_speed_mph: null,
      smash_factor: null,
    });
    const html = render(radarOnly, [withClub, radarOnly]);

    expect(html).not.toContain('live-panel__grid--of-5');
    expect(tileLabels(html)).toContain('Club speed');
    expect(html.match(/metric-card--interactive/g)).toHaveLength(10);
  });

  describe('with the swing recorder reporting', () => {
    function renderWithBanner(
      shot: Shot | null,
      view: 'metrics' | 'flight' = 'metrics',
      { state = 'ready', old = false }: { state?: MeasuringState; old?: boolean } = {}
    ) {
      return text(
        renderToString(
          <LivePanel
            shot={shot}
            shots={shot ? [shot] : []}
            profileId="james"
            profileName="James"
            clubLabel="7i"
            statusBanner={<div className="test-banner">READY</div>}
            recorder={recorderStatus(state, true)}
            shotIsOld={old}
            view={view}
          />
        )
      );
    }

    it('puts the ready/measuring line between the header and the tiles', () => {
      const html = renderWithBanner(makeShot());

      expect(html.indexOf('panel-header')).toBeLessThan(html.indexOf('test-banner'));
      expect(html.indexOf('test-banner')).toBeLessThan(html.indexOf('live-panel__grid'));
    });

    it('keeps the line on the flight view', () => {
      const html = renderWithBanner(
        makeShot({
          trajectory: {
            points: [
              [0, 0, 0, 0],
              [107, 60, 0, 2.5],
              [214, 0, 0, 5],
            ],
            carry_yards: 214,
            apex_ft: 60,
            landing_angle_deg: 40,
            flight_time_s: 5,
          },
        }),
        'flight'
      );

      expect(html).toContain('test-banner');
    });

    it('shows the state large before the first swing', () => {
      const word = (html: string) => html.match(/live-panel__empty-title">([^<]*)</)?.[1];
      const html = renderWithBanner(null);

      expect(word(html)).toBe('Ready');
      expect(html).toContain('Your first swing will show here');
      expect(word(renderWithBanner(null, 'metrics', { state: 'measuring' }))).toBe('Measuring');
    });

    it('never says Ready there once the recorder stopped', () => {
      const html = renderWithBanner(null, 'metrics', { state: 'offline' });

      expect(html).toContain('Not measuring');
      expect(html).not.toContain('live-panel__empty-title">Ready');
      expect(html).not.toContain('Your first swing');
    });

    it('names the shot above the numbers, as the last one after a swing that gave none', () => {
      const shot = makeShot({ shot_number: 24 });

      expect(renderWithBanner(shot)).toContain('<span>Shot 24</span>');
      expect(renderWithBanner(shot)).not.toContain('Last shot');
      for (const view of ['metrics', 'flight'] as const) {
        const html = renderWithBanner(shot, view, { old: true });
        expect(html).toContain('<strong>Last shot</strong><span>Shot 24</span>');
        expect(html).toContain('live-panel__body--old');
      }
      expect(render(shot)).not.toContain('live-panel__shot-line');
    });
  });

  describe('flight view', () => {
    const trajectory = {
      points: [
        [0, 0, 0, 0],
        [120, 80, -1, 3],
        [214.3, 0, -2, 6],
      ] as [number, number, number, number][],
      carry_yards: 214.3,
      apex_ft: 80,
      landing_angle_deg: 40.1,
      flight_time_s: 6,
    };

    function renderFlight(shots: Shot[], headerAction?: ReactNode) {
      const latest = shots[shots.length - 1] ?? null;
      return text(
        renderToString(
          <LivePanel
            shot={latest}
            shots={shots}
            profileId="james"
            profileName="James"
            clubLabel="DR"
            onSelectMetric={() => {}}
            headerAction={headerAction}
            view="flight"
          />
        )
      );
    }

    it('swaps the metric table for the side view under the same header', () => {
      const html = renderFlight([makeShot({ trajectory })], <button type="button">Data</button>);

      expect(html).toContain('live-panel__body--flight');
      expect(html).toContain('<svg class="flight-chart"');
      expect(html).not.toContain('live-panel__grid');
      expect(html).toContain('panel-header__title">Live<');
      expect(html).toContain('panel-header__club">DR<');
      expect(html).toMatch(/panel-header__actions[\s\S]*>Data</);
    });

    it("lands the latest shot at the Carry tile's value and ghosts only this profile's earlier shots", () => {
      const earlier = makeShot({ timestamp: '2026-08-19T09:58:00Z', trajectory });
      const other = makeShot({ timestamp: '2026-08-19T09:59:00Z', trajectory, profile_id: 'alex' });
      const latest = makeShot({ trajectory });

      const html = renderFlight([earlier, other, latest]);

      expect(html).toMatch(/flight-chart__landing"[^>]*>214 yds</);
      expect(html.match(/class="flight-chart__ghost"/g)).toHaveLength(1);
    });

    it('keeps the ready state before the first shot', () => {
      const html = renderFlight([]);

      expect(html).toContain('Ready');
      expect(html).not.toContain('flight-chart');
    });

    it('defaults to the metric table', () => {
      const html = render(makeShot({ trajectory }));

      expect(html).toContain('live-panel__grid');
      expect(html).not.toContain('flight-chart');
    });
  });

  it('opens the Shot screen for a ball strike and keeps swing speed on its own tiles', () => {
    const renderShot = (shot: Shot) =>
      renderToString(
        <LivePanel shot={shot} shots={[shot]} profileId="james" profileName="James" clubLabel="DR" view="shot" />
      );

    expect(renderShot(makeShot())).toContain('class="shot-view"');
    expect(renderShot(makeShot({ mode: 'swing-speed' }))).not.toContain('class="shot-view"');
  });
});
