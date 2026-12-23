import { useEffect, useMemo, useRef } from 'react';
import type { HistoryRow } from '../../services/shotHistory';
import type { Shot } from '../../types/shot';
import { filterShotsByProfile } from '../../types/shot';
import { useDragScroll } from '../../hooks/useDragScroll';
import { useI18n } from '../../i18n/useI18n';
import { useUnitPreference } from '../../state/useUnitPreference';
import { useDrillStore, type Drill } from '../../stores/useDrillStore';
import { usePracticePageStore } from '../../stores/usePracticePageStore';
import { usePracticeStore } from '../../stores/usePracticeStore';
import { DrillBanner } from './DrillBanner';
import { PanelAction } from './PanelAction';
import { PanelHeader } from './PanelHeader';
import { PRACTICE_CARDS } from './practiceCards';
import { PROVING_DRILL } from './provingDrill';
import { fullSwingPool } from './shotPool';
import './PracticePanel.css';

interface PracticePanelProps {
  profileId: string;
  profileName: string;
  shots: Shot[];
  history: HistoryRow[];
  connected: boolean;
  /** The monitor was started for swing speed training, so there are no balls to count. */
  swingSpeedMode: boolean;
  onShowLive: () => void;
  onShowShot: () => void;
  onShowPractice: () => void;
  onSelectClub: (club: string) => void;
  /** Omit to read the stores; pass them in tests, where SSR keeps the first state. */
  page?: string | null;
  drill?: Drill | null;
}

/** The practice hub: one card for each kind of practice, and the page behind it. */
export function PracticePanel({
  profileId,
  profileName,
  shots,
  history,
  connected,
  swingSpeedMode,
  onShowLive,
  onShowShot,
  onShowPractice,
  onSelectClub,
  page: pageProp,
  drill: drillProp,
}: PracticePanelProps) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const storePage = usePracticePageStore((state) => state.page);
  const openPage = usePracticePageStore((state) => state.open);
  const storeDrill = useDrillStore((state) => state.drill);
  const { records, unsaved, refused, loadFailed, load, profileId: loadedProfileId } = usePracticeStore();
  const drill = drillProp !== undefined ? drillProp : storeDrill;
  const page = pageProp !== undefined ? pageProp : storePage;
  const card = PRACTICE_CARDS.find((entry) => entry.id === page);
  const bodyRef = useRef<HTMLDivElement>(null);
  const dragScroll = useDragScroll(bodyRef);

  useEffect(() => {
    if (connected && profileId) void load(profileId);
  }, [connected, profileId, load]);

  const pool = useMemo(
    () =>
      fullSwingPool({ id: profileId, name: profileName }, filterShotsByProfile(shots, profileId), history, records)
        .pool,
    [profileName, shots, profileId, history, records]
  );

  // The proving run's own page already shows where the run stands.
  const shownOnPage = drill?.kind === PROVING_DRILL && page === PROVING_DRILL;

  let blocked: string | null = null;
  if (!profileId) blocked = t('practice.noPlayer');
  else if (swingSpeedMode) blocked = t('practice.swingSpeedOn');
  else if (drill && !drill.finished) blocked = t('practice.drillRunning');

  return (
    <div className="panel">
      <PanelHeader
        title={t('nav.practice')}
        subtitle={profileName}
        club={card ? t(card.title) : undefined}
        actions={
          card ? (
            <PanelAction variant="secondary" onClick={() => openPage(null)}>
              {t('practice.back')}
            </PanelAction>
          ) : undefined
        }
      />
      <div
        ref={bodyRef}
        className="panel__body page practice"
        onPointerDown={dragScroll.onPointerDown}
        onPointerMove={dragScroll.onPointerMove}
        onPointerUp={dragScroll.onPointerUp}
        onPointerCancel={dragScroll.onPointerCancel}
        onClickCapture={dragScroll.onClickCapture}
      >
        {drill && !drill.finished && !shownOnPage ? (
          <div className="practice__running">
            <DrillBanner drill={drill} />
            <button type="button" className="page__button" onClick={onShowShot}>
              {t('practice.goToShot')}
            </button>
          </div>
        ) : null}
        {card ? (
          <>
            <h2 className="page__title practice__title">{t(card.title)}</h2>
            <card.Page
              key={profileId}
              onBack={() => openPage(null)}
              profileId={profileId}
              records={loadedProfileId === profileId ? records : []}
              waiting={unsaved.filter((record) => record.profile_id === profileId).length}
              refused={refused.filter((record) => record.profile_id === profileId).length}
              loadFailed={loadFailed}
              pool={pool}
              unitSystem={unitSystem}
              blocked={blocked}
              onShowShot={onShowShot}
              onShowPractice={onShowPractice}
              onSelectClub={onSelectClub}
            />
          </>
        ) : (
          <>
            <div className="practice__cards">
              {PRACTICE_CARDS.map(({ id, title, detail, Art }) => (
                <button key={id} type="button" className="practice__card" onClick={() => openPage(id)}>
                  <span className="page__title">{t(title)}</span>
                  <span className="page__note">{t(detail)}</span>
                  <Art />
                </button>
              ))}
            </div>
            <div className="practice__speed">
              <div>
                <strong>{t('practice.swingSpeed')}</strong>
                <p className="page__note">{t(swingSpeedMode ? 'practice.swingSpeedOn' : 'practice.swingSpeedOff')}</p>
              </div>
              {swingSpeedMode ? (
                <button type="button" className="page__button" onClick={onShowLive}>
                  {t('practice.openLive')}
                </button>
              ) : null}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
