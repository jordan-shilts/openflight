import type { PracticeRecord } from '../../services/practiceRecords';
import type { Shot } from '../../types/shot';
import type { ProvingList } from './provingList';
import { provingShot, readRuns, startEvent, type ProvingEvent, type ProvingRun, type ProvingShot } from './provingRun';

/** Two real balls, then one practice swing. */
export const LIST: ProvingList = {
  version: 'v1',
  title: { en: 'Test run' },
  steps: [
    { id: 'drive', count: 2, expect: 'shot', do: { en: 'Hit a drive' }, check: { en: 'It has a direction' } },
    { id: 'swing', count: 1, expect: 'nothing', do: { en: 'Practice swing' }, check: { en: 'No shot shows' } },
  ],
};

/** Nothing to hit, one ball, one practice swing, nothing to hit. */
export const CHECK_LIST: ProvingList = {
  version: 'c1',
  title: { en: 'Test run' },
  steps: [
    { id: 'reload', count: 1, expect: 'check', do: { en: 'Reload the screen' }, check: { en: 'It is all there' } },
    { id: 'drive', count: 1, expect: 'shot', do: { en: 'Hit a drive' }, check: { en: 'It has a direction' } },
    { id: 'swing', count: 1, expect: 'nothing', do: { en: 'Practice swing' }, check: { en: 'No shot shows' } },
    { id: 'off', count: 1, expect: 'check', do: { en: 'Shut down' }, check: { en: 'The screen goes off' } },
  ],
};

export const makeShot = (number: number, changes: Partial<Shot> = {}) =>
  ({
    shot_number: number,
    timestamp: `t${number}`,
    profile_id: 'morgan',
    club: 'driver',
    ball_speed_mph: 140,
    ball_speed_source: 'ops243',
    launch_angle_vertical: 12,
    launch_angle_vertical_source: 'camera',
    launch_angle_horizontal: -2,
    launch_angle_horizontal_source: 'camera',
    angle_source: 'camera',
    estimated_carry_yards: 230,
    carry_spin_adjusted: 225,
    ...changes,
  }) as Shot;

export const shown = (number: number, changes: Partial<Shot> = {}): ProvingShot =>
  provingShot(makeShot(number, changes));

/** Keeps records the way the practice store does, and reads the run back from them. */
export function recorder(list: ProvingList = LIST, runId = 'run-1') {
  const records: PracticeRecord[] = [];
  const save = (event: ProvingEvent | null) => {
    if (event) {
      const data = JSON.parse(JSON.stringify(event)) as Record<string, unknown>;
      records.push({ id: `r${records.length}-${runId}`, profile_id: 'morgan', kind: 'proving_run', data });
    }
  };
  save(startEvent(list, runId, '2026-12-23T10:00:00Z'));
  const run = (): ProvingRun => readRuns(records).at(-1)!;
  return { records, save, run };
}
