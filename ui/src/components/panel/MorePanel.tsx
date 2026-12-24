import type { ReactNode } from 'react';
import { useI18n } from '../../i18n/useI18n';
import { EmptyRange } from './EmptyRange';
import { PanelIcon, type PanelIconName } from './icons';
import { MORE_VIEWS, TROUBLE_VIEWS, type PanelView } from './views';
import './MorePanel.css';

interface MorePanelProps {
  /** The screens for finding a problem, instead of the everyday ones. */
  troubleOpen?: boolean;
  shotCount: number;
  debugRecording: boolean;
  onOpen: (view: PanelView) => void;
  onOpenPhoneLink: () => void;
}

function MoreCard({
  icon,
  title,
  detail,
  mark,
  className = '',
  onClick,
}: {
  icon: PanelIconName;
  title: string;
  detail: string;
  mark?: ReactNode;
  className?: string;
  onClick: () => void;
}) {
  return (
    <button type="button" className={`more__card ${className}`.trim()} onClick={onClick}>
      <PanelIcon name={icon} />
      <span className="page__title">
        {title}
        {mark}
      </span>
      <span className="page__note">{detail}</span>
    </button>
  );
}

/** Every screen that is not a tab, each with a line on what it is for. */
export function MorePanel({ troubleOpen = false, shotCount, debugRecording, onOpen, onOpenPhoneLink }: MorePanelProps) {
  const { t } = useI18n();
  const recordingDot = debugRecording ? <span className="nav__recording-dot" /> : null;
  const card = (view: (typeof MORE_VIEWS | typeof TROUBLE_VIEWS)[number]) => (
    <MoreCard
      key={view}
      icon={view}
      title={t(`nav.${view}`)}
      detail={t(`more.${view}`)}
      mark={
        view === 'shots' && shotCount > 0 ? (
          <span className="nav__badge">{shotCount}</span>
        ) : view === 'debug' ? (
          recordingDot
        ) : null
      }
      onClick={() => onOpen(view)}
    />
  );
  return (
    <div className="panel more">
      <EmptyRange />
      {troubleOpen ? (
        <div className="more__cards more__cards--trouble">
          {TROUBLE_VIEWS.map(card)}
          <MoreCard
            icon="more"
            title={t('practice.back')}
            detail={t('more.backDetail')}
            onClick={() => onOpen('more')}
          />
        </div>
      ) : (
        <div className="more__cards">
          {MORE_VIEWS.map(card)}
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
            detail={t('more.trouble')}
            mark={recordingDot}
            onClick={() => onOpen('trouble')}
          />
        </div>
      )}
    </div>
  );
}
