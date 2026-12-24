import { Fragment, useMemo, useRef, useState, type CSSProperties } from 'react';
import { getClubLabel, getClubName } from '../../data/clubs';
import { useDragScroll } from '../../hooks/useDragScroll';
import { useI18n } from '../../i18n/useI18n';
import type { PracticeRecord } from '../../services/practiceRecords';
import type { HistoryRow } from '../../services/shotHistory';
import { useUnitPreference } from '../../state/useUnitPreference';
import type { Shot } from '../../types/shot';
import { filterShotsByProfile } from '../../types/shot';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, formatSpeed, getDistanceUnit, getSpeedUnit } from '../../utils/units';
import { bagGaps, bagScale, talliedRows, type BagRow, type ClubPair, type TalliedRow } from './bag';
import { BagTally } from './BagTally';
import { leftOutText, otherPlayers, tallyShots } from './bagTally';
import { DispersionChart } from './DispersionChart';
import { PanelHeader } from './PanelHeader';
import { landings, sortShots } from './shotPool';
import { sideText } from './shotReadout';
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
    longer: getClubName(pair.longer.club),
    shorter: getClubName(pair.shorter.club),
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

function ClubDetail({ row, unitSystem }: { row: TalliedRow; unitSystem: UnitSystem }) {
  const { t } = useI18n();
  const unit = getDistanceUnit(unitSystem);
  const spots = landings(row.shots);
  const name = getClubName(row.club);
  return (
    <section className="bag__detail" aria-label={name}>
      <h2 className="page__title">{name}</h2>
      {row.carry ? (
        <dl className="page__facts">
          <dt>{t('bag.medianCarry')}</dt>
          <dd>
            {formatDistance(row.carry.median, unitSystem)} {unit}
          </dd>
          <dt>{t('bag.eightOfTen')}</dt>
          <dd>
            {t('bag.range', {
              low: formatDistance(row.carry.low, unitSystem),
              high: formatDistance(row.carry.high, unitSystem),
              unit,
            })}
          </dd>
          {row.side !== null ? (
            <>
              <dt>{t('bag.middleFinish')}</dt>
              <dd>{sideText(row.side, unitSystem)}</dd>
            </>
          ) : null}
        </dl>
      ) : (
        <p className="page__note">
          {row.estimatedCarry === null
            ? t('bag.tooFew', { needed: MIN_USUAL_SHOTS })
            : t('bag.estimatedCarry', { distance: formatDistance(row.estimatedCarry, unitSystem), unit })}
        </p>
      )}
      {row.ballSpeed ? (
        <dl className="page__facts">
          <dt>{t('bag.medianSpeed')}</dt>
          <dd>
            {formatSpeed(row.ballSpeed.median, unitSystem, 0)} {getSpeedUnit(unitSystem)}
          </dd>
        </dl>
      ) : null}
      <p className="page__note">
        {t('bag.counted', { count: row.count })}
        {row.tally.hit > row.tally.counted ? ` ${t('bag.leftOut', { reasons: leftOutText(row.tally, t) })}` : null}
        {spots.length > 0 && spots.length < row.count ? ` ${t('bag.directionsRead', { count: spots.length })}` : null}
      </p>
      {spots.length > 0 ? (
        <DispersionChart
          landings={spots}
          unitSystem={unitSystem}
          ariaLabel={t('bag.patternLabel', { club: name, count: spots.length })}
        />
      ) : (
        <p className="page__no-pattern">{t('bag.noDirections')}</p>
      )}
    </section>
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
}: BagPanelProps) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const [lastOnly, setLastOnly] = useState(false);
  const [pickedClub, setPickedClub] = useState<string | null>(null);
  const pageRef = useRef<HTMLDivElement>(null);
  const dragScroll = useDragScroll(pageRef);

  const hits = useMemo(
    () =>
      sortShots({ id: profileId, name: profileName }, filterShotsByProfile(shots, profileId), history, practiceRecords),
    [shots, profileId, profileName, history, practiceRecords]
  );
  const rows = useMemo(() => talliedRows(hits, lastOnly), [hits, lastOnly]);
  const { widest } = bagGaps(rows);
  const at = bagScale(rows);
  const mostHit = rows.reduce<TalliedRow | undefined>(
    (best, row) => (best && best.count >= row.count ? best : row),
    undefined
  );
  const selected = rows.find((row) => row.club === pickedClub) ?? mostHit;

  const fewText = ({ count, tally, estimatedCarry }: TalliedRow) => {
    if (estimatedCarry !== null) {
      return t('bag.aboutEstimated', {
        distance: formatDistance(estimatedCarry, unitSystem),
        unit: getDistanceUnit(unitSystem),
        count: tally.hit,
      });
    }
    const out = tally.hit - tally.counted;
    const soFar = t('bag.soFar', { count, needed: MIN_USUAL_SHOTS });
    return out > 0 ? `${soFar}, ${t('bag.outCount', { count: out })}` : soFar;
  };

  const failed =
    historyStatus === 'failed' ? (
      <div className="page__row">
        <p className="page__note page__note--warn" role="status">
          {t('bag.historyFailed')}
        </p>
        <button type="button" className="page__button" onClick={onRetryHistory}>
          {t('replay.tryAgain')}
        </button>
      </div>
    ) : null;
  const rules = (
    <BagTally tally={tallyShots(hits)} others={otherPlayers({ id: profileId, name: profileName }, history)} />
  );

  if (!profileId || !selected) {
    const state = !profileId ? 'noPlayer' : historyStatus === 'loading' ? 'loading' : 'empty';
    return (
      <div className="panel">
        <PanelHeader title={t('nav.bag')} subtitle={profileName} />
        <div className="panel__body panel__body--empty page__empty">
          <span className="panel__empty-title">{t(`bag.${state}`)}</span>
          <span className="panel__empty-detail">
            {t(state === 'noPlayer' ? 'bag.noPlayerDetail' : 'bag.emptyDetail')}
          </span>
          {profileId ? (
            <>
              {failed}
              {rules}
            </>
          ) : null}
        </div>
      </div>
    );
  }

  return (
    <div className="panel">
      <PanelHeader title={t('nav.bag')} subtitle={profileName} />
      <div className="panel__body page" ref={pageRef} {...dragScroll}>
        <div className="page__row">
          <div className="page__row" role="group" aria-label={t('bag.whichShots')}>
            <button type="button" className="page__button" aria-pressed={lastOnly} onClick={() => setLastOnly(true)}>
              {t('bag.lastTen')}
            </button>
            <button type="button" className="page__button" aria-pressed={!lastOnly} onClick={() => setLastOnly(false)}>
              {t('bag.allShots')}
            </button>
          </div>
          <div className="bag__gaps">
            <GapSentences rows={rows} unitSystem={unitSystem} />
          </div>
        </div>
        {failed}
        {historyStatus === 'loading' ? <p className="page__note">{t('bag.loading')}</p> : null}

        {/* The detail follows its club in the page, so a phone opens it right there; a kiosk lifts it to the side. */}
        <div className="bag__grid" style={{ '--bag-rows': rows.length * 2 } as CSSProperties}>
          {rows.map((row) => {
            const { carry } = row;
            const holeAbove = widest?.shorter === row ? widest : null;
            return (
              <Fragment key={row.club}>
                {holeAbove?.longer.carry && carry ? (
                  <div className="bag__hole" aria-hidden="true">
                    <span className="bag__track">
                      <span
                        className="bag__hole-span"
                        style={{
                          left: `${at(carry.median)}%`,
                          width: `${at(holeAbove.longer.carry.median) - at(carry.median)}%`,
                        }}
                      />
                    </span>
                    <span>{shownGap(holeAbove, unitSystem)}</span>
                  </div>
                ) : null}
                <button
                  type="button"
                  className="bag__club"
                  aria-pressed={row === selected}
                  aria-label={
                    carry
                      ? t('bag.rowLabel', {
                          club: getClubName(row.club),
                          median: formatDistance(carry.median, unitSystem),
                          unit: getDistanceUnit(unitSystem),
                        })
                      : `${getClubName(row.club)}. ${fewText(row)}`
                  }
                  onClick={() => setPickedClub(row.club)}
                >
                  <span className="bag__name">{getClubLabel(row.club)}</span>
                  {carry ? (
                    <>
                      <span className="bag__track">
                        <span
                          className="bag__band"
                          style={{ left: `${at(carry.low)}%`, width: `${at(carry.high) - at(carry.low)}%` }}
                        />
                        <span className="bag__tick" style={{ left: `${at(carry.median)}%` }} />
                      </span>
                      <span className="page__number bag__median">{formatDistance(carry.median, unitSystem)}</span>
                    </>
                  ) : (
                    <span className="bag__few">{fewText(row)}</span>
                  )}
                </button>
                {row === selected ? <ClubDetail row={row} unitSystem={unitSystem} /> : null}
              </Fragment>
            );
          })}
        </div>
        {rules}
      </div>
    </div>
  );
}
