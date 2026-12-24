import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { Drill } from '../../stores/useDrillStore';
import type { PracticeRecord } from '../../services/practiceRecords';
import { makeRecord, wedgeBall } from './practiceFixtures';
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
    expect(html).toContain('Start the monitor in swing speed mode');
    expect(html).not.toContain('Open Live');
  });

  it('links to swing speed training while it is on, and holds back drills', () => {
    expect(panel({ swingSpeedMode: true })).toContain('Open Live');
    expect(panel({ swingSpeedMode: true, page: 'wedge' })).toMatch(/disabled=""[^>]*>Hit 56° half/);
  });

  it('shows a running drill with a way back, and lets no other start', () => {
    const html = panel({ drill: DRILL, page: 'wedge' });
    expect(html).toContain('120 yds target');
    expect(html).toContain('Go to Shot');
    expect(html).toContain('Finish or stop the running drill first.');
    expect(panel({ drill: { ...DRILL, finished: true }, page: 'wedge' })).not.toContain('running drill');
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
    expect(html).toContain('aria-label="56° half, 55 yds, 52 to 59"');
    expect(html).toContain('aria-label="60° full, 70 yds, 1 of 3 balls"');
    expect(html).toContain('aria-label="PW half, 0 of 3 balls"');
    expect(html).toContain('The middle carry is 55 yds. From 3 balls.');
  });

  it('names the widest hole in words', () => {
    expect(chart(filled('sw', 'half', 55))).toContain('Fill two squares');
    expect(chart([...filled('sw', 'half', 55), ...filled('sw', 'full', 85)])).toContain(
      'Widest gap: 55 to 85 yds, between 56° half and 56° full.'
    );
    expect(chart([...filled('sw', 'half', 55), ...filled('sw', 'full', 64)])).toContain('No hole wider than 10 yds');
  });

  it('speaks metres to a metric player', () => {
    expect(chart(filled('sw', 'half', 100), { unitSystem: 'metric' })).toContain('The middle carry is 91 m.');
  });

  it('asks before taking anything out', () => {
    const records = filled('sw', 'half', 55);
    expect(chart(records)).toContain('Start this square again');
    expect(chart([])).not.toContain('Start this square again');
    expect(chart(records, { asking: 'all' })).toContain('Start 56° half again? Its balls so far stop counting.');
    expect(chart(records, { asking: 'last' })).toContain('Remove the last 56° half ball, 59 yds?');
  });

  it('says when results are not saved yet, or could not be read', () => {
    expect(chart([])).not.toContain('practice__alert');
    expect(chart([], { waiting: 1 })).toContain('1 result is waiting to be saved.');
    expect(chart([], { refused: 1 })).toContain('refused to save: 1.');
    expect(chart([], { waiting: 2, loadFailed: true })).toMatch(/could not be read.*2 results are waiting/);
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
  it('explains the scoring before the first game', () => {
    expect(targets([])).toContain('How it scores');
  });

  it('shows the last game beside the personal best', () => {
    const html = targets([game(100), game(96)]);
    expect(html).toMatch(/Points<\/dt><dd[^>]*>80</);
    expect(html).toMatch(/Personal best<\/dt><dd[^>]*>100</);
    expect(html).toContain('Best ball: 80 points at 100 yds with the PW.');
    expect(html).not.toContain('A new personal best.');
    expect(targets([game(96), game(100)])).toContain('A new personal best.');
  });

  it('does not call the first game a new best', () => {
    expect(targets([game(100)])).not.toContain('A new personal best.');
  });

  it('says when balls had no direction', () => {
    expect(targets([game(100, null)])).toContain('Balls scored on distance only: 1.');
  });

  it('says a stopped game was not saved', () => {
    expect(targets([], { stoppedAfter: 3 })).toContain('Stopped after 3 balls. Nothing was saved.');
  });

  it('shows round limits in metres', () => {
    const html = targets([], { unitSystem: 'metric' });
    expect(html).toContain('>55 m<');
    expect(html).toContain('>155 m<');
  });
});
