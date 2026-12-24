import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { LiveViewToggle } from './LiveViewToggle';
import { nextLiveView, type LiveView } from './liveView';

const css = readFileSync(fileURLToPath(new URL('./panel.css', import.meta.url)), 'utf8');

function render(view: LiveView): string {
  return renderToString(<LiveViewToggle view={view} onChange={() => {}} />);
}

describe('LiveViewToggle', () => {
  it('names every view and fills in the one on screen', () => {
    for (const [view, label] of [
      ['shot', 'Picture'],
      ['metrics', 'Data'],
      ['flight', 'Flight'],
    ] as const) {
      const html = render(view);
      expect([...html.matchAll(/toggle__label">([^<]*)</g)].map((match) => match[1])).toEqual([
        'Picture',
        'Data',
        'Flight',
      ]);
      expect(html.match(/aria-pressed="true"/g)).toHaveLength(1);
      expect(html).toContain(`aria-label="${label}" aria-pressed="true"`);
    }
  });

  it('marks the next view, the only one an upright phone has room for', () => {
    expect(render('metrics')).toMatch(/live-view-toggle__next" aria-label="Flight"/);
    expect(render('metrics').match(/live-view-toggle__next/g)).toHaveLength(1);
  });

  it('comes back to the Picture after going through every view', () => {
    expect(nextLiveView('shot')).toBe('metrics');
    expect(nextLiveView('metrics')).toBe('flight');
    expect(nextLiveView('flight')).toBe('shot');
  });

  it('shrinks to its icon on a phone held upright and shows only text on kiosks', () => {
    const portrait = css.match(/@media \(max-width: 640px\) and \(orientation: portrait\) \{([\s\S]*?)\n\}/)?.[1] ?? '';

    expect(css).toMatch(/\.live-view-toggle__icon \{[^}]*display: none/);
    expect(portrait).toMatch(/\.live-view-toggle__icon \{[^}]*display: block/);
    expect(portrait).toMatch(/\.live-view-toggle__label \{[^}]*clip: rect\(0, 0, 0, 0\)/);
  });
});
