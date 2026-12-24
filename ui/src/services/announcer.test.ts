import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useMeasuringStore } from '../stores/useMeasuringStore';
import { useSpeechStore } from '../stores/useSpeechStore';
import type { Shot } from '../types/shot';

const heard = vi.hoisted(() => [] as string[]);
vi.mock('../utils/speech', () => ({ speak: (words: string) => heard.push(words) }));
vi.mock('../utils/audioCue', () => ({ playReadyCue: () => heard.push('(tone)') }));
vi.mock('../components/panel/spokenShot', () => ({ spokenShot: (shot: Shot) => `shot ${shot.shot_number}` }));

import { announceShot, announceShotUpdate, DETAILS_WITHIN_MS } from './announcer';

const shot = (number: number) => ({ shot_number: number, timestamp: `t${number}` }) as Shot;
const recorder = useMeasuringStore.getState();

beforeEach(() => {
  vi.useFakeTimers();
  useMeasuringStore.setState(useMeasuringStore.getInitialState());
  useSpeechStore.setState({ speakShots: true });
  recorder.goOffline();
  heard.length = 0;
});

afterEach(() => vi.useRealTimers());

describe('the spoken result', () => {
  it('says nothing until it is switched on', () => {
    useSpeechStore.setState({ speakShots: false });
    announceShot(shot(1), false);
    recorder.ingest({ state: 'no_radar' });
    expect(heard).toEqual([]);
  });

  it('says a complete shot at once, and once', () => {
    announceShot(shot(1), false);
    announceShotUpdate(shot(1), false);
    expect(heard).toEqual(['shot 1']);
  });

  it('waits for the angles, but not for ever', () => {
    announceShot(shot(1), true);
    announceShotUpdate(shot(1), true);
    expect(heard).toEqual([]);
    announceShotUpdate(shot(1), false);
    announceShot(shot(2), true);
    vi.advanceTimersByTime(DETAILS_WITHIN_MS);
    expect(heard).toEqual(['shot 1', 'shot 2']);
  });

  it('says why no shot came, and sounds when the next swing can go', () => {
    recorder.ingest({ state: 'ready' });
    recorder.ingest({ state: 'measuring' });
    expect(heard).toEqual([]);
    recorder.ingest({ state: 'ready', result: 'no_ball' });
    expect(heard.sort()).toEqual(['(tone)', 'No ball seen']);
  });

  it('sounds the tone once everything can take a swing, not before the speed radar', () => {
    recorder.ingest({ state: 'ready' });
    recorder.ingest({ state: 'measuring' });
    recorder.ingest({ state: 'ready', pending: true, speed_radar_ready: false });
    expect(heard).toEqual(['Speed radar not ready']);
    recorder.ingest({ state: 'ready', speed_radar_ready: true });
    expect(heard).toEqual(['Speed radar not ready', '(tone)']);
  });

  it('sounds the tone at a pending Ready, and says a missed swing', () => {
    recorder.ingest({ state: 'ready' });
    recorder.ingest({ state: 'measuring' });
    recorder.ingest({ state: 'ready', pending: true });
    expect(heard).toEqual(['(tone)']);
    recorder.ingest({ state: 'ready', result: 'missed' });
    expect(heard).toEqual(['(tone)', 'Swing missed']);
  });

  it('says that the radar stopped answering, once', () => {
    recorder.ingest({ state: 'no_radar' });
    recorder.ingest({ state: 'no_radar' });
    expect(heard).toEqual(['Radar not answering']);
  });
});
