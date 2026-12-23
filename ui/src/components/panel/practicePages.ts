import type { PracticeRecord } from '../../services/practiceRecords';
import type { UnitSystem } from '../../utils/units';
import type { PooledShot } from './shotPool';

/** What the hub hands every practice page; a page takes what it needs. */
export interface PracticePageProps {
  onBack: () => void;
  profileId: string;
  /** This player's saved results, oldest first. */
  records: PracticeRecord[];
  /** Results of this player not saved yet. */
  waiting: number;
  /** Results the monitor would not save. */
  refused: number;
  loadFailed: boolean;
  pool: PooledShot[];
  unitSystem: UnitSystem;
  /** Why no drill can start now, or null when one can. */
  blocked: string | null;
  /** Drills run on the Shot screen. */
  onShowShot: () => void;
  onShowPractice: () => void;
  /** Sets the club the same way the club picker does. */
  onSelectClub: (club: string) => void;
}
