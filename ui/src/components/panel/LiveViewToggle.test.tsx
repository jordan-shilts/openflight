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
  it('names the view it opens next', () => {
    for (const [view, label] of [
      ['shot', 'Data'],
      ['metrics', 'Flight'],
      ['flight', 'Shot'],
    ] as const) {
      expect(render(view)).toContain(`aria-label="${label}"`);
      expect(render(view)).toContain(`live-view-toggle__label">${label}<`);
    }
  });

  it('is a secondary header action', () => {
    expect(render('metrics')).toMatch(/class="panel-action panel-action--secondary live-view-toggle"/);
  });

  it('comes back to the Shot screen after going through every view', () => {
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
