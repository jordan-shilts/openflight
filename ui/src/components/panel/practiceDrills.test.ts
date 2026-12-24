import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Shot } from '../../types/shot';
import { useDrillStore } from '../../stores/useDrillStore';
import { useMeasuringStore } from '../../stores/useMeasuringStore';
import { usePracticeStore } from '../../stores/usePracticeStore';
import { useProfileStore } from '../../stores/useProfileStore';
import { useShotStore } from '../../stores/useShotStore';
import { useUnitPreferenceStore } from '../../stores/useUnitPreferenceStore';
import { ASK_MS, SETTLE_MS } from '../../utils/armed';
import { landed, makeShot, wedgeBall } from './practiceFixtures';
import { RESULT_MS, startTargetDrill } from './targetDrill';
import { partSwings } from './shotPool';
import { readGame } from './targetGame';
import { squareBalls } from './wedgeChart';
import { forgetDeletedShot, startWedgeDrill } from './wedgeDrill';

const HALF = { club: 'sw', swing: 'half' } as const;
const profile = (id: string, name: string) => ({ id, name, created_at: '', settings: {} });
const drill = () => useDrillStore.getState().drill!;
const records = () => usePracticeStore.getState().records;
const settle = () => vi.advanceTimersByTimeAsync(0);

async function hit(shot: Shot) {
  useShotStore.getState().addShot(shot);
  await settle();
}

const player = (id: string) => useProfileStore.setState({ activeProfileId: id });

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal('fetch', async (_url: string, init?: RequestInit) =>
    init?.method === 'POST' ? new Response('{}', { status: 201 }) : new Response('no', { status: 500 })
  );
  useProfileStore.setState({
    profiles: [profile('morgan', 'Morgan'), profile('taylor', 'Taylor')],
    activeProfileId: 'morgan',
    loaded: true,
  });
  usePracticeStore.setState({ profileId: 'morgan', records: [], unsaved: [] });
  useUnitPreferenceStore.setState({ unitSystem: 'imperial' });
});

afterEach(() => {
  useDrillStore.getState().setDrill(null);
  useShotStore.getState().clearShots();
  useMeasuringStore.getState().goOffline();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('hitting a wedge square', () => {
  const start = (onEnd = vi.fn()) => {
    startWedgeDrill({ profileId: 'morgan', square: HALF, onEnd });
    return onEnd;
  };

  it('saves each ball with what other pages recognise it by, and ends after three', async () => {
    const onEnd = start();
    expect(drill().describe()).toEqual({
      caption: 'Ball 1 of 3',
      number: '56°',
      headline: 'half',
      large: true,
      action: 'Stop',
    });

    const first = landed('a', 60, 0, { shot_number: 7 });
    await hit(first);
    expect(records()[0]).toMatchObject({
      kind: 'wedge_ball',
      data: { ...HALF, carry_yards: 60, ball_speed_mph: 60, shot_number: 7, shot_timestamp: 'a' },
    });
    expect(drill().describe().caption).toBe('Ball 2 of 3');
    expect(drill().sentence!(first)).toBe('Counted. 56° half: 60 yds.');

    await hit(landed('b', 64, 0));
    await hit(landed('c', 66, 0));
    expect(drill()).toMatchObject({ finished: true });
    expect(drill().describe()).toMatchObject({ headline: 'Square filled', action: 'Open chart' });
    expect(drill().sentence!(first)).toContain('64 yds');

    // A ball after the square is done must not end up in it, nor pass for a full swing in the bag.
    const extra = landed('d', 95, 0);
    await hit(extra);
    expect(squareBalls(records(), HALF)).toHaveLength(3);
    expect(partSwings(records()).hasShot(extra)).toBe(true);
    expect(drill().sentence!(extra)).toContain('Not counted: 56° half is full');
    expect(drill()).toMatchObject({ finished: true });

    const otherClub = landed('e', 95, 0, { club: 'pw' });
    await hit(otherClub);
    expect(partSwings(records()).hasShot(otherClub)).toBe(false);
    expect(drill().sentence!(otherClub)).toBeNull();

    drill().onAction();
    expect(useDrillStore.getState().drill).toBeNull();
    expect(onEnd).toHaveBeenCalledOnce();
  });

  it('leaves full swings after a filled full-swing square in the bag', async () => {
    const square = { club: 'sw', swing: 'full' } as const;
    startWedgeDrill({ profileId: 'morgan', square, onEnd: vi.fn() });
    for (const at of ['a', 'b', 'c', 'd']) await hit(landed(at, 95, 0));
    expect(records()).toHaveLength(3);
  });

  it('counts the balls hit while the screen was asleep', async () => {
    start();
    await hit(landed('a', 60, 0));
    useShotStore.getState().setShots([landed('a', 60, 0), landed('b', 62, 0), landed('c', 64, 0)]);
    await settle();
    expect(squareBalls(records(), HALF).map((ball) => ball.carry)).toEqual([60, 62, 64]);
    expect(drill()).toMatchObject({ finished: true });
  });

  it('goes on where the square stood, and hits three more once it was full', async () => {
    usePracticeStore.setState({ records: [wedgeBall('sw', 'half', 60)] });
    start();
    expect(drill().describe().caption).toBe('Ball 2 of 3');
    usePracticeStore.setState({ records: [60, 61, 62].map((carry) => wedgeBall('sw', 'half', carry)) });
    start();
    expect(drill().describe().caption).toBe('Ball 1 of 3');
    await hit(landed('a', 60, 0));
    expect(drill().describe().caption).toBe('Ball 2 of 3');
  });

  it.each([
    ['unsure read', 'Unsure read', { ball_speed_source: 'unsure' }],
    ['simulated shot', 'Simulated', { mode: 'mock', launch_angle_vertical_source: 'mock' }],
    ['launch not read', 'Not fully measured', { launch_angle_vertical: null }],
    ['hit with the Pitching Wedge', 'Other club', { club: 'pw' }],
  ] as const)('says why a ball did not count: %s', async (words, short, overrides) => {
    start();
    const shot = makeShot(overrides);
    await hit(shot);
    expect(squareBalls(records(), HALF)).toEqual([]);
    // Its ball speed was read, so the bag must know that it was a part swing.
    expect(partSwings(records()).hasShot(shot)).toBe(words === 'launch not read');
    expect(drill().describe()).toMatchObject({ number: '56°', headline: 'half' });
    expect(drill().sentence!(shot)).toContain(words);
    expect(drill().sentence!(makeShot({ timestamp: 'earlier' }))).toBeNull();
    // The card says it too: over the full screen number there is no such line.
    expect(drill().describe().caption).toBe(`${short}, not counted. Ball 1 again.`);
    await hit(landed('a', 60, 0));
    expect(drill().describe().caption).toBe('Ball 2 of 3');
  });

  it('waits for a launch that is read after the shot arrives', async () => {
    start();
    const early = makeShot({ launch_angle_vertical: null });
    useShotStore.getState().addShot(early);
    useShotStore.getState().startShotProcessing('camera_processing', early.timestamp);
    await settle();
    expect(drill().sentence!(early)).toBe('Still reading this shot.');
    expect(records()).toEqual([]);
    useShotStore.getState().updateShot(makeShot());
    expect(records()[0].data.carry_yards).toBe(60);
  });

  it('says to hit again while the recorder reports no ball or a failed read', () => {
    start();
    const { ingest } = useMeasuringStore.getState();
    ingest({ state: 'ready', result: 'no_ball' });
    expect(drill().describe().caption).toBe('No ball seen. Ball 1 again.');
    ingest({ state: 'measuring' });
    expect(drill().describe().caption).toBe('Ball 1 of 3');
    ingest({ state: 'ready', result: 'failed' });
    expect(drill().describe().caption).toBe('The radar read failed. Ball 1 again.');
  });

  it('asks for a ball again when its shot is deleted', async () => {
    start();
    await hit(landed('a', 60, 0));
    await hit(landed('b', 90, 0));
    await forgetDeletedShot('morgan', 'b');
    expect(squareBalls(records(), HALF).map((ball) => ball.carry)).toEqual([60]);
    expect(drill().describe().caption).toBe('Ball 2 of 3');
  });

  it('takes a deleted stored shot off the chart, whose time is written with a zone', async () => {
    start();
    await hit(landed('2026-12-20T10:00:00.250', 60, 0));
    await forgetDeletedShot('morgan', new Date('2026-12-20T10:00:00.250').toISOString().replace('Z', '+00:00'));
    expect(squareBalls(records(), HALF)).toEqual([]);
  });

  it('waits while another player is up, and never credits their shots', async () => {
    start();
    player('taylor');
    expect(drill().describe()).toMatchObject({ caption: 'Waiting for Morgan', action: 'Stop' });
    await hit(landed('a', 60, 0, { profile_id: 'taylor' }));
    expect(records()).toEqual([]);
    player('morgan');
    expect(drill().describe().caption).toBe('Ball 1 of 3');
  });

  it('ends when its player is removed', () => {
    start();
    useProfileStore.setState({ profiles: [profile('taylor', 'Taylor')], activeProfileId: 'taylor' });
    expect(useDrillStore.getState().drill).toBeNull();
  });
});

describe('a target game', () => {
  const RANGE = { min: 100, max: 200 };
  /** Always the nearest distance not used yet: 100, 105, 110 and on. */
  const start = (onEnd = vi.fn()) => {
    startTargetDrill({ profileId: 'morgan', range: RANGE, onEnd, random: () => 0 });
    return onEnd;
  };

  it('scores a ball at the flag that was out, then puts out the next one', async () => {
    start();
    expect(drill().targetYards).toBe(100);
    expect(drill().describe()).toEqual({
      caption: 'Ball 1 of 10',
      number: '100',
      headline: 'yds target',
      large: true,
      waiting: true,
      action: 'Stop',
    });

    const shot = landed('a', 104, 3);
    await hit(shot);
    expect(drill().targetYards).toBe(100);
    expect(drill().describe()).toMatchObject({
      caption: '75 points, 3 right. Ball 1 of 10',
      number: '4',
      headline: 'long',
    });
    expect(drill().describe().waiting).toBeUndefined();
    expect(drill().sentence!(shot)).toBe('4 long and 3 right. 75 points.');

    vi.advanceTimersByTime(RESULT_MS);
    expect(drill().targetYards).toBe(105);
    expect(drill().describe()).toMatchObject({ caption: 'Ball 2 of 10, 75 points', number: '105', waiting: true });
    expect(drill().sentence!(shot)).toBe('4 long and 3 right. 75 points. The flag was at 100 yds.');
  });

  it('says when only the distance counted', async () => {
    start();
    const shot = landed('a', 98, 0, { launch_angle_horizontal: null });
    await hit(shot);
    expect(drill().describe().caption).toBe('90 points, direction not read. Ball 1 of 10');
    expect(drill().sentence!(shot)).toBe('2 short. 90 points. Direction was not read, so only the distance counts.');
  });

  it('does not use up a ball on an unsure or simulated shot', async () => {
    start();
    const unsure = makeShot({ ball_speed_source: 'unsure' });
    await hit(unsure);
    expect(drill().describe().caption).toBe('Unsure read, not counted. Ball 1 again.');
    await hit(makeShot({ timestamp: 'b', mode: 'mock', angle_source: 'mock' as Shot['angle_source'] }));
    expect(drill().describe().caption).toBe('Simulated, not counted. Ball 1 again.');
    expect(drill().targetYards).toBe(100);
    expect(drill().sentence!(unsure)).toContain('Not counted');
  });

  it('does not leave the last result up over a ball that did not count', async () => {
    start();
    await hit(landed('a', 100, 0));
    expect(drill().describe().headline).toBe('Right distance');
    await hit(makeShot({ timestamp: 'b', ball_speed_source: 'unsure' }));
    expect(drill().describe()).toMatchObject({
      caption: 'Unsure read, not counted. Ball 2 again.',
      number: '105',
    });
  });

  it('keeps the last shot in full view while it is still being read', async () => {
    start();
    const early = makeShot({ launch_angle_vertical: null });
    useShotStore.getState().addShot(early);
    useShotStore.getState().startShotProcessing('camera_processing', early.timestamp);
    await settle();
    expect(drill().describe().waiting).toBe(false);
  });

  it('suggests a club without changing anything', () => {
    useShotStore.getState().setShots(['a', 'b', 'c'].map((at) => landed(at, 98, 0, { club: 'pw' })));
    start();
    expect(drill().describe().caption).toBe('Ball 1 of 10, your PW goes 98 yds');
  });

  it('saves once after ten balls and ignores the eleventh', async () => {
    const onEnd = start();
    for (let ball = 0; ball < 11; ball++) {
      await hit(landed(`ball-${ball}`, drill().targetYards!, 0, { shot_number: ball }));
      vi.advanceTimersByTime(RESULT_MS);
    }
    expect(records()).toHaveLength(1);
    expect(records()[0]).toMatchObject({
      kind: 'target_game',
      data: { total: 1000, min_yards: 100, max_yards: 200 },
    });
    expect(records()[0].data.balls).toHaveLength(10);
    expect(drill()).toMatchObject({ finished: true });
    expect(drill().describe()).toMatchObject({
      caption: 'Game finished',
      headline: '1000 points',
      action: 'Summary',
    });
    drill().onAction();
    expect(onEnd).toHaveBeenCalledWith(null);
  });

  it('asks before throwing a started game away, and saves nothing', async () => {
    const onEnd = start();
    await hit(landed('a', 100, 0));
    drill().onAction();
    expect(onEnd).not.toHaveBeenCalled();
    expect(drill().describe()).toMatchObject({
      caption: 'Nothing is saved if you stop now',
      confirm: { label: 'Yes, stop' },
      action: 'Keep playing',
      settling: true,
    });

    vi.advanceTimersByTime(ASK_MS);
    expect(drill().describe().caption).toContain('Ball 2 of 10');

    drill().onAction();
    // A bounce of that press lands on either answer, and changes nothing.
    drill().describe().confirm!.onPress();
    drill().onAction();
    expect(drill().describe().settling).toBe(true);
    vi.advanceTimersByTime(SETTLE_MS);
    drill().onAction();
    expect(drill().describe().action).toBe('Stop');

    drill().onAction();
    vi.advanceTimersByTime(SETTLE_MS);
    drill().describe().confirm!.onPress();
    expect(useDrillStore.getState().drill).toBeNull();
    expect(onEnd).toHaveBeenCalledWith(1);
    expect(records()).toEqual([]);
  });

  it('goes on after a reload, until it is finished or stopped', async () => {
    const kept = new Map<string, string>();
    const localStorage = {
      getItem: (key: string) => kept.get(key) ?? null,
      setItem: (key: string, value: string) => kept.set(key, value),
      removeItem: (key: string) => kept.delete(key),
    };
    vi.stubGlobal('window', { localStorage });
    start();
    expect(readGame('morgan')).toBeNull();
    await hit(landed('a', 100, 0));
    vi.advanceTimersByTime(RESULT_MS);

    useDrillStore.getState().setDrill(null);
    expect(readGame('taylor')).toBeNull();
    const resume = readGame('morgan');
    expect(resume).toMatchObject({ target: 105, range: RANGE, balls: [{ points: 100 }] });
    startTargetDrill({ profileId: 'morgan', range: { min: 20, max: 60 }, resume, onEnd: vi.fn(), random: () => 0 });
    expect(drill().targetYards).toBe(105);
    expect(drill().describe().caption).toContain('Ball 2 of 10, 100 points');
    await hit(landed('b', 105, 0));
    vi.advanceTimersByTime(RESULT_MS);
    expect(drill().targetYards).toBe(110);

    drill().onAction();
    vi.advanceTimersByTime(SETTLE_MS);
    drill().describe().confirm!.onPress();
    expect(readGame('morgan')).toBeNull();
    for (const bad of ['{', 'null', '{"profileId":"morgan"}', '{"profileId":"morgan","balls":[null]}']) {
      kept.set('openflight.target-game', bad);
      expect(readGame('morgan')).toBeNull();
    }
  });

  it('stops at once before the first ball', () => {
    const onEnd = start();
    drill().onAction();
    expect(onEnd).toHaveBeenCalledWith(0);
  });

  it('takes its flag down while another player is up, and keeps the score', async () => {
    start();
    await hit(landed('a', 100, 0));
    player('taylor');
    expect(drill().targetYards).toBeUndefined();
    expect(drill().describe()).toMatchObject({ caption: 'Waiting for Morgan', headline: 'Ball 2 of 10' });
    await hit(landed('b', 100, 0, { profile_id: 'taylor' }));
    player('morgan');
    vi.advanceTimersByTime(RESULT_MS);
    expect(drill().describe().caption).toBe('Ball 2 of 10, 100 points');
  });

  it('shows metres to a metric player, on a round number', () => {
    useUnitPreferenceStore.setState({ unitSystem: 'metric' });
    start();
    expect(drill().describe()).toMatchObject({ number: '90', headline: 'm target' });
  });
});
