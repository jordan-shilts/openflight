import { useSyncExternalStore } from 'react';
import { useI18n } from '../../i18n/useI18n';
import { useSpeechStore } from '../../stores/useSpeechStore';
import { playReadyCue } from '../../utils/audioCue';
import { hasVoice, onVoicesChange, speak } from '../../utils/speech';
import { SegmentedControl } from '../ui/SegmentedControl';

/** Turns the spoken result on for this screen only. A screen without a voice says where to turn it on instead. */
export function SpeechSwitch() {
  const { t } = useI18n();
  const { speakShots, setSpeakShots } = useSpeechStore();
  const canSpeak = useSyncExternalStore(onVoicesChange, hasVoice, () => true);
  /** On a phone this tap is also what allows the sound. A screen without a voice still has the tone. */
  const testSound = () => {
    speak(t('speech.test'));
    playReadyCue();
  };
  const change = (choice: 'off' | 'on') => {
    setSpeakShots(choice === 'on');
    if (choice === 'on') testSound();
  };
  return (
    <section className="menu-sheet__section menu-sheet__section--speech">
      <span className="menu-sheet__section-title">{t('speech.title')}</span>
      {canSpeak ? (
        <SegmentedControl
          ariaLabel={t('speech.title')}
          value={speakShots ? 'on' : 'off'}
          options={[
            { id: 'off', label: t('speech.off') },
            { id: 'on', label: t('speech.on') },
          ]}
          onChange={change}
        />
      ) : null}
      <button type="button" className="menu-sheet__sound" onClick={testSound}>
        {t('speech.testButton')}
      </button>
      <span className="page__note">{t(canSpeak ? 'speech.note' : 'speech.noVoice')}</span>
    </section>
  );
}
