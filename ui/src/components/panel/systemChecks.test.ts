import { describe, expect, it } from 'vitest';
import type { SimStatus } from '../../types/socket';
import { simLink } from './simLink';
import { lineWords, systemChecks, type CheckInputs } from './systemChecks';

const inputs = (overrides: Partial<CheckInputs> = {}): CheckInputs => ({
  connected: true,
  recorderSeen: true,
  recorder: 'ready',
  speedRadarOff: false,
  speedRadarArming: false,
  tiRadar: 'ok',
  aim: 'set',
  storage: null,
  sims: [],
  ...overrides,
});
const tones = (overrides: Partial<CheckInputs> = {}) =>
  Object.fromEntries(systemChecks(inputs(overrides)).map(({ name, tone }) => [name, tone]));
const sim = (overrides: Partial<SimStatus> = {}) =>
  ({ target: 'gspro', state: 'connected', ...overrides }) as SimStatus;

describe('system checks', () => {
  it('has everything working', () => {
    expect(new Set(Object.values(tones()))).toEqual(new Set(['ok']));
  });

  it('says only that the connection is lost, for nothing else is known then', () => {
    expect(systemChecks(inputs({ connected: false }))).toEqual([
      { name: 'checks.monitor', tone: 'fault', words: 'checks.lost' },
    ]);
  });

  it('tells a stopped recorder from one never heard, and claims nothing about its radars', () => {
    expect(tones({ recorder: 'offline' })).toMatchObject({ 'checks.recorder': 'fault' });
    expect(tones({ recorder: 'offline', recorderSeen: false })).toMatchObject({ 'checks.recorder': 'off' });
    expect(tones({ recorder: 'offline' })).not.toHaveProperty('checks.radar');
  });

  it('says what to do about each radar', () => {
    const words = (overrides: Partial<CheckInputs>) => systemChecks(inputs(overrides)).map((check) => check.words);
    expect(words({ recorder: 'no_radar' })).toContain('checks.pressReset');
    expect(words({ tiRadar: 'needs_reset' })).toContain('checks.pressReset');
    expect(tones({ tiRadar: 'needs_reset' })).toMatchObject({ 'checks.radar': 'fault' });
    expect(tones({ tiRadar: 'starting' })).toMatchObject({ 'checks.radar': 'waiting' });
    expect(tones({ tiRadar: 'restarting' })).toMatchObject({ 'checks.radar': 'waiting' });
    expect(words({ speedRadarOff: true })).toContain('checks.unplug');
    expect(tones({ speedRadarArming: true })).toMatchObject({ 'checks.speedRadar': 'waiting' });
  });

  it('mentions storage only when it runs low', () => {
    expect(tones()).not.toHaveProperty('checks.storage');
    const [low] = systemChecks(inputs({ storage: { low: true, free_gb: 1, swings_left: 40 } })).filter(
      ({ name }) => name === 'checks.storage'
    );
    expect(low).toMatchObject({ tone: 'fault', count: 40 });
  });

  it('lists each game', () => {
    expect(systemChecks(inputs({ sims: [sim()] })).at(-1)).toMatchObject({ title: 'GSPro', tone: 'ok' });
  });
});

describe('line in words', () => {
  it('has words for every answer', () => {
    expect([null, 'unset', 'moved', 'set', 'followed'].map(lineWords)).toEqual([
      'more.lineUnknown',
      'more.lineUnset',
      'more.lineMoved',
      'more.lineSet',
      'more.lineSet',
    ]);
  });
});

describe('game connection', () => {
  it('calls a game that is not running no fault', () => {
    expect(simLink(sim({ state: 'reconnecting', away: true }))).toEqual({ tone: 'off', words: 'settings.notRunning' });
    expect(simLink(sim({ state: 'reconnecting' })).tone).toBe('waiting');
    expect(simLink(sim()).tone).toBe('ok');
  });
});
