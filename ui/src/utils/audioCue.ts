let audioContext: AudioContext | null = null;

declare global {
  interface Window {
    webkitAudioContext?: typeof AudioContext;
  }
}

function getAudioContext(): AudioContext | null {
  if (typeof window === 'undefined') return null;

  const AudioContextClass = window.AudioContext || window.webkitAudioContext;
  if (!AudioContextClass) return null;

  if (!audioContext) {
    audioContext = new AudioContextClass();
  }
  return audioContext;
}

export function unlockAudioCue() {
  const context = getAudioContext();
  if (context?.state === 'suspended') {
    void context.resume();
  }
}

/** Two short notes, one after the other. */
function playNotes([first, second]: [number, number], loudness: number) {
  const context = getAudioContext();
  if (!context) return;

  if (context.state === 'suspended') {
    void context.resume();
  }

  const oscillator = context.createOscillator();
  const gain = context.createGain();
  const now = context.currentTime;

  oscillator.type = 'sine';
  oscillator.frequency.setValueAtTime(first, now);
  oscillator.frequency.setValueAtTime(second, now + 0.07);

  gain.gain.setValueAtTime(0.0001, now);
  gain.gain.exponentialRampToValueAtTime(loudness, now + 0.015);
  gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.18);

  oscillator.connect(gain);
  gain.connect(context.destination);
  oscillator.start(now);
  oscillator.stop(now + 0.2);
}

export const playSwingCapturedCue = () => playNotes([880, 1175], 0.85);

/** Lower and softer than the shot's own cue: it sounds under the spoken result. */
export const playReadyCue = () => playNotes([523, 659], 0.4);
