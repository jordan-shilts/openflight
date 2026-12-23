import { getClubName } from '../../data/clubs';
import { useI18n } from '../../i18n/useI18n';
import { useSimProblemStore } from '../../stores/useSimProblemStore';
import { useUnitPreferenceStore } from '../../stores/useUnitPreferenceStore';
import type { SimProblem } from '../../types/socket';
import { simTargetLabel } from '../../utils/simTarget';
import { formatSpeed, getSpeedUnit, type UnitSystem } from '../../utils/units';
import './MeasuringBanner.css';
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
  onDismiss?: () => void;
}

/**
 * Says which shots the game did not get. They are all in the history here, but
 * from the mat a shot the game never played looks like one nobody saw.
 */
export function SimProblemBannerView({ problems, unitSystem = 'imperial', onDismiss }: SimProblemBannerViewProps) {
  const { t } = useI18n();
  const shotName = (problem: SimProblem) =>
    `${getClubName(problem.club)} ${formatSpeed(problem.ball_speed_mph, unitSystem, 0)} ${getSpeedUnit(unitSystem)}`;
  return KINDS.map((kind) => {
    const shots = problems.filter((problem) => kindOf(problem) === kind);
    if (shots.length === 0) return null;
    const game = [...new Set(shots.map((problem) => simTargetLabel(problem.target)))].join(' + ');
    return (
      <button
        key={kind}
        type="button"
        className={`measuring-banner sim-problem sim-problem--${kind}`}
        onClick={onDismiss}
      >
        <span className="measuring-banner__label" role={kind === 'waiting' ? 'status' : 'alert'}>
          {t(TITLES[kind], { game })}
        </span>
        <span className="measuring-banner__detail">
          {[...new Set(shots.map(shotName))].join(', ')}
          {'. '}
          {t(DETAILS[kind])}
        </span>
      </button>
    );
  });
}

export function SimProblemBanner() {
  const problems = useSimProblemStore((store) => store.problems);
  const dismiss = useSimProblemStore((store) => store.dismiss);
  const unitSystem = useUnitPreferenceStore((store) => store.unitSystem);
  return <SimProblemBannerView problems={problems} unitSystem={unitSystem} onDismiss={dismiss} />;
}
