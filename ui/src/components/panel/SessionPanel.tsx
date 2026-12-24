import { useMemo, useRef, useState, type ReactNode } from 'react';
import { getClubLabel, getClubName } from '../../data/clubs';
import { useDragScroll } from '../../hooks/useDragScroll';
import { useArmed } from '../../hooks/useArmed';
import { useI18n } from '../../i18n/useI18n';
import type { PracticeRecord } from '../../services/practiceRecords';
import type { HistoryRow } from '../../services/shotHistory';
import { useUnitPreference } from '../../state/useUnitPreference';
import type { Shot } from '../../types/shot';
import { filterShotsByProfile, isSwingSpeedShot } from '../../types/shot';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, getDistanceUnit } from '../../utils/units';
import { sessionRecap } from './bag';
import { DispersionChart } from './DispersionChart';
import { PanelAction } from './PanelAction';
import { PanelHeader } from './PanelHeader';
import { clubCounts, earlierToday, finishText, mostHitClub, shotDetail } from './sessionShots';
import { fullSwingPool, landings, partSwings, shotPool } from './shotPool';
import { shotStats, sideText } from './shotReadout';
import { isSimulatedShot, MIN_USUAL_SHOTS } from './usualRange';
import './SessionPanel.css';

interface SessionPanelProps {
  shots: Shot[];
  profileId: string;
  profileName: string;
  /** Stored shots, for the balls hit before the monitor last restarted. */
  history: HistoryRow[];
  practiceRecords: PracticeRecord[];
  onDeleteShot: (timestamp: string) => void;
  /** Open on a sheet; for tests, which cannot tap. */
  initialSheet?: string | null;
}

/** Any other sheet is the shot with this timestamp. */
const RECAP = 'recap';

/** Over the whole screen, footer included. */
function Sheet({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const { t } = useI18n();
  const bodyRef = useRef<HTMLDivElement>(null);
  const dragScroll = useDragScroll(bodyRef);
  return (
    <div className="session-sheet">
      <button type="button" className="session-sheet__scrim" aria-label={t('session.close')} onClick={onClose} />
      <div className="session-sheet__box" role="dialog" aria-modal="true" aria-label={title}>
        <h2 className="page__title">{title}</h2>
        <div className="session-sheet__body" ref={bodyRef} {...dragScroll}>
          {children}
        </div>
      </div>
    </div>
  );
}

function ShotSheet({
  shot,
  number,
  partSwing,
  unitSystem,
  onDelete,
  onClose,
}: {
  shot: Shot;
  number: number;
  partSwing: boolean;
  unitSystem: UnitSystem;
  onDelete: () => void;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const deleting = useArmed();
  const settling = deleting.isSettling() || undefined;
  const remark =
    shot.ball_speed_source === 'unsure'
      ? t('shot.unsureDetail')
      : isSimulatedShot(shot)
        ? t('session.simulatedDetail')
        : partSwing
          ? t('session.partSwing')
          : null;
  return (
    <Sheet title={t('session.shotTitle', { number, club: getClubName(shot.club) })} onClose={onClose}>
      {remark ? <p className="page__note">{remark}</p> : null}
      <dl className="session-sheet__values">
        {shotDetail(shot, unitSystem).map((row) => (
          <div key={row.id}>
            <dt>
              {row.label}
              {row.how ? <small>{row.how}</small> : null}
            </dt>
            <dd className={row.value === null ? 'session-sheet__missing' : undefined}>
              {row.value ?? t('shot.notRead')}
            </dd>
          </div>
        ))}
      </dl>
      <div className="session-sheet__actions">
        {deleting.isArmed() ? (
          <>
            <p className="page__note">{t('session.deleteDetail')}</p>
            <PanelAction variant="danger" aria-disabled={settling} onClick={() => deleting.press(onDelete)}>
              {t('session.deleteConfirm')}
            </PanelAction>
            <PanelAction variant="secondary" aria-disabled={settling} onClick={deleting.keep}>
              {t('session.keepShot')}
            </PanelAction>
          </>
        ) : (
          <>
            <PanelAction onClick={onClose}>{t('session.close')}</PanelAction>
            <PanelAction variant="danger" onClick={() => deleting.press(onDelete)}>
              {t('session.delete')}
            </PanelAction>
          </>
        )}
      </div>
    </Sheet>
  );
}

function RecapCard({ title, club, detail }: { title: string; club?: string; detail: string }) {
  return (
    <section className="session-recap__card">
      <h3>{title}</h3>
      {club ? <strong className="page__number">{getClubLabel(club)}</strong> : null}
      <p>{detail}</p>
    </section>
  );
}

function RecapSheet({
  count,
  recap,
  partSwingCount,
  unitSystem,
  onClose,
}: {
  count: number;
  recap: ReturnType<typeof sessionRecap>;
  partSwingCount: number;
  unitSystem: UnitSystem;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const { steadiest, workOn } = recap;
  const offLine = workOn !== null && Number(formatDistance(Math.abs(workOn.side ?? 0), unitSystem)) > 0;
  return (
    <Sheet title={t('session.count', { count })} onClose={onClose}>
      <div className="session-recap">
        <RecapCard
          title={t('session.steadiest')}
          club={steadiest?.club}
          detail={
            steadiest?.carry
              ? t('session.steadiestDetail', {
                  distance: formatDistance(steadiest.carry.high - steadiest.carry.low, unitSystem),
                  unit: getDistanceUnit(unitSystem),
                })
              : t('session.steadiestNone', { needed: MIN_USUAL_SHOTS })
          }
        />
        <RecapCard
          title={t('session.workOn')}
          club={offLine ? workOn.club : undefined}
          detail={
            offLine
              ? t('session.workOnDetail', { side: sideText(workOn.side ?? 0, unitSystem) })
              : t(workOn ? 'session.workOnStraight' : 'session.workOnNone', { needed: MIN_USUAL_SHOTS })
          }
        />
      </div>
      <p className="page__note">
        {t('session.recapRules')}
        {partSwingCount > 0 ? ` ${t('bag.partSwings', { count: partSwingCount })}` : null}
      </p>
      <div className="session-sheet__actions">
        <PanelAction onClick={onClose}>{t('session.keepHitting')}</PanelAction>
        <p className="page__note">{t('session.nothingCleared')}</p>
      </div>
    </Sheet>
  );
}

/** Everything this player hit today, club by club, with a recap at the end. */
export function SessionPanel({
  shots,
  profileId,
  profileName,
  history,
  practiceRecords,
  onDeleteShot,
  initialSheet = null,
}: SessionPanelProps) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const [pickedClub, setPickedClub] = useState<string | null>(null);
  const [sheet, setSheet] = useState<string | null>(initialSheet);
  const [selected, setSelected] = useState<string | null>(initialSheet);
  const pageRef = useRef<HTMLDivElement>(null);
  const dragScroll = useDragScroll(pageRef);
  const chipsRef = useRef<HTMLDivElement>(null);
  const chipScroll = useDragScroll(chipsRef, 'x');

  const today = useMemo(() => filterShotsByProfile(shots, profileId), [shots, profileId]);
  const earlier = useMemo(
    () => earlierToday({ id: profileId, name: profileName }, today, history),
    [today, history, profileId, profileName]
  );
  const everyBall = [...earlier, ...today];
  const counts = clubCounts(everyBall);
  const club = pickedClub !== null && counts.has(pickedClub) ? pickedClub : mostHitClub(everyBall);

  if (club === null) {
    return (
      <div className="panel">
        <PanelHeader title={t('nav.session')} subtitle={profileName} />
        <div className="panel__body panel__body--empty">
          <span className="panel__empty-title">{t(profileId ? 'session.empty' : 'bag.noPlayer')}</span>
          <span className="panel__empty-detail">{t(profileId ? 'session.emptyDetail' : 'bag.noPlayerDetail')}</span>
        </div>
      </div>
    );
  }

  // Numbered over the whole session, as on the Shots screen.
  const clubShots = today.map((shot, index) => ({ shot, number: index + 1 })).filter(({ shot }) => shot.club === club);
  const spots = landings(
    shotPool({ id: profileId, name: profileName }, today, earlier).filter((shot) => shot.club === club)
  );
  const earlierWithClub = earlier.filter((row) => row.club === club).length;
  const clubTotal = clubShots.length + earlierWithClub;
  const open = today.findIndex((shot) => shot.timestamp === sheet);
  const fullSwings =
    sheet === RECAP ? fullSwingPool({ id: profileId, name: profileName }, today, earlier, practiceRecords) : null;
  const close = () => setSheet(null);

  return (
    <div className="panel">
      <PanelHeader
        title={t('nav.session')}
        subtitle={profileName}
        actions={<PanelAction onClick={() => setSheet(RECAP)}>{t('session.finish')}</PanelAction>}
      />
      <div className="panel__body page" ref={pageRef} {...dragScroll}>
        <div className="session__top">
          <h2 className="page__title">{t('session.count', { count: everyBall.length })}</h2>
          <div
            className="session__chips"
            role="group"
            aria-label={t('stats.filterByClub')}
            ref={chipsRef}
            {...chipScroll}
          >
            {[...counts].map(([id, count]) => (
              <button
                key={id}
                type="button"
                className="page__button"
                aria-pressed={id === club}
                aria-label={`${getClubName(id)}, ${count}`}
                onClick={() => setPickedClub(id)}
              >
                {getClubLabel(id)} <small>{count}</small>
              </button>
            ))}
          </div>
        </div>
        <div className="page__columns session__columns">
          <section className="session__pattern">
            {spots.length > 0 ? (
              <DispersionChart
                landings={spots}
                selectedKey={selected}
                unitSystem={unitSystem}
                ariaLabel={t('bag.patternLabel', { club: getClubName(club), count: spots.length })}
              />
            ) : (
              <p className="page__no-pattern">{t('session.noPattern')}</p>
            )}
            {spots.length < clubTotal ? (
              <p className="page__note">{t('session.leftOut', { count: spots.length, total: clubTotal })}</p>
            ) : null}
            {earlierWithClub > 0 ? (
              <p className="page__note">{t('session.earlier', { count: earlierWithClub })}</p>
            ) : null}
          </section>
          <ul className="session__list" aria-label={t('session.listLabel')}>
            {clubShots.reverse().map(({ shot, number }) => {
              const stats = shotStats(shot, unitSystem);
              const unsure = shot.ball_speed_source === 'unsure';
              const ball = stats.get(isSwingSpeedShot(shot) ? 'swing_last' : 'ball_speed');
              const carry = stats.get('carry');
              const estimated = !unsure && carry?.provenance === 'estimated' && !isSimulatedShot(shot);
              return (
                <li key={shot.timestamp}>
                  <button
                    type="button"
                    className="session__shot"
                    aria-pressed={shot.timestamp === selected}
                    onClick={() => {
                      setSelected(shot.timestamp);
                      setSheet(shot.timestamp);
                    }}
                  >
                    <span className="session__number">{number}</span>
                    <span className="session__speed">
                      {ball?.value} {ball?.unit}
                      <small>{ball?.label}</small>
                    </span>
                    <span className="session__carry">
                      {carry && !unsure ? (
                        <>
                          <strong className="page__number">{carry.value}</strong> {carry.unit}
                          {estimated ? <small>{t('shot.estimated')}</small> : null}
                        </>
                      ) : null}
                    </span>
                    <span className="session__finish">{finishText(shot, unitSystem)}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      </div>

      {open >= 0 ? (
        <ShotSheet
          key={sheet}
          shot={today[open]}
          number={open + 1}
          partSwing={partSwings(practiceRecords).hasShot(today[open])}
          unitSystem={unitSystem}
          onClose={close}
          onDelete={() => {
            onDeleteShot(today[open].timestamp);
            close();
          }}
        />
      ) : null}
      {fullSwings ? (
        <RecapSheet
          count={everyBall.length}
          recap={sessionRecap(fullSwings.pool)}
          partSwingCount={fullSwings.partSwingCount}
          unitSystem={unitSystem}
          onClose={close}
        />
      ) : null}
    </div>
  );
}
