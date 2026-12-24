import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { Drill } from '../../stores/useDrillStore';
import type { PracticeRecord } from '../../services/practiceRecords';
import { makeRecord, wedgeBall } from './practiceFixtures';
import { provingList } from './provingList';
import { startEvent } from './provingRun';
import { PRACTICE_CARDS } from './practiceCards';
import { PracticePanel } from './PracticePanel';
import { RandomTargets } from './RandomTargetsPage';
import { scoreBall } from './targetGame';
import { WedgeChart } from './WedgeChartPage';

const text = (html: string) => html.replace(/<!-- -->/g, '');
const nothing = () => {};
const DRILL: Drill = {
  kind: 'targets',
  profileId: 'morgan',
  describe: () => ({ caption: 'Ball 3 of 10', headline: '120 yds target', action: 'Stop' }),
  onShot: nothing,
  onAction: nothing,
};

function panel(props: Partial<Parameters<typeof PracticePanel>[0]> = {}) {
  return text(
    renderToString(
      <PracticePanel
        profileId="morgan"
        profileName="Morgan"
        shots={[]}
        history={[]}
        connected
        swingSpeedMode={false}
        onShowLive={nothing}
        onShowShot={nothing}
        onShowPractice={nothing}
        onSelectClub={nothing}
        page={null}
        drill={null}
        {...props}
      />
    )
  );
}

describe('the practice hub', () => {
  it('has a card for every kind of practice, and says where swing speed training is', () => {
    const html = panel();
    expect(html.match(/practice__card"/g)).toHaveLength(PRACTICE_CARDS.length);
    expect(html).toContain('Wedge chart');
    expect(html).toContain('Random targets');
    expect(html).toContain('About Swing speed training');
    expect(html.match(/Not started/g)).toHaveLength(PRACTICE_CARDS.length);
    expect(html).not.toContain('Open Live');
  });

  it('shows on each card how far the player is', () => {
    const progress = (id: string, records: PracticeRecord[]) =>
      PRACTICE_CARDS.find((card) => card.id === id)!.progress(records);
    expect(PRACTICE_CARDS.map((card) => card.progress([]))).toEqual([null, null, null]);
    expect(progress('wedge', [wedgeBall('lw', 'full', 70)])).toBe('0 of 12 filled');
    expect(progress('wedge', filled('sw', 'half', 55))).toBe('1 of 12 filled');
    expect(progress('targets', [game(100), game(96)])).toBe('Best 100, last 80');
    const run = makeRecord('proving_run', { ...startEvent(provingList, 'run', '2026-12-24T10:00:00Z') });
    const total = provingList.steps.reduce((sum, step) => sum + step.count, 0);
    expect(progress('proving_run', [run])).toBe(`0 of ${total}`);
  });

  it('links to swing speed training while it is on, and holds back drills', () => {
    expect(panel({ swingSpeedMode: true })).toContain('Open Live');
    expect(panel({ swingSpeedMode: true, page: 'wedge' })).toMatch(/disabled=""[^>]*>Hit 56° half/);
  });

  it('shows a running drill with a way back, and lets no other start', () => {
    const html = panel({ drill: DRILL, page: 'wedge' });
    expect(html).toContain('120 yds target');
    expect(html).toContain('Go to Shot');
    expect(html).toContain('Stop the running drill first.');
    expect(panel({ drill: { ...DRILL, finished: true }, page: 'wedge' })).not.toContain('Stop the running drill');
  });

  it('asks for a player first', () => {
    expect(panel({ profileId: '', profileName: '', page: 'targets' })).toContain('Choose a player first.');
  });
});

function chart(records: PracticeRecord[], props: Partial<Parameters<typeof WedgeChart>[0]> = {}) {
  return text(
    renderToString(
      <WedgeChart
        records={records}
        unitSystem="imperial"
        square={{ club: 'sw', swing: 'half' }}
        onChooseSquare={nothing}
        blocked={null}
        onHit={nothing}
        onTakeOut={nothing}
        {...props}
      />
    )
  );
}

const filled = (club: string, swing: string, carry: number) =>
  [carry - 3, carry, carry + 4].map((yards) => wedgeBall(club, swing, yards));

describe('the wedge chart', () => {
  it('shows the middle carry and range of a filled square, and what a started one needs', () => {
    const html = chart([...filled('sw', 'half', 55), wedgeBall('lw', 'full', 70)]);
    expect(html).toContain('aria-label="56° half, 55 yds, 52–59"');
    expect(html).toContain('aria-label="60° full, 70 yds, 1 of 3 balls"');
    expect(html).toContain('aria-label="PW half, 0 of 3 balls"');
    expect(html).toContain('yds middle carry<small>52–59, 3 balls');
    // Three dots for each square still to fill, one of them hit.
    expect(html.match(/class="wedge__dots"/g)).toHaveLength(11);
    expect(html.match(/wedge__dot--hit/g)).toHaveLength(1);
  });

  it('names the widest gap, and marks one worth closing', () => {
    expect(chart(filled('sw', 'half', 55))).toContain('Fill two squares');
    expect(chart([...filled('sw', 'half', 55), ...filled('sw', 'full', 85)])).toContain(
      'Widest gap 30 yds</strong><span class="page__note">56° half 55 to 56° full 85'
    );
    expect(chart([...filled('sw', 'half', 55), ...filled('sw', 'full', 64)])).not.toContain('wedge__hole--wide');
  });

  it('speaks metres to a metric player', () => {
    expect(chart(filled('sw', 'half', 100), { unitSystem: 'metric' })).toContain('91</span><span>m middle carry');
  });

  it('asks before taking anything out', () => {
    const records = filled('sw', 'half', 55);
    expect(chart(records)).toContain('Remove last');
    expect(chart([])).not.toContain('Remove last');
    expect(chart(records, { asking: 'all' })).toContain('Start 56° half again? Its balls stop counting.');
    expect(chart(records, { asking: 'last' })).toContain('Remove the last ball, 59 yds?');
  });

  it('says when results are not saved yet, or could not be read', () => {
    expect(chart([])).not.toContain('practice__alert');
    expect(chart([], { waiting: 1 })).toContain('1 result waiting to be saved.');
    expect(chart([], { refused: 1 })).toContain('Not saved: 1.');
    expect(chart([], { waiting: 2, loadFailed: true })).toMatch(/could not be read.*2 results waiting/);
  });
});

function targets(records: PracticeRecord[], props: Partial<Parameters<typeof RandomTargets>[0]> = {}) {
  return text(
    renderToString(
      <RandomTargets
        records={records}
        unitSystem="imperial"
        range={{ min: 60, max: 170 }}
        onChangeRange={nothing}
        blocked={null}
        onStart={nothing}
        {...props}
      />
    )
  );
}

const game = (carry: number, side: number | null = 0) =>
  makeRecord('target_game', { balls: [scoreBall(100, { carry, side }, { club: 'pw' })] });

describe('the random targets page', () => {
  it('draws the scoring before the first game, and no lists', () => {
    const html = targets([]);
    expect(html).toContain('100 in the middle, 0 at the edge');
    expect(html).not.toContain('Best games');
  });

  it('lists the saved games, the best first', () => {
    const html = targets([game(96), game(100), game(98)], { initialView: 'best' });
    expect([...html.matchAll(/<strong class="page__number">(\d+)/g)].map(([, total]) => total)).toEqual([
      '100',
      '90',
      '80',
    ]);
    expect(html.match(/Last game<\/b>/g)).toHaveLength(1);
  });

  it('names how far the clubs go only when the flags go past them', () => {
    const carries = [
      { club: 'lw', carry: 66 },
      { club: 'pw', carry: 112 },
    ];
    expect(targets([], { carries })).toContain('Your clubs carry 66 to 112 yds');
    expect(targets([], { carries, range: { min: 60, max: 120 } })).not.toContain('Your clubs carry');
  });

  it('shows the last game beside the personal best', () => {
    const html = targets([game(100), game(96)]);
    expect(html).toMatch(/Points<\/dt><dd[^>]*>80</);
    expect(html).toMatch(/Personal best<\/dt><dd[^>]*>100</);
    expect(html).toMatch(/Best ball<\/dt><dd>80<small>100 yds, PW</);
    expect(html).not.toContain('New best');
    expect(targets([game(96), game(100)])).toContain('New best');
  });

  it('does not call the first game a new best', () => {
    expect(targets([game(100)])).not.toContain('New best');
  });

  it('says when balls had no direction', () => {
    expect(targets([game(100, null)])).toContain('Distance only: 1');
  });

  it('says a stopped game was not saved', () => {
    expect(targets([], { stoppedAfter: 3 })).toContain('Stopped after 3 balls. Not saved.');
  });

  it('shows round limits in metres', () => {
    const html = targets([], { unitSystem: 'metric' });
    expect(html).toContain('>55</output>');
    expect(html).toContain('>155</output>');
  });
});
