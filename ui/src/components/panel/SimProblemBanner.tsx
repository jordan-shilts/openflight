import { getClubName } from '../../data/clubs';
import { useI18n } from '../../i18n/useI18n';
import { useSimProblemStore } from '../../stores/useSimProblemStore';
import { useUnitPreferenceStore } from '../../stores/useUnitPreferenceStore';
import type { SimProblem } from '../../types/socket';
import { simTargetLabel } from '../../utils/simTarget';
import { formatSpeed, getSpeedUnit, type UnitSystem } from '../../utils/units';
import './SimProblemBanner.css';

type Kind = 'missed' | 'unconfirmed' | 'waiting';

/** Worst first: what the golfer has to act on is read before what may still sort itself out. */
const KINDS: Kind[] = ['missed', 'unconfirmed', 'waiting'];

const TITLES = {
  missed: 'simProblem.missed',
  unconfirmed: 'simProblem.unconfirmed',
  waiting: 'simProblem.waiting',
} as const;

const DETAILS = {
  missed: 'simProblem.missedDetail',
  unconfirmed: 'simProblem.unconfirmedDetail',
  waiting: 'simProblem.waitingDetail',
} as const;

function kindOf(problem: SimProblem): Kind {
  return problem.problem === 'waiting' || problem.problem === 'unconfirmed' ? problem.problem : 'missed';
}

interface SimProblemBannerViewProps {
  problems: SimProblem[];
  unitSystem?: UnitSystem;
  onDismiss?: (shown: SimProblem[]) => void;
}

/**
 * Says which shots the game did not get. They are all in the history here, but
 * from the mat a shot the game never played looks like one nobody saw. Only the
 * worst kind shows; a tap clears it and brings up the next.
 */
export function SimProblemBannerView({ problems, unitSystem = 'imperial', onDismiss }: SimProblemBannerViewProps) {
  const { t } = useI18n();
  const kind = KINDS.find((entry) => problems.some((problem) => kindOf(problem) === entry));
  if (!kind) return null;
  const shots = problems.filter((problem) => kindOf(problem) === kind);
  const others = problems.length - shots.length;
  const shotName = (problem: SimProblem) =>
    `${getClubName(problem.club)} ${formatSpeed(problem.ball_speed_mph, unitSystem, 0)} ${getSpeedUnit(unitSystem)}`;
  const game = [...new Set(shots.map((problem) => simTargetLabel(problem.target)))].join(' + ');
  return (
    <button type="button" className={`sim-problem sim-problem--${kind}`} onClick={() => onDismiss?.(shots)}>
      <span className="sim-problem__dot" aria-hidden="true" />
      <span className="sim-problem__label" role={kind === 'waiting' ? 'status' : 'alert'}>
        {t(TITLES[kind], { game })}
      </span>
      <span className="sim-problem__detail">
        {[...new Set(shots.map(shotName))].join(', ')}
        {'. '}
        {t(DETAILS[kind])}
      </span>
      {others > 0 ? <span className="sim-problem__more">{t('simProblem.more', { count: others })}</span> : null}
    </button>
  );
}

export function SimProblemBanner() {
  const problems = useSimProblemStore((store) => store.problems);
  const dismiss = useSimProblemStore((store) => store.dismiss);
  const unitSystem = useUnitPreferenceStore((store) => store.unitSystem);
  return <SimProblemBannerView problems={problems} unitSystem={unitSystem} onDismiss={dismiss} />;
}
