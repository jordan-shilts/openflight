import type { PracticeRecord } from '../../services/practiceRecords';
import { provingList } from './provingList';
import { currentRun, isOpen, readRuns } from './provingRun';
import { wedgeChart, SWINGS } from './wedgeChart';

/**
 * Pictures for the practice cards, drawn from what the player has done so far.
 * Colours come from PracticePanel.css.
 */
interface ArtProps {
  records: PracticeRecord[];
}

/** The chart itself, small: filled squares are green. */
export function WedgeArt({ records }: ArtProps) {
  return (
    <svg viewBox="0 0 240 180" aria-hidden="true">
      {wedgeChart(records).map(({ filled, count }, index) => (
        <rect
          key={index}
          className={filled ? 'practice-art__on' : count > 0 ? 'practice-art__begun' : 'practice-art__off'}
          x={(index % SWINGS.length) * 82}
          y={Math.floor(index / SWINGS.length) * 46}
          width="76"
          height="40"
          rx="8"
        />
      ))}
    </svg>
  );
}

export function TargetArt() {
  return (
    <svg viewBox="0 0 240 180" aria-hidden="true">
      <ellipse className="practice-art__off" cx="120" cy="132" rx="116" ry="42" />
      <ellipse className="practice-art__begun" cx="120" cy="132" rx="76" ry="27" />
      <ellipse className="practice-art__on" cx="120" cy="132" rx="38" ry="13" />
      <path className="practice-art__pole" d="M120 132V14" />
      <path className="practice-art__flag" d="M120 14l58 19-58 19z" />
      <circle className="practice-art__ball" cx="92" cy="134" r="6" />
      <circle className="practice-art__ball" cx="176" cy="124" r="6" />
    </svg>
  );
}

const DOTS_PER_ROW = 5;
/** What every row of dots shares: 180 high. */
const ART_HEIGHT = 180;

/** One dot for each ball of the run: green right, coral wrong. */
export function ProvingArt({ records }: ArtProps) {
  const run = currentRun(readRuns(records), provingList);
  const balls = run
    ? run.steps.flatMap((step) => step.balls)
    : provingList.steps.flatMap((step) => Array.from({ length: step.count }, () => null));
  const pitch = Math.min(48, ART_HEIGHT / Math.ceil(balls.length / DOTS_PER_ROW));
  const top = (ART_HEIGHT - pitch * Math.ceil(balls.length / DOTS_PER_ROW)) / 2;
  const look = (ball: (typeof balls)[number]) => {
    if (!ball || isOpen(ball)) return 'practice-art__off';
    if (ball.result === 'right') return 'practice-art__on';
    return ball.result === null || ball.result === 'skipped' ? 'practice-art__begun' : 'practice-art__wrong';
  };
  return (
    <svg viewBox={`0 0 240 ${ART_HEIGHT}`} aria-hidden="true">
      {balls.map((ball, index) => (
        <circle
          key={index}
          className={look(ball)}
          cx={24 + (index % DOTS_PER_ROW) * 48}
          cy={top + pitch / 2 + Math.floor(index / DOTS_PER_ROW) * pitch}
          r={pitch * 0.36}
        />
      ))}
    </svg>
  );
}
