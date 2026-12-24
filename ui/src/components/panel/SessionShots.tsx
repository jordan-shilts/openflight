import { useDragScroll } from '../../hooks/useDragScroll';
import { useI18n } from '../../i18n/useI18n';
import { useUnitPreference } from '../../state/useUnitPreference';
import type { Shot } from '../../types/shot';
import { isSwingSpeedShot } from '../../types/shot';
import { getDistanceUnit, getSpeedUnit } from '../../utils/units';
import type { PhoneRow } from '../phone/PhoneShotList';
import { useGrowingList } from '../phone/useGrowingList';
import { ESTIMATED } from './bag';
import { finishText, finishYards, whenText } from './sessionShots';
import { ShotCellText } from './ShotCellText';
import { shotStats, sideShort } from './shotReadout';
import { clubFullText, clubText, shotCell } from './shotTable';
import { isSimulatedShot } from './usualRange';

const NOTHING = <span className="session__none">—</span>;

/** Carry and side of one ball: "~" marks an estimate and a dash nothing to show. A tap on the ball says why. */
function BallNumbers({ shot }: { shot: Shot }) {
  const { unitSystem } = useUnitPreference();
  const { t } = useI18n();
  const swing = isSwingSpeedShot(shot);
  const side = finishYards(shot);
  const carry = shotCell('carry', shot, unitSystem);
  // An uncertain speed makes the carry a guess that is not worth a number.
  const noCarry = carry.text === null || shot.ball_speed_source === 'unsure';
  const simulated = isSimulatedShot(shot);
  return (
    <>
      <span className="session__carry">
        {noCarry ? (
          NOTHING
        ) : (
          <ShotCellText
            text={carry.note && !simulated ? `${ESTIMATED}${carry.text}` : carry.text}
            note={simulated ? carry.note : null}
          />
        )}
      </span>
      <span className="session__finish">
        {side === null ? NOTHING : <ShotCellText text={sideShort(side, unitSystem)} note={null} />}
      </span>
      <span className="session__speed">
        <ShotCellText
          {...(swing
            ? { ...shotCell('club_speed', shot, unitSystem), note: t('shots.swing') }
            : { ...shotCell('ball_speed', shot, unitSystem), note: null })}
        />
      </span>
    </>
  );
}

/** The balls in one list that a finger scrolls: the one list on the monitor without pages. */
export function SessionShots({
  rows,
  selected,
  onOpen,
}: {
  rows: PhoneRow[];
  selected: string | null;
  onOpen: (shot: Shot) => void;
}) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const listRef = useDragScroll<HTMLUListElement>();
  const { shown, endRef } = useGrowingList(rows);
  return (
    <>
      <div className="session__headings" aria-hidden="true">
        <span>{t('shots.colClub')}</span>
        <span>
          {t('shots.colCarry')} <small>{getDistanceUnit(unitSystem)}</small>
        </span>
        <span>
          {t('shots.colSide')} <small>{getDistanceUnit(unitSystem)}</small>
        </span>
        <span>
          {t('shots.colBall')} <small>{getSpeedUnit(unitSystem)}</small>
        </span>
        <span>{t('shots.colWhen')}</span>
      </div>
      <ul className="session__list" aria-label={t('session.listLabel')} ref={listRef}>
        {shown.map(({ shot, number }) => {
          const unsure = shot.ball_speed_source === 'unsure';
          const flown = unsure ? undefined : shotStats(shot, unitSystem).get('carry');
          const estimated = flown?.provenance === 'estimated' && !isSimulatedShot(shot);
          return (
            <li key={shot.timestamp}>
              <button
                type="button"
                className={unsure ? 'session__shot session__shot--unsure' : 'session__shot'}
                aria-pressed={shot.timestamp === selected}
                aria-label={[
                  t('session.shotTitle', { number, club: clubFullText(shot) }),
                  flown?.value ? `${flown.value} ${flown.unit}` : null,
                  estimated ? t('shot.estimated') : null,
                  finishText(shot, unitSystem),
                  whenText(shot),
                ]
                  .filter(Boolean)
                  .join(', ')}
                onClick={() => onOpen(shot)}
              >
                <span className="session__club">{clubText(shot)}</span>
                <BallNumbers shot={shot} />
                <span className="session__when">{whenText(shot)}</span>
              </button>
            </li>
          );
        })}
        {shown.length < rows.length ? <li className="session__more" aria-hidden="true" ref={endRef} /> : null}
      </ul>
    </>
  );
}
