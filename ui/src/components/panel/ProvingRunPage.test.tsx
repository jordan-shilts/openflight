import { renderToString } from 'react-dom/server';
import { afterEach, describe, expect, it } from 'vitest';
import { setActiveLocale } from '../../i18n';
import { ProvingRunView } from './ProvingRunPage';
import { CHECK_LIST, LIST, recorder, shown } from './provingRun.fixtures';
import { ballInPlay, ballPlaces, markEvent, reasonEvent, shotEvent, skipEvent } from './provingRun';

function render(records = [] as ReturnType<typeof recorder>['records'], overrides = {}) {
  const html = renderToString(
    <ProvingRunView
      profileId="morgan"
      records={records}
      loaded
      waiting={0}
      refused={0}
      loadFailed={false}
      unitSystem="imperial"
      blocked={null}
      list={LIST}
      onShowShot={() => {}}
      {...overrides}
    />
  );
  return html.replace(/<!-- -->/g, '');
}

function finished(results: Array<'right' | 'wrong' | 'missed'>) {
  const kept = recorder();
  results.forEach((result, index) => {
    if (result !== 'missed' && index < 2) kept.save(shotEvent(kept.run(), shown(index + 1)));
    kept.save(markEvent(kept.run(), ballInPlay(kept.run())!, result));
  });
  return kept;
}

afterEach(() => setActiveLocale('en'));

describe('ProvingRunPage', () => {
  it('lists the balls before the first run', () => {
    const html = render();
    expect(html).toContain('3 balls and checks');
    expect(html).toContain('Hit a drive');
    expect(html).toContain('>Start<');
    expect(html).toContain('Simulated shots and other players’ shots never count.');
    expect(html).not.toContain('Earlier runs');
  });

  it('waits for the saved runs before it offers to start', () => {
    const html = render([], { loaded: false });
    expect(html).toContain('aria-busy="true"');
    expect(html).not.toContain('>Start<');
  });

  it('shows the ball to hit, with one mark per ball', () => {
    const { records } = finished(['missed']);
    const html = render(records);
    expect(html).toContain('2 of 3');
    expect(html).toContain('Then check: It has a direction.');
    expect(html).toContain('>Continue<');
    expect(html).toContain('Undo last mark');
    expect(html).toContain('Skip this step');
    expect(html.match(/role="img"/g)).toHaveLength(3);
  });

  it('lets a passed over shot be marked, and says when it was unsure', () => {
    const kept = recorder();
    kept.save(shotEvent(kept.run(), shown(1, { club: '7-iron', ball_speed_source: 'unsure' })));
    kept.save(shotEvent(kept.run(), shown(2)));
    expect(render(kept.records)).toContain('0 of 2 right, 2 to mark');
    const html = render(kept.records, { initialView: 'toMark' });
    expect(html).toContain('Still to mark <small>2</small>');
    expect(html).toContain('Shot 1, 7 Iron, 140 mph (unsure)');
    expect(html).toContain('Shot 2, Driver, 140 mph<');
  });

  it('gives an honest result when every ball was right', () => {
    const html = render(finished(['right', 'right', 'right']).records);
    expect(html).toContain('3 of 3 right');
    expect(html).toContain('2 of 2 right');
    expect(html).toContain('Everything was right on the day. That is good evidence, not a promise');
    expect(html).not.toContain('What went wrong');
    expect(html).toContain('>New run<');
  });

  it('lists what went wrong with the shot number and an optional reason', () => {
    const kept = finished(['missed', 'wrong', 'right']);
    kept.save(reasonEvent(kept.run(), ballPlaces(kept.run())[1], 'carry'));
    const html = render(kept.records);
    expect(html).toContain('1 of 3 right');
    expect(html).toContain('Not everything was right on the day.');
    expect(html).toContain('1. Hit a drive');
    expect(html).toContain('It showed nothing.');
    expect(html).toContain('Shot 2, Driver');
    expect(html).toMatch(/aria-pressed="true"[^>]*>Carry</);
  });

  it('names what failed in a step without a swing, and asks for no shot reason', () => {
    const kept = recorder(CHECK_LIST);
    kept.save(markEvent(kept.run(), ballInPlay(kept.run())!, 'wrong'));
    const html = render(kept.records, { list: CHECK_LIST, initialView: 'wentWrong' });
    const wrong = html.slice(html.indexOf('What went wrong'));
    expect(wrong).toContain('1. Reload the screen');
    expect(wrong).toContain('It is all there');
    expect(wrong).not.toContain('What was wrong?');
  });

  it('does not call a run with skipped balls a full pass', () => {
    const kept = recorder();
    kept.save(skipEvent(kept.run(), 'drive'));
    kept.save(markEvent(kept.run(), ballInPlay(kept.run())!, 'right'));
    const html = render(kept.records);
    expect(html).toContain('1 of 3 right, 2 skipped');
    expect(html).toContain('but some steps were skipped');
  });

  it('shows a run of an older list as past and starts a new one', () => {
    const html = render(finished(['missed']).records, { list: { ...LIST, version: 'v2' }, initialView: 'past' });
    expect(html).toContain('>Start<');
    expect(html).toContain('Earlier runs');
    expect(html).toContain('0 of 3 right');
    expect(html).toContain('Not finished');
    expect(html).toContain('List v1');
  });

  it('does not start over another drill', () => {
    const html = render([], { blocked: 'Finish or stop the running drill first.' });
    expect(html).toContain('Finish or stop the running drill first.');
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*>Start</);
  });

  it('says when marks still wait to be saved', () => {
    expect(render([], { waiting: 2 })).toContain('2 results are waiting to be saved.');
  });

  it('speaks the chosen language, with English where the list has no other', () => {
    setActiveLocale('es');
    const html = render();
    expect(html).toContain('Empezar');
    expect(html).toContain('Hit a drive');
  });
});
