import { spokenShot } from '../components/panel/spokenShot';
import { t } from '../i18n';
import { useMeasuringStore } from '../stores/useMeasuringStore';
import { useSpeechStore } from '../stores/useSpeechStore';
import { useUnitPreferenceStore } from '../stores/useUnitPreferenceStore';
import type { Shot } from '../types/shot';
import { playReadyCue } from '../utils/audioCue';
import { speak } from '../utils/speech';

const NOTICES = {
  no_ball: 'measuring.noBall',
  failed: 'measuring.failed',
  missed: 'measuring.missed',
  not_shown: 'measuring.notShown',
} as const;

/** Long enough for the angles that follow a shot; after that it is said as it stands. */
export const DETAILS_WITHIN_MS = 6000;

/** The shot whose angles are still on their way. */
let waiting: { timestamp: string; timer: ReturnType<typeof setTimeout> } | null = null;

const isOn = () => useSpeechStore.getState().speakShots;

function say(shot: Shot): void {
  if (waiting) clearTimeout(waiting.timer);
  waiting = null;
  speak(spokenShot(shot, useUnitPreferenceStore.getState().unitSystem));
}

/** Says a new shot once, with its angles when `detailsFollow`. */
export function announceShot(shot: Shot, detailsFollow: boolean): void {
  if (!isOn()) return;
  if (!detailsFollow) {
    say(shot);
    return;
  }
  if (waiting) clearTimeout(waiting.timer);
  waiting = { timestamp: shot.timestamp, timer: setTimeout(() => say(shot), DETAILS_WITHIN_MS) };
}

export function announceShotUpdate(shot: Shot, detailsFollow: boolean): void {
  if (isOn() && !detailsFollow && waiting?.timestamp === shot.timestamp) {
    say(shot);
  }
}

// What the state row tells the eye, for a golfer who is looking at the ball.
useMeasuringStore.subscribe((now, before) => {
  if (!isOn()) return;
  if (now.state === 'no_radar' && before.state !== 'no_radar') {
    speak(t('measuring.noRadar'));
    return;
  }
  if (now.notice && now.notice !== before.notice) {
    speak(t(NOTICES[now.notice]));
  }
  // The go tone means everything can take a swing: not while the speed radar re-arms.
  const canGo = now.state === 'ready' && !now.speedRadarArming;
  const couldGo = before.state === 'ready' && !before.speedRadarArming;
  const arming = now.state === 'ready' && now.speedRadarArming;
  const wasArming = before.state === 'ready' && before.speedRadarArming;
  if (arming && !wasArming) {
    speak(t('measuring.speedRadarNotReady'));
  }
  if (canGo && !couldGo && (before.state === 'measuring' || wasArming)) {
    playReadyCue();
  }
});
