import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Shot } from '../types/shot';
import { SHOT_GRACE_MS, useMeasuringStore } from './useMeasuringStore';
import { useShotStore } from './useShotStore';

const store = () => useMeasuringStore.getState();
const ingest: ReturnType<typeof store>['ingest'] = (message) => store().ingest(message);
const shotAt = (timestamp: string) => ({ timestamp }) as Shot;

describe('useMeasuringStore', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    useMeasuringStore.setState(useMeasuringStore.getInitialState());
    useShotStore.getState().clearShots();
    store().goOffline();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('starts offline, so a kiosk without a recorder shows nothing', () => {
    expect(useMeasuringStore.getState().state).toBe('offline');
    expect(useMeasuringStore.getState().notice).toBeNull();
  });

  it('starts a new wait with its expected length', () => {
    const before = useMeasuringStore.getState().waitId;

    useMeasuringStore.getState().ingest({ state: 'measuring', expected_s: 7.3, elapsed_s: 0 });

    const state = useMeasuringStore.getState();
    expect(state.state).toBe('measuring');
    expect(state.expectedS).toBe(7.3);
    expect(state.elapsedS).toBe(0);
    expect(state.waitId).toBe(before + 1);
  });

  it("keeps the recorder's reason with the miss, until the next swing", () => {
    ingest({ state: 'measuring' });
    ingest({
      state: 'ready',
      result: 'no_ball',
      result_reason: 'no_ball_weak_reading',
      result_reason_text: 'Radar reading too weak',
    });
    expect(store().noticeReason).toEqual({ code: 'no_ball_weak_reading', text: 'Radar reading too weak' });

    ingest({ state: 'measuring' });
    expect(store().noticeReason).toBeNull();
    ingest({ state: 'ready', result: 'failed' });
    expect(store()).toMatchObject({ notice: 'failed', noticeReason: null });
  });

  it('joins a wait part-way through', () => {
    useMeasuringStore.getState().ingest({ state: 'measuring', expected_s: 7.3, elapsed_s: 2.5 });

    expect(useMeasuringStore.getState().elapsedS).toBe(2.5);
  });

  it('gives every wait its own id so the bar restarts', () => {
    const { ingest } = useMeasuringStore.getState();
    ingest({ state: 'measuring', expected_s: 7.3 });
    const first = useMeasuringStore.getState().waitId;
    ingest({ state: 'ready', result: 'shot' });
    ingest({ state: 'measuring', expected_s: 7.3 });

    expect(useMeasuringStore.getState().waitId).toBe(first + 1);
  });

  it('goes ready without a notice after a measured shot', () => {
    useMeasuringStore.getState().ingest({ state: 'measuring', expected_s: 7.3 });
    useMeasuringStore.getState().ingest({ state: 'ready', result: 'shot' });

    expect(useMeasuringStore.getState().state).toBe('ready');
    expect(useMeasuringStore.getState().notice).toBeNull();
  });

  it.each(['no_ball', 'failed'] as const)('says %s until the next swing', (result) => {
    ingest({ state: 'measuring', expected_s: 7.3 });
    ingest({ state: 'ready', result });
    vi.advanceTimersByTime(60_000);
    ingest({ state: 'ready' });

    expect(store().notice).toBe(result);
    expect(store().shotIsOld).toBe(true);
  });

  it('keeps the wait open through a Ready that comes before the result', () => {
    ingest({ state: 'ready' });
    ingest({ state: 'measuring', expected_s: 2.9 });
    ingest({ state: 'ready', pending: true });

    expect(store()).toMatchObject({ state: 'ready', notice: null, shotIsOld: true });

    ingest({ state: 'ready', result: 'no_ball' });
    expect(store().notice).toBe('no_ball');
  });

  it('says a result is still to come until it does, and keeps both radar notices through it', () => {
    ingest({ state: 'measuring', expected_s: 2.9 });
    ingest({ state: 'ready', pending: true, ti_radar: 'restarting', radar_notice: 'Net too short' });
    expect(store()).toMatchObject({ resultPending: true, tiRadar: 'restarting', radarNotice: 'Net too short' });

    ingest({ state: 'ready', pending: true, ti_radar: 'needs_reset', speed_radar_ready: false });
    expect(store()).toMatchObject({
      resultPending: true,
      tiRadar: 'needs_reset',
      speedRadarArming: true,
      notice: null,
    });

    ingest({ state: 'ready', result: 'shot' });
    expect(store()).toMatchObject({ resultPending: false, tiRadar: 'ok', radarNotice: null });

    ingest({ state: 'ready', pending: true });
    store().goOffline();
    expect(store().resultPending).toBe(false);
  });

  it('a pending Ready followed by the shot ends without a notice', () => {
    ingest({ state: 'ready' });
    ingest({ state: 'measuring', expected_s: 2.9 });
    ingest({ state: 'ready', pending: true });
    store().shotArrived();
    ingest({ state: 'ready', result: 'shot' });
    vi.advanceTimersByTime(SHOT_GRACE_MS);

    expect(store()).toMatchObject({ notice: null, shotIsOld: false });
  });

  it('tells a missed swing even with the last shot on screen', () => {
    ingest({ state: 'ready' });
    ingest({ state: 'measuring', expected_s: 2.9 });
    store().shotArrived();
    ingest({ state: 'ready', result: 'missed', reason: 'the TI radar was still reading the last swing' });

    expect(store().notice).toBe('missed');
    expect(store().shotIsOld).toBe(false);
  });

  it('dims the shot on screen when the swing after it was missed', () => {
    ingest({ state: 'ready' });
    ingest({ state: 'measuring', expected_s: 2.9 });
    ingest({ state: 'ready', pending: true });
    store().shotArrived();
    ingest({ state: 'ready', result: 'shot' });
    ingest({ state: 'ready', result: 'missed' });
    vi.advanceTimersByTime(SHOT_GRACE_MS);

    expect(store()).toMatchObject({ notice: 'missed', shotIsOld: true });
  });

  it('tells a failed read after a shot whose result was held back', () => {
    ingest({ state: 'ready' });
    ingest({ state: 'measuring' });
    ingest({ state: 'ready', pending: true });
    ingest({ state: 'measuring' });
    store().shotArrived(); // the first swing's, during the second one's readout
    ingest({ state: 'ready', pending: true });
    ingest({ state: 'ready', result: 'shot' });
    ingest({ state: 'ready', result: 'failed' });
    vi.advanceTimersByTime(SHOT_GRACE_MS);

    expect(store()).toMatchObject({ notice: 'failed', shotIsOld: true });
  });

  it('says the swing was not read when the recorder stops between Ready and its result', () => {
    ingest({ state: 'ready' });
    ingest({ state: 'measuring' });
    ingest({ state: 'ready', pending: true });
    ingest({ state: 'offline' });
    ingest({ state: 'ready' });

    expect(store()).toMatchObject({ notice: 'failed', shotIsOld: true });
  });

  it('says the speed radar is not ready until a Ready says it is', () => {
    ingest({ state: 'measuring', expected_s: 2.9 });
    ingest({ state: 'ready', pending: true, speed_radar_ready: false });
    expect(store().speedRadarArming).toBe(true);

    ingest({ state: 'ready', speed_radar_ready: true });
    expect(store().speedRadarArming).toBe(false);

    ingest({ state: 'ready', speed_radar_ready: false });
    ingest({ state: 'measuring', expected_s: 2.9 });
    expect(store().speedRadarArming).toBe(false);
  });

  it('drops the notice as soon as the next swing starts', () => {
    useMeasuringStore.getState().ingest({ state: 'ready', result: 'no_ball' });
    useMeasuringStore.getState().ingest({ state: 'measuring', expected_s: 7.3 });

    expect(useMeasuringStore.getState().notice).toBeNull();
    expect(useMeasuringStore.getState().state).toBe('measuring');
  });

  it('goes offline when the recorder stops or the socket drops', () => {
    useMeasuringStore.getState().ingest({ state: 'measuring', expected_s: 7.3 });

    useMeasuringStore.getState().ingest({ state: 'offline' });
    expect(useMeasuringStore.getState().state).toBe('offline');

    useMeasuringStore.getState().ingest({ state: 'ready', result: 'no_ball' });
    useMeasuringStore.getState().goOffline();
    expect(useMeasuringStore.getState().state).toBe('offline');
    expect(useMeasuringStore.getState().notice).toBeNull();
  });

  it('marks the shown shot old from Measuring until a new one arrives', () => {
    ingest({ state: 'ready' });
    expect(store().shotIsOld).toBe(false);
    ingest({ state: 'measuring' });
    expect(store().shotIsOld).toBe(true);

    store().shotArrived();
    ingest({ state: 'ready', result: 'shot' });
    vi.advanceTimersByTime(SHOT_GRACE_MS);

    expect(store()).toMatchObject({ shotIsOld: false, notice: null });
  });

  it('keeps a new shot new when the server repeats Measuring for another screen', () => {
    ingest({ state: 'ready' });
    ingest({ state: 'measuring', elapsed_s: 0 });
    store().shotArrived();
    ingest({ state: 'measuring', elapsed_s: 2 });

    expect(store().shotIsOld).toBe(false);
  });

  it('says a measured hit did not reach the screen, after a moment for a late one', () => {
    ingest({ state: 'ready' });
    ingest({ state: 'measuring' });
    ingest({ state: 'ready', result: 'shot' });
    vi.advanceTimersByTime(SHOT_GRACE_MS - 1);
    expect(store().notice).toBeNull();
    vi.advanceTimersByTime(1);

    expect(store()).toMatchObject({ notice: 'not_shown', shotIsOld: true });
    store().shotArrived();
    expect(store()).toMatchObject({ notice: null, shotIsOld: false });
  });

  it('raises no false alarm when the shot is a little late', () => {
    ingest({ state: 'ready' });
    ingest({ state: 'measuring' });
    ingest({ state: 'ready', result: 'shot' });
    vi.advanceTimersByTime(SHOT_GRACE_MS - 1);
    store().shotArrived();
    vi.advanceTimersByTime(SHOT_GRACE_MS);

    expect(store()).toMatchObject({ notice: null, shotIsOld: false });
  });

  it('raises no alarm on a page opened mid-wait, which cannot know', () => {
    ingest({ state: 'measuring', elapsed_s: 3 });
    ingest({ state: 'ready', result: 'shot' });
    vi.advanceTimersByTime(SHOT_GRACE_MS);

    expect(store()).toMatchObject({ notice: null, shotIsOld: false });
  });

  it('says nothing of a failure that came after the shot was shown', () => {
    ingest({ state: 'ready' });
    ingest({ state: 'measuring' });
    store().shotArrived();
    ingest({ state: 'ready', result: 'failed' });

    expect(store()).toMatchObject({ notice: null, shotIsOld: false });
  });

  it('finds a shot missed during a lost connection when the session is read again', () => {
    useShotStore.getState().setShots([shotAt('2026-12-20T10:00:00')]);
    ingest({ state: 'ready' });
    ingest({ state: 'measuring' });
    store().goOffline();
    ingest({ state: 'ready' });
    store().sessionRead();
    expect(store().shotIsOld).toBe(true);

    useShotStore.getState().setShots([shotAt('2026-12-20T10:00:00'), shotAt('2026-12-20T10:00:09')]);
    store().sessionRead();
    expect(store().shotIsOld).toBe(false);
  });

  it.each([
    ['at once', [{ state: 'ready' }]],
    ['after going quiet', [{ state: 'offline' }, { state: 'ready' }]],
    ['without its radar', [{ state: 'offline' }, { state: 'no_radar' }]],
  ] as const)('says the swing was not read when the recorder restarts mid-wait and is back %s', (_how, reports) => {
    ingest({ state: 'ready' });
    ingest({ state: 'measuring' });
    reports.forEach(ingest);
    expect(store()).toMatchObject({ notice: 'failed', shotIsOld: true });
    ingest({ state: 'ready' });
    expect(store().notice).toBe('failed');
  });

  it('says nothing of a restart when that shot was shown, or when only this screen lost the monitor', () => {
    ingest({ state: 'ready' });
    ingest({ state: 'measuring' });
    store().shotArrived();
    ingest({ state: 'offline' });
    ingest({ state: 'ready' });
    expect(store().notice).toBeNull();

    ingest({ state: 'measuring' });
    store().goOffline();
    ingest({ state: 'ready' });
    expect(store().notice).toBeNull();
  });

  it('remembers that a recorder reported once it goes quiet, and not before', () => {
    ingest({ state: 'offline' });
    expect(store().recorderSeen).toBe(false);
    ingest({ state: 'ready' });
    ingest({ state: 'offline' });
    expect(store()).toMatchObject({ recorderSeen: true, state: 'offline' });
  });
});
