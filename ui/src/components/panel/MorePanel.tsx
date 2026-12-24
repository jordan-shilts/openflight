import { useI18n, type MessageKey } from '../../i18n/useI18n';
import { useUnitPreference } from '../../state/useUnitPreference';
import { useMeasuringStore } from '../../stores/useMeasuringStore';
import { useSystemStore } from '../../stores/useSystemStore';
import { useThemeStore } from '../../stores/useThemeStore';
import { EmptyRange } from './EmptyRange';
import { PanelIcon, type PanelIconName } from './icons';
import { lineWords, systemChecks, type SystemCheck } from './systemChecks';
import { useAimStatus } from './useAimStatus';
import { MORE_VIEWS, TROUBLE_VIEWS, type PanelView } from './views';
import './MorePanel.css';

interface MorePanelProps {
  /** The screens for finding a problem, instead of the everyday ones. */
  troubleOpen?: boolean;
  shotCount: number;
  playerCount: number;
  debugRecording: boolean;
  onOpen: (view: PanelView) => void;
  onOpenPhoneLink: () => void;
  /** Omit to read the stores; pass it in tests, where SSR keeps the first state. */
  checks?: SystemCheck[];
}

export function MoreCard({
  icon,
  title,
  detail,
  fault = false,
  recording = false,
  className = '',
  onClick,
}: {
  icon: PanelIconName;
  title: string;
  /** What it holds or how it stands now, in a few words. */
  detail?: string;
  fault?: boolean;
  recording?: boolean;
  className?: string;
  onClick: () => void;
}) {
  return (
    <button type="button" className={`more__card ${className}`.trim()} onClick={onClick}>
      <PanelIcon name={icon} />
      <span className="page__title">
        {title}
        {recording ? <span className="nav__recording-dot" /> : null}
      </span>
      {detail ? <span className={fault ? 'page__note more__fault' : 'page__note'}>{detail}</span> : null}
    </button>
  );
}

function useSystemChecks(): SystemCheck[] {
  const measuring = useMeasuringStore();
  const connected = useSystemStore((state) => state.connected);
  const storage = useSystemStore((state) => state.storageStatus);
  const simStatuses = useSystemStore((state) => state.simStatuses);
  const aim = useAimStatus();
  return systemChecks({
    connected,
    recorderSeen: measuring.recorderSeen,
    recorder: measuring.state,
    speedRadarOff: measuring.speedRadarOff,
    speedRadarArming: measuring.speedRadarArming,
    aim,
    storage,
    sims: Object.values(simStatuses),
  });
}

/** Every screen that is not a tab, each with what it holds or how it stands now. */
export function MorePanel({
  troubleOpen = false,
  shotCount,
  playerCount,
  debugRecording,
  onOpen,
  onOpenPhoneLink,
  checks: checksProp,
}: MorePanelProps) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const theme = useThemeStore((state) => state.theme);
  const aim = useAimStatus();
  const storeChecks = useSystemChecks();
  const checks = checksProp ?? storeChecks;
  const checkName = ({ name, title }: SystemCheck) => title ?? t(name);
  const problem = checks.find((check) => check.tone === 'fault');

  if (troubleOpen) {
    return (
      <div className="panel more">
        <EmptyRange />
        <div className="more__trouble">
          <section className="more__checks" aria-label={t('checks.title')}>
            <h2 className="page__title">{t('checks.title')}</h2>
            <dl>
              {checks.map((check) => (
                <div key={checkName(check)} className={`more__check more__check--${check.tone}`}>
                  <dt>{checkName(check)}</dt>
                  <dd>{t(check.words, { count: check.count ?? 0 })}</dd>
                </div>
              ))}
            </dl>
          </section>
          {TROUBLE_VIEWS.map((view) => (
            <MoreCard
              key={view}
              icon={view}
              title={t(`nav.${view}`)}
              recording={view === 'debug' && debugRecording}
              onClick={() => onOpen(view)}
            />
          ))}
          <MoreCard icon="more" title={t('practice.back')} onClick={() => onOpen('more')} />
        </div>
      </div>
    );
  }

  const line = lineWords(aim);
  const details: Record<(typeof MORE_VIEWS)[number], string> = {
    setup: t(line === 'more.lineUnknown' ? 'more.setup' : line),
    settings: `${t(unitSystem === 'metric' ? 'more.meters' : 'more.yards')} · ${t(
      theme === 'light' ? 'menu.themeLight' : 'menu.themeDark'
    )}`,
    profiles: t(playerCount === 1 ? 'more.player' : 'more.players', { count: playerCount }),
    shots: t(shotCount === 1 ? 'profiles.shot' : 'profiles.shots', { count: shotCount }),
    stats: t('more.stats'),
    club: t('more.club'),
  };
  const lineFaults: MessageKey[] = ['more.lineUnset', 'more.lineMoved'];
  return (
    <div className="panel more">
      <EmptyRange />
      <div className="more__cards">
        {MORE_VIEWS.map((view) => (
          <MoreCard
            key={view}
            icon={view}
            title={t(`nav.${view}`)}
            detail={details[view]}
            fault={view === 'setup' && lineFaults.includes(line)}
            onClick={() => onOpen(view)}
          />
        ))}
        <MoreCard
          icon="phone"
          title={t('more.phoneTitle')}
          detail={t('more.phone')}
          className="phone-link-button"
          onClick={onOpenPhoneLink}
        />
        <MoreCard
          icon="trouble"
          title={t('more.troubleTitle')}
          detail={
            problem
              ? `${checkName(problem)}: ${t(problem.words, { count: problem.count ?? 0 })}`
              : checks.every((check) => check.tone === 'ok')
                ? t('checks.allGood')
                : t('checks.noProblem')
          }
          fault={problem !== undefined}
          recording={debugRecording}
          onClick={() => onOpen('trouble')}
        />
      </div>
    </div>
  );
}
