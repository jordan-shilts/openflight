import { useState, useEffect, useMemo, useRef } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { useSocket, ShutdownRequestError, type ShutdownMode } from './hooks/useSocket';
import { useSystemStore } from './stores/useSystemStore';
import { useShotStore } from './stores/useShotStore';
import { useShotHistoryStore } from './stores/useShotHistoryStore';
import { usePracticeStore } from './stores/usePracticeStore';
import { useValidationStore } from './stores/useValidationStore';
import { useMeasuringStore } from './stores/useMeasuringStore';
import { useCameraStore } from './stores/useCameraStore';
import { useDebugStore } from './stores/useDebugStore';
import { useProfileStore } from './stores/useProfileStore';
import { useHeroMetricStore } from './stores/useHeroMetricStore';
import { useCameraReplayController } from './hooks/useCameraReplayController';
import { socketService } from './services/socketService';
import { DebugPanel } from './components/DebugPanel';
import { DisplayMode } from './components/DisplayMode';
import { SimShotBadges } from './components/SimShotBadges';
import { PanelIcon } from './components/panel/icons';
import { PhoneBack } from './components/phone/phoneBack';
import { Chevron } from './components/phone/PhoneSelect';
import { useOwner } from './stores/useAccessStore';
import { usePhone } from './utils/phone';
import { ShotProcessingArea } from './components/ShotProcessingArea';
import { ADD_PLAYER, playerSections } from './components/panel/playerSections';
import { AccessAlert } from './components/panel/AccessAlert';
import { AppAlert } from './components/panel/AppAlert';
import { LostMonitorAlert } from './components/panel/LostMonitorAlert';
import { ShutdownDialog, type ShutdownState } from './components/ShutdownDialog';
import { CameraReplayDialog } from './components/CameraReplayDialog';
import { ClockNotice } from './components/ClockNotice';
import {
  BagPanel,
  CameraPanel,
  SessionPanel,
  SettingsPanel,
  SetupPanel,
  LivePanel,
  LiveViewToggle,
  ProfileNameDialog,
  ProfilesPanel,
  ClearSessionDialog,
  SimulateBubble,
  LiveAlert,
  MeasuringBanner,
  MorePanel,
  PanelFooter,
  PanelHeader,
  PanelAction,
  PickerOverlay,
  PhoneLinkOverlay,
  PracticePanel,
  ClubPanel,
  ShotsPanel,
  StatsPanel,
  type StatsView,
  type LiveView,
  clubSections,
  trainingImplementSections,
  tabFor,
  type PanelView,
} from './components/panel';
import { filterShotsByProfile, type Shot } from './types/shot';
import { bagOf, type Profile } from './types/profile';
import { getClubName } from './data/clubs';
import { getTrainingImplementLabel } from './data/trainingImplements';
import { unlockAudioCue } from './utils/audioCue';
import { unlockSpeech } from './utils/speech';
import { useSpeechStore } from './stores/useSpeechStore';
import { useLaunchDaddy, LaunchDaddyOverlay, LaunchDaddyBrand } from './components/LaunchDaddy';

import { recorderStatus, unheardWord } from './components/panel/recorderStatus';
import { allShots } from './components/panel/allShots';
import { forgetDeletedShot } from './components/panel/wedgeDrill';
import { useI18n } from './i18n/useI18n';
import './components/panel/panel.css';
import './components/panel/pages.css';
import './components/panel/picture.css';
import './components/panel/onRange.css';

function AppContent() {
  const { t } = useI18n();
  const { shutdown, getShutdownInfo, sleepScreen } = useSocket();
  const recorderSeen = useMeasuringStore((state) => state.recorderSeen);
  const recorderState = useMeasuringStore((state) => state.state);
  const shotIsOld = useMeasuringStore((state) => state.shotIsOld);
  const speedRadarArming = useMeasuringStore((state) => state.speedRadarArming);
  const recorder = recorderStatus(recorderState, recorderSeen, speedRadarArming);
  const resultPending = useMeasuringStore((state) => state.resultPending);
  const { connected, mockMode, debugMode, latestSimShots, serverClub, serverClubFromSim } = useSystemStore(
    useShallow((state) => ({
      connected: state.connected,
      mockMode: state.mockMode,
      debugMode: state.debugMode,
      latestSimShots: state.latestSimShots,
      serverClub: state.serverClub,
      serverClubFromSim: state.serverClubFromSim,
    }))
  );
  const { latestShot, shots, isNewShot, shotProcessingPhase, shotVersion } = useShotStore(
    useShallow((state) => ({
      latestShot: state.latestShot,
      shots: state.shots,
      isNewShot: state.isNewShot,
      shotProcessingPhase: state.shotProcessingPhase,
      shotVersion: state.shotVersion,
    }))
  );
  const { captureSettings, captureSettingsError } = useCameraStore(
    useShallow((state) => ({
      captureSettings: state.captureSettings,
      captureSettingsError: state.captureSettingsError,
    }))
  );
  const { profiles, activeProfileId, profilesLoaded } = useProfileStore(
    useShallow((state) => ({
      profiles: state.profiles,
      activeProfileId: state.activeProfileId,
      profilesLoaded: state.loaded,
    }))
  );
  const activeProfile = profiles.find((profile) => profile.id === activeProfileId) ?? null;
  const activeProfileName = activeProfile?.name ?? '';
  const activeBag = bagOf(activeProfile);
  const { heroMetricId, setHeroMetricId } = useHeroMetricStore(
    useShallow((state) => ({ heroMetricId: state.heroMetricId, setHeroMetricId: state.setHeroMetricId }))
  );
  const {
    debugReadings,
    debugShotLogs,
    radarConfig,
    triggerDiagnostics,
    triggerStatus,
    iwr6843Alert,
    dismissIWR6843Alert,
  } = useDebugStore(
    useShallow((state) => ({
      debugReadings: state.debugReadings,
      debugShotLogs: state.debugShotLogs,
      radarConfig: state.radarConfig,
      triggerDiagnostics: state.triggerDiagnostics,
      triggerStatus: state.triggerStatus,
      iwr6843Alert: state.iwr6843Alert,
      dismissIWR6843Alert: state.dismissIWR6843Alert,
    }))
  );

  const phone = usePhone();
  const owner = useOwner();
  const [currentView, setCurrentView] = useState<PanelView>('live');
  const [selectedClub, setSelectedClub] = useState('driver');
  const [selectedTrainingImplement, setSelectedTrainingImplement] = useState('driver');
  const [phoneLinkOpen, setPhoneLinkOpen] = useState(false);
  const [showShutdown, setShowShutdown] = useState(false);
  const [sleepFailed, setSleepFailed] = useState(false);
  const [shutdownState, setShutdownState] = useState<ShutdownState>('confirm');
  const [shutdownMode, setShutdownMode] = useState<ShutdownMode>('app');
  const [shutdownErrorCode, setShutdownErrorCode] = useState<string | undefined>();
  const [serverSwingInProgress, setServerSwingInProgress] = useState(false);
  // Never opens by itself: the kiosk keeps the last club and follows the simulator's.
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickPutOff, setPickPutOff] = useState<string | null>(null);
  const [playerPickerOpen, setPlayerPickerOpen] = useState(false);
  const [profileDialog, setProfileDialog] = useState<{ mode: 'add' | 'rename'; target: Profile | null } | null>(null);
  const [profileDialogName, setProfileDialogName] = useState('');
  const [clearSessionOpen, setClearSessionOpen] = useState(false);
  const [statsView, setStatsView] = useState<StatsView>('me');
  const [liveView, setLiveView] = useState<LiveView>('shot');
  const [bigNumber, setBigNumber] = useState(false);
  const [fromAbove, setFromAbove] = useState(false);
  const shotHistory = useShotHistoryStore((state) => state.rows);
  const loadShotHistory = useShotHistoryStore((state) => state.load);
  const deletionNotSaved = useSystemStore((state) => state.deletionNotSaved);
  const deletionFailed = useSystemStore((state) => state.deletionFailed);
  const shotHistoryStatus = useShotHistoryStore((state) => state.status);
  const practiceRecords = usePracticeStore((state) => state.records);
  const loadPracticeRecords = usePracticeStore((state) => state.load);
  const { activeReplay, openReplay, closeReplay, reportPlaybackError } = useCameraReplayController();

  // Reflect a server-pushed club change (e.g. the club changed in the connected
  // simulator) locally without echoing back. Done during render (React's "adjust
  // state when an input changes" pattern) rather than in an effect.
  const [appliedServerClub, setAppliedServerClub] = useState<string | null>(null);
  if (serverClub && serverClub !== appliedServerClub) {
    setAppliedServerClub(serverClub);
    setSelectedClub(serverClub);
  }

  // A club that is not in the player's bag, and that the game did not name, was left
  // over from before: ask for one. The monitor asks by itself on Live, once each time.
  const clubNamedByGame = serverClubFromSim && serverClub === selectedClub;
  const clubToPick = serverClub !== null && activeBag !== null && !clubNamedByGame && !activeBag.includes(selectedClub);
  const pickKey = clubToPick ? `${activeProfileId} ${selectedClub}` : null;

  const { isLaunchDaddyMode, isExploding, triggerExplosion } = useLaunchDaddy();
  const isDisplayRoute = typeof window !== 'undefined' && window.location.pathname.replace(/\/$/, '') === '/display';
  const isSwingSpeedMode = triggerStatus.mode === 'swing-speed';
  const activeImplementLabel = isSwingSpeedMode
    ? getTrainingImplementLabel(selectedTrainingImplement)
    : clubToPick
      ? t('app.pickClub')
      : getClubName(selectedClub);
  const askForClub = clubToPick && !isSwingSpeedMode && !phone && currentView === 'live' && pickPutOff !== pickKey;

  useEffect(() => {
    return socketService.onSessionCleared(() => {
      setClearSessionOpen(false);
      setCurrentView('live');
      // The cleared shots left the screen but still count towards the usual ranges.
      void loadShotHistory();
    });
  }, [loadShotHistory]);

  // A deleted shot may already be among the stored ones; read them again so it stops counting.
  // Its wedge chart ball goes only now, so a deletion that failed changes nothing.
  const deletingShots = useRef(new Map<string, string>());
  useEffect(
    () =>
      socketService.onShotDeleted((timestamp = '') => {
        void loadShotHistory();
        const player = deletingShots.current.get(timestamp);
        if (player === undefined) return;
        deletingShots.current.delete(timestamp);
        void forgetDeletedShot(player, timestamp).then(() => {
          // Practice keeps one player's records at a time.
          const { activeProfileId: active } = useProfileStore.getState();
          return player === active ? undefined : usePracticeStore.getState().load(active);
        });
      }),
    [loadShotHistory]
  );

  // A changed bag can change which club a stored shot shows under, so that reads them again too.
  const bagsKey = JSON.stringify(profiles.map(({ id, settings }) => [id, settings.bag]));
  useEffect(() => {
    if (connected) {
      void loadShotHistory();
    }
  }, [connected, bagsKey, loadShotHistory]);

  useEffect(() => {
    if (connected && activeProfileId) {
      void loadPracticeRecords(activeProfileId);
    }
  }, [connected, activeProfileId, loadPracticeRecords]);

  // Trigger explosion when a new shot is detected in Launch Daddy mode
  useEffect(() => {
    if (isNewShot && isLaunchDaddyMode) {
      triggerExplosion();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- shotVersion triggers the effect; isNewShot is only a guard
  }, [shotVersion, isLaunchDaddyMode, triggerExplosion]);

  useEffect(() => {
    const unlock = () => {
      unlockAudioCue();
      if (useSpeechStore.getState().speakShots) unlockSpeech();
    };
    window.addEventListener('pointerdown', unlock, { once: true });
    window.addEventListener('keydown', unlock, { once: true });

    return () => {
      window.removeEventListener('pointerdown', unlock);
      window.removeEventListener('keydown', unlock);
    };
  }, []);

  const handleSelectProfile = (profileId: string) => {
    socketService.setActiveProfile(profileId);
    setCurrentView('live');
  };

  const handleRemoveProfile = (profileId: string) => {
    // The server refuses to remove the active profile; don't offer it either.
    if (profileId === activeProfileId) return;
    socketService.removeProfile(profileId);
  };

  const handleDeleteShot = ({ timestamp, profile_id }: Shot) => {
    if (!socketService.deleteShot(timestamp)) return;
    useValidationStore.getState().removeEntry(timestamp);
    deletingShots.current.set(timestamp, profile_id || activeProfileId);
  };

  const openAddProfile = () => {
    setProfileDialog({ mode: 'add', target: null });
    setProfileDialogName('');
  };

  const openRenameProfile = (profile: Profile) => {
    setProfileDialog({ mode: 'rename', target: profile });
    setProfileDialogName(profile.name);
  };

  const closeProfileDialog = () => {
    setProfileDialog(null);
    setProfileDialogName('');
  };

  const handleConfirmProfileDialog = () => {
    const name = profileDialogName.trim();
    if (!name || !profileDialog) return;
    if (profileDialog.mode === 'add') {
      socketService.addProfile(name);
    } else if (profileDialog.target) {
      socketService.renameProfile(profileDialog.target.id, name);
    }
    closeProfileDialog();
  };

  const selectClub = (id: string) => {
    // Never show a club the monitor did not hear about: shots are saved under its own.
    if (socketService.setClub(id)) setSelectedClub(id);
  };

  const showShotScreen = () => {
    setCurrentView('live');
    setLiveView('shot');
    setBigNumber(false);
  };

  const handlePickerSelect = (id: string) => {
    if (isSwingSpeedMode) {
      if (socketService.setTrainingImplement(id)) setSelectedTrainingImplement(id);
    } else {
      selectClub(id);
    }
    setPickerOpen(false);
  };

  const handleSleepScreen = async () => {
    setShowShutdown(false);

    try {
      await sleepScreen();
    } catch (error) {
      console.error('Unable to put screen to sleep:', error);
      setSleepFailed(true);
    }
  };

  // Learn early what Shut down does here, so the dialog opens with the right words.
  useEffect(() => {
    void getShutdownInfo().then((info) => setShutdownMode(info.mode));
  }, [getShutdownInfo]);

  const openShutdown = () => {
    setShutdownState('confirm');
    setShutdownErrorCode(undefined);
    setShowShutdown(true);
    // What the button does on this machine: power the Pi off, or close the app.
    void getShutdownInfo().then((info) => {
      setShutdownMode(info.mode);
      setServerSwingInProgress(info.swing_in_progress);
    });
  };

  const runShutdown = async (target: ShutdownMode) => {
    if (target === 'app') setShutdownMode('app');
    setShutdownState('pending');
    try {
      await shutdown(target);
    } catch (error) {
      setShutdownErrorCode(error instanceof ShutdownRequestError ? error.code : undefined);
      setShutdownState('error');
    }
  };

  const handleShutdown = () => runShutdown(shutdownMode);

  const closeShutdown = () => {
    setShowShutdown(false);
    setShutdownState('confirm');
    setShutdownErrorCode(undefined);
  };

  const profileShots = filterShotsByProfile(shots, activeProfileId);
  // One list for every screen that shows or counts shots, so their totals agree.
  const everyShot = useMemo(() => allShots(shots, shotHistory, profiles), [shots, shotHistory, profiles]);
  const profileLatestShot = profileShots[profileShots.length - 1] ?? null;
  const profileIsNewShot = Boolean(
    isNewShot && latestShot && profileLatestShot && latestShot.timestamp === profileLatestShot.timestamp
  );

  if (isDisplayRoute) {
    return (
      <DisplayMode connected={connected} captureSettings={captureSettings} latestShot={latestShot} shots={shots} />
    );
  }

  const changeClubLabel = isSwingSpeedMode ? t('app.changeImplement') : t('app.changeClub');
  const changeClubAction = <PanelAction onClick={() => setPickerOpen(true)}>{changeClubLabel}</PanelAction>;
  const latestReplay = profileLatestShot?.camera_replay;
  const shownLiveView: LiveView = isSwingSpeedMode ? 'metrics' : liveView;

  const switchView = <LiveViewToggle view={liveView} onChange={setLiveView} />;
  const phoneHeaderActions = (
    <>
      {latestReplay ? (
        <button
          type="button"
          className="phone-pill phone-pill--icon"
          aria-label={t('replay.open')}
          onClick={() => openReplay(latestReplay)}
        >
          <PanelIcon name="camera" />
        </button>
      ) : null}
      <button
        type="button"
        className="phone-pill phone-pill--club"
        aria-label={`${changeClubLabel}: ${activeImplementLabel}`}
        onClick={() => setPickerOpen(true)}
      >
        <span>{activeImplementLabel}</span>
        <Chevron />
      </button>
    </>
  );
  const phonePlayerButton = (
    <button
      type="button"
      className="phone-pill"
      aria-label={`${t('live.switchProfile')}: ${activeProfileName}`}
      onClick={() => setPlayerPickerOpen(true)}
    >
      <span>{activeProfileName}</span>
      <Chevron />
    </button>
  );

  const liveHeaderActions = (
    <>
      {profiles.length > 1 ? (
        <PanelAction
          variant="secondary"
          className="switch-player"
          aria-label={`${t('live.switchProfile')}: ${activeProfileName}`}
          onClick={() => setPlayerPickerOpen(true)}
        >
          <span className="switch-player__icon">
            <PanelIcon name="profiles" />
          </span>
          <span className="switch-player__label live-pick">
            <span>{activeProfileName}</span>
            <Chevron />
          </span>
        </PanelAction>
      ) : null}
      {isSwingSpeedMode ? null : switchView}
      {latestReplay ? (
        <PanelAction variant="secondary" onClick={() => openReplay(latestReplay)}>
          {t('replay.open')}
        </PanelAction>
      ) : null}
      <PanelAction aria-label={`${changeClubLabel}: ${activeImplementLabel}`} onClick={() => setPickerOpen(true)}>
        <span className="live-pick">
          <span>{activeImplementLabel}</span>
          <Chevron />
        </span>
      </PanelAction>
    </>
  );

  // The screens behind More; each arrow goes one page up.
  const parentView: PanelView | null =
    currentView === 'camera' || currentView === 'debug'
      ? 'trouble'
      : tabFor(currentView) === 'more' && currentView !== 'more'
        ? 'more'
        : null;
  const goBack = parentView ? () => setCurrentView(parentView) : null;

  const clearSessionAction = (
    <PanelAction variant="danger" onClick={() => setClearSessionOpen(true)}>
      {t('app.clearSession')}
    </PanelAction>
  );

  const debugRecordAction = (
    <PanelAction variant="secondary" onClick={() => socketService.toggleDebug()}>
      {debugMode ? t('app.stopRecording') : t('app.record')}
    </PanelAction>
  );

  return (
    <div className={`panel-app ${isLaunchDaddyMode ? 'app--launch-daddy' : ''} ${isExploding ? 'app--exploding' : ''}`}>
      <LaunchDaddyOverlay />
      <ClockNotice />

      {showShutdown ? (
        <ShutdownDialog
          state={shutdownState}
          mode={shutdownMode}
          // The live state takes over once the socket reports it: a swing is
          // over when its result is in, which can be after the next Ready.
          swingInProgress={
            recorderState === 'measuring' || (serverSwingInProgress && (recorderState === 'offline' || resultPending))
          }
          errorCode={shutdownErrorCode}
          onConfirm={handleShutdown}
          onCancel={closeShutdown}
          onSleep={handleSleepScreen}
          onCloseApp={() => void runShutdown('app')}
        />
      ) : null}

      {activeReplay ? (
        <CameraReplayDialog
          replay={activeReplay.replay}
          state={activeReplay.state}
          onClose={closeReplay}
          onRetry={() => openReplay(activeReplay.replay)}
          onPlaybackError={reportPlaybackError}
        />
      ) : null}

      <PhoneBack value={phone ? goBack : null}>
        <main className="panel-app__main">
          <div className="app-alerts">
            {/* Live says so itself once a recorder was heard. */}
            {currentView === 'live' && recorderSeen ? null : <LostMonitorAlert />}
            {iwr6843Alert ? (
              <AppAlert
                title={t('live.tiRadarFailed')}
                detail={t('live.tiRadarDetail', { reason: iwr6843Alert.reason })}
                dismissLabel={t('live.dismissAlert')}
                onDismiss={dismissIWR6843Alert}
              />
            ) : null}
            <AccessAlert />
            {sleepFailed ? (
              <AppAlert
                title={t('app.sleepFailed')}
                detail={t('app.sleepFailedDetail')}
                onDismiss={() => setSleepFailed(false)}
              />
            ) : null}
            {deletionFailed ? (
              <AppAlert
                title={t('app.deletionFailed')}
                detail={t('app.deletionFailedDetail')}
                onDismiss={() => useSystemStore.getState().setDeletionFailed(false)}
              />
            ) : null}
            {deletionNotSaved ? (
              <AppAlert
                title={t('app.deletionNotSaved')}
                detail={t('app.deletionNotSavedDetail')}
                onDismiss={() => useSystemStore.getState().setDeletionNotSaved(false)}
              />
            ) : null}
          </div>
          {currentView === 'live' && (
            <>
              <ShotProcessingArea phase={shotProcessingPhase}>
                <LivePanel
                  key={shotVersion}
                  shot={profileLatestShot}
                  shots={shots}
                  profileId={activeProfileId}
                  profileName={activeProfileName}
                  activeTrainingImplement={isSwingSpeedMode ? selectedTrainingImplement : undefined}
                  selectedMetricId={heroMetricId}
                  onSelectMetric={setHeroMetricId}
                  isNewShot={profileIsNewShot}
                  headerAction={phone ? phoneHeaderActions : liveHeaderActions}
                  footer={phone && !isSwingSpeedMode ? switchView : undefined}
                  playerButton={phone ? phonePlayerButton : undefined}
                  statusBanner={
                    <>
                      <LiveAlert
                        profileName={activeProfileName}
                        onAddPlayer={(name) => socketService.addProfile(name)}
                      />
                      <MeasuringBanner />
                    </>
                  }
                  recorder={recorder}
                  waitingWord={unheardWord(connected, mockMode)}
                  shotIsOld={shotIsOld}
                  view={shownLiveView}
                  history={shotHistory}
                  bigNumber={bigNumber}
                  onBigNumberChange={setBigNumber}
                  fromAbove={fromAbove}
                  onFromAboveChange={setFromAbove}
                />
              </ShotProcessingArea>
              {debugMode && <SimShotBadges latestSimShots={latestSimShots} />}
            </>
          )}
          {currentView === 'practice' && (
            <PracticePanel
              profileId={activeProfileId}
              profileName={activeProfileName}
              shots={shots}
              history={shotHistory}
              connected={connected}
              swingSpeedMode={isSwingSpeedMode}
              onShowLive={() => setCurrentView('live')}
              onShowShot={showShotScreen}
              onShowPractice={() => setCurrentView('practice')}
              onSelectClub={selectClub}
            />
          )}
          {(currentView === 'more' || currentView === 'trouble') && (
            <MorePanel
              troubleOpen={currentView === 'trouble'}
              shotCount={filterShotsByProfile(everyShot, activeProfileId).length}
              playerCount={profiles.length}
              debugRecording={debugMode}
              onOpen={setCurrentView}
              onOpenPhoneLink={() => setPhoneLinkOpen(true)}
              onShutdown={openShutdown}
            />
          )}
          {currentView === 'club' && (
            <ClubPanel
              shots={everyShot}
              profileId={activeProfileId}
              profileName={activeProfileName}
              clubLabel={activeImplementLabel}
              headerAction={changeClubAction}
            />
          )}
          {currentView === 'profiles' && (
            <ProfilesPanel
              profiles={profiles}
              activeProfileId={activeProfileId}
              shots={everyShot}
              loaded={profilesLoaded}
              onSelectProfile={handleSelectProfile}
              onRenameProfile={openRenameProfile}
              onRemoveProfile={handleRemoveProfile}
              onAddProfile={openAddProfile}
            />
          )}
          {currentView === 'stats' && (
            <StatsPanel
              shots={everyShot}
              activeClub={selectedClub}
              profileId={activeProfileId}
              profileName={activeProfileName}
              profiles={profiles}
              view={statsView}
              onChangeView={setStatsView}
              headerAction={owner ? clearSessionAction : undefined}
            />
          )}
          {currentView === 'shots' && (
            <ShotsPanel
              // A new player starts on their own shots.
              key={activeProfileId}
              shots={everyShot}
              profileId={activeProfileId}
              profileName={activeProfileName}
              practiceRecords={practiceRecords}
              onDeleteShot={handleDeleteShot}
              onReplay={openReplay}
            />
          )}
          {currentView === 'bag' && (
            <BagPanel
              // A new player starts on their own club.
              key={activeProfileId}
              shots={shots}
              profileId={activeProfileId}
              profileName={activeProfileName}
              bag={activeBag}
              onSaveBag={owner ? (clubs) => socketService.setProfileBag(activeProfileId, clubs) : undefined}
              history={shotHistory}
              historyStatus={shotHistoryStatus}
              practiceRecords={practiceRecords}
              onRetryHistory={() => void loadShotHistory()}
            />
          )}
          {currentView === 'session' && (
            <SessionPanel
              key={activeProfileId}
              shots={everyShot}
              profileId={activeProfileId}
              profileName={activeProfileName}
              bag={activeBag}
              practiceRecords={practiceRecords}
              onDeleteShot={handleDeleteShot}
              onReplay={openReplay}
            />
          )}
          {currentView === 'camera' && (
            <CameraPanel
              captureSettings={captureSettings}
              captureSettingsError={captureSettingsError}
              onUpdateCaptureSettings={(settings) => socketService.setCameraCaptureSettings(settings)}
            />
          )}
          {currentView === 'setup' && <SetupPanel />}
          {currentView === 'settings' && (
            <SettingsPanel
              shotCount={everyShot.length}
              onShutdown={openShutdown}
              onOpenPhoneLink={() => setPhoneLinkOpen(true)}
            />
          )}
          {currentView === 'debug' && (
            <div className="panel">
              <PanelHeader
                title={t('nav.debug')}
                subtitle={debugMode ? t('app.debugRecording') : t('app.debugIdle')}
                actions={debugRecordAction}
              />
              <div className="panel__body panel-app__debug">
                <DebugPanel
                  enabled={debugMode}
                  readings={debugReadings}
                  shotLogs={debugShotLogs}
                  radarConfig={radarConfig}
                  mockMode={mockMode}
                  onToggle={() => socketService.toggleDebug()}
                  onUpdateConfig={(config) => socketService.setRadarConfig(config)}
                  onReinitializeRadar={() => socketService.reinitializeRadar()}
                  triggerDiagnostics={triggerDiagnostics}
                  triggerStatus={triggerStatus}
                  lastShot={everyShot.at(-1) ?? null}
                />
              </div>
            </div>
          )}
          {/* With a real recorder, running or stopped, a pretend shot would only mix in. */}
          {mockMode && owner && currentView === 'live' && !recorderSeen ? (
            <SimulateBubble
              label={isSwingSpeedMode ? t('app.simulateSwing') : t('app.simulateShot')}
              onSimulate={() => socketService.simulateShot()}
            />
          ) : null}
        </main>
      </PhoneBack>

      {/*
       * Overlays sit outside <main> so they cover the footer too, matching how
       * 6a draws them over the whole card.
       */}
      {phoneLinkOpen ? <PhoneLinkOverlay onClose={() => setPhoneLinkOpen(false)} /> : null}

      {profileDialog ? (
        <ProfileNameDialog
          mode={profileDialog.mode}
          name={profileDialogName}
          onChange={setProfileDialogName}
          onConfirm={handleConfirmProfileDialog}
          onCancel={closeProfileDialog}
        />
      ) : null}

      {clearSessionOpen ? (
        <ClearSessionDialog
          profileName={activeProfileName}
          onConfirm={() => socketService.clearSession(activeProfileId)}
          onCancel={() => setClearSessionOpen(false)}
        />
      ) : null}

      {pickerOpen || askForClub ? (
        <PickerOverlay
          title={isSwingSpeedMode ? t('app.selectImplement') : t('app.selectClub')}
          selectedId={isSwingSpeedMode ? selectedTrainingImplement : selectedClub}
          sections={
            isSwingSpeedMode
              ? trainingImplementSections()
              : clubSections(activeBag, clubNamedByGame ? selectedClub : undefined)
          }
          onSelect={handlePickerSelect}
          onClose={() => {
            setPickerOpen(false);
            setPickPutOff(pickKey);
          }}
          wide={isSwingSpeedMode}
        />
      ) : null}

      {playerPickerOpen ? (
        <PickerOverlay
          title={t('live.switchProfile')}
          selectedId={activeProfileId}
          sections={playerSections(profiles, everyShot, t('menu.addProfile'))}
          onSelect={(id) => {
            setPlayerPickerOpen(false);
            if (id === ADD_PLAYER) openAddProfile();
            else if (id !== activeProfileId) socketService.setActiveProfile(id);
          }}
          onClose={() => setPlayerPickerOpen(false)}
          wide
        />
      ) : null}

      <PanelFooter
        currentView={currentView}
        onChangeView={setCurrentView}
        onShutdown={openShutdown}
        shotCount={filterShotsByProfile(everyShot, activeProfileId).length}
        debugRecording={debugMode}
        brand={isLaunchDaddyMode ? <LaunchDaddyBrand /> : undefined}
      />
    </div>
  );
}

function App() {
  return <AppContent />;
}

export default App;
