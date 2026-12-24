import { describe, expect, it } from 'vitest';
import { useShotHistoryStore } from '../stores/useShotHistoryStore';
import { fetchShotHistory, type HistoryRow } from './shotHistory';

const ROW = { club: '7-iron', carry_yards: 140 } as HistoryRow;
const answer = (body: unknown, status = 200) =>
  (async () => new Response(JSON.stringify(body), { status })) as typeof fetch;

describe('stored shots', () => {
  it('reads the shots the server keeps', async () => {
    expect(await fetchShotHistory(answer({ shots: [ROW], sessions: [] }))).toEqual([ROW]);
  });

  it('answers null, never an error, when the server cannot say', async () => {
    const offline = (async () => {
      throw new TypeError('Failed to fetch');
    }) as typeof fetch;
    expect(await fetchShotHistory(answer({}, 500))).toBeNull();
    expect(await fetchShotHistory(answer({ shots: 'none' }))).toBeNull();
    expect(await fetchShotHistory(offline)).toBeNull();
  });

  it('keeps the last good answer when a later one fails', async () => {
    const { load } = useShotHistoryStore.getState();
    await load(async () => [ROW]);
    expect(useShotHistoryStore.getState().status).toBe('ready');
    await load(async () => null);
    expect(useShotHistoryStore.getState()).toMatchObject({ rows: [ROW], status: 'failed' });
  });
});
