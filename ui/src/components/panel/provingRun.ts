import type { PracticeRecord } from '../../services/practiceRecords';
import type { Shot } from '../../types/shot';
import { getDisplayCarryYards } from '../../types/shot';
import type { LocalText, ProvingList, ProvingStep } from './provingList';

/** `missed`: hit, but nothing showed. `false_hit`: a shot showed for a practice swing. */
export type BallResult = 'right' | 'wrong' | 'missed' | 'false_hit' | 'skipped';

export const PROVING_REASONS = ['speed', 'direction', 'height', 'carry', 'club', 'late'] as const;
export type ProvingReason = (typeof PROVING_REASONS)[number];

/** What the monitor showed, in mph, degrees and yards, kept as evidence. */
export interface ProvingShot {
  shot_number: number | null;
  timestamp: string;
  club: string;
  ball_speed_mph: number;
  launch_angle_vertical: number | null;
  launch_angle_horizontal: number | null;
  carry_yards: number;
  /** Where each number came from, so an estimate stays an estimate. */
  sources: {
    ball_speed: string | null;
    angle: string | null;
    launch_vertical: string | null;
    launch_horizontal: string | null;
  };
  unsure: boolean;
}

interface RunEvent {
  run_id: string;
  list_version: string;
}

interface BallEvent extends RunEvent {
  step_id: string;
  /** Position in its step when it was saved. An undo can move a late shot to an earlier ball. */
  ball_index: number;
  /** The shot came after this ball was marked as showing nothing, and belongs to it. */
  late?: true;
}

/** The `data` of one saved record. A run is nothing but these, in order. */
export type ProvingEvent =
  // The steps are copied in, so an old run still reads right after the list changes.
  | (RunEvent & { event: 'start'; started_at: string; title: LocalText; steps: ProvingStep[] })
  | (BallEvent & { event: 'shot'; shot: ProvingShot })
  | (BallEvent & { event: 'mark'; result: Exclude<BallResult, 'skipped'>; shot?: ProvingShot; at?: string })
  | (BallEvent & { event: 'reason'; reason: ProvingReason | null; shot: ProvingShot })
  | (RunEvent & { event: 'skip'; step_id: string })
  | (RunEvent & { event: 'undo'; undoes: string });

export interface Ball {
  shot: ProvingShot | null;
  result: BallResult | null;
  reason: ProvingReason | null;
  /** When it was marked as showing nothing, in ms. */
  blankAt: number | null;
}

export interface RunStep {
  step: ProvingStep;
  /** One per ball asked for, plus any extra shot that came before the last was marked. */
  balls: Ball[];
}

export interface ProvingRun {
  id: string;
  listVersion: string;
  title: LocalText;
  startedAt: string;
  steps: RunStep[];
  /** The newest shot, while it waits for its mark. Older unmarked ones are marked on the page. */
  asking: Ball | null;
  /** What Undo takes back. */
  lastMark: { recordId: string; ball: Ball | null } | null;
  /** Shots already dealt with, undone ones too: two screens can report the same one. */
  seen: Set<string>;
}

export const emptyBall = (): Ball => ({ shot: null, result: null, reason: null, blankAt: null });

/** Not hit yet. */
export const isOpen = (ball: Ball) => ball.shot === null && ball.result === null;
/** Showed a shot that nobody has judged yet. */
export const isUnmarked = (ball: Ball) => ball.shot !== null && ball.result === null;

function apply(run: ProvingRun, event: ProvingEvent, recordId: string, undone: boolean): void {
  if (event.event === 'start' || event.event === 'undo') {
    return;
  }
  const step = run.steps.find((entry) => entry.step.id === event.step_id);
  if (!step) {
    return;
  }
  const open = step.balls.find(isOpen);

  if (event.event === 'skip') {
    if (!undone && open) {
      for (const ball of step.balls.filter(isOpen)) {
        ball.result = 'skipped';
      }
      run.lastMark = { recordId, ball: null };
    }
    return;
  }

  const { shot } = event;
  const known = shot && step.balls.find((ball) => ball.shot?.timestamp === shot.timestamp);
  if (event.event === 'reason') {
    if (known?.result === 'wrong') {
      known.reason = event.reason;
    }
    return;
  }
  if (shot && !known && run.seen.has(shot.timestamp)) {
    return;
  }
  if (shot) {
    run.seen.add(shot.timestamp);
  }
  if (undone) {
    // Not a false hit after all, but the next ball hit soon after the press.
    const next = event.late && shot ? ballInPlay(run) : null;
    if (next && isOpen(next.ball) && next.runStep.step.expect === 'shot') {
      next.ball.shot = shot ?? null;
      run.asking = next.ball;
    }
    return;
  }
  const named = event.late ? step.balls.at(event.ball_index) : undefined;
  let ball = known ?? (named?.shot === null ? named : open);
  if (!ball) {
    if (!shot) {
      return;
    }
    // Never lose a shot: one too many becomes an extra ball of its step.
    ball = emptyBall();
    step.balls.push(ball);
  }
  if (event.event === 'shot') {
    if (!known) {
      ball.shot = shot ?? null;
      // A late one had been marked as not shown.
      ball.result = null;
      ball.blankAt = null;
      run.asking = ball;
    }
    return;
  }
  ball.shot = shot ?? null;
  ball.result = event.result;
  ball.reason = null;
  ball.blankAt = event.at ? Date.parse(event.at) : null;
  run.lastMark = { recordId, ball };
  if (run.asking === ball) {
    run.asking = null;
  }
}

/** Every run in these records, oldest first. Undo works by replaying without the mark it takes back. */
export function readRuns(records: PracticeRecord[]): ProvingRun[] {
  const events = records
    .filter((record) => record.kind === 'proving_run')
    .map((record) => ({ id: record.id, event: record.data as unknown as ProvingEvent }));
  const undone = new Set(events.flatMap(({ event }) => (event.event === 'undo' ? [event.undoes] : [])));
  const runs = new Map<string, ProvingRun>();
  for (const { id, event } of events) {
    if (event.event === 'start') {
      runs.set(event.run_id, {
        id: event.run_id,
        listVersion: event.list_version,
        title: event.title,
        startedAt: event.started_at,
        steps: event.steps.map((step) => ({ step, balls: Array.from({ length: step.count }, emptyBall) })),
        asking: null,
        lastMark: null,
        seen: new Set(),
      });
      continue;
    }
    const run = runs.get(event.run_id);
    if (run) {
      apply(run, event, id, undone.has(id));
    }
  }
  return [...runs.values()];
}

/** The run to go on with or to show the result of: the newest, if it is of this list. */
export function currentRun(runs: ProvingRun[], list: ProvingList): ProvingRun | null {
  const newest = runs.at(-1);
  return newest?.listVersion === list.version ? newest : null;
}

export interface BallPlace {
  runStep: RunStep;
  ball: Ball;
  /** Position in its step, from 0. */
  index: number;
  /** Position in the whole run, from 1. */
  number: number;
}

export function ballPlaces(run: ProvingRun): BallPlace[] {
  return run.steps
    .flatMap((runStep) => runStep.balls.map((ball, index) => ({ runStep, ball, index })))
    .map((place, index) => ({ ...place, number: index + 1 }));
}

/** The ball being judged, else the next one to hit; null once every ball is hit. */
export function ballInPlay(run: ProvingRun): BallPlace | null {
  const places = ballPlaces(run);
  return places.find(({ ball }) => ball === run.asking) ?? places.find(({ ball }) => isOpen(ball)) ?? null;
}

export const unmarkedPlaces = (run: ProvingRun) => ballPlaces(run).filter(({ ball }) => isUnmarked(ball));

export const isFinished = (run: ProvingRun) => ballInPlay(run) === null && unmarkedPlaces(run).length === 0;

export interface Score {
  right: number;
  total: number;
  skipped: number;
  unmarked: number;
  /** Hit or skipped: anything but still to come. */
  done: number;
}

export function score(balls: Ball[]): Score {
  return {
    right: balls.filter((ball) => ball.result === 'right').length,
    total: balls.length,
    skipped: balls.filter((ball) => ball.result === 'skipped').length,
    unmarked: balls.filter(isUnmarked).length,
    done: balls.filter((ball) => !isOpen(ball)).length,
  };
}

export const runScore = (run: ProvingRun) => score(run.steps.flatMap(({ balls }) => balls));

/** Every ball the monitor got wrong. */
export const wentWrong = (run: ProvingRun) =>
  ballPlaces(run).filter(({ ball }) => ['wrong', 'missed', 'false_hit'].includes(ball.result ?? ''));

export function provingShot(shot: Shot): ProvingShot {
  return {
    shot_number: shot.shot_number ?? null,
    timestamp: shot.timestamp,
    club: shot.club,
    ball_speed_mph: shot.ball_speed_mph,
    launch_angle_vertical: shot.launch_angle_vertical,
    launch_angle_horizontal: shot.launch_angle_horizontal,
    carry_yards: getDisplayCarryYards(shot),
    sources: {
      ball_speed: shot.ball_speed_source ?? null,
      angle: shot.angle_source,
      launch_vertical: shot.launch_angle_vertical_source ?? null,
      launch_horizontal: shot.launch_angle_horizontal_source ?? null,
    },
    unsure: shot.ball_speed_source === 'unsure',
  };
}

export function startEvent(list: ProvingList, runId: string, startedAt: string): ProvingEvent {
  return {
    event: 'start',
    run_id: runId,
    list_version: list.version,
    started_at: startedAt,
    title: list.title,
    steps: list.steps,
  };
}

const ballEvent = (run: ProvingRun, place: BallPlace): BallEvent => ({
  run_id: run.id,
  list_version: run.listVersion,
  step_id: place.runStep.step.id,
  ball_index: place.index,
});

/** A shot reaches the screen some seconds after the swing, so it can come after "Nothing showed" was pressed. */
export const LATE_MS = 10_000;
/** A screen that was asleep hears of a shot later still, but nobody waits longer than this to press. */
const PRESSED_WITHIN_MS = 120_000;

/**
 * The ball already marked as showing nothing that this shot belongs to, if any.
 * Either the monitor had the shot before the press, and this screen heard of it
 * late, or the press was a practice swing's and came moments before the shot. A
 * real ball gets no such margin: by then the next one may have been hit.
 */
function blankPlace(run: ProvingRun, shot: ProvingShot, now: number): BallPlace | null {
  const shownAt = Date.parse(shot.timestamp);
  const blanks = ballPlaces(run).filter(
    ({ ball, runStep }) => runStep.step.expect !== 'check' && ball.shot === null && ball.blankAt !== null
  );
  const after = blanks.filter(({ ball }) => {
    const wait = ball.blankAt! - shownAt;
    return wait >= 0 && wait <= PRESSED_WITHIN_MS;
  });
  if (after.length > 0) {
    return after.reduce((first, place) => (place.ball.blankAt! < first.ball.blankAt! ? place : first));
  }
  const last = blanks.find(({ ball }) => ball === run.lastMark?.ball);
  return last?.runStep.step.expect === 'nothing' && now - last.ball.blankAt! <= LATE_MS ? last : null;
}

/**
 * What a new shot means for the run; null when it was already counted, no ball
 * is left or the step at hand has no shot in it. While a shot waits for its mark the next one belongs to the
 * same step: nobody has been asked for the next step yet.
 */
export function shotEvent(run: ProvingRun, shot: ProvingShot, now: number = Date.now()): ProvingEvent | null {
  if (run.seen.has(shot.timestamp)) {
    return null;
  }
  const blank = blankPlace(run, shot, now);
  if (blank) {
    const event = { ...ballEvent(run, blank), late: true as const, shot };
    return blank.runStep.step.expect === 'nothing'
      ? { ...event, event: 'mark', result: 'false_hit' }
      : { ...event, event: 'shot' };
  }
  const place = ballInPlay(run);
  if (!place || place.runStep.step.expect === 'check') {
    return null;
  }
  const { balls, step } = place.runStep;
  const open = balls.findIndex(isOpen);
  const event = { ...ballEvent(run, place), ball_index: open < 0 ? balls.length : open, shot };
  return step.expect === 'nothing' ? { ...event, event: 'mark', result: 'false_hit' } : { ...event, event: 'shot' };
}

/** `shot`: as it reads now, since a shot's numbers can still settle after it arrives. */
export function markEvent(
  run: ProvingRun,
  place: BallPlace,
  result: Exclude<BallResult, 'skipped'>,
  shot: ProvingShot | null = place.ball.shot
): ProvingEvent {
  return { ...ballEvent(run, place), event: 'mark', result, ...(shot ? { shot } : { at: new Date().toISOString() }) };
}

export function reasonEvent(run: ProvingRun, place: BallPlace, reason: ProvingReason): ProvingEvent | null {
  const { shot } = place.ball;
  // Tapping the chosen reason again takes it off.
  return (
    shot && { ...ballEvent(run, place), event: 'reason', shot, reason: place.ball.reason === reason ? null : reason }
  );
}

export function skipEvent(run: ProvingRun, stepId: string): ProvingEvent {
  return { event: 'skip', run_id: run.id, list_version: run.listVersion, step_id: stepId };
}

export function undoEvent(run: ProvingRun): ProvingEvent | null {
  return (
    run.lastMark && {
      event: 'undo',
      run_id: run.id,
      list_version: run.listVersion,
      undoes: run.lastMark.recordId,
    }
  );
}
