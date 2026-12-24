import { useSyncExternalStore, type ReactNode } from 'react';
import { LOCALES, type LocaleId } from '../../i18n';
import { useI18n } from '../../i18n/useI18n';
import { useUnitPreference } from '../../state/useUnitPreference';
import { useLocaleStore } from '../../stores/useLocaleStore';
import { useSpeechStore } from '../../stores/useSpeechStore';
import { useSystemStore } from '../../stores/useSystemStore';
import { useThemeStore } from '../../stores/useThemeStore';
import type { SimStatus } from '../../types/socket';
import { playReadyCue } from '../../utils/audioCue';
import { simTargetLabel } from '../../utils/simTarget';
import { hasVoice, onVoicesChange, speak } from '../../utils/speech';
import { useOwner } from '../../stores/useAccessStore';
import { usePhone } from '../../utils/phone';
import { InfoButton } from './InfoButton';
import { PhoneHeader } from '../phone/PhoneHeader';
import { simLink, type LinkTone } from './simLink';
import { SegmentedControl } from '../ui/SegmentedControl';
import './SettingsPanel.css';

interface SettingsPanelProps {
  /** Every shot kept, whoever hit it. */
  shotCount: number;
  onShutdown?: () => void;
  onOpenPhoneLink?: () => void;
  /** On the shots website: when the shots came and a way out, instead of what belongs to the monitor. */
  site?: { updated: string; onSignOut: () => void };
  /** Omit to read the store; pass it in tests, where SSR keeps the first state. */
  simStatuses?: Record<string, SimStatus>;
}

const NODE_ART = {
  game: 'M5 6h30v20H5zM1 31h38',
  monitor: 'M4 5h32v26H4zM10 18a4 4 0 1 0 8 0 4 4 0 0 0-8 0M23 14h8M23 21h8',
  saved: 'M10 30a7 7 0 0 1-1-14 9.5 9.5 0 0 1 18-3 7.5 7.5 0 0 1 4 17z',
} as const;

function LinkNode({
  art,
  title,
  detail,
  tone,
}: {
  art: keyof typeof NODE_ART;
  title: string;
  detail?: string;
  tone?: LinkTone;
}) {
  return (
    <div className="settings-link">
      <svg viewBox="0 0 40 34" aria-hidden="true">
        <path d={NODE_ART[art]} />
      </svg>
      <strong>{title}</strong>
      {detail ? (
        <span className={tone ? `settings-link__state settings-link__state--${tone}` : undefined}>{detail}</span>
      ) : null}
    </div>
  );
}

/** What this monitor is joined to, drawn from the top: the games, the monitor, the saved shots. */
function Connections({ simStatuses, shotCount }: { simStatuses: Record<string, SimStatus>; shotCount: number }) {
  const { t } = useI18n();
  const sims = Object.values(simStatuses);
  return (
    <div className="settings-links">
      <div className="settings-links__row">
        {sims.length === 0 ? (
          <LinkNode art="game" title={t('settings.noGame')} />
        ) : (
          sims.map((sim) => {
            const { tone, words } = simLink(sim);
            const game = sim.peer || simTargetLabel(sim.target);
            return (
              <LinkNode
                key={sim.target}
                art="game"
                title={sim.place ? t('settings.gameOn', { game, place: sim.place }) : game}
                detail={t(words)}
                tone={tone}
              />
            );
          })
        )}
      </div>
      <span className="settings-links__line" aria-hidden="true" />
      <LinkNode art="monitor" title={t('settings.monitor')} />
      <span className="settings-links__line" aria-hidden="true" />
      <LinkNode art="saved" title={t('settings.shotsSaved')} detail={String(shotCount)} tone="ok" />
    </div>
  );
}

function SettingRow({ title, info, children }: { title: string; info?: string; children: ReactNode }) {
  return (
    <div className="setting-row">
      <span className="setting-row__title">
        {title}
        {info ? <InfoButton title={title}>{info}</InfoButton> : null}
      </span>
      {children}
    </div>
  );
}

/** Units, looks, language, sound and shutting down, beside what the monitor is connected to. */
export function SettingsPanel({
  shotCount,
  onShutdown,
  onOpenPhoneLink,
  site,
  simStatuses: simsProp,
}: SettingsPanelProps) {
  const { t } = useI18n();
  const phone = usePhone();
  const owner = useOwner();
  const storeSims = useSystemStore((state) => state.simStatuses);
  const { unitSystem, setUnitSystem } = useUnitPreference();
  const { theme, setTheme } = useThemeStore();
  const { locale, setLocale } = useLocaleStore();
  const { speakShots, setSpeakShots } = useSpeechStore();
  const canSpeak = useSyncExternalStore(onVoicesChange, hasVoice, () => true);

  /** On a phone this tap is also what allows the sound. A screen without a voice still has the tone. */
  const testSound = () => {
    speak(t('speech.test'));
    playReadyCue();
  };
  const changeSpeech = (choice: 'off' | 'on') => {
    setSpeakShots(choice === 'on');
    if (choice === 'on') testSound();
  };

  return (
    <div className="panel">
      <PhoneHeader title={t('nav.settings')} />
      <div className="picture-page">
        <section
          className="picture-page__picture picture-page__picture--drawing"
          aria-label={site ? undefined : t('settings.connections')}
        >
          {phone ? null : <h1 className="picture-page__title">{t('nav.settings')}</h1>}
          {site ? (
            <div className="site-about">
              <LinkNode art="saved" title={t('settings.shotsSaved')} detail={String(shotCount)} tone="ok" />
              <p className="page__note">{site.updated}</p>
            </div>
          ) : (
            <Connections simStatuses={simsProp ?? storeSims} shotCount={shotCount} />
          )}
        </section>
        <section className="picture-page__side picture-page__side--rows">
          <SettingRow title={t('menu.units')}>
            <SegmentedControl
              ariaLabel={t('menu.displayUnits')}
              value={unitSystem}
              options={[
                { id: 'imperial', label: t('settings.yards') },
                { id: 'metric', label: t('settings.meters') },
              ]}
              onChange={setUnitSystem}
            />
          </SettingRow>
          <SettingRow title={t('menu.theme')}>
            <SegmentedControl
              ariaLabel={t('menu.theme')}
              value={theme}
              options={[
                { id: 'dark', label: t('menu.themeDark') },
                { id: 'light', label: t('menu.themeLight') },
              ]}
              onChange={setTheme}
            />
          </SettingRow>
          <SettingRow title={t('menu.language')}>
            <select
              className="page__button setting-row__select"
              aria-label={t('menu.language')}
              value={locale}
              onChange={(event) => setLocale(event.target.value as LocaleId)}
            >
              {LOCALES.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.nativeName}
                </option>
              ))}
            </select>
          </SettingRow>
          {site ? (
            <button type="button" className="page__button page__button--danger" onClick={site.onSignOut}>
              {t('site.signOut')}
            </button>
          ) : (
            <>
              <SettingRow title={t('speech.title')} info={t(canSpeak ? 'speech.note' : 'speech.noVoice')}>
                <div className="setting-row__sound">
                  {canSpeak ? (
                    <SegmentedControl
                      ariaLabel={t('speech.title')}
                      value={speakShots ? 'on' : 'off'}
                      options={[
                        { id: 'off', label: t('speech.off') },
                        { id: 'on', label: t('speech.on') },
                      ]}
                      onChange={changeSpeech}
                    />
                  ) : (
                    <span className="setting-row__off">{t('speech.voiceMissing')}</span>
                  )}
                  <button type="button" className="page__button" onClick={testSound}>
                    {t('speech.testButton')}
                  </button>
                </div>
              </SettingRow>
              <div className="switch-row">
                <button type="button" className="page__button phone-link-button" onClick={onOpenPhoneLink}>
                  {t('menu.openOnPhone')}
                </button>
                {owner ? (
                  <button type="button" className="page__button page__button--danger" onClick={onShutdown}>
                    {t('menu.shutdown')}
                  </button>
                ) : null}
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
