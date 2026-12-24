import { useMemo, useState } from 'react';
import { BagPanel } from '../components/panel/BagPanel';
import { ClubPanel } from '../components/panel/ClubPanel';
import { PanelFooter } from '../components/panel/PanelFooter';
import { PickerOverlay } from '../components/panel/PickerOverlay';
import { SessionPanel } from '../components/panel/SessionPanel';
import { SettingsPanel } from '../components/panel/SettingsPanel';
import { ShotsPanel } from '../components/panel/ShotsPanel';
import { StatsPanel, type StatsView } from '../components/panel/StatsPanel';
import { AppAlert } from '../components/panel/AppAlert';
import { allShots } from '../components/panel/allShots';
import { bagOf } from '../types/profile';
import { tabFor, type PanelView } from '../components/panel/views';
import { PhoneBack } from '../components/phone/phoneBack';
import { useI18n } from '../i18n/useI18n';
import { filterShotsByProfile, type Shot } from '../types/shot';
import { usePhone } from '../utils/phone';
import type { SiteShots } from './siteData';
import { SignIn } from './SignIn';
import { SiteMore } from './SiteMore';
import { updatedText } from './updatedText';
import { useSiteStore } from './useSiteStore';
import '../components/panel/panel.css';
import '../components/panel/pages.css';
import '../components/panel/picture.css';
import './site.css';

/** Every shot here is a copy, so there is none on screen to delete or replay. */
const NO_SHOTS: Shot[] = [];
const nothing = () => undefined;

function Unreachable() {
  const { t } = useI18n();
  const refresh = useSiteStore((state) => state.refresh);
  return (
    <main className="panel-app__main site-page">
      <div className="site-page__box">
        <h1 className="page__title">{t('site.offline')}</h1>
        <p className="page__note">{t('site.nothingKept')}</p>
        <button type="button" className="page__button page__button--primary" onClick={() => void refresh()}>
          {t('phone.retry')}
        </button>
      </div>
    </main>
  );
}

/** Mounted anew each time the signal goes, so putting it away lasts only that long. */
function OfflineNotice({ detail }: { detail: string }) {
  const { t } = useI18n();
  const [closed, setClosed] = useState(false);
  return closed ? null : (
    <AppAlert kind="warning" title={t('site.offline')} detail={detail} onDismiss={() => setClosed(true)} />
  );
}

/** The monitor's screens for looking back, over the copy of its shots. */
function Screens({ data, offline }: { data: SiteShots; offline: boolean }) {
  const { t } = useI18n();
  const phone = usePhone();
  const signOut = useSiteStore((state) => state.signOut);
  const pickedId = useSiteStore((state) => state.playerId);
  const pickPlayer = useSiteStore((state) => state.pickPlayer);
  const home = useSiteStore((state) => state.home);
  const justSignedIn = useSiteStore((state) => state.justSignedIn);
  const dismissReady = useSiteStore((state) => state.dismissReady);
  const [view, setView] = useState<PanelView>('session');
  const [statsView, setStatsView] = useState<StatsView>('me');
  const [pickingPlayer, setPickingPlayer] = useState(false);

  const { shots: history, profiles, active_profile_id: monitorsPlayer } = data;
  const player =
    profiles.find(({ id }) => id === pickedId) ?? profiles.find(({ id }) => id === monitorsPlayer) ?? profiles[0];
  const profileId = player?.id ?? '';
  const profileName = player?.name ?? '';
  const practiceRecords = data.practice[profileId] ?? [];
  const everyShot = useMemo(() => allShots(NO_SHOTS, history, profiles), [history, profiles]);
  const playersShots = filterShotsByProfile(everyShot, profileId);
  const updated = data.updated_at ? t('site.updated', { when: updatedText(data.updated_at) }) : t('site.nothingSent');

  const goBack = tabFor(view) === view ? null : () => setView(tabFor(view));

  return (
    <PhoneBack value={phone ? goBack : null}>
      <main className="panel-app__main">
        <div className="app-alerts">
          {phone && justSignedIn ? (
            <AppAlert kind="done" title={t('site.ready')} detail={t('phone.stepInstall')} onDismiss={dismissReady} />
          ) : null}
          {offline ? <OfflineNotice detail={updated} /> : null}
        </div>
        {view === 'session' ? (
          <SessionPanel
            key={profileId}
            shots={everyShot}
            profileId={profileId}
            profileName={profileName}
            bag={bagOf(player)}
            practiceRecords={practiceRecords}
            onDeleteShot={nothing}
            onReplay={nothing}
          />
        ) : null}
        {view === 'bag' ? (
          <BagPanel
            key={profileId}
            shots={NO_SHOTS}
            profileId={profileId}
            profileName={profileName}
            bag={bagOf(player)}
            history={history}
            historyStatus="ready"
            practiceRecords={practiceRecords}
            onRetryHistory={nothing}
          />
        ) : null}
        {view === 'shots' ? (
          <ShotsPanel
            key={profileId}
            shots={everyShot}
            profileId={profileId}
            profileName={profileName}
            practiceRecords={practiceRecords}
            onDeleteShot={nothing}
            onReplay={nothing}
          />
        ) : null}
        {view === 'stats' ? (
          <StatsPanel
            shots={everyShot}
            activeClub={playersShots.at(-1)?.club ?? 'driver'}
            profileId={profileId}
            profileName={profileName}
            profiles={profiles}
            view={statsView}
            onChangeView={setStatsView}
          />
        ) : null}
        {view === 'club' ? (
          <ClubPanel shots={everyShot} profileId={profileId} profileName={profileName} clubLabel="" />
        ) : null}
        {view === 'settings' ? (
          <SettingsPanel shotCount={everyShot.length} site={{ updated, onSignOut: () => void signOut() }} />
        ) : null}
        {view === 'more' ? (
          <SiteMore
            playerName={profileName}
            playerCount={profiles.length}
            updated={updated}
            home={home}
            onOpen={setView}
            onPickPlayer={() => setPickingPlayer(true)}
          />
        ) : null}
      </main>
      {pickingPlayer ? (
        <PickerOverlay
          title={t('live.switchProfile')}
          selectedId={profileId}
          sections={[
            {
              name: 'players',
              options: profiles.map(({ id, name }) => ({
                id,
                label: `${name} (${filterShotsByProfile(everyShot, id).length})`,
              })),
            },
          ]}
          onSelect={(id) => {
            pickPlayer(id);
            setPickingPlayer(false);
          }}
          onClose={() => setPickingPlayer(false)}
          wide
        />
      ) : null}
      <PanelFooter
        currentView={view}
        onChangeView={setView}
        shotCount={playersShots.length}
        debugRecording={false}
        powerStatus={null}
      />
    </PhoneBack>
  );
}

export function SiteApp() {
  const { phase, data, offline } = useSiteStore();
  return (
    <div className="panel-app">
      {phase === 'signed-out' ? <SignIn /> : null}
      {phase === 'unreachable' ? <Unreachable /> : null}
      {phase === 'open' && data ? <Screens data={data} offline={offline} /> : null}
    </div>
  );
}
