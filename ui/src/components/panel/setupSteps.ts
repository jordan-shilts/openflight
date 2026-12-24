import type { CameraAimState } from '../../services/cameraAim';
import type { RigDistanceSource, RigSetupSnapshot } from '../../stores/useRigSetupStore';
import type { MessageKey } from '../../i18n/en';
import { netTooClose, type Room } from './roomLayout';
import { formatDegrees, levelReading, noReadingText, squareLine, wantsNewLine, type Translate } from './squareLevel';

export const SETUP_STEPS = ['place', 'level', 'aim', 'distances', 'straight'] as const;
export type SetupStepId = (typeof SETUP_STEPS)[number];

export const STEP_NAMES: Record<SetupStepId, MessageKey> = {
  place: 'setup.place',
  level: 'setup.levelStep',
  aim: 'setup.aimStep',
  distances: 'setup.distances',
  straight: 'setup.straightLine',
};

/**
 * done: good as it is. needs: the player has to do something. waiting: it
 * settles by itself, on the next reading or swing. off: nothing here measures
 * it, or it is not needed. Only "done" is ever ticked or green.
 */
export type StepStatus = 'done' | 'needs' | 'waiting' | 'off';

export interface SetupStep {
  id: SetupStepId;
  status: StepStatus;
  /** Its value, or what is in the way, in a few words. */
  value: string;
}

export const DISTANCE_SOURCE_KEYS: Record<RigDistanceSource, MessageKey> = {
  camera: 'setup.sourceCamera',
  manual: 'setup.sourceManual',
  none: 'setup.sourceNone',
};

/** Reasons that are a choice or a missing part, not something to fix in Setup. */
const NOT_MEASURED = ['no_recorder', 'camera_launch_off'];

function withoutReading(state: Exclude<CameraAimState, { kind: 'report' }>, t: Translate) {
  const status: StepStatus =
    state.kind === 'loading' ? 'waiting' : NOT_MEASURED.includes(state.reason) ? 'off' : 'needs';
  return { status, value: noReadingText(state, t) };
}

function levelStep(aim: CameraAimState, t: Translate): Omit<SetupStep, 'id'> {
  if (aim.kind !== 'report') return withoutReading(aim, t);
  const { tone, text, tilt } = levelReading(aim.report, t);
  if (tilt === null) return { status: aim.report.setup_check?.level === 'unreadable' ? 'needs' : 'off', value: text };
  // Almost level still measures: only what the recorder refuses is a job.
  if (tone === 'bad') return { status: 'needs', value: text };
  const most = Math.max(Math.abs(tilt.pitch), Math.abs(tilt.roll));
  return { status: 'done', value: `${formatDegrees(most)}°` };
}

function aimStep(aim: CameraAimState, t: Translate): Omit<SetupStep, 'id'> {
  if (aim.kind !== 'report') return withoutReading(aim, t);
  const { tone, text } = squareLine(aim, t);
  if (tone === 'good') {
    // The tile has a tick of its own.
    return { status: 'done', value: text.replace(' ✓', '') };
  }
  return { status: aim.report.verdict === 'unknown' && tone === 'muted' ? 'waiting' : 'needs', value: text };
}

/** On the course with Auto: the camera can measure the ball distance and has yet to. */
export function waitingForSwing(snapshot: RigSetupSnapshot): boolean {
  return (
    snapshot.active === 'course' &&
    snapshot.setups.course.auto_distance &&
    snapshot.camera_ready &&
    snapshot.effective.distance_source !== 'camera'
  );
}

/** Where everything stands in the place being played. */
export function roomOf(snapshot: RigSetupSnapshot): Room {
  const setup = snapshot.setups[snapshot.active];
  return {
    ball: snapshot.effective.ball_distance_m,
    net: setup.net_enabled ? setup.net_distance_m : null,
    height: snapshot.radar_height_m,
  };
}

function distancesStep(
  snapshot: RigSetupSnapshot,
  format: (metres: number) => string,
  t: Translate
): Omit<SetupStep, 'id'> {
  const distance = snapshot.effective.ball_distance_m;
  if (waitingForSwing(snapshot)) {
    return { status: 'waiting', value: distance === null ? t('setup.sourceWaiting') : format(distance) };
  }
  if (distance === null) return { status: 'needs', value: t('setup.sourceNone') };
  if (netTooClose(roomOf(snapshot))) return { status: 'needs', value: t('setup.checkNet') };
  return { status: 'done', value: format(distance) };
}

export interface StraightProgress {
  set: boolean;
  /** Set can be pressed. */
  ready: boolean;
  /** Full swings for the camera, or any shots for the radar alone. */
  counts: 'swings' | 'shots';
  needed: number;
  total: number;
}

/**
 * Set takes the radar's zero from its last shots and the camera's line from its
 * last full swings: either one ready is enough to press it.
 */
export function straightProgress(snapshot: RigSetupSnapshot, aim: CameraAimState): StraightProgress {
  const { set, shots, shots_needed: shotsNeeded } = snapshot.straight_line;
  const swings = aim.kind === 'report' ? aim.report.swings : null;
  const ready = shotsNeeded === 0 || swings?.needed === 0;
  const [counts, done, needed] = swings
    ? (['swings', swings.count, swings.needed] as const)
    : (['shots', shots, shotsNeeded] as const);
  // Past what is needed the count goes on: the row of dots stays as long as it was.
  const total = needed > 0 ? done + needed : 3;
  return { set, ready, counts, needed: ready ? 0 : needed, total };
}

/** The straight line the player set still holds: the camera has not seen the monitor turn away from it. */
export function straightHolds(snapshot: RigSetupSnapshot, aim: CameraAimState): boolean {
  if (!snapshot.straight_line.set) return false;
  return !(wantsNewLine(aim) && aim.kind === 'report' && ['moved', 'unset'].includes(aim.report.verdict));
}

export function straightText(snapshot: RigSetupSnapshot, aim: CameraAimState, t: Translate): string {
  if (straightHolds(snapshot, aim)) return t('setup.straightSet');
  const { ready, needed } = straightProgress(snapshot, aim);
  return ready ? t('setup.straightReady') : t('setup.straightNeed', { count: needed });
}

/** While the ball gives the line, the one from shots is only a spare. */
export function straightIsOptional(aim: CameraAimState): boolean {
  return aim.kind === 'report' && Boolean(aim.report.ball_line);
}

/** Pressing Set is what is left to do: the page's one yellow button. */
export function setIsNext(snapshot: RigSetupSnapshot, aim: CameraAimState): boolean {
  return straightProgress(snapshot, aim).ready && !straightHolds(snapshot, aim) && !straightIsOptional(aim);
}

function straightStep(snapshot: RigSetupSnapshot, aim: CameraAimState, t: Translate): Omit<SetupStep, 'id'> {
  if (straightHolds(snapshot, aim)) return { status: 'done', value: straightText(snapshot, aim, t) };
  if (straightIsOptional(aim)) return { status: 'off', value: t('setup.straightOptional') };
  return { status: 'needs', value: straightText(snapshot, aim, t) };
}

/** Every step, in order, with where it stands now. */
export function setupSteps(
  snapshot: RigSetupSnapshot,
  aim: CameraAimState,
  format: (metres: number) => string,
  t: Translate
): SetupStep[] {
  return [
    { id: 'place', status: 'done', value: t(snapshot.active === 'course' ? 'setup.course' : 'setup.simulator') },
    { id: 'level', ...levelStep(aim, t) },
    { id: 'aim', ...aimStep(aim, t) },
    { id: 'distances', ...distancesStep(snapshot, format, t) },
    { id: 'straight', ...straightStep(snapshot, aim, t) },
  ];
}

/** Where Setup opens: the first step that needs the player, else the overview (null). */
export function firstStepNeeding(steps: SetupStep[]): SetupStepId | null {
  return steps.find((step) => step.status === 'needs')?.id ?? null;
}

/** The overview's headline. "All set" only with nothing left to do or to wait for. */
export function overviewKey(steps: SetupStep[], aim: CameraAimState): MessageKey {
  if (firstStepNeeding(steps) !== null) return 'setup.toDo';
  if (aim.kind === 'loading') return 'square.checking';
  return steps.some((step) => step.status === 'waiting') ? 'setup.readyToHit' : 'setup.allSet';
}
