import { describe, expect, it, vi } from 'vitest';
import { CHECK_LIST, LIST, makeShot, recorder, shown } from './provingRun.fixtures';
import {
  ballInPlay,
  ballPlaces,
  currentRun,
  isFinished,
  LATE_MS,
  markEvent,
  provingShot,
  readRuns,
  reasonEvent,
  runScore,
  score,
  shotEvent,
  skipEvent,
  undoEvent,
  unmarkedPlaces,
  wentWrong,
} from './provingRun';

function start(list = LIST) {
  const kept = recorder(list);
  const { run, save } = kept;
  return {
    ...kept,
    hit: (number: number) => save(shotEvent(run(), shown(number))),
    mark: (result: 'right' | 'wrong' | 'missed') => save(markEvent(run(), ballInPlay(run())!, result)),
    undo: () => save(undoEvent(run())),
    results: () => ballPlaces(run()).map(({ ball }) => ball.result ?? (ball.shot ? 'unmarked' : 'open')),
    shots: () => ballPlaces(run()).map(({ ball }) => ball.shot?.shot_number ?? null),
  };
}

describe('a proving run', () => {
  it('goes ball by ball to a full result', () => {
    const { hit, mark, run, results } = start();
    expect(ballInPlay(run())?.number).toBe(1);
    hit(1);
    expect(ballInPlay(run())?.number).toBe(1);
    mark('right');
    expect(ballInPlay(run())?.number).toBe(2);
    hit(2);
    mark('wrong');
    expect(ballInPlay(run())?.runStep.step.id).toBe('swing');
    expect(isFinished(run())).toBe(false);
    mark('right');

    expect(results()).toEqual(['right', 'wrong', 'right']);
    expect(isFinished(run())).toBe(true);
    expect(ballInPlay(run())).toBeNull();
    expect(runScore(run())).toEqual({ right: 2, total: 3, skipped: 0, unmarked: 0, done: 3 });
    expect(wentWrong(run()).map(({ number, ball }) => [number, ball.shot?.shot_number])).toEqual([[2, 2]]);
  });

  it('records a ball the monitor did not show', () => {
    const { mark, run, results } = start();
    mark('missed');
    expect(results()).toEqual(['missed', 'open', 'open']);
    expect(wentWrong(run())).toHaveLength(1);
  });

  it('keeps both shots when a second one comes before the first is marked', () => {
    const { hit, mark, run, save, results, shots } = start();
    hit(1);
    hit(2);
    expect(shots()).toEqual([1, 2, null]);
    // The question is about the shot on screen.
    expect(ballInPlay(run())?.number).toBe(2);
    mark('right');
    expect(results()).toEqual(['unmarked', 'right', 'open']);
    mark('right');
    expect(isFinished(run())).toBe(false);
    const [first] = unmarkedPlaces(run());
    save(markEvent(run(), first, 'wrong'));
    expect(results()).toEqual(['wrong', 'right', 'right']);
    expect(isFinished(run())).toBe(true);
  });

  it('keeps asking about the newest shot while an older one is marked on the page', () => {
    const { hit, run, save } = start();
    hit(1);
    hit(2);
    save(markEvent(run(), ballPlaces(run())[0], 'right'));
    expect(ballInPlay(run())?.ball.shot?.shot_number).toBe(2);
  });

  it('makes one shot too many an extra ball of its step, never a false hit', () => {
    const { hit, run, shots, results } = start();
    hit(1);
    hit(2);
    hit(3);
    expect(shots()).toEqual([1, 2, 3, null]);
    expect(results()).toEqual(['unmarked', 'unmarked', 'unmarked', 'open']);
    expect(ballInPlay(run())?.runStep.step.id).toBe('drive');
  });

  it('saves a shot during a practice swing as a false hit, and lets that be undone', () => {
    const { hit, mark, undo, run, results, shots } = start();
    mark('missed');
    mark('missed');
    hit(7);
    expect(results()).toEqual(['missed', 'missed', 'false_hit']);
    expect(wentWrong(run()).at(-1)?.ball.shot?.shot_number).toBe(7);
    undo();
    expect(results()).toEqual(['missed', 'missed', 'open']);
    expect(shots()).toEqual([null, null, null]);
    // The same shot reported again, by a second screen, stays undone.
    hit(7);
    expect(results()).toEqual(['missed', 'missed', 'open']);
  });

  it('undoes marks one by one, back to the question', () => {
    const { hit, mark, undo, run, results } = start();
    hit(1);
    mark('right');
    hit(2);
    mark('wrong');
    undo();
    expect(results()).toEqual(['right', 'unmarked', 'open']);
    expect(ballInPlay(run())?.number).toBe(2);
    undo();
    expect(results()).toEqual(['unmarked', 'unmarked', 'open']);
    expect(undoEvent(run())).toBeNull();
  });

  it('gives a late shot back to the ball marked as not shown', () => {
    const { hit, mark, undo, results, shots } = start();
    mark('missed');
    hit(1);
    undo();
    expect(shots()).toEqual([1, null, null]);
    expect(results()).toEqual(['unmarked', 'open', 'open']);
  });

  it('skips the balls left in a step, but not one that was hit', () => {
    const { hit, run, save, undo, results } = start();
    hit(1);
    save(skipEvent(run(), 'drive'));
    expect(results()).toEqual(['unmarked', 'skipped', 'open']);
    expect(score(run().steps[0].balls)).toEqual({ right: 0, total: 2, skipped: 1, unmarked: 1, done: 2 });
    expect(wentWrong(run())).toEqual([]);
    undo();
    expect(results()).toEqual(['unmarked', 'open', 'open']);
  });

  it('takes a reason, another one, or none', () => {
    const { hit, mark, run, save } = start();
    hit(1);
    expect(ballPlaces(run())[0].ball.reason).toBeNull();
    mark('wrong');
    const choose = (reason: 'speed' | 'late') => {
      save(reasonEvent(run(), ballPlaces(run())[0], reason));
      return ballPlaces(run())[0].ball.reason;
    };
    expect(choose('speed')).toBe('speed');
    expect(choose('late')).toBe('late');
    expect(choose('late')).toBeNull();
  });

  it('drops the reason with the mark it explained', () => {
    const { hit, mark, undo, run, save } = start();
    hit(1);
    mark('wrong');
    save(reasonEvent(run(), ballPlaces(run())[0], 'speed'));
    undo();
    mark('right');
    expect(ballPlaces(run())[0].ball).toMatchObject({ result: 'right', reason: null });
  });

  it('counts a shot two screens report once', () => {
    const { records, run, shots, save } = start();
    const event = shotEvent(run(), shown(1));
    save(event);
    save(event);
    expect(shots()).toEqual([1, null, null]);
    expect(shotEvent(run(), shown(1))).toBeNull();
    expect(readRuns(records)).toHaveLength(1);
  });

  it('never calls a run right when a false hit shows just after the last press', () => {
    vi.useFakeTimers();
    const { hit, mark, undo, run, results } = start();
    hit(1);
    mark('right');
    hit(2);
    mark('right');
    mark('right');
    expect(runScore(run()).right).toBe(3);
    vi.advanceTimersByTime(LATE_MS - 1);
    hit(3);
    expect(results()).toEqual(['right', 'right', 'false_hit']);
    expect(isFinished(run())).toBe(true);
    undo();
    expect(results()).toEqual(['right', 'right', 'right']);
    // A ball hit after the run is over is not part of it.
    vi.advanceTimersByTime(2);
    expect(shotEvent(run(), shown(4))).toBeNull();
    vi.useRealTimers();
  });

  it('gives a ball hit soon after a practice swing to the next step once the false hit is undone', () => {
    const list = { ...LIST, steps: [...LIST.steps].reverse() };
    const { hit, mark, undo, run, results, shots } = start(list);
    mark('right');
    hit(1);
    expect(results()).toEqual(['false_hit', 'open', 'open']);
    undo();
    expect(results()).toEqual(['right', 'unmarked', 'open']);
    expect(shots()).toEqual([null, 1, null]);
    expect(ballInPlay(run())?.number).toBe(2);
    mark('right');
    undo();
    expect(results()).toEqual(['right', 'unmarked', 'open']);
  });

  it('gives shots heard of late to the balls marked as not shown', () => {
    vi.useFakeTimers({ now: Date.parse('2026-12-23T10:00:00Z') });
    const { mark, run, save, results, shots } = start();
    const at = (time: string, number: number) => shown(number, { timestamp: `2026-12-23T${time}Z` });
    vi.setSystemTime(Date.parse('2026-12-23T10:01:00Z'));
    mark('missed');
    vi.setSystemTime(Date.parse('2026-12-23T10:02:00Z'));
    mark('missed');
    vi.setSystemTime(Date.parse('2026-12-23T10:03:00Z'));
    save(shotEvent(run(), at('10:00:50', 1)));
    save(shotEvent(run(), at('10:01:50', 2)));
    expect(shots()).toEqual([1, 2, null]);
    expect(results()).toEqual(['unmarked', 'unmarked', 'open']);
    expect(ballInPlay(run())?.number).toBe(2);
    vi.useRealTimers();
  });

  it('keeps a miss when the next ball is hit right after it', () => {
    vi.useFakeTimers();
    const { hit, mark, results } = start();
    mark('missed');
    vi.advanceTimersByTime(5000);
    hit(2);
    expect(results()).toEqual(['missed', 'unmarked', 'open']);
    vi.useRealTimers();
  });

  it('ignores shots once every ball is hit', () => {
    vi.useFakeTimers();
    const { mark, run } = start();
    mark('missed');
    mark('missed');
    mark('right');
    vi.advanceTimersByTime(LATE_MS + 1);
    expect(shotEvent(run(), shown(9))).toBeNull();
    vi.useRealTimers();
  });
});

describe('steps without a swing', () => {
  it('are answered without a shot and never take one', () => {
    const { hit, mark, run, results, shots } = start(CHECK_LIST);
    hit(1);
    expect(results()).toEqual(['open', 'open', 'open', 'open']);
    mark('wrong');
    hit(2);
    mark('right');
    mark('right');
    mark('right');
    expect(shots()).toEqual([null, 2, null, null]);
    expect(results()).toEqual(['wrong', 'right', 'right', 'right']);
    expect(isFinished(run())).toBe(true);
    expect(wentWrong(run()).map(({ number }) => number)).toEqual([1]);
  });

  it('do not take a shot heard of late from the ball it belongs to', () => {
    vi.useFakeTimers({ now: Date.parse('2026-12-23T10:01:00Z') });
    const { mark, run, save, shots } = start(CHECK_LIST);
    mark('right');
    save(shotEvent(run(), shown(1, { timestamp: '2026-12-23T10:00:50Z' })));
    expect(shots()).toEqual([null, 1, null, null]);
    vi.useRealTimers();
  });
});

describe('the saved shot', () => {
  it('keeps the numbers as shown, where they came from and whether the read was unsure', () => {
    expect(provingShot(makeShot(4, { club: '7-iron', ball_speed_source: 'unsure' }))).toEqual({
      shot_number: 4,
      timestamp: 't4',
      club: '7-iron',
      ball_speed_mph: 140,
      launch_angle_vertical: 12,
      launch_angle_horizontal: -2,
      carry_yards: 225,
      sources: { ball_speed: 'unsure', angle: 'camera', launch_vertical: 'camera', launch_horizontal: 'camera' },
      unsure: true,
    });
  });

  it('takes the numbers as they read when it is marked', () => {
    const { hit, run, save } = start();
    hit(1);
    save(markEvent(run(), ballInPlay(run())!, 'right', shown(1, { carry_spin_adjusted: 231 })));
    expect(ballPlaces(run())[0].ball.shot?.carry_yards).toBe(231);
  });
});

describe('older runs', () => {
  it('stay readable after the list changes, while a new run starts', () => {
    const old = recorder();
    old.save(markEvent(old.run(), ballInPlay(old.run())!, 'missed'));
    const runs = readRuns(old.records);
    const changed = { ...LIST, version: 'v2', steps: LIST.steps.slice(1) };

    expect(currentRun(runs, LIST)?.id).toBe('run-1');
    expect(currentRun(runs, changed)).toBeNull();
    expect(runs[0].steps.map(({ step }) => step.do.en)).toEqual(['Hit a drive', 'Practice swing']);

    const next = recorder(changed, 'run-2');
    const both = readRuns([...old.records, ...next.records]);
    expect(currentRun(both, changed)?.id).toBe('run-2');
    expect(both).toHaveLength(2);
  });

  it('leave other practice records and strays alone', () => {
    const { records } = recorder();
    const stray = { event: 'skip', run_id: 'gone', step_id: 'drive' };
    expect(
      readRuns([
        { id: 'x', profile_id: 'morgan', kind: 'wedge_ball', data: { carry_yards: 40 } },
        { id: 'y', profile_id: 'morgan', kind: 'proving_run', data: stray },
        ...records,
      ])
    ).toHaveLength(1);
    expect(readRuns([])).toEqual([]);
    expect(currentRun([], LIST)).toBeNull();
  });
});
