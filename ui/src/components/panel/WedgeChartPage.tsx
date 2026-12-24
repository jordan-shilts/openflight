import { useState } from 'react';
import type { PracticeRecord } from '../../services/practiceRecords';
import { getClubLabel, getClubName } from '../../data/clubs';
import { useI18n } from '../../i18n/useI18n';
import { usePracticePageStore } from '../../stores/usePracticePageStore';
import { usePracticeStore } from '../../stores/usePracticeStore';
import type { UnitSystem } from '../../utils/units';
import { formatDistance, getDistanceUnit } from '../../utils/units';
import { InfoButton } from './InfoButton';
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
import { useOwner } from '../../stores/useAccessStore';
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

/** Balls hit so far of the three a square needs. */
function BallDots({ count }: { count: number }) {
  return (
    <span className="wedge__dots" aria-hidden="true">
      {Array.from({ length: FILL_BALLS }, (_, index) => (
        <i key={index} className={index < count ? 'wedge__dot wedge__dot--hit' : 'wedge__dot'} />
      ))}
    </span>
  );
}

/** Every filled number on one line, with the widest gap between two of them marked. */
function GapLine({ chart, unitSystem }: { chart: SquareSummary[]; unitSystem: UnitSystem }) {
  const { t } = useI18n();
  const hole = widestHole(chart);
  if (!hole) {
    return (
      <div className="wedge__gap">
        <strong>{t('wedge.widest')}</strong>
        <span className="page__note">{t('wedge.gapLater')}</span>
      </div>
    );
  }
  const carries = chart.flatMap(({ filled, median }) => (filled && median !== null ? [median] : []));
  const low = Math.min(...carries);
  const span = Math.max(...carries) - low || 1;
  const at = (yards: number) => `${((yards - low) / span) * 100}%`;
  const shown = (yards: number) => formatDistance(yards, unitSystem, 0);
  // From the two numbers on the squares, so the sum is right on screen.
  const width = Number(shown(hole.to.median)) - Number(shown(hole.from.median));
  return (
    <div className="wedge__gap">
      <strong>
        {t('wedge.widest')} {width} {getDistanceUnit(unitSystem)}
      </strong>
      <span className="page__note">
        {t('wedge.gapEnds', {
          from: `${squareName(hole.from.square)} ${shown(hole.from.median)}`,
          to: `${squareName(hole.to.square)} ${shown(hole.to.median)}`,
        })}
      </span>
      <span className="wedge__line" aria-hidden="true">
        <span
          className={width > WIDE_HOLE ? 'wedge__hole wedge__hole--wide' : 'wedge__hole'}
          style={{ left: at(hole.from.median), right: `calc(100% - ${at(hole.to.median)})` }}
        />
        {carries.map((carry, index) => (
          <i key={index} style={{ left: at(carry) }} />
        ))}
      </span>
    </div>
  );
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
  const owner = useOwner();
  const chosen = chart.find((entry) => isSameSquare(entry.square, square));

  const range = (entry: SquareSummary) =>
    entry.low === null || entry.high === null
      ? ''
      : t('wedge.range', {
          low: formatDistance(entry.low, unitSystem, 0),
          high: formatDistance(entry.high, unitSystem, 0),
        });
  const progress = (entry: SquareSummary) => t('wedge.ballsOf', { count: entry.count, total: FILL_BALLS });

  const ballsText = ({ count }: SquareSummary) =>
    count > RECENT_BALLS ? t('wedge.latest', { recent: RECENT_BALLS, count }) : t('wedge.balls', { count });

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
                {entry.median === null ? null : (
                  <span className="page__number wedge__carry">{formatDistance(entry.median, unitSystem, 0)}</span>
                )}
                {entry.filled ? <small>{range(entry)}</small> : <BallDots count={entry.count} />}
              </button>
            )),
        ])}
      </div>

      <div className="practice__side">
        <div className="practice__head">
          <h3 className="page__title">{name}</h3>
          <InfoButton title={t('wedge.title')}>{t('wedge.about', { recent: RECENT_BALLS })}</InfoButton>
        </div>
        <div className="wedge__chosen">
          {chosen && chosen.median !== null ? (
            <>
              <span className="page__number">{formatDistance(chosen.median, unitSystem, 0)}</span>
              <span>
                {getDistanceUnit(unitSystem)} {t('wedge.middleCarry')}
                <small>
                  {chosen.filled ? `${range(chosen)}, ${ballsText(chosen)}` : <BallDots count={chosen.count} />}
                </small>
              </span>
            </>
          ) : (
            <BallDots count={0} />
          )}
        </div>
        {asking ? (
          <>
            <p className="practice__question">
              {asking === 'last' && last
                ? t('wedge.askLast', { carry: distanceText(last.carry, unitSystem) })
                : t('wedge.askAll', { square: name })}
            </p>
            <div className="practice__buttons">
              <button type="button" className="page__button page__button--primary" onClick={takeOut}>
                {asking === 'last' ? t('wedge.takeOut') : t('wedge.startAgain')}
              </button>
              <button type="button" className="page__button" onClick={() => setAsking(null)}>
                {t('wedge.keep')}
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="practice__buttons">
              <button
                type="button"
                className="page__button page__button--primary practice__start"
                disabled={blocked !== null}
                onClick={onHit}
              >
                {t('wedge.hit', { square: name })}
              </button>
            </div>
            {last && owner ? (
              <div className="practice__buttons">
                <button type="button" className="page__button wedge__out" onClick={() => setAsking('last')}>
                  {t('wedge.removeLast')}
                </button>
                <button type="button" className="page__button" onClick={() => setAsking('all')}>
                  {t('wedge.startAgain')}
                </button>
              </div>
            ) : null}
          </>
        )}
        {blocked ? <p className="practice__alert">{blocked}</p> : null}
        <PracticeNotes waiting={waiting} refused={refused} loadFailed={loadFailed} />
        <GapLine chart={chart} unitSystem={unitSystem} />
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
