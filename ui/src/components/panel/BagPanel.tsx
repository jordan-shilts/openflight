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
import { bagGaps, bagScale, talliedRows, withoutChips, type BagRow, type ClubPair, type TalliedRow } from './bag';
import { leftOutText, otherPlayers, tallyShots, type Tally } from './bagTally';
import { ClubTiles, type ClubTile } from './ClubTiles';
import { EmptyState } from './EmptyState';
import { LandingPicture } from './LandingPicture';
import { PanelAction } from './PanelAction';
import { PanelHeader } from './PanelHeader';
import { Sheet } from './Sheet';
import { landings, sortShots } from './shotPool';
import { sideText } from './shotReadout';
import { useShortScreen } from './usePages';
import { MIN_USUAL_SHOTS } from './usualRange';
import './BagPanel.css';

interface BagPanelProps {
  shots: Shot[];
  profileId: string;
  profileName: string;
  /** Shots stored in earlier sessions. */
  history: HistoryRow[];
  historyStatus: 'loading' | 'ready' | 'failed';
  practiceRecords: PracticeRecord[];
  onRetryHistory: () => void;
  /** Open on the sheet that says what was counted; for tests, which cannot tap. */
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
    return <p className="page__note">{t('bag.noGaps', { needed: MIN_USUAL_SHOTS })}</p>;
  }
  return (
    <>
      {widest ? <p className="bag__gap-sentence">{t('bag.widestGap', words(widest))}</p> : null}
      {overlap ? (
        <p className="page__note">
          {t(Math.abs(shownGap(overlap, unitSystem)) < 5 ? 'bag.overlap' : 'bag.reversed', words(overlap))}
        </p>
      ) : null}
    </>
  );
}

/** The picked club's distance, spread and side: the three numbers over its picture. */
function ClubFacts({ row, unitSystem }: { row: TalliedRow; unitSystem: UnitSystem }) {
  const { t } = useI18n();
  const unit = getDistanceUnit(unitSystem);
  return (
    <div className="picture-facts">
      <div>
        <h2 className="page__title">{getClubName(row.club)}</h2>
        {row.carry ? (
          <span className="picture-facts__main">
            <strong className="page__number">{formatDistance(row.carry.median, unitSystem)}</strong> {unit}
          </span>
        ) : null}
      </div>
      {row.carry ? (
        <dl>
          <div>
            <dt>{t('bag.eightOfTen')}</dt>
            <dd>
              {t('bag.range', {
                low: formatDistance(row.carry.low, unitSystem),
                high: formatDistance(row.carry.high, unitSystem),
                unit,
              })}
            </dd>
          </div>
          {row.side !== null ? (
            <div>
              <dt>{t('bag.middleFinish')}</dt>
              <dd>{sideText(row.side, unitSystem)}</dd>
            </div>
          ) : null}
        </dl>
      ) : (
        <p className="page__note">
          {row.estimatedCarry === null
            ? t('bag.tooFew', { needed: MIN_USUAL_SHOTS })
            : t('bag.estimatedCarry', { distance: formatDistance(row.estimatedCarry, unitSystem), unit })}
        </p>
      )}
    </div>
  );
}

function tallyLine(tally: Tally, t: ReturnType<typeof useI18n>['t']): string {
  const out = tally.hit - tally.counted;
  return out === 0
    ? t('bag.tallyAll', { hit: tally.hit })
    : t('bag.tally', { hit: tally.hit, counted: tally.counted, out });
}

/** What the numbers are made of: for this club, for the bag, and what other players have. */
function CountedSheet({
  row,
  tally,
  others,
  unitSystem,
  onClose,
}: {
  row: TalliedRow;
  tally: Tally;
  others: Array<{ name: string; count: number }>;
  unitSystem: UnitSystem;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const spots = landings(row.shots).length;
  return (
    <Sheet title={tallyLine(tally, t)} onClose={onClose}>
      <div className="bag__counted">
        {tally.hit > tally.counted ? <p>{t('bag.leftOut', { reasons: leftOutText(tally, t) })}</p> : null}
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
      <div className="session-sheet__actions">
        <PanelAction onClick={onClose}>{t('session.close')}</PanelAction>
      </div>
    </Sheet>
  );
}

/** How far each club goes, where the bag has holes, and each club's landing pattern. */
export function BagPanel({
  shots,
  profileId,
  profileName,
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
  const [sheetOpen, setSheetOpen] = useState(initialSheet);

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
  const rows = useMemo(() => talliedRows(hits, lastOnly), [hits, lastOnly]);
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
  const tally = tallyShots(hits);
  const others = otherPlayers({ id: profileId, name: profileName }, history);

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
            </>
          ) : null}
        </EmptyState>
      </div>
    );
  }

  const tile = (row: TalliedRow): ClubTile => {
    const { club, carry, count, estimatedCarry, tally: clubTally } = row;
    const base = { id: club, name: getClubLabel(club) };
    const name = getClubName(club);
    if (carry) {
      const median = formatDistance(carry.median, unitSystem);
      return {
        ...base,
        label: t('bag.rowLabel', { club: name, median, unit }),
        value: median,
        bar: (
          <span className="club-tile__track">
            <span
              className="club-tile__band"
              style={{ left: `${at(carry.low)}%`, width: `${at(carry.high) - at(carry.low)}%` }}
            />
            <span className="club-tile__tick" style={{ left: `${at(carry.median)}%` }} />
          </span>
        ),
      };
    }
    if (estimatedCarry !== null) {
      const distance = formatDistance(estimatedCarry, unitSystem);
      return {
        ...base,
        label: `${name}. ${t('bag.aboutEstimated', { distance, unit, count: clubTally.hit })}`,
        value: distance,
        note: t('shot.estimated'),
      };
    }
    const out = clubTally.hit - clubTally.counted;
    const soFar = t('bag.soFar', { count, needed: MIN_USUAL_SHOTS });
    return {
      ...base,
      label: `${name}. ${out > 0 ? `${soFar}, ${t('bag.outCount', { count: out })}` : soFar}`,
      value: null,
      note: t('bag.fewShort', { count, needed: MIN_USUAL_SHOTS }),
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
            <p className="page__no-pattern">{t('bag.noDirections')}</p>
          )}
          <div className="picture-page__foot">
            <div className="picture-page__foot-text">
              {historyStatus === 'failed' ? (
                failed
              ) : historyStatus === 'loading' ? (
                <p className="page__note">{t('bag.loading')}</p>
              ) : (
                <GapSentences rows={rows} unitSystem={unitSystem} />
              )}
            </div>
          </div>
        </section>
        <section className="picture-page__side bag__side">
          <div className="switch-row" role="group" aria-label={t('bag.whichShots')}>
            <button type="button" className="page__button" aria-pressed={!lastOnly} onClick={() => setLastOnly(false)}>
              {t('bag.allShots')}
            </button>
            <button type="button" className="page__button" aria-pressed={lastOnly} onClick={() => setLastOnly(true)}>
              {t('bag.lastTen')}
            </button>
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
          <button type="button" className="page__button bag__tally" onClick={() => setSheetOpen(true)}>
            {tallyLine(tally, t)}
          </button>
        </section>
      </div>
      {sheetOpen ? (
        <CountedSheet
          row={selected}
          tally={tally}
          others={others}
          unitSystem={unitSystem}
          onClose={() => setSheetOpen(false)}
        />
      ) : null}
    </div>
  );
}
