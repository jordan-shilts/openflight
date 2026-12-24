import type { ComponentType } from 'react';
import type { MessageKey } from '../../i18n';
import { ProvingArt, TargetArt, WedgeArt } from './PracticeArt';
import type { PracticePageProps } from './practicePages';
import { PROVING_DRILL } from './provingDrill';
import { ProvingRunPage } from './ProvingRunPage';
import { RandomTargetsPage } from './RandomTargetsPage';
import { WedgeChartPage } from './WedgeChartPage';

export interface PracticeCard {
  id: string;
  title: MessageKey;
  detail: MessageKey;
  Art: ComponentType;
  Page: ComponentType<PracticePageProps>;
}

/** The hub's cards, in order. A new kind of practice is one line here, plus its import. */
export const PRACTICE_CARDS: readonly PracticeCard[] = [
  { id: 'wedge', title: 'wedge.title', detail: 'wedge.detail', Art: WedgeArt, Page: WedgeChartPage },
  { id: 'targets', title: 'targets.title', detail: 'targets.detail', Art: TargetArt, Page: RandomTargetsPage },
  { id: PROVING_DRILL, title: 'proving.title', detail: 'proving.intro', Art: ProvingArt, Page: ProvingRunPage },
];
