import { create } from 'zustand';
import type { SimProblem } from '../types/socket';

/** Long enough to notice after walking back from a shot; a tap clears it sooner. */
export const SIM_PROBLEM_SHOWN_MS = 60_000;

interface SimProblemState {
  /** Shots a simulator did not (surely) get, oldest first. */
  problems: SimProblem[];
  report: (problem: SimProblem) => void;
  /** The shot went out after all. */
  sent: (target: string, shotNumber: number) => void;
  /** Clears the ones that were on screen, or all of them. */
  dismiss: (shown?: SimProblem[]) => void;
}

const isShot = (problem: SimProblem, target: string, shotNumber: number) =>
  problem.target === target && problem.shot_number === shotNumber;

export const useSimProblemStore = create<SimProblemState>((set) => {
  const without = (target: string, shotNumber: number) => (state: SimProblemState) => ({
    problems: state.problems.filter((problem) => !isShot(problem, target, shotNumber)),
  });

  return {
    problems: [],
    report: (problem) => {
      // One line per shot: "waiting" gives way to how it ended.
      set((state) => ({
        problems: [...without(problem.target, problem.shot_number)(state).problems, problem],
      }));
      setTimeout(
        () => set((state) => ({ problems: state.problems.filter((shown) => shown !== problem) })),
        SIM_PROBLEM_SHOWN_MS
      );
    },
    sent: (target, shotNumber) => set(without(target, shotNumber)),
    dismiss: (shown) =>
      set((state) => ({ problems: shown ? state.problems.filter((problem) => !shown.includes(problem)) : [] })),
  };
});
