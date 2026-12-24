import { getHtmlLang } from '../i18n';

const synth = () => (typeof window === 'undefined' ? undefined : window.speechSynthesis);

/** Browsers load their voices late, so this is asked again on `onVoicesChange`. */
export function hasVoice(): boolean {
  return (synth()?.getVoices().length ?? 0) > 0;
}

export function onVoicesChange(changed: () => void): () => void {
  const target = synth();
  target?.addEventListener?.('voiceschanged', changed);
  return () => target?.removeEventListener?.('voiceschanged', changed);
}

/** Says it in the screen's language. Newer words replace older ones: the last shot is the one that matters. */
export function speak(words: string): void {
  const target = synth();
  if (!target) return;
  target.cancel();
  const utterance = new SpeechSynthesisUtterance(words);
  utterance.lang = getHtmlLang();
  target.speak(utterance);
}

/** Phones only talk after a touch. A silent word on the first one opens the way for the shots. */
export function unlockSpeech(): void {
  const target = synth();
  if (!target || target.speaking) return;
  const silence = new SpeechSynthesisUtterance(' ');
  silence.volume = 0;
  target.speak(silence);
}
