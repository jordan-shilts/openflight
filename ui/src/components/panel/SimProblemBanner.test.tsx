import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SIM_PROBLEM_SHOWN_MS, useSimProblemStore } from '../../stores/useSimProblemStore';
import type { SimProblem } from '../../types/socket';
import { SimProblemBannerView } from './SimProblemBanner';

function problem(shot_number: number, kind: SimProblem['problem'], ball_speed_mph = 118.4): SimProblem {
  return { target: 'gspro', shot_number, club: '7-iron', ball_speed_mph, problem: kind };
}

const render = (problems: SimProblem[], unitSystem?: 'imperial' | 'metric') =>
  renderToString(<SimProblemBannerView problems={problems} unitSystem={unitSystem} />).replace(/<!-- -->/g, '');

describe('SimProblemBannerView', () => {
  it('shows nothing while every shot gets through', () => {
    expect(render([])).toBe('');
  });

  it.each(['replaced', 'expired', 'stopped', 'refused'] as const)(
    'names the shot the game did not get (%s)',
    (kind) => {
      const html = render([problem(1, kind)]);
      expect(html).toContain('role="alert"');
      expect(html).toContain('GSPro didn&#x27;t get this');
      expect(html).toContain('118 mph');
      expect(html).toContain('Saved here');
    }
  );

  it('puts several missed shots on one line', () => {
    const html = render([problem(1, 'replaced'), problem(2, 'expired', 96)]);
    expect(html.match(/role="alert"/g)).toHaveLength(1);
    expect(html).toContain('118 mph');
    expect(html).toContain('96 mph');
  });

  it('shows only the worst kind, and how many more wait behind it', () => {
    const html = render([problem(2, 'waiting', 96), problem(3, 'unconfirmed'), problem(1, 'replaced')]);
    expect(html).toContain('get this');
    expect(html).not.toContain('Waiting for GSPro');
    expect(html).toContain('2 more');
    expect(render([problem(2, 'waiting')])).toContain('Waiting for GSPro');
    expect(render([problem(2, 'waiting')])).not.toContain('more');
  });

  it('asks to look at the game when it never confirmed the shot', () => {
    expect(render([problem(1, 'unconfirmed')])).toContain('Check the game before you hit again');
  });

  it('follows the unit setting', () => {
    expect(render([problem(1, 'expired')], 'metric')).not.toContain('mph');
  });
});

describe('useSimProblemStore', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    useSimProblemStore.getState().dismiss();
    vi.useRealTimers();
  });
  const kinds = () => useSimProblemStore.getState().problems.map((p) => [p.shot_number, p.problem]);

  it('replaces waiting with how it ended', () => {
    const { report } = useSimProblemStore.getState();
    report(problem(1, 'waiting'));
    report(problem(1, 'expired'));
    expect(kinds()).toEqual([[1, 'expired']]);
  });

  it('clears a waiting shot once it goes out, and leaves the others', () => {
    const { report, sent } = useSimProblemStore.getState();
    report(problem(1, 'replaced'));
    report(problem(2, 'waiting'));
    sent('gspro', 2);
    expect(kinds()).toEqual([[1, 'replaced']]);
  });

  it('clears only what was on screen', () => {
    const { report, dismiss } = useSimProblemStore.getState();
    const missed = problem(1, 'replaced');
    report(missed);
    report(problem(2, 'waiting'));
    dismiss([missed]);
    expect(kinds()).toEqual([[2, 'waiting']]);
  });

  it('lets each go after a while, counted from its last news', () => {
    const { report } = useSimProblemStore.getState();
    report(problem(1, 'waiting'));
    vi.advanceTimersByTime(SIM_PROBLEM_SHOWN_MS - 1000);
    report(problem(1, 'expired'));
    vi.advanceTimersByTime(2000);
    expect(kinds()).toEqual([[1, 'expired']]);
    vi.advanceTimersByTime(SIM_PROBLEM_SHOWN_MS);
    expect(kinds()).toEqual([]);
  });
});
