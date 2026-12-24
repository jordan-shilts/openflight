import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useDrillStore } from '../../stores/useDrillStore';
import { usePracticeStore } from '../../stores/usePracticeStore';
import { useProfileStore } from '../../stores/useProfileStore';
import { useShotStore } from '../../stores/useShotStore';
import { SETTLE_MS } from '../../utils/armed';
import { saveProvingEvent, startProvingDrill } from './provingDrill';
import { provingList, type ProvingList } from './provingList';
import { CHECK_LIST, LIST, makeShot } from './provingRun.fixtures';
import { ballPlaces, currentRun, LATE_MS, readRuns, startEvent } from './provingRun';

const profile = (id: string) => ({ profiles: [], active_profile_id: id });
const drill = () => useDrillStore.getState().drill!;
const status = () => drill().describe();
const labels = () => [...(status().choices ?? []).map(({ label }) => label), status().action];
let list: ProvingList = LIST;
const run = () => currentRun(readRuns(usePracticeStore.getState().records), list)!;
const begin = (chosen: ProvingList) => {
  list = chosen;
  saveProvingEvent('morgan', startEvent(list, `run-${list.version}`, '2026-12-23T10:00:00Z'));
  startProvingDrill('morgan', list);
};
const results = () => ballPlaces(run()).flatMap(({ ball }) => ball.result ?? (ball.shot ? ['unmarked'] : []));
const hit = (number: number, changes = {}) => {
  useShotStore.getState().addShot(makeShot(number, changes));
  vi.advanceTimersByTime(SETTLE_MS);
};
const press = (label: string) => {
  status()
    .choices!.find((choice) => choice.label === label)!
    .onPress();
  vi.advanceTimersByTime(SETTLE_MS);
};

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal('fetch', async () => new Response('{}', { status: 201 }));
  useProfileStore.getState().applySnapshot(profile('morgan'));
  usePracticeStore.setState({ profileId: 'morgan', records: [], unsaved: [] });
  begin(LIST);
});

afterEach(() => {
  useDrillStore.getState().setDrill(null);
  useShotStore.getState().clearShots();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('the proving run on the Shot screen', () => {
  it('asks what to hit, then whether it was right', () => {
    expect(status()).toMatchObject({ caption: '1 of 3', headline: 'Hit a drive' });
    expect(labels()).toEqual(['It showed nothing', 'Stop']);
    hit(12);
    expect(status()).toMatchObject({
      caption: '1 of 3. Shot 12, Driver',
      headline: 'It has a direction',
    });
    expect(labels()).toEqual(['Right', 'Wrong', 'Stop']);
    press('Right');
    expect(status().caption).toBe('2 of 3');
    expect(labels()).toEqual(['It showed nothing', 'Undo', 'Stop']);
    press('Undo');
    expect(labels()).toEqual(['Right', 'Wrong', 'Stop']);
  });

  it('counts an unsure shot as shown and says it was unsure', () => {
    hit(1, { ball_speed_source: 'unsure' });
    expect(status().caption).toContain('Unsure read, it counts as shown');
    press('Right');
    expect(ballPlaces(run())[0].ball.shot?.unsure).toBe(true);
  });

  it('never counts a simulated shot, and says so', () => {
    const simulated = { mode: 'mock' as const, angle_source: 'mock' as never };
    hit(1, simulated);
    expect(results()).toEqual([]);
    expect(drill().sentence?.(makeShot(1, simulated))).toContain('It does not count');
    expect(drill().sentence?.(makeShot(2))).toBeNull();
  });

  it('ignores a second tap of the same press, and one made as a shot arrives', () => {
    hit(1);
    const right = status().choices![0].onPress;
    right();
    status().choices![0].onPress();
    expect(results()).toEqual(['right']);
    vi.advanceTimersByTime(SETTLE_MS);

    useShotStore.getState().addShot(makeShot(2));
    status().choices![0].onPress();
    expect(results()).toEqual(['right', 'unmarked']);
  });

  it('looks inactive and keeps Stop shut until the buttons have settled', () => {
    useShotStore.getState().addShot(makeShot(1));
    expect(status().settling).toBe(true);
    drill().onAction();
    expect(useDrillStore.getState().drill).not.toBeNull();
    vi.advanceTimersByTime(SETTLE_MS);
    expect(status().settling).toBe(false);
    drill().onAction();
    expect(useDrillStore.getState().drill).toBeNull();
  });

  it('stays stopped when another player takes over while the buttons settle', () => {
    useShotStore.getState().addShot(makeShot(1));
    useProfileStore.getState().applySnapshot(profile('taylor'));
    vi.advanceTimersByTime(SETTLE_MS);
    expect(useDrillStore.getState().drill).toBeNull();
  });

  it('points to the page for a shot that was passed over', () => {
    hit(1);
    hit(2);
    press('Wrong');
    expect(status().caption).toBe('3 of 3. Shots to mark on the page: 1');
  });

  it('saves a shot during a practice swing as a false hit and offers to undo it', () => {
    for (let ball = 0; ball < 2; ball += 1) press('It showed nothing');
    expect(labels()).toEqual(['Nothing showed', 'Undo', 'Stop']);
    hit(20);
    expect(results().at(-1)).toBe('false_hit');
    expect(status().caption).toContain('Last swing saved as a false hit');
    expect(drill().sentence?.(makeShot(20))).toContain('Saved as a false hit');
    press('Undo');
    expect(status().caption).toBe('3 of 3');
    press('Nothing showed');
    expect(status().headline).toBe('All done. See the result on the page.');
    expect(labels()).toEqual(['Undo', 'Close']);
  });

  it('says so when a false hit shows after the last press', () => {
    for (let ball = 0; ball < 2; ball += 1) press('It showed nothing');
    press('Nothing showed');
    hit(20);
    expect(results()).toEqual(['missed', 'missed', 'false_hit']);
    expect(status().caption).toContain('Last swing saved as a false hit');
  });

  it('still hears that false hit when the run was closed at once', () => {
    for (let ball = 0; ball < 2; ball += 1) press('It showed nothing');
    press('Nothing showed');
    drill().onAction();
    hit(20, { profile_id: 'taylor' });
    expect(results().at(-1)).toBe('right');
    hit(21);
    expect(results().at(-1)).toBe('false_hit');
    vi.advanceTimersByTime(LATE_MS);
    hit(22);
    expect(ballPlaces(run())).toHaveLength(3);
  });

  it('goes on from the saved records after it was stopped', () => {
    hit(1);
    press('Right');
    drill().onAction();
    expect(useDrillStore.getState().drill).toBeNull();
    startProvingDrill('morgan', LIST);
    expect(status().caption).toBe('2 of 3');
  });

  it('pauses while another player is up', () => {
    useProfileStore.getState().applySnapshot(profile('taylor'));
    expect(useDrillStore.getState().drill).toBeNull();
    expect(run().id).toBe('run-v1');
  });

  it('stays through a repeated roster message', () => {
    useProfileStore.getState().applySnapshot(profile('morgan'));
    expect(useDrillStore.getState().drill).not.toBeNull();
  });
});

describe('a step without a swing', () => {
  beforeEach(() => begin(CHECK_LIST));

  it('says what to do and what to check, and takes the answer at once', () => {
    expect(status()).toMatchObject({ caption: '1 of 4. It is all there', headline: 'Reload the screen' });
    expect(labels()).toEqual(['Right', 'Wrong', 'Stop']);
    press('Right');
    expect(results()).toEqual(['right']);
    expect(status()).toMatchObject({ caption: '2 of 4', headline: 'Hit a drive' });
    press('Undo');
    expect(status().headline).toBe('Reload the screen');
  });

  it('shows the warning a step comes with', () => {
    const [first, ...others] = CHECK_LIST.steps;
    begin({ ...CHECK_LIST, version: 'c2', steps: [{ ...first, note: { en: 'Not fixed yet' } }, ...others] });
    expect(status().caption).toBe('1 of 4. Not fixed yet. It is all there');
    press('Right');
    expect(status().caption).toBe('2 of 4');
  });

  it('leaves a shot out of the run and says so', () => {
    hit(1);
    expect(results()).toEqual([]);
    expect(status().headline).toBe('Reload the screen');
    expect(drill().sentence?.(makeShot(1))).toContain('does not count in the run');
    press('Right');
    hit(2);
    expect(status().caption).toContain('Shot 2');
    expect(drill().sentence?.(makeShot(2))).toBeNull();
  });
});

describe('reloading the screen during a run', () => {
  const stored = new Map<string, string>();
  /** The saved records come from the monitor; the running drill was only in this screen's memory. */
  const reload = async (activeProfile = 'morgan', keepsTab = true) => {
    const { records } = usePracticeStore.getState();
    const kept = new Map(keepsTab ? stored : []);
    vi.stubGlobal('fetch', async () => new Response(JSON.stringify({ records }), { status: 200 }));
    useProfileStore.setState({ activeProfileId: '' });
    useDrillStore.setState({ drill: null });
    usePracticeStore.setState({ profileId: '', records: [], unsaved: [] });
    kept.forEach((value, key) => stored.set(key, value));
    useProfileStore.getState().applySnapshot(profile(activeProfile));
    await vi.advanceTimersByTimeAsync(0);
  };

  beforeEach(() => {
    stored.clear();
    vi.stubGlobal('sessionStorage', {
      getItem: (key: string) => stored.get(key) ?? null,
      setItem: (key: string, value: string) => stored.set(key, value),
      removeItem: (key: string) => stored.delete(key),
    });
    begin(provingList);
  });

  it('puts the row back with every mark still there', async () => {
    const before = status().headline;
    press(status().choices![0].label);
    const next = status().headline;
    expect(next).not.toBe(before);
    await reload();
    expect(status().headline).toBe(next);
    expect(results()).toHaveLength(1);
  });

  it('stays away when the run was stopped, or another player is up', async () => {
    await reload('taylor');
    expect(useDrillStore.getState().drill).toBeNull();
    useProfileStore.getState().applySnapshot(profile('morgan'));
    startProvingDrill('morgan');
    drill().onAction();
    await reload();
    expect(useDrillStore.getState().drill).toBeNull();
  });

  it('waits for Continue after a shutdown', async () => {
    await reload('morgan', false);
    expect(useDrillStore.getState().drill).toBeNull();
    await usePracticeStore.getState().load('morgan');
    expect(run().id).toBe(`run-${provingList.version}`);
  });
});
