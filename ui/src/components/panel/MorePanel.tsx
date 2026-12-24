import { useRef } from 'react';
import { useDragScroll } from '../../hooks/useDragScroll';
import { useI18n } from '../../i18n/useI18n';
import { PanelHeader } from './PanelHeader';
import { MORE_VIEWS, type PanelView } from './views';
import './MorePanel.css';

interface MorePanelProps {
  profileName: string;
  shotCount: number;
  debugRecording: boolean;
  onOpen: (view: PanelView) => void;
  onOpenMenu: () => void;
}

/** Every screen that is not a tab, each with a line on what it is for. */
export function MorePanel({ profileName, shotCount, debugRecording, onOpen, onOpenMenu }: MorePanelProps) {
  const { t } = useI18n();
  const bodyRef = useRef<HTMLDivElement>(null);
  const dragScroll = useDragScroll(bodyRef);
  return (
    <div className="panel">
      <PanelHeader title={t('nav.more')} subtitle={profileName} />
      <div ref={bodyRef} className="panel__body page more" {...dragScroll}>
        {MORE_VIEWS.map((view) => (
          <button key={view} type="button" className="more__card" onClick={() => onOpen(view)}>
            <span className="page__title">
              {t(`nav.${view}`)}
              {view === 'shots' && shotCount > 0 ? <span className="nav__badge">{shotCount}</span> : null}
              {view === 'debug' && debugRecording ? <span className="nav__recording-dot" /> : null}
            </span>
            <span className="page__note">{t(`more.${view}`)}</span>
          </button>
        ))}
        <button type="button" className="more__card" onClick={onOpenMenu}>
          <span className="page__title">{t('more.menuTitle')}</span>
          <span className="page__note">{t('more.menu')}</span>
        </button>
      </div>
    </div>
  );
}
