import type { MessageKey } from '../../i18n';
import type { MeasuringState, TiRadarState } from '../../stores/useMeasuringStore';
import type { StorageStatus } from '../../types/storage';
import type { SimStatus } from '../../types/socket';
import { simDisplayNames } from '../../utils/simTarget';
import { simLink } from './simLink';

export type CheckTone = 'ok' | 'waiting' | 'fault' | 'off';

/** One part of the monitor and how it is doing, in a word or with what to do about it. */
export interface SystemCheck {
  name: MessageKey;
  tone: CheckTone;
  words: MessageKey;
  count?: number;
  /** Said instead of `name`: which game this is. */
  title?: string;
}

export interface CheckInputs {
  connected: boolean;
  recorderSeen: boolean;
  recorder: MeasuringState;
  speedRadarOff: boolean;
  speedRadarArming: boolean;
  tiRadar: TiRadarState;
  aim: string | null;
  storage: StorageStatus | null;
  sims: SimStatus[];
}

const ok = (name: MessageKey): SystemCheck => ({ name, tone: 'ok', words: 'checks.working' });

/** The straight line in a few words, for its More card too. */
export function lineWords(aim: string | null): MessageKey {
  if (aim === 'unset') return 'more.lineUnset';
  if (aim === 'moved') return 'more.lineMoved';
  return aim === 'set' || aim === 'followed' ? 'more.lineSet' : 'more.lineUnknown';
}

function lineCheck(aim: string | null): SystemCheck {
  const words = lineWords(aim);
  const tone = words === 'more.lineSet' ? 'ok' : words === 'more.lineUnknown' ? 'off' : 'fault';
  return { name: 'checks.aim', tone, words };
}

function speedRadarCheck({ speedRadarOff, speedRadarArming }: CheckInputs): SystemCheck {
  if (speedRadarOff) return { name: 'checks.speedRadar', tone: 'fault', words: 'checks.unplug' };
  if (speedRadarArming) return { name: 'checks.speedRadar', tone: 'waiting', words: 'checks.gettingReady' };
  return ok('checks.speedRadar');
}

/** The recorder runs on without the TI radar, so it says apart whether that one is up. */
function tiRadarCheck({ recorder, tiRadar }: CheckInputs): SystemCheck {
  if (recorder === 'no_radar' || tiRadar === 'needs_reset') {
    return { name: 'checks.radar', tone: 'fault', words: 'checks.pressReset' };
  }
  if (tiRadar !== 'ok') return { name: 'checks.radar', tone: 'waiting', words: 'checks.gettingReady' };
  return ok('checks.radar');
}

/** Everything a swing depends on, in the order it goes wrong: a part that cannot be asked is not called working. */
export function systemChecks(inputs: CheckInputs): SystemCheck[] {
  const { connected, recorder, recorderSeen, storage, sims } = inputs;
  if (!connected) return [{ name: 'checks.monitor', tone: 'fault', words: 'checks.lost' }];
  const games = simDisplayNames(sims);
  const running = recorder !== 'offline';
  return [
    ok('checks.monitor'),
    running
      ? ok('checks.recorder')
      : recorderSeen
        ? { name: 'checks.recorder', tone: 'fault', words: 'checks.stopped' }
        : { name: 'checks.recorder', tone: 'off', words: 'checks.notSeen' },
    ...(running ? [tiRadarCheck(inputs), speedRadarCheck(inputs)] : []),
    lineCheck(inputs.aim),
    ...(storage?.low
      ? [{ name: 'checks.storage', tone: 'fault', words: 'checks.swingsLeft', count: storage.swings_left } as const]
      : []),
    ...sims.map((sim, index): SystemCheck => ({ name: 'setup.simulator', title: games[index], ...simLink(sim) })),
  ];
}
