import { useMemo, useRef, useState, type ReactNode } from 'react';
import type { HistoryRow } from '../../services/shotHistory';
import type { Shot } from '../../types/shot';
import { hasMeasuredStartLine, isPuttShot } from '../../types/shot';
import { useDrillStore, type Drill } from '../../stores/useDrillStore';
import { usePracticeStore } from '../../stores/usePracticeStore';
import { t as translate } from '../../i18n';
import { useI18n } from '../../i18n/useI18n';
import type { UnitSystem } from '../../utils/units';
import { usePhone } from '../../utils/phone';
import { formatDistance, formatSpeed } from '../../utils/units';
import { DrillBanner } from './DrillBanner';
import { FlightCard } from './FlightCard';
import { RangeScene } from './RangeScene';
import {
  finishSentence,
  heroStatId,
  isLoose,
  shotSentence,
  shotStats,
  specialSentence,
  usualValue,
  type ShotStat,
} from './shotReadout';
import { partSwings } from './shotPool';
import { SWAP_PAUSE_MS, useStatOrder, withHero } from './statOrder';
import { averageBar, rangeBar, usualRanges, type UsualMetricId, type UsualRange } from './usualRange';
import { whyCareful, whyMissing } from './whyMissing';
import './ShotView.css';

interface ShotViewProps {
  shot: Shot;
  earlierShots: Shot[];
  /** Shots stored in earlier sessions, for the usual ranges. */
  history: HistoryRow[];
  /** Play the flight once on mount; otherwise draw it landed. */
  animate: boolean;
  unitSystem: UnitSystem;
  selectedMetricId: string | null;
  onSelectMetric?: (id: string) => void;
  /** One number across the whole screen, to read from the ball. Kept by the parent, so it outlasts a shot. */
  bigNumber: boolean;
  onBigNumberChange?: (big: boolean) => void;
  /** The flight seen from straight above instead of from behind the ball. Kept by the parent too. */
  fromAbove?: boolean;
  onFromAboveChange?: (above: boolean) => void;
  /** Omit to read `useDrillStore`; pass it in tests, where SSR keeps the store's first state. */
  drill?: Drill | null;
  /** Ready, measuring and warning lines, kept in view over the full screen number. */
  statusBanner?: ReactNode;
  /** A later swing gave no shot (yet), so this one is marked as the last, not the new one. */
  old?: boolean;
}

function formatUsual(id: UsualMetricId, value: number, unitSystem: UnitSystem): string {
  if (id === 'carry') return formatDistance(value, unitSystem, 0);
  if (id === 'ball_speed' || id === 'club_speed') return formatSpeed(value, unitSystem, 0);
  if (id === 'launch_v') return `${value.toFixed(1)}°`;
  const side = value.toFixed(1);
  if (Number(side) === 0) return '0.0°';
  return `${Math.abs(value).toFixed(1)}${translate(value > 0 ? 'shot.degreesRight' : 'shot.degreesLeft')}`;
}

/** The average in words, for a screen reader: "117.2" or "17.1°". */
function formatAverage(id: UsualMetricId, value: number, unitSystem: UnitSystem): string {
  if (id === 'carry') return formatDistance(value, unitSystem, 0);
  return id === 'launch_v' ? `${value.toFixed(1)}°` : formatSpeed(value, unitSystem, 1);
}

interface UsualBarProps {
  id: UsualMetricId;
  range: UsualRange;
  value: number;
  unitSystem: UnitSystem;
}

/** The band eight of ten shots fall in, with this one marked on it. */
function UsualBar({ id, range, value, unitSystem }: UsualBarProps) {
  const { t } = useI18n();
  const bar = rangeBar(range, value);
  return (
    <span className="shot-view__usual">
      <span className="shot-view__sr">
        {t('shot.usualRange', {
          low: formatUsual(id, range.low, unitSystem),
          high: formatUsual(id, range.high, unitSystem),
        })}
      </span>
      <span className="shot-view__usual-band" style={{ left: `${bar.left}%`, width: `${bar.width}%` }} />
      <span className="shot-view__usual-mark" style={{ left: `${bar.mark}%` }} />
    </span>
  );
}

/** The big screen's bar: the player's average in its middle, the usual range around it and a dot for this shot. */
function AverageSlider({ id, range, value, unitSystem }: Omit<UsualBarProps, 'value'> & { value: number | null }) {
  const { t } = useI18n();
  const bar = averageBar(range, value);
  return (
    <span className="shot-view__average">
      <span className="shot-view__sr">{`${t('metric.average')} ${formatAverage(id, range.average, unitSystem)}`}</span>
      <span className="shot-view__average-band" style={{ left: `${bar.left}%`, width: `${bar.width}%` }} />
      {bar.mark === null ? null : <span className="shot-view__average-dot" style={{ left: `${bar.mark}%` }} />}
    </span>
  );
}

/** Spin's "6,100" needs smaller digits than "145" to fit the same spot. */
const LONG_NUMBER_CHARS = 5;

/** Marks something that says why when it is tapped. */
function InfoMark() {
  return (
    <svg className="shot-view__info" viewBox="0 0 16 16" aria-hidden="true">
      <path d="M8 1.5a6.5 6.5 0 1 1 0 13 6.5 6.5 0 0 1 0-13M8 7.2v4M8 4.6v.2" />
    </svg>
  );
}

/**
 * Outlined digits on a phone and faint ones on the big screen mean the number was not measured
 * closely enough to trust. The big screen's spin is solid all the same: it is worked out from the club on every shot, and says so beside it.
 */
function digitsClass(stat: ShotStat, phone: boolean, unsure: boolean): string {
  const long = (stat.value?.length ?? 0) >= LONG_NUMBER_CHARS;
  return [
    'shot-view__digits',
    phone && isLoose(stat.provenance) && 'shot-view__digits--outlined',
    !phone && (unsure || (isLoose(stat.provenance) && stat.id !== 'spin')) && 'shot-view__digits--faint',
    long && 'shot-view__digits--long',
  ]
    .filter(Boolean)
    .join(' ');
}

/** The latest shot as one big number over the range, with the rest beneath it. */
export function ShotView({
  shot,
  earlierShots,
  history,
  animate,
  unitSystem,
  selectedMetricId,
  onSelectMetric,
  bigNumber,
  onBigNumberChange,
  fromAbove = false,
  onFromAboveChange,
  drill: drillProp,
  statusBanner,
  old = false,
}: ShotViewProps) {
  const storeDrill = useDrillStore((state) => state.drill);
  const drill = drillProp !== undefined ? drillProp : storeDrill;
  const drillStatus = drill?.describe();
  // Also while a drill waits for the next ball: its target is out, and this shot was for another.
  const isOld = old || Boolean(drillStatus?.waiting);
  const { t, locale } = useI18n();
  /** A phone keeps bars and a sentence; the big screen has the averages in a column of their own. */
  const phone = usePhone() !== null;
  const [replays, setReplays] = useState(0);
  /** The big screen's one open reason: a stat's id, or 'shot' for the whole unsure hit. */
  const [asked, setAsked] = useState<string | null>(null);
  const ask = (id: string) => setAsked(asked === id ? null : id);
  // An enriched shot can get its trajectory after mounting; play it when it lands.
  const [mountedWithoutTrajectory] = useState(() => !shot.trajectory);

  const sameClub = useMemo(
    () => earlierShots.filter((earlier) => earlier.club === shot.club),
    [earlierShots, shot.club]
  );
  const practiceRecords = usePracticeStore((state) => state.records);
  const ranges = useMemo(() => {
    const part = partSwings(practiceRecords);
    return usualRanges(
      shot,
      earlierShots.filter((earlier) => !part.hasShot(earlier)),
      history.filter((row) => !part.hasRow(row))
    );
  }, [shot, earlierShots, history, practiceRecords]);
  // t() is a stable import, so the language has to be named as an input.
  // eslint-disable-next-line react-hooks/exhaustive-deps -- see above
  const stats = useMemo(() => shotStats(shot, unitSystem), [shot, unitSystem, locale]);

  const unsure = shot.ball_speed_source === 'unsure';
  const pinned = stats.get(heroStatId(stats, selectedMetricId));
  // Only the ball's speed is sure to be there on a hit that was hardly read.
  const hero = unsure && !phone && pinned?.value === null ? stats.get('ball_speed') : pinned;
  const savedOrder = useStatOrder((state) => state.order);
  const order = hero ? withHero(savedOrder, hero.id) : savedOrder;
  const swappedAt = useRef(-Infinity);
  const swapIn = (id: string, now: number) => {
    if (onSelectMetric && now - swappedAt.current >= SWAP_PAUSE_MS) {
      swappedAt.current = now;
      useStatOrder.setState({ order: withHero(order, id) });
      onSelectMetric(id);
    }
  };
  const strip = order.flatMap((id) => {
    const stat = stats.get(id);
    return stat && id !== hero?.id ? [stat] : [];
  });
  const showFlight = !unsure && !isPuttShot(shot);
  const canReplay = showFlight && (shot.trajectory?.points.length ?? 0) >= 2;
  // From above, a flight nobody read the direction of would be a straight line that says nothing.
  // A drill's question may be about the height, and it leaves the picture too low to look down on.
  const canTurn = canReplay && !drillStatus?.choices && (hasMeasuredStartLine(shot) || shot.spin_axis_deg !== null);
  const above = fromAbove && canTurn;

  if (!hero) {
    return null;
  }

  const inWords = unsure && (phone || bigNumber);
  const readable = !inWords && hero.value !== null;
  const words = unsure ? t('shot.unsureTitle') : t('shot.notRead');
  const missing = whyMissing(hero.id, shot);
  const careful = phone ? null : whyCareful(hero.id, shot);
  // Only what makes a number less than it looks is worth a word on the big screen.
  const named = phone || (hero.provenance !== 'measured' && hero.provenance !== 'calculated');
  /** This shot against the player's average; a guess has no dot, since it says nothing about the swing. */
  const averageSlider = (stat: ShotStat) => {
    const id = stat.id as UsualMetricId;
    const range = ranges[id];
    // Left and right have no more or less to slide along.
    if (phone || unsure || !range || id === 'launch_h') return null;
    const value = stat.value === null || isLoose(stat.provenance) ? null : usualValue(id, shot);
    return <AverageSlider id={id} range={range} value={value} unitSystem={unitSystem} />;
  };
  const caption = (number: string | null = null) => (
    <span className="shot-view__caption">
      {isOld ? <span className="shot-view__last">{t('shot.last')}</span> : null}
      {number ? <span>{number}</span> : null}
      <span>{readable ? `${hero.unit} ${hero.label.toLocaleLowerCase()}`.trim() : inWords ? null : hero.label}</span>
      {readable && unsure ? (
        <span className="shot-view__unsure">
          <span>{t('shot.unsure')}</span>
          <InfoMark />
        </span>
      ) : readable && hero.provenance && named ? (
        <span className="shot-view__provenance">
          {[t(`shot.${hero.provenance}`), isLoose(hero.provenance) ? missing : null].filter(Boolean).join(' · ')}
        </span>
      ) : null}
      {readable && !unsure && careful ? <span className="shot-view__provenance">{careful}</span> : null}
      {/* A number in the row says when asked why it is missing; the big one says it here. */}
      {!phone && !readable && !unsure && missing ? <span className="shot-view__provenance">{missing}</span> : null}
      {number === null ? averageSlider(hero) : null}
    </span>
  );
  const heroNumber = readable ? (
    <span className={digitsClass(hero, phone, unsure)}>{hero.value}</span>
  ) : (
    <span className="shot-view__words">{words}</span>
  );

  const replayButton = (
    <button type="button" className="shot-view__replay" onClick={() => setReplays((count) => count + 1)}>
      <svg className="shot-view__replay-icon" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M19 12a7 7 0 1 1-2.2-5.1M19 3.5V8h-4.5" />
      </svg>
      <span className="shot-view__replay-label">{t('shot.replayFlight')}</span>
    </button>
  );
  const turn = () => onFromAboveChange?.(!above);
  const turnButton = (
    <button type="button" className="shot-view__replay shot-view__turn" aria-pressed={above} onClick={turn}>
      <svg className="shot-view__replay-icon" viewBox="0 0 24 24" aria-hidden="true">
        {above ? (
          <path d="M3 18h18M4 18C8 4 15 4 19 14" />
        ) : (
          <path d="M12 21V4M12 21C12 14 9 9 5 6M12 21c0-7 3-12 7-15" />
        )}
      </svg>
      <span className="shot-view__replay-label">{t('shot.fromAbove')}</span>
    </button>
  );
  const banner = drill ? <DrillBanner drill={drill} /> : null;
  // Two shots can read the same; the number says that a new one came.
  const shotNumber = shot.shot_number == null ? null : t('shot.number', { number: shot.shot_number });
  const drillWords = drill?.sentence?.(shot);
  const finish = drillWords ?? finishSentence(shot, unitSystem);
  const sentence = drillWords ?? (phone ? shotSentence(shot, ranges, unitSystem) : specialSentence(shot, unitSystem));
  /** On the big screen an unsure hit gives its reason when it is tapped, not in place of the numbers. */
  const askWhole = unsure && !phone;
  const bannerRow = Boolean(drillStatus?.choices);

  return (
    <div className={`shot-view${isOld ? ' shot-view--old' : ''}`}>
      {bannerRow ? banner : null}
      <div className="shot-view__field">
        <div className="shot-view__scene">
          <RangeScene
            key={replays}
            shot={shot}
            earlierShots={sameClub}
            showFlight={showFlight}
            animate={animate || mountedWithoutTrajectory || replays > 0}
            unitSystem={unitSystem}
            fromAbove={above}
            targetYards={drill?.targetYards}
            old={isOld}
          />
          {/* The same as the small button by the landing angle, which has the name. */}
          {canTurn ? (
            <button type="button" className="shot-view__turn-area" tabIndex={-1} aria-hidden="true" onClick={turn} />
          ) : null}
          {bannerRow ? null : banner}
          {canReplay ? (
            <FlightCard shot={shot}>
              {canTurn ? turnButton : null}
              {replayButton}
            </FlightCard>
          ) : null}
        </div>
        {askWhole && asked === 'shot' ? (
          <p className="shot-view__reason" role="status">
            {sentence}
          </p>
        ) : null}
        <div className="shot-view__stack">
          <div className="shot-view__hero">
            <button
              type="button"
              className="shot-view__big"
              onClick={() => (askWhole ? ask('shot') : onBigNumberChange?.(true))}
              aria-expanded={askWhole ? asked === 'shot' : undefined}
              title={askWhole ? t('metric.unsure') : t('shot.showBig', { metric: hero.label })}
            >
              {heroNumber}
              {caption()}
            </button>
            {sentence && !askWhole ? <p className="shot-view__sentence">{sentence}</p> : null}
          </div>
          <div className="shot-view__strip">
            {strip.map((stat) => {
              const id = stat.id as UsualMetricId;
              const range = ranges[id];
              const loose = stat.value === null || isLoose(stat.provenance);
              const why = loose ? (whyMissing(stat.id, shot) ?? stat.note) : whyCareful(stat.id, shot);
              const value = phone && range && !unsure && !isLoose(stat.provenance) ? usualValue(id, shot) : null;
              // On the big screen a tap on a dash says why; a number goes to the big spot, which does.
              const explains = !phone && stat.value === null && Boolean(why);
              const shownWhy = phone || asked === stat.id;
              return (
                <button
                  key={stat.id}
                  type="button"
                  className="shot-view__stat"
                  aria-expanded={explains ? asked === stat.id : undefined}
                  onClick={(event) => (explains ? ask(stat.id) : swapIn(stat.id, event.timeStamp))}
                >
                  <span className="shot-view__label">
                    {stat.label}
                    {stat.value !== null && isLoose(stat.provenance) && !askWhole ? (
                      <em>{t(`shot.${stat.provenance}`)}</em>
                    ) : null}
                    {!phone && why && (stat.value === null || !loose) ? <InfoMark /> : null}
                  </span>
                  {stat.value === null ? (
                    <span className="shot-view__none" aria-hidden="true">
                      –
                    </span>
                  ) : (
                    <span className="shot-view__value">
                      <span className={digitsClass(stat, phone, unsure)}>{stat.value}</span>
                      <span className="shot-view__unit">{stat.unit}</span>
                    </span>
                  )}
                  {averageSlider(stat)}
                  {why ? <span className={shownWhy ? 'shot-view__why' : 'shot-view__sr'}>{why}</span> : null}
                  {range && value !== null ? (
                    <UsualBar id={id} range={range} value={value} unitSystem={unitSystem} />
                  ) : null}
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {bigNumber ? (
        <div className="shot-view__room">
          {statusBanner}
          {drill ? <DrillBanner drill={drill} /> : null}
          <button
            type="button"
            className="shot-view__room-number"
            onClick={() => onBigNumberChange?.(false)}
            title={t('shot.closeBig')}
          >
            {heroNumber}
            {caption(shotNumber)}
            {finish ? <span className="shot-view__finish">{finish}</span> : null}
          </button>
        </div>
      ) : null}
    </div>
  );
}
