import type { ComponentType } from 'react';
import type { PracticeRecord } from '../../services/practiceRecords';
import { t, type MessageKey } from '../../i18n';
import { ProvingArt, TargetArt, WedgeArt } from './PracticeArt';
import type { PracticePageProps } from './practicePages';
import { PROVING_DRILL, provingScoreText } from './provingDrill';
import { provingList } from './provingList';
import { ballPlaces, currentRun, isFinished, isOpen, readRuns, runScore } from './provingRun';
import { ProvingRunPage } from './ProvingRunPage';
import { RandomTargetsPage } from './RandomTargetsPage';
import { bestTotal, savedGames } from './targetGame';
import { wedgeChart } from './wedgeChart';
import { WedgeChartPage } from './WedgeChartPage';

export interface PracticeCard {
  id: string;
  title: MessageKey;
  /** How far the player is, or their last result; null before they start. */
  progress: (records: PracticeRecord[]) => string | null;
  Art: ComponentType<{ records: PracticeRecord[] }>;
  Page: ComponentType<PracticePageProps>;
}

function wedgeProgress(records: PracticeRecord[]): string | null {
  const chart = wedgeChart(records);
  return chart.every(({ count }) => count === 0)
    ? null
    : t('wedge.progress', { count: chart.filter(({ filled }) => filled).length, total: chart.length });
}

function targetProgress(records: PracticeRecord[]): string | null {
  const games = savedGames(records);
  const last = games.at(-1);
  return last ? t('targets.progress', { best: bestTotal(games), last: last.total }) : null;
}

function provingProgress(records: PracticeRecord[]): string | null {
  const run = currentRun(readRuns(records), provingList);
  if (!run) return null;
  const places = ballPlaces(run);
  return isFinished(run)
    ? provingScoreText(runScore(run))
    : t('proving.progress', { number: places.filter(({ ball }) => !isOpen(ball)).length, total: places.length });
}

/** The hub's cards, in order. A new kind of practice is one line here, plus its import. */
export const PRACTICE_CARDS: readonly PracticeCard[] = [
  { id: 'wedge', title: 'wedge.title', progress: wedgeProgress, Art: WedgeArt, Page: WedgeChartPage },
  { id: 'targets', title: 'targets.title', progress: targetProgress, Art: TargetArt, Page: RandomTargetsPage },
  { id: PROVING_DRILL, title: 'proving.title', progress: provingProgress, Art: ProvingArt, Page: ProvingRunPage },
];
