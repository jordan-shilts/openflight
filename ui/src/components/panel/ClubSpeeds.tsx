import type { CSSProperties, ReactNode } from 'react';
import { CLEAN_SMASH, getClubName } from '../../data/clubs';
import { useI18n } from '../../i18n/useI18n';
import { useUnitPreference } from '../../state/useUnitPreference';
import type { Shot } from '../../types/shot';
import { convertSpeedFromMph, formatSpeed, getSpeedUnit, type UnitSystem } from '../../utils/units';
import { NO_VALUE } from './liveMetrics';
import { isFullSwing, MIN_USUAL_SHOTS, usualRanges, type UsualRange } from './usualRange';
import { whyMissing } from './whyMissing';
import './ClubSpeeds.css';

const LAST_SPEEDS = 10;
/** The slowest bar still stands this high, in percent; the numbers on them carry the truth. */
const LOWEST_BAR = 30;

type FaceShape = 'wood' | 'putter' | 'iron';

function faceShape(clubId: string): FaceShape {
  if (clubId === 'putter') return 'putter';
  if (clubId === 'driver' || clubId.endsWith('-wood') || clubId.endsWith('-hybrid')) return 'wood';
  return 'iron';
}

const OUTLINES: Record<FaceShape, string> = {
  wood: 'M62,44 C66,26 146,24 154,42 C160,62 152,90 138,94 L76,94 C62,90 58,66 62,44 Z',
  putter: 'M50,58 L160,58 L160,86 L50,86 Z',
  iron: 'M60,48 L152,30 C160,30 162,36 160,44 L152,92 L66,94 C58,94 54,88 56,80 Z',
};

/** The head coming through, with its trail. */
function ClubPicture({ clubId }: { clubId: string }) {
  const shape = faceShape(clubId);
  return (
    <svg viewBox="0 22 200 80" className="club-speeds__svg">
      <path d="M6,48 H42 M20,64 H46 M6,80 H42" className="club-speeds__trail" />
      <path d={OUTLINES[shape]} className="club-panel__outline" />
      {shape === 'iron'
        ? [54, 63, 72, 81].map((y) => (
            <line key={y} x1="70" y1={y} x2="146" y2={y - 5} className="club-panel__groove" />
          ))
        : null}
      <circle cx="184" cy="78" r="9" className="club-panel__ball" />
    </svg>
  );
}

/** The ball on its way. */
function BallPicture() {
  return (
    <svg viewBox="0 16 180 86" className="club-speeds__svg">
      <path d="M10,98 Q70,86 124,52" className="club-speeds__flight" />
      <path d="M52,66 L94,44 M70,94 L118,72" className="club-speeds__trail" />
      <circle cx="146" cy="40" r="20" className="club-panel__ball" />
      {[
        [139, 33],
        [150, 30],
        [146, 41],
        [156, 42],
        [137, 45],
        [148, 51],
      ].map(([x, y]) => (
        <circle key={`${x}-${y}`} cx={x} cy={y} r="1.8" className="club-speeds__dimple" />
      ))}
    </svg>
  );
}

const DIAL = { x: 100, y: 100, r: 78 };
const LOWEST_SMASH = 0.9;
const HIGHEST_SMASH = 1.55;

/** From nine o'clock over the top to three o'clock. */
function dialPoint(smash: number, radius: number): [x: number, y: number] {
  const share = Math.min(1, Math.max(0, (smash - LOWEST_SMASH) / (HIGHEST_SMASH - LOWEST_SMASH)));
  const turn = Math.PI * (1 - share);
  return [DIAL.x + Math.cos(turn) * radius, DIAL.y - Math.sin(turn) * radius];
}

function dialArc(from: number, to: number): string {
  const [x1, y1] = dialPoint(from, DIAL.r);
  const [x2, y2] = dialPoint(to, DIAL.r);
  return `M${x1.toFixed(1)},${y1.toFixed(1)} A${DIAL.r},${DIAL.r} 0 0 1 ${x2.toFixed(1)},${y2.toFixed(1)}`;
}

/** A dial: green around what a clean hit with this club gives, the needle on this one. */
function SmashPicture({ smash, clean }: { smash: number | null; clean: number | undefined }) {
  const needle = smash === null ? null : dialPoint(smash, DIAL.r - 14);
  return (
    <svg viewBox="0 12 200 96" className="club-speeds__svg">
      <path d={dialArc(LOWEST_SMASH, HIGHEST_SMASH)} className="club-speeds__dial" />
      {clean === undefined ? null : (
        <path d={dialArc(clean - 0.05, clean + 0.05)} className="club-speeds__dial club-speeds__dial--clean" />
      )}
      {needle ? (
        <>
          <line x1={DIAL.x} y1={DIAL.y} x2={needle[0]} y2={needle[1]} className="club-speeds__needle" />
          <circle cx={DIAL.x} cy={DIAL.y} r="6" className="club-speeds__hub" />
        </>
      ) : null}
    </svg>
  );
}

function BigNumber({
  id,
  label,
  picture,
  value,
  unit,
  detail,
  why,
}: {
  id: string;
  label: string;
  picture: ReactNode;
  /** Null when it was not read. */
  value: string | null;
  unit?: string;
  detail: string | null;
  /** Why it is missing or in doubt. */
  why: string | null;
}) {
  return (
    <section className="club-panel__card club-speeds__card" aria-label={label} data-reading={id}>
      <div className="club-panel__diagram" aria-hidden="true">
        {picture}
      </div>
      <h3 className="club-speeds__label">{label}</h3>
      <p className="club-speeds__value">
        <strong className="page__number">{value ?? NO_VALUE}</strong> {value === null ? null : unit}
      </p>
      <p className={why ? 'club-speeds__detail club-speeds__detail--why' : 'club-speeds__detail'}>{why ?? detail}</p>
    </section>
  );
}

interface LastSpeedsProps {
  speeds: number[];
  /** The last bar is the shot on this page; false when that shot had no club speed. */
  endsWithThisShot: boolean;
  usual?: UsualRange;
  unitSystem: UnitSystem;
}

function LastSpeeds({ speeds, endsWithThisShot, usual, unitSystem }: LastSpeedsProps) {
  const { t } = useI18n();
  const known = usual ? [...speeds, usual.median] : speeds;
  const fastest = Math.max(...known);
  const slowest = Math.min(...known);
  const height = (mph: number) =>
    fastest === slowest ? 100 : LOWEST_BAR + ((mph - slowest) / (fastest - slowest)) * (100 - LOWEST_BAR);
  const title = t('club.lastSpeeds', { count: speeds.length });
  return (
    <section className="club-speeds__last" aria-label={title}>
      <h3 className="club-speeds__label">
        <span>{title}</span>
        {usual ? (
          <small>
            {t('club.usual', { value: `${formatSpeed(usual.median, unitSystem, 0)} ${getSpeedUnit(unitSystem)}` })}
          </small>
        ) : null}
      </h3>
      {speeds.length === 0 ? (
        <p className="club-speeds__detail">{t('club.noSpeeds')}</p>
      ) : (
        <ol className="club-speeds__bars">
          {speeds.map((mph, index) => (
            <li
              key={speeds.length - index}
              className={
                endsWithThisShot && index === speeds.length - 1
                  ? 'club-speeds__bar club-speeds__bar--latest'
                  : 'club-speeds__bar'
              }
              style={{ '--bar': `${height(mph)}%` } as CSSProperties}
            >
              <span className="page__number">{formatSpeed(mph, unitSystem, 0)}</span>
            </li>
          ))}
          {usual ? (
            <li
              className="club-speeds__usual"
              style={{ '--bar': `${height(usual.median)}%` } as CSSProperties}
              aria-hidden="true"
            />
          ) : null}
        </ol>
      )}
    </section>
  );
}

/** Club speed, ball speed and smash of one shot against the player's usual, and the last speeds with that club. */
export function ClubSpeeds({ shot, earlier }: { shot: Shot; earlier: Shot[] }) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const unit = getSpeedUnit(unitSystem);
  const usual = usualRanges(shot, earlier, []);
  const full = isFullSwing(shot.club, shot.ball_speed_mph);
  const clean = CLEAN_SMASH[shot.club];
  const ballSpeed = Number.isFinite(shot.ball_speed_mph) ? shot.ball_speed_mph : null;

  const compared = (mph: number | null, range: UsualRange | undefined): string | null => {
    if (mph === null) return null;
    if (!full) return t('club.shortSwing');
    if (!range) return t('club.usualSoon', { needed: MIN_USUAL_SHOTS });
    const difference = Math.round(convertSpeedFromMph(mph - range.median, unitSystem));
    if (difference === 0) return t('club.asUsual');
    return t(difference > 0 ? 'club.faster' : 'club.slower', { amount: Math.abs(difference), unit });
  };

  const speeds = [...earlier, shot]
    .filter((other) => other.club === shot.club)
    .flatMap((other) => other.club_speed_mph ?? [])
    .slice(-LAST_SPEEDS);

  return (
    <div className="panel__body club-panel__body">
      <BigNumber
        id="club_speed"
        label={t('metric.clubSpeed')}
        picture={<ClubPicture clubId={shot.club} />}
        value={shot.club_speed_mph === null ? null : formatSpeed(shot.club_speed_mph, unitSystem, 1)}
        unit={unit}
        detail={compared(shot.club_speed_mph, usual.club_speed)}
        why={whyMissing('club_speed', shot)}
      />
      <BigNumber
        id="ball_speed"
        label={t('metric.ballSpeed')}
        picture={<BallPicture />}
        value={ballSpeed === null ? null : formatSpeed(ballSpeed, unitSystem, 1)}
        unit={unit}
        detail={compared(ballSpeed, usual.ball_speed)}
        why={whyMissing('ball_speed', shot)}
      />
      <BigNumber
        id="smash"
        label={t('metric.smash')}
        picture={<SmashPicture smash={shot.smash_factor} clean={clean} />}
        value={shot.smash_factor === null ? null : shot.smash_factor.toFixed(2)}
        unit={t('shot.calculated')}
        detail={clean === undefined ? getClubName(shot.club) : t('club.cleanSmash', { value: clean.toFixed(2) })}
        why={whyMissing('smash', shot)}
      />
      <LastSpeeds
        speeds={speeds}
        endsWithThisShot={shot.club_speed_mph !== null}
        usual={usual.club_speed}
        unitSystem={unitSystem}
      />
    </div>
  );
}
