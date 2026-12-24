import type { MessageKey } from '../../i18n/en';
import type { AimVerdict, CameraAimReport, CameraAimState } from '../../services/cameraAim';

export type Translate = (key: MessageKey, params?: Record<string, string | number>) => string;

export type SquareTone = 'good' | 'warn' | 'bad' | 'muted';

export interface SquareLine {
  tone: SquareTone;
  text: string;
}

/** Degrees as Setup shows them: one decimal, no sign (the words say which way). */
export function formatDegrees(value: number): string {
  return Math.abs(value).toFixed(1);
}

const UNAVAILABLE_KEYS: Record<string, MessageKey> = {
  no_recorder: 'square.noRecorder',
  recorder_offline: 'square.recorderOffline',
  radar_not_answering: 'square.recorderOffline',
  camera_launch_off: 'square.cameraLaunchOff',
};

/** Verdicts that already say what is in the way, before any ball is looked for. */
const BEFORE_THE_BALL: AimVerdict[] = ['no_camera', 'level', 'hold_still', 'too_dark'];

/** The recorder's verdict; aiming through the ball without a ball is never anything but "no ball". */
function verdictOf(report: CameraAimReport): AimVerdict {
  const lostBall = report.ball_line ? !report.ball_line.ball_seen : report.verdict === 'behind_ball';
  return lostBall && !BEFORE_THE_BALL.includes(report.verdict) ? 'no_ball' : report.verdict;
}

/** Without a reading: why, in a few words. */
export function noReadingText(state: Exclude<CameraAimState, { kind: 'report' }>, t: Translate): string {
  if (state.kind === 'loading') return t('square.checking');
  return t(UNAVAILABLE_KEYS[state.reason] ?? 'square.unavailable');
}

/** The aim in a few words: lined up, what to do, or why it cannot be read. */
export function squareLine(state: CameraAimState, t: Translate): SquareLine {
  if (state.kind !== 'report') return { tone: 'muted', text: noReadingText(state, t) };
  const { report } = state;
  const turned =
    report.turn_deg !== null && report.turn_direction !== null
      ? {
          deg: formatDegrees(report.turn_deg),
          direction: t(report.turn_direction === 'right' ? 'square.right' : 'square.left'),
        }
      : null;
  switch (verdictOf(report)) {
    case 'square':
      return { tone: 'good', text: t('square.square') };
    case 'turned':
      return { tone: 'warn', text: t('square.turned', turned ?? { deg: '?', direction: '' }) };
    case 'off':
      return { tone: 'bad', text: t('square.turned', turned ?? { deg: '?', direction: '' }) };
    case 'moved':
      return { tone: 'bad', text: turned ? t('square.turned', turned) : t('square.moved') };
    case 'unset':
      return { tone: 'bad', text: t('square.unset') };
    case 'behind_ball':
      return { tone: 'good', text: t('square.behindBall') };
    case 'slide': {
      const line = report.ball_line;
      const slide = {
        inches: (line?.slide_in ?? 0).toFixed(1),
        direction: t(line?.slide_direction === 'left' ? 'square.left' : 'square.right'),
      };
      return { tone: line?.used ? 'warn' : 'bad', text: t('square.slide', slide) };
    }
    case 'level':
      return { tone: 'bad', text: t('square.levelIt') };
    case 'hold_still':
      return { tone: 'warn', text: t('square.holdStill') };
    case 'too_dark':
      return { tone: 'bad', text: t('square.tooDark') };
    case 'no_ball':
      return { tone: 'bad', text: t('square.noBall') };
    case 'hidden':
      return { tone: 'muted', text: t('square.hidden') };
    case 'unknown':
      return { tone: 'muted', text: t('square.unknown') };
    default:
      return { tone: 'muted', text: t('square.noCamera') };
  }
}

/** One short line under the aim's words: what to do next. Null when the words say it all. */
export function squareDetail(state: CameraAimState, t: Translate): string | null {
  if (state.kind === 'loading') return null;
  if (state.kind === 'unavailable') {
    return UNAVAILABLE_KEYS[state.reason] === 'square.recorderOffline' ? t('square.recorderOfflineDetail') : null;
  }
  const { report } = state;
  switch (verdictOf(report)) {
    case 'turned':
    case 'off':
      return t('square.turnedDetail');
    case 'moved':
      return t('square.movedDetail');
    case 'unset':
      return t('square.unsetDetail');
    case 'slide':
      return t(report.ball_line?.used ? 'square.slideDetail' : 'square.notBehindDetail');
    case 'level': {
      const level = levelReading(report, t);
      return level.raise ?? (level.tone === 'muted' ? level.text : null);
    }
    case 'hold_still':
      return t('square.holdStillDetail');
    case 'too_dark':
      return t('square.tooDarkDetail');
    case 'no_ball':
      return t('square.noBallDetail');
    case 'hidden':
      return t('square.hiddenDetail');
    case 'unknown':
      return t('square.unknownDetail');
    default:
      return null;
  }
}

/** Verdicts about the straight line set from shots: a new line is one way out of each. */
export function wantsNewLine(state: CameraAimState): boolean {
  return state.kind === 'report' && ['turned', 'off', 'moved', 'unset'].includes(verdictOf(state.report));
}

/** Within this the monitor is called level. */
export const LEVEL_GOOD_DEG = 2;
/** Beyond this the recorder will not aim (its LEVEL_MAX_DEG). */
export const LEVEL_MAX_DEG = 8;

export interface LevelReading {
  tone: SquareTone;
  text: string;
  /** Which edge or corner to raise; null when there is nothing to raise. */
  raise: string | null;
  /** Front to back, then side to side, in words. */
  parts: string[];
  /** Degrees for the drawing: + pitch = front up, + roll = left side down. Null without a reading. */
  tilt: { pitch: number; roll: number } | null;
}

/** Keyed by which end is low, front to back then side to side. */
const RAISE_KEYS: Record<string, MessageKey> = {
  front: 'square.raiseFront',
  back: 'square.raiseBack',
  left: 'square.raiseLeft',
  right: 'square.raiseRight',
  'front left': 'square.raiseFrontLeft',
  'front right': 'square.raiseFrontRight',
  'back left': 'square.raiseBackLeft',
  'back right': 'square.raiseBackRight',
};

/** The low edge on each axis, for each axis that is out of level. */
export function lowEdges({ pitch, roll }: { pitch: number; roll: number }): string[] {
  const edges: string[] = [];
  if (Math.abs(pitch) > LEVEL_GOOD_DEG) edges.push(pitch > 0 ? 'back' : 'front');
  if (Math.abs(roll) > LEVEL_GOOD_DEG) edges.push(roll > 0 ? 'left' : 'right');
  return edges;
}

/**
 * Where a bubble floats, seen from above with the ball in front: 0 is the
 * middle, 1 the rim, reached at the recorder's limit. It goes to the high side.
 */
export function bubbleOffset({ pitch, roll }: { pitch: number; roll: number }): { x: number; y: number } {
  const rim = Math.max(LEVEL_MAX_DEG, Math.hypot(pitch, roll));
  // Front up floats it to the ball (up the screen); left side down floats it right.
  return { x: roll / rim, y: -pitch / rim };
}

/** Level, as the change since the camera was calibrated (else as read now). */
export function levelReading(report: CameraAimReport, t: Translate): LevelReading {
  const { level, setup_check: check } = report;
  if (level === null || check?.level === 'unreadable') {
    const text = t(check?.level === 'unreadable' ? 'square.noTiltReading' : 'square.noTiltSensor');
    return { tone: 'muted', text, raise: null, parts: [], tilt: null };
  }
  const pitch = level.pitch_change_deg ?? level.pitch_deg;
  const roll = level.roll_change_deg ?? (level.calibrated ? null : level.roll_deg);
  const parts = [
    Math.abs(pitch) < 0.05
      ? t('square.pitchLevel')
      : t(pitch > 0 ? 'square.noseUp' : 'square.noseDown', { deg: formatDegrees(pitch) }),
  ];
  if (roll !== null) {
    parts.push(
      Math.abs(roll) < 0.05
        ? t('square.rollLevel')
        : t(roll > 0 ? 'square.leftDown' : 'square.rightDown', { deg: formatDegrees(roll) })
    );
  }
  const tilt = { pitch, roll: roll ?? 0 };
  const low = lowEdges(tilt);
  const raise = low.length > 0 ? t(RAISE_KEYS[low.join(' ')]) : null;
  const most = Math.max(Math.abs(tilt.pitch), Math.abs(tilt.roll));
  // The recorder knows what it refuses; an older one leaves it to the limit.
  const refused = check ? check.level === 'tilted' : most > LEVEL_MAX_DEG;
  if (refused) return { tone: 'bad', text: t('square.levelIt'), raise, parts, tilt };
  if (raise) return { tone: 'warn', text: t('square.levelNearly'), raise, parts, tilt };
  return { tone: 'good', text: t('square.levelGood'), raise, parts, tilt };
}

/** Why the camera's straight line was not set by the last tap on Set. */
export function cameraSetFailure(
  camera: { ok: boolean; reason?: string; needed?: number } | undefined,
  t: Translate
): string | null {
  if (!camera || camera.ok) return null;
  const needed = camera.needed ?? 0;
  switch (camera.reason) {
    case 'too_few_swings':
      return t('square.setTooFew', { count: needed });
    case 'moved_since_swings':
      return t('square.setMovedSince', { count: needed });
    case 'moving':
      return t('square.setMoving');
    case 'busy':
      return t('square.setBusy');
    case 'no_camera':
      return t('square.setNoCamera');
    case 'recorder_offline':
      return t('square.setRecorderOffline');
    default:
      return t('square.setFailed');
  }
}

/**
 * The camera's aim as the play screen should know it: Setup's live state
 * (it changes at once when Set is pressed) else the last shot's.
 */
export function currentAimStatus(
  setupAim: string | null | undefined,
  lastShotAim: string | null | undefined
): string | null {
  return setupAim ?? lastShotAim ?? null;
}
