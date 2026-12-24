import { useMemo, useState } from 'react';
import { getClubLabel, getClubName } from '../../data/clubs';
import { useI18n } from '../../i18n/useI18n';
import type { PracticeRecord } from '../../services/practiceRecords';
import type { HistoryRow } from '../../services/shotHistory';
import { useUnitPreference } from '../../state/useUnitPreference';
import type { Shot } from '../../types/shot';
import { filterShotsByProfile } from '../../types/shot';
import { usePhone } from '../../utils/phone';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, formatSpeed, getDistanceUnit, getSpeedUnit } from '../../utils/units';
import { BagEditor } from './BagEditor';
import { bagGaps, bagScale, talliedRows, withoutChips, type BagRow, type ClubPair, type TalliedRow } from './bag';
import { leftOutText, otherPlayers, tallyShots, type Tally } from './bagTally';
import { ClubTiles, type ClubTile } from './ClubTiles';
import { EmptyState } from './EmptyState';
import { InfoButton } from './InfoButton';
import { LandingPicture } from './LandingPicture';
import { NO_VALUE } from './liveMetrics';
import { PanelHeader } from './PanelHeader';
import { landings, sortShots } from './shotPool';
import { sideText } from './shotReadout';
import { useShortScreen } from './usePages';
import { MIN_USUAL_SHOTS } from './usualRange';
import './BagPanel.css';

const PUTTER = 'putter';
/** Goes before a carry worked out from guessed launches, so it never passes for a measured one. */
const ESTIMATED = '~';

interface BagPanelProps {
  shots: Shot[];
  profileId: string;
  profileName: string;
  /** The clubs this player carries; null when they never said, which shows every club they hit. */
  bag?: string[] | null;
  /** Left out where the bag cannot be changed: a friend's phone, or the website. */
  onSaveBag?: (clubs: string[]) => void;
  /** Shots stored in earlier sessions. */
  history: HistoryRow[];
  historyStatus: 'loading' | 'ready' | 'failed';
  practiceRecords: PracticeRecord[];
  onRetryHistory: () => void;
  /** Open on the page's notes; for tests, which cannot tap. */
  initialSheet?: boolean;
}

/** The gap as the rounded numbers on screen have it, so the two always agree. */
function shownGap({ longer, shorter }: ClubPair, unitSystem: UnitSystem): number {
  const shown = (row: BagRow) => Number(formatDistance(row.carry?.median ?? 0, unitSystem));
  return shown(longer) - shown(shorter);
}

function GapSentences({ rows, unitSystem }: { rows: BagRow[]; unitSystem: UnitSystem }) {
  const { t } = useI18n();
  const { widest, overlap } = bagGaps(rows);
  const words = (pair: ClubPair) => ({
    distance: Math.abs(shownGap(pair, unitSystem)),
    unit: getDistanceUnit(unitSystem),
    longer: getClubLabel(pair.longer.club),
    shorter: getClubLabel(pair.shorter.club),
  });
  if (!widest && !overlap) {
    return <p>{t('bag.noGaps', { needed: MIN_USUAL_SHOTS })}</p>;
  }
  return (
    <>
      {widest ? <p>{t('bag.widestGap', words(widest))}</p> : null}
      {overlap ? (
        <p>{t(Math.abs(shownGap(overlap, unitSystem)) < 5 ? 'bag.overlap' : 'bag.reversed', words(overlap))}</p>
      ) : null}
    </>
  );
}

/** The picked club's distance, and where eight of ten land and the middle one finishes. */
function ClubFacts({ row, unitSystem }: { row: TalliedRow; unitSystem: UnitSystem }) {
  const { t } = useI18n();
  const unit = getDistanceUnit(unitSystem);
  const carry = row.carry?.median ?? row.estimatedCarry;
  return (
    <div className="picture-facts">
      <div>
        <h2 className="page__title">{getClubName(row.club)}</h2>
        {carry !== null ? (
          <span className="picture-facts__main">
            <strong className="page__number">
              {row.carry ? '' : ESTIMATED}
              {formatDistance(carry, unitSystem)}
            </strong>{' '}
            {unit}
          </span>
        ) : null}
      </div>
      {row.carry ? (
        <div className="bag__spread">
          <span>
            {t('bag.range', {
              low: formatDistance(row.carry.low, unitSystem),
              high: formatDistance(row.carry.high, unitSystem),
              unit,
            })}
          </span>
          {row.side !== null ? <span>{sideText(row.side, unitSystem)}</span> : null}
        </div>
      ) : carry === null ? (
        <p className="page__note">
          {row.club === PUTTER ? t('bag.putter') : t('bag.soFar', { count: row.count, needed: MIN_USUAL_SHOTS })}
        </p>
      ) : null}
    </div>
  );
}

function tallyLine(tally: Tally, t: ReturnType<typeof useI18n>['t']): string {
  const out = tally.hit - tally.counted;
  return out === 0
    ? t('bag.tallyAll', { hit: tally.hit })
    : t('bag.tally', { hit: tally.hit, counted: tally.counted, out });
}

/** What the page's "i" says: the gaps, and what the numbers are made of. */
function BagNotes({
  rows,
  row,
  tally,
  others,
  unitSystem,
}: {
  rows: TalliedRow[];
  row: TalliedRow;
  tally: Tally;
  others: Array<{ name: string; count: number }>;
  unitSystem: UnitSystem;
}) {
  const { t } = useI18n();
  const spots = landings(row.shots).length;
  return (
    <div className="bag__counted">
      <GapSentences rows={rows} unitSystem={unitSystem} />
      {rows.some(({ estimatedCarry }) => estimatedCarry !== null) ? <p>{t('bag.estimatedKey')}</p> : null}
      <p>
        {tallyLine(tally, t)}
        {tally.hit > tally.counted ? ` ${t('bag.leftOut', { reasons: leftOutText(tally, t) })}` : null}
      </p>
      <h3 className="page__title">{getClubName(row.club)}</h3>
      <p>
        {t('bag.counted', { count: row.count })}
        {row.tally.hit > row.tally.counted ? ` ${t('bag.leftOut', { reasons: leftOutText(row.tally, t) })}` : null}
        {spots > 0 && spots < row.count ? ` ${t('bag.directionsRead', { count: spots })}` : null}
      </p>
      <dl className="page__facts">
        {row.carry ? (
          <>
            <dt>{t('bag.medianCarry')}</dt>
            <dd>
              {formatDistance(row.carry.median, unitSystem)} {getDistanceUnit(unitSystem)}
            </dd>
          </>
        ) : null}
        {row.ballSpeed ? (
          <>
            <dt>{t('bag.medianSpeed')}</dt>
            <dd>
              {formatSpeed(row.ballSpeed.median, unitSystem, 0)} {getSpeedUnit(unitSystem)}
            </dd>
          </>
        ) : null}
      </dl>
      {others.length > 0 ? (
        <p>
          {t('bag.otherPlayers', {
            players: others.map(({ name, count }) => `${name || t('bag.nobody')} ${count}`).join(', '),
          })}
        </p>
      ) : null}
    </div>
  );
}

/** How far each club in the player's bag goes, and where the picked one lands. */
export function BagPanel({
  shots,
  profileId,
  profileName,
  bag = null,
  onSaveBag,
  history,
  historyStatus,
  practiceRecords,
  onRetryHistory,
  initialSheet = false,
}: BagPanelProps) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const phone = usePhone();
  const short = useShortScreen();
  const [lastOnly, setLastOnly] = useState(false);
  const [pickedClub, setPickedClub] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);

  const hits = useMemo(
    () =>
      withoutChips(
        sortShots(
          { id: profileId, name: profileName },
          filterShotsByProfile(shots, profileId),
          history,
          practiceRecords
        )
      ),
    [shots, profileId, profileName, history, practiceRecords]
  );
  const rows = useMemo(() => talliedRows(hits, lastOnly, bag), [hits, lastOnly, bag]);
  const at = bagScale(rows);
  const mostHit = rows.reduce<TalliedRow | undefined>(
    (best, row) => (best && best.count >= row.count ? best : row),
    undefined
  );
  const selected = rows.find((row) => row.club === pickedClub) ?? mostHit;
  const unit = getDistanceUnit(unitSystem);

  const failed = (
    <div className="page__row">
      <p className="page__note page__note--warn" role="status">
        {t('bag.historyFailed')}
      </p>
      <button type="button" className="page__button" onClick={onRetryHistory}>
        {t('replay.tryAgain')}
      </button>
    </div>
  );
  const tally = tallyShots(hits, bag);
  const others = otherPlayers({ id: profileId, name: profileName }, history);

  const editButton = onSaveBag ? (
    <button
      type="button"
      className="page__button"
      aria-label={t('bag.editFor', { name: profileName })}
      onClick={() => setEditing(true)}
    >
      {t('bag.edit')}
    </button>
  ) : null;
  const editor =
    editing && onSaveBag ? (
      <BagEditor
        playerName={profileName}
        // Without a bag yet, the clubs already hit are the best guess.
        clubs={bag ?? [...rows.map(({ club }) => club), PUTTER]}
        onSave={onSaveBag}
        onClose={() => setEditing(false)}
      />
    ) : null;

  if (!profileId || !selected) {
    const state = !profileId ? 'noPlayer' : historyStatus === 'loading' ? 'loading' : 'empty';
    return (
      <div className="panel">
        <PanelHeader title={t('nav.bag')} subtitle={profileName} />
        <EmptyState
          icon={profileId ? 'bag' : 'profiles'}
          title={t(`bag.${state}`)}
          detail={state === 'loading' ? undefined : t(state === 'noPlayer' ? 'bag.noPlayerDetail' : 'bag.emptyDetail')}
        >
          {profileId ? (
            <>
              {historyStatus === 'failed' ? failed : null}
              {tally.hit > 0 ? (
                <p className="page__note">
                  {tallyLine(tally, t)} {t('bag.leftOut', { reasons: leftOutText(tally, t) })}
                </p>
              ) : null}
              {others.length > 0 ? (
                <p className="page__note">
                  {t('bag.otherPlayers', {
                    players: others.map(({ name, count }) => `${name || t('bag.nobody')} ${count}`).join(', '),
                  })}
                </p>
              ) : null}
              {editButton}
            </>
          ) : null}
        </EmptyState>
        {editor}
      </div>
    );
  }

  const tile = ({ club, carry, count, estimatedCarry, tally: clubTally }: TalliedRow): ClubTile => {
    const base = { id: club, name: getClubLabel(club) };
    const name = getClubName(club);
    if (carry) {
      const median = formatDistance(carry.median, unitSystem);
      return {
        ...base,
        label: t('bag.rowLabel', { club: name, median, unit }),
        value: median,
        // Only the phone's long rows have room to compare the clubs on one scale.
        bar: phone ? (
          <span className="club-tile__track">
            <span
              className="club-tile__band"
              style={{ left: `${at(carry.low)}%`, width: `${at(carry.high) - at(carry.low)}%` }}
            />
            <span className="club-tile__tick" style={{ left: `${at(carry.median)}%` }} />
          </span>
        ) : null,
      };
    }
    if (estimatedCarry !== null) {
      const distance = formatDistance(estimatedCarry, unitSystem);
      return {
        ...base,
        label: `${name}. ${t('bag.aboutEstimated', { distance, unit, count: clubTally.hit })}`,
        value: `${ESTIMATED}${distance}`,
      };
    }
    const out = clubTally.hit - clubTally.counted;
    const soFar = t('bag.soFar', { count, needed: MIN_USUAL_SHOTS });
    return {
      ...base,
      label: `${name}. ${club === PUTTER ? t('bag.putter') : out > 0 ? `${soFar}, ${t('bag.outCount', { count: out })}` : soFar}`,
      value: NO_VALUE,
    };
  };

  const spots = landings(selected.shots);
  const name = getClubName(selected.club);

  return (
    <div className="panel">
      {phone ? <PanelHeader title={t('nav.bag')} subtitle={profileName} /> : null}
      <div className="picture-page">
        <section className="picture-page__picture" aria-label={name}>
          <ClubFacts row={selected} unitSystem={unitSystem} />
          {spots.length > 0 ? (
            <LandingPicture
              landings={spots}
              unitSystem={unitSystem}
              ariaLabel={t('bag.patternLabel', { club: name, count: spots.length })}
            />
          ) : (
            <p className="page__no-pattern">{selected.count > 0 ? t('bag.noDirections') : null}</p>
          )}
          {historyStatus === 'ready' ? null : (
            <div className="picture-page__foot">
              {historyStatus === 'failed' ? failed : <p className="page__note">{t('bag.loading')}</p>}
            </div>
          )}
        </section>
        <section className="picture-page__side bag__side">
          <div className="bag__top">
            {phone ? null : <h2 className="page__title bag__player">{profileName}</h2>}
            <div className="segments" role="group" aria-label={t('bag.whichShots')}>
              <button
                type="button"
                className="page__button"
                aria-pressed={!lastOnly}
                onClick={() => setLastOnly(false)}
              >
                {t('bag.allShots')}
              </button>
              <button type="button" className="page__button" aria-pressed={lastOnly} onClick={() => setLastOnly(true)}>
                {t('bag.lastTen')}
              </button>
            </div>
            {editButton}
            <InfoButton title={t('nav.bag')} initialOpen={initialSheet}>
              <BagNotes rows={rows} row={selected} tally={tally} others={others} unitSystem={unitSystem} />
            </InfoButton>
          </div>
          <ClubTiles
            tiles={rows.map(tile)}
            selected={selected.club}
            onSelect={setPickedClub}
            ariaLabel={t('nav.bag')}
            // A phone lists them all, each distance on the same scale.
            columns={phone ? 1 : short ? 4 : 3}
            maxRows={phone ? rows.length : short ? 4 : 5}
          />
        </section>
      </div>
      {editor}
    </div>
  );
}
