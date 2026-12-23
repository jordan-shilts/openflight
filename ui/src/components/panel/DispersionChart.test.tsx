import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DispersionChart, type Landing } from './DispersionChart';

const at = (key: string, carry: number, side: number): Landing => ({ key, carry, side });

function render(
  landings: Landing[],
  selectedKey: string | null = null,
  unitSystem: 'imperial' | 'metric' = 'imperial'
) {
  return renderToString(
    <DispersionChart landings={landings} selectedKey={selectedKey} unitSystem={unitSystem} ariaLabel="Landings" />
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

  it('survives a single shot and labels its lines in the chosen unit', () => {
    expect(render([at('a', 140, 0)])).not.toContain('NaN');
    expect(render([at('a', 140, 0)])).toMatch(/\d+ yds</);
    expect(render([at('a', 140, 0)], null, 'metric')).toMatch(/\d+ m</);
  });
});
