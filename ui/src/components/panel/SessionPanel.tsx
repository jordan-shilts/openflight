import { useMemo, useRef, useState, type ReactNode } from 'react';
import { getClubLabel, getClubName } from '../../data/clubs';
import { useDragScroll } from '../../hooks/useDragScroll';
import { useArmed } from '../../hooks/useArmed';
import { useI18n } from '../../i18n/useI18n';
import type { PracticeRecord } from '../../services/practiceRecords';
import { useUnitPreference } from '../../state/useUnitPreference';
import type { Shot } from '../../types/shot';
import { filterShotsByProfile, isSwingSpeedShot } from '../../types/shot';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, getDistanceUnit } from '../../utils/units';
import { hitToday } from './allShots';
import { sessionRecap } from './bag';
import { DispersionChart } from './DispersionChart';
import { PanelAction } from './PanelAction';
import { PanelHeader } from './PanelHeader';
import { clubCounts, finishText, mostHitClub, shotDetail } from './sessionShots';
import { fullSwingPool, landings, partSwings, shotPool } from './shotPool';
import { shotStats, sideText } from './shotReadout';
import { isSimulatedShot, MIN_USUAL_SHOTS } from './usualRange';
import './SessionPanel.css';

interface SessionPanelProps {
  /** Every shot, from `allShots`. */
  shots: Shot[];
  profileId: string;
  profileName: string;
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
  /** None for a ball from an earlier session: only what is on screen can be deleted. */
  onDelete?: () => void;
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
        {onDelete && deleting.isArmed() ? (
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
            {onDelete ? (
              <PanelAction variant="danger" onClick={() => deleting.press(onDelete)}>
                {t('session.delete')}
              </PanelAction>
            ) : null}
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
  const { steadiest, compared, workOn, directionsRead, shortSwings } = recap;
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
              : t(compared ? 'session.steadiestLoose' : 'session.steadiestNone', { needed: MIN_USUAL_SHOTS })
          }
        />
        <RecapCard
          title={t('session.workOn')}
          club={workOn?.club}
          detail={
            workOn
              ? t('session.workOnDetail', { side: sideText(workOn.side ?? 0, unitSystem) })
              : t(directionsRead ? 'session.workOnStraight' : 'session.workOnNone', { needed: MIN_USUAL_SHOTS })
          }
        />
      </div>
      <p className="page__note">
        {t('session.recapRules')}
        {shortSwings > 0 ? ` ${t('session.shortSwings', { count: shortSwings })}` : null}
        {partSwingCount > 0 ? ` ${t('bag.partSwings', { count: partSwingCount })}` : null}
      </p>
      <div className="session-sheet__actions">
        <PanelAction onClick={onClose}>{t('session.keepHitting')}</PanelAction>
        <p className="page__note">{t('session.nothingCleared')}</p>
      </div>
    </Sheet>
  );
}

/** Everything this player hit today, club by club, with a recap at the end; every saved ball is a tap away. */
export function SessionPanel({
  shots,
  profileId,
  profileName,
  practiceRecords,
  onDeleteShot,
  initialSheet = null,
}: SessionPanelProps) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const [pickedClub, setPickedClub] = useState<string | null>(null);
  /** Null until picked: today's balls, or all of them when there are none today. */
  const [pickedAll, setPickedAll] = useState<boolean | null>(null);
  const [sheet, setSheet] = useState<string | null>(initialSheet);
  const [selected, setSelected] = useState<string | null>(initialSheet);
  const pageRef = useRef<HTMLDivElement>(null);
  const dragScroll = useDragScroll(pageRef);
  const chipsRef = useRef<HTMLDivElement>(null);
  const chipScroll = useDragScroll(chipsRef, 'x');

  const player = { id: profileId, name: profileName };
  const saved = useMemo(() => filterShotsByProfile(shots, profileId), [shots, profileId]);
  const today = useMemo(() => hitToday(saved), [saved]);
  const showAll = pickedAll ?? today.length === 0;
  const everyBall = showAll ? saved : today;
  const counts = clubCounts(everyBall);
  const club = pickedClub !== null && counts.has(pickedClub) ? pickedClub : mostHitClub(everyBall);

  const scopes =
    saved.length > 0 ? (
      <div className="page__row" role="group" aria-label={t('session.which')}>
        <button type="button" className="page__button" aria-pressed={!showAll} onClick={() => setPickedAll(false)}>
          {t('session.today')} <small>{today.length}</small>
        </button>
        <button type="button" className="page__button" aria-pressed={showAll} onClick={() => setPickedAll(true)}>
          {t('session.allShots')} <small>{saved.length}</small>
        </button>
      </div>
    ) : null;

  if (club === null) {
    return (
      <div className="panel">
        <PanelHeader title={t('nav.session')} subtitle={profileName} />
        <div className="panel__body panel__body--empty">
          <span className="panel__empty-title">{t(profileId ? 'session.empty' : 'bag.noPlayer')}</span>
          <span className="panel__empty-detail">{t(profileId ? 'session.emptyDetail' : 'bag.noPlayerDetail')}</span>
          {scopes}
        </div>
      </div>
    );
  }

  // Numbered over everything shown, as on the Shots screen.
  const clubShots = everyBall
    .map((shot, index) => ({ shot, number: index + 1 }))
    .filter(({ shot }) => shot.club === club);
  const spots = landings(shotPool(player, everyBall, []).filter((shot) => shot.club === club));
  const clubTotal = clubShots.length;
  const open = everyBall.findIndex((shot) => shot.timestamp === sheet);
  const fullSwings = sheet === RECAP ? fullSwingPool(player, today, [], practiceRecords) : null;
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
          <h2 className="page__title">{t(showAll ? 'session.saved' : 'session.count', { count: everyBall.length })}</h2>
          {scopes}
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
          shot={everyBall[open]}
          number={open + 1}
          partSwing={partSwings(practiceRecords).hasShot(everyBall[open])}
          unitSystem={unitSystem}
          onClose={close}
          onDelete={
            everyBall[open].stored
              ? undefined
              : () => {
                  onDeleteShot(everyBall[open].timestamp);
                  close();
                }
          }
        />
      ) : null}
      {fullSwings ? (
        <RecapSheet
          count={today.length}
          recap={sessionRecap(fullSwings.pool)}
          partSwingCount={fullSwings.partSwingCount}
          unitSystem={unitSystem}
          onClose={close}
        />
      ) : null}
    </div>
  );
}
