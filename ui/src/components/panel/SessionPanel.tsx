import { useMemo, useRef, useState, type CSSProperties } from 'react';
import { getClubLabel, getClubName } from '../../data/clubs';
import { useArmed } from '../../hooks/useArmed';
import { useI18n } from '../../i18n/useI18n';
import type { PracticeRecord } from '../../services/practiceRecords';
import { useUnitPreference } from '../../state/useUnitPreference';
import type { Shot } from '../../types/shot';
import { filterShotsByProfile, isSwingSpeedShot } from '../../types/shot';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, formatSpeed, getDistanceUnit, getSpeedUnit } from '../../utils/units';
import { hitToday } from './allShots';
import { sessionRecap } from './bag';
import { ClubTiles, type ClubTile } from './ClubTiles';
import { LandingPicture } from './LandingPicture';
import { Pager } from './Pager';
import { PanelAction } from './PanelAction';
import { PanelHeader } from './PanelHeader';
import { clubCounts, finishText, mostHitClub, shotDetail, whenText } from './sessionShots';
import { Sheet } from './Sheet';
import { fullSwingPool, landings, median, partSwings, shotPool } from './shotPool';
import { shotStats, sideText } from './shotReadout';
import { isSimulatedShot, MIN_USUAL_SHOTS } from './usualRange';
import { usePages, useRowsThatFit } from './usePages';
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

/** Room for a finger, and the rows on a screen nobody measured. */
const SHOT_ROW_REM = 2.2;
const SHOT_ROWS = 6;

/** Any other sheet is the shot with this timestamp. */
const RECAP = 'recap';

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
  /** Null shows every club. */
  const [pickedClub, setPickedClub] = useState<string | null>(null);
  const [pickingClub, setPickingClub] = useState(false);
  /** Null until picked: today's balls, or all of them when there are none today. */
  const [pickedAll, setPickedAll] = useState<boolean | null>(null);
  const [sheet, setSheet] = useState<string | null>(initialSheet);
  const [selected, setSelected] = useState<string | null>(initialSheet);
  const listRef = useRef<HTMLUListElement>(null);

  const player = { id: profileId, name: profileName };
  const saved = useMemo(() => filterShotsByProfile(shots, profileId), [shots, profileId]);
  const today = useMemo(() => hitToday(saved), [saved]);
  const showAll = pickedAll ?? today.length === 0;
  const everyBall = showAll ? saved : today;
  const counts = clubCounts(everyBall);
  const listClub = pickedClub !== null && counts.has(pickedClub) ? pickedClub : null;
  // Numbered over everything shown, newest first.
  const balls = everyBall
    .map((shot, index) => ({ shot, number: index + 1 }))
    .filter(({ shot }) => listClub === null || shot.club === listClub)
    .reverse();
  const rowsThatFit = useRowsThatFit(listRef, SHOT_ROW_REM, SHOT_ROWS);
  const pages = usePages(balls, rowsThatFit);

  const showScope = (all: boolean) => {
    setPickedAll(all);
    pages.go(0);
  };
  const scopes =
    saved.length > 0 ? (
      <>
        <button type="button" className="page__button" aria-pressed={!showAll} onClick={() => showScope(false)}>
          {t('session.today')} <small>{today.length}</small>
        </button>
        <button type="button" className="page__button" aria-pressed={showAll} onClick={() => showScope(true)}>
          {t('session.allShots')} <small>{saved.length}</small>
        </button>
      </>
    ) : null;

  const selectedClub = everyBall.find((shot) => shot.timestamp === selected)?.club;
  const club = listClub ?? selectedClub ?? mostHitClub(everyBall);
  if (club === null) {
    return (
      <div className="panel">
        <PanelHeader title={t('nav.session')} subtitle={profileName} />
        <div className="panel__body panel__body--empty">
          <span className="panel__empty-title">{t(profileId ? 'session.empty' : 'bag.noPlayer')}</span>
          <span className="panel__empty-detail">{t(profileId ? 'session.emptyDetail' : 'bag.noPlayerDetail')}</span>
          <div className="page__row" role="group" aria-label={t('session.which')}>
            {scopes}
          </div>
        </div>
      </div>
    );
  }

  const pool = shotPool(player, everyBall, []).filter((shot) => shot.club === club);
  const spots = landings(pool);
  const clubTotal = counts.get(club) ?? 0;
  const enough = pool.length >= MIN_USUAL_SHOTS;
  const carry = enough ? median(pool.flatMap((shot) => shot.carry ?? [])) : null;
  const speeds = pool.flatMap((shot) => shot.ball_speed ?? []);
  const open = everyBall.findIndex((shot) => shot.timestamp === sheet);
  const fullSwings = sheet === RECAP ? fullSwingPool(player, today, [], practiceRecords) : null;
  const close = () => setSheet(null);
  const clubTiles: ClubTile[] = [
    { id: null, name: t('session.everyClub'), label: t('session.allClubs'), value: everyBall.length },
    ...[...counts].map(([id, count]) => ({
      id,
      name: getClubLabel(id),
      label: `${getClubName(id)}, ${count}`,
      value: count,
    })),
  ];

  return (
    <div className="panel">
      <div className="picture-page">
        <section className="picture-page__picture" aria-label={getClubName(club)}>
          <div className="picture-facts">
            <div>
              <h2 className="page__title">{getClubName(club)}</h2>
              <span className="picture-facts__main">
                <strong className="page__number">{clubTotal}</strong>{' '}
                {t(clubTotal === 1 ? 'session.ball' : 'session.balls')}
              </span>
            </div>
            <dl>
              {carry === null ? null : (
                <div>
                  <dt>{t('session.medianCarry')}</dt>
                  <dd>
                    {formatDistance(carry, unitSystem)} {getDistanceUnit(unitSystem)}
                  </dd>
                </div>
              )}
              {speeds.length === 0 ? null : (
                <div>
                  <dt>{t('session.bestSpeed')}</dt>
                  <dd>
                    {formatSpeed(Math.max(...speeds), unitSystem, 1)} {getSpeedUnit(unitSystem)}
                  </dd>
                </div>
              )}
            </dl>
          </div>
          {spots.length > 0 ? (
            <LandingPicture
              landings={spots}
              selectedKey={selected}
              unitSystem={unitSystem}
              ariaLabel={t('bag.patternLabel', { club: getClubName(club), count: spots.length })}
            />
          ) : (
            <p className="page__no-pattern">{t('session.noPattern')}</p>
          )}
          {spots.length < clubTotal ? (
            <div className="picture-page__foot">
              <p className="page__note">{t('session.leftOut', { count: spots.length, total: clubTotal })}</p>
            </div>
          ) : null}
        </section>
        <section className="picture-page__side">
          <div className="switch-row" role="group" aria-label={t('session.which')}>
            {scopes}
            <button type="button" className="page__button" onClick={() => setSheet(RECAP)}>
              {t('session.finish')}
            </button>
          </div>
          {pickingClub ? (
            <ClubTiles
              tiles={clubTiles}
              selected={listClub}
              onSelect={(id) => {
                setPickedClub(id);
                setPickingClub(false);
                pages.go(0);
              }}
              ariaLabel={t('stats.filterByClub')}
              columns={4}
              maxRows={4}
            />
          ) : (
            <>
              <ul
                className="session__list"
                style={{ '--rows': rowsThatFit } as CSSProperties}
                aria-label={t('session.listLabel')}
                ref={listRef}
              >
                {pages.shown.map(({ shot, number }) => {
                  const stats = shotStats(shot, unitSystem);
                  const unsure = shot.ball_speed_source === 'unsure';
                  const ball = stats.get(isSwingSpeedShot(shot) ? 'swing_last' : 'ball_speed');
                  const flown = unsure ? undefined : stats.get('carry');
                  const estimated = flown?.provenance === 'estimated' && !isSimulatedShot(shot);
                  return (
                    <li key={shot.timestamp}>
                      <button
                        type="button"
                        className="session__shot"
                        aria-pressed={shot.timestamp === selected}
                        aria-label={[
                          t('session.shotTitle', { number, club: getClubName(shot.club) }),
                          flown?.value ? `${flown.value} ${flown.unit}` : null,
                          estimated ? t('shot.estimated') : null,
                          finishText(shot, unitSystem),
                          whenText(shot),
                        ]
                          .filter(Boolean)
                          .join(', ')}
                        onClick={() => {
                          setSelected(shot.timestamp);
                          setSheet(shot.timestamp);
                        }}
                      >
                        <span className="session__club">{getClubLabel(shot.club)}</span>
                        <span className="session__carry">
                          {flown?.value ? (
                            <>
                              <strong className="page__number">{flown.value}</strong>
                              {estimated ? <small>{t('shot.estimated')}</small> : null}
                            </>
                          ) : null}
                        </span>
                        <span className="session__speed">
                          {ball?.value} {ball?.unit}
                        </span>
                        <span className="session__finish">{finishText(shot, unitSystem)}</span>
                        <span className="session__when">{whenText(shot)}</span>
                      </button>
                    </li>
                  );
                })}
              </ul>
              <Pager pages={pages}>
                <button type="button" className="page__button" onClick={() => setPickingClub(true)}>
                  {listClub === null ? t('session.allClubs') : getClubName(listClub)}
                </button>
              </Pager>
            </>
          )}
        </section>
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
