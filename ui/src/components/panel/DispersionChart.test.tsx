import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DispersionChart, type DistanceOnly, type Landing } from './DispersionChart';

const at = (key: string, carry: number, side: number): Landing => ({ key, carry, side });

function render(
  landings: Landing[],
  selectedKey: string | null = null,
  unitSystem: 'imperial' | 'metric' = 'imperial',
  distances: DistanceOnly[] = []
) {
  return renderToString(
    <DispersionChart
      landings={landings}
      distances={distances}
      selectedKey={selectedKey}
      unitSystem={unitSystem}
      ariaLabel="Landings"
    />
  ).replace(/<!-- -->/g, '');
}
const dots = (html: string) =>
  [...html.matchAll(/<circle class="([^"]*)" cx="([^"]*)" cy="([^"]*)"/g)].map((m) => ({
    selected: m[1].includes('selected'),
    x: Number(m[2]),
    y: Number(m[3]),
  }));

describe('DispersionChart', () => {
  it('puts long shots higher and right shots to the right, all inside the picture', () => {
    const [short, long, wild] = dots(render([at('a', 130, -4), at('b', 150, 6), at('c', 140, 60)]));

    expect(long.y).toBeLessThan(short.y);
    expect(long.x).toBeGreaterThan(short.x);
    for (const dot of [short, long, wild]) {
      expect(dot.x).toBeGreaterThan(5);
      expect(dot.x).toBeLessThan(325);
      expect(dot.y).toBeGreaterThan(5);
      expect(dot.y).toBeLessThan(225);
    }
  });

  it('draws the chosen shot on top and a pattern once there are three', () => {
    const three = [at('a', 130, 0), at('b', 140, 2), at('c', 150, 4)];
    expect(dots(render(three, 'a')).map((dot) => dot.selected)).toEqual([false, false, true]);
    expect(render(three)).toContain('dispersion__pattern');
    expect(render(three.slice(1))).not.toContain('dispersion__pattern');
  });

  it('keeps the whole pattern inside the picture when most shots crowd one end', () => {
    const low = Array.from({ length: 8 }, (_, i) => at(`s${i}`, 90 + i, 3));
    for (const group of [
      [...low, at('far', 196, 8)],
      [...low, at('wide', 92, -70)],
    ]) {
      const [, cx, cy, rx, ry] = render(group)
        .match(/<ellipse[^>]*cx="([^"]*)" cy="([^"]*)" rx="([^"]*)" ry="([^"]*)"/)!
        .map(Number);
      expect(cy - ry).toBeGreaterThan(0);
      expect(cy + ry).toBeLessThan(230);
      expect(cx - rx).toBeGreaterThan(0);
      expect(cx + rx).toBeLessThan(330);
    }
  });

  it('survives a single shot and labels its lines in the chosen unit', () => {
    expect(render([at('a', 140, 0)])).not.toContain('NaN');
    expect(render([at('a', 140, 0)])).toMatch(/\d+ yds</);
    expect(render([at('a', 140, 0)], null, 'metric')).toMatch(/\d+ m</);
  });

  it('gives chips and full shots with one club some width, and says how wide it is', () => {
    const [chip, full] = dots(render([at('chip', 12, -1), at('full', 100, 3)]));
    expect(full.x - chip.x).toBeGreaterThan(20);
    const html = render([at('chip', 12, -1), at('full', 100, 3)]);
    expect(html).toMatch(/>\d+ L</);
    expect(html).toMatch(/>\d+ R</);
  });

  it('keeps a club hit dead straight on the line', () => {
    const straight = dots(render([at('a', 140, 0.2), at('b', 150, -0.2)]));
    expect(Math.abs(straight[0].x - straight[1].x)).toBeLessThan(20);
  });

  it('leaves the distances down the left readable', () => {
    const [left] = dots(render([at('a', 140, -60), at('b', 150, 60)]));
    expect(left.x - 6.5).toBeGreaterThan(50);
  });

  it('keeps balls without a side in a strip of their own, at the height of their distance', () => {
    const [seen, sideless] = dots(
      render([at('a', 140, 60)], null, 'imperial', [{ key: 'b', carry: 140, estimated: false }])
    );
    expect(sideless.y).toBe(seen.y);
    expect(sideless.x - 4).toBeGreaterThan(seen.x + 6.5);
    expect(sideless.x + 4).toBeLessThan(330);
  });

  it('draws balls that only have a distance without any landing spots', () => {
    const html = render([], null, 'imperial', [{ key: 'b', carry: 140, estimated: true }]);
    expect(html).not.toContain('NaN');
    expect(html).toContain('dispersion__distance--estimated');
  });

  it('shows equal distances side by side, and smaller dots for a long history', () => {
    const same = (count: number) =>
      Array.from({ length: count }, (_, index) => ({ key: `${index}`, carry: 140, estimated: false }));
    const few = dots(render([], null, 'imperial', same(5)));
    expect(new Set(few.map((dot) => dot.x)).size).toBe(5);

    const radius = (html: string) => Number(html.match(/<circle[^>]* r="([^"]*)"/)![1]);
    const crowd = render([], null, 'imperial', same(200));
    expect(radius(crowd)).toBeLessThan(radius(render([], null, 'imperial', same(5))));
    for (const dot of dots(crowd)) {
      expect(dot.x).toBeGreaterThan(268);
      expect(dot.x).toBeLessThan(330);
    }
  });
});
