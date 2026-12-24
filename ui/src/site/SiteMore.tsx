import { EmptyRange } from '../components/panel/EmptyRange';
import { MoreCard } from '../components/panel/MorePanel';
import type { PanelView } from '../components/panel/views';
import { PhoneHeader } from '../components/phone/PhoneHeader';
import { useI18n } from '../i18n/useI18n';

interface SiteMoreProps {
  playerName: string;
  playerCount: number;
  updated: string;
  onOpen: (view: PanelView) => void;
  onPickPlayer: () => void;
}

/** The monitor's More page without the monitor: whose shots, the last swing's club, and Settings. */
export function SiteMore({ playerName, playerCount, updated, onOpen, onPickPlayer }: SiteMoreProps) {
  const { t } = useI18n();
  return (
    <div className="panel more">
      <PhoneHeader title={t('nav.more')} />
      <EmptyRange />
      <div className="more__cards">
        {playerCount > 1 ? (
          <MoreCard icon="profiles" title={t('live.switchProfile')} detail={playerName} onClick={onPickPlayer} />
        ) : null}
        <MoreCard icon="club" title={t('nav.club')} detail={t('more.club')} onClick={() => onOpen('club')} />
        <MoreCard icon="settings" title={t('nav.settings')} detail={updated} onClick={() => onOpen('settings')} />
      </div>
    </div>
  );
}
