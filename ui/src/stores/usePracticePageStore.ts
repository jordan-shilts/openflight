import { create } from 'zustand';
import type { Square } from '../components/panel/wedgeChart';

interface PracticePageState {
  /** A practice card's id, or null for the hub. Outlasts a visit to the Shot screen. */
  page: string | null;
  /** The chosen square of the wedge chart. */
  square: Square;
  /** Balls hit in a target game that was stopped early, until the next one starts. */
  stoppedAfter: number | null;
  open: (page: string | null) => void;
  setSquare: (square: Square) => void;
  setStoppedAfter: (balls: number | null) => void;
}

export const usePracticePageStore = create<PracticePageState>((set) => ({
  page: null,
  square: { club: 'sw', swing: 'half' },
  stoppedAfter: null,
  open: (page) => set({ page, stoppedAfter: null }),
  setSquare: (square) => set({ square }),
  setStoppedAfter: (stoppedAfter) => set({ stoppedAfter }),
}));
