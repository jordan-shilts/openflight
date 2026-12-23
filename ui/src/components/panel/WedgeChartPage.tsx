import { useState } from 'react';
import type { PracticeRecord } from '../../services/practiceRecords';
import { getClubLabel, getClubName } from '../../data/clubs';
import { useI18n } from '../../i18n/useI18n';
import { usePracticePageStore } from '../../stores/usePracticePageStore';
import { usePracticeStore } from '../../stores/usePracticeStore';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, getDistanceUnit } from '../../utils/units';
import { PracticeNotes } from './PracticeNotes';
import type { PracticePageProps } from './practicePages';
import { distanceText, squareName, SWING_LABELS } from './practiceText';
import {
  FILL_BALLS,
  isSameSquare,
  RECENT_BALLS,
  squareBalls,
  SWINGS,
  WEDGES,
  wedgeChart,
  widestHole,
  type Square,
  type SquareSummary,
} from './wedgeChart';
import { startWedgeDrill } from './wedgeDrill';

/** A gap this wide, in yards or metres, is worth naming. */
const WIDE_HOLE = 10;

interface WedgeChartProps {
  records: PracticeRecord[];
  unitSystem: UnitSystem;
  square: Square;
  onChooseSquare: (square: Square) => void;
  /** Why no drill can start now, or null when one can. */
  blocked: string | null;
  onHit: () => void;
  /** Saves a `wedge_reset` for the chosen square: one ball taken out, or all of them. */
  onTakeOut: (ballId: string | null) => void;
  waiting?: number;
  refused?: number;
  loadFailed?: boolean;
  /** Opens a question at once, for tests. */
  asking?: 'last' | 'all' | null;
}

function holeText(chart: SquareSummary[], unitSystem: UnitSystem, t: ReturnType<typeof useI18n>['t']): string {
  const hole = widestHole(chart);
  if (!hole) return t('wedge.holeNeedsTwo');
  const low = formatDistance(hole.from.median, unitSystem, 0);
  const high = formatDistance(hole.to.median, unitSystem, 0);
  const unit = getDistanceUnit(unitSystem);
  if (Number(high) - Number(low) <= WIDE_HOLE) return t('wedge.noHole', { distance: WIDE_HOLE, unit });
  return t('wedge.hole', {
    low,
    high,
    unit,
    from: squareName(hole.from.square),
    to: squareName(hole.to.square),
  });
}

/** Three wedges and the pitching wedge by three swings: the middle carry of each. */
export function WedgeChart({
  records,
  unitSystem,
  square,
  onChooseSquare,
  blocked,
  onHit,
  onTakeOut,
  waiting = 0,
  refused = 0,
  loadFailed = false,
  asking: askingAtFirst = null,
}: WedgeChartProps) {
  const { t } = useI18n();
  const [asking, setAsking] = useState(askingAtFirst);
  const chart = wedgeChart(records);
  const name = squareName(square);
  const balls = squareBalls(records, square);
  const last = balls.at(-1);
  const chosen = chart.find((entry) => isSameSquare(entry.square, square));

  const range = (entry: SquareSummary) =>
    entry.low === null || entry.high === null
      ? ''
      : t('wedge.range', {
          low: formatDistance(entry.low, unitSystem, 0),
          high: formatDistance(entry.high, unitSystem, 0),
        });
  const progress = (entry: SquareSummary) => t('wedge.ballsOf', { count: entry.count, total: FILL_BALLS });

  const takeOut = () => {
    onTakeOut(asking === 'last' && last ? last.id : null);
    setAsking(null);
  };

  return (
    <div className="page__columns wedge">
      <div className="wedge__grid" role="group" aria-label={t('wedge.title')}>
        <span className="wedge__head">{getDistanceUnit(unitSystem)}</span>
        {SWINGS.map((swing) => (
          <span key={swing} className="wedge__head">
            {t(SWING_LABELS[swing])}
          </span>
        ))}
        {WEDGES.map((club) => [
          <span key={club} className="wedge__club" title={getClubName(club)}>
            {getClubLabel(club)}
          </span>,
          ...chart
            .filter((entry) => entry.square.club === club)
            .map((entry) => (
              <button
                key={`${club}-${entry.square.swing}`}
                type="button"
                className={`wedge__square${entry.filled ? ' wedge__square--filled' : ''}`}
                aria-pressed={isSameSquare(entry.square, square)}
                aria-label={[
                  squareName(entry.square),
                  entry.median === null ? null : distanceText(entry.median, unitSystem),
                  entry.filled ? range(entry) : progress(entry),
                ]
                  .filter((part) => part !== null)
                  .join(', ')}
                onClick={() => {
                  setAsking(null);
                  onChooseSquare(entry.square);
                }}
              >
                <span className="page__number wedge__carry">
                  {entry.median === null ? '–' : formatDistance(entry.median, unitSystem, 0)}
                </span>
                <small>{entry.filled ? range(entry) : progress(entry)}</small>
              </button>
            )),
        ])}
      </div>

      <div className="practice__side">
        <h3 className="page__title">{name}</h3>
        <p className="page__note">
          {chosen && chosen.median !== null
            ? [
                t('wedge.middle', { carry: distanceText(chosen.median, unitSystem) }),
                chosen.filled ? null : t('wedge.needsMore', { count: FILL_BALLS - chosen.count }),
                chosen.count > RECENT_BALLS
                  ? t('wedge.latestOf', { recent: RECENT_BALLS, count: chosen.count })
                  : chosen.filled
                    ? t('wedge.fromBalls', { count: chosen.count })
                    : null,
              ]
                .filter((part) => part !== null)
                .join(' ')
            : t('wedge.empty')}
        </p>
        {asking ? (
          <>
            <p className="practice__question">
              {asking === 'last' && last
                ? t('wedge.askLast', { square: name, carry: distanceText(last.carry, unitSystem) })
                : t('wedge.askAll', { square: name })}
            </p>
            <div className="page__row">
              <button type="button" className="page__button page__button--primary" onClick={takeOut}>
                {asking === 'last' ? t('wedge.takeOut') : t('wedge.startAgainConfirm')}
              </button>
              <button type="button" className="page__button" onClick={() => setAsking(null)}>
                {t('wedge.keep')}
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="page__row">
              <button
                type="button"
                className="page__button page__button--primary practice__start"
                disabled={blocked !== null}
                onClick={onHit}
              >
                {t('wedge.hit', { square: name })}
              </button>
            </div>
            {last ? (
              <div className="page__row">
                <button type="button" className="page__button" onClick={() => setAsking('last')}>
                  {t('wedge.removeLast')}
                </button>
                <button type="button" className="page__button" onClick={() => setAsking('all')}>
                  {t('wedge.startAgain')}
                </button>
              </div>
            ) : null}
          </>
        )}
        {blocked ? <p className="page__note">{blocked}</p> : null}
        <p className="practice__fact">{holeText(chart, unitSystem, t)}</p>
        <PracticeNotes waiting={waiting} refused={refused} loadFailed={loadFailed} />
      </div>
    </div>
  );
}

export function WedgeChartPage({
  profileId,
  records,
  unitSystem,
  blocked,
  waiting,
  refused,
  loadFailed,
  onShowShot,
  onShowPractice,
  onSelectClub,
}: PracticePageProps) {
  const square = usePracticePageStore((state) => state.square);
  const setSquare = usePracticePageStore((state) => state.setSquare);

  const hit = () => {
    onSelectClub(square.club);
    startWedgeDrill({
      profileId,
      square,
      onEnd: () => {
        usePracticePageStore.getState().open('wedge');
        onShowPractice();
      },
    });
    onShowShot();
  };

  return (
    <WedgeChart
      records={records}
      unitSystem={unitSystem}
      square={square}
      onChooseSquare={setSquare}
      blocked={blocked}
      onHit={hit}
      onTakeOut={(ballId) => {
        void usePracticeStore
          .getState()
          .add(profileId, 'wedge_reset', ballId === null ? { ...square } : { ...square, removes: ballId });
      }}
      waiting={waiting}
      refused={refused}
      loadFailed={loadFailed}
    />
  );
}
