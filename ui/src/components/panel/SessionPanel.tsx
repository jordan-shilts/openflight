import { useMemo, useState } from 'react';
import { inBagOrder } from '../../data/clubs';
import { t } from '../../i18n';
import { useI18n } from '../../i18n/useI18n';
import type { PracticeRecord } from '../../services/practiceRecords';
import { useUnitPreference } from '../../state/useUnitPreference';
import type { CameraReplay, Shot } from '../../types/shot';
import { filterShotsByProfile, isSwingSpeedShot } from '../../types/shot';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, formatSpeed, getDistanceUnit, getSpeedUnit } from '../../utils/units';
import { hitToday } from './allShots';
import { ESTIMATED, sessionRecap, talliedRows, withoutChips, type BagRow } from './bag';
import { ClubTiles, type ClubTile } from './ClubTiles';
import { DispersionChart } from './DispersionChart';
import { InfoButton } from './InfoButton';
import { LandingPicture } from './LandingPicture';
import { usePhone } from '../../utils/phone';
import { PhoneClubPills } from '../phone/PhoneClubPills';
import { PhoneShotList, type PhoneColumn } from '../phone/PhoneShotList';
import { PanelAction } from './PanelAction';
import { PanelHeader } from './PanelHeader';
import { SessionShots } from './SessionShots';
import { clubCounts, finishYards, leftOutReasons, whyNoFinish } from './shotWords';
import { Sheet } from './Sheet';
import { ShotSheet } from './ShotSheet';
import { distancesOnly, fullSwingPool, landings, partSwings, sortShots, type Player } from './shotPool';
import { sideShort, sideText } from './shotReadout';
import { clubLabel, clubName, shotCell } from './shotTable';
import { MIN_USUAL_SHOTS } from './usualRange';
import './SessionPanel.css';

interface SessionPanelProps {
  /** Every shot, from `allShots`. */
  shots: Shot[];
  profileId: string;
  profileName: string;
  /** The clubs this player carries; null shows every club they hit. */
  bag?: string[] | null;
  practiceRecords: PracticeRecord[];
  /** Left out where nothing can be deleted: the private website. */
  onDeleteShot?: (shot: Shot) => void;
  onReplay: (replay: CameraReplay) => void;
  /** Open on a sheet; for tests, which cannot tap. */
  initialSheet?: string | null;
  /** Open on the clubs instead of the list; for tests. */
  initialClubs?: boolean;
}

interface UsualCarry {
  yards: number;
  /** Too few launches were read, so guessed ones are in it. */
  estimated: boolean;
}

/** Each club's usual carry by the Bag's own rules, so the two pages never disagree about the same balls. */
function usualCarries(player: Player, shots: Shot[], records: PracticeRecord[]): Map<string, UsualCarry> {
  return new Map(
    talliedRows(withoutChips(sortShots(player, shots, [], records))).flatMap(
      ({ club, carry, estimatedCarry }): Array<[string, UsualCarry]> => {
        const yards = carry?.median ?? estimatedCarry;
        return yards === null ? [] : [[club, { yards, estimated: carry === null }]];
      }
    )
  );
}

/** Any other sheet is the shot with this timestamp. */
const RECAP = 'recap';

function Reasons({ reasons }: { reasons: Array<[string, number]> }) {
  return (
    <dl className="session__reasons">
      {reasons.map(([reason, count]) => (
        <div key={reason}>
          <dt>{reason}</dt>
          <dd className="page__number">{count}</dd>
        </div>
      ))}
    </dl>
  );
}

/** One club in a word, its number and its picture; without a club, what is missing to name one. */
function RecapCard({ title, row, detail }: { title: string; row: BagRow | null; detail: string }) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const spots = row ? landings(row.shots) : [];
  return (
    <section className="session-recap__card">
      <div>
        <h3>{title}</h3>
        {row ? <strong className="page__number">{clubLabel(row.club)}</strong> : null}
        <p>{detail}</p>
      </div>
      {row && spots.length > 0 ? (
        <DispersionChart
          bare
          landings={spots}
          unitSystem={unitSystem}
          ariaLabel={t('bag.patternLabel', { club: clubName(row.club), count: spots.length })}
        />
      ) : null}
    </section>
  );
}

function RecapSheet({
  count,
  recap,
  partSwingCount,
  onClose,
}: {
  count: number;
  recap: ReturnType<typeof sessionRecap>;
  partSwingCount: number;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const { steadiest, compared, workOn, directionsRead, shortSwings } = recap;
  const needed = MIN_USUAL_SHOTS;
  const leftOut = [
    shortSwings > 0 ? t('session.shortSwings', { count: shortSwings }) : null,
    partSwingCount > 0 ? t('session.partSwings', { count: partSwingCount }) : null,
  ].filter(Boolean);
  return (
    <Sheet title={t('session.count', { count })} onClose={onClose}>
      <div className="session-recap">
        <RecapCard
          title={t('session.steadiest')}
          row={steadiest}
          detail={
            steadiest?.carry
              ? t('session.steadiestDetail', {
                  distance: formatDistance(steadiest.carry.high - steadiest.carry.low, unitSystem),
                  unit: getDistanceUnit(unitSystem),
                })
              : t(compared ? 'session.steadiestLoose' : 'session.steadiestNone', { needed })
          }
        />
        <RecapCard
          title={t('session.workOn')}
          row={workOn}
          detail={
            workOn
              ? t('session.workOnDetail', { side: sideText(workOn.side ?? 0, unitSystem) })
              : t(directionsRead ? 'session.workOnStraight' : 'session.workOnNone', { needed })
          }
        />
      </div>
      <div className="session-sheet__actions">
        <PanelAction onClick={onClose}>{t('session.keepHitting')}</PanelAction>
        <p className="page__note">{leftOut.join(' · ')}</p>
        <InfoButton title={t('session.count', { count })}>
          <p>{t('session.recapRules')}</p>
          <p>{t('session.nothingCleared')}</p>
        </InfoButton>
      </div>
    </Sheet>
  );
}

/** What stands beside the club on a phone; a reason for no number takes the place of the number. */
function phoneColumns(unitSystem: UnitSystem): PhoneColumn[] {
  return [
    {
      id: 'ball_speed',
      label: t('shots.colBall'),
      unit: getSpeedUnit(unitSystem),
      cell: (shot) =>
        isSwingSpeedShot(shot)
          ? { ...shotCell('club_speed', shot, unitSystem), note: t('shots.swing') }
          : { ...shotCell('ball_speed', shot, unitSystem), note: null },
    },
    {
      id: 'side',
      label: t('shots.colSide'),
      unit: getDistanceUnit(unitSystem),
      cell: (shot) => {
        const side = finishYards(shot);
        return side === null
          ? { text: null, note: whyNoFinish(shot) }
          : { text: sideShort(side, unitSystem), note: null };
      },
    },
    {
      id: 'carry',
      label: t('shots.colCarry'),
      unit: getDistanceUnit(unitSystem),
      lead: true,
      // An uncertain speed makes the carry a guess, and a swing has none.
      cell: (shot) =>
        isSwingSpeedShot(shot) || shot.ball_speed_source === 'unsure'
          ? { text: null, note: '–' }
          : shotCell('carry', shot, unitSystem),
    },
  ];
}

/** Everything this player hit today, club by club, with a recap at the end; every saved ball is a tap away. */
export function SessionPanel({
  shots,
  profileId,
  profileName,
  bag = null,
  practiceRecords,
  onDeleteShot,
  onReplay,
  initialSheet = null,
  initialClubs = false,
}: SessionPanelProps) {
  const { t } = useI18n();
  const phone = usePhone();
  const { unitSystem } = useUnitPreference();
  /** Null shows every club. */
  const [pickedClub, setPickedClub] = useState<string | null>(null);
  /** The clubs as tiles, or the balls as a list. */
  const [showClubs, setShowClubs] = useState(initialClubs);
  /** Null until picked: today's balls, or all of them when there are none today. */
  const [pickedAll, setPickedAll] = useState<boolean | null>(null);
  const [sheet, setSheet] = useState<string | null>(initialSheet);
  const [selected, setSelected] = useState<string | null>(initialSheet);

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

  /** Both views start from every club, so neither is ever a dead end. */
  const showView = (clubs: boolean) => {
    setShowClubs(clubs);
    setPickedClub(null);
  };
  const scopes =
    saved.length > 0 ? (
      <div className="segments session__scope" role="group" aria-label={t('session.scope')}>
        <button type="button" className="page__button" aria-pressed={!showAll} onClick={() => setPickedAll(false)}>
          {t('session.today')} <small>{today.length}</small>
        </button>
        <button type="button" className="page__button" aria-pressed={showAll} onClick={() => setPickedAll(true)}>
          {t('session.allShots')} <small>{saved.length}</small>
        </button>
      </div>
    ) : null;

  if (everyBall.length === 0) {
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

  // The picture and its numbers are always of the balls in the list beside them.
  const club = listClub ?? (counts.size === 1 ? everyBall[0].club : null);
  const title = club === null ? t('session.allClubs') : clubName(club);
  const sorted = sortShots(player, everyBall, []);
  const usual = usualCarries(player, everyBall, practiceRecords);
  const ofClub = sorted.filter((shot) => club === null || shot.club === club);
  const pool = ofClub.flatMap(({ values }) => values ?? []);
  const spots = landings(pool);
  const distances = distancesOnly(ofClub);
  const drawn = spots.length + distances.length;
  const total = balls.length;
  const carry = club === null ? undefined : usual.get(club);
  const speeds = pool.flatMap((shot) => shot.ball_speed ?? []);
  const leftOut = leftOutReasons(balls.map(({ shot }) => shot));
  const open = everyBall.findIndex((shot) => shot.timestamp === sheet);
  const fullSwings = sheet === RECAP ? fullSwingPool(player, today, [], practiceRecords) : null;
  const close = () => setSheet(null);
  const ballCount = (count: number) => `${count}\u00a0${t(count === 1 ? 'session.ball' : 'session.balls')}`;
  // Balls hit with a club that is not in the bag are in the list.
  const carried = inBagOrder(counts.keys()).filter((id) => bag === null || bag.includes(id));
  const clubRows = (carried.length > 0 ? carried : inBagOrder(counts.keys())).map((id) => ({
    id,
    count: ballCount(counts.get(id) ?? 0),
    carry: usual.get(id),
  }));
  const everyClub: ClubTile = {
    id: null,
    name: t('session.everyClub'),
    label: `${t('session.allClubs')}, ${ballCount(everyBall.length)}`,
    value: null,
  };
  const clubTiles = clubRows.map(({ id, count, carry: usually }): ClubTile => {
    const distance = usually ? formatDistance(usually.yards, unitSystem) : null;
    return {
      id,
      name: clubLabel(id),
      label: [
        clubName(id),
        distance && `${distance} ${getDistanceUnit(unitSystem)}`,
        usually?.estimated && t('shot.estimated'),
        count,
      ]
        .filter(Boolean)
        .join(', '),
      value: distance && (usually?.estimated ? `${ESTIMATED}${distance}` : distance),
      count,
    };
  });

  const openShot = (shot: Shot) => {
    setSelected(shot.timestamp);
    setSheet(shot.timestamp);
  };
  const finishButton = (
    <button type="button" className="page__button page__button--primary" onClick={() => setSheet(RECAP)}>
      {t('session.finish')}
    </button>
  );
  const picture = (
    <section className="picture-page__picture" aria-label={title}>
      <div className="session__facts">
        <div className="session__fact">
          <h2 className="page__title">{title}</h2>
          <strong className="page__number">{total}</strong>{' '}
          <span>{t(total === 1 ? 'session.ball' : 'session.balls')}</span>
        </div>
        {!carry ? null : (
          <div className="session__fact">
            <span>{t('session.middleCarry')}</span>
            <strong className="page__number">
              {carry.estimated ? ESTIMATED : ''}
              {formatDistance(carry.yards, unitSystem)}
            </strong>{' '}
            <span>{getDistanceUnit(unitSystem)}</span>
          </div>
        )}
        {speeds.length === 0 ? null : (
          <div className="session__fact">
            <span>{t('session.bestBall')}</span>
            <strong className="page__number">{formatSpeed(Math.max(...speeds), unitSystem, 1)}</strong>{' '}
            <span>{getSpeedUnit(unitSystem)}</span>
          </div>
        )}
        {spots.length < total || carry?.estimated ? (
          <InfoButton title={t('session.leftOutTitle')}>
            {drawn > 0 && drawn < total ? <p>{t('session.patternShown', { count: drawn, total })}</p> : null}
            {distances.length > 0 ? <p>{t('session.hollowBalls')}</p> : null}
            {carry?.estimated ? <p>{t('bag.estimatedKey')}</p> : null}
            <Reasons reasons={leftOut} />
          </InfoButton>
        ) : null}
      </div>
      <div className="session__picture">
        {drawn > 0 ? (
          <LandingPicture
            landings={spots}
            distances={distances}
            selectedKey={selected}
            unitSystem={unitSystem}
            ariaLabel={
              club === null
                ? `${title}, ${t('session.patternShown', { count: drawn, total })}`
                : t('bag.patternLabel', { club: title, count: drawn })
            }
            mixed={club === null}
          />
        ) : (
          <div className="page__no-pattern">
            <p>{t('session.noPattern')}</p>
          </div>
        )}
      </div>
    </section>
  );
  const sheets = (
    <>
      {open >= 0 ? (
        <ShotSheet
          key={sheet}
          shot={everyBall[open]}
          number={open + 1}
          partSwing={partSwings(practiceRecords).hasShot(everyBall[open])}
          onReplay={onReplay}
          onClose={close}
          onDelete={
            onDeleteShot &&
            (() => {
              onDeleteShot(everyBall[open]);
              close();
            })
          }
        />
      ) : null}
      {fullSwings ? (
        <RecapSheet
          count={today.length}
          recap={sessionRecap(fullSwings.pool)}
          partSwingCount={fullSwings.partSwingCount}
          onClose={close}
        />
      ) : null}
    </>
  );

  if (phone) {
    return (
      <div className="panel phone-page phone-session">
        <PanelHeader title={t('nav.session')} subtitle={profileName} actions={finishButton} />
        <div className="phone-page__scroll phone-session__body">
          <div className="phone-session__top">
            {scopes}
            <PhoneClubPills
              tiles={[everyClub, ...clubTiles]}
              selected={listClub}
              onSelect={setPickedClub}
              ariaLabel={t('stats.filterByClub')}
            />
            {picture}
          </div>
          <PhoneShotList
            key={`${showAll} ${listClub}`}
            rows={balls}
            columns={phoneColumns(unitSystem)}
            ariaLabel={t('session.listLabel')}
            byDay
            selected={selected}
            onOpen={openShot}
          />
        </div>
        {sheets}
      </div>
    );
  }

  return (
    <div className="panel">
      <div className="picture-page">
        {picture}
        <section className="picture-page__side">
          <div className="session__top">
            {scopes}
            {finishButton}
          </div>
          <div className="session__views">
            <div className="segments session__scope" role="group" aria-label={t('session.view')}>
              <button type="button" className="page__button" aria-pressed={showClubs} onClick={() => showView(true)}>
                {t('session.clubs')}
              </button>
              <button type="button" className="page__button" aria-pressed={!showClubs} onClick={() => showView(false)}>
                {t('nav.shots')}
              </button>
            </div>
            {listClub === null ? null : (
              <button type="button" className="page__button session__back" onClick={() => showView(true)}>
                <span aria-hidden="true">‹</span> {t('session.allClubs')}
              </button>
            )}
          </div>
          {showClubs ? (
            <ClubTiles
              tiles={clubTiles}
              selected={null}
              onSelect={(id) => {
                setPickedClub(id);
                setShowClubs(false);
              }}
              ariaLabel={t('stats.filterByClub')}
              columns={4}
              maxRows={4}
            />
          ) : (
            <SessionShots key={`${showAll} ${listClub}`} rows={balls} selected={selected} onOpen={openShot} />
          )}
        </section>
      </div>

      {sheets}
    </div>
  );
}
