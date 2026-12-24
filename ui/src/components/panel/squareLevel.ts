import type { MessageKey } from '../../i18n/en';
import type { AimVerdict, CameraAimLevel, CameraAimReport, CameraAimState } from '../../services/cameraAim';

type Translate = (key: MessageKey, params?: Record<string, string | number>) => string;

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
  recorder_offline: 'square.recorderOffline',
  radar_not_answering: 'square.recorderOffline',
  camera_launch_off: 'square.cameraLaunchOff',
};

const SAYS_WHY_NO_BALL = new Set<AimVerdict>(['no_camera', 'level', 'hold_still', 'too_dark', 'no_ball']);

/**
 * The card's one big line: square, turned (and which way), or why sideways
 * is off. Null when the kiosk has no swing recorder at all (nothing to show).
 */
export function squareLine(state: CameraAimState, t: Translate): SquareLine | null {
  if (state.kind === 'loading') return { tone: 'muted', text: t('square.checking') };
  if (state.kind === 'unavailable') {
    if (state.reason === 'no_recorder') return null;
    return { tone: 'muted', text: t(UNAVAILABLE_KEYS[state.reason] ?? 'square.unavailable') };
  }
  const { report } = state;
  const turned =
    report.turn_deg !== null && report.turn_direction !== null
      ? {
          deg: formatDegrees(report.turn_deg),
          direction: t(report.turn_direction === 'right' ? 'square.right' : 'square.left'),
        }
      : null;
  // Behind the ball is what the ball line asks for: without a ball, nothing says so.
  // Why it cannot be seen (tilted, moving, dark) comes first when the recorder knows.
  if (report.ball_line && !report.ball_line.ball_seen && !SAYS_WHY_NO_BALL.has(report.verdict)) {
    return { tone: 'warn', text: t('square.noBall') };
  }
  switch (report.verdict) {
    case 'square':
      return { tone: 'good', text: t('square.square') };
    case 'turned':
      return { tone: 'warn', text: t('square.turned', turned ?? { deg: '?', direction: '' }) };
    case 'off':
      return { tone: 'bad', text: t('square.turned', turned ?? { deg: '?', direction: '' }) };
    case 'moved':
      return turned ? { tone: 'bad', text: t('square.movedBy', turned) } : { tone: 'bad', text: t('square.moved') };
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
      return line?.used
        ? { tone: 'warn', text: t('square.slide', slide) }
        : { tone: 'bad', text: t('square.notBehind', slide) };
    }
    case 'level':
      return { tone: 'bad', text: t('square.levelIt') };
    case 'hold_still':
      return { tone: 'warn', text: t('square.holdStill') };
    case 'too_dark':
      return { tone: 'bad', text: t('square.tooDark') };
    case 'no_ball':
      return { tone: 'bad', text: t('square.noBallSeen') };
    case 'hidden':
      return { tone: 'muted', text: t('square.hidden') };
    case 'unknown':
      return { tone: 'muted', text: t('square.unknown') };
    default:
      return { tone: 'muted', text: t('square.noCamera') };
  }
}

/** What to do with the lines on the live picture; null when there is nothing to do. */
export function pictureHint(report: CameraAimReport, tone: SquareTone, t: Translate): string | null {
  const { view } = report;
  if (!view?.guide || tone === 'good') return null;
  if (report.ball_line) return t(view.ball ? 'square.lineUpBall' : 'square.findBall');
  return view.line ? t('square.lineUpTurn') : null;
}

/** Level, as the change since the camera was calibrated (else as read now). */
export function levelLine(level: CameraAimLevel | null, t: Translate): string {
  if (level === null) return t('square.noTiltSensor');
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
  return t('square.level', { detail: parts.join(', ') });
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
